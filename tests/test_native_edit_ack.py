"""Generated encrypted store, real state transitions and delayed native retirement."""
from dataclasses import asdict, replace
import json
import os
from unittest import TestCase, mock
from uuid import uuid4

from soundbox import native_edit_ack as edits, native_retirement, rekordbox_tags as tags
from soundbox.native_ack import pending_acks
from soundbox.rekordbox_write import RecoveryRequired
from soundbox.state_repository import StateRepository
from tests import test_rekordbox_tags as fixtures

KEY = 'pending_tag_assignments'


class DurableNativeEdit(TestCase):
    def setUp(self):
        case = fixtures.NativeTagTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.repo = StateRepository(case.base / 'app/library.json')
        self.root = edits._root(self.repo.path.parent, str(case.source), case.authority.library_id)
        self.store = tags.LiveTagStore(case.authority, self.root)
        self.request = replace(case.request, operation_id=uuid4().hex)

    def apply(self, request):
        job = dict(source=str(self.case.source), library_id=request.library_id,
                   request=json.loads(json.dumps(asdict(request))), error='')
        self.repo.save({'settings': {KEY: [job]}})
        self.assertEqual(self.store.apply(request), 1)
        ticket, = edits.edit_acks(self.root, self.case.source, request.library_id,
                                  job['request'], kind='tag_assignment')
        return ticket

    def commit(self, ticket):
        self.repo.save({'settings': {KEY: []}}, native_acks=(ticket,))

    def restart(self):
        self.repo = StateRepository(self.repo.path)
        self.repo.load()

    def test_tag_queue_requires_current_repository_and_exact_persisted_request(self):
        from soundbox.state_io import StateChangedError
        from tests.test_rekordbox_tag_definitions import DefinitionTransactions

        definition = DefinitionTransactions()
        self.addCleanup(definition.doCleanups)
        definition.setUp()
        for key, case, request, data in (
            (KEY, self.case, self.request, self.repo.path.parent),
            ('pending_tag_definitions', definition, definition.request, definition.root / 'app'),
        ):
            with self.subTest(queue=key):
                library = case.authority.library_id
                root = edits._root(data, str(case.source), library)
                payload = asdict(request) if key == KEY else request
                job = dict(source=str(case.source), library_id=library, request=json.loads(json.dumps(payload)))
                stale = StateRepository(data / 'library.json')
                stale.save({'settings': {key: []}})
                repo = StateRepository(stale.path)
                repo.load()
                repo.save({'settings': {key: [job]}})
                wrong = StateRepository(data.parent / 'wrong/library.json')
                wrong.save({'settings': {key: [job]}})
                before = case.source.read_bytes()
                for owner in (stale, wrong):
                    store = type(case.store)(case.authority, root, repository=owner)
                    with self.assertRaises(StateChangedError):
                        store.apply(request)
                store = type(case.store)(case.authority, root, repository=repo)
                changed = dict(job, request=dict(job['request'], operation_id=uuid4().hex))
                repo.save({'settings': {key: [changed]}})
                with self.assertRaises(RecoveryRequired):
                    store.apply(request)
                self.assertEqual(case.source.read_bytes(), before)
                self.assertFalse(store.journal.exists())
                self.assertFalse((root / 'baselines').exists())
                repo.save({'settings': {key: [job]}})
                with mock.patch('soundbox.native_ack.pending_document',
                                side_effect=AssertionError('Unexpected full read')):
                    store.apply(request)
                receipt = edits.completion_path(root, job['request']['operation_id'])
                self.assertEqual(json.loads(receipt.read_bytes())['request'], job['request'])

    def test_only_durable_ack_can_retire_and_stale_request_cannot_repeat(self):
        first = self.apply(self.request)
        baseline = self.root / 'baselines' / first.baseline_id
        self.assertFalse(pending_acks(self.repo))
        with self.assertRaises(FileNotFoundError):
            edits.retire_native_ack(self.repo, first)
        self.assertTrue((baseline / 'baseline.db').exists())
        self.commit(first)
        self.restart()
        self.assertEqual(pending_acks(self.repo), (first,))
        reverse = replace(self.request, present=False, operation_id=uuid4().hex,
                          tracks=(replace(self.request.tracks[0], expected_present=True),))
        second = self.apply(reverse)
        self.commit(second)
        edits.retire_native_ack(self.repo, first)
        self.assertFalse(baseline.exists())
        self.assertTrue((self.root / 'baselines' / second.baseline_id / 'baseline.db').exists())
        edits.retire_native_ack(self.repo, second)
        self.restart()
        self.assertFalse(pending_acks(self.repo))
        for name in ('baselines', 'edit-results'):
            self.assertEqual(list((self.root / name).iterdir()), [])
        before = self.case.source.read_bytes()
        with self.assertRaises(RecoveryRequired):
            self.store.apply(self.request)
        self.assertEqual(before, self.case.source.read_bytes())

    def test_retiring_marker_blocks_reappeared_intent_before_write_and_replay(self):
        request = self.request
        job = dict(source=str(self.case.source), library_id=request.library_id,
                   request=json.loads(json.dumps(asdict(request))), error='')
        self.repo.save({'settings': {KEY: [job]}})
        folder = edits.completion_path(self.root, request.operation_id).parent
        folder.parent.mkdir(exist_ok=True)
        marker = folder.with_suffix('.retiring')
        marker.write_bytes(b'unresolved')
        before = self.case.source.read_bytes()
        with self.assertRaises(RecoveryRequired):
            self.store.apply(request)
        self.assertEqual(self.case.source.read_bytes(), before)
        self.assertFalse(self.store.journal.exists())
        self.assertFalse((self.root / 'baselines').exists())
        marker.rename(marker.with_suffix('.preserved'))
        self.assertEqual(self.store.apply(request), 1)
        marker.write_bytes(b'disputed')
        with self.assertRaises(RecoveryRequired):
            self.store.apply(request)
        with self.assertRaises(RecoveryRequired):
            edits.edit_acks(self.root, self.case.source, request.library_id, job['request'])
        self.assertEqual(marker.read_bytes(), b'disputed')

    def test_interrupted_after_baseline_removal_preserves_ticket_and_resumes(self):
        ticket = self.apply(self.request)
        self.commit(ticket)
        remove = native_retirement._remove

        def interrupt(archive):
            if archive.folder.name == ticket.operation_id:
                raise OSError('interrupted before receipt retirement')
            remove(archive)

        with mock.patch.object(native_retirement, '_remove', interrupt), self.assertRaisesRegex(OSError, 'interrupted'):
            edits.retire_native_ack(self.repo, ticket)
        self.restart()
        self.assertEqual(pending_acks(self.repo), (ticket,))
        self.assertFalse((self.root / 'baselines' / ticket.baseline_id).exists())
        edits.retire_native_ack(self.repo, ticket)
        self.assertFalse(pending_acks(self.repo))

    def test_retry_after_verified_rollback_retires_its_original_generation(self):
        def interrupt(phase):
            if phase == 'before-commit':
                raise OSError('interrupt SQL')

        with mock.patch.object(tags, '_fault', interrupt), self.assertRaisesRegex(OSError, 'interrupt SQL'):
            self.apply(self.request)
        self.assertTrue(self.store.journal.exists())
        original = json.loads(self.store.journal.read_bytes())
        self.restart()
        self.store = tags.LiveTagStore(self.case.authority, self.root)
        self.assertEqual(self.store.apply(self.request), 1)
        ticket, = edits.edit_acks(self.root, self.case.source, self.request.library_id,
                                  asdict(self.request), kind='tag_assignment')
        self.assertTrue((self.root / 'baselines' / original['baseline_id'] / 'baseline.db').exists())
        self.commit(ticket)
        edits.retire_native_ack(self.repo, ticket)
        self.assertEqual(list((self.root / 'baselines').iterdir()), [])

    def test_replaced_receipt_preserves_baseline_and_ack(self):
        ticket = self.apply(self.request)
        self.commit(ticket)
        receipt = edits.completion_path(self.root, ticket.operation_id)
        replacement = receipt.with_suffix('.copy')
        replacement.write_bytes(receipt.read_bytes())
        replacement.replace(receipt)
        with self.assertRaises(RecoveryRequired):
            edits.retire_native_ack(self.repo, ticket)
        self.assertTrue((self.root / 'baselines' / ticket.baseline_id / 'baseline.db').exists())
        self.assertEqual(pending_acks(self.repo), (ticket,))


class DefinitionRetirement(TestCase):
    def test_legacy_interrupted_completion_never_overwrites_an_existing_receipt(self):
        from soundbox import rekordbox_tag_definitions as definitions
        from tests.test_rekordbox_tag_definitions import DefinitionTransactions
        case = DefinitionTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        store = case.store

        def interrupt(phase):
            if phase == 'after-commit':
                raise OSError('interrupted legacy transaction')

        with mock.patch.object(definitions, '_fault', interrupt), self.assertRaises(OSError):
            store.apply(case.request)
        journal = json.loads(store.journal.read_bytes())
        folder = store.root / 'baselines' / journal.pop('baseline_id')
        journal.pop('baseline_seal')
        database = (folder / 'baseline.db').read_bytes()
        (store.root / 'baseline.db').write_bytes(database)
        legacy = json.loads((folder / 'baseline.json').read_bytes())
        for key in ('baseline_id', 'earlier', 'source_file_id'):
            del legacy[key]
        (store.root / 'baseline.json').write_text(json.dumps(legacy))
        store.journal.write_text(json.dumps(journal))
        receipt = store._receipt_path(journal['operation_id'])
        receipt.write_bytes(b'prior receipt')
        inode = receipt.stat().st_ino
        with self.assertRaises(RecoveryRequired):
            store.recover()
        self.assertEqual((receipt.stat().st_ino, receipt.read_bytes()), (inode, b'prior receipt'))
        self.assertTrue(store.journal.exists())
        receipt.rename(receipt.with_suffix('.preserved'))
        self.assertEqual(store.recover(), 'committed')
        self.assertEqual(json.loads(receipt.read_bytes())['request'], case.request)
        self.assertEqual((store.root / 'baseline.db').read_bytes(), database)

    def test_size_refusal_never_creates_an_orphaned_capture(self):
        from soundbox import rekordbox_tag_definitions as definitions
        from tests.test_rekordbox_tag_definitions import DefinitionTransactions
        case = DefinitionTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        before = case.source.read_bytes()
        with mock.patch.object(definitions, '_MAX_RECORD_BYTES', 128):
            for _ in range(2):
                with self.assertRaisesRegex(definitions.WriteProofError, 'exceeds its record bound'):
                    case.store.apply(case.request)
        self.assertEqual(case.source.read_bytes(), before)
        self.assertFalse(case.store.journal.exists())
        self.assertFalse((case.store.root / 'baselines').exists())

    def test_only_new_creation_and_deletion_receipts_retire_after_exact_queue_ack(self):
        from tests.test_rekordbox_tag_definitions import DefinitionTransactions
        from tests.test_rekordbox_tag_deletion import DeletionTransactions
        key = 'pending_tag_definitions'
        for fixture, domain in ((DefinitionTransactions, 'tag_definition'),
                                (DeletionTransactions, 'tag_deletion')):
            with self.subTest(domain=domain):
                case = fixture()
                self.addCleanup(case.doCleanups)
                case.setUp()
                repo = StateRepository(case.root / 'app/library.json')
                root = edits._root(repo.path.parent, str(case.source), case.authority.library_id)
                store = type(case.store)(case.authority, root)
                request = case.request
                preserved = [root / name for name in ('baseline.db', 'baseline.json', 'last-result.json',
                             'grid-completed.json', 'tag-assignment-completed.json')]
                preserved.append(store._receipt_path(uuid4().hex))
                for path in preserved:
                    path.write_bytes(b'generated prior evidence')
                prior = [(path.stat().st_ino, path.read_bytes()) for path in preserved]
                job = dict(source=str(case.source), library_id=case.authority.library_id, request=request, error='')
                repo.save({'settings': {key: [job]}})
                result = store.apply(request)
                before = case.source.read_bytes()
                cold = type(store)(case.authority, root)
                self.assertEqual(cold.apply(request), result)
                ticket, = edits.edit_acks(root, case.source, job['library_id'], request)
                self.assertEqual(ticket.domain, domain)
                receipt = cold._receipt_path(request['operation_id'])
                self.assertTrue(receipt.is_file())
                repo.save({'settings': {key: []}}, native_acks=(ticket,))
                repo = StateRepository(repo.path)
                repo.load()
                edits.retire_native_ack(repo, ticket)
                self.assertFalse(receipt.exists())
                self.assertEqual(list((root / 'baselines').iterdir()), [])
                self.assertFalse(pending_acks(repo))
                self.assertEqual(case.source.read_bytes(), before)
                self.assertEqual([(path.stat().st_ino, path.read_bytes()) for path in preserved], prior)


class PrepRetention(TestCase):
    def test_stale_and_wrong_repository_cannot_admit_a_matching_request_from_disk(self):
        from soundbox.state_io import StateChangedError
        from tests.test_rekordbox_cue_store import PilotCueTransactions
        from tests.test_rekordbox_grid_store import GridSourceTransactions

        for kind, fixture in (('cue', PilotCueTransactions), ('grid', GridSourceTransactions)):
            with self.subTest(kind=kind):
                case = fixture()
                self.addCleanup(case.doCleanups)
                case.setUp()
                request = case.request()
                data = case.source.parent.parent / 'app'
                repo = StateRepository(data / 'library.json')
                library = case.authority.library_id
                root = edits._root(data, str(case.source), library)
                op = str(uuid4())
                job = dict(source=str(case.source), library_id=library, operations=[dict(id=op, kind=kind)],
                           prepared=dict(kind=kind, operation_id=op, request=json.loads(json.dumps(asdict(request)))))
                stale = StateRepository(repo.path)
                stale.save({'settings': {'pending_prep_edits': []}})
                repo.load()
                repo.save({'settings': {'pending_prep_edits': [job]}})
                wrong = StateRepository(data.parent / 'other/library.json')
                wrong.save({'settings': {'pending_prep_edits': [job]}})
                paths = [case.source]
                if kind == 'grid':
                    paths.extend((case.dat_path, case.ext_path))
                before = [path.read_bytes() for path in paths]
                for owner in (wrong, stale):
                    store = type(case.store)(case.authority, root, repository=owner)
                    with self.assertRaises(StateChangedError):
                        store.apply(request)
                    self.assertEqual([path.read_bytes() for path in paths], before)
                    self.assertFalse(store.journal.exists())
                    self.assertFalse((root / 'baselines').exists())

                store = type(case.store)(case.authority, root, repository=repo)
                with mock.patch('soundbox.native_ack.pending_document',
                                side_effect=AssertionError('Unexpected full read')):
                    self.assertTrue(store.apply(request))
                receipt = json.loads(edits.completion_path(root, op).read_bytes())
                self.assertEqual(receipt['request'], job['prepared']['request'])


    def test_delayed_cue_ack_survives_rotation_and_refuses_incomplete_evidence(self):
        from soundbox.rekordbox_cue_store import PilotCueStore
        from tests.test_rekordbox_cue_store import PilotCueTransactions
        case = PilotCueTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        repo = StateRepository(case.root / 'app/library.json')
        library = case.authority.library_id
        root = edits._root(repo.path.parent, str(case.source), library)
        store = PilotCueStore(case.authority, root)
        op = str(uuid4())
        request = case.request()
        payload = asdict(request)
        job = dict(source=str(case.source), library_id=library, operations=[dict(id=op, kind='cue')],
                   prepared=dict(kind='cue', operation_id=op, request=payload))
        repo.save({'settings': {'pending_prep_edits': [job]}})
        self.assertTrue(store.apply(request))
        marker = root / 'current-result.json'
        saved = json.loads(marker.read_bytes())
        marker.write_bytes(b'{"format":"another-domain"}')

        def readback():
            return edits.edit_acks(root, case.source, library, payload, queue_id=op, kind='cue')

        ticket, = readback()
        self.assertEqual(ticket.operation_id, op)
        self.assertEqual(saved['operation_id'], op)
        with self.assertRaises(RecoveryRequired):
            edits.edit_acks(root, case.source, library, payload, queue_id=op, kind='grid')
        with self.assertRaises(RecoveryRequired):
            edits.edit_acks(root, case.source, library, dict(payload, slot=1), queue_id=op, kind='cue')
        result = edits.completion_path(root, op)
        hidden = result.with_suffix('.held')
        result.rename(hidden)
        with self.assertRaises((FileNotFoundError, RecoveryRequired)):
            readback()
        hidden.rename(result)
        self.assertTrue((root / 'baselines' / ticket.baseline_id).exists())
        repo.save({'settings': {'pending_prep_edits': []}}, native_acks=(ticket,))
        edits.retire_native_ack(repo, ticket)
        self.assertEqual(marker.read_bytes(), b'{"format":"another-domain"}')
        self.assertFalse(result.parent.exists())

    def test_pending_grid_result_blocks_reapplying_same_intent_after_reversal(self):
        from soundbox import rekordbox_grid_store as grids
        from soundbox.rekordbox_grid import clear_secondary_grid
        from tests.test_rekordbox_grid_store import GridSourceTransactions, UID
        case = GridSourceTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        repo = StateRepository(case.base / 'app/library.json')
        library = case.authority.library_id
        root = edits._root(repo.path.parent, str(case.source), library)
        store = grids.PilotGridStore(case.authority, root)
        # A first nudge clears the secondary witness. Start with it already cleared.
        case.ext_path.write_bytes(clear_secondary_grid(case.ext))
        jobs = []
        requests = []
        for shift in (1, -1):
            op = str(uuid4())
            request = grids.GridEdit('2', UID, store.snapshot().revision, 'shift', shift)
            requests.append(request)
            jobs.append(dict(source=str(case.source), library_id=library, operations=[dict(id=op, kind='grid')],
                             prepared=dict(kind='grid', operation_id=op, request=json.loads(json.dumps(asdict(request))))))
            repo.save({'settings': {'pending_prep_edits': jobs}})
            self.assertTrue(store.apply(request))
        self.assertEqual(store.snapshot().revision, requests[0].revision)
        before = case.source.read_bytes(), case.dat_path.read_bytes(), case.ext_path.read_bytes()
        with self.assertRaises(RecoveryRequired):
            store.apply(requests[0])
        self.assertEqual((case.source.read_bytes(), case.dat_path.read_bytes(), case.ext_path.read_bytes()), before)
        self.assertFalse(store.journal.exists())


class GridRetirement(TestCase):
    def test_journal_probe_error_cannot_authorize_cleanup(self):
        import errno
        from soundbox import rekordbox_grid_store as grids
        from tests.test_rekordbox_grid_store import GridSourceTransactions
        case = GridSourceTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        store = case.store

        def interrupt(phase):
            if phase == 'journal-retired':
                raise OSError(phase)

        with mock.patch.object(grids, '_fault', interrupt), self.assertRaisesRegex(OSError, 'journal-retired'):
            store.apply(case.request())
        prior = {p.name: p.read_bytes() for p in store.payloads.iterdir()}
        stat = os.stat

        def unavailable(path, *args, **kwargs):
            if str(path) == str(store.journal):
                raise OSError(errno.EIO, 'cannot observe journal')
            return stat(path, *args, **kwargs)

        with mock.patch('os.stat', unavailable), self.assertRaisesRegex(OSError, 'cannot observe journal'):
            store._cleanup_completed()
        self.assertEqual({p.name: p.read_bytes() for p in store.payloads.iterdir()}, prior)

    def test_rollback_preserves_substituted_payloads_before_any_retirement(self):
        from soundbox import rekordbox_grid_store as grids
        from tests.test_rekordbox_grid_store import GridSourceTransactions
        case = GridSourceTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        store = case.store

        def interrupt(phase):
            if phase in ('before-commit', 'journal-retired'):
                raise OSError(phase)

        with mock.patch.object(grids, '_fault', interrupt):
            with self.assertRaisesRegex(OSError, 'before-commit'):
                store.apply(case.request())
            with self.assertRaisesRegex(OSError, 'journal-retired'):
                store.recover()
        self.assertEqual(json.loads(store.completed.read_bytes())['outcome'], 'rolled-back')
        path = store.payloads / 'before.DAT'
        original = path.read_bytes()
        path.write_bytes(b'not ours')
        with self.assertRaises(RecoveryRequired):
            store.recover()
        self.assertEqual(path.read_bytes(), b'not ours')
        replacement = case.base / 'same-bytes'
        replacement.write_bytes(original)
        replacement.replace(path)
        prior = {p.name: (p.stat().st_ino, p.read_bytes()) for p in store.payloads.iterdir()}
        with self.assertRaises(RecoveryRequired):
            store.recover()
        self.assertEqual({p.name: (p.stat().st_ino, p.read_bytes()) for p in store.payloads.iterdir()}, prior)
        self.assertEqual(case.dat_path.read_bytes(), case.dat)
        self.assertEqual(case.ext_path.read_bytes(), case.ext)

    def test_payloads_survive_a_partial_move_and_remain_until_verified_queue_commit(self):
        from soundbox import rekordbox_grid_store as grids
        from tests.test_rekordbox_grid_store import GridSourceTransactions
        case = GridSourceTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        repo = StateRepository(case.base / 'app/library.json')
        library_id = case.authority.library_id
        root = edits._root(repo.path.parent, str(case.source), library_id)
        store = grids.PilotGridStore(case.authority, root)
        op = str(uuid4())
        request = case.request()
        job = dict(source=str(case.source), library_id=library_id, operations=[dict(id=op, kind='grid')],
                   prepared=dict(kind='grid', operation_id=op, request=json.loads(json.dumps(asdict(request)))))
        repo.save({'settings': {'pending_prep_edits': [job]}})

        def interrupt(phase):
            if phase == 'payload-retired':
                raise OSError('partial grid move')

        with mock.patch.object(grids, '_fault', interrupt), self.assertRaises(RecoveryRequired) as caught:
            store.apply(request)
        self.assertIsInstance(caught.exception.__cause__, OSError)
        self.assertEqual(str(caught.exception.__cause__), 'partial grid move')
        self.assertTrue(store.payloads.exists())
        self.assertFalse(store.journal.exists())
        reopened = grids.PilotGridStore(case.authority, root)
        prior = {p.name: p.read_bytes() for p in store.payloads.iterdir()}
        folder = edits.completion_path(root, op).parent
        moved, = [path for path in folder.iterdir() if path.name != '.sealed']
        original = moved.read_bytes()
        moved.write_bytes(b'unrelated replacement')
        with self.assertRaises(RecoveryRequired):
            reopened.recover()
        self.assertEqual({p.name: p.read_bytes() for p in store.payloads.iterdir()}, prior)
        self.assertEqual(moved.read_bytes(), b'unrelated replacement')
        moved.write_bytes(original)
        reopened.recover()
        self.assertFalse(store.payloads.exists())
        with self.assertRaises(RecoveryRequired):
            edits.edit_acks(root, case.source, library_id, job['prepared']['request'],
                            queue_id=uuid4().hex, kind='grid')
        ticket, = edits.edit_acks(root, case.source, library_id, job['prepared']['request'],
                                  queue_id=op, kind='grid')
        result = edits.completion_path(root, ticket.operation_id).parent
        for role, before, path in (('DAT', case.dat, case.dat_path), ('EXT', case.ext, case.ext_path)):
            self.assertEqual((result / ('before.' + role)).read_bytes(), before)
            self.assertEqual((result / ('after.' + role)).read_bytes(), path.read_bytes())
        state = case.dat_path.read_bytes(), case.ext_path.read_bytes()
        self.assertNotEqual(state[0], case.dat)
        self.assertFalse(pending_acks(repo))
        repo.save({'settings': {'pending_prep_edits': []}}, native_acks=(ticket,))
        self.assertTrue(result.exists())
        edits.retire_native_ack(repo, ticket)
        self.assertFalse(result.exists())
        self.assertEqual((case.dat_path.read_bytes(), case.ext_path.read_bytes()), state)
        self.assertFalse(pending_acks(repo))
        self.assertNotIn('files', json.loads(store.completed.read_bytes()))

    def test_verified_legacy_folder_moves_intact_and_ambiguous_payload_stays_in_place(self):
        from soundbox import rekordbox_grid_store as grids
        from tests.test_rekordbox_grid_store import GridSourceTransactions
        case = GridSourceTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        store = case.store

        def interrupt(phase):
            if phase == 'journal-retired':
                raise OSError('lost before payload cleanup')

        with mock.patch.object(grids, '_fault', interrupt), self.assertRaisesRegex(OSError, 'lost before'):
            store.apply(case.request())
        prior = json.loads(store.completed.read_bytes())
        for key in ('baseline_id', 'baseline_seal', 'queue_id'):
            del prior[key]
        legacy = case.root / 'grid-completed.json'
        legacy.write_text(json.dumps(prior))
        store.completed.unlink()
        folder_id = store.payloads.stat().st_ino
        evidence = {path.name: (path.stat().st_ino, path.read_bytes()) for path in store.payloads.iterdir()}
        before = store.payloads / 'before.DAT'
        before.write_bytes(b'incomplete legacy evidence')
        with self.assertRaises(RecoveryRequired):
            store.recover()
        self.assertEqual(before.read_bytes(), b'incomplete legacy evidence')
        before.write_bytes(evidence[before.name][1])
        store.recover()
        archived, = case.root.glob('legacy-grid-*')
        self.assertEqual(archived.stat().st_ino, folder_id)
        self.assertEqual({p.name: (p.stat().st_ino, p.read_bytes()) for p in archived.iterdir()}, evidence)
        cold = grids.PilotGridStore(case.authority, case.root)
        self.assertIsNone(cold.recover())
        self.assertEqual(json.loads(legacy.read_bytes()), prior)
        self.assertEqual(archived.stat().st_ino, folder_id)
