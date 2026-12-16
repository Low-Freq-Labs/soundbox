"""One guarded Rockbox preference required by shared Apple media paths."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from .device_staging import new_file_output, staged_output, PublicationOwnershipLost
from .sync import DeviceSession
from . import stock_delete


_KEY = b'playlist viewer track display'
_TITLE_VALUES = {b'title from tags', b'title and album from tags'}
_LIMIT = 1024 * 1024


@dataclass(frozen=True)
class ConfigCapture:
    payload: bytes | None
    epoch: tuple[int, ...] | None
    parent: tuple[int, int]


def _epoch(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _capture(session: DeviceSession, relative: Path) -> ConfigCapture:
    with session.parent_fd(relative) as (parent, name):
        directory = os.fstat(parent)
        parent_identity = (directory.st_dev, directory.st_ino)
        try:
            handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except FileNotFoundError:
            return ConfigCapture(None, None, parent_identity)
        with os.fdopen(handle, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or before.st_dev != session.mount_identity[0] or before.st_size > _LIMIT):
                raise ValueError('Rockbox display configuration is not a bounded regular file')
            raw = stream.read(_LIMIT + 1)
            named = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (len(raw) > _LIMIT or _epoch(before) != _epoch(named)
                    or _epoch(before) != _epoch(os.fstat(stream.fileno()))):
                raise RuntimeError('Rockbox display configuration changed during capture')
        with session.parent_fd(relative) as (current, _name):
            row = os.fstat(current)
            if (row.st_dev, row.st_ino) != parent_identity:
                raise RuntimeError('Rockbox display configuration parent changed')
        return ConfigCapture(raw, _epoch(before), parent_identity)


def _values(payload: bytes | None) -> list[bytes]:
    return [line.split(b':', 1)[1].strip().lower()
            for line in (payload or b'').splitlines()
            if b':' in line and line.split(b':', 1)[0].strip().lower() == _KEY]


@dataclass(frozen=True)
class TitleDisplayUpdate:
    relative: Path
    observations: tuple[tuple[Path, ConfigCapture], ...]
    payload: bytes

    @property
    def before(self) -> ConfigCapture:
        return dict(self.observations)[self.relative]

    def require_current(self, session: DeviceSession) -> None:
        for relative, observed in self.observations:
            if _capture(session, relative) != observed:
                raise RuntimeError('Rockbox preferences changed after planning; make a fresh plan')

    def publish(self, session: DeviceSession) -> ConfigCapture:
        self.require_current(session)
        destination = session.guard(self.relative)
        publication = None
        def guard():
            if publication is None or not publication.published:
                self.require_current(session)
                return
            # NewFilePublication owns the published target descriptor, including
            # its temporary cleanup claim. Retain every sibling observation.
            session.revalidate()
            for relative, observed in self.observations:
                if relative != self.relative and _capture(session, relative) != observed:
                    raise RuntimeError('Rockbox preferences changed during publication')
        if self.before.payload is None:
            with new_file_output(destination, session.parent_fd, guard) as publication:
                publication.output.write(self.payload)
                publication.publish()
                current = _capture(session, self.relative)
                opened = os.fstat(publication.output.fileno())
                if current.payload != self.payload or current.epoch != _epoch(opened):
                    raise PublicationOwnershipLost('Rockbox display preference readback failed')
                publication.require_current()
                os.fsync(publication.parent)
                publication.accept()
                return current
        published = None
        renamed = False
        def verify(parent):
            nonlocal published, renamed
            renamed = True
            published = _capture(session, self.relative)
            if (published.payload != self.payload
                    or published.epoch != _epoch(os.fstat(output.fileno()))):
                raise PublicationOwnershipLost('Rockbox display preference readback failed')
            os.fsync(parent)
        try:
            with staged_output(destination, session.parent_fd, guard, after_publish=verify) as output:
                output.write(self.payload)
        except Exception as exc:
            if renamed:
                raise PublicationOwnershipLost('Rockbox display publication needs recovery') from exc
            raise
        assert published is not None
        return published

    def rollback(self, session: DeviceSession, published: ConfigCapture, recovery: Path) -> None:
        def guard():
            if _capture(session, self.relative) != published:
                raise RuntimeError('Rockbox preferences changed after publication; preserved for review')
        guard()
        if self.before.payload is None:
            entity = stock_delete.capture(session, self.relative)
            if entity is None or entity.epoch[:5] != published.epoch:
                raise RuntimeError('Rockbox display preference ownership changed')
            claim = recovery / 'created-config.pending'
            stock_delete.retire(session, entity, claim)
            with session.parent_fd(self.relative) as (parent, _name):
                os.fsync(parent)
            return
        def verify(parent):
            current = _capture(session, self.relative)
            if (current.payload != self.before.payload
                    or current.epoch != _epoch(os.fstat(output.fileno()))):
                raise PublicationOwnershipLost('Rockbox display rollback readback failed')
            os.fsync(parent)
        with staged_output(session.guard(self.relative), session.parent_fd, guard, after_publish=verify) as output:
            output.write(self.before.payload)


def plan_title_display(session: DeviceSession) -> TitleDisplayUpdate | None:
    """Select tagged titles, retaining every unrelated byte and fixed.cfg precedence."""
    observations = tuple((relative, _capture(session, relative)) for relative in (
        Path('.rockbox/config.cfg'), Path('.rockbox/config.cfg.new'), Path('.rockbox/fixed.cfg')))
    relative, current = observations[0]
    if observations[1][1].payload is not None:
        relative, current = observations[1]
    if _values(observations[2][1].payload):
        relative, current = observations[2]
    values = _values(current.payload)
    if values and values[-1] in _TITLE_VALUES:
        return None
    if any(value not in {b'track name', b'full path'} | _TITLE_VALUES for value in values):
        raise ValueError('Unknown Rockbox playlist display setting; existing preferences were preserved')
    raw = current.payload or b''
    lines = raw.splitlines(keepends=True)
    changed = []
    for line in lines:
        if b':' in line and line.split(b':', 1)[0].strip().lower() == _KEY:
            prefix, value = line.split(b':', 1)
            ending = b'\r\n' if line.endswith(b'\r\n') else b'\n' if line.endswith(b'\n') else b''
            space = value[:len(value) - len(value.lstrip(b' \t'))]
            line = prefix + b':' + space + b'title from tags' + ending
        changed.append(line)
    payload = b''.join(changed)
    if not values:
        ending = b'\r\n' if b'\r\n' in raw else b'\n'
        if payload and not payload.endswith(b'\n'):
            payload += ending
        payload += _KEY + b': title from tags' + ending
    return TitleDisplayUpdate(relative, observations, payload)
