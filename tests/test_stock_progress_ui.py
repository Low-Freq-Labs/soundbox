"""Actual worker phase delivery advances stock progress without inventing completion."""
from pathlib import Path
import tempfile
import threading
import time
from types import MethodType, SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton
from shiboken6 import isValid

from desktop.app import MainWindow
from desktop.device_progress import stock_phase_progress
from desktop.workers import OneShotTask
from soundbox.device_operations import DeviceOperationCoordinator
from soundbox.operation_control import phase_progress


class StockProgressUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.area).resolve()
        self.progress = QProgressBar()
        self.status = QLabel()
        self.cancel = QPushButton()
        self.workers = []
        self.host = SimpleNamespace(
            _device_coordinator=DeviceOperationCoordinator(),
            _device_mount_tokens={str(self.root): self.root.stat().st_dev},
            _stock_plan_worker=None, _stock_commit_worker=None,
            _shutting_down=False, _cancelling=False, _exporting=False,
            progress=self.progress, status_label=self.status, cancel_btn=self.cancel,
            _start_pulse=mock.Mock(), _set_status_count=mock.Mock(),
            _set_status_text=mock.Mock(side_effect=self.status.setText),
            _update_device_action_state=mock.Mock())
        self.host._set_device_progress = MethodType(MainWindow._set_device_progress, self.host)
        self.host._on_device_phase_progress = MethodType(MainWindow._on_device_phase_progress, self.host)
        self.addCleanup(self.close)

    def close(self):
        self.host._shutting_down = True
        timer = getattr(self.host, '_pulse_timer', None)
        if timer is not None and isValid(timer):
            timer.stop()
        for worker, release in self.workers:
            release.set()
            if isValid(worker): worker.wait()
        self.app.processEvents()
        self.progress.deleteLater(); self.status.deleteLater(); self.cancel.deleteLater()
        QCoreApplication.sendPostedEvents()

    def until(self, condition,*,timeout=3):
        limit = time.monotonic() + timeout
        while not condition() and time.monotonic() < limit:
            self.app.processEvents(); QTest.qWait(1)
        self.assertTrue(condition(), 'Generated progress did not arrive')

    def start(self, work, *, stock=True,owner_name=None,intent='commit'):
        release = threading.Event()
        worker = OneShotTask(lambda: work(release))
        self.workers.append((worker, release))
        name = owner_name or ('_stock_commit_worker' if stock else '_dual_commit_worker')
        setattr(self.host, name, worker)
        worker.finished.connect(lambda: MainWindow._finish_worker(self.host, name, worker))
        MainWindow._start_device_worker(self.host, worker, str(self.root), intent)
        return worker, release

    def real_footer(self):
        host=self.host
        host._cancel_export=mock.Mock()
        footer=MainWindow._bottom_bar(host)
        self.addCleanup(footer.deleteLater)
        # Production footer controls exercise the actual layout and elision.
        self.progress.deleteLater();self.status.deleteLater();self.cancel.deleteLater()
        self.progress=host.progress;self.status=host.status_label;self.cancel=host.cancel_btn
        host._stock_view_warming=False;host._pulse_word=None;host._status_generation=0
        host._preparing_library=False;host._edit_status_deferred=lambda:False
        host._stop_pulse=MethodType(MainWindow._stop_pulse,host)
        host._set_status_text=MethodType(MainWindow._set_status_text,host)
        host._pulse_timer=QTimer();host._pulse_timer.setInterval(500)
        self.addCleanup(host._pulse_timer.stop)
        host._pulse_timer.timeout.connect(lambda:MainWindow._pulse_tick(host))
        host._set_status_count=MethodType(MainWindow._set_status_count,host)
        host._start_pulse=MethodType(MainWindow._start_pulse,host)
        host._set_device_progress(110)
        footer.resize(640,28);footer.show();self.app.processEvents()
        return footer

    def test_measured_song_work_is_identical_for_stock_and_dual_and_stops_before_completion(self):
        total = 4_500_000_000
        rows = [('Checking iPod files', 1, 2, ''), ('Checking iPod files', 2, 2, ''),
                ('iPod song', 1, 1, 'Actual title.wav'),
                ('iPod song work', total // 2, 2 * total, ''),
                ('iPod song work', total, 2 * total, ''),
                ('iPod song work', total + total // 2, 2 * total, ''),
                ('iPod song work', 2 * total, 2 * total, ''),
                ('iPod song verified', 1, 1, 'Actual title.wav'),
                ('iTunes artwork', 1, 2, ''), ('iTunes artwork', 2, 2, ''),
                ('iTunes database', 1, 1, ''), ('iTunes cleanup', 1, 1, '')]
        for stock in (True, False):
            with self.subTest(stock=stock):
                self.host._ipod_export_progress = None
                seen = []
                original = self.host._on_device_phase_progress
                def observed(worker, stage, done, count, label):
                    original(worker, stage, done, count, label)
                    seen.append(self.progress.value())
                def work(release):
                    for row in rows: phase_progress(*row)
                    if not release.wait(3):raise RuntimeError('Generated progress wait expired')
                with mock.patch.object(self.host, '_on_device_phase_progress', observed):
                    worker, release = self.start(work, stock=stock)
                    try:
                        self.until(lambda:len(seen)==len(rows))
                        self.assertEqual(seen,[0,0,110,330,550,770,989,990,990,990,990,990])
                        self.assertEqual(seen,sorted(seen))
                        self.assertNotIn(1000,seen)
                        self.assertEqual(worker.ipod_export_progress.name,'Actual title.wav')
                    finally:
                        release.set();self.until(lambda:self.host._device_coordinator.active is None)

    def test_cancelled_and_foreign_worker_events_cannot_advance_or_replace_status(self):
        entered=threading.Event()
        def work(release):
            entered.set()
            if not release.wait(3):raise RuntimeError('Generated wait expired')
        worker,release=self.start(work);self.until(entered.is_set)
        self.host._start_pulse.reset_mock();self.host._set_status_text.reset_mock()
        self.host._set_device_progress(377)
        self.host._device_coordinator.active.cancellation.set()
        for stage in ('iPod song','iPod song work','iTunes database','Acquiring source','Waiting for cloud source'):
            self.host._on_device_phase_progress(worker,stage,1,2,'late.wav')
            self.host._on_device_phase_progress(object(),stage,1,2,'foreign.wav')
        self.assertEqual(self.progress.value(),377)
        self.host._start_pulse.assert_not_called();self.host._set_status_text.assert_not_called()
        release.set();self.until(lambda:self.host._stock_commit_worker is None)

    def test_nested_dual_byte_events_cannot_replace_the_measured_song_owner(self):
        entered=threading.Event()
        def work(release):
            entered.set()
            if not release.wait(3):raise RuntimeError('Generated wait expired')
        worker,release=self.start(work,stock=False);self.until(entered.is_set)
        worker.ipod_export_progress.value=377;self.host._set_device_progress(377)
        self.host._on_device_phase_progress(worker,'iTunes media',100,100,'ABCD.mp3')
        self.assertEqual(self.progress.value(),377)
        self.host._start_pulse.assert_called_with('Planning iPod')
        self.assertEqual(worker.ipod_export_progress.name,'')
        release.set();self.until(lambda:self.host._dual_commit_worker is None)

    def test_footer_reserves_changing_file_widths_before_another_event(self):
        host = self.host
        footer = self.real_footer()
        label = host.status_label
        panel = label.parentWidget()
        host.cancel_btn.show()
        for name in ('Song.wav', 'Long name ' * 100 + '.wav', 'Next.wav'):
            host._set_status_text(name)
            self.assertTrue(panel.rect().contains(label.geometry()))
            self.assertGreater(label.width(), 0)
            self.assertLess(host.cancel_btn.geometry().right(), label.x())
            if name == 'Next.wav':
                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(name))
        footer.hide()

    def test_export_footer_is_inline_count_original_filename_without_pulse_or_file_byte_counter(self):
        host=self.host;footer=self.real_footer()
        next_bytes=threading.Event();next_phase=threading.Event()
        self.addCleanup(next_bytes.set);self.addCleanup(next_phase.set)
        name='Generated '+('long current source filename '*12)+'.wav'
        total=512*1024*1024
        def work(release):
            phase_progress('iPod song',1,2,name)
            phase_progress('Acquiring source',128*1024*1024,total,name)
            if not next_bytes.wait(3):raise RuntimeError('Byte update was not released')
            phase_progress('Acquiring source',256*1024*1024,total,name)
            if not next_phase.wait(3):raise RuntimeError('Next phase was not released')
            phase_progress('iPod song work',total,2*total,'')
            if not release.wait(3):raise RuntimeError('Footer test was not released')
        _worker,release=self.start(work)
        self.until(lambda:str(128*1024*1024) in host.status_label.toolTip())
        # Even before another event, the label must fit alongside Cancel.
        panel = host.status_label.parentWidget()
        self.assertTrue(panel.rect().contains(host.status_label.geometry()))
        self.assertGreater(host.status_label.width(), 0)
        footer.layout().activate()
        self.assertEqual(host.status_label.text(),'1/2 '+name)
        self.assertFalse(host._pulse_timer.isActive())
        self.assertEqual(host.progress.value(),110)
        self.assertTrue(host.status_count_label.isHidden());self.assertFalse(host.cancel_btn.isHidden())
        self.assertLess(host.status_label.width(),host.status_label.fontMetrics().horizontalAdvance(host.status_label.text()))
        self.assertEqual(footer.width(),640)
        controls=(host.progress.geometry(),host.cancel_btn.geometry())
        self.assertLessEqual(host.cancel_btn.geometry().right(),host.status_label.geometry().left())
        next_bytes.set();self.until(lambda:str(256*1024*1024) in host.status_label.toolTip())
        self.assertEqual(host.status_label.text(),'1/2 '+name)
        self.assertEqual(host.progress.value(),110)
        self.assertEqual((host.progress.geometry(),host.cancel_btn.geometry()),controls)
        next_phase.set();self.until(lambda:host.progress.value()==330)
        self.assertEqual(host.status_label.text(),'1/2 '+name)
        release.set();self.until(lambda:host._stock_commit_worker is None);footer.hide()

    def test_source_byte_details_never_claim_transaction_or_verification_completion(self):
        progress=stock_phase_progress('Acquiring source',200,100)
        self.assertEqual((progress.message,progress.value,progress.unit),('Preparing source',None,'bytes'))
        waiting=stock_phase_progress('Waiting for cloud source',1,2)
        self.assertEqual((waiting.value,waiting.unit),(None,'retries'))
        for done,total in ((-1,100),(1,-1),(True,100),(1,'100')):
            self.assertIsNone(stock_phase_progress('Acquiring source',done,total))
        counter=QLabel();self.addCleanup(counter.deleteLater)
        host=SimpleNamespace(status_count_label=counter)
        MainWindow._set_status_count(host,200,100,byte_counts=True)
        self.assertEqual(counter.text(),'200.0 B / 100.0 B')
        MainWindow._set_status_count(host,200,100)
        self.assertEqual(counter.text(),'100/100')

    def test_catalog_probe_and_plan_hide_all_song_names_and_keep_measured_planning_boundaries(self):
        host=self.host;footer=self.real_footer()
        for intent in ('plan-catalog-probe','plan'):
            with self.subTest(intent=intent):
                seen=[]
                original=host._on_device_phase_progress
                def observed(worker,stage,done,total,label):
                    original(worker,stage,done,total,label)
                    seen.append((host.progress.value(),host._pulse_word,host.status_count_label.isHidden()))
                def work(release):
                    for i in range(1,5):phase_progress('iTunes planning',i,4,'Private planning song.wav')
                    phase_progress('Waiting for cloud source',1,2,'Private planning song.wav')
                    phase_progress('Acquiring source',50,100,'Private planning song.wav')
                    if not release.wait(3):raise RuntimeError('Plan test was not released')
                with mock.patch.object(host,'_on_device_phase_progress',observed):
                    _worker,release=self.start(work,owner_name='_stock_plan_worker',intent=intent)
                    try:
                        self.until(lambda:len(seen)==6)
                        expected=[0]*6 if intent=='plan-catalog-probe' else [25,50,75,100,100,100]
                        self.assertEqual([row[0] for row in seen],expected)
                        self.assertTrue(all(word=='Planning iPod' and hidden for _,word,hidden in seen))
                        self.assertNotIn('song.wav',host.status_label.text())
                        self.assertNotIn('song.wav',host.status_label.toolTip())
                        self.assertIn('50 / 100',host.status_label.toolTip())
                    finally:
                        release.set();self.until(lambda:host._stock_plan_worker is None)
        footer.hide()

    def test_generic_device_primary_progress_is_not_replaced_by_ipod_source_detail(self):
        entered=threading.Event()
        def work(release):
            entered.set()
            if not release.wait(3):raise RuntimeError('Generic worker was not released')
        worker,release=self.start(work,owner_name='_cdj_worker');self.until(entered.is_set)
        self.host._set_device_progress(110)
        self.host._on_device_phase_progress(worker,'Acquiring source',50,100,'Generic source.wav')
        self.host._on_device_phase_progress(worker,'Waiting for cloud source',1,2,'Generic source.wav')
        self.host._start_pulse.assert_not_called();self.host._set_status_count.assert_not_called()
        self.assertEqual(self.progress.value(),110)
        release.set();self.until(lambda:self.host._cdj_worker is None)

    def test_real_cloud_wait_stays_planning_without_filename_count_or_false_progress(self):
        from soundbox import source_read_retry
        from soundbox.source_acquisition import acquire_source,SourceContract
        host=self.host;footer=self.real_footer()
        source=self.root/'Generated cloud waiting.wav';payload=b'Generated local source snapshot'
        source.write_bytes(payload)
        finish_capture=threading.Event();self.addCleanup(finish_capture.set)
        seen=[]
        original=host._on_device_phase_progress
        def observed(worker,stage,done,total,label):
            original(worker,stage,done,total,label)
            seen.append(stage)
        def hold_capture(_done):
            if not finish_capture.wait(3):raise RuntimeError('Source capture was not released')
        def work(release):
            retry=source_read_retry.ProviderReadRetry()
            if not retry.wait_after(OSError(81,'Generated provider readiness'),source):
                raise RuntimeError('Generated readiness retry was refused')
            with acquire_source(SourceContract(source),self.root/'staging',on_bytes=hold_capture) as captured:
                if captured.path.read_bytes()!=payload:raise RuntimeError('Capture changed bytes')
            phase_progress('iTunes planning',2,10,'Source ready')
            if not release.wait(3):raise RuntimeError('Cloud worker was not released')
        with mock.patch.object(source_read_retry,'is_cloud_storage_source',return_value=True),mock.patch.object(host,'_on_device_phase_progress',observed):
            _worker,release=self.start(work,owner_name='_stock_plan_worker',intent='plan')
            self.until(lambda:'Waiting for cloud source' in seen)
            self.assertEqual(host._pulse_word,'Planning iPod')
            self.assertTrue(host.status_count_label.isHidden());self.assertNotIn(source.name,host.status_label.text())
            self.assertEqual(host.progress.value(),0)
            self.until(lambda:'Acquiring source' in seen,timeout=5)
            self.assertEqual(host._pulse_word,'Planning iPod')
            self.assertTrue(host.status_count_label.isHidden());self.assertEqual(host.progress.value(),0)
            finish_capture.set();self.until(lambda:host.progress.value()==20)
            release.set();self.until(lambda:host._stock_plan_worker is None)
        self.assertEqual(source.read_bytes(),payload)
        self.assertFalse(list((self.root/'staging').iterdir()));footer.hide()

    def test_large_dual_plan_moves_on_first_check_then_waits_for_the_first_song(self):
        from desktop.device_progress import IpodExportProgress
        meter = IpodExportProgress(dual=True)
        total = 2437 * 2 + 4
        for done, expected in ((0, 0), (1, 10), (total // 2, 50), (total - 1, 99), (total, 100)):
            self.assertEqual(meter.observe('iPod planning', done, total, ''), 'Planning iPod')
            self.assertEqual(meter.value, expected)
        meter.begin_export()
        meter.observe('Checking iPod files', 1, 1, '')
        self.assertEqual(meter.value, 100)
        meter.observe('iPod song', 1, 2437, 'First.wav')
        self.assertEqual(meter.value, 110)

    def test_queued_job_metadata_cannot_consume_the_remaining_jobs_progress(self):
        from desktop.device_progress import IpodExportProgress
        progress=IpodExportProgress(dual=True)
        progress.configure_job(0,5,10)
        self.assertEqual(progress.observe('iPod planning',1,2,'Hidden.wav'),'Planning iPod')
        self.assertEqual(progress.value,25)
        progress.begin_export()
        progress.observe('iPod song',1,1,'First.wav')
        progress.observe('iPod song verified',1,1,'First.wav')
        progress.observe('iTunes cleanup',1,1,'')
        first=progress.value
        self.assertEqual(first,550)
        progress.configure_job(5,5,10)
        self.assertEqual(progress.observe('iPod planning',1,1,'Hidden second.wav'),'1/1 First.wav')
        self.assertEqual(progress.value,first)
        self.assertEqual(progress.observe('iPod song',1,1,'Second.wav'),'1/1 Second.wav')
        self.assertEqual(progress.value,first)
        progress.observe('iPod song work',1,2,'')
        self.assertGreater(progress.value,first);self.assertLess(progress.value,990)
        progress.observe('iPod song verified',1,1,'Second.wav')
        progress.observe('iTunes cleanup',1,1,'')
        self.assertEqual(progress.value,990)

    def test_late_dual_queue_addition_preserves_active_footer_and_budgets_remaining_work(self):
        from desktop.device_progress import IpodExportProgress
        from soundbox.library import Library,Playlist,Track
        h=self.host;footer=self.real_footer();dev=str(self.root)
        track=Track('one','One','', (self.root/'one.wav').as_uri())
        h.lib=Library({'one':track},[],self.root/'source.xml')
        h._merge_device_playlists=MainWindow._merge_device_playlists
        queued=Playlist('Queued',[],['one']*5,pid='queued')
        for preconfirmed in (False,True):
            with self.subTest(preconfirmed=preconfirmed):
                h._dual_sync_queue={};h._dual_batch_keys={'active'};h._dual_batch_names=['Active'] if preconfirmed else []
                h._dual_active_device=dev;h._dual_active_playlist_keys={'active'}
                h._dual_active_preconfirmed=preconfirmed;h._dual_active_track_total=5
                h._dual_batch_total_tracks=5 if preconfirmed else 0;h._dual_batch_done_tracks=0
                h._flash_status=mock.Mock()
                progress=IpodExportProgress(dual=True);progress.configure_job(0,5,5)
                progress.value=550;progress.exporting=True;progress.song=1;progress.total=1;progress.name='Active.wav'
                h._ipod_export_progress=progress;h._ipod_export_device=dev
                h._set_device_progress(550);h._set_status_text('1/1 Active.wav')
                self.assertEqual(MainWindow._queue_dual_ipod_playlists(h,dev,[queued]),1)
                self.assertEqual(h.progress.maximum(),1000)
                self.assertEqual(h.progress.value(),550)
                self.assertEqual(h.status_label.text(),'1/1 Active.wav')
                h._flash_status.assert_not_called()
                self.assertEqual((progress.job_weight,progress.batch_weight),(5,10))
                progress.observe('iTunes cleanup',1,1,'')
                self.assertEqual(progress.value,550)
        footer.hide()

    def test_completed_status_and_ready_timer_cannot_replace_successor_or_attention(self):
        host=self.host;footer=self.real_footer();callbacks=[]
        presentation=object();host._ipod_export_progress=presentation
        host._set_status_text('Finalizing')
        generation=host._status_generation
        with mock.patch('desktop.app.QTimer.singleShot',side_effect=lambda _ms,_context,callback:callbacks.append(callback)):
            MainWindow._complete_ipod_export_presentation(host,presentation,expected_generation=generation,attention=True)
            self.assertEqual(host.status_label.text(),'Finalizing');self.assertEqual(callbacks,[])
            self.assertIsNone(host._ipod_export_progress);self.assertTrue(host.progress.isHidden())
            host._ipod_export_progress=presentation
            MainWindow._complete_ipod_export_presentation(host,presentation,expected_generation=generation)
            self.assertEqual(host.status_label.text(),'Export Completed');self.assertEqual(len(callbacks),1)
            MainWindow._complete_ipod_export_presentation(host,presentation)
            self.assertEqual(len(callbacks),1)
            host._ipod_export_progress=object();host._start_pulse('Planning iPod')
            host._set_device_progress(20)
            MainWindow._complete_ipod_export_presentation(host,presentation)
            callbacks[0]()
            self.assertEqual(host._pulse_word,'Planning iPod');self.assertEqual(host.progress.value(),20)
            self.assertEqual(len(callbacks),1)
            current=host._ipod_export_progress
            MainWindow._complete_ipod_export_presentation(host,current)
            self.assertEqual(host.status_label.text(),'Export Completed')
            callbacks[-1]()
            self.assertEqual(host.status_label.text(),'Ready');self.assertTrue(host.progress.isHidden())
            host._ipod_export_progress=object();host.progress.setVisible(True)
            MainWindow._complete_ipod_export_presentation(host,host._ipod_export_progress)
            host._set_status_text('Unrelated newer notice')
            callbacks[-1]()
            self.assertEqual(host.status_label.text(),'Unrelated newer notice')
            self.assertTrue(host.progress.isHidden());self.assertIsNone(host._ipod_export_progress)
        footer.hide()
