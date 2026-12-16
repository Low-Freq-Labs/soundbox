"""Exclusive new artwork segment publication and exact-entity retirement.

Existing referenced pixel files stay on the range-write protocol. New segments
are complete, read back and durably witnessed before any catalog references them.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .device_staging import PublicationOwnershipLost, new_file_output
from .operation_control import checkpoint
from . import stock_delete

if TYPE_CHECKING:
    from .stock_artwork import RenderedStockArtwork, StockIthmbPlan
    from .sync import DeviceSession


def hash_existing_segment(session: DeviceSession, entity: stock_delete.IndexedFile) -> str:
    """Hash one captured regular entity through its pinned nonblocking descriptor."""
    digest = hashlib.sha256()
    with session.parent_fd(entity.relative_path) as (parent, name):
        parent_info = os.fstat(parent)
        if (parent_info.st_dev, parent_info.st_ino) != entity.parent_identity:
            raise RuntimeError('Artwork parent changed before baseline hashing')
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            opened = os.fstat(descriptor)
            if (not stock_delete._regular(opened, session.mount_identity[0])
                    or stock_delete._epoch(opened) != entity.epoch):
                raise RuntimeError('Artwork entity changed before baseline hashing')
            remaining = entity.size
            while remaining:
                checkpoint()
                block = os.read(descriptor, min(1024 * 1024, remaining))
                if not block:
                    raise RuntimeError('Artwork entity truncated during baseline hashing')
                digest.update(block)
                remaining -= len(block)
            if os.read(descriptor, 1):
                raise RuntimeError('Artwork entity grew during baseline hashing')
            if (stock_delete._epoch(os.fstat(descriptor)) != entity.epoch
                    or stock_delete._epoch(os.stat(name, dir_fd=parent, follow_symlinks=False)) != entity.epoch):
                raise RuntimeError('Artwork entity changed during baseline hashing')
            with session.parent_fd(entity.relative_path) as (current_parent, _name):
                current = os.fstat(current_parent)
                if (current.st_dev, current.st_ino) != entity.parent_identity:
                    raise RuntimeError('Artwork parent changed during baseline hashing')
        finally:
            os.close(descriptor)
    stock_delete.verify(session, entity)
    session.revalidate()
    return digest.hexdigest()


def require_file_baseline(session: DeviceSession, plan: StockIthmbPlan) -> None:
    current = stock_delete.capture(session, plan.relative_path)
    if not plan.before_exists:
        if current is not None:
            raise RuntimeError(f'Artwork file appeared after dry-run: {plan.relative_path}')
    elif (current is None or current.size != plan.before_size
          or current.epoch[3] != plan.before_mtime_ns):
        raise RuntimeError(f'Artwork file changed after dry-run: {plan.relative_path}')


def publish_new_segments(session: DeviceSession, rendered: RenderedStockArtwork,
                         recovery: Path, entities: dict[Path, stock_delete.IndexedFile],
                         remember_journal: Callable[[Path], None]) -> None:
    for plan in rendered.ithmb_files:
        if plan.before_exists:
            continue
        require_file_baseline(session, plan)
        writes = sorted((row for row in rendered.range_writes
                         if row.relative_path == plan.relative_path), key=lambda row: row.offset)
        offset = 0
        for row in writes:
            if row.offset != offset:
                raise RuntimeError('New artwork segment has a noncontiguous pixel layout')
            offset += row.segment.size
        if offset != plan.size:
            raise RuntimeError('New artwork segment has incomplete pixels')
        # Intent precedes publication. A crash before the later entity witness
        # leaves reviewable evidence, never automatic authority to delete a leaf.
        journal = recovery / ('new-artwork-' + plan.relative_path.stem + '.json')
        payload = dict(format='soundbox-new-ithmb-v1', path=str(plan.relative_path),
                       size=plan.size, state='preparing', authority='Fresh entity and catalog proof required')
        session.atomic_write(journal, json.dumps(payload, sort_keys=True).encode() + b'\n')
        remember_journal(journal)
        with new_file_output(session.guard(plan.relative_path), session.parent_fd,
                             session.revalidate) as publication:
            expected = hashlib.sha256()
            for row in writes:
                checkpoint()
                raw = row.segment.path.read_bytes()
                if len(raw) != row.segment.size or hashlib.sha256(raw).hexdigest() != row.segment.sha256:
                    raise RuntimeError('New artwork pixel source changed before publication')
                publication.output.write(raw)
                expected.update(raw)
            publication.publish()
            publication.output.seek(0)
            landed = hashlib.sha256()
            count = 0
            while block := publication.output.read(1024 * 1024):
                checkpoint()
                landed.update(block)
                count += len(block)
            if count != plan.size or landed.digest() != expected.digest():
                raise RuntimeError('New artwork segment failed descriptor readback')
            publication.require_current()
            entity = stock_delete.capture(session, plan.relative_path)
            if entity is None:
                raise PublicationOwnershipLost('New artwork disappeared before ownership capture')
            payload.update(state='verified', sha256=landed.hexdigest(),
                           epoch=entity.epoch, parent=entity.parent_identity)
            encoded = json.dumps(payload, sort_keys=True).encode() + b'\n'
            session.atomic_write(journal, encoded)
            remember_journal(journal)
            if session.guard(journal).read_bytes() != encoded:
                raise RuntimeError('New artwork entity journal failed readback')
            publication.require_current()
            stock_delete.verify(session, entity)
            publication.accept()
            entities[plan.relative_path] = entity
