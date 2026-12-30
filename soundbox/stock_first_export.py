"""Prepare a Classic catalog for stock export or automatic dual-boot setup."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct

from .device_readiness import stock_filesystem_supported
from .device_staging import destination_io, new_file_output
from .stock_ipod_capture import MissingStockDatabase, StockIpodNativeCapture, capture_stock_ipod_native
from .stock_ipod_signing import StockSigningContext, normalize_firewire_guid, sign_stock_database


def _require(condition: bool) -> None:
    if not condition:
        raise MissingStockDatabase('First export requires a verified empty Apple Classic layout')


def _entries(path: Path, device: int) -> dict[str, os.stat_result]:
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_dev == device)
    found: dict[str, os.stat_result] = {}
    with os.scandir(path) as rows:
        for row in rows:
            item = row.stat(follow_symlinks=False)
            _require(len(found) < 128 and item.st_dev == device and
                     (stat.S_ISDIR(item.st_mode) or stat.S_ISREG(item.st_mode)))
            found[row.name] = item
    return found


def _layout_entries(root: Path, folder: Path, device: int, dual: bool) -> dict[str, os.stat_result]:
    """Ignore only validated FAT metadata paired with an entry we still inspect."""
    names = _entries(folder, device)
    if not dual:
        return names
    from .stock_delete import capture
    from .sync import DeviceSession
    from .transaction_outcome import _appledouble

    companions = [name for name in names if name.startswith('._') and name[2:] in names
                  and not name[2:].startswith('._')]
    if companions:
        session = DeviceSession(root, [], create=False)
        for name in companions:
            item = capture(session, folder.relative_to(root) / name)
            _require(item is not None and _appledouble(session, item))
            del names[name]
    return names


def _empty_layout(root: Path, guid: str, *, dual: bool = False, staging: str = '',
                  recovery: Path | None = None):
    device = root.lstat().st_dev
    try:
        rockbox = (root / '.rockbox').lstat()
    except FileNotFoundError:
        _require(not dual)
        firmware: tuple[tuple[str, int], ...] = ()
    else:
        _require(dual and stat.S_ISDIR(rockbox.st_mode) and rockbox.st_dev == device)
        firmware = (('.rockbox', rockbox.st_ino),)
    control = root / 'iPod_Control'
    try:
        children = _layout_entries(root, control, device, dual)
    except FileNotFoundError as exc:
        raise MissingStockDatabase('Apple iPod folders are not available') from exc
    _require({'iTunes', 'Music', 'Device'} <= children.keys() <=
             {'iTunes', 'Music', 'Device', 'Tones', 'Artwork'})
    _require(stat.S_ISDIR(children['Device'].st_mode))
    if 'Artwork' in children:
        _require(not _entries(control / 'Artwork', device))
    music = control / 'Music'
    for name in _layout_entries(root, music, device, dual):
        _require(bool(re.fullmatch(r'F[0-9]{2}', name)))
        _require(not _entries(music / name, device))
    itunes = _layout_entries(root, control / 'iTunes', device, dual)
    allowed_itunes = {'iTunesControl', 'iTunesLock', staging}
    if dual:
        allowed_itunes.update({'iTunesPrefs', 'iTunesPrefs.plist'})
    _require(itunes.keys() <= allowed_itunes)
    _require(all(stat.S_ISREG(item.st_mode) for item in itunes.values()))
    if 'iTunesLock' in itunes:
        _require(itunes['iTunesLock'].st_size == 0)
    state = root / '.soundbox'
    try:
        state.lstat()
    except FileNotFoundError:
        _require(recovery is None and not dual)
    else:
        names = _layout_entries(root, state, device, dual)
        allowed = {'ipod-identity.txt'}
        if dual:
            _require('ipod-identity.txt' in names)
        if recovery is not None:
            allowed.add('stock-ipod-recovery')
            directory = state / 'stock-ipod-recovery'
            journal = _layout_entries(root, directory, device, dual)
            expected = {recovery.name, 'pending-retirement.json'}
            _require(journal.keys() == expected)
        _require(names.keys() <= allowed)
        if 'ipod-identity.txt' in names:
            from .stock_ipod_signing_identity import read_portable_signing_candidate
            _require(stat.S_ISREG(names['ipod-identity.txt'].st_mode))
            _require(read_portable_signing_candidate(root) == guid)
    return firmware + tuple((name, children[name].st_ino) for name in sorted(children))


@dataclass(frozen=True)
class FirstStockExport:
    native: StockIpodNativeCapture = field(repr=False)
    mount: tuple[int, int]
    folders: tuple[tuple[str, int], ...]
    volume_uuid: str
    guid: str = field(repr=False)
    filesystem: str
    dual: bool = False

    def require_layout(self, root: Path) -> None:
        self.native.require_target(root)
        info = root.stat()
        _require((info.st_dev, info.st_ino) == self.mount)
        _require(_empty_layout(root, self.guid, dual=self.dual) == self.folders)

    def require_hardware(self, facts, filesystem: str) -> None:
        _require(facts.writable is True and facts.usb_mode == 'apple' and
                 facts.usb_family == 'iPod Classic' and not facts.identity_conflict)
        _require(bool(self.volume_uuid) and facts.volume_uuid == self.volume_uuid)
        _require(filesystem == self.filesystem and stock_filesystem_supported(filesystem, dual_boot=self.dual))
        _require(facts.usb_serial.upper() == self.guid == facts.firewire_guid.upper())

    def publish(self, session, recovery: Path, *, revalidate=None) -> None:
        """Journaled empty catalog becomes the rollback point for the media transaction."""
        root = session.target
        path = session.guard(Path('iPod_Control/iTunes/iTunesDB'))
        if self.dual:
            _require(revalidate is not None)
        with new_file_output(path, session.parent_fd, revalidate or session.revalidate) as publication:
            publication.output.write(self.native.database)
            with destination_io(path, 'identity'):
                _require(_empty_layout(root, self.guid, dual=self.dual, staging=publication.temporary,
                                       recovery=recovery) == self.folders)
            publication.publish()
            with destination_io(path, 'directory_flush'):
                os.fsync(publication.parent)
            with destination_io(path, 'readback'):
                actual = capture_stock_ipod_native(root, include_artwork=True)
                _require(actual == self.native)
            publication.accept()


def prepare_first_export(root: Path, facts, filesystem: str) -> FirstStockExport:
    return _prepare_empty_classic(root, facts, filesystem, dual=False)


def _prepare_empty_classic(root: Path, facts, filesystem: str, *, dual: bool) -> FirstStockExport:
    """Build proposed bytes in memory only. Never infer blankness from a missing file."""
    from clickwheel.ipod.ipod_models import capabilities_for_family_gen  # type: ignore[import-untyped]
    from clickwheel.ipod.itunesdb_writer.mhbd_writer import write_mhbd  # type: ignore[import-untyped]

    root = root.resolve(strict=True)
    info = root.stat()
    _require(facts.usb_mode == 'apple' and facts.usb_family == 'iPod Classic')
    _require(bool(facts.firewire_guid) and facts.writable is True and not facts.identity_conflict)
    guid = normalize_firewire_guid(facts.firewire_guid)
    folders = _empty_layout(root, guid, dual=dual)
    capabilities = capabilities_for_family_gen('iPod Classic', '1st Gen')
    _require(capabilities is not None and int(capabilities.checksum) == 1)
    # A reconnect before the first commit must still find the saved export intention.
    binding = f'soundbox-first-classic-v1:{facts.volume_uuid.upper()}:{guid}'
    library_id = int.from_bytes(hashlib.sha256(binding.encode()).digest()[:8], 'little') or 1
    raw = write_mhbd([], db_id=secrets.randbits(64) or 1, capabilities=capabilities,
                     reference_info={'version': 117, 'lib_persistent_id': library_id})
    _require(struct.unpack_from('<Q', raw, 0x48)[0] == library_id)
    database = sign_stock_database(raw, StockSigningContext(bytes.fromhex(guid)))
    native = StockIpodNativeCapture(root, database, hashlib.sha256(database).hexdigest(),
                                    None, '', None, True)
    first = FirstStockExport(native, (info.st_dev, info.st_ino), folders, facts.volume_uuid, guid, filesystem, dual)
    first.require_hardware(facts, filesystem)
    first.require_layout(root)
    return first


def initialize_connected_dual(root: Path, facts, filesystem: str, *, sources, expected_mount,
                              revalidate, observe) -> StockIpodNativeCapture:
    """Create only the missing signed Apple catalog on an owned Apple USB connection."""
    from .operation_control import cancellation_disabled, checkpoint
    from .stock_ipod_signing import verified_stock_signing_context
    from .sync import DeviceSession
    from .transaction_outcome import begin_recovery, record_outcome

    session = DeviceSession(root, list(sources), create=False)
    _require(session.mount_identity == expected_mount)
    revalidate()
    first = _prepare_empty_classic(session.target, facts, filesystem, dual=True)
    _require(first.mount == expected_mount)
    verified_stock_signing_context(first.native.database, first.guid)

    def current():
        session.revalidate()
        revalidate()

    first.require_hardware(*observe())
    first.require_layout(session.target)
    current()
    recovery = Path('.soundbox/stock-ipod-recovery') / ('dual-setup-' + secrets.token_hex(16))
    checkpoint()
    # Once the journal exists, finish the small publication before honoring Cancel.
    # Command, source and mount checks remain active throughout.
    with cancellation_disabled():
        evidence = begin_recovery(session, recovery)
        journal = recovery / 'plan.json'
        payload = json.dumps(dict(operation='dual-setup', transaction_state='executing',
                                  database_sha256=first.native.database_sha256)).encode()
        current()
        session.atomic_write(journal, payload)
        first.require_hardware(*observe())
        current()
        evidence.require_current(session)
        _require(session.guard(journal).read_bytes() == payload)
        first.publish(session, recovery, revalidate=current)
        current()
        record_outcome(session, recovery, 'committed')
        evidence.retire(session)
    current()
    return first.native


def publish_first_artwork(session, relative: Path, chunks, expected: str, entities: dict) -> None:
    """Bind each absent artwork leaf to its own descriptor through verification."""
    from . import stock_delete
    from .operation_control import checkpoint

    with new_file_output(session.guard(relative), session.parent_fd, session.revalidate) as publication:
        for chunk in chunks:
            checkpoint()
            publication.output.write(chunk)
        publication.publish()
        with destination_io(relative, 'readback'):
            publication.output.seek(0)
            _require(hashlib.file_digest(publication.output, 'sha256').hexdigest() == expected)
            entity = stock_delete.capture(session, relative)
            if entity is None:
                raise RuntimeError('New artwork disappeared before verification')
            publication.require_current()
            stock_delete.verify(session, entity)
        publication.accept()
        entities[relative] = entity
