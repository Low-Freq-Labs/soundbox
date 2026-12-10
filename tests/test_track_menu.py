"""Track export menu uses cached per-target admission without device I/O."""
from types import SimpleNamespace
from array import array
from collections.abc import Sequence
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMainWindow

from desktop.devices import DeviceFacts
from desktop.track_menu import TrackMenuMixin
from soundbox.browser_views import OccurrenceRow, ProjectedRows, ViewProjection, row_identity
from soundbox.library import Library, Track


class _CountedRows(Sequence):
    def __init__(self, rows):
        self.rows = rows
        self.reads = []

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        if isinstance(index, slice):
            raise AssertionError('Menu walked the visible prefix')
        self.reads.append(index)
        return self.rows[index]

    def __iter__(self):
        raise AssertionError('Menu walked the complete prepared inventory')


class _EditHost(TrackMenuMixin):
    _native_row_identity = staticmethod(row_identity)

    def __init__(self, projection, target):
        self.lib = Library({target: Track(target, 'Target', 'Artist',
            'file:///synthetic/'+target+'.wav', source_uuid='uuid-'+target)}, [],
            '/synthetic/library.db', source_kind='rekordbox-db', source_library_id='fixture')
        self.model = SimpleNamespace(_projection=projection, _all_rows=projection.rows,
            _rows=projection.rows, index=lambda row, column: (row, column))
        self.stack = SimpleNamespace(currentIndex=lambda: 0)
        self.body_stack = SimpleNamespace(currentIndex=lambda: 0)
        self._view_key = 'sb:Collection'
        self._shutting_down = self._state_maintenance = False
        self.edits = []
        self.notices = []

    def _table_edit_at(self, index):
        self.edits.append(index)
        return True

    def _flash_status(self, message, _duration):
        self.notices.append(message)

    def index(self, row, column=0):
        return SimpleNamespace(row=lambda: row, column=lambda: column)


class PreparedMenuOccurrences(unittest.TestCase):
    def projection(self, count=100_000):
        projection = ViewProjection([{'id': str(index)} for index in range(count)])
        projection.rows = _CountedRows(projection.rows)
        return projection

    def test_100k_last_row_menu_construction_and_action_use_bounded_owned_offsets(self):
        projection = self.projection()
        host = _EditHost(projection, '99999')
        title = host._table_menu_edit(host.index(99_999))
        artist = host._table_menu_edit(host.index(99_999, 1))
        self.assertTrue(title())
        self.assertTrue(artist())
        self.assertEqual(host.edits, [(99_999, 0), (99_999, 1)])
        self.assertLess(len(projection.rows.reads), 24)

    def test_100k_unique_menu_action_follows_filtered_sorted_owned_offsets(self):
        projection = self.projection()
        host = _EditHost(projection, '99999')
        action = host._table_menu_edit(host.index(99_999, 1))
        host.model._rows = ProjectedRows(projection, array('I', [99_999, 42, 3]), sorted_rows=True)
        self.assertTrue(action())
        self.assertEqual(host.edits, [(0, 1)])
        self.assertLess(len(projection.rows.reads), 12)

    def test_dense_local_duplicates_capture_last_shared_ordinal_without_prefix_or_order_walk(self):
        shared = {'id': 'target'}
        projection = ViewProjection([shared] * 100_000)
        projection.rows = _CountedRows(projection.rows)
        host = _EditHost(projection, 'target')
        self.assertTrue(callable(host._table_menu_edit(host.index(99_999))))
        self.assertLess(len(projection.rows.reads), 8)

    def test_prepared_local_shared_duplicate_retains_visible_ordinal_and_checks_authored_order(self):
        shared = {'id': 'target'}
        rows = [shared, {'id': 'other'}, shared]
        projection = ViewProjection(rows)
        host = _EditHost(projection, 'target')
        action = host._table_menu_edit(host.index(2, 1))
        host.model._rows = ProjectedRows(projection, array('I', [1, 0, 2]), sorted_rows=True)
        self.assertTrue(action())
        self.assertEqual(host.edits, [(2, 1)])
        rows[0], rows[1] = rows[1], rows[0]
        self.assertFalse(action())
        self.assertEqual(host.edits, [(2, 1)])

    def test_100k_native_duplicate_menu_keeps_exact_membership_without_full_walk(self):
        target = '45000'
        projection = self.projection()
        rows = projection.rows.rows
        def occurrence(member):
            return OccurrenceRow({'id': target}, dict(source='/synthetic/library.db', library_id='fixture',
                playlist_id='p', playlist_uuid='playlist', ID=member, UUID='uuid-'+member,
                ContentID=target, track_uuid='uuid-'+target))
        rows[45_000], rows[-1] = occurrence('first'), occurrence('last')
        projection = ViewProjection(rows)
        projection.rows = _CountedRows(rows)
        host = _EditHost(projection, target)
        host._view_key = 'rb:Native'
        action = host._table_menu_edit(host.index(99_999, 1))
        host.model._rows = ProjectedRows(projection, array('I', [99_999, 45_000, 18]), sorted_rows=True)
        self.assertTrue(action())
        self.assertEqual(host.edits, [(0, 1)])
        rows[-1]['_native_membership'] = {**rows[-1]['_native_membership'], 'UUID': 'replaced-UUID'}
        self.assertFalse(action())
        self.assertEqual(host.edits, [(0, 1)])
        self.assertLess(len(projection.rows.reads), 24)


class TrackMenuAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app = QApplication.instance() or QApplication([])

    def test_another_format_only_disables_its_target_and_preserves_export_capture(self):
        class Window(QMainWindow, TrackMenuMixin):
            def _device_operation_owned(self, target=None):
                return target in (None, '/fixture/formatting')

            def _begin_cdj_export(self, *args, **kwargs):self.export = (args, kwargs)

        window = Window()
        self.addCleanup(window.deleteLater)
        song = SimpleNamespace(imported=False)
        window.settings = {}
        window.lib = SimpleNamespace(tracks_by_id={'song': song})
        window.player_bar = SimpleNamespace(current_track=lambda: 'song')
        window._device_profiles = {
            path: SimpleNamespace(kind='generic_usb', cdj_export=True)
            for path in ('/fixture/formatting', '/fixture/ready')}
        window._device_mount_tokens = {'/fixture/formatting': 11, '/fixture/ready': 22}
        window._shutting_down = window._state_maintenance = False
        with patch('desktop.track_menu.device_facts',
                   return_value=DeviceFacts(volume_uuid='fixture-volume', writable=True)) as facts:
            menu = window._track_menu()
        self.addCleanup(menu.deleteLater)
        self.assertTrue(all(call.kwargs == {'cached_only': True} for call in facts.call_args_list))
        exports = next(action.menu() for action in menu.actions() if action.text() == 'Export to USB')
        formatting, ready = exports.actions()
        self.assertFalse(formatting.isEnabled())
        self.assertTrue(ready.isEnabled())
        ready.trigger()
        self.assertEqual(window.export, (('/fixture/ready',), {
            'standalone': (song,), 'from_drop': True, 'drop_target': (22, 'fixture-volume')}))
