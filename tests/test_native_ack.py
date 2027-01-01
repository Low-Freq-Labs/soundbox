"""Positive local native-write acknowledgements with generated state only."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from soundbox import backup, state_io
from soundbox.native_ack import NativeAck, pending_acks, pending_document, retire_ack
from soundbox.state_repository import StateRepository, read_state

KEY = 'native_analysis_jobs'
DONE = 'native_analysis_published'


class NativeAcknowledgement(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.path = self.root / 'current/library.json'
        self.repo = StateRepository(self.path)
        self.ack = NativeAck('analysis', str(self.root / 'generated.db'), '1', 'job', '1'*64,
                             completion_key='source-bound:' + 'a'*64, completion_digest='b'*64,
                             source_file_id=(3, 4))
        self.job = dict(source=self.ack.source, library_id='1', id='job')
        self.original = {'settings': {KEY: [self.job]}}
        self.final = {'settings': {KEY: [], DONE: {self.ack.completion_key: self.ack.completion_digest}}}
        self.repo.save(self.original)

    def commit(self):
        self.repo.save(self.final, native_acks=(self.ack,))

    def test_no_ticket_without_exact_queue_delta(self):
        for ack in (replace(self.ack, source='/other'), replace(self.ack, operation_id='other'),
                    replace(self.ack, completion_digest='c'*64), replace(self.ack, source_file_id=None)):
            with self.subTest(ack=ack), self.assertRaises(state_io.StateChangedError):
                self.repo.save(self.final, native_acks=(ack,))
        for document in (self.original, {'custom': {'unrelated': []}}, {'settings': {KEY: []}}):
            with self.assertRaises(state_io.StateChangedError):
                self.repo.save(document, native_acks=(self.ack,))
        self.assertEqual(pending_document(self.path.parent), self.original)
        self.assertFalse(pending_acks(self.repo))
        self.repo.save(self.final)
        with self.assertRaises(state_io.StateChangedError):
            self.commit()
        self.assertFalse(pending_acks(self.repo))

    def test_crash_either_side_of_marker_preserves_corresponding_proof(self):
        class Crash(BaseException):
            pass
        original = state_io.atomic_bytes
        for committed in (False, True):
            def interrupt(path, payload):
                if path == self.repo.area.journal / 'committed':
                    if committed:
                        original(path, payload)
                    raise Crash
                original(path, payload)
            with patch.object(state_io, 'atomic_bytes', interrupt), self.assertRaises(Crash):
                self.commit()
            with self.assertRaises(state_io.StateChangedError):
                pending_acks(self.repo)
            with self.assertRaises(state_io.StateChangedError):
                pending_document(self.path.parent)
            state_io.StateArea(self.path.parent)
            self.repo = StateRepository(self.path)
            self.assertEqual(self.repo.load(), self.final if committed else self.original)
            self.assertEqual(pending_acks(self.repo), (self.ack,) if committed else ())

    def test_restart_failed_cleanup_and_idempotent_retry(self):
        self.commit()
        repo = StateRepository(self.path)
        self.assertEqual(repo.load(), self.final)
        def valid(ack, doc):
            return ack == self.ack and doc == self.final
        for validate, retire in ((lambda *_: False, lambda _: self.fail()),
                                 (valid, lambda _: False)):
            with self.assertRaises(state_io.StateChangedError):
                retire_ack(repo, self.ack, validate=validate, retire=retire)
            self.assertEqual(pending_acks(repo), (self.ack,))
        calls = []
        retire_ack(repo, self.ack, validate=valid, retire=calls.append)
        self.assertEqual(calls, [self.ack])
        self.assertEqual(pending_acks(repo), ())
        self.assertEqual(read_state(self.path), self.final)

    def test_stale_zip_cannot_replay_and_current_zip_carries_no_authority(self):
        archive = self.root / 'pending.zip'
        backup.export_backup(self.path.parent, archive)
        self.commit()
        now = self.root / 'settled.zip'
        backup.export_backup(self.path.parent, now)
        with zipfile.ZipFile(now) as bundle:
            self.assertFalse(any(p.startswith('.native-acks') for p in bundle.namelist()))
        for root in (self.path.parent, self.root / 'fresh'):
            with self.assertRaisesRegex(ValueError, 'pending native edits'):
                backup.restore_backup(root, archive)
            backup.restore_backup(root, now)
            reopened = StateRepository(root / 'library.json')
            self.assertEqual(reopened.load(), self.final)
            self.assertEqual(pending_acks(reopened), (self.ack,) if root == self.path.parent else ())

    def test_automatic_recovery_cannot_reintroduce_previously_pending_request(self):
        saved = self.path.parent / 'backups/library-old.json'
        saved.parent.mkdir()
        saved.write_text(json.dumps(self.original))
        self.commit()
        self.path.write_bytes(b'broken')
        owner = StateRepository(self.path)
        self.assertEqual(owner.load(), {})
        self.assertFalse(owner.writable)
        self.assertEqual(self.path.read_bytes(), b'broken')
        self.assertEqual(json.loads(saved.read_bytes()), self.original)
        self.assertEqual(pending_acks(owner), (self.ack,))

    def test_stale_or_substituted_ticket_cannot_retire(self):
        self.commit()
        path = self.path.parent / self.ack.name()
        other = replace(self.ack, receipt_sha256='d'*64)
        path.write_bytes(other.encode())
        with self.assertRaises(state_io.StateChangedError):
            retire_ack(self.repo, self.ack, validate=lambda *_: True, retire=lambda _: self.fail())
        self.assertEqual(path.read_bytes(), other.encode())

    def test_wrapped_metadata_only_current_field_can_advance(self):
        key = 'pending_metadata_edits'
        row = dict(self.job, field='save', request={'fields': [
            {'operation_id': 'title'}, {'operation_id': 'artist'}], 'cursor': 0})
        repo = StateRepository(self.root / 'metadata/library.json')
        repo.save({'settings': {key: [row]}})
        first = NativeAck('metadata', self.ack.source, '1', 'title', '2'*64, source_file_id=(3, 4))
        second = replace(first, operation_id='artist')
        with self.assertRaises(state_io.StateChangedError):
            repo.save({'settings': {key: []}}, native_acks=(second,))
        advanced = dict(row, request=dict(row['request'], cursor=1))
        repo.save({'settings': {key: [advanced]}}, native_acks=(first,))
        self.assertEqual(pending_acks(repo), (first,))
        self.assertEqual(read_state(repo.path)['settings'][key], [advanced])
        repo.save({'settings': {key: []}}, native_acks=(second,))
        self.assertCountEqual(pending_acks(repo), (first, second))

    def test_nonmatching_malformed_ticket_cannot_block_current_ack(self):
        self.commit()
        malformed = self.path.parent / '.native-acks' / ('0'*64 + '.json')
        malformed.write_bytes(b'{"bad":true}')
        with self.assertLogs('soundbox.native_ack', level='ERROR'):
            self.assertEqual(pending_acks(self.repo), (self.ack,))
        self.assertEqual(malformed.read_bytes(), b'{"bad":true}')

    def test_failed_publication_preserves_original_queue_and_unrelated_files(self):
        before = read_state(self.path)
        original = state_io.atomic_bytes
        def fail(path, payload):
            if path == self.repo.area.journal / 'committed':
                raise OSError('generated commit failure')
            original(path, payload)
        with patch.object(state_io, 'atomic_bytes', fail), self.assertRaisesRegex(OSError, 'commit failure'):
            self.commit()
        self.assertEqual(read_state(self.path), before)
        self.assertFalse(pending_acks(self.repo))
        self.assertFalse(self.repo.area.journal.exists())

    def test_malformed_history_cannot_replace_pending_operations(self):
        selected = self.root / 'incoming/library.json'
        selected_repo = StateRepository(selected)
        for next_job in (dict(self.job, library_id='different'), dict(self.job, id='other')):
            selected_repo.save({'settings': {KEY: [next_job]}})
            with self.assertRaisesRegex(ValueError, 'pending native edits'):
                backup.restore_backup(self.path.parent, selected)
            self.assertEqual(read_state(self.path), self.original)
        selected_repo.save({'settings': {KEY: [self.job], 'theme_accent': '#aabbcc'}})
        backup.restore_backup(self.path.parent, selected)
        self.assertEqual(read_state(self.path), read_state(selected))

    def test_removal_requires_owned_folder_and_exact_selected_plan(self):
        from uuid import uuid4
        op = str(uuid4())
        key = 'graveyard_delete_intent'
        repo = StateRepository(self.root / 'remove/library.json')
        folder = repo.area.root / 'native-removal-plans' / op
        job = dict(folder=str(folder), source=self.ack.source, library_id='1',
                   ids=['track'], sha256='a'*64, selection_sha256='b'*64, error='')
        ack = NativeAck('removal', self.ack.source, '1', op, '1'*64, source_file_id=(3, 4),
                        plan_sha256=job['sha256'], selection_sha256=job['selection_sha256'])
        for other in (dict(job, folder=str(self.root / op)), dict(job, selection_sha256='c'*64),
                      dict(job, sha256='d'*64)):
            repo.save({'settings': {key: other}})
            with self.assertRaises(state_io.StateChangedError):
                repo.save({'settings': {}}, native_acks=(ack,))
            self.assertEqual(read_state(repo.path)['settings'][key], other)
        repo.save({'settings': {key: job}})
        repo.save({'settings': {}}, native_acks=(ack,))
        self.assertEqual(pending_acks(repo), (ack,))

    def test_import_playlist_membership_uses_nested_operation(self):
        key = 'shared_import_jobs'
        repo = StateRepository(self.root / 'import/library.json')
        job = dict(self.job, request={'operation_id':'registration'}, membership={'operation_id':'append'})
        repo.save({'settings': {key: [job]}})
        ticket = NativeAck('playlist', self.ack.source, '1', 'append', '1'*64, source_file_id=(3, 4))
        with self.assertRaises(state_io.StateChangedError):
            repo.save({'settings': {key: []}}, native_acks=(replace(ticket, operation_id='registration'),))
        repo.save({'settings': {key: []}}, native_acks=(ticket,))
        self.assertEqual(pending_acks(repo), (ticket,))

    def test_unrelated_missing_record_cannot_discard_pending_queue(self):
        from soundbox import state_records
        from tests.test_state_records import values
        selected = self.root / 'clean/library.json'
        StateRepository(selected).save({'settings': {}})
        for key in ('pending_metadata_edits', 'pending_prep_edits', 'native_analysis_jobs'):
            with self.subTest(key=key):
                path = self.root / key / 'library.json'
                doc = values(1)
                doc['settings'][key] = [self.job]
                StateRepository(path).save(doc)
                before = path.read_bytes()
                entries = json.loads(before)['records']['analysis_results']['entries']
                state_records.record_path(path, entries[0][1]).unlink()
                history = path.parent / 'backups'
                history.mkdir()
                (history / 'previous.json').write_text('{}')
                with self.assertRaisesRegex(ValueError, 'pending native edits'):
                    backup.restore_backup(path.parent, selected)
                self.assertEqual(path.read_bytes(), before)
                reopened = StateRepository(path)
                self.assertEqual(reopened.load(), {})
                self.assertFalse(reopened.writable)
                self.assertEqual(reopened.recovery.damaged.read_bytes(), before)
                prior = reopened.recovery.damaged.stat()
                self.assertEqual(StateRepository(path).load(), {})
                self.assertEqual([p.resolve(strict=True) for p in path.parent.glob('library.corrupt-*')],
                                 [reopened.recovery.damaged])
                self.assertEqual(reopened.recovery.damaged.stat().st_ino, prior.st_ino)
                self.assertEqual(path.read_bytes(), before)

    def test_transport_error_is_not_corruption_or_restore_permission(self):
        import errno
        selected = self.root / 'clean/library.json'
        StateRepository(selected).save({'settings': {}})
        before = self.path.read_bytes()
        with patch('soundbox.state_repository._read_document', side_effect=OSError(errno.EIO, 'unavailable')):
            with self.assertRaises(OSError):
                StateRepository(self.path).load()
        from soundbox.state_repository import _read_document
        def read(path):
            if path == self.path:
                raise OSError(errno.EIO, 'unavailable')
            return _read_document(path)
        with patch('soundbox.state_repository._read_document', side_effect=read), self.assertRaises(OSError):
            backup.restore_backup(self.path.parent, selected)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.path.parent.glob('library.corrupt-*')))

    def test_metadata_group_requires_every_ticket_and_retires_once(self):
        from soundbox.native_ack import metadata_ack_pending
        key = 'pending_metadata_edits'
        tickets = tuple(NativeAck('metadata', self.ack.source, '1', field, '2'*64,
                                  source_file_id=(3, 4), baseline_id='bulk',
                                  baseline_sha256='3'*64, baseline_seal='4'*64)
                        for field in ('title', 'artist', 'album'))
        first, second, third = tickets
        repo = StateRepository(self.root / 'bulk/library.json')
        jobs = [dict(self.job, id=t.operation_id) for t in tickets]
        done = {'settings': {key: []}}
        repo.save({'settings': {key: jobs}})
        repo.save(done, native_acks=tickets)

        def drain(*rest, cleanup=self.fail):
            retire_ack(repo, first, companions=rest, validate=lambda *_: True, retire=cleanup)

        for group in ((second, second), (second, replace(third, baseline_id='other')),
                      (second, replace(third, receipt_sha256='0'*64))):
            with self.assertRaises(state_io.StateChangedError):
                drain(*group)
        repo.save({'settings': {key: jobs[-1:]}})
        with self.assertRaises(state_io.StateChangedError):
            drain(second, third)
        repo.save(done)
        path = repo.path.parent / third.name()
        changed = replace(third, receipt_sha256='8'*64)
        with self.assertRaises(state_io.StateChangedError):
            drain(second, third, cleanup=lambda _: path.write_bytes(changed.encode()))
        with self.assertRaises(state_io.StateChangedError):
            metadata_ack_pending(repo, third)
        self.assertCountEqual(pending_acks(repo), (first, second, changed))
        path.write_bytes(third.encode())
        self.assertTrue(metadata_ack_pending(repo, third))
        with patch.object(repo.area, 'publish', wraps=repo.area.publish) as publish:
            drain(second, third, cleanup=lambda _: True)
            publish.assert_called_once_with({ticket.name(): None for ticket in tickets})
        self.assertFalse(metadata_ack_pending(repo, third))
        self.assertFalse(pending_acks(repo))

    def test_older_empty_queue_zip_cannot_discard_unretired_analysis_proof(self):
        stale = self.root / 'stale.zip'
        older = self.root / 'previous/library.json'
        StateRepository(older).save({'settings': {KEY: []}})
        backup.export_backup(older.parent, stale)
        self.commit()
        with self.assertRaisesRegex(ValueError, 'analysis completion'):
            backup.restore_backup(self.path.parent, stale)
        reopened = StateRepository(self.path)
        self.assertEqual(reopened.load(), self.final)
        self.assertEqual(pending_acks(reopened), (self.ack,))
        retire_ack(reopened, self.ack, validate=lambda _, doc: doc == self.final, retire=lambda _: True)
        backup.restore_backup(self.path.parent, stale)
        self.assertEqual(read_state(self.path), read_state(older))

    def test_auto_recovery_preserves_unretired_analysis_proof(self):
        self.commit()
        saved = self.path.parent / 'backups/library-old.json'
        saved.parent.mkdir()
        saved.write_text(json.dumps({'settings': {KEY: []}}))
        self.path.write_bytes(b'broken')
        reopened = StateRepository(self.path)
        self.assertEqual(reopened.load(), {})
        self.assertFalse(reopened.writable)
        self.assertEqual(pending_acks(reopened), (self.ack,))
        self.assertEqual(self.path.read_bytes(), b'broken')

    def test_restore_keeps_unretired_registration_bindings_for_its_source(self):
        key, bindings = 'shared_import_jobs', 'native_track_bindings'
        repo = StateRepository(self.root / 'registration/library.json')
        ticket = NativeAck('registration', self.ack.source, '1', 'add', '1'*64, source_file_id=(3, 4))
        job = dict(self.job, request={'operation_id': 'add'})
        row = dict(source=ticket.source, library_id='1', local_id='track', native_id='2',
                   native_uuid='00000000-0000-4000-8000-000000000001', canonical='/generated/source.wav')
        repo.save({'settings': {key: [job]}})
        final = {'settings': {key: [], bindings: [row, dict(row, library_id='2')]}}
        repo.save(final, native_acks=(ticket,))
        selected = StateRepository(self.root / 'selected/library.json')
        for rows in ([], [dict(row, native_id='3')], [row, dict(row, native_id='3')]):
            selected.save({'settings': {key: [], bindings: rows}})
            with self.assertRaisesRegex(ValueError, 'registration'):
                backup.restore_backup(repo.path.parent, selected.path)
            self.assertEqual(StateRepository(repo.path).load(), final)
        selected.save({'settings': {bindings: [row], 'zoom': 2}})
        backup.restore_backup(repo.path.parent, selected.path)
        reopened = StateRepository(repo.path)
        self.assertEqual(reopened.load(), read_state(selected.path))
        self.assertEqual(pending_acks(reopened), (ticket,))

    def test_restore_keeps_pending_removal_receipt_and_scoped_pins(self):
        from copy import deepcopy
        from uuid import uuid4
        from soundbox.source_truth import scope_key
        for native_only in (True, False):
            with self.subTest(native_only=native_only):
                operation = str(uuid4())
                repo = StateRepository(self.root / operation / 'library.json')
                folder = repo.area.root / 'native-removal-plans' / operation
                ticket = NativeAck('removal', self.ack.source, '1', operation, '1'*64,
                                   source_file_id=(3, 4), plan_sha256='a'*64, selection_sha256='b'*64)
                intent = dict(source=ticket.source, library_id='1', folder=str(folder), ids=['old'],
                              sha256=ticket.plan_sha256, selection_sha256=ticket.selection_sha256)
                repo.save({'settings': {'graveyard_delete_intent': intent}})
                scope = dict(source=ticket.source, kind='rekordbox-db', library_id='1')
                active = dict(scope=scope, pins={'old': {'native_id': '42'}})
                records = {} if native_only else {'receipt': dict(source=ticket.source, library_id='1',
                                                                   operation_id=operation, local_id='old')}
                final = {'hidden_tracks': {'old': ''},
                         'settings': {'source_curation': dict(active=active, partitions={}),
                                      'graveyard_disposals': records}}
                repo.save(final, native_acks=(ticket,))
                selected = StateRepository(repo.path.parent / 'selected/library.json')
                for key in ('hidden_tracks', 'pins') if native_only else ('hidden_tracks', 'pins', 'receipt'):
                    stale = deepcopy(final)
                    if key == 'hidden_tracks':
                        stale[key].clear()
                    elif key == 'pins':
                        stale['settings']['source_curation']['active']['pins'].clear()
                    else:
                        stale['settings']['graveyard_disposals'].clear()
                    selected.save(stale)
                    with self.assertRaisesRegex(ValueError, 'removal'):
                        backup.restore_backup(repo.path.parent, selected.path)
                    self.assertEqual(read_state(repo.path), final)
                moved = deepcopy(final)
                header = moved['settings']['source_curation']
                header['partitions'][scope_key(scope)] = dict(active, curation={'top': {'hidden_tracks': {'old': ''}}})
                header['active'] = dict(scope=dict(scope, library_id='2'), pins={})
                moved['hidden_tracks'] = {'other': ''}
                selected.save(moved)
                backup.restore_backup(repo.path.parent, selected.path)
                self.assertEqual(StateRepository(repo.path).load(), moved)
                self.assertEqual(pending_acks(repo), (ticket,))

    def test_rollback_ticket_requires_matching_successor_removal(self):
        from uuid import uuid4
        key = 'graveyard_delete_intent'
        repo = StateRepository(self.root / 'replace/library.json')
        plans = repo.area.root / 'native-removal-plans'
        op = str(uuid4())
        original = dict(folder=str(plans / op), source=self.ack.source, library_id='1',
                        ids=['track'], sha256='a'*64, selection_sha256='b'*64, error='')
        successor = dict(original, folder=str(plans / str(uuid4())), sha256='c'*64, selection_sha256='d'*64)
        ticket = NativeAck('removal', self.ack.source, '1', op, '1'*64, queue_id='rolled-back',
                           source_file_id=(3, 4), plan_sha256='a'*64, selection_sha256='b'*64)
        before = {'settings': {key: original}}
        repo.save(before)
        for other in (None, original, dict(successor, ids=['other']), dict(successor, library_id='2'),
                      dict(successor, native_only=True), dict(successor, source='/other'),
                      dict(successor, folder='/other/' + str(uuid4()))):
            with self.subTest(other=other), self.assertRaises(state_io.StateChangedError):
                repo.save({'settings': {key: other} if other else {}}, native_acks=(ticket,))
            self.assertEqual(read_state(repo.path), before)
            self.assertFalse(pending_acks(repo))
        after = {'settings': {key: successor}}
        with self.assertRaises(state_io.StateChangedError):
            repo.save(after, native_acks=(replace(ticket, queue_id=None),))
        repo.save(after, native_acks=(ticket,))
        self.assertEqual(pending_acks(repo), (ticket,))
        self.assertEqual(read_state(repo.path), after)

    def test_optional_proof_never_bypasses_the_durable_queue(self):
        self.commit()
        with self.assertRaises(state_io.StateChangedError):
            retire_ack(self.repo, self.ack, retire=self.fail)
        self.assertEqual(pending_acks(self.repo), (self.ack,))
        repo = StateRepository(self.root / 'tags/library.json')
        ticket = NativeAck('tag_assignment', self.ack.source, '1', 'tag', '1'*64, source_file_id=(3, 4))
        job = dict(self.job, request={'operation_id': 'tag'})
        before = {'settings': {'pending_tag_assignments': [job]}}
        done = {'settings': {'pending_tag_assignments': []}}
        repo.save(before)
        repo.save(done, native_acks=(ticket,))
        repo.save(before)
        with self.assertRaises(state_io.StateChangedError):
            retire_ack(repo, ticket, retire=self.fail)
        self.assertEqual(pending_acks(repo), (ticket,))
        repo.save(done)
        calls = []
        retire_ack(repo, ticket, retire=calls.append)
        self.assertEqual(calls, [ticket])
        self.assertFalse(pending_acks(repo))

    def _record_owner(self):
        from soundbox import state_records
        owner = StateRepository(self.root / 'records/library.json')
        prep = dict(self.job, operations=[{'id': 'next'}])
        settings = {KEY: [self.job], 'pending_prep_edits': [prep],
                    'source_truth_artist_origins': {'1': {'title': 'first'}}}
        owner.save({'settings': settings})
        ticket = NativeAck('grid', self.ack.source, '1', 'grid', '1'*64,
                           source_file_id=(3, 4), queue_id='next')
        refs = {key: state_records.record_path(owner.area.path("library.json"), spec['entries'][0][1])
                for key, spec in owner._record_specs.items()}
        return owner, ticket, refs

    def test_ack_reads_both_queue_shards_but_does_not_decode_unrelated_rows(self):
        from soundbox import state_records
        owner, ticket, refs = self._record_owner()
        calls = []
        capture = state_records.capture_file
        def observe(path):
            calls.append(path.resolve(strict=True))
            return capture(path)
        with patch.object(state_records, 'capture_file', observe):
            owner.commit_patch(owner.prepare_patch({('settings', 'pending_prep_edits'): []}),
                               native_acks=(ticket,))
        self.assertNotIn(refs['source_truth_artist_origins'], calls)
        self.assertIn(refs['pending_prep_edits'], calls)
        self.assertIn(refs[KEY], calls)
        reopened = StateRepository(owner.path)
        reopened.load()
        calls.clear()
        with patch.object(state_records, 'capture_file', observe):
            retire_ack(reopened, ticket, retire=lambda _: True)
        self.assertNotIn(refs['source_truth_artist_origins'], calls)
        self.assertIn(refs[KEY], calls)
        self.assertFalse(pending_acks(reopened))

    def test_same_stat_queue_mismatch_and_unrelated_record_damage_refuse_retirement(self):
        from soundbox import state_records
        owner, ticket, refs = self._record_owner()
        owner.commit_patch(owner.prepare_patch({('settings', 'pending_prep_edits'): []}),
                           native_acks=(ticket,))
        queue = refs[KEY]
        old = queue.read_bytes()
        changed = old.replace(b'"job"', b'"alt"')
        self.assertNotEqual(changed, old)
        queue.write_bytes(changed)
        with patch.object(state_records, 'validate_epochs', return_value=owner._record_epochs), \
                self.assertRaises(ValueError):
            retire_ack(owner, ticket, retire=self.fail)
        queue.write_bytes(old)
        other = refs['source_truth_artist_origins']
        raw = other.read_bytes()
        other.write_bytes(raw.replace(b'first', b'other'))
        with self.assertRaises(ValueError):
            retire_ack(owner, ticket, retire=self.fail)
        other.unlink()
        with self.assertRaises(OSError):
            retire_ack(owner, ticket, retire=self.fail)
        self.assertEqual(pending_acks(owner), (ticket,))
        other.write_bytes(raw)
        retire_ack(owner, ticket, retire=lambda _: True)
        self.assertFalse(pending_acks(owner))

    def test_changed_manifest_refuses_retirement_even_after_queue_removed(self):
        owner, ticket, _ = self._record_owner()
        owner.commit_patch(owner.prepare_patch({('settings', 'pending_prep_edits'): []}),
                           native_acks=(ticket,))
        raw = owner.path.read_bytes()
        manifest = json.loads(raw)
        manifest['records'][KEY]['entries'][0][0] = '2'
        owner.path.write_text(json.dumps(manifest))
        with self.assertRaises((ValueError, OSError)):
            retire_ack(owner, ticket, retire=self.fail)
        self.assertEqual(pending_acks(owner), (ticket,))
        owner.path.write_bytes(raw)
        self.assertIsNotNone(owner.load())
        def verify(ack, document):
            return document['settings']['source_truth_artist_origins']['1']['title'] == 'first'
        retire_ack(owner, ticket, validate=verify, retire=lambda _: True)
        self.assertFalse(pending_acks(owner))

    def test_malformed_inline_queue_cannot_authorize_cleanup(self):
        for domain, name, damaged in (
            ('tag_assignment', 'pending_tag_assignments', {}),
            ('playlist', 'shared_import_jobs', {}),
            ('playlist', 'rekordbox_playlist_edits', ''),
        ):
            with self.subTest(name=name):
                repo = StateRepository(self.root / name / 'library.json')
                ticket = NativeAck(domain, self.ack.source, '1', 'op', '1'*64,
                                   source_file_id=(3, 4))
                request = dict(self.job, request={'operation_id': 'op'})
                key = 'pending_tag_assignments' if domain == 'tag_assignment' else 'rekordbox_playlist_edits'
                repo.save({'settings': {key: [request]}})
                repo.save({'settings': {key: []}}, native_acks=(ticket,))
                repo.save({'settings': {name: damaged}})
                with self.assertRaises(state_io.StateChangedError):
                    retire_ack(repo, ticket, retire=self.fail)
                self.assertEqual(pending_acks(repo), (ticket,))

    def test_cold_queue_proof_rejects_out_of_order_manifest(self):
        owner, ticket, _ = self._record_owner()
        owner.commit_patch(owner.prepare_patch({('settings', 'pending_prep_edits'): []}),
                           native_acks=(ticket,))
        manifest = json.loads(owner.path.read_bytes())
        manifest['records'][KEY]['entries'][0][0] = '1'
        owner.path.write_text(json.dumps(manifest))
        cold = StateRepository(owner.path)
        with self.assertRaisesRegex(ValueError, 'queue order'):
            retire_ack(cold, ticket, retire=self.fail)
        self.assertEqual(pending_acks(cold), (ticket,))

    def test_retirement_binds_alias_before_source_acquisition(self):
        from soundbox import native_edit_ack, native_retirement
        from soundbox import rekordbox_metadata_store, rekordbox_playlist_store
        from soundbox.rekordbox_analysis_store import shared_root

        directory = self.root / 'owner'
        directory.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(directory.resolve(), target_is_directory=True)
        owner = StateRepository(alias / 'library.json')
        owner.load()
        owner.save({'settings': {}})
        canonical = shared_root(directory.resolve(), self.ack.source, self.ack.library_id)
        for domain, module in [('cue', native_edit_ack), ('metadata', rekordbox_metadata_store),
                               ('playlist', rekordbox_playlist_store)]:
            ticket = replace(self.ack, domain=domain, operation_id='1' * 32,
                             baseline_id='2' * 96, archive_seal='3' * 64,
                             baseline_sha256='4' * 64, baseline_seal='5' * 64)
            target = native_edit_ack if domain == 'cue' else native_retirement
            with self.subTest(domain=domain), patch.object(
                    target, 'retirement_lease', side_effect=RuntimeError('lease reached')) as lease:
                with self.assertRaisesRegex(RuntimeError, 'lease reached'):
                    module.retire_native_ack(owner, ticket)
                lease.assert_called_once_with(canonical, ticket)
                lease.reset_mock()
                alias.unlink()
                alias.symlink_to(self.root.resolve(), target_is_directory=True)
                try:
                    with self.assertRaises(state_io.StateChangedError):
                        module.retire_native_ack(owner, ticket)
                    lease.assert_not_called()
                finally:
                    alias.unlink()
                    alias.symlink_to(directory.resolve(), target_is_directory=True)

    def test_queue_witness_rejects_wrong_stale_and_unloaded_owners(self):
        from soundbox.native_ack import pending_queue
        owner, ticket, _ = self._record_owner()
        key = 'pending_prep_edits'
        root = owner.path.parent
        expected = pending_queue(root, key)
        self.assertEqual(expected[0]['operations'][0]['id'], ticket.queue_id)
        pending_queue(root, key, repository=owner).clear()
        self.assertEqual(pending_queue(root, key, repository=owner), expected)
        cold = StateRepository(owner.path)
        for wrong in (self.repo, cold, StateRepository(root / 'other.json')):
            with self.assertRaises(state_io.StateChangedError):
                pending_queue(root, key, repository=wrong)
        cold.load()
        owner.commit_patch(owner.prepare_patch({('settings', key): []}))
        with self.assertRaises(state_io.StateChangedError):
            pending_queue(root, key, repository=cold)
        self.assertEqual(pending_queue(root, key, repository=owner), [])
        with patch.object(owner, '_publication_stale', True), self.assertRaises(state_io.StateChangedError):
            pending_queue(root, key, repository=owner)
        owner.path.unlink()
        with self.assertRaises(OSError):
            pending_queue(root, key, repository=owner)

    def test_legacy_queue_witness_requires_exact_bytes_and_file_identity(self):
        from soundbox.native_ack import pending_queue
        key = 'pending_prep_edits'
        root = self.root / 'legacy'
        owner = StateRepository(root / 'library.json')
        rows = [{'id': 'job'}]
        raw = json.dumps({'settings': {key: rows}})
        owner.path.write_text(raw)
        owner.load()
        self.assertEqual(pending_queue(root, key, repository=owner), rows)
        other = root / 'replacement'
        other.write_text(raw)
        other.replace(owner.path)
        with self.assertRaises(state_io.StateChangedError):
            pending_queue(root, key, repository=owner)
        owner.load()
        owner.path.write_text(raw.replace('job', 'alt'))
        with self.assertRaises(state_io.StateChangedError):
            pending_queue(root, key, repository=owner)
        self.assertEqual(pending_queue(root, key), [{'id': 'alt'}])

    def test_parent_alias_must_keep_exact_owner_and_plain_library(self):
        from soundbox.native_ack import pending_queue
        key = 'pending_prep_edits'
        owner, _, _ = self._record_owner()
        parent = owner.path.parent
        link = self.root / 'alias'
        link.symlink_to(parent, target_is_directory=True)
        alias = StateRepository(link / 'library.json')
        expected = alias.load()['settings'][key]
        self.assertEqual(pending_queue(parent, key, repository=alias), expected)
        self.assertEqual(pending_queue(link, key, repository=owner), expected)
        link.unlink()
        link.symlink_to(self.path.parent, target_is_directory=True)
        with self.assertRaises(state_io.StateChangedError):
            pending_queue(parent, key, repository=alias)
        with self.assertRaises(state_io.StateChangedError):
            pending_queue(link, key, repository=alias)
        child = parent / 'renamed.json'
        owner.path.rename(child)
        owner.path.symlink_to(child)
        with self.assertRaises((ValueError, OSError)):
            pending_queue(parent, key, repository=owner)

    def test_parent_retarget_during_proof_refuses_admission(self):
        from soundbox import native_ack, state_records
        owner, _, _ = self._record_owner()
        parent = owner.path.parent
        link = self.root / 'alias'
        link.symlink_to(parent, target_is_directory=True)
        check = state_records.validate_epochs

        def redirect(*args):
            result = check(*args)
            link.unlink()
            link.symlink_to(self.path.parent, target_is_directory=True)
            return result

        with patch.object(state_records, 'validate_epochs', redirect), self.assertRaises(state_io.StateChangedError):
            native_ack.pending_queue(link, 'pending_prep_edits', repository=owner)
        self.assertTrue(link.samefile(self.path.parent))

    def test_retargeted_repository_cannot_retire_against_unrelated_state(self):
        self.commit()
        link = self.root / 'alias'
        link.symlink_to(self.path.parent, target_is_directory=True)
        alias = StateRepository(link / 'library.json')
        alias.load()
        alternate = self.root / 'alternate'
        StateRepository(alternate / 'library.json').save(self.final)
        link.unlink()
        link.symlink_to(alternate, target_is_directory=True)
        calls = []
        with self.assertRaises(state_io.StateChangedError):
            retire_ack(alias, self.ack, validate=lambda *_: True, retire=calls.append)
        self.assertFalse(calls)
        self.assertEqual(pending_acks(self.repo), (self.ack,))

    def test_alias_changed_by_validator_cannot_start_cleanup(self):
        self.commit()
        link = self.root / 'alias'
        link.symlink_to(self.path.parent, target_is_directory=True)
        alias = StateRepository(link / 'library.json')
        alias.load()

        def validate(ticket, document):
            self.assertEqual(document, self.final)
            link.unlink()
            link.symlink_to(self.root, target_is_directory=True)
            return True

        with self.assertRaises(state_io.StateChangedError):
            retire_ack(alias, self.ack, validate=validate, retire=self.fail)
        self.assertEqual(pending_acks(self.repo), (self.ack,))
