"""Historical WAVE evidence and read-only audio inspection."""
from copy import deepcopy
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from uuid import uuid4

import numpy as np

from soundbox import analysis, local_grid, local_cues, wave_conversion as conversion


def wave(path, samples=None, *, rate=44100, channels=2, extensible=False):
    if samples is None:samples=np.tile(np.array([-.75,-.125,0,.125,.75],dtype='<f4'),rate*channels//5+1)[:rate*channels]
    samples=np.asarray(samples,dtype='<f4')
    fmt=struct.pack('<HHIIHH',65534 if extensible else 3,channels,rate,rate*channels*4,channels*4,32)
    if extensible:fmt+=struct.pack('<HHI',22,32,3)+bytes.fromhex('0300000000001000800000aa00389b71')
    metadata=[(b'JUNK',b'a'),(b'LIST',b'INFOIART'+struct.pack('<I',8)+b'artist\0\0'),
              (b'LIST',b'INFOINAM'+struct.pack('<I',6)+b'title\0'),
              (b'bext',bytes(602)),(b'cue ',struct.pack('<I',0)),(b'fact',struct.pack('<I',len(samples)//channels))]
    chunks=[*metadata[:2],(b'fmt ',fmt),*metadata[2:],(b'data',samples.tobytes()),(b'ID3 ',b'tag')]
    packed=b''.join(k+struct.pack('<I',len(v))+v+(b'\0' if len(v)&1 else b'') for k,v in chunks)
    path.write_bytes(b'RIFF'+struct.pack('<I',len(packed)+4)+b'WAVE'+packed)
    return metadata,samples


def other_chunks(path):
    raw=path.read_bytes();position=12;values=[]
    while position<len(raw):
        kind=raw[position:position+4];length=struct.unpack_from('<I',raw,position+4)[0]
        if kind not in (b'fmt ',b'data'):values.append(raw[position:position+8+length+(length&1)])
        position+=8+length+(length&1)
    return values



def historical_receipt(path, operation, tid, *, before='a'*64):
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    epoch=analysis.identity(path.stat())
    return dict(format=conversion.FORMAT,operation_id=operation,track_id=tid,path=str(path),
        stage=str(path.parent/'.soundbox-wave-old'),before_sha256=before,after_sha256=digest,
        before_epoch=epoch,epoch=epoch,size=epoch[2],frames=44100*8,sample_rate=44100,channels=2,
        peak=.5,gain=1.,gain_db=0.,max_error=0.,clipped_samples=0)


class WaveConversion(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();(self.root/'music').mkdir()
        self.path=self.root/'music/song.wav';self.recovery=self.root/'originals';self.op=str(uuid4())


    def test_inspection_preserves_repeated_chunks_and_overs(self):
        for extended in (False, True):
            wave(self.path,np.tile([1.25,-1.5],44100),extensible=extended)
            before=self.path.read_bytes()
            facts=conversion.layout(self.path)
            self.assertEqual(facts['frames'],44100)
            self.assertEqual([k for k,*_ in facts['chunks']].count(b'LIST'),2)
            self.assertEqual(self.path.read_bytes(),before)
            self.assertFalse(self.recovery.exists())

    def test_invalid_or_unacknowledged_receipt_never_supplies_a_digest(self):
        wave(self.path)
        job=dict(id=self.op,tracks=[dict(id='sb-song',path=str(self.path))])
        receipt=historical_receipt(self.path,self.op,'sb-song')
        for changed in (dict(stage='/other/file'),dict(after_sha256='?'),dict(gain=3),dict(track_id='other')):
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                conversion.acknowledged({conversion.KEY:[dict(receipt,**changed)]},job)
        other=dict(receipt,after_sha256='f'*64)
        for pair in ([other,receipt],[receipt,other]):
            with self.assertRaises(ValueError):
                conversion.acknowledged({conversion.KEY:pair},job)
        del receipt['epoch']
        with self.assertRaises(ValueError):
            conversion.acknowledged({conversion.KEY:[receipt]},job)

    def record(self):
        return dict(engine=analysis.ENGINE,path=str(self.path),sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
            epoch=analysis.identity(self.path.stat()),size=self.path.stat().st_size,duration=8.,bpm=120.,key='1A',
            beats=[[i%4+1,i*500,120.] for i in range(16)],first_cue=None,source_context={})


    def test_historical_rebind_preserves_manual_edits_and_does_not_touch_files(self):
        wave(self.path,np.zeros(44100*8*2))
        record=self.record()
        record['sha256']='a'*64
        before=local_cues.edit(local_grid.edit(record,'shift',1),'hot',1,'add',1234)
        baseline=deepcopy(before)
        receipt=historical_receipt(self.path,self.op,'sb-song')
        original=self.path.read_bytes()
        rebound=conversion.rebind(before,receipt)
        for field in ('beats','bpm','key','first_cue'):self.assertEqual(rebound[field],before[field])
        for field in ('grid_draft','cue_draft'):
            self.assertEqual({k:v for k,v in rebound[field].items() if k!='base_sha256'},
                             {k:v for k,v in before[field].items() if k!='base_sha256'})
        self.assertEqual(before,baseline)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(conversion.rebind(rebound,receipt),rebound)

    def test_unrelated_analysis_and_prepared_native_edits_cannot_be_rebound(self):
        wave(self.path,np.zeros(44100*8*2));record=self.record();receipt=historical_receipt(self.path,self.op,'sb-song')
        changed={**record,'sha256':'f'*64}
        with self.assertRaisesRegex(ValueError,'different conversion bytes'):conversion.rebind(changed,receipt)
        changed={**record,'duration':9.}
        with self.assertRaisesRegex(ValueError,'timing differs'):conversion.rebind(changed,receipt)
