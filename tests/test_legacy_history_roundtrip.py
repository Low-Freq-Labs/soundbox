"""Generated legacy history remains opaque through portable source round trips."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import builtins
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from soundbox import backup, graveyard, graveyard_history as history, source_truth
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository, read_state


RETIRED = '/soundbox-test-retired-history-never-open'


def historical_document(label, native_id):
    source = f'{RETIRED}/source-{label}/master.db'
    library_id = f'library-{label}'
    native_row = dict(ID=native_id, UUID=f'00000000-0000-4000-8000-{int(native_id):012d}')
    row_digest = hashlib.sha256(json.dumps(native_row, sort_keys=True).encode()).hexdigest()
    row = dict(id=native_id, uuid=native_row['UUID'],
               path=f'{RETIRED}/audio-{label}/old/../Exact Song {label}.wav',
               source=source, library_id=library_id,
               display=dict(title=f'Historical {label} — exact', artist=f'Artist {label}', size=123),
               proof=dict(kind='retained-exact-native-row',
                          provenance=f'{RETIRED}/retired-{label}/old/../row receipt.json',
                          row_sha256=row_digest))
    return dict(format=history.FORMAT, source=source, library_id=library_id, tracks={'shared': row})


def library_for(document):
    row = document['tracks']['shared']
    track = Track('shared', row['display']['title'], row['display']['artist'],
                  Path(row['path']).as_uri(), source_native_id=row['id'],
                  source_uuid=row['uuid'], source_native_path=row['path'])
    return Library({'shared': track}, [], Path(document['source']),
                   source_kind='rekordbox-db', source_library_id=document['library_id'])


class LegacyHistoryRoundTrip(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'state'
        self.repository = StateRepository(self.data / 'library.json')
        self.state = dict(title_overrides={'shared': 'Saved A title'},
                          artist_overrides={'shared': 'Saved A artist'},
                          artist_aliases={}, hidden_tracks={'shared': '2026-12-02'},
                          custom={'Saved A set': ['shared']}, playlist_removals={},
                          playlist_additions={}, settings={'track_info': {'shared': {'rating': '5'}}})
        self.repository.save(self.state)
        self.a = historical_document('A', '17')
        self.b = historical_document('B', '29')
        self.raw = {self.put_history(self.data, value).name: self.history_bytes(value)
                    for value in (self.a, self.b)}

    @staticmethod
    def history_bytes(document):
        # Whitespace, Unicode and lexical path spellings intentionally differ
        # from history.encode: unchanged archives retain their original bytes.
        return (json.dumps(document, ensure_ascii=False, indent=3) + '\n').encode()

    def put_history(self, root, document):
        path = graveyard.archive_path(root, document['source'], document['library_id'])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.history_bytes(document))
        return path

    @contextmanager
    def forbid_retired_path_io(self):
        def require_generated_path(path):
            if not isinstance(path, int):
                spelling = os.fsdecode(os.fspath(path))
                if spelling == RETIRED or spelling.startswith(RETIRED + '/'):
                    raise AssertionError(f'Historical source/audio/provenance IO: {spelling}')

        def guarded(original):
            def call(path, *args, **kwargs):
                require_generated_path(path)
                return original(path, *args, **kwargs)
            return call

        with ExitStack() as stack:
            for name in ('resolve', 'open', 'stat', 'lstat'):
                stack.enter_context(mock.patch.object(Path, name, guarded(getattr(Path, name))))
            for name in ('open', 'stat', 'lstat', 'readlink', 'scandir'):
                stack.enter_context(mock.patch.object(os, name, guarded(getattr(os, name))))
            stack.enter_context(mock.patch.object(builtins, 'open', guarded(builtins.open)))
            stack.enter_context(mock.patch('soundbox.rekordbox_write._connect',
                                          side_effect=AssertionError('History grants no native DB access')))
            yield

    @staticmethod
    def files(root):
        return {path.relative_to(root).as_posix(): path.read_bytes()
                for path in root.rglob('*') if path.is_file()}

    def assert_histories(self, root):
        observed = history.directory(root / history.DIRECTORY)
        self.assertEqual({name: raw for name, (raw, _document) in observed.items()}, self.raw)
        for expected in (self.a, self.b):
            name = history.filename(expected['source'], expected['library_id'])
            self.assertEqual(observed[name][1], expected)
            proof = observed[name][1]['tracks']['shared']['proof']
            self.assertFalse(graveyard._absence_proof(proof))
            self.assertEqual(set(proof), {'kind', 'provenance', 'row_sha256'})

    def test_exact_legacy_histories_survive_zip_folder_and_library_json_into_empty_roots(self):
        archive = self.root / 'portable.zip'
        with self.forbid_retired_path_io():
            backup.export_backup(self.data, archive)
            with zipfile.ZipFile(archive) as captured:
                for name, raw in self.raw.items():
                    self.assertEqual(captured.read(f'{history.DIRECTORY}/{name}'), raw)
            for kind, selected in (('zip', archive), ('folder', self.data),
                                   ('json', self.data / 'library.json')):
                with self.subTest(input=kind):
                    target = self.root / f'empty-{kind}'
                    target.mkdir()
                    self.assertEqual(list(target.iterdir()), [])
                    backup.restore_backup(target, selected)
                    self.assertEqual(read_state(target / 'library.json'), self.state)
                    self.assert_histories(target)
            self.assert_histories(self.data)

    def test_source_a_b_a_curation_and_reused_local_history_ids_survive_portable_restore(self):
        a, b = library_for(self.a), library_for(self.b)
        with self.forbid_retired_path_io():
            state = source_truth.stage_scope(read_state(self.repository.path), a, bootstrap=True)
            self.repository.save(state)
            state = source_truth.stage_scope(read_state(self.repository.path), b, previous=a)
            self.assertEqual(state['title_overrides'], {})
            state['title_overrides']['shared'] = 'Saved B title'
            state['artist_overrides']['shared'] = 'Saved B artist'
            state['custom']['Saved B set'] = ['shared']
            self.repository.save(state)
            self.assert_histories(self.data)

            state = source_truth.stage_scope(read_state(self.repository.path), a, previous=b)
            self.repository.save(state)
            self.assertEqual(state['title_overrides'], {'shared': 'Saved A title'})
            self.assertEqual(state['artist_overrides'], {'shared': 'Saved A artist'})
            self.assertEqual(state['custom'], {'Saved A set': ['shared']})
            partition = state['settings'][source_truth.CURATION]['partitions'][
                source_truth.scope_key(source_truth.scope(b))]
            self.assertEqual(partition['curation']['top']['title_overrides'], {'shared': 'Saved B title'})
            self.assertEqual(partition['curation']['top']['artist_overrides'], {'shared': 'Saved B artist'})
            archive = self.root / 'source-roundtrip.zip'
            backup.export_backup(self.data, archive)
            target = self.root / 'source-roundtrip-restored'
            target.mkdir()
            backup.restore_backup(target, archive)
            self.assertEqual(read_state(target / 'library.json'), state)
            self.assert_histories(target)
            returned = source_truth.stage_scope(read_state(target / 'library.json'), b, previous=a)
            self.assertEqual(returned['title_overrides'], {'shared': 'Saved B title'})
            self.assertEqual(returned['custom'], {'Saved B set': ['shared']})
            self.assert_histories(self.data)

    def test_unequal_retained_row_proof_conflict_preserves_both_inputs_for_every_restore_interface(self):
        archive = self.root / 'conflict-input.zip'
        with self.forbid_retired_path_io():
            backup.export_backup(self.data, archive)
            incoming_files = self.files(self.data)
            incoming_archive = archive.read_bytes()
            changed = deepcopy(self.a)
            changed['tracks']['shared']['proof']['row_sha256'] = 'f' * 64
            for kind, selected in (('zip', archive), ('folder', self.data),
                                   ('json', self.data / 'library.json')):
                with self.subTest(input=kind):
                    target = self.root / f'conflict-{kind}'
                    StateRepository(target / 'library.json').save({'settings': {'theme_accent': 'newer'}})
                    self.put_history(target, changed)
                    self.put_history(target, self.b)
                    sentinel = target / 'unrelated.txt'
                    sentinel.write_bytes(b'preserve current unrelated file')
                    before = self.files(target)
                    with self.assertRaisesRegex(ValueError, 'conflict'):
                        backup.restore_backup(target, selected)
                    self.assertEqual(self.files(target), before)
                    self.assertEqual(self.files(self.data), incoming_files)
                    self.assertEqual(archive.read_bytes(), incoming_archive)


if __name__ == '__main__':
    unittest.main()
