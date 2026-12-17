"""Successor additions stage only new inputs against a frozen future predecessor."""
from copy import deepcopy
import unittest
from unittest import mock

from soundbox import cdj_export,cdj_transaction as tx
from soundbox.cdj_usb import read_library
from soundbox.library import Playlist
from tests import test_cdj_integration as builders


class CdjExportDeltas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):builders.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case=case=builders.CdjIntegrationTests();case.setUp();self.addCleanup(case.doCleanups)
        self.base=case.selected([case.playlist])
        case.extra_track('18')
        self.addition=Playlist('Added',['Folder'],keys=['17','18','17'],pid='added')
        case.lib.playlists.append(self.addition)

    def extend(self,*,calls=None):
        case=self.case
        def captured(_library,tracks,**_kwargs):
            identities={int(track.track_id) for track in tracks}
            if calls is not None:calls.append(identities)
            self.assertNotIn(17,identities,'Addition recaptured an already admitted source row')
            value=deepcopy(case.request)
            value['tracks']=[row for row in value['tracks'] if row['id'] in identities]
            value['track_extras']=[row for row in value['track_extras'] if row['source_id'] in identities]
            return value
        def no_target_metadata(session,path,*args,**kwargs):
            self.fail('Addition reopened target metadata: '+str(path))
        from soundbox import cdj_incremental
        library_reader=cdj_incremental.read_library
        def local_only(target,*args,**kwargs):
            if str(target)==str(case.target):self.fail('Addition scanned device catalog')
            return library_reader(target,*args,**kwargs)
        epoch=cdj_incremental.source_epoch
        old=str(case.lib.tracks_by_id['17'].path)
        def only_new(path):
            if str(path)==old:self.fail('Addition restatted the already captured source audio')
            return epoch(path)
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=captured), \
                mock.patch.object(tx.CdjSession,'read_optional',no_target_metadata), \
                mock.patch('soundbox.cdj_incremental.read_library',side_effect=local_only), \
                mock.patch('soundbox.cdj_export.read_library',side_effect=local_only), \
                mock.patch.object(cdj_incremental,'source_epoch',side_effect=only_new):
            plan=cdj_export.extend_export(self.base,case.lib,[self.addition])
        case.plans.append(plan)
        return plan

    def test_stage_before_base_success_then_publish_delta_with_one_new_audio(self):
        calls=[];delta=self.extend(calls=calls)
        self.assertEqual(calls,[{18},{18}])
        audio=[change for change in delta.changes if change.path.startswith('Contents/') and change.new_sha256]
        self.assertEqual(len(audio),1)
        with self.assertRaisesRegex(ValueError,'manifest changed'):
            tx.commit(delta)
        tx.commit(self.base);tx.commit(delta)
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual({song.source_id for song in native.songs},{'17','18'})
        self.assertEqual(len(next(row for row in native.playlists if row.title=='Added').entries),3)
        self.assertEqual(len(next(row for row in native.playlists if row.title==self.case.playlist.name).entries),2)

    def test_changed_predecessor_refuses_before_addition_writes(self):
        delta=self.extend();tx.commit(self.base)
        manifest=self.case.target/tx.MANIFEST
        before=manifest.read_bytes();manifest.write_bytes(before+b' ')
        with self.assertRaisesRegex(ValueError,'manifest changed'):tx.commit(delta)
        self.assertEqual(manifest.read_bytes(),before+b' ')
        self.assertFalse(any((self.case.target/change.path).exists() for change in delta.changes
                             if change.path.startswith('Contents/') and change.old_sha256 is None))

    def test_replaced_prior_source_identity_refuses_instead_of_reusing_its_metadata(self):
        self.case.lib.tracks_by_id['17'].source_uuid='replacement-uuid'
        with self.assertRaisesRegex(ValueError,'already admitted.*identity changed'):
            cdj_export.extend_export(self.base,self.case.lib,[self.addition])

    def test_delta_prepares_while_base_writer_owns_pending_journal_and_survives_base_close(self):
        from threading import Event,Thread
        entered=Event();release=Event();results=[]
        self.addCleanup(release.set)
        def progress(done,_total,label):
            if done and label.startswith('Contents/') and not entered.is_set():
                entered.set()
                if not release.wait(5):raise AssertionError('Generated predecessor writer was not released')
        def run():
            try:results.append(tx.commit(self.base,on_progress=progress))
            except BaseException as error:results.append(error)
        thread=Thread(target=run);thread.start()
        try:
            self.assertTrue(entered.wait(3))
            self.assertTrue((self.case.target/tx.JOURNAL).is_file())
            calls=[];delta=self.extend(calls=calls)
            self.assertEqual(calls,[{18},{18}])
        finally:
            release.set();thread.join(6);self.assertFalse(thread.is_alive())
        self.assertEqual(len(results),1);self.assertNotIsInstance(results[0],BaseException)
        self.base.close()
        tx.commit(delta)
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual({song.source_id for song in native.songs},{'17','18'})
