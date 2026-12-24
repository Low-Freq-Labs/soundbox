"""Pending additions animate only uncertainty, preserving actual copy facts."""
from dataclasses import replace
import unittest

from PySide6.QtWidgets import QApplication

from desktop.export_session_presentation import ExportSessionPresentation, SessionProgressBar
from tests.test_export_session import session, accept, audio


class ExpandablePresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def owner(self):
        owner = session()
        accept(owner, 'first', ('one', 'two'))
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'), audio('two', 'two')))
        owner.start_asset('one', 'original.wav')
        owner.verify_asset('one')
        owner.start_asset('two', 'current.wav')
        return owner

    def test_first_selection_and_initial_planning_show_zero_percent_and_full_count(self):
        owner = session()
        accept(owner, 'first', tuple(str(i) for i in range(93)))
        bar = SessionProgressBar()
        self.addCleanup(bar.deleteLater)
        self.addCleanup(bar.close)
        bar.show()
        def check(count):
            bar.apply_snapshot(owner.snapshot())
            self.app.processEvents()
            self.assertEqual(bar.session_view.counter, f'0/{count}')
            self.assertEqual(bar.text(), '0%')
            self.assertEqual(bar.value(), 0)
            self.assertTrue(bar.isTextVisible())
            self.assertFalse(bar._timer.isActive())

        check(93)
        self.assertIsNotNone(owner.take_delta())
        check(93)
        accept(owner, 'second', tuple(str(i) for i in range(158)))
        check(251)

    def test_ipod_reused_songs_count_without_advancing_first_copy_or_pending_addition(self):
        owner = session()
        accept(owner, 'first', ('saved', 'new'))
        display = ExportSessionPresentation(native_ipod=True)
        owner.resolve_delta(owner.take_delta(), (audio('saved', 'saved', reused=True),
                            audio('new', 'new')), verified_ids=('saved',))
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.percent_text), ('1/2', '10%'))
        owner.start_asset('new', 'New.wav')
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.percent_text), ('2/2', '11%'))
        accept(owner, 'more', ('next',))
        display.update(owner.snapshot())
        self.assertTrue(display.view.uncertain)
        self.assertIsNone(display.view.value)
        owner.resolve_delta(owner.take_delta(), (audio('next', 'next'),))
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.percent_text), ('2/3', '11%'))
        owner.verify_asset('new')
        display.update(owner.snapshot())
        self.assertEqual(display.view.value, 525)

    def test_pending_addition_keeps_current_counter_filename_and_lowers_real_percent_after_admission(self):
        owner = self.owner()
        display = ExportSessionPresentation()
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.filename, display.view.value), ('2/2', 'current.wav', 500))
        accept(owner, 'Collection', ('one', 'two', 'three', 'four'))
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.filename), ('2/6', 'current.wav'))
        self.assertTrue(display.view.uncertain)
        self.assertIsNone(display.view.value)
        owner.resolve_delta(owner.take_delta(), (audio('three', 'three'), audio('four', 'four')))
        display.update(owner.snapshot())
        self.assertEqual((display.view.counter, display.view.value), ('2/4', 250))
        self.assertFalse(display.view.uncertain)

    def test_failed_delta_returns_to_admitted_count_without_cancelling_existing_work(self):
        owner = self.owner()
        accept(owner, 'later', ('three',))
        owner.reject_delta(owner.take_delta(), 'Missing new source')
        display = ExportSessionPresentation()
        display.update(owner.snapshot())
        self.assertEqual(display.view.counter, '2/2')
        self.assertEqual(display.view.percent_text, '50%')
        self.assertFalse(display.view.uncertain)
        self.assertEqual(display.view.errors, ('Missing new source',))

    def test_old_or_foreign_snapshots_cannot_replace_new_metrics(self):
        owner = self.owner()
        old = owner.snapshot()
        display = ExportSessionPresentation()
        accept(owner, 'later', ('three',))
        display.update(owner.snapshot())
        self.assertFalse(display.update(old))
        self.assertFalse(display.update(replace(old, operation_id='another-session')))
        self.assertEqual(display.view.counter, '2/3')

    def test_visible_only_arc_timer_never_advances_progress_or_song_counts(self):
        owner = self.owner()
        bar = SessionProgressBar()
        self.addCleanup(bar.deleteLater)
        self.addCleanup(bar.close)
        bar.resize(208, 18)
        bar.apply_snapshot(owner.snapshot())
        self.assertEqual(bar.value(), 500)
        accept(owner, 'later', ('three',))
        bar.apply_snapshot(owner.snapshot())
        self.assertFalse(bar._timer.isActive())
        bar.show()
        self.app.processEvents()
        self.assertTrue(bar._timer.isActive())
        facts = owner.snapshot()
        view = bar.session_view
        for _ in range(12):
            bar._advance_spinner()
        self.assertEqual(owner.snapshot(), facts)
        self.assertEqual(bar.session_view, view)
        self.assertEqual(bar.value(), 500)
        self.assertFalse(bar.grab().isNull())
        bar.hide()
        self.assertFalse(bar._timer.isActive())
        owner.resolve_delta(owner.take_delta(), (audio('three', 'three'),))
        bar.apply_snapshot(owner.snapshot())
        bar.show()
        self.app.processEvents()
        self.assertFalse(bar._timer.isActive())
        self.assertTrue(bar.isTextVisible())

    def test_synchronous_progress_callback_cannot_overwrite_new_pending_addition_view(self):
        owner = self.owner()
        bar = SessionProgressBar()
        self.addCleanup(bar.deleteLater)
        self.addCleanup(bar.close)
        bar.resize(208, 18)
        bar.show()
        self.app.processEvents()
        snapshots = []

        def admit_while_progress_delivers(_value):
            accept(owner, 'later', ('three',))
            snapshots.append(owner.snapshot())
            bar.apply_snapshot(snapshots[-1])

        bar.valueChanged.connect(admit_while_progress_delivers)
        bar.apply_snapshot(owner.snapshot())
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(bar.session_view.counter, '2/3')
        self.assertEqual(bar.session_view.filename, 'current.wav')
        self.assertTrue(bar.session_view.uncertain)
        self.assertFalse(bar.isTextVisible())
        self.assertEqual(bar.format(), '')
        self.assertEqual(bar.accessibleDescription(), 'Planning additional songs')
        self.assertTrue(bar._timer.isActive())
