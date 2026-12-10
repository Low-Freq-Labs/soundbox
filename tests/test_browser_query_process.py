"""Owned browser protocol, exact occurrence projections and failure custody."""
from array import array
from copy import deepcopy
import marshal
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from soundbox import browser_query as query
from soundbox.browser_values import _sort_value, row_matches
from soundbox.worker_protocol import ProtocolError


COLUMNS = ('title', 'artist', 'bpm', 'key', 'time', 'art', 'size')
ROWS = [dict(id='a', title='Alpha', artist='Artist', bpm='140.00', key='10A', time='1:20', art='miss', size=12),
        dict(id='b', title='Beta', artist='Other', bpm='90', key='2A', time='2:10', art='cover', size='1'),
        dict(id='c', title='Alpha', artist='Artist', bpm='', key='', time='', art='blocked', size='')]
VIEWS = {('collection',): [2, 1, 0], ('native', 'duplicate'): [0, 1, 0, 2], ('custom', 'empty'): []}


class ScriptedChannel:
    def __init__(self, requests):
        self.requests = list(requests)
        self.sent = []

    def receive(self, **_limits):
        value = self.requests.pop(0)
        return value, len(marshal.dumps(value))

    def send(self, value):
        self.sent.append(value)
        return len(marshal.dumps(value))


def packet(values):
    return array('I', values).tobytes()


def captured_messages():
    prefix = ('browser', query.VERSION, 1, 10)
    return [('begin', *prefix, 2, ((('collection',), 2),), COLUMNS),
            ('rows', *prefix, 1, 0, tuple(deepcopy(ROWS[:2]))),
            ('view', *prefix, 2, ('collection',), 0, packet([1, 0])),
            ('publish', *prefix, 3)]


class BrowserActorRoundtrip(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = query.BrowserQueryProcess(self.root)
        self.addCleanup(self.service.close)

    def prepare(self):
        self.service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)

    def oracle(self, text, sorting):
        terms = text.strip().lower().split()
        matched = {index for index, row in enumerate(ROWS) if row_matches(dict(row), terms)}
        result = {}
        for key, indices in VIEWS.items():
            visible = [offset for offset, index in enumerate(indices) if index in matched]
            if sorting is not None:
                column, descending = sorting
                visible.sort(key=lambda offset: _sort_value(COLUMNS[column], ROWS[indices[offset]]),
                             reverse=descending)
            result[key] = visible
        return sorted(matched), result

    def test_all_views_duplicate_occurrences_typed_sorts_and_stable_ties_match_oracles(self):
        self.prepare()
        for text in ('', 'artist', 'ALPHA  ARTIST', '140', 'missing'):
            for sorting in (None, (0, False), (0, True), (2, False), (3, False), (4, True), (5, False)):
                with self.subTest(text=text, sorting=sorting):
                    matched, result = self.service.query(1, text, sorting)
                    expected_matches, expected_views = self.oracle(text, sorting)
                    self.assertEqual(list(matched), expected_matches)
                    self.assertEqual({key: list(value) for key, value in result.items()}, expected_views)
        self.assertEqual(list(self.service.query(1, 'alpha', (0, True))[1]['native', 'duplicate']), [0, 2, 3])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_repeat_queries_keep_the_actor_and_use_fresh_nonces_without_aliasing_results(self):
        self.prepare()
        process = self.service.process
        first, views = self.service.query(1, 'alpha', None)
        first.append(999)
        views['collection',].append(999)
        nonce = self.service._nonce
        second, fresh_views = self.service.query(1, 'alpha', None)
        self.assertEqual(list(second), [0, 2])
        self.assertEqual(list(fresh_views['collection',]), [0, 2])
        self.assertEqual(self.service._nonce, nonce + 1)
        self.assertIs(self.service.process, process)
        self.service.close()
        self.assertIsNotNone(process.returncode)
        self.assertFalse(self.service.available)
        with self.assertRaises(ProtocolError):
            self.service.start()

    def test_patch_advances_generation_and_invalidates_search_and_sort_caches(self):
        self.prepare()
        self.service.query(1, 'alpha', (0, False))
        changed = dict(ROWS[0], title='Zed', bpm='80', art='default', _hay='poisoned stale cache')
        self.service.patch(1, 2, {0: changed})
        with self.assertRaisesRegex(ProtocolError, 'indexed generation'):
            self.service.query(1, 'alpha', None)
        matches, selected = self.service.query(2, 'zed', None)
        self.assertEqual(list(matches), [0])
        self.assertEqual(list(selected['native', 'duplicate']), [0, 2])
        self.assertEqual(list(self.service.query(2, '', (0, False))[1]['native', 'duplicate']), [3, 1, 0, 2])
        self.assertEqual(list(self.service.query(2, 'poisoned', None)[0]), [])
        self.service.patch(2, 3, {})
        self.assertEqual(list(self.service.query(3, 'zed', None)[0]), [0])

    def test_large_fragmented_display_cell_preserves_querying_and_creates_no_files(self):
        rows = [dict(ROWS[0], comments='Preserved ' + 'x' * (1024**2 + 1))]
        self.service.replace(1, rows, {('collection',): [0]}, COLUMNS)
        self.assertEqual(list(self.service.query(1, 'alpha', None)[0]), [0])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_local_capture_closes_admission_then_retry_joins_exact_previous_actor(self):
        self.prepare()
        process = self.service.process
        with self.assertRaisesRegex(ProtocolError, 'Duplicate browser row'):
            self.service.replace(2, [dict(ROWS[0]), dict(ROWS[0])], {('collection',): [0, 1]}, COLUMNS)
        self.assertFalse(self.service.available)
        self.assertIs(self.service.process, process)
        self.service.replace(2, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
        self.assertIsNotNone(process.returncode)
        self.assertIsNot(self.service.process, process)
        self.assertEqual(list(self.service.query(2, 'other', None)[0]), [1])

    def test_invalid_stale_and_typed_queries_never_retarget_the_current_generation(self):
        self.prepare()
        for generation, text, sorting in ((True, '', None), (0, '', None), (2, '', None),
                (1, True, None), (1, 'x' * 32768, None), (1, '', (True, False)),
                (1, '', (0, 1)), (1, '', (-1, False)), (1, '', (99, False))):
            with self.subTest(generation=generation, text=repr(text)[:20], sorting=sorting), self.assertRaises(ProtocolError):
                self.service.query(generation, text, sorting)
            self.assertTrue(self.service.available)
        self.assertEqual(list(self.service.query(1, 'beta', None)[0]), [1])

    def test_patch_cannot_change_song_identity_or_order(self):
        self.prepare()
        process = self.service.process
        with self.assertRaisesRegex(ProtocolError, 'row identity'):
            self.service.patch(1, 2, {0: dict(ROWS[0], id='foreign')})
        self.assertFalse(self.service.available)
        self.assertIs(self.service.process, process)
        self.service.close()
        self.assertIsNotNone(process.returncode)

    def test_actor_imports_no_desktop_qt_defaults_and_opens_no_root(self):
        actor = '''import sys
from soundbox.browser_query import serve
from soundbox.worker_protocol import PipeChannel, ProtocolError
assert not any(name.startswith(('desktop', 'PySide6')) or name == 'soundbox.macos_defaults' for name in sys.modules)
from pathlib import Path
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
try:
    serve(channel, Path('/no-filesystem-authority'))
except ProtocolError:
    pass
finally:
    channel.close()
'''
        service = query.BrowserQueryProcess(self.root, command=(sys.executable, '-c', actor))
        self.addCleanup(service.close)
        service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
        self.assertEqual(list(service.query(1, 'alpha', None)[0]), [0, 2])
        service.close()
        self.assertEqual(service.process.returncode, 0)
        self.assertEqual(list(self.root.iterdir()), [])


class BrowserProtocolRefusals(unittest.TestCase):
    def assert_refused(self, messages):
        channel = ScriptedChannel(messages)
        with self.assertRaises(ProtocolError):
            query.serve(channel, Path('/not-opened'))
        self.assertFalse(any(message[0] == 'indexed' for message in channel.sent))

    def test_headers_reject_wrong_envelopes_versions_counts_columns_and_views(self):
        valid = captured_messages()[0]
        variants = [(), ['begin'], ('begin', 'browser', True, 1, 10, 2, valid[6], COLUMNS),
            ('begin', 'browser', query.VERSION, True, 10, 2, valid[6], COLUMNS),
            ('begin', 'browser', query.VERSION, 1, True, 2, valid[6], COLUMNS),
            (*valid[:5], True, valid[6], COLUMNS),
            (*valid[:5], query.MAX_ROWS + 1, valid[6], COLUMNS),
            (*valid[:6], ((('collection',), -1),), COLUMNS),
            (*valid[:6], ((('collection',), 1), (('collection',), 1)), COLUMNS),
            (*valid[:6], ((('foreign',), 1),), COLUMNS),
            (*valid[:6], ((('native', ''), 1),), COLUMNS),
            (*valid[:6], ((('collection',), query.MAX_ENTRIES + 1),), COLUMNS),
            (*valid[:7], ('title', 'title')),
            (*valid[:7], ('native_uuid',)),
            (*valid[:7], [])]
        for message in variants:
            with self.subTest(message=repr(message)[:150]):
                self.assert_refused([message])

    def test_missing_duplicate_out_of_order_and_extra_rows_refuse(self):
        messages = captured_messages()
        prefix = messages[0][1:5]
        variants = [
            [messages[0], ('publish', *prefix, 1)],
            [messages[0], ('rows', *prefix, 2, 0, tuple(ROWS[:2]))],
            [messages[0], ('rows', *prefix, True, 0, tuple(ROWS[:2]))],
            [messages[0], ('rows', *prefix, 1, 1, tuple(ROWS[:2]))],
            [messages[0], ('rows', *prefix, 1, 0, tuple(ROWS))],
            [messages[0], ('rows', *prefix, 1, 0, (ROWS[0], ROWS[0]))],
            [messages[0], messages[1], ('rows', *prefix, 2, 2, (ROWS[2],))],
        ]
        for changed in variants:
            with self.subTest(changed=repr(changed)[:150]):
                self.assert_refused(changed)

    def test_view_packets_bind_exact_counts_offsets_generation_and_complete_publication(self):
        messages = captured_messages()
        prefix = messages[0][1:5]
        variants = [
            [*messages[:2], ('publish', *prefix, 2)],
            [*messages[:2], ('view', *prefix, 2, ('native', 'foreign'), 0, packet([0]))],
            [*messages[:2], ('view', *prefix, 2, ('collection',), 1, packet([0]))],
            [*messages[:2], ('view', *prefix, 2, ('collection',), 0, b'bad')],
            [*messages[:2], ('view', *prefix, 2, ('collection',), 0, packet([2]))],
            [*messages[:2], ('view', *prefix, 2, ('collection',), 0, packet([0, 1, 0]))],
            [*messages[:2], ('view', *prefix, 2, ('collection',), 0, packet([0])), ('publish', *prefix, 3)],
            [*messages[:3], ('view', *prefix, 3, ('collection',), 0, packet([0, 1]))],
            [*messages[:3], ('publish', 'browser', query.VERSION, 1, 11, 3)],
        ]
        for changed in variants:
            with self.subTest(changed=repr(changed)[:150]):
                self.assert_refused(changed)

    def test_native_nested_nonfinite_and_wrong_scalar_cells_never_enter_the_display_actor(self):
        for changes in (dict(native_id='7'), dict(title=7), dict(title=None), dict(size=True),
                        dict(size=-1), dict(size=float('nan')), dict(bpm_estimated=1),
                        dict(comments={'raw': 'foreign'}), dict(id=''), dict(id='bad\0id')):
            messages = captured_messages()
            row = dict(ROWS[0], **changes)
            messages[1] = (*messages[1][:7], (row, ROWS[1]))
            with self.subTest(changes=changes):
                self.assert_refused(messages)

    def test_row_and_aggregate_budgets_refuse_before_complete_publication(self):
        with mock.patch.object(query, 'MAX_ROW_BYTES', 64):
            self.assert_refused(captured_messages())
        with mock.patch.object(query, 'MAX_BYTES', 128):
            self.assert_refused(captured_messages())
        with mock.patch.object(query, 'MAX_KEYS_BYTES', 1):
            self.assert_refused([captured_messages()[0]])
        with mock.patch.object(query, 'MAX_VIEWS', 0):
            self.assert_refused([captured_messages()[0]])

    def test_cached_responses_keep_nonce_generation_and_stable_authored_ties(self):
        messages = captured_messages()
        messages.extend([('query', 'browser', query.VERSION, 2, 10, '', (0, False)),
                         ('query', 'browser', query.VERSION, 3, 10, '', (0, False)), ('stop',)])
        channel = ScriptedChannel(messages)
        self.assertEqual(query.serve(channel, Path('/not-opened')), 0)
        results = [message for message in channel.sent if message[0] == 'result']
        self.assertEqual([message[3] for message in results], [2, 3])
        self.assertEqual([message[4] for message in results], [10, 10])
        self.assertEqual(list(query._indices(results[0][6]['collection',])), [1, 0])
        self.assertEqual(results[0][5:], results[1][5:])

    def test_only_requested_sort_orders_are_prepared_and_reused_across_searches(self):
        inventory = query._Inventory(1, COLUMNS, [(query._haystack(dict(row)), dict(row)) for row in ROWS],
                                     {key: array('I', values) for key, values in VIEWS.items()},
                                     array('Q', [1] * len(ROWS)), 100)
        with mock.patch.object(query, '_sort_value', wraps=_sort_value) as values:
            inventory.query('', None)
            values.assert_not_called()
            inventory.query('', (0, False))
            self.assertEqual(values.call_count, len(ROWS))
            inventory.query('artist', (0, False))
            self.assertEqual(values.call_count, len(ROWS))
            inventory.query('artist', (2, False))
            self.assertEqual(values.call_count, len(ROWS) * 2)
        self.assertLessEqual(inventory.cache_bytes, query.CACHE_BYTES)
        self.assertLessEqual(inventory.sort_bytes, query.CACHE_BYTES)


class MalformedBrowserResults(unittest.TestCase):
    def actor(self, mutate, kind='result'):
        return '''import sys
from pathlib import Path
from soundbox.browser_query import serve
from soundbox.worker_protocol import PipeChannel, ProtocolError
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
send = channel.send
def response(message):
    if message[0] == MESSAGE_KIND:
        message = MUTATE
    return send(message)
channel.send = response
try:
    serve(channel, Path('/not-opened'))
except (ProtocolError, OSError):
    pass
finally:
    channel.close()
'''.replace('MUTATE', mutate).replace('MESSAGE_KIND', repr(kind))

    def test_wrong_ready_and_publication_acknowledgements_keep_the_failed_actor_owned(self):
        variants = [('ready', "message[:2] + (True,)"),
                    ('indexed', "message[:2] + (True,) + message[3:]"),
                    ('indexed', "message[:4] + (message[4] + 1,) + message[5:]"),
                    ('indexed', "message[:6] + (True,) + message[7:]"),
                    ('indexed', "message[:7] + (message[7][:-1] + ((message[7][-1][0], False),),)"),
                    ('indexed', "message[:7] + ((),)")]
        with tempfile.TemporaryDirectory() as temporary:
            for index, (kind, mutation) in enumerate(variants):
                with self.subTest(kind=kind, mutation=mutation):
                    service = query.BrowserQueryProcess(Path(temporary) / str(index),
                        command=(sys.executable, '-c', self.actor(mutation, kind=kind)))
                    self.addCleanup(service.close)
                    with self.assertRaises(ProtocolError):
                        service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
                    process = service.process
                    self.assertIsNotNone(process)
                    self.assertFalse(service.available)
                    service.close()
                    self.assertEqual(process.returncode, 0)

    def test_oversized_or_incomplete_wire_declarations_refuse_without_an_abort_exchange(self):
        for variant in ('ordinary', 'fragmented'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temporary:
                actor = '''import marshal, os, struct, sys
from pathlib import Path
from soundbox.browser_query import serve
from soundbox.worker_protocol import PipeChannel, ProtocolError, FRAME_BYTES, _CHUNK_BYTES
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
send = channel.send
def response(message):
    if message[0] != 'result':
        return send(message)
    if VARIANT == 'ordinary':
        os.write(channel.write_fd, struct.pack('!Q', FRAME_BYTES + 1))
    else:
        total = 4 * FRAME_BYTES
        part = (channel._sent + 1, 0, (total + _CHUNK_BYTES - 1) // _CHUNK_BYTES,
                total, b'x' * _CHUNK_BYTES)
        channel._write(marshal.dumps(part), fragmented=True)
    try:
        channel.receive(timeout=2)
    except ProtocolError:
        return 0
    raise SystemExit('Unexpected abort or replacement request on an unaligned pipe')
channel.send = response
try:
    serve(channel, Path('/not-opened'))
except (ProtocolError, OSError):
    pass
finally:
    channel.close()
'''.replace('VARIANT', repr(variant))
                service = query.BrowserQueryProcess(Path(temporary), command=(sys.executable, '-c', actor))
                self.addCleanup(service.close)
                service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
                process = service.process
                channel = service.worker.channel
                with mock.patch.object(channel, 'send', wraps=channel.send) as sent:
                    with self.assertRaises(ProtocolError):
                        service.query(1, '', None)
                    self.assertEqual([call.args[0][0] for call in sent.call_args_list], ['query'])
                self.assertFalse(service.available)
                self.assertIs(service.process, process)
                service.close()
                self.assertEqual(process.returncode, 0)

    def test_incomplete_foreign_misaligned_and_stale_results_close_admission_and_join(self):
        mutations = [
            "message[:2] + (True,) + message[3:]",
            "message[:3] + (message[3] + 1,) + message[4:]",
            "message[:4] + (message[4] + 1,) + message[5:]",
            "message[:5] + (b'bad', message[6])",
            "message[:5] + (bytes.fromhex('ffffff7f'), message[6])",
            "message[:5] + (bytes(8), message[6])",
            "message[:5] + (message[5], {})",
            "message[:5] + (message[5], {**message[6], ('native','foreign'): b''})",
            "message[:5] + (message[5], {**message[6], ('collection',): b'bad'})",
            "message[:5] + (message[5], {**message[6], ('collection',): bytes.fromhex('ffffff7f')})",
            "message[:5] + (message[5], {**message[6], ('collection',): bytes(12)})",
            "message[:5] + (message[5], {**message[6], ('collection',): b''})",
        ]
        with tempfile.TemporaryDirectory() as temporary:
            for index, mutation in enumerate(mutations):
                with self.subTest(mutation=mutation):
                    service = query.BrowserQueryProcess(Path(temporary) / str(index),
                        command=(sys.executable, '-c', self.actor(mutation)))
                    self.addCleanup(service.close)
                    service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
                    process = service.process
                    with self.assertRaises(ProtocolError):
                        service.query(1, '', None)
                    self.assertFalse(service.available)
                    self.assertIs(service.process, process)
                    with self.assertRaises(ProtocolError):
                        service.query(1, 'alpha', None)
                    service.close()
                    self.assertEqual(process.returncode, 0)

    def test_incomplete_matching_occurrences_refuse_even_when_lengths_and_ranges_are_valid(self):
        mutation = "message[:5] + (message[5], {**message[6], ('native','duplicate'): bytes(4)})"
        with tempfile.TemporaryDirectory() as temporary:
            service = query.BrowserQueryProcess(Path(temporary), command=(sys.executable, '-c', self.actor(mutation)))
            self.addCleanup(service.close)
            service.replace(1, deepcopy(ROWS), deepcopy(VIEWS), COLUMNS)
            with self.assertRaisesRegex(ProtocolError, 'incomplete'):
                service.query(1, 'alpha', None)
            self.assertFalse(service.available)
