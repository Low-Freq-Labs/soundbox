"""Existing browser editors preserve native identity and original Save context.

These MainWindow tests stop at the actual enqueue boundary. They do not claim
that an absent native grant or an unsupported row profile can write a source.
"""
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemDelegate, QApplication, QComboBox, QLineEdit, QWidget

from desktop import inline_metadata
from desktop.model import COLUMNS
from desktop.track_info import TrackInfoDialog
from soundbox.paths import ARTIST_MAX, TITLE_MAX
from soundbox.state_repository import StateRepository, read_state
from tests import test_prepared_native_publication as fixtures
from tests.test_metadata_catalog import key


class InlineMetadataEditing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.PreparedPublication.setUpClass()
        cls.app = QApplication.instance()

    def setUp(self):
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=RuntimeError('synthetic inline metadata test disables audio')))
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        for name in ('_maybe_fill_waveforms', '_resume_analysis_jobs', '_arm_waveform_rechecks',
                     '_schedule_stock_artwork', '_repair_import_locations'):
            self.enterContext(mock.patch.object(fixtures.MainWindow, name))
        case = fixtures.PreparedPublication()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.window = case.window
        self.window.settings['auto_artwork'] = False
        self.window.settings.pop('track_info', None)
        self.window.lib.source_metadata_catalogs = {
            'key': [key('700', 'Am'), key('701', 'Em')],
            'color': [dict(ID=str(i), Commnt=name, ColorCode=i, SortKey=i,
                           UUID='color-' + str(i), rb_local_deleted=0)
                      for i, name in ((7, 'Blue'), (8, 'Purple'))]}
        for track in self.window.lib.tracks_by_id.values():
            track.source_metadata_raw = dict(Title=track.name, ArtistID='10', AlbumID='',
                GenreID='20', LabelID=None, ReleaseYear=0, ReleaseDate='2026-01-01',
                Commnt='Original comment', DJPlayCount=0, Rating=0, ColorID='7',
                HotCueAutoLoad='', KeyID='700', Lyricist='Original lyricist',
                Analysed=105, rb_local_deleted=0, rb_local_synced=0,
                rb_data_status=0, rb_local_data_status=0, usn=None)
            track.info.update(album='Original album', label='', releaseDate='2026-01-01',
                comments='Original comment', playCount='0', color='7', hotCueAutoLoad='Off',
                lyricist='Original lyricist')
            track.year = '0'
            track.rating = '0'
            track.key = '8A'
            track.genre = 'Original genre'
        self.window.tag_controller.verified = True
        self.window._invalidate_rows()
        self.window._reload_current_view()
        self.window.show()
        self.settle()

    def settle(self):
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def finish_admission(self):
        controller = self.window.metadata_controller
        for _ in range(500):
            if not controller.admission_pending or controller.admission_error:
                break
            QTest.qWait(5)
        self.assertFalse(controller.admission_error)
        self.assertFalse(controller.admission_pending)
        self.settle()

    @staticmethod
    def column(field):
        return next(i for i, row in enumerate(COLUMNS) if row[0] == field)

    def index(self, field, identity='1'):
        row = next(i for i, value in enumerate(self.window.model._rows) if value['id'] == identity)
        return self.window.model.index(row, self.column(field))

    def edit(self, field, *, identity='1', text=None):
        w = self.window
        index = self.index(field, identity)
        w.table.setColumnHidden(index.column(), False)
        w.table.setCurrentIndex(index)
        w.table.edit(index)
        self.settle()
        editors = w.table.findChildren(QComboBox) + w.table.findChildren(QLineEdit)
        self.assertEqual(len(editors), 1)
        editor = editors[0]
        if text is not None:
            self.assertIsInstance(editor, QLineEdit)
            editor.setText(text)
            editor.setModified(True)
        return editor

    def finish(self, editor):
        delegate = self.window.table.itemDelegate()
        delegate.commitData.emit(editor)
        delegate.closeEditor.emit(editor, QAbstractItemDelegate.NoHint)
        self.settle()

    def retained(self):
        return tuple(self.window._inline_drafts.retained.values())

    def test_prepared_native_fields_are_editable_but_factual_and_unimplemented_fields_are_not(self):
        w = self.window
        for field in ('title', 'artist', 'album', 'genre', 'year', 'comments',
                      'rating', 'label', 'color', 'key'):
            with self.subTest(field=field):
                self.assertTrue(self.index(field).flags() & Qt.ItemIsEditable)
        for field in ('art', 'bpm', 'time', 'format', 'bitrate', 'dateAdded', 'size',
                      'dateCreated', 'sampleRate', 'bitDepth', 'location', 'message',
                      'myTags', 'releaseDate', 'playCount', 'lyricist'):
            with self.subTest(readonly=field):
                index = self.index(field)
                self.assertFalse(index.flags() & Qt.ItemIsEditable)
                self.assertFalse(w.model.setData(index, 'Unintended', Qt.EditRole))
        browser_fields = {field for field, _label, _hidden in COLUMNS}
        self.assertFalse({'publishInfo', 'hotCueAutoLoad'} & browser_fields)
        track = w.lib.tracks_by_id['1']
        track.info.update(hotCueAutoLoad='On', publishInfo='On')
        info_row = track.to_row()
        self.assertEqual((info_row['hotCueAutoLoad'], info_row['publishInfo']), ('On', 'On'))
        dialog = TrackInfoDialog(info_row)
        self.addCleanup(dialog.close)
        self.assertIn('publishInfo', {widget.property('infoField')
                                    for widget in dialog.findChildren(QWidget)})
        self.assertIn('hotCueAutoLoad', {widget.property('infoField')
                                       for widget in dialog.findChildren(QWidget)})

    def test_text_commit_reaches_existing_enqueue_with_original_raw_observations(self):
        w = self.window
        expected = deepcopy(w.lib.tracks_by_id['1'].source_metadata_raw)
        text = '  Exact café ' + 'x' * 280 + '  '
        editor = self.edit('comments', text=text)
        with mock.patch.object(w.metadata_controller, 'enqueue', return_value=True) as enqueue, \
                mock.patch.object(w, '_art_fetch_one') as artwork:
            self.finish(editor)
        enqueue.assert_called_once_with('1', {'comments': text},
            catalogs=w.lib.source_metadata_catalogs, observations=expected)
        artwork.assert_not_called()
        self.assertFalse(self.retained())

    def test_key_choice_submits_exact_native_id_and_detached_original_catalog(self):
        w = self.window
        expected_catalogs = deepcopy(w.lib.source_metadata_catalogs)
        expected_raw = deepcopy(w.lib.tracks_by_id['1'].source_metadata_raw)
        editor = self.edit('key')
        self.assertIsInstance(editor, QComboBox)
        self.assertEqual(editor.currentData(), '700')
        editor.setCurrentIndex(editor.findData('701'))
        w.lib.source_metadata_catalogs['key'][1]['ScaleName'] = 'Bm'
        with mock.patch.object(w.metadata_controller, 'enqueue', return_value=True) as enqueue:
            self.finish(editor)
        enqueue.assert_called_once_with('1', {'key': '701'},
            catalogs=expected_catalogs, observations=expected_raw)
        self.assertEqual(w.model._rows[self.index('key').row()]['key'], '9A')

    def test_context_accessors_never_expose_mutable_raw_or_catalog_owners(self):
        w = self.window
        context = inline_metadata.capture(w, '1', 'key')
        observations = context.observations
        catalogs = context.catalogs
        observations['ReleaseYear'] = 9999
        catalogs['key'][0]['ScaleName'] = 'Wrong'
        self.assertEqual(context.observations['ReleaseYear'], 0)
        self.assertEqual(context.catalogs['key'][0]['ScaleName'], 'Am')
        w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseYear'] = 2025
        w.lib.source_metadata_catalogs['key'][0]['ScaleName'] = 'Bm'
        self.assertEqual(context.observations['ReleaseYear'], 0)
        self.assertEqual(context.catalogs['key'][0]['ScaleName'], 'Am')

    def test_rejected_text_keeps_exact_draft_without_optimistic_row_or_settings(self):
        w = self.window
        before = deepcopy(w.model._rows[self.index('comments').row()])
        settings = deepcopy(w.settings.get('track_info', {}))
        editor = self.edit('comments', text='  Rejected exact text  ')
        with mock.patch.object(w.metadata_controller, 'enqueue', return_value=False):
            self.finish(editor)
        self.assertEqual(w.model._rows[self.index('comments').row()]['comments'], before['comments'])
        self.assertEqual(w.settings.get('track_info', {}), settings)
        self.assertEqual([(d.target.field, d.text) for d in self.retained()],
                         [('comments', '  Rejected exact text  ')])

    def test_rejected_combo_keeps_native_token_and_original_context_for_retry(self):
        w = self.window
        editor = self.edit('key')
        editor.setCurrentIndex(editor.findData('701'))
        with mock.patch.object(w.metadata_controller, 'enqueue', return_value=False):
            self.finish(editor)
        self.assertEqual(w.model._rows[self.index('key').row()]['key'], '8A')
        self.assertEqual([(d.target.field, d.text) for d in self.retained()], [('key', '701')])
        editor = self.edit('key')
        self.assertEqual(editor.currentData(), '701')
        with mock.patch.object(w.metadata_controller, 'enqueue', return_value=True) as enqueue:
            self.finish(editor)
        self.assertEqual(enqueue.call_args.args, ('1', {'key': '701'}))
        self.assertEqual(enqueue.call_args.kwargs['observations']['KeyID'], '700')
        self.assertFalse(self.retained())

    def test_each_new_scalar_uses_native_baseline_instead_of_formatted_or_empty_display(self):
        w = self.window
        expected = {'year': '0', 'comments': 'Original comment',
                    'rating': '0', 'color': '7', 'key': '700'}
        for field, value in expected.items():
            with self.subTest(field=field):
                context = inline_metadata.capture(w, '1', field)
                self.assertEqual(context.value, value)
                self.assertEqual(context.observations, w.lib.tracks_by_id['1'].source_metadata_raw)
        w.lib.tracks_by_id['1'].source_metadata_raw['Rating'] = None
        self.assertEqual(inline_metadata.capture(w, '1', 'rating').value, '')

    def test_source_or_restore_change_refuses_open_editor_and_preserves_its_draft(self):
        w = self.window
        original_source = w.lib.source
        for kind in ('source', 'repository', 'restore', 'permission'):
            with self.subTest(change=kind):
                editor = self.edit('comments', text='Original owner ' + kind)
                original_repository = w._state_repository
                original_generation = original_repository.area.generation
                original_epoch = w.tag_controller.metadata_permission_epoch
                if kind == 'source':
                    w.lib = replace(w.lib, source='/different user/Other/master.db')
                elif kind == 'repository':
                    w._state_repository = object()
                elif kind == 'restore':
                    original_repository.area.generation += 1
                else:
                    w.tag_controller.metadata_permission_epoch = object()
                with mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
                    self.finish(editor)
                enqueue.assert_not_called()
                self.assertTrue(any(d.text == 'Original owner ' + kind for d in self.retained()))
                w.lib = replace(w.lib, source=original_source)
                w._state_repository = original_repository
                original_repository.area.generation = original_generation
                w.tag_controller.metadata_permission_epoch = original_epoch
                w._inline_drafts.retained.clear()

    def test_new_metadata_draft_survives_compatible_native_publication_in_its_own_column(self):
        w = self.window
        editor = self.edit('comments', text='Typed comments')
        editor.setSelection(2, 4)
        selection = (editor.cursorPosition(), editor.selectionStart(), editor.selectionLength())
        original_current = w.model._rows[w.table.currentIndex().row()]['id']
        fresh = replace(w.lib, tracks_by_id={**w.lib.tracks_by_id,
            '2': replace(w.lib.tracks_by_id['2'], name='AAA reordered')})
        with mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
            w._publish_metadata_library(fresh, ('2',))
            self.settle()
        enqueue.assert_not_called()
        active = w.table.findChildren(QLineEdit)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].text(), 'Typed comments')
        self.assertEqual((active[0].cursorPosition(), active[0].selectionStart(),
                          active[0].selectionLength()), selection)
        self.assertEqual(w.table.currentIndex().column(), self.column('comments'))
        self.assertEqual(w.model._rows[w.table.currentIndex().row()]['id'], original_current)

    def test_local_metadata_uses_existing_local_save_and_keeps_zero_baselines(self):
        w = self.window
        w.lib = replace(w.lib, source_kind='rekordbox-xml')
        for field in ('year', 'rating', 'color'):
            w.model._rows[self.index(field).row()][field] = 0
            self.assertEqual(inline_metadata.capture(w, '1', field).value, '0')
        for field in ('key', 'lyricist', 'message', 'myTags',
                      'releaseDate', 'playCount'):
            self.assertFalse(self.index(field).flags() & Qt.ItemIsEditable)
        editor = self.edit('comments', text='Local comment')
        with mock.patch.object(w, '_save_state', side_effect=AssertionError('No GUI save')) as save, \
                mock.patch.object(w, '_apply_and_refresh') as refresh, \
                mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
            self.finish(editor)
            self.finish_admission()
        save.assert_not_called()
        refresh.assert_not_called()
        enqueue.assert_not_called()
        self.assertEqual(w.settings['track_info']['1']['comments'], 'Local comment')

    def test_stale_combo_cannot_retarget_same_ids_in_a_different_source(self):
        w = self.window
        editor = self.edit('key')
        editor.setCurrentIndex(editor.findData('701'))
        original = w.lib
        w.lib = replace(original, source='/Another user/Library/master.db')
        with mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
            self.finish(editor)
        enqueue.assert_not_called()
        self.assertEqual([(d.target.source[0], d.target.field, d.text) for d in self.retained()],
                         [(str(original.source), 'key', '701')])
        editor = self.edit('key')
        self.assertEqual(editor.currentData(), '700')
        self.assertEqual(len(self.retained()), 1)
        QTest.keyClick(editor, Qt.Key_Escape)
        self.settle()

    def test_older_publication_snapshot_preserves_newer_text_in_new_metadata_field(self):
        w = self.window
        editor = self.edit('comments', text='First draft')
        render = w._render_current_view

        def newer_typing():
            editor.end(False)
            QTest.keyClicks(editor, ' plus newer')
            render()

        fresh = replace(w.lib, tracks_by_id={**w.lib.tracks_by_id,
            '2': replace(w.lib.tracks_by_id['2'], name='AAA reordered')})
        with mock.patch.object(w, '_render_current_view', side_effect=newer_typing), \
                mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
            w._publish_metadata_library(fresh, ('2',))
            self.settle()
        enqueue.assert_not_called()
        self.assertTrue(any(d.target.field == 'comments' and d.text == 'First draft plus newer'
                            for d in self.retained()))

    def test_duplicate_playlist_occurrence_rebinds_metadata_to_exact_membership(self):
        w = self.window
        track = w.lib.tracks_by_id['1']
        pin = dict(source=str(w.lib.source), library_id=w.lib.source_library_id,
                   playlist_id='99', playlist_uuid='playlist', ContentID='1',
                   track_uuid=track.source_uuid)
        original = deepcopy(w.model._rows[self.index('comments').row()])
        rows = [{**original, '_native_membership': {**pin, 'ID': str(i), 'UUID': f'member-{i}'}}
                for i in (1, 2)]
        w._view_key = 'rb:Ordinary'
        w.model.set_rows(rows)
        index = w.model.index(1, self.column('comments'))
        w.table.setColumnHidden(index.column(), False)
        w.table.setCurrentIndex(index)
        w.table.edit(index)
        self.settle()
        editor = w.table.findChildren(QLineEdit)[0]
        editor.setText('Second membership comment')
        editor.setModified(True)
        with mock.patch.object(w, '_render_current_view',
                               side_effect=lambda: w.model.set_rows(rows[::-1])):
            w._reload_current_view()
        self.settle()
        self.assertEqual(w.table.currentIndex().row(), 0)
        self.assertEqual(w.table.currentIndex().column(), self.column('comments'))
        self.assertEqual(w.table.findChildren(QLineEdit)[0].text(), 'Second membership comment')
        with mock.patch.object(w, '_render_current_view',
                               side_effect=lambda: w.model.set_rows(rows[:1])):
            w._reload_current_view()
        self.settle()
        self.assertFalse(w.table.findChildren(QLineEdit))
        draft = self.retained()[0]
        self.assertEqual((draft.target.field, draft.text), ('comments', 'Second membership comment'))
        self.assertIn('member-2', draft.target.occurrence)

    def test_title_artist_keep_existing_budgets_and_legacy_enqueue_shape(self):
        w = self.window
        for field, limit in (('title', TITLE_MAX), ('artist', ARTIST_MAX)):
            with self.subTest(field=field):
                editor = self.edit(field, text='x' * (limit + 30))
                self.assertEqual(editor.maxLength(), limit)
                with mock.patch.object(w.metadata_controller, 'enqueue', return_value=True) as enqueue:
                    self.finish(editor)
                enqueue.assert_called_once_with('1', {field: 'x' * limit})

    def test_unverified_or_missing_exact_native_observation_does_not_enable_editor(self):
        w = self.window
        w.tag_controller.verified = False
        self.assertFalse(self.index('year').flags() & Qt.ItemIsEditable)
        w.tag_controller.verified = True
        raw = w.lib.tracks_by_id['1'].source_metadata_raw
        del raw['ReleaseYear']
        self.assertFalse(self.index('year').flags() & Qt.ItemIsEditable)
        self.assertIsNone(inline_metadata.capture(w, '1', 'year'))
        w.lib.source_binding_issues['1'] = 'Ambiguous native identity'
        self.assertFalse(self.index('comments').flags() & Qt.ItemIsEditable)

    def test_invalid_native_key_or_color_catalog_never_falls_back_to_freeform_editor(self):
        w = self.window
        original = deepcopy(w.lib.source_metadata_catalogs)
        for field in ('key', 'color'):
            for kind in ('missing', 'malformed'):
                with self.subTest(field=field, catalog=kind):
                    w.lib.source_metadata_catalogs = deepcopy(original)
                    if kind == 'missing':
                        w.lib.source_metadata_catalogs[field] = []
                    else:
                        w.lib.source_metadata_catalogs[field][0]['rb_local_deleted'] = False
                    index = self.index(field)
                    before = deepcopy(w.model._rows[index.row()])
                    self.assertIsNone(inline_metadata.capture(w, '1', field))
                    self.assertIsNone(w.model.metadata_edit_context(index))
                    with mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
                        self.assertFalse(w.model.setData(index, '701', Qt.EditRole))
                        w.table.setColumnHidden(index.column(), False)
                        w.table.setCurrentIndex(index)
                        w.table.edit(index)
                        self.settle()
                    enqueue.assert_not_called()
                    self.assertFalse(w.table.findChildren(QLineEdit))
                    self.assertFalse(w.table.findChildren(QComboBox))
                    self.assertEqual(w.model._rows[self.index(field).row()], before)
        w.lib = replace(w.lib, source_kind='rekordbox-xml')
        context = inline_metadata.capture(w, '1', 'color')
        self.assertEqual(len(context.choices), 9)
        self.assertEqual(context.choices[0], ('0', 'None'))

    def test_local_inline_admission_is_durable_and_retains_current_repository_owner(self):
        w = self.window
        w.lib = replace(w.lib, source_kind='rekordbox-xml')
        repository = w._state_repository
        generation = repository.generation
        area_generation = repository.area.generation
        editor = self.edit('comments', text='Durable ordinary inline comment')
        context = editor._inline_metadata_context
        with mock.patch.object(w, '_apply_and_refresh'), \
                mock.patch.object(w.metadata_controller, 'enqueue') as enqueue:
            self.finish(editor)
            self.finish_admission()
        enqueue.assert_not_called()
        self.assertTrue(inline_metadata.current(w, context))
        self.assertIs(w._state_repository, repository)
        self.assertEqual((repository.generation, repository.area.generation),
                         (generation, area_generation))
        expected = {'comments': 'Durable ordinary inline comment'}
        self.assertEqual(read_state(repository.path)['settings']['track_info']['1'], expected)
        self.assertEqual(StateRepository(repository.path).load()['settings']['track_info']['1'], expected)
        self.assertEqual(w.model._rows[self.index('comments').row()]['comments'], expected['comments'])
        self.assertFalse(self.retained())


if __name__ == '__main__':
    unittest.main()
