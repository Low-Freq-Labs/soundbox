"""Recover a signing ID by verifying the mounted catalog, independent of boot mode.

Saved Apple IDs and on-device SysInfo are candidates, not physical identity or
write permission. Only a complete, current catalog signature admits a candidate;
the existing planner and commit still own fresh mount/catalog checks.
"""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from collections.abc import Callable, Sequence
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
from typing import TYPE_CHECKING, Iterator
from xml.parsers.expat import ExpatError

from .device_staging import new_file_output, open_parent, staged_output, PublicationOwnershipLost
from .device_readiness import stock_filesystem_supported
from .stock_ipod_identity import (
    StockIdentityObservation, hardware_model, model_from_serial, normalize_display_model,
)
from .sync import DeviceSession
from .stock_ipod_signing import StockSigningError, normalize_firewire_guid
from .stock_ipod_format import StockWriteFormat, inspect_stock_write_format

if TYPE_CHECKING:
    from .stock_ipod_info import StockIpodSnapshot


_MAX_DATABASE = 256 * 1024 * 1024
_MAX_PREFERENCES = 4 * 1024 * 1024
_MAX_CANDIDATES = 64
IDENTITY_PATH = Path('.soundbox/ipod-identity.txt')
_IDENTITY_PROFILE = 'soundbox-ipod-identity-v1'
PORTABLE_DETAIL_SOURCE = 'Saved Apple connection (.soundbox/ipod-identity.txt)'


def _epoch(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _captured_file(root: Path, identity: tuple[int, int], relative: Path,
                   limit: int) -> Iterator[bytes]:
    with open_parent(root, identity, relative) as (parent, name):
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(handle, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_dev != identity[0]
                    or before.st_size > limit):
                raise ValueError('Unsupported signing observation file')
            raw = stream.read(limit + 1)
            if len(raw) > limit or _epoch(before) != _epoch(os.fstat(stream.fileno())):
                raise ValueError('Signing observation changed during capture')
            yield raw
            named = os.stat(name, dir_fd=parent, follow_symlinks=False)
            current_root = root.stat()
            if (_epoch(before) != _epoch(named)
                    or _epoch(before) != _epoch(os.fstat(stream.fileno()))
                    or (current_root.st_dev, current_root.st_ino) != identity):
                raise ValueError('Signing observation changed before verification')
            with open_parent(root, identity, relative) as (current, _name):
                original_parent, current_parent = os.fstat(parent), os.fstat(current)
                if ((original_parent.st_dev, original_parent.st_ino)
                        != (current_parent.st_dev, current_parent.st_ino)):
                    raise ValueError('Signing observation parent changed')


def _guid(value: object) -> str:
    if not isinstance(value, (str, bytes)):
        return ''
    try:
        return normalize_firewire_guid(value)
    except StockSigningError:
        return ''


def _saved_candidates(path: Path) -> set[str]:
    try:
        with _captured_file(path.parent, (path.parent.stat().st_dev, path.parent.stat().st_ino),
                            Path(path.name), _MAX_PREFERENCES) as raw:
            value = plistlib.loads(raw)
        devices = value.get('Devices') if isinstance(value, dict) else None
        if not isinstance(devices, dict) or len(devices) > _MAX_CANDIDATES:
            return set()
        return {guid for key, row in devices.items()
                if isinstance(row, dict) and str(row.get('Device Class', '')).casefold() == 'ipod'
                and (guid := _guid(key))}
    except (OSError, ValueError, RuntimeError, TypeError, OverflowError, ExpatError):
        return set()


def _metadata_candidates(root: Path, identity: tuple[int, int]) -> set[str]:
    candidates = set()
    for name in ('SysInfo', 'SysInfoExtended'):
        try:
            with _captured_file(root, identity, Path('iPod_Control/Device') / name,
                                1024 * 1024) as raw:
                try:
                    fields = plistlib.loads(raw)
                except (ValueError, TypeError, OverflowError, ExpatError):
                    fields = dict(line.split(':', 1) for line in raw.decode('utf-8').splitlines()
                                  if ':' in line)
                if isinstance(fields, dict):
                    for key, value in fields.items():
                        if str(key).strip().casefold() in {'firewireguid', 'firewireid'}:
                            if guid := _guid(value.strip() if isinstance(value, str) else value):
                                candidates.add(guid)
        except (OSError, ValueError, RuntimeError, TypeError, OverflowError):
            continue
    return candidates


def _portable_record(raw: bytes) -> dict:
    if len(raw) > 16 * 1024:
        return {}
    try:
        def unique_fields(pairs):
            fields = {}
            for key, item in pairs:
                if key in fields:
                    raise ValueError('Duplicate portable identity field')
                fields[key] = item
            return fields
        value = json.loads(raw, object_pairs_hook=unique_fields)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    if not isinstance(value, dict) or value.get('profile') != _IDENTITY_PROFILE:
        return {}
    guid = _guid(value.get('firewire_guid'))
    return value if guid else {}


def _portable_fields(raw: bytes) -> dict[str, str]:
    value = _portable_record(raw)
    return {'firewire_guid': _guid(value.get('firewire_guid'))} if value else {}


def _detail(value: object) -> str:
    if not isinstance(value, str):
        return ''
    text = value.strip()
    return text if len(text) <= 128 and all(ord(char) >= 32 for char in text) else ''


def _device_details(serial: str, model: str, firmware: str, family: str = '') -> dict[str, str]:
    serial = _detail(serial)
    model = normalize_display_model(_detail(model))
    serial_model, _suffix = model_from_serial(serial)
    if model and serial_model and model != serial_model:
        raise ValueError('Conflicting Apple device details; identity file was preserved')
    model = model or serial_model
    hardware = hardware_model(model)
    if hardware is not None and family and hardware.family != family:
        raise ValueError('Conflicting Apple device family; identity file was preserved')
    values = {'serial_number': serial, 'model_number': model}
    firmware = _detail(firmware)
    if re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', firmware):
        values['firmware_version'] = firmware
    if hardware is not None:
        values.update(family=hardware.family, generation=hardware.generation, dac_name=hardware.dac_name)
    elif family in {'iPod Classic', 'iPod Video'}:
        values['family'] = family
    return {key: text for key, text in values.items() if text}


def read_portable_device_details(root: Path, database: bytes, *,
                                 firewire_guid: str = '') -> StockIdentityObservation:
    """Display-only saved observations, bound to the exact captured Apple catalog."""
    try:
        target = root.resolve(strict=True)
        info = target.stat()
        with _captured_file(target, (info.st_dev, info.st_ino), IDENTITY_PATH, 16 * 1024) as raw:
            fields = _portable_record(raw)
            guid = _guid(fields.get('firewire_guid'))
            if not guid or firewire_guid and guid != _guid(firewire_guid):
                return StockIdentityObservation()
            observed = inspect_stock_write_format(database, firewire_guid=guid)
            if not observed.writable or not observed.signature_verified:
                return StockIdentityObservation()
            values = _device_details(_detail(fields.get('serial_number')),
                _detail(fields.get('model_number')), _detail(fields.get('firmware_version')),
                _detail(fields.get('family')))
        return StockIdentityObservation(
            model_number=values.get('model_number', ''),
            model_source=PORTABLE_DETAIL_SOURCE if values.get('model_number') else '',
            serial_number=values.get('serial_number', ''),
            serial_source=PORTABLE_DETAIL_SOURCE if values.get('serial_number') else '',
            firmware_version=values.get('firmware_version', ''),
            firmware_source=PORTABLE_DETAIL_SOURCE if values.get('firmware_version') else '')
    except (OSError, ValueError, RuntimeError):
        return StockIdentityObservation()


def _portable_candidate(root: Path, identity: tuple[int, int]) -> str:
    try:
        with _captured_file(root, identity, IDENTITY_PATH, 16 * 1024) as raw:
            fields = _portable_fields(raw)
        return fields.get('firewire_guid', '')
    except (OSError, ValueError, RuntimeError):
        return ''


def read_portable_signing_candidate(root: str | Path) -> str:
    """Read only the small hint; header readiness is not signature verification."""
    try:
        target = Path(root).resolve(strict=True)
        info = target.stat()
        return _portable_candidate(target, (info.st_dev, info.st_ino))
    except (OSError, ValueError, RuntimeError):
        return ''


def publish_stock_signing_identity(session: DeviceSession, firewire_guid: str, *,
                                    serial_number: str = '', model_number: str = '',
                                    firmware_version: str = '', expected_database_sha256: str = '',
                                    revalidate: Callable[[], None] | None = None) -> bool:
    """Enroll one immutable informational file; preserve every existing occupant.

    Call only at an owned export completion or an explicitly requested enrollment.
    A crash can leave either no file or one complete candidate. It grants nothing
    until a later full signature verification; media/catalog rollback is separate.
    """
    guid = _guid(firewire_guid)
    if not guid:
        raise ValueError('A verified Apple signing ID is required')
    def guard() -> None:
        session.revalidate()
        if revalidate is not None:
            revalidate()

    guard()
    with _captured_file(session.target, session.mount_identity,
                        Path('iPod_Control/iTunes/iTunesDB'), _MAX_DATABASE) as database:
        observed = inspect_stock_write_format(database, firewire_guid=guid)
        if not observed.writable or not observed.signature_verified:
            raise ValueError('The current Apple database does not verify this signing ID')
        if expected_database_sha256 and hashlib.sha256(database).hexdigest() != expected_database_sha256:
            raise ValueError('The Apple database changed after its captured inspection')
    return _publish_portable_candidate(session, guid, serial_number=serial_number,
        model_number=model_number, firmware_version=firmware_version,
        guard=guard, database=database)


def _publish_portable_candidate(session: DeviceSession, guid: str, *, serial_number: str,
                                model_number: str, firmware_version: str,
                                guard: Callable[[], None], database: bytes | None = None,
                                provenance: str = '', family: str = '',
                                enrich: bool = False) -> bool:
    guard()
    details = _device_details(serial_number, model_number, firmware_version, family)
    try:
        with _captured_file(session.target, session.mount_identity, IDENTITY_PATH, 16 * 1024) as raw:
            existing = _portable_fields(raw)
        if existing.get('firewire_guid') == guid:
            if enrich:
                return _enrich_portable_details(session, raw, details, guard)
            return False
        raise ValueError('The existing iPod identity file needs review; it was preserved')
    except FileNotFoundError:
        pass
    value = {'profile': _IDENTITY_PROFILE, 'firewire_guid': guid}
    if provenance:
        value['provenance'] = provenance
    value.update(details)
    payload = (json.dumps(value, indent=2, sort_keys=True) + '\n').encode('utf-8')
    destination = session.guard(IDENTITY_PATH)
    with new_file_output(destination, session.parent_fd, guard) as publication:
        publication.output.write(payload)
        publication.publish()
        publication.output.seek(0)
        if publication.output.read() != payload:
            raise ValueError('Portable iPod identity readback failed')
        if database is not None:
            with _captured_file(session.target, session.mount_identity,
                                Path('iPod_Control/iTunes/iTunesDB'), _MAX_DATABASE) as current:
                if current != database:
                    raise ValueError('The Apple database changed during identity enrollment')
        publication.require_current()
        os.fsync(publication.parent)
        with open_parent(session.target, session.mount_identity, Path('.soundbox')) as (root, _name):
            os.fsync(root)
        publication.accept()
    return True


def _enrich_portable_details(session: DeviceSession, original: bytes,
                             details: dict[str, str], guard: Callable[[], None]) -> bool:
    """Add missing facts to our same-ID record, leaving a complete old/new file.

    The signing ID never changes. This informational atomic replacement has no
    native catalog/media rollback and cannot acknowledge a lost owner or readback.
    """
    value = _portable_record(original)
    for key in ('serial_number', 'model_number', 'family'):
        saved, current = _detail(value.get(key)), details.get(key, '')
        if key == 'model_number':
            saved = normalize_display_model(saved)
        if saved and current and saved.casefold() != current.casefold():
            raise ValueError('Conflicting saved Apple device details; identity file was preserved')
    changed = {key: text for key, text in details.items() if key not in value or value[key] == ''}
    if not changed:
        return False
    # Cross-check retained fields too; never join a saved serial with a different model.
    merged = value | changed
    _device_details(_detail(merged.get('serial_number')), _detail(merged.get('model_number')),
                    _detail(merged.get('firmware_version')), _detail(merged.get('family')))
    payload = (json.dumps(merged, indent=2, sort_keys=True) + '\n').encode('utf-8')
    if len(payload) > 16 * 1024:
        raise ValueError('Enriched iPod identity exceeds its bounded format; original preserved')
    with session.parent_fd(IDENTITY_PATH) as (parent, name):
        parent_info = os.fstat(parent)
        parent_identity = (parent_info.st_dev, parent_info.st_ino)
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError('Existing iPod identity is not an owned regular file')
        def require_original():
            guard()
            with _captured_file(session.target, session.mount_identity, IDENTITY_PATH, 16 * 1024) as current:
                if current != original:
                    raise ValueError('The iPod identity changed before enrichment; replacement preserved')
                with session.parent_fd(IDENTITY_PATH) as (current_parent, current_name):
                    directory = os.fstat(current_parent)
                    named = os.stat(current_name, dir_fd=current_parent, follow_symlinks=False)
                    if ((directory.st_dev, directory.st_ino) != parent_identity
                            or _epoch(named) != _epoch(before)):
                        raise ValueError('The iPod identity ownership changed before enrichment')
        renamed = False
        def verify(parent):
            nonlocal renamed
            renamed = True
            guard()
            with _captured_file(session.target, session.mount_identity, IDENTITY_PATH, 16 * 1024) as current:
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if current != payload or _epoch(named) != _epoch(os.fstat(output.fileno())):
                    raise PublicationOwnershipLost('Portable device detail readback failed')
            os.fsync(parent)
            guard()
            with _captured_file(session.target, session.mount_identity, IDENTITY_PATH, 16 * 1024) as current:
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if current != payload or _epoch(named) != _epoch(os.fstat(output.fileno())):
                    raise PublicationOwnershipLost('Portable device details changed before acknowledgement')
        try:
            with staged_output(session.guard(IDENTITY_PATH), session.parent_fd, require_original,
                               after_publish=verify, mode=stat.S_IMODE(before.st_mode)) as output:
                output.write(payload)
        except Exception as exc:
            if renamed:
                raise PublicationOwnershipLost('Portable device details need readback; complete file retained') from exc
            raise
    return True


@dataclass(frozen=True)
class ConnectedAppleIdentity:
    target: Path
    writable: bool
    filesystem: str
    usb_serial: str
    usb_family: str
    identity_conflict: bool = False
    serial_number: str = ''
    model: str = ''
    firmware_version: str = ''


def enroll_connected_stock_identity(snapshot: StockIpodSnapshot | ConnectedAppleIdentity,
                                     sources: Sequence[Path], *, usb_mode: str,
                                     expected_mount_identity: tuple[int, int],
                                     revalidate: Callable[[], None]) -> bool:
    """Save an observed Apple hardware candidate before catalog/export inspection."""
    if usb_mode != 'apple':
        return False
    guid = _guid(snapshot.usb_serial)
    if (not guid or snapshot.writable is not True or snapshot.identity_conflict
            or snapshot.usb_family not in {'iPod Classic', 'iPod Video'}
            or not (str(snapshot.filesystem).casefold() in {'ms-dos fat32', 'ms-dos (fat32)'}
                    or stock_filesystem_supported(snapshot.filesystem, dual_boot=(snapshot.target / '.rockbox').exists()))):
        return False
    session = DeviceSession(snapshot.target, list(sources), create=False)
    if session.mount_identity != expected_mount_identity:
        raise ValueError('The iPod remounted after its captured inspection')
    def guard():
        session.revalidate()
        revalidate()
    return _publish_portable_candidate(session, guid,
        serial_number=snapshot.serial_number, model_number=snapshot.model,
        firmware_version=snapshot.firmware_version, guard=guard,
        provenance='apple-usb-observation', family=snapshot.usb_family, enrich=True)


def portable_identity_warning(session: DeviceSession, write_format: StockWriteFormat | None, *,
                              serial_number: str = '', model_number: str = '') -> str:
    """Report optional enrollment separately from a completed media transaction."""
    if write_format is None or not write_format.requires_fwid or not write_format.signature_verified:
        return ''
    try:
        publish_stock_signing_identity(session, write_format.firewire_guid,
                                      serial_number=serial_number, model_number=model_number)
        return ''
    except (OSError, ValueError, RuntimeError) as exc:
        if getattr(exc, 'recovery_status', '') == 'recovery required':
            raise
        return f'Portable iPod identity was not saved: {exc}'


def resolve_stock_signing_identity(root: str | Path, *,
                                   preferences_path: Path | None = None) -> str:
    """Read on demand; never scan songs, write files, or substitute a saved model."""
    try:
        target = Path(root).resolve(strict=True)
        info = target.stat()
        identity = (info.st_dev, info.st_ino)
        candidates = _metadata_candidates(target, identity)
        candidates.update(_saved_candidates(preferences_path or (
            Path.home() / 'Library/Preferences/com.apple.iPod.plist')))
        if portable := _portable_candidate(target, identity):
            candidates.add(portable)
        if not candidates or len(candidates) > _MAX_CANDIDATES:
            return ''
        verified = set()
        with _captured_file(target, identity, Path('iPod_Control/iTunes/iTunesDB'),
                            _MAX_DATABASE) as database:
            for candidate in candidates:
                observed = inspect_stock_write_format(database, firewire_guid=candidate)
                if observed.writable and observed.requires_fwid and observed.signature_verified:
                    verified.add(candidate)
        return next(iter(verified)) if len(verified) == 1 else ''
    except (OSError, ValueError, RuntimeError, TypeError, OverflowError):
        return ''
