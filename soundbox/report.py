"""Sync reporting. Pure data + printing; no filesystem access."""

from __future__ import annotations

from dataclasses import dataclass, field


def human(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} TB"


@dataclass
class PlaylistReport:
    name: str
    in_playlist: int = 0       # tracks rekordbox lists
    found: int = 0             # source files present on disk
    missing: int = 0           # source files absent
    copied: int = 0            # files actually copied this run
    already_present: int = 0   # files already on target, identical
    conflicts: int = 0         # target exists, different content (NOT overwritten)
    playlist_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class SyncReport:
    dry_run: bool
    playlists: list[PlaylistReport] = field(default_factory=list)
    bytes_to_copy: int = 0
    # Audio payloads copied from a verified derivative with embedded pictures
    # removed; canonical source files remain byte-identical.
    sanitized_media: int = 0
    # Folders actually written this run (copied-file dirs + playlist dirs). Lets the
    # AppleDouble scrub target only what we touched instead of the whole device.
    written_dirs: set = field(default_factory=set)
    # True when the run was cancelled mid-copy. Playlists still got honest partial
    # m3u8s, and the manifest flags incomplete ones so the next Sync finishes them.
    cancelled: bool = False
    # Exact original target, retained as pure data for deferred batch cleanup.
    # A later session must compare this identity before inspecting/mutating it.
    mount_identity: tuple[int, int] | None = None
    # Verified completed media custody, including stops which cannot publish a
    # playlist. Pure immutable facts; possession grants no later write authority.
    completed_media: tuple[tuple[str, int, str, str], ...] = ()
    publication_complete: bool = False
    device_write_interrupted: bool = False

    def interrupt_cleanup(self, error: OSError) -> None:
        self.interrupt_device(error, 'cleanup')

    def interrupt_device(self, error: OSError, stage: str) -> None:
        self.device_write_interrupted = True
        self.publication_complete = False
        if not self.playlists:
            name = 'Rockbox cleanup' if stage == 'cleanup' else f'Device {stage}'
            self.playlists.append(PlaylistReport(name=name))
        self.playlists[0].errors.append(
            f'Device {stage} failed: {error}. Eject normally and reconnect before retrying.')

    def print(self) -> None:
        mode = "DRY-RUN (nothing written)" if self.dry_run else "SYNC"
        print(f"\n===== Soundbox {mode} report =====")
        for pr in self.playlists:
            print(f"\nPlaylist name        : {pr.name}")
            print(f"Tracks in playlist   : {pr.in_playlist}")
            print(f"Tracks found         : {pr.found}")
            print(f"Tracks missing       : {pr.missing}")
            print(f"Tracks copied        : {pr.copied}")
            print(f"Tracks already present: {pr.already_present}")
            print(f"Conflicts (skipped)  : {pr.conflicts}")
            print(f"Playlist file written: {', '.join(pr.playlist_files) or '(none)'}")
            if pr.errors:
                print("Errors / skipped     :")
                for e in pr.errors:
                    print(f"  - {e}")
            else:
                print("Errors / skipped     : none")
        verb = "would be copied" if self.dry_run else "copied"
        print(f"\nTotal data {verb}: {human(self.bytes_to_copy)}")
        if self.sanitized_media:
            print(
                "Rockbox-safe audio copies: "
                f"{self.sanitized_media} (embedded artwork removed)")
