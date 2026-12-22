"""Artists keeps prepared data without one Qt item per song or cell."""
import unittest

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtTest import QAbstractItemModelTester
from PySide6.QtWidgets import QApplication, QTreeView, QTreeWidget

from desktop.artists_browser import ArtistsBrowser
from desktop.model import COLUMNS
from desktop.trees import ARTIST_ROLE, ARTIST_TRACK_ROLE, ArtistsTree


class ArtistsModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ArtistsTree()
        self.addCleanup(self.view.deleteLater)
        self.browser = ArtistsBrowser(self.view)

    def rows(self):
        return [dict(id='one', artist='Ann', title='Alpha', bpm='140'),
                dict(id='two', artist='Ann', title='Beta', bpm='120'),
                dict(id='three', artist='Zed', title='Gamma', bpm='100')]

    def test_large_install_allocates_only_group_handles_and_keeps_every_song_ready(self):
        rows = [dict(id=str(at), artist=f'Group{at % 10}', title=f'Track {at}') for at in range(100_000)]
        self.browser.replace(rows)
        self.assertIsInstance(self.view, QTreeView)
        self.assertNotIsInstance(self.view, QTreeWidget)
        self.assertEqual(len(self.browser._tracks), 100_000)
        self.assertEqual(len(self.browser._tracks._handles), 0)
        self.assertEqual(sum(item.childCount() for item in self.browser._headers.values()), 100_000)
        item = self.browser._tracks['99999']
        self.assertEqual(item.text(0), 'Track 99999')
        self.assertEqual(len(self.browser._tracks._handles), 1)

    def test_model_parent_column_roles_and_edits_are_consistent(self):
        self.browser.replace(self.rows())
        model = self.view.model()
        tester = QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Warning)
        self.addCleanup(tester.deleteLater)
        parent = model.index(0, 0)
        child = model.index(1, 0, parent)
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.columnCount(), len(COLUMNS))
        self.assertEqual(model.rowCount(parent), 2)
        self.assertEqual(model.rowCount(model.index(0, 1)), 0)
        self.assertEqual(model.parent(child), parent)
        self.assertFalse(model.parent(parent).isValid())
        self.assertEqual(parent.data(ARTIST_ROLE), 'Ann')
        self.assertEqual(child.data(ARTIST_TRACK_ROLE), 'two')
        self.assertEqual(child.data(), 'Beta')
        changes = []
        self.view.itemChanged.connect(lambda item, column: changes.append((item.key, column)))
        self.assertTrue(model.setData(child, 'Typed beta', Qt.EditRole))
        self.assertEqual(changes, [('two', 0)])
        self.assertEqual(child.data(), 'Typed beta')
        self.assertEqual(self.browser._tracks['two'].text(0), 'Typed beta')

    def test_scalar_update_retains_handle_persistent_index_and_selection(self):
        from PySide6.QtCore import QPersistentModelIndex
        self.browser.replace(self.rows())
        item = self.browser._tracks['two']
        item.parent().setExpanded(True)
        self.view.setCurrentItem(item, 1)
        index = QPersistentModelIndex(self.view.currentIndex())
        resets = []
        self.view.model().modelReset.connect(lambda: resets.append(True))
        rows = self.rows()
        rows[1]['bpm'] = '128'
        self.browser.replace(rows)
        self.assertIs(self.browser._tracks['two'], item)
        self.assertTrue(index.isValid())
        self.assertTrue(item.isSelected())
        self.assertEqual(self.view.currentIndex(), QModelIndex(index))
        self.assertEqual(resets, [])

    def test_typed_blank_artist_reaches_edit_callback_as_blank(self):
        self.browser.replace(self.rows())
        item = self.browser._tracks['one']
        changes = []
        self.view.itemChanged.connect(lambda target, column: changes.append(target.text(column)))
        item.setText(1, '')
        self.assertEqual(changes, [''])
        self.assertEqual(item.text(1), '')
        self.assertEqual(self.browser._groups['Ann'][0]['artist'], 'Ann')
        self.assertEqual(self.browser.children['Ann'][0]['artist'], 'Ann')
        self.browser.update_rows([{**self.rows()[0], 'artist': ''}])
        self.assertEqual(item.text(1), '—')

    def test_regroup_preserves_track_identity_and_releases_removed_handles(self):
        self.browser.replace(self.rows())
        item = self.browser._tracks['two']
        self.view.setCurrentItem(item, 0)
        revised = self.rows()
        revised[1]['artist'] = 'Other'
        self.browser.replace(revised)
        self.assertIs(self.browser._tracks['two'], item)
        self.assertEqual(item.parent().data(0, ARTIST_ROLE), 'Other')
        self.assertTrue(item.isSelected())
        self.assertTrue(item.parent().isExpanded())
        self.browser.replace(revised[:1])
        self.assertNotIn('two', self.browser._tracks)
        self.assertNotIn('two', self.browser._tracks._handles)
        self.assertIsNone(item.parent())
        self.assertTrue(item.isHidden())

    def test_title_reorder_reuses_only_unchanged_search_text_by_song(self):
        from unittest.mock import patch
        from soundbox.browser_values import _haystack

        self.browser.replace(self.rows())
        one, two, three = self.rows()
        one.update(title='Updated title', _hay='alpha')
        with patch('desktop.artists_browser._haystack', wraps=_haystack) as prepare:
            self.browser.replace([two, one, three])
            self.assertEqual([call.args[0]['id'] for call in prepare.call_args_list], ['one'])
        self.browser.filter(['updated'])
        self.assertFalse(self.browser._tracks['one'].isHidden())
        self.assertTrue(self.browser._tracks['two'].isHidden())
        self.browser.filter(['beta'])
        self.assertTrue(self.browser._tracks['one'].isHidden())
        self.assertFalse(self.browser._tracks['two'].isHidden())
        self.browser.filter(['alpha'])
        self.assertEqual(self.view.model().rowCount(), 0)

    def test_filter_retains_complete_data_and_does_not_materialize_track_handles(self):
        self.browser.replace(self.rows())
        self.browser.filter(['beta'])
        self.assertEqual(len(self.browser._tracks._handles), 0)
        model = self.view.model()
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.rowCount(model.index(0, 0)), 1)
        self.assertEqual(self.view.topLevelItem(0).childCount(), 2)
        self.assertTrue(self.browser._tracks['one'].isHidden())
        self.assertFalse(self.browser._tracks['two'].isHidden())
        self.assertTrue(self.browser._headers['Zed'].isHidden())
        self.browser.filter([])
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.rowCount(model.index(0, 0)), 2)

    def test_programmatic_visibility_and_art_updates_keep_exact_rows(self):
        self.browser.replace(self.rows())
        item = self.browser._tracks['one']
        item.parent().setExpanded(True)
        item.setHidden(True)
        self.assertTrue(item.isHidden())
        self.assertTrue(item.parent().isExpanded())
        item.setHidden(False)
        self.assertFalse(item.isHidden())
        self.assertTrue(item.parent().isExpanded())
        changed = self.browser.refresh_art({'one': 'cover'})
        self.assertEqual(changed, {'one': 'cover'})
        self.assertEqual(self.browser.children['Ann'][0]['art'], 'cover')
        self.assertIs(self.browser._tracks['one'], item)


if __name__ == '__main__':
    unittest.main()
