"""Copied-catalog timing never admits live roots or redirected fixture leaves."""
from pathlib import Path
import hashlib
import json
import os
import tempfile
import unittest
from unittest import mock

from scripts import benchmark_cdj_merge as benchmark,check_fixtures
from soundbox.cdj_usb import DATABASE_FILES


class CopiedCatalogAdmission(unittest.TestCase):
    def setUp(self):
        area=self.enterContext(tempfile.TemporaryDirectory(prefix='soundbox-benchmark-inputs-'))
        self.root=Path(area).resolve();self.source=self.root/'copy';self.source.mkdir()
        self.originals={relative:f'generated catalog {index}'.encode()
                        for index,relative in enumerate(DATABASE_FILES)}
        for relative,raw in self.originals.items():
            path=self.source/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)

    def foreign_copy(self):
        area=self.enterContext(tempfile.TemporaryDirectory(prefix='soundbox-benchmark-foreign-'))
        root=Path(area).resolve()
        for relative in DATABASE_FILES:
            path=root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'generated foreign payload')
        (root/'fixture.json').write_bytes(b'{"proof":"foreign"}')
        return root

    def test_late_catalog_or_recipe_leaf_redirect_is_not_read_after_admission(self):
        foreign=self.foreign_copy();(self.source/'fixture.json').write_bytes(b'{"proof":"original"}')
        actual=benchmark.copied_inputs
        for relative in (*DATABASE_FILES,'fixture.json'):
            with self.subTest(relative=relative):
                path=self.source/relative;original=path.read_bytes();arrived=[]
                def admitted(source):
                    result=actual(source);path.unlink();path.symlink_to(foreign/relative);arrived.append(True)
                    return result
                try:
                    with mock.patch.object(benchmark,'copied_inputs',side_effect=admitted), \
                            mock.patch.object(os,'fdopen',side_effect=AssertionError('Payload read before complete admission')), \
                            mock.patch.object(benchmark,'run_renderer') as render:
                        with self.assertRaisesRegex(ValueError,'Unsupported CDJ metadata path'):benchmark.sample(self.source)
                    self.assertEqual(arrived,[True]);render.assert_not_called()
                finally:path.unlink();path.write_bytes(original)

    def test_late_absolute_parent_redirect_is_refused_before_payload_reads(self):
        foreign=self.foreign_copy();(foreign/'copy').mkdir()
        container=self.root/'container';container.mkdir();self.source.rename(container/'copy')
        self.source=container/'copy';actual=benchmark.copied_inputs;arrived=[]
        def admitted(source):
            result=actual(source);container.rename(self.root/'parked');container.symlink_to(foreign,target_is_directory=True)
            arrived.append(True);return result
        with mock.patch.object(benchmark,'copied_inputs',side_effect=admitted), \
                mock.patch.object(benchmark,'run_renderer') as render:
            with self.assertRaisesRegex(ValueError,'remounted'):benchmark.sample(self.source)
        self.assertEqual(arrived,[True]);render.assert_not_called()

    def test_absolute_parent_redirect_at_root_open_is_not_followed(self):
        foreign=self.foreign_copy();container=self.root/'container';container.mkdir()
        self.source.rename(container/'copy');self.source=container/'copy'
        actual_open=os.open;arrived=[]
        def opening(name,flags,*args,**kwargs):
            if name=='container' and kwargs.get('dir_fd') is not None and not arrived:
                container.rename(self.root/'parked');container.symlink_to(foreign,target_is_directory=True);arrived.append(True)
            return actual_open(name,flags,*args,**kwargs)
        with mock.patch.object(os,'open',side_effect=opening), \
                mock.patch.object(os,'fdopen',side_effect=AssertionError('Payload read through redirected root')), \
                mock.patch.object(benchmark,'run_renderer') as render:
            with self.assertRaises(OSError):benchmark.sample(self.source)
        self.assertEqual(arrived,[True]);render.assert_not_called()

    def test_late_leaf_redirect_at_payload_open_cannot_read_foreign_bytes(self):
        foreign=self.foreign_copy();(self.source/'fixture.json').write_bytes(b'{"proof":"original"}')
        actual_open,actual_fdopen=os.open,os.fdopen
        foreign_entities={(path.stat().st_dev,path.stat().st_ino)
                          for path in foreign.rglob('*') if path.is_file()}
        for relative in (*DATABASE_FILES,'fixture.json'):
            with self.subTest(relative=relative):
                path=self.source/relative;original=path.read_bytes();arrived=[]
                def opening(name,flags,*args,**kwargs):
                    if name==path.name and kwargs.get('dir_fd') is not None and not arrived:
                        path.unlink();path.symlink_to(foreign/relative);arrived.append(True)
                    return actual_open(name,flags,*args,**kwargs)
                def reading(descriptor,*args,**kwargs):
                    info=os.fstat(descriptor)
                    self.assertNotIn((info.st_dev,info.st_ino),foreign_entities,'Foreign descriptor reached payload read')
                    return actual_fdopen(descriptor,*args,**kwargs)
                try:
                    with mock.patch.object(os,'open',side_effect=opening),mock.patch.object(os,'fdopen',side_effect=reading), \
                            mock.patch.object(benchmark,'run_renderer') as render:
                        with self.assertRaises(OSError):benchmark.sample(self.source)
                    self.assertEqual(arrived,[True]);render.assert_not_called()
                finally:path.unlink();path.write_bytes(original)

    def test_parent_redirect_at_payload_open_keeps_reads_on_original_descriptors_and_refuses(self):
        foreign=self.foreign_copy();arrived=[];opened=[]
        foreign_entities={(path.stat().st_dev,path.stat().st_ino)
                          for path in foreign.rglob('*') if path.is_file()}
        actual_open,actual_fdopen=os.open,os.fdopen
        def opening(path,flags,*args,**kwargs):
            if path=='export.pdb' and kwargs.get('dir_fd') is not None and not arrived:
                parent=self.source/'PIONEER/rekordbox';parent.rename(self.root/'parked')
                parent.symlink_to(foreign/'PIONEER/rekordbox',target_is_directory=True);arrived.append(True)
            return actual_open(path,flags,*args,**kwargs)
        def reading(descriptor,*args,**kwargs):
            info=os.fstat(descriptor);entity=(info.st_dev,info.st_ino)
            self.assertNotIn(entity,foreign_entities,'Foreign payload descriptor reached read')
            opened.append(entity);return actual_fdopen(descriptor,*args,**kwargs)
        with mock.patch.object(os,'open',side_effect=opening),mock.patch.object(os,'fdopen',side_effect=reading), \
                mock.patch.object(benchmark,'run_renderer') as render:
            with self.assertRaises(OSError):benchmark.sample(self.source)
        self.assertEqual(arrived,[True]);self.assertTrue(opened);render.assert_not_called()

    def test_recipe_capture_is_detached_and_bounded(self):
        recipe=self.source/'fixture.json';recipe.write_bytes(b'{"proof":"original"}')
        root,originals,fixture=benchmark.capture_inputs(self.source)
        self.assertEqual(root,self.source);self.assertEqual(originals,self.originals)
        recipe.write_bytes(b'{"proof":"later"}');self.assertEqual(fixture,{'proof':'original'})
        recipe.write_bytes(b' '*(1024*1024+1))
        with self.assertRaisesRegex(ValueError,'Unsupported CDJ metadata file'):
            benchmark.capture_inputs(self.source)

    def generated_reference_manifest(self):
        repository=self.root/'repository';path=repository/'tests/fixtures/cdj-reference.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'files':{relative:{'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
                                               for relative,raw in self.originals.items()}}))
        self.enterContext(mock.patch.object(check_fixtures,'ROOT',repository))
        self.enterContext(mock.patch.dict('os.environ',{'SOUNDBOX_CDJ_REFERENCE':str(self.source)}))

    def test_default_resolver_refuses_late_leaf_redirect_without_opening_foreign_payload(self):
        self.generated_reference_manifest();foreign=self.foreign_copy();arrived=[]
        actual_open,actual_fdopen=os.open,os.fdopen
        foreign_entities={(path.stat().st_dev,path.stat().st_ino)
                          for path in foreign.rglob('*') if path.is_file()}
        path=self.source/DATABASE_FILES[-1]
        def opening(name,flags,*args,**kwargs):
            if name==path.name and kwargs.get('dir_fd') is not None and not arrived:
                path.unlink();path.symlink_to(foreign/DATABASE_FILES[-1]);arrived.append(True)
            return actual_open(name,flags,*args,**kwargs)
        def reading(descriptor,*args,**kwargs):
            info=os.fstat(descriptor)
            self.assertNotIn((info.st_dev,info.st_ino),foreign_entities,'Default resolver opened foreign payload')
            return actual_fdopen(descriptor,*args,**kwargs)
        with mock.patch.object(os,'open',side_effect=opening),mock.patch.object(os,'fdopen',side_effect=reading):
            with self.assertRaisesRegex(RuntimeError,'redirected'):check_fixtures.cdj_reference()
        self.assertEqual(arrived,[True])

    def test_generated_default_resolver_preserves_complete_immutable_hash_checks(self):
        self.generated_reference_manifest()
        self.assertEqual(check_fixtures.cdj_reference(),self.source)
        path=self.source/DATABASE_FILES[-1];path.write_bytes(self.originals[DATABASE_FILES[-1]]+b'changed')
        with self.assertRaisesRegex(RuntimeError,'Frozen CDJ fixture changed'):check_fixtures.cdj_reference()
        path.write_bytes(self.originals[DATABASE_FILES[-1]])
        (self.source/DATABASE_FILES[0]).unlink()
        with self.assertRaisesRegex(RuntimeError,'missing'):check_fixtures.cdj_reference()
        self.source.rename(self.root/'missing-reference')
        with self.assertRaisesRegex(RuntimeError,'missing'):check_fixtures.cdj_reference()

    def test_regular_temp_copy_reaches_renderer_with_exact_copied_bytes(self):
        class ReachedRenderer(Exception):pass
        def inspect(command,baseline):
            self.assertEqual(command,'inspect')
            self.assertTrue(baseline.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            self.assertNotEqual(baseline,self.source)
            self.assertEqual({relative:(baseline/relative).read_bytes() for relative in DATABASE_FILES},self.originals)
            raise ReachedRenderer()
        with mock.patch.object(benchmark,'run_renderer',side_effect=inspect) as render:
            with self.assertRaises(ReachedRenderer):benchmark.sample(self.source)
        render.assert_called_once()
        self.assertEqual({relative:(self.source/relative).read_bytes() for relative in DATABASE_FILES},self.originals)

    def test_lexical_live_roots_refuse_before_resolution_or_payload_reads(self):
        for path in ('/Volumes/generated','/dev/generated','/volumes/generated','/tmp/../Volumes/generated'):
            with self.subTest(path=path),mock.patch.object(Path,'resolve',side_effect=AssertionError('live path resolution')), \
                    mock.patch.object(Path,'read_bytes',side_effect=AssertionError('live payload read')):
                with self.assertRaisesRegex(RuntimeError,'offline'):benchmark.copied_inputs(path)

    def test_resolved_live_aliases_refuse_before_file_observation(self):
        for destination in ('/Volumes/generated','/dev/generated'):
            with self.subTest(destination=destination),mock.patch.object(Path,'resolve',return_value=Path(destination)), \
                    mock.patch.object(Path,'is_dir',side_effect=AssertionError('live directory observation')), \
                    mock.patch.object(Path,'read_bytes',side_effect=AssertionError('live payload read')):
                with self.assertRaisesRegex(RuntimeError,'offline'):
                    benchmark.copied_inputs(self.root/'generated-alias')

    def test_catalog_and_optional_recipe_redirects_refuse_before_any_payload_read(self):
        foreign=self.root/'foreign';foreign.write_bytes(b'generated foreign sentinel')
        for relative in (*DATABASE_FILES,'fixture.json'):
            with self.subTest(relative=relative):
                path=self.source/relative;original=path.read_bytes() if path.exists() else None
                if path.exists():path.unlink()
                path.symlink_to(foreign)
                try:
                    with mock.patch.object(Path,'read_bytes',side_effect=AssertionError('payload read before admission')), \
                            mock.patch.object(benchmark,'run_renderer') as render:
                        with self.assertRaisesRegex(ValueError,'redirects'):benchmark.sample(self.source)
                    render.assert_not_called()
                finally:
                    path.unlink()
                    if original is not None:path.write_bytes(original)
        self.assertEqual(foreign.read_bytes(),b'generated foreign sentinel')

    def test_parent_directory_redirect_refuses_before_any_payload_read(self):
        catalog_parent=self.source/'PIONEER/rekordbox'
        moved=self.root/'catalogs';catalog_parent.rename(moved);catalog_parent.symlink_to(moved,target_is_directory=True)
        with mock.patch.object(Path,'read_bytes',side_effect=AssertionError('payload read before admission')):
            with self.assertRaisesRegex(ValueError,'redirects'):benchmark.sample(self.source)

    def test_missing_catalog_refuses_before_reading_other_catalogs(self):
        (self.source/DATABASE_FILES[-1]).unlink()
        with mock.patch.object(Path,'read_bytes',side_effect=AssertionError('payload read before complete admission')):
            with self.assertRaisesRegex(ValueError,'missing'):benchmark.sample(self.source)

    def test_explicit_cli_source_cannot_bypass_shared_offline_admission(self):
        with mock.patch('sys.argv',['benchmark','--source','/Volumes/generated']), \
                mock.patch.object(benchmark,'sample') as sample, \
                mock.patch.object(benchmark,'cdj_reference') as default:
            with self.assertRaisesRegex(RuntimeError,'offline'):benchmark.main()
        sample.assert_not_called();default.assert_not_called()

    def test_default_cdj_fixture_uses_same_guard_before_manifest_reads(self):
        with mock.patch.dict('os.environ',{'SOUNDBOX_CDJ_REFERENCE':'/dev/generated'}), \
                mock.patch.object(Path,'read_text',side_effect=AssertionError('fixture manifest read')), \
                mock.patch.object(Path,'read_bytes',side_effect=AssertionError('fixture payload read')):
            with self.assertRaisesRegex(RuntimeError,'offline'):check_fixtures.cdj_reference()


if __name__=='__main__':unittest.main()
