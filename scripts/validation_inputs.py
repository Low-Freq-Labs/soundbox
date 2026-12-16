"""Bind validation receipts to exact repository inputs and the local toolchain."""
from __future__ import annotations

import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def require_assertions_enabled():
    """Validation and inherited Python probes must retain assertion oracles."""
    if sys.flags.optimize or os.environ.get('PYTHONOPTIMIZE') not in (None, '', '0'):
        raise ValueError('Python assertions must be enabled for validation; remove -O/-OO and unset PYTHONOPTIMIZE')


def repository_inputs(root=ROOT):
    """Include uncommitted/new files; excluded private fixtures have their own gate."""
    completed = subprocess.run(
        ['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
        cwd=root, capture_output=True, check=True)
    files = sorted(set(os.fsdecode(name) for name in completed.stdout.split(b'\0') if name))
    rows = {}
    for name in files:
        path = root / name
        if path.is_symlink():
            raw = b'link\0' + os.fsencode(os.readlink(path))
            kind = 'symlink'
        elif path.is_file():
            raw = path.read_bytes()
            kind = 'file'
        elif not path.exists():
            raw = b'deleted\0'
            kind = 'deleted'
        else:
            raise ValueError(f'Unsupported validation input: {name}')
        rows[name] = dict(sha256=hashlib.sha256(raw).hexdigest(),
                          kind=kind,
                          executable=bool(path.exists() and path.stat().st_mode & 0o111))
    if not rows:
        raise ValueError('No repository inputs')
    return rows


def environment_inputs():
    return dict(python=sys.version, executable=str(Path(sys.executable).resolve()),
                optimization=dict(level=sys.flags.optimize,inherited=os.environ.get('PYTHONOPTIMIZE')),
                platform=platform.platform(), machine=platform.machine(),
                packages=sorted([d.metadata['Name'].lower(), d.version] for d in metadata.distributions()),
                tools=tool_inputs(),
                fixture_overrides={key:os.environ.get(key) for key in (
                    'SOUNDBOX_IPOD_CAPTURE', 'SOUNDBOX_WAVEFORM_REFERENCE',
                    'SOUNDBOX_CDJ_REFERENCE', 'SOUNDBOX_RUST_KIT')})


def tool_inputs():
    result = {}
    rust = Path(os.environ.get('SOUNDBOX_RUST_KIT', ROOT/'soundbox-cdj-ref/toolchain-1.99'))
    for name, executable, flag in (
            ('ffmpeg', shutil.which('ffmpeg'), '-version'),
            ('ffprobe', shutil.which('ffprobe'), '-version'),
            ('clang', shutil.which('clang'), '--version'),
            ('cmake', shutil.which('cmake'), '--version'),
            ('rustc', str(rust/'install/bin/rustc'), '--version')):
        if not executable:
            raise ValueError('Missing validation tool: ' + name)
        path = Path(executable).resolve(strict=True)
        completed = subprocess.run([str(path), flag], capture_output=True, text=True,
                                   check=True, timeout=15)
        result[name] = dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            version=completed.stdout.strip())
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def capture(root=ROOT):
    return dict(repository=repository_inputs(root), environment=environment_inputs())


def same_software(previous, current):
    """Prose has a fresh layout check; code, policies, fixtures and agent rules bind tests."""
    def executable_inputs(snapshot):
        rows = snapshot.get('repository')
        if not isinstance(rows, dict):
            raise ValueError('No complete passing release receipt for these exact inputs')
        def documentation(name, row):
            path = Path(name)
            if path.name in ('AGENTS.md', 'CLAUDE.md'):
                return False
            return (row.get('kind') in ('file', 'deleted') and not row.get('executable')
                    and (path.name == 'README.md' or name == 'CONTRIBUTING.md'
                         or path.parts[0] == 'docs' and path.suffix == '.md'))
        return {name:row for name,row in rows.items() if not documentation(name, row)}
    return (previous.get('environment') == current.get('environment')
            and executable_inputs(previous) == executable_inputs(current))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.pending')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def verify_pins(root=ROOT):
    from packaging.requirements import Requirement
    pending = [root/'requirements.txt']
    seen = set()
    count = 0
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('-r '):
                pending.append(path.parent/line[3:].strip())
                continue
            required = Requirement(line)
            pins = list(required.specifier)
            if len(pins) != 1 or pins[0].operator != '==' or '*' in pins[0].version:
                raise ValueError('Validation dependencies must be exactly pinned: ' + required.name)
            actual = metadata.version(required.name)
            if actual != pins[0].version:
                raise ValueError(f'{required.name}: installed {actual}, required {pins[0].version}')
            count += 1
    print(f'Pinned environment: {count} requirements verified')


def verify_dependencies():
    from packaging.requirements import Requirement
    for distribution in metadata.distributions():
        for raw in distribution.requires or ():
            required = Requirement(raw)
            if required.marker is not None and not required.marker.evaluate({'extra':''}):
                continue
            actual = metadata.version(required.name)
            if not required.specifier.contains(actual, prereleases=True):
                raise ValueError(f'{distribution.metadata["Name"]} needs {required}; installed {actual}')
    print('Installed dependency requirements verified')


def fixture_tree_inputs(root, paths):
    """Hash consumed files and directory membership without following redirects."""
    from scripts.check_fixtures import OfflineReadSession
    files = {}
    directories = []

    def stamp(value):
        return (value.st_dev, value.st_ino, value.st_mode, value.st_size,
                value.st_mtime_ns, value.st_ctime_ns)

    def capture(parent, name, relative):
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if stat.S_ISDIR(before.st_mode):
            flags |= os.O_DIRECTORY
        elif not stat.S_ISREG(before.st_mode):
            raise ValueError('Unsupported fixture path: ' + relative)
        descriptor = os.open(name, flags, dir_fd=parent)
        try:
            if stamp(os.fstat(descriptor)) != stamp(before):
                raise ValueError('Fixture changed while opening: ' + relative)
            if stat.S_ISDIR(before.st_mode):
                directories.append(relative)
                with os.scandir(descriptor) as entries:
                    names = sorted(entry.name for entry in entries)
                for child in names:
                    capture(descriptor, child, relative+'/'+child)
            else:
                with os.fdopen(os.dup(descriptor), 'rb') as source:
                    files[relative] = hashlib.file_digest(source, 'sha256').hexdigest()
            after = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if stamp(os.fstat(descriptor)) != stamp(before) or stamp(after) != stamp(before):
                raise ValueError('Fixture changed during capture: ' + relative)
        finally:
            os.close(descriptor)

    reader = OfflineReadSession(root)
    try:
        for relative in paths:
            parts = Path(relative).parts
            if not parts or any(part in ('.', '..', '/') for part in parts):
                raise ValueError('Invalid fixture path')
            descriptor = os.dup(reader.fd)
            try:
                for part in parts[:-1]:
                    child = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY,
                                    dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = child
                capture(descriptor, parts[-1], relative)
            finally:
                os.close(descriptor)
        reader.revalidate()
    finally:
        reader.close()
    return dict(root=str(root), files=files, directories=sorted(directories))


def fixture_inputs():
    from scripts.check_fixtures import cdj_reference, ipod_capture, waveform_reference
    ipod = ipod_capture()
    wave, wave_manifest = waveform_reference()
    cdj = cdj_reference()
    cdj_manifest = json.loads((ROOT/'tests/fixtures/cdj-reference.json').read_text())
    result = {'ipod':fixture_tree_inputs(ipod, (
        'inventory.json', 'config.after.cfg', 'device/iPod_Control/iTunes',
        'device/iPod_Control/Artwork', 'device/iPod_Control/Device'))}
    for name, root, files in (
            ('waveform', wave, wave_manifest['files']), ('cdj', cdj, cdj_manifest['files'])):
        result[name] = dict(root=str(root), files={
            file:hashlib.sha256((root/file).read_bytes()).hexdigest() for file in files})
    return result


if __name__ == '__main__':
    verify_pins()
    verify_dependencies()
