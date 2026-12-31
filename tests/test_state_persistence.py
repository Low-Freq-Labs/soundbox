"""Disposable failure/race fixtures for canonical state; never live AppData."""
import json
import os
from pathlib import Path
import tempfile
import threading
import subprocess
import sys
import unittest
from unittest import mock
import zipfile

from soundbox import backup
from soundbox.artwork import ArtCache, ArtResult
from soundbox.state_io import StateArea, StateChangedError, state_area
from soundbox.state_repository import InvalidState, StateRepository, validate_state


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob('*') if p.is_file()
            and '.state-transaction' not in p.parts}


def fixture(root, name, *, history=False):
    root.mkdir(parents=True)
    (root / 'library.json').write_text(json.dumps({'custom': {name: ['1']}}))
    (root / 'art').mkdir()
    (root / 'art' / 'index.json').write_text(
        json.dumps({'1': {'status': 'ok', 'ext': 'jpg'}}))
    (root / 'art' / '1.jpg').write_bytes(name.encode())
    (root / 'backups').mkdir()
    (root / 'backups' / 'library-old.json').write_text('{}')
    if history and name == 'new':
        # Two absent history members replace the old whole-directory swap.
        for i in range(2):
            (root / 'backups' / f'library-new-{i}.json').write_text('{}')
    if history:
        from soundbox import graveyard_history
        from tests.test_graveyard_history import document
        value=document(local=name)
        path=root/graveyard_history.DIRECTORY/graveyard_history.filename(value['source'],value['library_id'])
        path.parent.mkdir();path.write_bytes(graveyard_history.encode(value))
    return root


class RestoreTransactions(unittest.TestCase):
    def test_every_rename_boundary_rolls_back_exact_bytes(self):
        # Library, rotating history, artwork and historical song identities.
        for failure_at in range(1, 9):
            with self.subTest(boundary=failure_at), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                live = fixture(root / 'live', 'old',history=True)
                src = fixture(root / 'source', 'new',history=True)
                before = snapshot(live)
                original = os.replace
                count = 0

                def fail(source, dest):
                    nonlocal count
                    source, dest = Path(source), Path(dest)
                    if ((source.parent.name == '.state-transaction' and source.name.startswith('new-'))
                            or (dest.parent.name == '.state-transaction' and dest.name.startswith('old-'))):
                        count += 1
                        if count == failure_at:
                            raise OSError('injected publication failure')
                    return original(source, dest)

                with mock.patch('soundbox.state_io.os.replace', side_effect=fail):
                    with self.assertRaises(OSError):
                        backup.restore_backup(live, src)
                self.assertEqual(snapshot(live), before)
                self.assertFalse((live / '.state-transaction').exists())

    def test_interrupted_publication_recovers_on_new_owner(self):
        class Crash(BaseException):
            pass
        for failure_at in range(1, 9):
            with self.subTest(boundary=failure_at), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                live = fixture(root / 'live', 'old',history=True)
                src = fixture(root / 'source', 'new',history=True)
                before = snapshot(live)
                original = os.replace
                count = 0

                def crash(source, dest):
                    nonlocal count
                    result = original(source, dest)
                    source, dest = Path(source), Path(dest)
                    if ((source.parent.name == '.state-transaction' and source.name.startswith('new-'))
                            or (dest.parent.name == '.state-transaction' and dest.name.startswith('old-'))):
                        count += 1
                        if count == failure_at:
                            raise Crash()
                    return result

                with mock.patch('soundbox.state_io.os.replace', side_effect=crash):
                    with self.assertRaises(Crash):
                        backup.restore_backup(live, src)
                StateArea(live).recover()
                self.assertEqual(snapshot(live), before)

    def test_process_loss_recovers_library_and_historical_identity_directory_together(self):
        from soundbox import graveyard_history
        child='''
import os,sys,tempfile
from pathlib import Path
from soundbox import backup,state_io
tempfile.tempdir=sys.argv[3]
original=state_io.os.replace
count=0
def publish(source,destination):
    global count
    result=original(source,destination)
    source,destination=Path(source),Path(destination)
    if ((source.parent.name=='.state-transaction' and source.name.startswith('new-'))
        or (destination.parent.name=='.state-transaction' and destination.name.startswith('old-'))):
        count+=1
        if str(count)==sys.argv[4]:os._exit(73)
    if destination.name=='.state-retired' and sys.argv[4]=='committed':os._exit(73)
    return result
state_io.os.replace=publish
backup.restore_backup(sys.argv[1],sys.argv[2])
'''
        for boundary in (*map(str,range(1,9)),'committed'):
            with self.subTest(boundary=boundary),tempfile.TemporaryDirectory() as folder:
                root=Path(folder).resolve();live=fixture(root/'live','old',history=True)
                selected=fixture(root/'selected','new',history=True);scratch=root/'scratch';scratch.mkdir()
                before=snapshot(live)
                result=subprocess.run([sys.executable,'-c',child,str(live),str(selected),str(scratch),boundary],
                    capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,73,result.stderr)
                StateArea(live).recover()
                if boundary=='committed':
                    self.assertEqual(json.loads((live/'library.json').read_bytes())['custom'],{'new':['1']})
                    rows=next(iter(graveyard_history.directory(live/graveyard_history.DIRECTORY).values()))[1]['tracks']
                    self.assertEqual(set(rows),{'old','new'})
                else:self.assertEqual(snapshot(live),before)
                self.assertFalse((live/'.state-transaction').exists())
                self.assertFalse((live/'.state-retired').exists())

    def test_failed_rollback_retains_recovery_and_blocks_more_writes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            src = fixture(root / 'source', 'new')
            before = snapshot(live)
            original = os.replace

            def fail(source, dest):
                if Path(source).parent.name == '.state-transaction' and Path(source).name.startswith(('new-', 'old-')):
                    raise OSError('device full')
                return original(source, dest)

            with mock.patch('soundbox.state_io.os.replace', side_effect=fail):
                with self.assertRaises(OSError):
                    backup.restore_backup(live, src)
            self.assertTrue((live / '.state-transaction').exists())
            with self.assertRaisesRegex(OSError, 'recovery is pending'):
                state_area(live).publish({'library.json': b'{}'})
            StateArea(live).recover()
            self.assertEqual(snapshot(live), before)

    def test_stage_failure_and_bad_input_leave_live_state_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            src = fixture(root / 'source', 'new')
            before = snapshot(live)
            with mock.patch('soundbox.backup.copy_state', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    backup.restore_backup(live, src)
            self.assertEqual(snapshot(live), before)
            (src / 'art' / '1.jpg').unlink()
            with self.assertRaises(ValueError):
                backup.restore_backup(live, src)
            self.assertEqual(snapshot(live), before)

    def test_archive_bounds_links_traversal_and_duplicates_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            before = snapshot(live)
            for name in ('../escape', '/absolute', 'art/../x', 'art\\x', 'art//x'):
                zpath = root / 'bad.zip'
                with zipfile.ZipFile(zpath, 'w') as z:
                    z.writestr('library.json', '{}')
                    z.writestr(name, 'bad')
                with self.assertRaises(ValueError):
                    backup.restore_backup(live, zpath)
            zpath = root / 'bad.zip'
            with zipfile.ZipFile(zpath, 'w') as z:
                z.writestr('library.json', '{}')
                link = zipfile.ZipInfo('art/link')
                link.create_system = 3
                link.external_attr = 0o120777 << 16
                z.writestr(link, '../../elsewhere')
            with self.assertRaises(ValueError):
                backup.restore_backup(live, zpath)
            with zipfile.ZipFile(zpath, 'w') as z:
                z.writestr('library.json', '{}')
                z.writestr('art/X', 'a')
                z.writestr('art/x', 'b')
            with self.assertRaises(ValueError):
                backup.restore_backup(live, zpath)
            with mock.patch('soundbox.backup._MAX_BYTES', 1):
                with self.assertRaises(ValueError):
                    backup.restore_backup(live, zpath)
            src = fixture(root / 'source', 'new')
            (src / 'art' / 'bad').symlink_to(root / 'absent')
            with self.assertRaises(ValueError):
                backup.restore_backup(live, src)
            self.assertEqual(snapshot(live), before)

    def test_success_fences_stale_artwork_and_library_writers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            src = fixture(root / 'source', 'new')
            cache = ArtCache(live / 'art')
            repo = StateRepository(live / 'library.json')
            repo.load()
            backup.restore_backup(live, src)
            after = snapshot(live)
            with self.assertRaises(StateChangedError):
                cache.store_none('late')
            with self.assertRaises(StateChangedError):
                repo.save({'custom': {'stale': []}})
            self.assertEqual(snapshot(live), after)
            self.assertEqual(repo.load()['custom'], {'new': ['1']})

    def test_existing_zip_survives_compression_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            dest = root / 'backup.zip'
            dest.write_bytes(b'existing backup')
            with mock.patch.object(zipfile.ZipFile, 'write', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    backup.export_backup(live, dest)
            self.assertEqual(dest.read_bytes(), b'existing backup')


class ArtworkPublication(unittest.TestCase):
    def test_concurrent_instances_serialize_without_lost_updates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'art'
            caches = [ArtCache(root), ArtCache(root)]
            barrier = threading.Barrier(3)
            errors = []

            def write(cache, tid):
                try:
                    barrier.wait()
                    cache.store_none(tid)
                except Exception as exc:
                    errors.append(exc)
            workers = [threading.Thread(target=write, args=(cache, str(i)))
                       for i, cache in enumerate(caches)]
            for worker in workers:
                worker.start()
            barrier.wait()
            for worker in workers:
                worker.join(5)
                self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(set(ArtCache(root).index), {'0', '1'})

    def test_image_index_and_memory_rollback_together(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'art'
            cache = ArtCache(root)
            cache.store_ok('1', ArtResult(b'old', 'image/jpeg', 1.0, 'local', 'old'))
            before = snapshot(root)
            index = json.loads(json.dumps(cache.index))
            original = os.replace

            def fail(source, dest):
                if Path(source).name.startswith('new-') and Path(dest).name == 'index.json':
                    raise OSError('index failed')
                return original(source, dest)
            with mock.patch('soundbox.state_io.os.replace', side_effect=fail):
                with self.assertRaises(OSError):
                    cache.store_ok('1', ArtResult(b'new', 'image/jpeg', 1.0, 'local', 'new'))
            self.assertEqual(cache.index, index)
            self.assertEqual(snapshot(root), before)
            with mock.patch('soundbox.state_io.os.replace', side_effect=fail):
                with self.assertRaises(OSError):
                    cache.block('1')
            self.assertEqual(cache.index, index)
            self.assertEqual(snapshot(root), before)

    def test_backup_blocks_art_publication_until_snapshot_complete(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = fixture(root / 'live', 'old')
            cache = ArtCache(live / 'art')
            entered, release, written = threading.Event(), threading.Event(), threading.Event()
            original = backup.copy_state
            errors = []

            def pause(source, dest):
                if Path(source).name == 'library.json':
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError('test coordination')
                return original(source, dest)

            def run_backup():
                try:
                    backup.export_backup(live, root / 'copy.zip')
                except Exception as exc:
                    errors.append(exc)

            def write():
                cache.block('1')
                written.set()

            with mock.patch('soundbox.backup.copy_state', side_effect=pause):
                copier = threading.Thread(target=run_backup)
                copier.start()
                self.assertTrue(entered.wait(5))
                writer = threading.Thread(target=write)
                writer.start()
                try:
                    self.assertFalse(written.wait(.05))
                finally:
                    release.set()
                    copier.join(5)
                    writer.join(5)
            self.assertEqual(errors, [])
            with zipfile.ZipFile(root / 'copy.zip') as z:
                self.assertEqual(z.read('art/1.jpg'), b'old')
                self.assertEqual(json.loads(z.read('art/index.json'))['1']['status'], 'ok')
            self.assertEqual(cache.status('1'), 'blocked')


class LibraryRepository(unittest.TestCase):
    def test_load_detaches_once_and_public_validation_still_detaches(self):
        from soundbox import state_repository
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            path.write_text(json.dumps({'custom': {'Set': ['1']},
                                        'extensions': {'nested': ['original']}}))
            repo = StateRepository(path)
            detach = state_repository.copy.deepcopy
            with mock.patch.object(state_repository.copy, 'deepcopy', wraps=detach) as copies:
                loaded = repo.load()
            self.assertEqual(copies.call_count, 1)
            loaded['custom']['Set'].append('late')
            loaded['extensions']['nested'].append('late')
            repo.save({'settings': {}})
            saved = json.loads(path.read_bytes())
            self.assertEqual(saved['custom']['Set'], ['1'])
            self.assertEqual(saved['extensions']['nested'], ['original'])
            checked = validate_state(saved)
            checked['custom']['Set'].append('detached')
            self.assertEqual(saved['custom']['Set'], ['1'])

    def test_exact_noop_avoids_full_copy_encoding_and_publication(self):
        from soundbox import state_repository
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            values = {'custom': {'Set': [str(i) for i in range(1000)]},
                      'extensions': {'ordered': {'one': 1.0, 'two': True}}}
            repo.save(values)
            before = path.read_bytes()
            with (
                mock.patch.object(state_repository, 'validate_state',
                                  side_effect=AssertionError('No-op revalidated')),
                mock.patch.object(state_repository.json, 'dumps',
                                  side_effect=AssertionError('No-op reencoded')),
                mock.patch.object(repo.area, 'publish',
                                  side_effect=AssertionError('No-op republished')),
            ):
                repo.save(values)
            self.assertEqual(path.read_bytes(), before)
            values['custom']['Set'].append('after-save')
            repo.save({'settings': {}})
            self.assertNotIn('after-save', json.loads(path.read_bytes())['custom']['Set'])

    def test_noop_hint_preserves_json_types_zero_sign_and_object_order(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            repo.save({'settings': {'hide_untracked': True},
                       'custom': {'First': [], 'Second': []},
                       'extension': {'number': 1.0, 'zero': 0.0}})
            with self.assertRaises(InvalidState):
                repo.save({'settings': {'hide_untracked': 1}})
            repo.save({'custom': {'Second': [], 'First': []}})
            payload = path.read_text()
            self.assertLess(payload.index('"Second"'), payload.index('"First"'))
            repo.save({'extension': {'number': 1, 'zero': -0.0}})
            payload = path.read_text()
            self.assertLess(payload.index('"Second"'), payload.index('"First"'))
            self.assertIn('"number": 1,', payload)
            self.assertIn('"zero": -0.0', payload)

    def test_changed_scalar_skips_unrelated_nested_noop_comparison(self):
        from soundbox import state_repository
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            nested = {'opaque': [[1, 2, 3]]}
            values = {'settings': {'future': nested, 'waveform_zoom': 1}}
            repo.save(values)
            before = path.read_bytes()
            values['settings']['waveform_zoom'] = 2
            compare = state_repository._same_json

            def bounded(left, right):
                if left is nested:
                    raise AssertionError('Changed control compared unrelated nested data')
                return compare(left, right)

            with mock.patch.object(state_repository, '_same_json', side_effect=bounded):
                repo.save(values)
            self.assertNotEqual(path.read_bytes(), before)
            saved = json.loads(path.read_bytes())
            self.assertEqual(saved['settings'], values['settings'])
            nested['opaque'][0].append('caller mutation')
            self.assertEqual(repo._document, saved)

    def test_noop_hint_does_not_hide_missing_or_replaced_state(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            values = {'custom': {'Set': ['1']}}
            repo.save(values)
            before = path.read_bytes()
            path.unlink()
            repo.save(values)
            self.assertEqual(path.read_bytes(), before)
            replacement = path.with_name('replacement.json')
            replacement.write_bytes(before.replace(b'"1"', b'"2"'))
            replacement.replace(path)
            repo.save(values)
            self.assertEqual(path.read_bytes(), before)

    def test_backup_reuses_only_exact_previously_validated_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            repo.save({'custom': {'Set': ['1', '2']},
                       'extensions': {'opaque': {'preserved': [1, 2]}}})
            expected = path.read_bytes()
            reads = []
            original_read = Path.read_bytes

            def read(current):
                if current == path:
                    reads.append(current)
                return original_read(current)

            with mock.patch.object(Path, 'read_bytes', read), mock.patch(
                    'soundbox.state_repository.validate_state',
                    side_effect=AssertionError('Exact saved bytes were revalidated')):
                repo.backup()
            self.assertEqual(len(reads), 1)
            self.assertEqual(path.read_bytes(), expected)
            copies = list((path.parent / 'backups').glob('library-*.json'))
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].read_bytes(), expected)

    def test_recent_backup_never_hides_same_size_corruption(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            repo.save({'custom': {'Set': ['1', '2']}})
            repo.backup()
            old = path.stat()
            corrupt = path.read_bytes().replace(b'"custom"', b'"custo!"').replace(
                b'"Set": [', b'"Set": {', 1)
            self.assertEqual(len(corrupt), old.st_size)
            path.write_bytes(corrupt)
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            with self.assertRaises(ValueError):
                repo.backup()
            self.assertEqual(path.read_bytes(), corrupt)
            self.assertEqual(len(list((path.parent / 'backups').glob('library-*.json'))), 1)

    def test_changed_valid_backup_bytes_still_receive_full_validation(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            repo = StateRepository(path)
            repo.save({'custom': {'Set': ['1']}})
            changed = path.read_bytes().replace(b'"1"', b'"2"')
            path.write_bytes(changed)
            with mock.patch('soundbox.state_repository.validate_state',
                            wraps=validate_state) as validate:
                repo.backup()
            validate.assert_called_once()
            self.assertEqual(path.read_bytes(), changed)
            copies = list((path.parent / 'backups').glob('library-*.json'))
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].read_bytes(), changed)

    def test_schema_and_extension_roundtrip(self):
        for data in ([], None, {'custom': []}, {'custom': {'bad': 2}},
                     {'hidden_tracks': 42}, {'imported': {'1': False}},
                     {'artist_overrides': {'1': []}}):
            with self.subTest(data=data), self.assertRaises(InvalidState):
                validate_state(data)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            original = {'extensions': {'provider.v1': {'enabled': True, 'opaque': [3]}},
                        'unknown_future': {'nested': None}, 'custom': {'Old': ['1']}}
            path.write_text(json.dumps(original))
            repo = StateRepository(path)
            repo.load()
            repo.save({'custom': {'New': ['2']}})
            saved = json.loads(path.read_text())
            self.assertEqual(saved, {**original, 'custom': {'New': ['2']}})

    def test_invalid_shape_requires_explicit_valid_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / 'library.json'
            path.write_text('[]')
            (root / 'backups').mkdir()
            (root / 'backups' / 'good.json').write_text('{"custom":{"Recovered":["1"]}}')
            (root / 'backups' / 'bad.json').write_text('{"custom":42}')
            repo = StateRepository(path)
            self.assertEqual(repo.load(), {})
            self.assertFalse(repo.writable)
            self.assertEqual(repo.recovery.damaged.read_text(), '[]')
            with self.assertRaises(ValueError):
                backup.restore_backup(root, root / 'backups/bad.json')
            self.assertEqual(path.read_text(), '[]')
            backup.restore_backup(root, root / 'backups/good.json')
            self.assertEqual(repo.load()['custom'], {'Recovered': ['1']})
            self.assertTrue(repo.writable)

    def test_no_valid_backup_disables_autosave_preserves_corrupt_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            path.write_text('not json')
            repo = StateRepository(path)
            self.assertEqual(repo.load(), {})
            with self.assertRaises(OSError):
                repo.save({'custom': {}})
            self.assertEqual(path.read_text(), 'not json')
            self.assertEqual(repo.recovery.damaged.read_text(), 'not json')

    def test_durability_failure_does_not_publish_new_state(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'library.json'
            path.write_text('{"custom":{"Old":["1"]}}')
            repo = StateRepository(path)
            repo.load()
            before = path.read_bytes()
            with mock.patch('soundbox.state_io.os.fsync', side_effect=OSError('disk failed')):
                with self.assertRaises(OSError):
                    repo.save({'custom': {}})
            self.assertEqual(path.read_bytes(), before)


class PayloadDurability(unittest.TestCase):
    def test_fsync_precedes_publication_and_failure_preserves_vacancy(self):
        from soundbox.sync import _safe_copy
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src, dest = root / 'source', root / 'target'
            src.write_bytes(b'payload')
            events = []
            replace = os.replace
            fsync = os.fsync
            with mock.patch('soundbox.sync.os.fsync', side_effect=lambda fd: (events.append('flush'), fsync(fd))[-1]), \
                    mock.patch('soundbox.sync.os.replace', side_effect=lambda a, b, **kw: (events.append('publish'), replace(a, b, **kw))[-1]):
                _safe_copy(src, dest)
            self.assertEqual(events, ['flush', 'publish'])
            self.assertEqual(dest.read_bytes(), src.read_bytes())
            dest.unlink()
            with mock.patch('soundbox.sync.os.fsync', side_effect=OSError('flush failed')):
                with self.assertRaises(OSError):
                    _safe_copy(src, dest)
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_name('target.sbpart').exists())
            self.assertEqual(src.read_bytes(), b'payload')


class LocalArtworkBoundary(unittest.TestCase):
    def test_local_artwork_works_without_provider_imports_or_network(self):
        import subprocess
        import sys
        script = '''
import importlib.abc
import socket
import sys
import tempfile
from pathlib import Path
class NoProvider(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in ("soundbox_personal", "yt_dlp") or fullname.startswith(("soundbox_personal.", "yt_dlp.")):
            raise AssertionError("provider imported: " + fullname)
sys.meta_path.insert(0, NoProvider())
def denied(*args, **kwargs):
    raise AssertionError("network attempted")
socket.create_connection = denied
from soundbox.artwork import ArtCache, ArtResult
with tempfile.TemporaryDirectory() as td:
    cache = ArtCache(Path(td) / "art")
    cache.store_ok("local", ArtResult(b"image", "image/jpeg", 1.0, "file:///fixture", "fixture"))
    assert cache.image_path("local").read_bytes() == b"image"
    cache.block("local")
    assert cache.status("local") == "blocked"
'''
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class JournalRetirement(unittest.TestCase):
    def test_crash_during_committed_cleanup_never_rolls_back_a_subset(self):
        class Crash(BaseException):
            pass
        from soundbox import state_io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            (root / 'library.json').write_bytes(b'old library')
            (root / 'art').mkdir()
            (root / 'art' / 'index.json').write_bytes(b'old art')
            original = state_io._remove

            def crash(path):
                if path == area.retired:
                    (path / 'committed').unlink()
                    (path / 'old-0').unlink()
                    raise Crash()
                return original(path)
            with mock.patch('soundbox.state_io._remove', side_effect=crash):
                with self.assertRaises(Crash):
                    area.publish({'library.json': b'new library', 'art/index.json': b'new art'})
            StateArea(root).recover()
            self.assertEqual((root / 'library.json').read_bytes(), b'new library')
            self.assertEqual((root / 'art' / 'index.json').read_bytes(), b'new art')
            self.assertFalse(area.retired.exists())


class JournalIOErrors(unittest.TestCase):
    def test_missing_staged_replacement_is_not_a_delete(self):
        from soundbox import state_io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            current = root / 'library.json'
            current.write_bytes(b'old')
            write = state_io.atomic_bytes

            def lose_replacement(path, data):
                write(path, data)
                if path == area.journal / 'old-0':
                    (area.journal / 'new-0').unlink()

            with mock.patch.object(state_io, 'atomic_bytes', lose_replacement):
                with self.assertRaises(FileNotFoundError):
                    area.publish({'library.json': b'new', '.native-acks/ticket': b'proof'})
            StateArea(root)
            self.assertEqual(current.read_bytes(), b'old')
            self.assertFalse((root / ".native-acks/ticket").exists())

    def test_stat_failure_never_changes_the_commit_decision(self):
        import errno
        from soundbox import state_io
        for name in ('library.json', 'journal.json', 'old-0', 'committed'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                area = StateArea(root)
                current = root / 'library.json'
                current.write_bytes(b'old')
                target = current if name == current.name else area.journal / name
                write, stat = state_io.atomic_bytes, os.stat
                armed = failed = False

                def cut(path, data):
                    nonlocal armed
                    if path == area.journal / 'committed' and name != 'committed':
                        armed = True
                        raise OSError(errno.ENOSPC, 'commit failed')
                    write(path, data)
                    if (name == current.name and path == area.journal / 'new-0') or path == area.journal / 'committed':
                        armed = True

                def unreadable(path, *args, **kwargs):
                    nonlocal failed
                    if armed and not failed and path == target:
                        failed = True
                        raise OSError(errno.EIO, 'stat failed')
                    return stat(path, *args, **kwargs)

                with mock.patch.object(state_io, 'atomic_bytes', cut), mock.patch.object(os, 'stat', unreadable):
                    if name == 'committed':
                        area.publish({'library.json': b'new', '.native-acks/ticket': b'proof'})
                    else:
                        with self.assertRaises(OSError):
                            area.publish({'library.json': b'new', '.native-acks/ticket': b'proof'})
                self.assertTrue(failed)
                StateArea(root)
                self.assertEqual(current.read_bytes(), b'new' if name == 'committed' else b'old')
                ticket = root / ".native-acks/ticket"
                if name == "committed":
                    self.assertEqual(ticket.read_bytes(), b"proof")
                else:
                    self.assertFalse(ticket.exists())
                self.assertFalse(area.journal.exists())

    def test_unknown_target_type_never_moves_the_live_file_as_a_directory(self):
        import errno
        from soundbox import state_io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            current = root / 'library.json'
            current.write_bytes(b'old')
            write, stat, replace = state_io.atomic_bytes, os.stat, os.replace
            armed = failed = False

            def prepare(path, data):
                nonlocal armed
                write(path, data)
                if path == area.journal / 'journal.json':
                    armed = True

            def unreadable(path, *args, **kwargs):
                nonlocal failed
                if armed and not failed and path == current:
                    failed = True
                    raise OSError(errno.EIO, 'unknown target type')
                return stat(path, *args, **kwargs)

            def observe(source, target):
                self.assertNotEqual(source, current)
                return replace(source, target)

            with (mock.patch.object(state_io, 'atomic_bytes', prepare),
                  mock.patch.object(os, 'stat', unreadable), mock.patch.object(os, 'replace', observe),
                  self.assertRaises(OSError) as error):
                area.publish({'library.json': b'new'})
            self.assertTrue(failed)
            self.assertEqual(error.exception.errno, errno.EIO)
            self.assertEqual(current.read_bytes(), b'old')
            self.assertFalse(area.journal.exists())

    def test_unknown_staging_directory_type_cannot_skip_sync(self):
        import errno
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            selected = root / 'selected'
            selected.mkdir()
            staged = area.journal / 'new-0'
            stat = os.stat
            failed = False

            def unreadable(path, *args, **kwargs):
                nonlocal failed
                if not failed and path == staged:
                    failed = True
                    raise OSError(errno.EIO, 'unknown staging directory type')
                return stat(path, *args, **kwargs)

            with mock.patch.object(os, 'stat', unreadable), self.assertRaises(OSError) as error:
                area.publish({'art': selected})
            self.assertTrue(failed)
            self.assertEqual(error.exception.errno, errno.EIO)
            self.assertFalse((root / 'art').exists())
            self.assertFalse(area.journal.exists())

    def test_staged_parent_sync_does_not_depend_on_a_best_effort_scan(self):
        import errno
        from soundbox import state_io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            selected = root / 'selected'
            leaf = Path('outer/inner/art.jpg')
            (selected / leaf.parent).mkdir(parents=True)
            (selected / leaf).write_bytes(b'image')
            staged = area.journal / 'new-0'
            scan, sync = os.scandir, state_io.sync_dir
            synced = []

            def unreadable(path):
                if not isinstance(path, int) and Path(path) == staged:
                    raise OSError(errno.EIO, 'unavailable directory listing')
                return scan(path)

            def observe(path):
                synced.append(path)
                sync(path)

            with mock.patch.object(os, 'scandir', unreadable), mock.patch.object(state_io, 'sync_dir', observe):
                area.publish({'art': selected})
            self.assertEqual((root / 'art' / leaf).read_bytes(), b'image')
            self.assertLess(synced.index(staged / leaf.parent), synced.index(staged / 'outer'))
            self.assertLess(synced.index(staged / 'outer'), synced.index(staged))

    def test_uncertain_commit_retains_both_versions_and_fences_retry_until_restart(self):
        import errno
        from soundbox import state_io
        for failure in ('unlink', 'sync-after-unlink'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                area = StateArea(root)
                library = root / 'library.json'
                library.write_bytes(b'pending')
                ticket = root / '.native-acks/one'
                marker = area.journal / 'committed'
                old = area.journal / 'old-0'
                events = []
                sync, unlink = state_io.sync_dir, os.unlink

                def interrupt(path):
                    if path == area.journal:
                        if not events and marker.exists():
                            events.append('marker')
                            raise OSError(errno.EIO, 'marker sync failed')
                        if events == ['marker', 'unlink']:
                            events.append('resync')
                            raise OSError(errno.ENOSPC, 'marker removal sync failed')
                    sync(path)

                def refuse(path, *args, **kwargs):
                    if path == marker:
                        events.append('unlink')
                        if failure == 'unlink':
                            raise OSError(errno.EACCES, 'marker removal refused')
                    unlink(path, *args, **kwargs)

                with (mock.patch.object(state_io, 'sync_dir', interrupt), mock.patch.object(os, 'unlink', refuse),
                      self.assertRaises(OSError) as error):
                    area.publish({'library.json': b'saved', '.native-acks/one': b'proof'})
                visible = failure == 'unlink'
                self.assertEqual(events, ['marker', 'unlink'] + ([] if visible else ['resync']))
                self.assertEqual(old.read_bytes(), b'pending')
                self.assertEqual(library.read_bytes(), b'saved')
                self.assertEqual(ticket.read_bytes(), b'proof')
                self.assertEqual(marker.exists(), visible)
                self.assertIsInstance(error.exception, state_io.StateRecoveryRequired)
                with self.assertRaises(state_io.StateRecoveryRequired):
                    area.publish({'library.json': b'retry'})
                self.assertEqual(old.read_bytes(), b'pending')
                StateArea(root)
                self.assertEqual(library.read_bytes(), b'saved' if visible else b'pending')
                self.assertEqual(ticket.exists(), visible)
                self.assertFalse(area.journal.exists())

    def test_cold_owner_requires_valid_durable_marker_before_discarding_original(self):
        from soundbox import state_io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            area = StateArea(root)
            area.journal.mkdir()
            (area.journal / 'journal.json').write_text('[{"path":"library.json","existed":true}]')
            (root / 'library.json').write_bytes(b'saved')
            old = area.journal / 'old-0'
            old.write_bytes(b'pending')
            marker = area.journal / 'committed'
            marker.write_bytes(b'?')
            with self.assertRaises(OSError):
                StateArea(root)
            self.assertEqual(old.read_bytes(), b'pending')
            marker.write_bytes(b'1')
            with (mock.patch.object(state_io, 'sync_dir', side_effect=OSError('storage unavailable')),
                  self.assertRaises(OSError)):
                StateArea(root)
            self.assertEqual(old.read_bytes(), b'pending')
            StateArea(root)
            self.assertFalse(area.journal.exists())
            self.assertEqual((root / 'library.json').read_bytes(), b'saved')
