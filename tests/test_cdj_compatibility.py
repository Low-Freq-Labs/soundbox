"""Compatibility checks never rewrite or stage audio."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from soundbox import cdj_compatibility as compatibility


class CommonPlayerFormats(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()

    def audio(self,name,rate=44100,subtype='PCM_24'):
        path=self.root/name
        t=np.arange(rate)/rate
        samples=np.stack((.5*np.sin(2*np.pi*1000*t),.25*np.cos(2*np.pi*1000*t)),axis=1)
        sf.write(path,samples,rate,subtype=subtype)
        return path,samples

    def test_inspection_preserves_original_files_and_creates_no_output(self):
        for fmt,subtype in [('WAV','FLOAT'),('WAVEX','FLOAT'),('WAV','PCM_32'),('WAVEX','PCM_32'),
                            ('WAVEX','PCM_24'),('WAV','PCM_16'),('FLAC','PCM_24'),('AIFF','PCM_24')]:
            with self.subTest(fmt=fmt,subtype=subtype):
                path=self.root/(subtype+'.'+('wav' if fmt.startswith('WAV') else fmt.lower()))
                samples=np.tile([[-2.625,.25],[1.2,-.5],[1.2,-.5]],(14700,1))
                sf.write(path,samples,44100,format=fmt,subtype=subtype)
                before=path.read_bytes()
                inventory=set(self.root.iterdir())
                compatibility.inspect(path)
                self.assertEqual(set(self.root.iterdir()),inventory)
                self.assertEqual(path.read_bytes(),before)

    def test_standard_pcm_is_accepted_and_float_high_rate_and_flac_are_candidates(self):
        for name,rate,subtype,expected in (('normal.wav',44100,'PCM_24','compatible'),
                ('normal.aiff',48000,'PCM_16','compatible'),('float.wav',44100,'FLOAT','convert'),
                ('high.wav',96000,'PCM_16','convert'),('lossless.flac',44100,'PCM_24','convert')):
            with self.subTest(name=name):
                path,_=self.audio(name,rate,subtype)
                before=path.read_bytes();self.assertEqual(compatibility.inspect(path)['status'],expected)
                self.assertEqual(path.read_bytes(),before)
