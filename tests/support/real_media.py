"""Disposable codec variants of the pinned real recording; no live library reads."""
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess

from scripts.check_fixtures import waveform_reference


@dataclass
class RealMedia:
    root: Path
    source: Path
    files: dict[str, Path]
    ffmpeg: str
    ffprobe: str

    @classmethod
    def prepare(cls, root):
        reference, manifest = waveform_reference()
        ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
        if not ffmpeg or not ffprobe:
            raise RuntimeError('Real-media checks require FFmpeg and ffprobe')
        source = reference / manifest['source_file']
        root = Path(root)
        clip = root / 'real-excerpt.wav'
        subprocess.run([ffmpeg, '-v', 'error', '-nostdin', '-i', str(source), '-ss', '40',
                        '-t', '6', '-ar', '44100', '-ac', '2', '-c:a', 'pcm_s24le', str(clip)],
                       check=True, capture_output=True, timeout=30)
        files = {'wav24':clip}
        for name, suffix, options in (
            ('wav16', '.wav', ['-c:a', 'pcm_s16le']),
            ('aiff24', '.aiff', ['-c:a', 'pcm_s24be']),
            ('flac24', '.flac', ['-c:a', 'flac', '-sample_fmt', 's32']),
            ('mp3', '.mp3', ['-c:a', 'libmp3lame', '-q:a', '2']),
            ('aac', '.m4a', ['-c:a', 'aac', '-b:a', '192k']),
        ):
            path = root / (name + suffix)
            subprocess.run([ffmpeg, '-v', 'error', '-nostdin', '-i', str(clip), *options, str(path)],
                           check=True, capture_output=True, timeout=30)
            files[name] = path
        return cls(root, source, files, ffmpeg, ffprobe)

    def probe(self, path):
        value = subprocess.run([self.ffprobe, '-v', 'error', '-show_streams', '-show_packets',
                                '-of', 'json', str(path)],
                               check=True, capture_output=True, timeout=15)
        document = json.loads(value.stdout)
        stream = document['streams'][0]
        stream['packet_duration'] = float(sum(int(packet['duration']) for packet in document['packets'])
                                          * Fraction(stream['time_base']))
        return stream

    def pcm(self, path):
        import numpy as np
        value = subprocess.run([self.ffmpeg, '-v', 'error', '-nostdin', '-i', str(path),
                                '-f', 'f32le', '-acodec', 'pcm_f32le', '-'],
                               check=True, capture_output=True, timeout=15)
        return np.frombuffer(value.stdout, dtype='<f4').reshape(-1, 2)
