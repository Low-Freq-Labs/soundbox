"""Read-only removable-device classification and stock-iPod planning.

Detection never creates, edits, or removes anything. Stock write capability
describes the mounted database format; an actual sync still requires a complete
dry-run and explicit commit through :mod:`soundbox.stock_ipod`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import plistlib
import struct

from .device_readiness import FAT_FILESYSTEMS, stock_filesystem_supported
from .stock_ipod_format import StockWriteFormat, inspect_stock_write_format


@dataclass(frozen=True)
class DeviceProfile:
    kind: str
    label: str
    filesystem: str
    has_rockbox: bool
    has_stock_ipod: bool
    rockbox_export: bool
    stock_preview: bool
    stock_write: bool
    model: str = ""
    library_persistent_id: int = 0
    stock_format: StockWriteFormat | None = None

    @property
    def cdj_export(self) -> bool:
        return (self.kind == 'generic_usb' and not self.has_stock_ipod and not self.has_rockbox
                and self.filesystem in FAT_FILESYSTEMS | {'exfat'})

    def to_dict(self) -> dict:
        return asdict(self)


def _read_model(root: Path) -> str:
    """Best-effort model label from small, existing iPod metadata files."""
    candidates = (
        root / "iPod_Control" / "Device" / "SysInfoExtended",
        root / "iPod_Control" / "Device" / "SysInfo",
    )
    for path in candidates:
        try:
            with path.open('rb') as handle:
                raw = handle.read(1024 * 1024 + 1)
        except OSError:
            continue
        if len(raw) > 1024 * 1024:
            continue
        try:
            value = plistlib.loads(raw)
            if isinstance(value, dict):
                for key in ("ModelNumStr", "ModelNumber", "ProductType"):
                    if value.get(key):
                        return str(value[key])
        except Exception:
            pass
        try:
            fields: dict[str, str] = {}
            for line in raw.decode("utf-8", "replace").splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() in {
                        "ModelNumStr", "ModelNumber", "ProductType"}:
                    fields.setdefault(key.strip(), value.strip())
            for key in ("ModelNumStr", "ModelNumber", "ProductType"):
                if fields.get(key):
                    return fields[key]
        except Exception:
            pass
    return ""


def _stock_database_format(root: Path, *, firewire_guid: str = '') -> StockWriteFormat:
    """Bounded format probe; no model lookup or catalog/media enumeration."""
    itunes = root / "iPod_Control" / "iTunes"
    cdb = itunes / "iTunesCDB"
    try:
        if cdb.is_file() and cdb.stat().st_size:
            return StockWriteFormat(reason='Compressed iPod databases are not supported')
    except OSError:
        return StockWriteFormat(reason='The connected iPod database could not be read')
    if (itunes / 'Library.itdb').exists() or (itunes / 'iTunes Library.itlp').exists():
        return StockWriteFormat(reason='SQLite iPod databases are not supported')
    database = itunes / "iTunesDB"
    try:
        with database.open("rb") as handle:
            header = handle.read(0xA4)
            size = os.fstat(handle.fileno()).st_size
    except OSError:
        return StockWriteFormat(reason='The connected iPod database could not be read')
    result = inspect_stock_write_format(header, header_only=True, firewire_guid=firewire_guid)
    if result.writable and struct.unpack_from('<I', header, 8)[0] != size:
        return StockWriteFormat(reason='The connected iTunesDB is truncated or has unsupported trailing data')
    return result


def _stock_library_persistent_id(root: Path) -> int:
    """Bounded stable identity field; unlike DatabaseID, writers preserve it."""
    database = root / "iPod_Control" / "iTunes" / "iTunesDB"
    try:
        with database.open("rb") as handle:
            header = handle.read(0x50)
    except OSError:
        return 0
    if len(header) < 0x50 or header[:4] != b"mhbd":
        return 0
    return int(struct.unpack_from("<Q", header, 0x48)[0])


def inspect_device(root: str | Path, filesystem: str = "", *, firewire_guid: str = '') -> DeviceProfile:
    """Classify one mounted volume using read-only, bounded probes."""
    base = Path(root)
    fs = str(filesystem or "").lower()
    has_rockbox = (base / ".rockbox").is_dir()
    ipod_control = base / "iPod_Control"
    # A partial Apple layout must never become a CDJ target. Rockbox-only
    # devices retain their filesystem route until an iTunes library appears.
    has_control = ipod_control.is_dir()
    has_itunes = has_control and (ipod_control / 'iTunes').is_dir()
    has_stock = has_itunes or (has_control and not has_rockbox)
    if has_rockbox and has_stock:
        kind, label = "dual_boot", "iTunes/Rockbox"
    elif has_rockbox:
        kind, label = "rockbox", "Rockbox"
    elif has_stock:
        kind, label = "stock_ipod", "iTunes"
    else:
        kind, label = "generic_usb", "USB"
    fat = fs in FAT_FILESYSTEMS
    model = _read_model(base) if has_stock else ""
    stock_format = _stock_database_format(base, firewire_guid=firewire_guid) if has_itunes else None
    # Routing is derived from the mounted on-disk layout, not from a guessed
    # last-booted firmware. Dual boot uses the separately guarded composite
    # planner; this flag only describes whether the stock half is compatible.
    stock_write = bool(stock_format and stock_format.writable
                       and stock_filesystem_supported(fs, dual_boot=has_rockbox))
    return DeviceProfile(
        kind=kind,
        label=label,
        filesystem=fs,
        has_rockbox=has_rockbox,
        has_stock_ipod=has_stock,
        rockbox_export=fat and has_rockbox,
        stock_preview=has_stock,
        stock_write=stock_write,
        model=model,
        library_persistent_id=(
            _stock_library_persistent_id(base) if has_stock else 0),
        stock_format=stock_format,
    )


def plan_stock_ipod_export(
        profile: DeviceProfile, audio_paths=()) -> dict:
    """Return an honest no-write compatibility preview for a stock iPod."""
    suffixes: dict[str, int] = {}
    missing = 0
    for value in audio_paths:
        path = Path(value)
        if not path.is_file():
            missing += 1
            continue
        suffix = path.suffix.lower() or "(none)"
        suffixes[suffix] = suffixes.get(suffix, 0) + 1
    blockers = []
    if not profile.has_stock_ipod:
        blockers.append("No stock iPod_Control database was detected.")
    if missing:
        blockers.append(f"{missing} source track(s) are missing.")
    unsupported = sum(
        count for suffix, count in suffixes.items()
        if suffix not in {".mp3", ".wav"})
    if unsupported:
        blockers.append(
            f"{unsupported} track(s) are outside the initial MP3/WAV boundary.")
    if not profile.stock_write:
        blockers.append(
            profile.stock_format.reason if profile.stock_format and profile.stock_format.reason
            else "This iPod database format is not supported.")
    return {
        "device_kind": profile.kind,
        "model": profile.model,
        "track_count": sum(suffixes.values()),
        "missing_count": missing,
        "formats": dict(sorted(suffixes.items())),
        "writable": not blockers,
        "blockers": blockers,
    }
