"""Disposable caches use exact existing writers across an owned engine process."""
from dataclasses import asdict, replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from soundbox import browser_cache, cache_process, libcache, library_codec
from soundbox.cache_process import CacheError, CacheProcess, VERSION
from soundbox.library import Library, LibraryTag, Playlist, TagCategory, Track
from soundbox.state_repository import StateRepository, read_state
from soundbox.worker_protocol import ProtocolError


def library():
    track = Track('one', '日本語', 'Artist', 'file:///never-open.wav', bpm='140',
        source_cues=[{'kind': 1, 'position': 24.0}], source_cue_revision='fresh',
        source_cue_refs=[{'UUID': 'cue', 'clock': 17}], source_tag_times={'tag': 1.5},
        source_tag_ids=['tag'], info={'opaque': [None, 1, 'x']}, source_native_id='native',
        source_native_path='/never-native.wav', source_uuid='uuid',
        source_metadata_raw={'ReleaseYear':None,'Rating':0,'HotCueAutoLoad':'','KeyID':'17'})
    return Library({'one': track}, [Playlist('Favorites', [], ['one', 'one'], 'p', ['one'], 'old')],
        Path('/never/master.db'), source_kind='rekordbox-db', source_library_id='source',
        hidden_ids={'hidden'}, removed_by_playlist={'p': ['hidden']}, title_junk=['junk'],
        source_binding_issues={'unavailable': 'Missing native identity'},
        source_tags=[LibraryTag('tag', 'House', 'Genre', 'tag-uuid', 'cat', 'cat-uuid')],
        source_tag_categories=[TagCategory('cat', 'Genre', 'cat-uuid')],
        source_playlist_catalog={'revision': 'raw', 'nodes': [{'id': 'p', 'clock': 5}],
                                 'members': [{'id': 'member', 'ContentID': 'native'}]})


class FullLibraryCodec(unittest.TestCase):
    def test_full_values_mapping_keys_and_duplicate_occurrences_survive(self):
        original = library()
        original.tracks_by_id = {'logical-map-key': original.tracks_by_id['one']}
        receiver = library_codec.LibraryReceiver(library_codec.describe(original), max_records=100)
        for kind, field, values in library_codec.batches(original):receiver.add(kind, field, values)
        actual = receiver.finish()
        self.assertEqual(asdict(actual), asdict(original))
        self.assertIsInstance(actual.source, Path)
        self.assertEqual(actual.playlists[0].keys, ['one', 'one'])

    def test_incomplete_duplicate_schema_and_declared_count_changes_rejected(self):
        original = library()
        receiver = library_codec.LibraryReceiver(library_codec.describe(original), max_records=100)
        with self.assertRaisesRegex(ProtocolError, 'Incomplete'):receiver.finish()
        record = next(library_codec.batches(original))
        receiver.add(*record)
        with self.assertRaises(ProtocolError):receiver.add(*record)
        descriptor = library_codec.describe(original);descriptor['schema'] = ('old',)
        with self.assertRaises(ProtocolError):library_codec.LibraryReceiver(descriptor, max_records=100)
        with self.assertRaises(ProtocolError):library_codec.LibraryReceiver(library_codec.describe(original), max_records=0)


class DerivedCacheProcess(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lib = library()
        self.rows = {'one': self.lib.tracks_by_id['one'].to_row()}
        self.inputs = (frozenset({('one', '日本語', 'Artist')}), 'policy', '["trusted"]')
        self.service = CacheProcess(self.root / 'cache')
        self.addCleanup(self.service.close)

    def test_early_default_entry_prewarmed_once_and_matches_existing_bytes(self):
        reference = self.root / 'reference';reference.mkdir()
        libcache.dump(self.lib, reference / 'libcache.json')
        key = browser_cache.fingerprint(self.inputs)
        browser_cache.dump(reference / 'browsercache.json', key, self.rows)
        self.service.start();process = self.service.process
        self.service.start();self.assertIs(self.service.process, process)
        with mock.patch.object(libcache, 'dump', side_effect=AssertionError('No parent serialization')):
            self.service.write(self.lib, self.inputs, self.rows)
        for name in ('libcache.json', 'browsercache.json'):
            self.assertEqual((reference / name).read_bytes(), (self.root / 'cache' / name).read_bytes())
        self.service.close();self.assertEqual(process.returncode, 0)
        self.assertFalse(self.service.available)
        with self.assertRaises(ProtocolError):self.service.start()

    def test_serialization_failure_preserves_both_previous_files_then_next_job_succeeds(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        paths = [self.root / 'cache' / name for name in ('libcache.json', 'browsercache.json')]
        before = [path.read_bytes() for path in paths]
        bad_rows = {'one': {**self.rows['one'], 'title': float('nan')}}
        with self.assertRaises(CacheError):self.service.write(self.lib, self.inputs, bad_rows)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertTrue(self.service.available)
        self.service.write(self.lib, self.inputs, self.rows)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertFalse(list((self.root / 'cache').glob('.derived-cache-*')))

    def test_unsupported_record_aborts_without_replacing_previous_caches(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        before = (self.root / 'cache' / 'libcache.json').read_bytes()
        bad = replace(self.lib, tracks_by_id={'one': replace(self.lib.tracks_by_id['one'], info={'unsupported':object()})})
        with self.assertRaisesRegex(CacheError, 'unsupported'):self.service.write(bad, self.inputs, self.rows)
        self.assertEqual((self.root / 'cache' / 'libcache.json').read_bytes(), before)
        self.assertTrue(self.service.available)
        self.service.write(self.lib, self.inputs, self.rows)

    def test_large_single_record_and_input_header_keep_existing_cache_bytes(self):
        large = replace(self.lib, tracks_by_id={'one': replace(self.lib.tracks_by_id['one'],
            info={'comments':'x' * (1024**2 + 1)})})
        inputs = (self.inputs[0], 'header' * 200000)
        reference = self.root / 'large-reference';reference.mkdir()
        libcache.dump(large, reference / 'libcache.json')
        browser_cache.dump(reference / 'browsercache.json', browser_cache.fingerprint(inputs), self.rows)
        self.service.start();self.service.write(large, inputs, self.rows)
        for name in ('libcache.json', 'browsercache.json'):
            self.assertEqual((self.root / 'cache' / name).read_bytes(), (reference / name).read_bytes())

    def test_browser_destination_symlink_retains_original_skip_behavior(self):
        self.service.start()
        target = self.root / 'protected';target.write_bytes(b'retain external bytes')
        destination = self.root / 'cache' / 'browsercache.json';destination.symlink_to(target)
        self.service.write(self.lib, self.inputs, self.rows)
        self.assertTrue(destination.is_symlink())
        self.assertEqual(target.read_bytes(), b'retain external bytes')
        self.assertTrue((self.root / 'cache' / 'libcache.json').is_file())

    def test_worker_entry_excludes_desktop_macdefaults_and_qt(self):
        # The real early entry dispatch checks these modules before serving.
        # A sentinel engine probe additionally checks the imported server tree.
        actor = '''
import sys
from soundbox import cache_process
assert not any(name.startswith(('PySide6','desktop')) or name=='soundbox.macos_defaults' for name in sys.modules)
from soundbox.worker_entry import main
raise SystemExit(main(sys.argv[-4:]))
'''
        service = CacheProcess(self.root / 'guarded', command=(sys.executable, '-c', actor))
        self.addCleanup(service.close)
        service.start();service.write(self.lib, self.inputs, self.rows)
        service.close();self.assertEqual(service.process.returncode, 0)

    def test_frame_order_failure_retires_only_job_and_preserves_previous_snapshot(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        before = (self.root / 'cache' / 'libcache.json').read_bytes()
        channel = self.service._worker.channel
        nonce = self.service._nonce + 1
        channel.send(('begin', 'cache', VERSION, nonce, library_codec.describe(self.lib), None, None, 0, 0))
        self.assertEqual(channel.receive()[0], ('ack', 'cache', VERSION, nonce, 0))
        channel.send(('commit', 'cache', VERSION, nonce, 2))
        self.assertEqual(channel.receive()[0][:4], ('error', 'cache', VERSION, nonce))
        self.assertEqual((self.root / 'cache' / 'libcache.json').read_bytes(), before)
        self.service._nonce = nonce
        self.service.write(self.lib, self.inputs, self.rows)

    def test_explicit_retry_joins_failed_child_and_retains_service_nonce(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        old=self.service.process;nonce=self.service._nonce
        self.service._worker.invalidate(ProtocolError('Synthetic interrupted transport'))
        self.service.start()
        self.assertIsNotNone(old.returncode)
        self.assertIsNot(self.service.process,old)
        self.service.write(self.lib,self.inputs,self.rows)
        self.assertEqual(self.service._nonce,nonce+1)

    def test_prepare_uses_helper_encoder_and_returns_exact_immutable_bytes_without_publication(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        live = self.root / 'cache'
        before = {path.name: path.read_bytes() for path in live.iterdir() if path.is_file()}
        reference = self.root / 'reference.json';libcache.dump(self.lib, reference)
        process = self.service.process
        with mock.patch.object(libcache, 'dump', side_effect=AssertionError('No parent serialization')):
            payload = self.service.prepare(self.lib)
        self.assertIs(type(payload), bytes)
        self.assertEqual(payload, reference.read_bytes())
        self.assertEqual({path.name: path.read_bytes() for path in live.iterdir() if path.is_file()}, before)
        self.assertFalse(list(live.glob('.derived-cache-*')))
        self.assertIs(self.service.process, process)
        self.assertTrue(self.service.available)
        self.service.close();self.assertEqual(process.returncode, 0)

    def test_prepare_does_not_touch_absent_linked_or_directory_cache_destinations(self):
        self.service.start();live = self.root / 'cache'
        protected = self.root / 'protected';protected.write_bytes(b'Preserve unrelated bytes')
        for kind in ('absent', 'linked', 'directory'):
            with self.subTest(kind=kind):
                if kind == 'linked':
                    for name in ('libcache.json', 'browsercache.json'):(live / name).symlink_to(protected)
                elif kind == 'directory':
                    for name in ('libcache.json', 'browsercache.json'):
                        (live / name).unlink();(live / name).mkdir()
                        (live / name / 'keep.txt').write_bytes(b'Keep directory contents')
                before = {str(path.relative_to(live)): path.read_bytes() for path in live.rglob('*') if path.is_file()}
                payload = self.service.prepare(self.lib)
                self.assertGreater(len(payload), 0)
                self.assertEqual({str(path.relative_to(live)): path.read_bytes() for path in live.rglob('*') if path.is_file()}, before)
                self.assertEqual(protected.read_bytes(), b'Preserve unrelated bytes')
                self.assertFalse(list(live.glob('.derived-cache-*')))
                if kind == 'absent':
                    self.assertFalse((live / 'libcache.json').exists())
                    self.assertFalse((live / 'browsercache.json').exists())
                elif kind == 'linked':
                    self.assertTrue((live / 'libcache.json').is_symlink())
                    self.assertTrue((live / 'browsercache.json').is_symlink())

    def test_large_prepared_bytes_cross_frames_without_changing_existing_cache_ceiling(self):
        large = replace(self.lib, tracks_by_id={'one': replace(self.lib.tracks_by_id['one'],
                        info={'comments': 'x' * (2 * 1024**2)})})
        reference = self.root / 'reference.json';libcache.dump(large, reference)
        self.service.start()
        payload = self.service.prepare(large)
        self.assertGreater(len(payload), 1024**2)
        self.assertEqual(payload, reference.read_bytes())
        self.assertFalse((self.root / 'cache' / 'libcache.json').exists())
        self.assertEqual(self.service.prepare(self.lib), cache_process._prepare(self.root, self.lib))

    def test_prepare_encoding_failure_cleans_staging_and_next_job_remains_usable(self):
        actor = '''import sys
from soundbox import cache_process, libcache
encode = libcache.dump
def dump(library, path):
    if library.tracks_by_id['one'].name == 'Reject':
        path.write_bytes(b'Incomplete private candidate')
        raise OSError('Generated preparation failure')
    return encode(library, path)
libcache.dump = dump
from soundbox.worker_entry import main
raise SystemExit(main(sys.argv[-4:]))
'''
        service = CacheProcess(self.root / 'encoding', command=(sys.executable, '-c', actor))
        self.addCleanup(service.close);service.start()
        service.write(self.lib, self.inputs, self.rows)
        before = {path.name: path.read_bytes() for path in (self.root / 'encoding').iterdir() if path.is_file()}
        bad = replace(self.lib, tracks_by_id={'one': replace(self.lib.tracks_by_id['one'], name='Reject')})
        with self.assertRaisesRegex(CacheError, 'Generated preparation failure'):service.prepare(bad)
        self.assertTrue(service.available)
        self.assertEqual({path.name: path.read_bytes() for path in (self.root / 'encoding').iterdir() if path.is_file()}, before)
        self.assertFalse(list((self.root / 'encoding').glob('.derived-cache-*')))
        self.assertEqual(service.prepare(self.lib), cache_process._prepare(self.root, self.lib))

    def test_prepare_local_capture_failure_aborts_without_publishing_and_can_retry(self):
        self.service.start();self.service.write(self.lib, self.inputs, self.rows)
        before = (self.root / 'cache' / 'libcache.json').read_bytes()
        bad = replace(self.lib, tracks_by_id={'one': replace(self.lib.tracks_by_id['one'], info={'unsupported': object()})})
        with self.assertRaisesRegex(CacheError, 'unsupported'):self.service.prepare(bad)
        self.assertTrue(self.service.available)
        self.assertEqual(self.service.prepare(self.lib), before)
        self.assertEqual((self.root / 'cache' / 'libcache.json').read_bytes(), before)

    def test_preparation_size_failure_keeps_live_cache_and_removes_staging(self):
        live = self.root / 'bounded';live.mkdir()
        (live / 'libcache.json').write_bytes(b'Original cache')
        with mock.patch.object(cache_process, 'LIBRARY_BYTES', 1):
            with self.assertRaisesRegex(CacheError, 'existing cache ceiling'):
                cache_process._prepare(live, self.lib)
        self.assertEqual((live / 'libcache.json').read_bytes(), b'Original cache')
        self.assertFalse(list(live.glob('.derived-cache-*')))

    def test_prepared_helper_bytes_publish_only_through_explicit_canonical_pair_commit(self):
        self.service.start();live = self.root / 'cache'
        original = replace(self.lib, source_playlist_catalog={})
        repository = StateRepository(live / 'library.json')
        repository.save({'settings': {'waveform_zoom': 92.0}, 'title_overrides': {'one': 'Keep user title'}})
        payload = self.service.prepare(original)
        self.assertFalse((live / 'libcache.json').exists())
        self.assertEqual(read_state(repository.path)['settings']['waveform_zoom'], 92.0)
        result = repository.commit_patch(repository.prepare_patch({('settings', 'waveform_zoom'): 184.0}),
                                         library_cache=payload)
        self.assertTrue(repository.current_commit(result))
        self.assertEqual(read_state(repository.path)['title_overrides'], {'one': 'Keep user title'})
        self.assertEqual(read_state(repository.path)['settings']['waveform_zoom'], 184.0)
        self.assertEqual((live / 'libcache.json').read_bytes(), payload)
        self.assertEqual(libcache.load(live / 'libcache.json').tracks_by_id['one'].name, original.tracks_by_id['one'].name)

    def test_malformed_prepared_responses_close_admission_and_join_the_same_actor(self):
        variants = (
            "('prepared', mode, version, nonce)",
            "('prepared', mode, float(version), nonce, b'cache')",
            "('prepared', mode, version, True, b'cache')",
            "('prepared', mode, version, nonce + 1, b'cache')",
            "('prepared', mode, version, nonce, '')",
            "('prepared', mode, version, nonce, b'')",
            "('prepared', mode, version, nonce, b'cache', 'extra')",
            "('error', mode, version, nonce)",
        )
        for index, variant in enumerate(variants):
            with self.subTest(variant=variant):
                actor = '''import sys
from pathlib import Path
from soundbox.cache_process import serve
from soundbox.worker_protocol import PipeChannel, ProtocolError
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
send = channel.send
def response(message):
    if message[0] == 'prepared':
        _, mode, version, nonce, payload = message
        return send(RESPONSE)
    return send(message)
channel.send = response
try:
    serve(channel, Path(sys.argv[-3]))
except (OSError, ProtocolError):
    pass
finally:
    channel.close()
'''.replace('RESPONSE', variant)
                root = self.root / f'response-{index}'
                service = CacheProcess(root, command=(sys.executable, '-c', actor))
                self.addCleanup(service.close);service.start()
                service.write(self.lib, self.inputs, self.rows)
                before = {path.name: path.read_bytes() for path in root.iterdir() if path.is_file()}
                process = service.process
                with self.assertRaises(CacheError):service.prepare(self.lib)
                self.assertFalse(service.available)
                self.assertIs(service.process, process)
                self.assertEqual({path.name: path.read_bytes() for path in root.iterdir() if path.is_file()}, before)
                self.assertFalse(list(root.glob('.derived-cache-*')))
                service.close();self.assertEqual(process.returncode, 0)

    def test_oversized_prepared_declaration_closes_pipes_without_reading_an_abort_reply(self):
        for variant in ('ordinary', 'fragmented'):
            with self.subTest(variant=variant):
                actor = '''import marshal, os, struct, sys
from pathlib import Path
from soundbox.cache_process import serve
from soundbox.worker_protocol import PipeChannel, ProtocolError, FRAME_BYTES, _CHUNK_BYTES
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
send = channel.send
def response(message):
    if message[0] != 'prepared':
        return send(message)
    if VARIANT == 'ordinary':
        os.write(channel.write_fd, struct.pack('!Q', 10000))
    else:
        total = 2 * FRAME_BYTES
        first = (channel._sent + 1, 0, (total + _CHUNK_BYTES - 1) // _CHUNK_BYTES,
                 total, b'x' * _CHUNK_BYTES)
        channel._write(marshal.dumps(first), fragmented=True)
    # No remaining body follows. The owner must close, without sending abort.
    try:
        channel.receive(timeout=2)
    except ProtocolError:
        return 0
    raise SystemExit('Unexpected recovery read on incomplete response')
channel.send = response
try:
    serve(channel, Path(sys.argv[-3]))
except (OSError, ProtocolError):
    pass
finally:
    channel.close()
'''.replace('VARIANT', repr(variant))
                root = self.root / variant
                service = CacheProcess(root, command=(sys.executable, '-c', actor))
                self.addCleanup(service.close);service.start();process = service.process
                channel = service._worker.channel
                with mock.patch.object(cache_process, 'LIBRARY_BYTES', 128), \
                        mock.patch.object(channel, 'send', wraps=channel.send) as sent:
                    with self.assertRaisesRegex(CacheError, 'requested byte limit'):
                        service.prepare(self.lib)
                self.assertNotIn('abort', [call.args[0][0] for call in sent.call_args_list])
                self.assertFalse(service.available)
                self.assertIs(service.process, process)
                service.close();self.assertEqual(process.returncode, 0)
                self.assertFalse((root / 'libcache.json').exists())
                self.assertFalse(list(root.glob('.derived-cache-*')))

    def test_browser_only_checkpoint_matches_encoder_without_replacing_library_cache(self):
        self.service.start();self.service.write(self.lib,self.inputs,self.rows)
        live=self.root/'cache';before=(live/'libcache.json').read_bytes()
        updated={'one':{**self.rows['one'],'title':'New browser title'}}
        inputs=(self.inputs[0],'new-policy',self.inputs[2])
        reference=self.root/'rows.json';key=browser_cache.fingerprint(inputs)
        browser_cache.dump(reference,key,updated)
        self.service.write_browser(inputs,updated)
        self.assertEqual((live/'libcache.json').read_bytes(),before)
        self.assertEqual((live/'browsercache.json').read_bytes(),reference.read_bytes())
        self.assertFalse(list(live.glob('.derived-cache-*')))

    def test_browser_only_failure_and_link_skip_preserve_library_and_next_request(self):
        self.service.start();live=self.root/'cache'
        self.service.write(self.lib,self.inputs,self.rows)
        before=(live/'libcache.json').read_bytes();rows_before=(live/'browsercache.json').read_bytes()
        with self.assertRaises(CacheError):
            self.service.write_browser(self.inputs,{'one':{**self.rows['one'],'title':float('nan')}})
        self.assertTrue(self.service.available)
        self.assertEqual((live/'libcache.json').read_bytes(),before)
        self.assertEqual((live/'browsercache.json').read_bytes(),rows_before)
        (live/'browsercache.json').unlink();target=self.root/'external';target.write_bytes(b'Preserve target')
        (live/'browsercache.json').symlink_to(target)
        self.service.write_browser(self.inputs,self.rows)
        self.assertTrue((live/'browsercache.json').is_symlink())
        self.assertEqual(target.read_bytes(),b'Preserve target')
        self.assertEqual((live/'libcache.json').read_bytes(),before)
        self.assertFalse(list(live.glob('.derived-cache-*')))
