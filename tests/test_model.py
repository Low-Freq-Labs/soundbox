"""TrackModel view logic: click-to-sort (view-only), art column, filter interplay."""

import unittest
from unittest import mock

from PySide6.QtCore import Qt

from desktop.model import COLUMNS, ART_COL, TrackModel, _sort_value


def _col(key: str) -> int:
    return next(i for i, c in enumerate(COLUMNS) if c[0] == key)


def _rows():
    return [
        {"id": "1", "title": "Bravo", "artist": "Z", "bpm": "140.00", "key": "10A",
         "time": "3:05", "art": "cover"},
        {"id": "2", "title": "alpha", "artist": "A", "bpm": "96.00", "key": "2A",
         "time": "12:00", "art": ""},
        {"id": "3", "title": "Charlie", "artist": "", "bpm": "", "key": "9B",
         "time": "0:45", "art": "miss"},
        {"id": "4", "title": "delta", "artist": "M", "bpm": "128.00", "key": "2B",
         "time": "3:04", "art": "avatar"},
    ]


class SparseRows(unittest.TestCase):
    def test_first_track_row_follows_authored_order_across_filter_and_replacement(self):
        from soundbox.browser_views import ViewProjection
        rows = _rows()
        rows.append({**rows[0], 'title': 'Alternate'})
        model = TrackModel()
        model.set_projection(ViewProjection(rows))
        model.set_filter('Alternate')
        self.assertIs(model.first_track_row('1'), rows[0])
        self.assertIsNone(model.first_track_row('absent'))
        model.set_rows(rows[::-1])
        self.assertIs(model.first_track_row('1'), rows[-1])
        self.assertIsNone(model.first_track_row('absent'))

    def test_local_refilter_does_not_restore_selection_with_old_query_positions(self):
        from soundbox.browser_views import ProjectedRows, ViewProjection
        for change in ('analysis', 'row'):
            with self.subTest(change=change):
                projection = ViewProjection(_rows())
                model = TrackModel([])
                model.set_projection(projection)
                key = ('128', None)
                visible = ProjectedRows(projection, (3,))
                projection.filtered[key] = visible
                projection.filtered_positions[key] = visible.seats
                projection.filtered_objects[key] = visible.objects
                model.set_filter('128')
                self.assertEqual(model.prepared_positions().get(('track', '4')), 0)

                # When the query service is unavailable, a local refilter
                # reuses the query key but has a different ordered result.
                model.query_request = lambda *_: False
                if change == 'analysis':
                    model.update_bpm('1', '128.00')
                else:
                    model.patch_rows({'1': {**projection.rows[0], 'bpm': '128.00'}})
                self.assertEqual([row['id'] for row in model._rows], ['1', '4'])
                self.assertIsNone(model.prepared_positions())
                self.assertNotIn(key, projection.filtered_objects)

    def test_visible_scalar_change_keeps_list_owner_and_emits_without_reset(self):
        model=TrackModel(_rows());all_rows=model._all_rows;visible=model._rows
        reset=mock.Mock();changed=mock.Mock()
        model.modelReset.connect(reset);model.dataChanged.connect(changed)
        update={**model._all_rows[0],'title':'Bravo revised'}
        self.assertTrue(model.patch_rows({'1':update}))
        reset.assert_not_called();changed.assert_called_once()
        self.assertIs(model._all_rows,all_rows);self.assertIs(model._rows,visible)
        self.assertEqual(model.data(model.index(0,0)),'Bravo revised')

    def test_filter_and_sort_results_match_complete_replacement(self):
        for text,sorting,update in (('Bravo',None,{'title':'Different'}),
                                   ('Revised',None,{'title':'Revised title'}),
                                   ('',('title',False),{'title':'Zed'}),
                                   ('',('title',False),{'title':'Bravo revised'}),
                                   ('',('bpm',True),{'bpm':'96.00'})):
            with self.subTest(text=text,sorting=sorting,update=update):
                model=TrackModel(_rows());reference=TrackModel(_rows())
                model.set_filter(text);reference.set_filter(text)
                if sorting:
                    field,descending=sorting
                    model.sort(_col(field),Qt.DescendingOrder if descending else Qt.AscendingOrder)
                    reference.sort(_col(field),Qt.DescendingOrder if descending else Qt.AscendingOrder)
                replacement={**model._all_rows[0],**update}
                self.assertTrue(model.patch_rows({'1':replacement}))
                reference.set_rows([replacement if row['id']=='1' else row for row in _rows()])
                clean=lambda rows:[{key:value for key,value in row.items() if key!='_hay'} for row in rows]
                self.assertEqual(clean(model._rows),clean(reference._rows))
                self.assertEqual(clean(model._all_rows),clean(reference._all_rows))

    def test_sort_value_change_without_order_change_keeps_visible_owner(self):
        model=TrackModel(_rows());model.sort(_col('title'));visible=model._rows
        reset=mock.Mock();model.modelReset.connect(reset)
        self.assertTrue(model.patch_rows({'1':{**model._all_rows[0],'title':'Bravo revised'}}))
        reset.assert_not_called();self.assertIs(model._rows,visible)

    def test_duplicate_missing_and_mismatched_targets_refuse_without_mutation(self):
        for rows,updates in ((_rows()+[_rows()[0]],{'1':{'id':'1','title':'Changed'}}),
                             (_rows(),{'unknown':{'id':'unknown'}}),
                             (_rows(),{'1':{'id':'2','title':'Wrong song'}})):
            with self.subTest(updates=updates,rows=len(rows)):
                model=TrackModel(rows);before=[dict(row) for row in model._all_rows]
                self.assertFalse(model.patch_rows(updates))
                self.assertEqual(model._all_rows,before)


class SortBehavior(unittest.TestCase):
    def _titles(self, m):
        return [m._rows[i]["title"] for i in range(m.rowCount())]

    def test_unsorted_is_original_order(self):
        m = TrackModel(_rows())
        self.assertEqual(self._titles(m), ["Bravo", "alpha", "Charlie", "delta"])

    def test_sort_title_case_insensitive(self):
        m = TrackModel(_rows())
        m.sort(_col("title"), Qt.AscendingOrder)
        self.assertEqual(self._titles(m), ["alpha", "Bravo", "Charlie", "delta"])

    def test_sort_bpm_numeric_empty_last(self):
        m = TrackModel(_rows())
        m.sort(_col("bpm"), Qt.AscendingOrder)
        self.assertEqual(self._titles(m), ["alpha", "delta", "Bravo", "Charlie"])

    def test_sort_time_as_duration(self):
        m = TrackModel(_rows())
        m.sort(_col("time"), Qt.AscendingOrder)
        self.assertEqual(self._titles(m), ["Charlie", "delta", "Bravo", "alpha"])

    def test_sort_time_understands_hour_format(self):
        self.assertEqual(_sort_value("time", {"time": "1:30:00"}),
                         _sort_value("time", {"time": "90:00"}))
        self.assertLess(_sort_value("time", {"time": "59:59"}),
                        _sort_value("time", {"time": "1:00:00"}))

    def test_sort_key_camelot_wheel(self):
        m = TrackModel(_rows())
        m.sort(_col("key"), Qt.AscendingOrder)  # 2A < 2B < 9B < 10A (not lexical)
        self.assertEqual(self._titles(m), ["alpha", "delta", "Charlie", "Bravo"])

    def test_sort_art_groups_by_usefulness(self):
        m = TrackModel(_rows())
        m.sort(ART_COL, Qt.AscendingOrder)  # cover, avatar, miss, unfetched
        self.assertEqual(self._titles(m), ["Bravo", "delta", "Charlie", "alpha"])

    def test_clear_sort_restores_original(self):
        m = TrackModel(_rows())
        m.sort(_col("bpm"), Qt.DescendingOrder)
        m.sort(-1)
        self.assertEqual(self._titles(m), ["Bravo", "alpha", "Charlie", "delta"])

    def test_sort_persists_across_set_rows(self):
        m = TrackModel(_rows())
        m.sort(_col("title"), Qt.AscendingOrder)
        m.set_rows(_rows())
        self.assertEqual(self._titles(m), ["alpha", "Bravo", "Charlie", "delta"])

    def test_filter_plus_sort(self):
        m = TrackModel(_rows())
        m.sort(_col("title"), Qt.AscendingOrder)
        m.set_filter("a")  # alpha, Bravo(a), Charlie(a), delta(a) — all contain 'a'
        m.set_filter("lt")  # only delta
        self.assertEqual(self._titles(m), ["delta"])

    def test_sort_and_restore_large_range_preserve_row_and_partial_cell_selections(self):
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        rows = [dict(id=str(i), title=str((i*71) % 3700)) for i in range(3700)]
        model = TrackModel(rows)
        selection = QItemSelectionModel(model)
        selected = QItemSelection(model.index(100, 0), model.index(3000, model.columnCount()-1))
        selected.select(model.index(3100, 2), model.index(3101, 4))
        selection.select(selected, QItemSelectionModel.ClearAndSelect)
        hints = []
        model.layoutChanged['QList<QPersistentModelIndex>', 'QAbstractItemModel::LayoutChangeHint'].connect(
            lambda parents, hint: hints.append(hint))
        for column in (_col('title'), -1):
            model.sort(column)
            self.assertEqual(hints[-1], model.LayoutChangeHint.VerticalSortHint)
            self.assertEqual({model._rows[i.row()]['id'] for i in selection.selectedRows()},
                             {str(i) for i in range(100, 3001)})
            partial = next(i for i, row in enumerate(model._rows) if row['id']=='3100')
            self.assertEqual([selection.isSelected(model.index(partial, c)) for c in range(6)],
                             [False, False, True, True, True, False])

    def test_sort_preserves_multiple_selected_occurrences_and_current_column(self):
        from PySide6.QtCore import QItemSelectionModel, QPersistentModelIndex
        rows=[dict(id='same',title='Zulu',occurrence='first'),dict(id='other',title='Middle'),
              dict(id='same',title='Alpha',occurrence='second')]
        model=TrackModel(rows);selection=QItemSelectionModel(model)
        selection.setCurrentIndex(model.index(0,1),QItemSelectionModel.ClearAndSelect|QItemSelectionModel.Rows)
        selection.select(model.index(2,0),QItemSelectionModel.Select|QItemSelectionModel.Rows)
        first=QPersistentModelIndex(model.index(0,0));second=QPersistentModelIndex(model.index(2,0))
        reset=mock.Mock();model.modelReset.connect(reset)
        model.sort(_col('title'))
        reset.assert_not_called()
        self.assertEqual({model._rows[i.row()]['occurrence'] for i in selection.selectedRows()},
                         {'first','second'})
        self.assertEqual((first.row(),first.data(),second.row(),second.data()),(2,'Zulu',0,'Alpha'))
        self.assertEqual((selection.currentIndex().row(),selection.currentIndex().column()),(2,1))
        self.assertEqual(model._all_rows,rows)

    def test_sort_preserves_distinct_occurrences_even_for_repeated_row_object(self):
        from PySide6.QtCore import QPersistentModelIndex
        repeated=dict(id='1',title='Zulu');model=TrackModel([repeated,dict(id='2',title='Alpha'),repeated])
        first=QPersistentModelIndex(model.index(0,0));second=QPersistentModelIndex(model.index(2,0))
        model.sort(_col('title'))
        self.assertEqual((first.row(),second.row()),(1,2))
        model.sort(-1)
        self.assertEqual((first.row(),second.row()),(0,2))

    def test_search_with_unchanged_visible_rows_does_not_reset_or_lose_selection(self):
        from PySide6.QtCore import QItemSelectionModel
        model=TrackModel([dict(id=str(i),title='Common song '+str(i)) for i in range(4)])
        selection=QItemSelectionModel(model)
        selection.select(model.index(1,0),QItemSelectionModel.Select|QItemSelectionModel.Rows)
        selection.select(model.index(3,0),QItemSelectionModel.Select|QItemSelectionModel.Rows)
        visible=model._rows;reset=mock.Mock();model.modelReset.connect(reset)
        for query in ('common','song','common song',''):
            model.set_filter(query)
            self.assertIs(model._rows,visible)
            self.assertEqual([i.row() for i in selection.selectedRows()],[1,3])
        reset.assert_not_called()


class ArtColumn(unittest.TestCase):
    def test_glyphs_and_tooltips(self):
        m = TrackModel(_rows())
        glyph = {r["id"]: m.data(m.index(i, ART_COL)) for i, r in enumerate(m._rows)}
        self.assertEqual(glyph, {"1": "●", "2": "", "3": "○", "4": "◐"})
        tip = m.data(m.index(0, ART_COL), Qt.ToolTipRole)
        self.assertIn("Cover art", tip)

    def test_art_not_editable(self):
        m = TrackModel(_rows())
        self.assertFalse(m.flags(m.index(0, ART_COL)) & Qt.ItemIsEditable)
        self.assertFalse(m.setData(m.index(0, ART_COL), "x"))

    def test_unchanged_art_reuses_prepared_search_until_status_changes(self):
        from soundbox.browser_views import ViewProjection

        model = TrackModel()
        projection = ViewProjection(_rows())
        model.set_projection(projection)
        model.sort(ART_COL)
        model.set_filter("bravo")
        revision = projection.revision
        statuses = {row["id"]: row["art"] for row in _rows()}
        request = model.query_request = mock.Mock(return_value=True)
        model.refresh_art(statuses.get)
        model.set_filter("")
        model.set_filter("bravo")
        request.assert_not_called()
        self.assertEqual(projection.revision, revision)

        statuses["1"] = "miss"
        model.refresh_art(statuses.get)
        self.assertGreater(projection.revision, revision)
        model.sort(ART_COL)
        request.assert_called_once_with("bravo", ("art", False))

    def test_refresh_art_updates_in_place(self):
        m = TrackModel(_rows())
        m.refresh_art(lambda tid: "cover" if tid == "2" else "miss")
        self.assertEqual(m._rows[1]["art"], "cover")
        self.assertEqual(m.data(m.index(1, ART_COL)), "●")


class DisplayRoles(unittest.TestCase):
    def test_unknown_artist_is_blank_only_for_display(self):
        m = TrackModel([dict(id="u", artist="Unknown Artist", title="Untitled")])
        cell = m.index(0, _col("artist"))
        self.assertEqual(m.data(cell), "")
        self.assertEqual(m.data(cell, Qt.EditRole), "Unknown Artist")
        self.assertEqual(m.data(m.index(0, _col("title"))), "Untitled")


    def test_display_edit_alignment_and_default_paint_roles_retain_their_meaning(self):
        from PySide6.QtCore import QModelIndex
        m = TrackModel(_rows())
        self.assertEqual(m.data(m.index(0, _col('title'))), 'Bravo')
        empty_artist = m.index(2, _col('artist'))
        self.assertEqual(m.data(empty_artist), '—')
        self.assertEqual(m.data(empty_artist, Qt.EditRole), '')
        self.assertEqual(m.data(m.index(0, ART_COL), Qt.TextAlignmentRole),
                         int(Qt.AlignHCenter | Qt.AlignVCenter))
        self.assertEqual(m.data(m.index(0, _col('bpm')), Qt.TextAlignmentRole),
                         int(Qt.AlignRight | Qt.AlignVCenter))
        self.assertIsNone(m.data(empty_artist, Qt.TextAlignmentRole))
        for role in (Qt.FontRole, Qt.BackgroundRole, Qt.ForegroundRole,
                     Qt.DecorationRole, Qt.CheckStateRole, Qt.UserRole):
            self.assertIsNone(m.data(m.index(0, 0), role))
            self.assertIsNone(m.data(QModelIndex(), role))
        self.assertIsNone(m.data(QModelIndex()))
        self.assertEqual(m.headerData(0, Qt.Horizontal), 'Track Title')
        self.assertIsNone(m.headerData(0, Qt.Vertical))


class AnalysisUpdates(unittest.TestCase):
    def test_prepared_analysis_updates_only_matching_occurrences(self):
        from soundbox.browser_views import ViewProjection

        class Rows(list):
            def __iter__(self):
                if self.locked:
                    raise AssertionError('Scanned prepared playlist')
                return super().__iter__()

        rows = Rows(_rows())
        rows.locked = False
        rows.append(dict(rows[1]))
        model = TrackModel()
        model.set_projection(ViewProjection(rows))
        changed = []
        model.dataChanged.connect(lambda first, *_: changed.append(first.row()))
        rows.locked = True
        self.assertFalse(model.update_analysis('2', bpm='121.00', key='3A'))
        self.assertFalse(model.update_analysis('missing', bpm='119.00'))
        self.assertEqual(changed, [1, 4])
        for index in changed:
            self.assertEqual(rows[index]['bpm'], '121.00')
            self.assertEqual(rows[index]['key'], '3A')
        self.assertEqual(rows[0]['bpm'], '140.00')

    def test_sorted_analysis_change_without_order_change_keeps_selection_and_updates_cell(self):
        from PySide6.QtCore import QItemSelectionModel
        model=TrackModel(_rows());model.sort(_col('bpm'))
        selection=QItemSelectionModel(model)
        selected=next(i for i,row in enumerate(model._rows) if row['id']=='1')
        selection.setCurrentIndex(model.index(selected,_col('bpm')),
            QItemSelectionModel.ClearAndSelect|QItemSelectionModel.Rows)
        before=model._rows;reset=mock.Mock();changed=mock.Mock()
        model.modelReset.connect(reset);model.dataChanged.connect(changed)
        self.assertFalse(model.update_analysis('1',bpm='141.00'))
        self.assertIs(model._rows,before);reset.assert_not_called();changed.assert_called_once()
        self.assertEqual(model._rows[selection.currentIndex().row()]['id'],'1')
        self.assertEqual(selection.currentIndex().data(),'141.00')

    def test_estimated_bpm_tooltip_requires_both_flag_and_value(self):
        m = TrackModel(_rows())
        index = m.index(0, _col('bpm'))
        self.assertIsNone(m.data(index, Qt.ToolTipRole))
        self.assertFalse(m.update_analysis('1', bpm_estimated=True))
        self.assertEqual(m.data(index), '140.00')
        self.assertEqual(m.data(index, Qt.ToolTipRole), 'Estimated BPM from waveform')
        m.update_analysis('3', bpm_estimated=True)
        self.assertIsNone(m.data(m.index(2, _col('bpm')), Qt.ToolTipRole))
        for invalid in (None, 1, 'yes'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                m.update_analysis('1', bpm_estimated=invalid)

    def test_estimate_metadata_refreshes_bpm_without_resetting_filtered_sorted_view(self):
        m = TrackModel(_rows())
        m.set_filter('140')
        m.sort(_col('bpm'))
        resets, changes = [], []
        m.modelReset.connect(lambda: resets.append(True))
        m.dataChanged.connect(lambda first, last, roles:
                              changes.append((first.column(), last.column(), roles)))
        hay = m._all_rows[0]['_hay']
        self.assertFalse(m.update_analysis('1', bpm='140.00', bpm_estimated=True))
        self.assertEqual(resets, [])
        self.assertEqual(m._all_rows[0]['_hay'], hay)
        self.assertEqual([(first, last) for first, last, _roles in changes],
                         [(_col('bpm'), _col('bpm'))])
        self.assertEqual(changes[0][2], [Qt.DisplayRole, Qt.ToolTipRole])
        self.assertTrue(m.update_analysis('1', bpm='150.00', bpm_estimated=True))
        self.assertEqual(m.rowCount(), 0)
        self.assertEqual(resets, [True])

    def test_accepted_bpm_update_clears_estimate_even_when_value_is_unchanged(self):
        m = TrackModel([{**_rows()[0], 'bpm_estimated': True}])
        self.assertFalse(m.update_bpm('1', '140.00'))
        self.assertFalse(m._rows[0]['bpm_estimated'])
        self.assertIsNone(m.data(m.index(0, _col('bpm')), Qt.ToolTipRole))
        m.update_bpm('1', '141.00', estimated=True)
        self.assertEqual(m.data(m.index(0, _col('bpm')), Qt.ToolTipRole),
                         'Estimated BPM from waveform')


class SortValueEdges(unittest.TestCase):
    def test_non_camelot_key_after_wheel(self):
        self.assertLess(_sort_value("key", {"key": "12B"}),
                        _sort_value("key", {"key": "Gm"}))

    def test_empty_sorts_after_values(self):
        self.assertLess(_sort_value("bpm", {"bpm": "999"}),
                        _sort_value("bpm", {"bpm": ""}))


if __name__ == "__main__":
    unittest.main()


class EditClamp(unittest.TestCase):
    """Manual title/artist edits clamp to the DEVICE budgets — what you see in
    the app is exactly what the exported file is named."""

    def test_title_paste_clamped_to_device_budget(self):
        from soundbox.paths import TITLE_MAX
        m = TrackModel([{"id": "1", "title": "x", "artist": "a"}])
        m.setData(m.index(0, 0), "T" * 500)
        self.assertEqual(len(m._rows[0]["title"]), TITLE_MAX)

    def test_artist_clamped(self):
        from soundbox.paths import ARTIST_MAX
        m = TrackModel([{"id": "1", "title": "x", "artist": "a"}])
        m.setData(m.index(0, 1), "A" * 500)
        self.assertEqual(len(m._rows[0]["artist"]), ARTIST_MAX)

    def test_long_title_short_disk_name_never_falls_back(self):
        from pathlib import Path
        from soundbox.paths import device_music_path
        # disk name is a cryptic 3-char acronym; SoundBox title is long + clean
        p = device_music_path(Path("/x/sb2.wav"), "Zero",
                              name_override="Some Beautifully Long Descriptive Title")
        self.assertIn("Some Beautifully Long Descriptive Title", p)
        self.assertNotIn("sb2", p)


class Search(unittest.TestCase):
    """Multi-field, multi-term search — the whole point is finding by ARTIST,
    genre, key, bpm or format, not just title."""

    def _rows(self):
        return [
            {"id": "1", "title": "Live @ EDC 2026", "artist": "Rezz",
             "genre": "Riddim", "key": "2A", "bpm": "140.00", "format": "WAV"},
            {"id": "2", "title": "Sunset Set", "artist": "Of The Trees",
             "genre": "Downtempo", "key": "9B", "bpm": "85.00", "format": "MP3"},
            {"id": "3", "title": "EDC Mainstage", "artist": "Subtronics",
             "genre": "Dubstep", "key": "2A", "bpm": "150.00", "format": "FLAC"},
        ]

    def _ids(self, m):
        return [m._rows[i]["id"] for i in range(m.rowCount())]

    def test_finds_by_artist_not_in_title(self):
        m = TrackModel(self._rows())
        m.set_filter("rezz")            # artist only — the busted case
        self.assertEqual(self._ids(m), ["1"])

    def test_finds_by_genre_and_key_and_format(self):
        m = TrackModel(self._rows())
        m.set_filter("dubstep"); self.assertEqual(self._ids(m), ["3"])
        m.set_filter("9b");      self.assertEqual(self._ids(m), ["2"])
        m.set_filter("flac");    self.assertEqual(self._ids(m), ["3"])

    def test_bare_bpm_number_matches(self):
        m = TrackModel(self._rows())
        m.set_filter("140")             # not "140.00"
        self.assertEqual(self._ids(m), ["1"])

    def test_multi_term_is_and_across_fields(self):
        m = TrackModel(self._rows())
        m.set_filter("edc rezz")        # title has EDC, artist has Rezz → row 1 only
        self.assertEqual(self._ids(m), ["1"])
        m.set_filter("edc subtronics")  # row 3
        self.assertEqual(self._ids(m), ["3"])
        m.set_filter("edc downtempo")   # no single row has both
        self.assertEqual(self._ids(m), [])

    def test_case_insensitive_and_blank_shows_all(self):
        m = TrackModel(self._rows())
        m.set_filter("REZZ"); self.assertEqual(self._ids(m), ["1"])
        m.set_filter("");     self.assertEqual(len(self._ids(m)), 3)

    def test_edit_then_search_reindexes(self):
        m = TrackModel(self._rows())
        m.set_filter("rezz"); self.assertEqual(self._ids(m), ["1"])
        rows = self._rows(); rows[0]["artist"] = "Renamed"
        m.set_rows(rows)                # _hay must rebuild, old term gone
        m.set_filter("rezz");    self.assertEqual(self._ids(m), [])
        m.set_filter("renamed"); self.assertEqual(self._ids(m), ["1"])


class IncrementalModelWork(unittest.TestCase):
    def test_same_normalized_filter_and_sort_preserve_selection_indexes_without_work(self):
        from unittest import mock
        from PySide6.QtCore import QPersistentModelIndex
        import desktop.model as model
        m = TrackModel(_rows())
        m.set_filter("a")
        m.sort(_col("title"))
        selected = QPersistentModelIndex(m.index(1, 0))
        resets = []
        m.modelReset.connect(lambda: resets.append(True))
        with mock.patch.object(model, "row_matches", side_effect=AssertionError("repeated search")), \
                mock.patch.object(model, "_sort_value", side_effect=AssertionError("repeated sort")):
            m.set_filter("  A  ")
            m.sort(_col("title"), Qt.AscendingOrder)
        self.assertEqual(resets, [])
        self.assertTrue(selected.isValid())
        self.assertEqual(selected.data(), "Bravo")

    def test_replacing_rows_still_reapplies_an_unchanged_filter_and_sort(self):
        m = TrackModel(_rows())
        m.set_filter("alpha")
        m.sort(_col("title"))
        rows = _rows()
        rows[1]["title"] = "No longer matches"
        rows[0]["title"] = "alpha replacement"
        m.set_rows(rows)
        m.set_filter("alpha")
        self.assertEqual([row["id"] for row in m._rows], ["1"])

    def test_inline_edit_reindexes_filter_and_updates_duplicate_memberships(self):
        first = _rows()[0]
        m = TrackModel([dict(first), dict(first), _rows()[1]])
        m.set_filter("bravo")
        edits = []
        m.cell_edited.connect(lambda *args: edits.append(args))
        self.assertTrue(m.setData(m.index(0, _col("title")), "Renamed"))
        self.assertEqual(m.rowCount(), 0)
        self.assertEqual(edits, [("title", "1", "Renamed")])
        m.set_filter("renamed")
        self.assertEqual([row["title"] for row in m._rows], ["Renamed", "Renamed"])

    def test_inline_sort_edit_reorders_without_changing_export_order(self):
        m = TrackModel(_rows())
        m.sort(_col("title"))
        self.assertTrue(m.setData(m.index(0, _col("title")), "Zulu"))
        self.assertEqual([row["title"] for row in m._rows], ["Bravo", "Charlie", "delta", "Zulu"])
        m.sort(-1)
        self.assertEqual([row["id"] for row in m._rows], ["1", "2", "3", "4"])

    def test_identical_explicit_edit_still_records_manual_intent(self):
        m = TrackModel(_rows())
        edits = []
        m.cell_edited.connect(lambda *args: edits.append(args))
        self.assertTrue(m.setData(m.index(0, 0), "Bravo"))
        self.assertEqual(edits, [("title", "1", "Bravo")])

    def test_art_fill_keeps_browsing_order_until_explicit_same_direction_sort(self):
        m = TrackModel([{'id': 'one', 'art': 'cover'}, {'id': 'two', 'art': 'miss'}])
        m.sort(_col('art'))
        m.refresh_art(lambda tid: 'miss' if tid == 'one' else 'cover')
        self.assertEqual([row['id'] for row in m._rows], ['one', 'two'])
        m.sort(_col('art'))
        self.assertEqual([row['id'] for row in m._rows], ['two', 'one'])
        m.sort(-1)
        self.assertEqual([row['id'] for row in m._rows], ['one', 'two'])
