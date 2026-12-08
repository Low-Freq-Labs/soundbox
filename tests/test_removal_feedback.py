"""Pending deletion is a derived row/footer state, independent of browsing."""
from types import SimpleNamespace
import unittest

from PySide6.QtWidgets import QApplication,QAbstractItemView,QTreeWidget,QTreeWidgetItem

from desktop.app import MainWindow
from desktop.settings_page import SettingsPageMixin,_GRAVE_ROLE


class RemovalFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_pending_rows_stay_hidden_when_filter_clears_then_return_on_refusal(self):
        tree=QTreeWidget();tree.setColumnCount(2)
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.addCleanup(tree.deleteLater)
        rows=[]
        for kind,tid,pid in (('del','deleted',None),('rem','deleted','playlist'),('del','other',None)):
            row=QTreeWidgetItem([tid,'']);row.setData(0,_GRAVE_ROLE,(kind,tid,pid));tree.addTopLevelItem(row);row.setSelected(True);rows.append(row)
        self.assertEqual(len(tree.selectedItems()),3)
        removal=SimpleNamespace(pending_delete_ids={'deleted'})
        host=SimpleNamespace(_grave=tree,_search_terms=lambda:(),removal_controller=removal)
        SettingsPageMixin._filter_graveyard(host)
        self.assertTrue(all(row.isHidden() and not row.isSelected() for row in rows[:2]))
        self.assertFalse(rows[2].isHidden())
        SettingsPageMixin._filter_graveyard(host)
        self.assertTrue(rows[0].isHidden())
        removal.pending_delete_ids=set()
        SettingsPageMixin._filter_graveyard(host)
        self.assertTrue(all(not row.isHidden() for row in rows))

    def test_footer_keeps_delete_notice_and_other_track_progress_without_duplication(self):
        host=SimpleNamespace(removal_controller=SimpleNamespace(footer_status_text='Deleting tracks…'))
        self.assertEqual(MainWindow._removal_footer_text(host,'Ready'),'Deleting tracks…')
        text=MainWindow._removal_footer_text(host,'Saving hot cue…')
        self.assertEqual(text,'Deleting tracks… · Saving hot cue…')
        self.assertEqual(MainWindow._removal_footer_text(host,text),text)
        host.removal_controller.footer_status_text=''
        self.assertEqual(MainWindow._removal_footer_text(host,'Saved'),'Saved')

    def test_existing_status_pulse_does_not_replace_delete_notice(self):
        shown=[]
        host=SimpleNamespace(removal_controller=SimpleNamespace(footer_status_text='Deleting tracks…'),
            _pulse_word='Updating library',_pulse_dots=0,
            status_label=SimpleNamespace(setText=shown.append))
        for _ in range(8):MainWindow._pulse_tick(host)
        self.assertTrue(all(text.startswith('Deleting tracks… · Updating library') for text in shown))
        self.assertTrue(all(text.count('Deleting tracks…')==1 for text in shown))
        self.assertNotIn('Deleting tracks…',host._status_message)

    def test_bulk_pending_hide_updates_storage_feedback_once(self):
        tree=QTreeWidget();tree.setColumnCount(2)
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.addCleanup(tree.deleteLater)
        for index in range(32):
            row=QTreeWidgetItem([str(index),''])
            row.setData(0,_GRAVE_ROLE,('del',str(index),None))
            tree.addTopLevelItem(row);row.setSelected(True)
        self.assertEqual(len(tree.selectedItems()),32)
        updates=[]
        controller=SimpleNamespace(selection_changed=lambda:updates.append(len(tree.selectedItems())))
        tree.itemSelectionChanged.connect(controller.selection_changed)
        host=SimpleNamespace(_grave=tree,_search_terms=lambda:(),graveyard_controller=controller,
            removal_controller=SimpleNamespace(pending_delete_ids={str(i) for i in range(32)}))
        SettingsPageMixin._filter_graveyard(host)
        self.assertEqual(updates,[0])
        self.assertFalse(tree.selectedItems())
        self.assertTrue(all(tree.topLevelItem(i).isHidden() for i in range(32)))
