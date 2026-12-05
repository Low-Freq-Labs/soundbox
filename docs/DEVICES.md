# Devices

SoundBox exposes destinations by role. A role is not ownership of the whole disk,
and detecting a mount grants no permission to rewrite it.

## Export routes

| Role | Data written | Command model |
| --- | --- | --- |
| Generic USB / iPod USB role | Native CDJ catalogs, selected media/analysis/artwork and CDJ settings | Explicit Export, selected Delete and Eject |
| Stock iPod | Supported native iTunesDB/signature/artwork and managed media | Firmware-specific Sync/Delete |
| Dual iTunes/Rockbox | Stock database plus Rockbox files/playlists | One coordinated transaction |
| Rockbox | Managed files, M3U playlists and SoundBox manifest | Filesystem Sync/Delete |

An iPod can also appear as an independent USB/CDJ destination. Its CDJ writes stay
inside the dedicated namespaces and share the physical device's busy/Eject guard.
Ordinary iPod exporters exclude those namespaces.

Generic USB has no automatic Sync, idle source comparison or background catalog
verification. Opening a device page may read that selected catalog; idle polling
only observes the necessary mount identity. Eject starts no final catalog scan.

## Lifecycle and source capture

`DeviceOperationCoordinator` serializes device IO through joined completion.
Captured volume identity, mount path, attachment epoch and filesystem capabilities
must still match before mutation. A remembered serial/model is a hint, never write
authority. Disconnect, mount replacement, source departure and cancellation retain
explicit ownership and recovery outcomes.

CDJ export drains the native source work needed for a fresh authoritative capture,
then rebinds selected playlists by ID/UUID. Saved source errors stop that wait.
It captures selected membership/order, current native cues/analysis, My Tags and
locked artwork without using a browser overlay as source truth.

Stock, dual and Rockbox exports capture a selected durable effective-metadata
checkpoint. They need not wait for an unrelated metadata backlog. Selected
registration, structural, grid and physical-media transitions still settle first.
The checkpoint retains exact source/repository/target fences through publication.

Every export rejects overlap with the full captured source library, audio and
analysis path set. Playback/export preserves originals; conversion and confirmed
Collection disposal are separate operations.

## CDJ USB

The CDJ backend writes only `PIONEER`, `Contents` and `.soundbox-cdj` under the
selected writable FAT32/exFAT mount. Configure creates missing setup after the
user chooses it; it never formats the disk. Not now leaves the device untouched.
Unsupported schemas or layouts remain readable only where supported.

Export is additive to the existing native library. It reconciles selected
playlists and retains unrelated native contents. Duplicate occurrences, selected
folder ancestry, external media ownership and exact analysis references survive.
Named replacement and recursive deletion use their own explicit confirmation.

Transactions retain an affected-file journal on the USB and a matching compact
Mac receipt. The manifest publishes last. Recovery restores only owned affected
objects or preserves ambiguity; it cannot roll back over a later coherent native
export. Unknown journals and changed baselines stop writes.

USB tabs expose Overview, Playlists, Category, Sort, Column, Color and My Settings.
Preference changes use a durable queue; failed drafts remain for Retry/Discard.
Eject drains accepted settings saves. Track activation reads device audio and
analysis rather than substituting the desktop source.

See [CDJ export](cdj-usb-export.md) for formats and transaction limits.

## Stock iPod

Writes require a supported observed model/database/signature profile on a writable
FAT32 mount. Unknown devices, unsupported database histories and invalid hardware
identity fail closed. Support is capability-based, not inferred from a folder name
or an unrelated serial record.

The stock route validates MP3 or stereo PCM16/44.1-kHz WAV and native database
fields before publication. Media conversion for a destination produces separate
outputs; it does not rewrite the desktop original. Existing device-owned playback
history and unknown native fields remain intact.

Managed media/artwork is staged and checked before `iTunesDB` publishes. Native
artwork links, bounded format records and opaque bytes belong to that device;
SoundBox does not clone another device's identity or artwork metadata.

Delete touches only the reviewed managed selection and proven unused owned
assets. Files referenced by retained entries remain. No whole-device/media-tree
backup, orphan sweep or general purge is part of ordinary Sync/Delete.

## Rockbox and dual boot

Rockbox uses a managed filesystem/M3U catalog. Existing manifest/source bindings
must prove which current entries are managed; a missing mapping asks for explicit
selection instead of inferring deletion. Composite ownership cannot be handled by
the standalone Rockbox route.

Dual boot uses one composite plan and transaction. Rockbox files, the inner stock
commit, playlists and the composite manifest publish in coordinated order. A later
failure retains the inner rollback material until the outer transaction finishes.
Two independent exporters must not race over the same device.

## Recovery and status

Status separates comparison, planning, execution, publication and cleanup. An
empty or stale cache cannot announce authoritative device success. Unchanged Sync
can reuse proven current metadata without touching retained media payloads.

Retain only minimal in-flight recovery and compact outcomes. Once a transaction
is verified complete, retire its copied catalog/art/media rollback payloads.
Unknown or interrupted evidence remains protected. User backups and original
music are never disposable diagnostics.

Software fixtures and signed build checks do not establish physical USB durability
or firmware behavior. [Runtime contracts](runtime-contracts.md) govern permission
and recovery; [test-release-gate](test-release-gate.md) describes offline checks.
