"""Resolve required offline release inputs; never discover mounted devices or AppData."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))

from soundbox.cdj_usb import CdjReadSession


def offline_path(path) -> Path:
    """Resolve copied inputs without admitting conventional live device roots."""
    def device_root(value):
        return len(value.parts)>1 and value.parts[1].casefold() in ('volumes','dev')
    path=Path(os.path.abspath(Path(path).expanduser()))
    if device_root(path):
        raise RuntimeError('Release inputs must be offline, never a live device path')
    resolved=path.resolve()
    if device_root(resolved):
        raise RuntimeError('Release inputs must be offline, never a live device alias')
    return resolved


class OfflineReadSession(CdjReadSession):
    """Open an admitted absolute root without following any parent or leaf link."""
    def __init__(self,root):
        self.target=root;self.fd=None
        try:
            self.fd=os.open(root.anchor,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
            for part in root.parts[1:]:
                child=os.open(part,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY,dir_fd=self.fd)
                os.close(self.fd);self.fd=child
            self.initial=os.fstat(self.fd)
        except BaseException:
            self.close();raise


def ipod_capture() -> Path:
    path = Path(os.environ.get('SOUNDBOX_IPOD_CAPTURE',
        ROOT / 'soundbox-ipod-ref/offline-lifecycle/20260926-163945')).resolve()
    if path == Path('/Volumes') or Path('/Volumes') in path.parents:
        raise RuntimeError('Release fixtures must be offline, never a mounted device')
    for name in ('inventory.json', 'config.after.cfg', 'device/iPod_Control/iTunes/iTunesDB'):
        if not (path / name).is_file():
            raise RuntimeError(f'Required offline iPod fixture missing: {path / name}. '
                               'Set SOUNDBOX_IPOD_CAPTURE to the preserved capture; never a live device.')
    return path


def waveform_reference() -> tuple[Path, dict]:
    path = Path(os.environ.get('SOUNDBOX_WAVEFORM_REFERENCE',
        ROOT / 'soundbox-waveform-ref/20261001')).resolve()
    if path == Path('/Volumes') or Path('/Volumes') in path.parents:
        raise RuntimeError('Release fixtures must be offline, never a mounted device')
    manifest = json.loads((ROOT / 'tests/fixtures/waveform-reference.json').read_text())
    for name, row in manifest['files'].items():
        target = path / name
        if not target.resolve().is_relative_to(path):
            raise RuntimeError(f'Fixture redirects outside its snapshot: {target}')
        if not target.is_file():
            raise RuntimeError(f'Required frozen waveform fixture missing: {target}. '
                               'Set SOUNDBOX_WAVEFORM_REFERENCE to the preserved snapshot.')
        if target.stat().st_size != row['size'] or hashlib.sha256(target.read_bytes()).hexdigest() != row['sha256']:
            raise RuntimeError(f'Waveform reference fixture changed: {target}')
    return path, manifest


def cdj_reference() -> Path:
    path = offline_path(os.environ.get('SOUNDBOX_CDJ_REFERENCE',
        ROOT/'soundbox-cdj-ref/offline-integration-20261028'))
    manifest = json.loads((ROOT/'tests/fixtures/cdj-reference.json').read_text())
    reader=None
    try:
        reader=OfflineReadSession(path)
        before={name:reader.stamp(name) for name in manifest['files']}
        for name,row in manifest['files'].items():
            raw=reader.read(name)
            if len(raw)!=row['size'] or hashlib.sha256(raw).hexdigest()!=row['sha256']:
                raise RuntimeError('Frozen CDJ fixture changed: '+name)
        if before!={name:reader.stamp(name) for name in manifest['files']}:
            raise RuntimeError('Frozen CDJ fixture changed during capture')
    except (OSError,ValueError) as exc:
        raise RuntimeError('Required offline CDJ fixture is missing, changed or redirected; restore SOUNDBOX_CDJ_REFERENCE') from exc
    finally:
        if reader is not None:reader.close()
    return path


if __name__ == '__main__':
    print('Offline iPod fixture:', ipod_capture())
    print('Frozen waveform fixture:', waveform_reference()[0])
    print('Frozen CDJ fixture:', cdj_reference())
