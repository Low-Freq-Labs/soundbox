"""Accepted Collection removal leaves every generated original/sidecar untouched."""
from copy import deepcopy
from contextlib import contextmanager,ExitStack
import builtins
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from soundbox import rekordbox_removal_store as store,rekordbox_removal_plan as planner,rekordbox_db
from soundbox.library import Library,Track
from soundbox.native_ack import pending_acks
from soundbox.state_repository import StateRepository
from soundbox import source_truth
from soundbox.rekordbox_write import _connect,ConflictError,RecoveryRequired
from tests import test_removal_store as fixtures


class NativeOnlyRemoval(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.RemovalStore();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.writer=self.case.writer;self.entry=self.case.entry

    def prepare(self):return self.writer.prepare([self.entry],native_only=True)
    def apply(self,review):return self.case.apply(review)

    def untouched(self):
        return {str(path):(path.read_bytes(),path.stat().st_ino,path.stat().st_mtime_ns,path.stat().st_ctime_ns)
                for path in (self.case.audio,self.case.resource)}

    def deny_file_disposal(self):
        for name in ('_audio_regular','acquire_source'):
            self.enterContext(mock.patch.object(store,name,side_effect=AssertionError('Native-only removal must not open audio')))
        for name in ('get','set','remove'):
            self.enterContext(mock.patch.object(store.xattrs,name,side_effect=AssertionError('Native-only removal must not touch xattrs')))
        self.enterContext(mock.patch.object(self.writer,'_guard_trash',side_effect=AssertionError('Native-only removal must not access Trash')))
        self.writer.trash=None

    @contextmanager
    def forbid_asset_io(self):
        """Reject actual filesystem access, including a harmless stat/scan."""
        audio=str(self.case.audio);share=str(self.case.source/'share');trash=str(self.case.trash)
        def guard(original,name):
            def checked(path,*args,**kwargs):
                if isinstance(path,(str,bytes,os.PathLike)):
                    value=os.fsdecode(path)
                    protected=(value==audio or any(value==root or value.startswith(root+'/') for root in (share,trash)))
                    if name in ('scandir','listdir') and value==str(self.case.root):protected=True
                    if protected:raise AssertionError('Native-only asset I/O: '+name+' '+value)
                return original(path,*args,**kwargs)
            return checked
        with ExitStack() as stack:
            for owner,names in ((os,('open','stat','lstat','scandir','listdir','unlink','remove','rename','replace')),
                                (builtins,('open',)),(io,('open',))):
                for name in names:stack.enter_context(mock.patch.object(owner,name,guard(getattr(owner,name),name)))
            yield

    def test_native_only_commit_preserves_audio_resources_and_never_uses_file_disposal(self):
        self.deny_file_disposal();before=self.untouched();state=self.case.state()
        with self.forbid_asset_io():review=self.prepare()
        plan=review['plan']
        self.assertTrue(plan['native_only'])
        for name in ('audio','resources','missing','missing_proofs','retained'):self.assertFalse(plan[name])
        self.assertTrue(plan['selections'][0]['keep_file'])
        self.assertEqual(self.case.state(),state);self.assertEqual(self.untouched(),before)
        with self.forbid_asset_io():
            result=self.apply(review)
            self.assertEqual(self.writer.verify_removed(review['folder'],review['sha256'],store.confirmation(plan)),result)
            self.assertEqual(self.apply(review),result)
        self.assertTrue(result['native_only']);self.assertEqual(result['trash'],{})
        self.assertEqual(self.untouched(),before);self.assertEqual(list(self.case.trash.iterdir()),[])
        after=self.case.state()
        self.assertEqual(after['tables']['unknown_table'],state['tables']['unknown_table'])
        conn=_connect(self.writer.database,readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT rb_local_deleted FROM djmdContent WHERE ID='1'").fetchone(),(1,))
            self.assertEqual(conn.execute("SELECT TrackNo FROM djmdSongPlaylist WHERE ContentID='9'").fetchone(),(7,))
            self.assertEqual(conn.execute("SELECT TrackNo FROM djmdSongHistory WHERE ContentID='9'").fetchone(),(7,))
        finally:conn.close()

    def _confirmed(self, *, native_only=True):
        review = self.prepare() if native_only else self.case.prepare()
        repo = StateRepository(self.writer.data_root/'library.json')
        job = dict(folder=review['folder'], sha256=review['sha256'],
                   selection_sha256=store.confirmation(review['plan']), source=str(self.writer.database),
                   library_id='123', ids=[self.entry['id']], error='', native_only=native_only)
        repo.save({'settings': {'graveyard_delete_intent': job}})
        return review, repo, job

    def _acknowledge(self, repo, job, ticket):
        scope = dict(source=job['source'], kind='rekordbox-db', library_id=job['library_id'])
        settings = {source_truth.CURATION: {'active': {'scope': scope, 'pins': {}}}}
        repo.save({'settings': settings, 'hidden_tracks': {job['ids'][0]: ''}}, native_acks=(ticket,))

    def _retirement(self):
        self.deny_file_disposal()
        _, repo, job = self._confirmed()
        args = job['folder'], job['sha256'], job['selection_sha256']
        self.writer.apply(*args, intent=job)
        ticket = self.writer.acknowledgement(job, self.writer.verify_removed(*args))
        self._acknowledge(repo, job, ticket)
        self.assertEqual(pending_acks(repo), (ticket,))
        return Path(job['folder']), repo, ticket

    def _refuse_reactivated_selection(self, key):
        with self.forbid_asset_io():
            folder, repo, ticket = self._retirement()
            inode = self.writer.database.stat().st_ino
            evidence = {p: p.read_bytes() for p in folder.iterdir()}
            conn = _connect(self.writer.database)
            try:
                conn.execute("UPDATE djmdContent SET ID=?,rb_local_deleted=0 WHERE UUID=?",
                             (key, fixtures.UUID))
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(self.writer.database.stat().st_ino, inode)
            with self.assertRaises(RecoveryRequired):
                store.retire_native_ack(StateRepository(repo.path), ticket)
            self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)
            self.assertEqual(pending_acks(repo), (ticket,))

    def test_retirement_rechecks_restored_id(self):
        self._refuse_reactivated_selection('1')

    def test_retirement_rechecks_restored_uuid_under_different_id(self):
        self._refuse_reactivated_selection('99')

    def test_retirement_refuses_native_drift_after_snapshot(self):
        from soundbox import native_ack
        with self.forbid_asset_io():
            folder, repo, ticket = self._retirement()
            original = native_ack.retire_ack

            def drift(*args, **kwargs):
                conn = _connect(self.writer.database)
                try:
                    conn.execute("UPDATE djmdContent SET rb_local_deleted=0 WHERE ID='1'")
                    conn.commit()
                finally:
                    conn.close()
                return original(*args, **kwargs)

            with mock.patch.object(native_ack, 'retire_ack', drift), self.assertRaises(RecoveryRequired):
                store.retire_native_ack(repo, ticket)
            self.assertTrue((folder/'before.db').is_file())
            self.assertEqual(pending_acks(repo), (ticket,))

    def test_interrupted_retirement_rechecks_hidden_selection_until_payloads_gone(self):
        from soundbox.state_io import StateChangedError
        with self.forbid_asset_io():
            folder, repo, ticket = self._retirement()
            unlink = os.unlink

            def interrupt(name, **kwargs):
                if name == 'progress.json':
                    raise OSError('interrupted receipt cleanup')
                return unlink(name, **kwargs)

            with mock.patch.object(os, 'unlink', interrupt), self.assertRaisesRegex(OSError, 'receipt cleanup'):
                store.retire_native_ack(repo, ticket)
            self.assertTrue((folder/'result.json').is_file())
            remaining = {p: p.read_bytes() for p in folder.iterdir()}
            repo.save({'hidden_tracks': {}})
            with self.assertRaises(StateChangedError):
                store.retire_native_ack(StateRepository(repo.path), ticket)
            self.assertIn(folder/'plan.json', remaining)
            self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, remaining)
            self.assertEqual(pending_acks(repo), (ticket,))
            repo.save({'hidden_tracks': {'1': ''}})
            store.retire_native_ack(StateRepository(repo.path), ticket)
            self.assertFalse(folder.exists())
            self.assertFalse(pending_acks(repo))

    def test_current_removal_pair_waits_for_verified_durable_ack_then_retires(self):
        self.deny_file_disposal()
        before = self.untouched()
        with self.forbid_asset_io():
            review, repo, job = self._confirmed()
            folder = Path(job['folder'])
            self.writer.apply(job['folder'], job['sha256'], job['selection_sha256'], intent=job)
            fresh = store.RemovalStore(self.case.authority, self.writer.data_root)
            result = fresh.verify_removed(job['folder'], job['sha256'], job['selection_sha256'])
            ticket = fresh.acknowledgement(job, result)
            self.assertIsNotNone(ticket)
            self.assertFalse(pending_acks(repo))
            self.assertTrue((folder/'before.db').is_file())
            self._acknowledge(repo, job, ticket)
            self.assertTrue((folder/'after.db').is_file())
            repo = StateRepository(repo.path)
            self.assertEqual(pending_acks(repo), (ticket,))
            store.retire_native_ack(repo, ticket)
            self.assertFalse(folder.exists())
            self.assertFalse(pending_acks(repo))
            with self.assertRaises(RecoveryRequired):
                self.writer.apply(job['folder'], job['sha256'], job['selection_sha256'], intent=job)
        self.assertEqual(self.untouched(), before)

    def test_verified_collection_readback_and_host_save_preserve_proof_across_retry(self):
        from dataclasses import replace
        from desktop.removal import KEY, RemovalController

        self.deny_file_disposal()
        before = self.untouched()
        review, repo, job = self._confirmed()
        folder = Path(job['folder'])
        library = Library({}, [], self.writer.database, source_kind='rekordbox-db', source_library_id='123')
        window = SimpleNamespace(settings={KEY: job}, lib=library, hidden=set(), hidden_dates={},
                                 player_bar=SimpleNamespace(current_track=lambda: None))
        controller = SimpleNamespace(factory=None, window=window, closing=True,
                                     _set_phase=lambda message: None, _clear_phase=lambda: None,
                                     schedule=lambda: None, _fail=mock.Mock())
        controller._retains = lambda current: RemovalController._retains(controller, current)
        self.writer.apply(job['folder'], job['sha256'], job['selection_sha256'], intent=job)
        result = RemovalController._collection_readback(
            self.writer, review['plan'], job, lambda _: library, self.writer.data_root, repo.area, library)
        verified = RemovalController._with_ack(controller, self.writer, job, result)
        ticket, = verified['native_acks']
        window._save_verified_state = mock.Mock(return_value=False)
        RemovalController.acknowledge(controller, job, verified)
        window._save_verified_state.assert_called_once_with(library, native_acks=(ticket,))
        self.assertEqual(window.settings[KEY], job)
        self.assertFalse(pending_acks(repo))
        self.assertTrue((folder/'before.db').exists())

        def save(fresh, *, native_acks):
            self.assertIs(fresh, library)
            self.assertNotIn(KEY, window.settings)
            self.assertEqual(window.hidden, set(job['ids']))
            window.settings[source_truth.CURATION] = {'active': {'scope': source_truth.scope(fresh), 'pins': {}}}
            repo.save({'settings': window.settings, 'hidden_tracks': window.hidden_dates}, native_acks=native_acks)
            return True

        window._save_verified_state = save
        RemovalController.acknowledge(controller, job, verified)
        repo = StateRepository(repo.path)
        self.assertEqual(pending_acks(repo), (ticket,))
        with self.assertRaises(RecoveryRequired):
            store.retire_native_ack(repo, replace(ticket, queue_id='rolled-back'))
        self.assertTrue((folder/'before.db').exists())
        self.assertEqual(pending_acks(repo), (ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(folder.exists())
        self.assertEqual(self.untouched(), before)

    def test_substituted_removal_snapshot_preserves_the_entire_recovery_set(self):
        self.deny_file_disposal()
        review, repo, job = self._confirmed()
        self.apply(review)
        result = self.writer.verify_removed(job['folder'], job['sha256'], job['selection_sha256'])
        ticket = self.writer.acknowledgement(job, result)
        self._acknowledge(repo, job, ticket)
        folder = Path(job['folder'])
        backup = folder/'before.db'
        original = backup.rename(folder.parent/'retained')
        backup.write_bytes(original.read_bytes())
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()}
        with self.assertRaises(RecoveryRequired):
            store.retire_native_ack(repo, ticket)
        self.assertEqual(pending_acks(repo), (ticket,))
        self.assertEqual({p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()}, before)

    def test_rollback_replacement_requires_durable_successor_and_fresh_before_state(self):
        self.deny_file_disposal()
        before = self.untouched()
        review, repo, job = self._confirmed()
        for _ in range(2):
            def interrupt(phase):
                if phase == 'sql':
                    raise RuntimeError('interrupted before commit')

            with mock.patch.object(store, '_fault', interrupt), self.assertRaisesRegex(RuntimeError, 'before commit'):
                self.apply(review)
            self.writer.recover()
            ticket = self.writer.acknowledgement(job, renewed=True)
            self.assertEqual(ticket.queue_id, 'rolled-back')
            previous = Path(job['folder'])
            self.assertTrue((previous/'before.db').is_file())
            self.assertFalse(pending_acks(repo))
            review = self.prepare()
            job = {**job, 'folder': review['folder'], 'sha256': review['sha256'],
                   'selection_sha256': store.confirmation(review['plan'])}
            repo.save({'settings': {'graveyard_delete_intent': job}}, native_acks=(ticket,))
            store.retire_native_ack(repo, ticket)
            self.assertFalse(previous.exists())
            self.assertFalse(pending_acks(repo))
            self.assertTrue((Path(job['folder'])/'after.db').is_file())
        self.assertEqual(self.untouched(), before)

    def _renewed_removal(self, *, native_only=True):
        if native_only:
            self.deny_file_disposal()
        review, repo, job = self._confirmed(native_only=native_only)

        def interrupt(phase):
            if phase == 'sql':
                raise RuntimeError('interrupted before commit')

        with mock.patch.object(store, '_fault', interrupt), self.assertRaisesRegex(RuntimeError, 'before commit'):
            self.apply(review)
        self.writer.recover()
        ticket = self.writer.acknowledgement(job, renewed=True)
        replacement = self.prepare() if native_only else self.case.prepare()
        successor = {**job, 'folder': replacement['folder'], 'sha256': replacement['sha256'],
                     'selection_sha256': store.confirmation(replacement['plan'])}
        repo.save({'settings': {'graveyard_delete_intent': successor}}, native_acks=(ticket,))
        self.assertEqual(pending_acks(repo), (ticket,))
        return Path(job['folder']), repo, ticket, successor

    def _refuse_rollback_cleanup(self, sql, *, resume=False, after_snapshot=False):
        from soundbox import native_ack
        folder, repo, ticket, _ = self._renewed_removal()
        if resume:
            unlink = os.unlink

            def cut(name, **kwargs):
                if name == 'before.db':
                    raise OSError('paused cleanup')
                return unlink(name, **kwargs)

            with mock.patch.object(os, 'unlink', cut), self.assertRaisesRegex(OSError, 'paused cleanup'):
                store.retire_native_ack(repo, ticket)
            self.assertFalse((folder/'after.db').exists())
            self.assertTrue((folder/'before.db').is_file())
        evidence = {p: p.read_bytes() for p in folder.iterdir()}
        stat = self.writer.database.stat()

        def mutate():
            conn = _connect(self.writer.database)
            try:
                conn.execute(sql)
                if sql.startswith('UPDATE'):
                    self.assertEqual(conn.execute('SELECT changes()').fetchone()[0], 1)
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(self.writer.database.stat().st_ino, stat.st_ino)

        original = native_ack.retire_ack

        def drift(*args, **kwargs):
            if after_snapshot:
                mutate()
            return original(*args, **kwargs)

        if not after_snapshot:
            mutate()
        with mock.patch.object(native_ack, 'retire_ack', drift), self.assertRaises(RecoveryRequired):
            store.retire_native_ack(StateRepository(repo.path), ticket)
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)
        self.assertEqual(pending_acks(repo), (ticket,))

    def test_renewed_removal_refuses_changed_selection(self):
        self._refuse_rollback_cleanup("UPDATE djmdContent SET Title='changed' WHERE ID='1'")

    def test_renewed_removal_rechecks_affected_row_on_resume(self):
        self._refuse_rollback_cleanup("UPDATE djmdCue SET updated_at='later' WHERE ContentID='1'", resume=True)

    def test_renewed_removal_refuses_schema_change(self):
        self._refuse_rollback_cleanup('CREATE TABLE unrelated(id INTEGER)')

    def test_renewed_removal_refuses_drift_after_snapshot(self):
        self._refuse_rollback_cleanup("UPDATE djmdContent SET Title='changed' WHERE ID='1'", after_snapshot=True)

    def test_renewed_removal_preserves_prior_proof_after_successor_commit(self):
        folder, repo, ticket, successor = self._renewed_removal()
        args = successor['folder'], successor['sha256'], successor['selection_sha256']
        self.writer.apply(*args, intent=successor)
        current = self.writer.acknowledgement(successor, self.writer.verify_removed(*args))
        self._acknowledge(repo, successor, current)
        evidence = {p: p.read_bytes() for p in folder.iterdir()}
        with self.assertRaises(RecoveryRequired):
            store.retire_native_ack(StateRepository(repo.path), ticket)
        store.retire_native_ack(StateRepository(repo.path), current)
        self.assertFalse(Path(successor['folder']).exists())
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)
        self.assertEqual(pending_acks(repo), (ticket,))

    def test_renewed_removal_refuses_ambiguous_uuid(self):
        self._refuse_rollback_cleanup("INSERT INTO djmdContent(ID,UUID,rb_local_deleted) "
                                      "SELECT 'another',UUID,0 FROM djmdContent WHERE ID='1'")

    def test_renewed_removal_refuses_changed_xml(self):
        with self.forbid_asset_io():
            folder, repo, ticket, _ = self._renewed_removal()
            evidence = {p: p.read_bytes() for p in folder.iterdir()}
            self.writer.xml.write_bytes(b'<changed/>')
            with self.assertRaises(RecoveryRequired):
                store.retire_native_ack(StateRepository(repo.path), ticket)
            self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)
            self.assertEqual(pending_acks(repo), (ticket,))

    def test_renewed_removal_refuses_changed_resource(self):
        folder, repo, ticket, _ = self._renewed_removal(native_only=False)
        original = self.case.resource.read_bytes()
        evidence = {p: p.read_bytes() for p in folder.iterdir()}
        self.assertEqual(evidence[folder/'resource-0'], original)
        self.case.resource.write_bytes(b'changed')
        with self.assertRaises(RecoveryRequired):
            store.retire_native_ack(StateRepository(repo.path), ticket)
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)
        self.assertEqual(pending_acks(repo), (ticket,))
        self.case.resource.write_bytes(original)
        store.retire_native_ack(StateRepository(repo.path), ticket)
        self.assertFalse(folder.exists())
        self.assertFalse(pending_acks(repo))

    def test_unresolved_review_does_not_issue_a_rollback_ticket(self):
        self.deny_file_disposal()
        review, repo, job = self._confirmed()
        folder = Path(job['folder'])
        before = {p: p.read_bytes() for p in folder.iterdir()}
        with self.assertRaises(RecoveryRequired):
            self.writer.acknowledgement(job, renewed=True)
        self.assertFalse(pending_acks(repo))
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, before)

    def test_historical_review_cannot_be_adopted_as_new_disposable_recovery(self):
        self.deny_file_disposal()
        review = self.prepare()
        folder = Path(review['folder'])
        review['plan'].pop('archive_format', None)
        (folder/'plan.json').write_bytes(store._json(review['plan']))
        review['sha256'] = store._sha(folder/'plan.json')
        before = {p: p.read_bytes() for p in folder.iterdir()}
        with self.assertRaises(RecoveryRequired):
            self.writer.discard_unstarted(folder, review['sha256'])
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, before)
        with self.assertRaises(RecoveryRequired):
            self.apply(review)
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, before)

    def test_unreadable_recovery_markers_and_wal_are_not_missing_files(self):
        root = self.writer.data_root
        resource = {'path': str(root/'generated-resource')}
        plan = dict(operation_id='generated', recovery_parents={resource['path']: store._entity(root.stat())})
        marker, _ = self.writer._resource_restore_names(root, resource, plan)
        probes = (
            (self.writer.database.with_name('master.db-wal'), self.writer._wal_epoch),
            (root/'xml-recovery.json', lambda: self.writer._xml_marker(root, plan)),
            (marker, lambda: self.writer._resource_restore_view(root, resource, plan)),
        )
        for target, probe in probes:
            with self.subTest(target=target.name):
                self.assertIsNone(probe())
                failed = False

                def inject_once(original):
                    def check(path, **kwargs):
                        nonlocal failed
                        if path == target and not failed:
                            failed = True
                            raise OSError(errno.EIO, 'unreadable removal evidence')
                        return original(path, **kwargs)
                    return check

                with (mock.patch.object(os, 'stat', inject_once(os.stat)),
                      mock.patch.object(os, 'lstat', inject_once(os.lstat)),
                      self.assertRaisesRegex(OSError, 'unreadable removal evidence')):
                    probe()
                self.assertTrue(failed)
                self.assertIsNone(probe())

    def test_native_only_uses_the_identical_accepted_native_plan_as_disposal(self):
        build=store.planner.build
        def fixed(*args,**kwargs):
            kwargs.setdefault('timestamp','2026-11-13 12:00:00.000 +00:00')
            kwargs.setdefault('xml_clocks',{'2':[1000]})
            return build(*args,**kwargs)
        with mock.patch.object(store.planner,'build',side_effect=fixed):
            native=self.prepare()['plan'];disposal=self.case.prepare()['plan']
        self.assertEqual(native['changes'],disposal['changes'])
        self.assertEqual(native['payloads']['before.xml'],disposal['payloads']['before.xml'])
        self.assertEqual(native['payloads']['after.xml'],disposal['payloads']['after.xml'])
        self.assertNotEqual(store.confirmation(native),store.confirmation(disposal))

    def test_unavailable_audio_path_is_not_opened_or_required_for_native_only_removal(self):
        raw='/synthetic/unavailable/selected-song.wav'
        conn=_connect(self.writer.database)
        try:conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='1'",(raw,))
        finally:conn.close()
        self.entry={**self.entry,'path':raw,'canonical':raw}
        self.deny_file_disposal();before=self.untouched()
        result=self.apply(self.prepare())
        self.assertTrue(result['native_only']);self.assertEqual(self.untouched(),before)

    def test_source_or_selection_identity_drift_never_changes_any_file(self):
        before=self.untouched()
        for field,value in (('path','/synthetic/other.wav'),('native',dict(uuid='00000000-0000-4000-8000-000000000099'))):
            with self.subTest(field=field):
                with self.assertRaises(ConflictError):self.writer.prepare([{**self.entry,field:value}],native_only=True)
        review=self.prepare()
        conn=_connect(self.writer.database)
        try:conn.execute("UPDATE djmdContent SET UUID=? WHERE ID='1'",('00000000-0000-4000-8000-000000000099',))
        finally:conn.close()
        with self.assertRaises(ConflictError):self.apply(review)
        self.assertEqual(self.untouched(),before)

    def test_native_only_recovery_never_moves_audio_or_restores_native_sidecars(self):
        self.deny_file_disposal();before=self.untouched();state=self.case.state()
        for boundary in ('journal','xml','sql','commit'):
            with self.subTest(boundary=boundary):
                review=self.prepare()
                def fail(phase):
                    if phase==boundary:raise RuntimeError('Simulated source transaction interruption')
                with mock.patch.object(store,'_fault',side_effect=fail):
                    with self.assertRaisesRegex(RuntimeError,'Simulated'):self.apply(review)
                if self.writer.journal.exists():self.writer.recover()
                self.assertEqual(self.untouched(),before)
                result=json.loads((Path(review['folder'])/'result.json').read_bytes())
                self.assertTrue(result['native_only'])
                self.assertEqual(result['outcome'],'committed' if boundary=='commit' else 'rolled-back')
                if boundary!='commit':self.assertEqual(self.case.state(),state)
                else:self.assertEqual(self.apply(review),result)
                self.assertFalse(self.writer.journal.exists())

    def test_native_only_plan_rejects_any_injected_file_phase(self):
        review=self.prepare();path=Path(review['folder'])/'plan.json';plan=deepcopy(review['plan'])
        plan['audio']=[dict(path=str(self.case.audio),size=self.case.audio.stat().st_size,sha256='0'*64)]
        path.write_text(json.dumps(plan));review['sha256']=hashlib.sha256(path.read_bytes()).hexdigest();review['plan']=plan
        before=self.untouched()
        with self.assertRaisesRegex(RecoveryRequired,'Native-only removal contains file disposal'):self.apply(review)
        self.assertEqual(self.untouched(),before)

    def test_committed_readback_refuses_replaced_native_identity_without_asset_io(self):
        review=self.prepare();self.apply(review)
        conn=_connect(self.writer.database)
        try:conn.execute("UPDATE djmdContent SET UUID=? WHERE ID='1'",('00000000-0000-4000-8000-000000000099',))
        finally:conn.close()
        with self.forbid_asset_io(),self.assertRaisesRegex(ConflictError,'restored or replaced'):
            self.writer.verify_removed(review['folder'],review['sha256'],store.confirmation(review['plan']))


class CollectionSelection(unittest.TestCase):
    def test_capture_reads_selected_scalars_without_traversing_the_library_or_filesystem(self):
        class SelectedOnly(dict):
            def values(self):raise AssertionError('No full Collection scan')
            def items(self):raise AssertionError('No full Collection scan')
            def __iter__(self):raise AssertionError('No full Collection scan')
        track=Track('local','Title','Artist','file:///unavailable/song.wav',source_native_id='1',source_uuid=fixtures.UUID,
                    source_native_path='/exact/native/song.wav')
        library=Library(SelectedOnly(local=track),[],Path('/synthetic/master.db'),
                        source_kind='rekordbox-db',source_library_id='123')
        with (mock.patch.object(Path,'stat',side_effect=AssertionError('No filesystem inspection')),
                mock.patch.object(Path,'resolve',side_effect=AssertionError('No filesystem inspection'))):
            captured=planner.collection_selection(library,['local'])
        self.assertEqual(captured['entries'],[dict(id='local',native_id='1',native=dict(uuid=fixtures.UUID),
            path='/exact/native/song.wav',local_path='/unavailable/song.wav',display=dict(title='Title',artist='Artist'))])

    def test_real_encrypted_reader_db_only_mode_never_inspects_any_media_path(self):
        from pyrekordbox.db6 import tables
        from sqlalchemy import Integer,Float
        from sqlalchemy.dialects import sqlite
        from sqlalchemy.schema import CreateTable
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'master.db';audio=root/'unavailable/song.wav'
            conn=_connect(source,create=True)
            try:
                for table in tables.Base.metadata.sorted_tables:
                    conn.execute(str(CreateTable(table).compile(dialect=sqlite.dialect())))
                def insert(table,**values):
                    row={column.name:(0 if isinstance(column.type,(Integer,Float)) else '')
                         for column in table.__table__.columns if not column.nullable}
                    row.update(created_at='2026-11-13 00:00:00.000 +00:00',updated_at='2026-11-13 00:00:00.000 +00:00',**values)
                    conn.execute('INSERT INTO "'+table.__tablename__+'" ('+','.join('"'+key+'"' for key in row)
                                 +') VALUES ('+','.join('?' for _ in row)+')',tuple(row.values()))
                insert(tables.DjmdProperty,DBID='synthetic-reader',DBVersion='6000')
                insert(tables.DjmdContent,ID='1',UUID=fixtures.UUID,Title='Kept',FileType=1,FolderPath=str(audio),
                       AnalysisDataPath='/PIONEER/USBANLZ/test/ANLZ0000.DAT')
                insert(tables.DjmdContent,ID='2',UUID='00000000-0000-4000-8000-000000000002',Title='Deleted',
                       FileType=1,FolderPath=str(audio),rb_local_deleted=1)
            finally:conn.close()
            guard=SimpleNamespace(case=SimpleNamespace(audio=audio,source=root,trash=root/'trash',root=root))
            before=source.read_bytes()
            from tests.support.native_fixture_reader import fixture_database
            with fixture_database(root, source), NativeOnlyRemoval.forbid_asset_io(guard):
                library=rekordbox_db.load_live(source,resolve_media_paths=False)
            self.assertEqual(source.read_bytes(),before)
            self.assertEqual(list(library.tracks_by_id),['1']);self.assertEqual(library.source_library_id,'synthetic-reader')
            track=library.tracks_by_id['1']
            self.assertEqual((str(track.path),track.source_native_path),(str(audio),''))
            self.assertEqual(track.source_analysis_path,str(root/'share/PIONEER/USBANLZ/test/ANLZ0000.DAT'))


if __name__=='__main__':unittest.main()
