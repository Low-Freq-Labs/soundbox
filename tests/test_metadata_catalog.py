"""Catalog choices preserve native row identity rather than musical aliases."""
from copy import deepcopy
import subprocess
import sys
import unittest

from soundbox import metadata_catalog as catalog
from soundbox.rekordbox_write import WriteProofError


def key(identity, name, *, deleted=0):
    return dict(ID=identity, ScaleName=name, Seq=1, UUID='uuid-' + identity, rb_local_deleted=deleted,
                rb_local_synced=1, usn=9007199254740993, updated_at='2026-12-02 12:00:00.000 +00:00')


class MetadataCatalog(unittest.TestCase):
    def test_fresh_reader_and_desktop_import_orders_do_not_depend_on_prior_writer_imports(self):
        for first in ('soundbox.rekordbox_db','desktop.metadata_save_controller'):
            result=subprocess.run([sys.executable,'-c',f'import {first}; import soundbox.metadata_catalog'],
                                  capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_same_pitch_alias_choices_keep_distinct_raw_ids_and_complete_large_native_clock_facts(self):
        rows = [key('700','Am'),key('701','Am'),key('702','Em'),key('703','Am',deleted=1)]
        choices = catalog.choices({'key':rows},'key')
        self.assertEqual(choices,[('700','8A (Am)'),('701','8A (Am)'),('702','9A (Em)')])
        selected = catalog.selected({'key':rows},'key','700','702')
        self.assertEqual(selected,[rows[0],rows[2]])
        self.assertIs(type(selected[0]['usn']),int)
        selected[0]['ScaleName']='Changed'
        self.assertEqual(rows[0]['ScaleName'],'Am')
        self.assertEqual(catalog.label('key',rows[2]),'9A')

    def test_raw_zero_sentinel_is_distinct_from_null_empty_and_missing_catalog_identity(self):
        rows = [key('700','Am')]
        self.assertEqual(catalog.selected({'key':rows},'key','0','700'),rows)
        for expected in (None,'',0,False):
            with self.assertRaises(WriteProofError):catalog.selected({'key':rows},'key',expected,'700')
        for facts in ({},{'key':[]},{'key':[key('700','Am',deleted=1)]},{'key':[rows[0],rows[0]]}):
            with self.assertRaises(WriteProofError):catalog.selected(facts,'key','0','700')

    def test_complete_caption_code_sort_and_typed_cells_are_selection_identity(self):
        row = dict(ID='7',Commnt='Blue',ColorCode=0x0000FF,SortKey=6,UUID='color-7',rb_local_deleted=0)
        selected = catalog.selected({'color':[row]},'color','0','7')
        self.assertEqual(catalog.choices({'color':[row]},'color'),[('7','Blue')])
        for column,value in (('Commnt','Other caption'),('ColorCode',0x123456),('SortKey',7),('ColorCode',255.0)):
            changed = deepcopy(selected);changed[0][column]=value
            self.assertFalse(catalog.same_rows(selected,changed))

    def test_malformed_or_unbounded_facts_do_not_gain_catalog_selection_semantics(self):
        for value in ([],{'label':[]},{'key':[key('1','Am')]*(catalog.MAX_ROWS+1)},
                      {'key':[dict(ID='1',ScaleName='Am',rb_local_deleted=False)]},
                      {'color':[dict(ID='7',ColorCode=float('nan'))]}, {'key':[dict(ID='1',ScaleName='bad\0text')]}):
            with self.assertRaises(WriteProofError):catalog.validate(value)
        with self.assertRaises(WriteProofError):catalog.choices({'key':[key('700','Am'),key('700','Em')]},'key')


if __name__ == '__main__':unittest.main()
