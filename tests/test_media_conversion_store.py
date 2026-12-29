"""Legacy audio transactions are evidence only, even after a restart."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from tests.support.native_library import source_fixture
from test_wave_conversion import wave
from soundbox import rekordbox_tags as tags
from soundbox.rekordbox_write import _connect,RecoveryRequired

UUID='00000000-0000-4000-8000-000000000001'


def fixture(root):
    source=root/'source';source_fixture(source);audio=root/'music/song.wav';audio.parent.mkdir();wave(audio)
    conn=_connect(source/'master.db')
    try:
        columns={r[1] for r in conn.execute('PRAGMA table_info(djmdContent)')}
        if 'FileType' not in columns:conn.execute('ALTER TABLE djmdContent ADD COLUMN FileType INTEGER')
        conn.execute("UPDATE djmdContent SET UUID=?,FolderPath=?,FileType=11 WHERE ID='1'",(UUID,str(audio)))
        schema=tags._schema(conn)
    finally:conn.close()
    return source,audio,schema



class OriginalAudio(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data=self.root/'data'
        self.data.mkdir()
        self.audio=self.root/'song.wav'
        wave(self.audio)
        self.job=dict(id=str(uuid4()),tracks=[dict(id='one',path=str(self.audio))])

    def check(self):
        from soundbox.media_transition import require_original_import
        require_original_import(self.data,self.job,[])

    def test_unacknowledged_crash_prefixes_are_read_only_across_repeated_checks(self):
        from uuid import uuid5,UUID
        from soundbox.analysis import result_key
        operation=self.job['id']
        media=str(uuid5(UUID(operation),str(self.audio)))
        stage=self.root/('.soundbox-media-'+media+'.wav')
        original=self.audio.read_bytes()
        for directory in (self.data/'media-conversion-originals'/media,
                          self.data/'wave-conversion-originals'/operation/result_key(self.audio)):
            directory.mkdir(parents=True)
            for name in ('plan.json','original.wav','displaced','receipt.json'):
                (directory/name).write_bytes(original if name=='original.wav' else b'unknown')
                before={p:p.read_bytes() for p in directory.iterdir()}
                for _ in range(2):
                    with self.assertRaises(RecoveryRequired):self.check()
                    self.assertEqual({p:p.read_bytes() for p in directory.iterdir()},before)
                    self.assertEqual(self.audio.read_bytes(),original)
            directory.rename(directory.with_name('unrelated'))
            self.check()
        stage.write_bytes(b'orphan')
        with self.assertRaises(RecoveryRequired):self.check()
        self.assertEqual(stage.read_bytes(),b'orphan')
        self.assertEqual(self.audio.read_bytes(),original)

    def test_acknowledged_backup_does_not_exempt_a_different_operation_or_stage(self):
        from soundbox.media_transition import require_original_import
        from uuid import UUID, uuid5
        former=self.audio.with_suffix('.flac')
        prior=str(uuid5(UUID(self.job['id']),str(former)))
        current=str(uuid5(UUID(self.job['id']),str(self.audio)))
        confirmed=self.data/'media-conversion-originals'/prior
        confirmed.mkdir(parents=True)
        stage=self.audio.parent/'.soundbox-wave-old.wav'
        def check():
            require_original_import(self.data,self.job,[],media_paths={'one':str(former)},
                                    wave_stages={'one':str(stage)})
        check()
        for target in (stage,self.audio.parent/('.soundbox-media-'+prior+'.wav'),
                       self.audio.parent/('.soundbox-media-'+current+'.wav'),confirmed.parent/current):
            target.write_bytes(b'evidence')
            with self.assertRaises(RecoveryRequired):check()
            self.assertEqual(target.read_bytes(),b'evidence')
            target.rename(target.with_suffix('.retained'))

    def test_directory_count_does_not_determine_descriptor_count(self):
        import os
        active=set()
        opened,closed=os.open,os.close
        def acquire(*args,**kwargs):
            fd=opened(*args,**kwargs)
            active.add(fd)
            self.assertLess(len(active),32)
            return fd
        def release(fd):
            active.remove(fd)
            closed(fd)
        for i in range(128):
            folder=self.root/str(i)
            folder.mkdir()
            self.job['tracks'].append(dict(id=str(i),path=str(folder/'other.wav')))
        with mock.patch.object(os,'open',acquire),mock.patch.object(os,'close',release):
            self.check()
        self.assertFalse(active)

    def test_denied_probe_and_failed_close_never_release_scope_or_leak_other_handles(self):
        import os
        stat,close=os.stat,os.close
        def denied(name,*args,**kwargs):
            if name=='wave-conversion-originals':raise PermissionError('blocked')
            return stat(name,*args,**kwargs)
        closed=[]
        def error(fd):
            close(fd)
            closed.append(fd)
            if len(closed)==1:raise OSError('close fault')
        with mock.patch.object(os,'stat',denied),mock.patch.object(os,'close',error):
            with self.assertRaises(RecoveryRequired):self.check()
        self.assertGreater(len(closed),2)
        with mock.patch.object(os,'stat',denied):
            with self.assertRaises(RecoveryRequired):self.check()

class TechnicalHeaderProjection(unittest.TestCase):
    def test_usb_metadata_uses_actual_epoch_bound_header_without_changing_musical_fields(self):
        from soundbox.cdj_source import _actual_technical
        from soundbox.analysis import identity
        with tempfile.TemporaryDirectory() as area:
            path=Path(area).resolve()/'song.wav';path.write_bytes(b'new PCM24 bytes')
            dto=dict(sample_rate=96000,file_size=999,bitrate=6144,metadata=dict(bit_depth=32),bpm_x100=14500,key='1A',cues=[dict(time_ms=1234)])
            actual=dict(path=str(path),epoch=identity(path.stat()),facts=dict(status='compatible',family='wav',bits=24,channels=2,sample_rate=48000))
            _actual_technical(dto,actual,path)
            self.assertEqual((dto['sample_rate'],dto['file_size'],dto['metadata']['bit_depth']),(48000,path.stat().st_size,24))
            self.assertEqual((dto['bpm_x100'],dto['key'],dto['cues']),(14500,'1A',[dict(time_ms=1234)]))
            path.write_bytes(b'new user bytes');before=json.loads(json.dumps(dto));_actual_technical(dto,actual,path)
            self.assertEqual(dto,before)
