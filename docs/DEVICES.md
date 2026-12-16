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

Connection inspection in Apple USB mode saves a small, portable
`.soundbox/ipod-identity.txt` from observed Classic/Video hardware. This is plain
text containing the directly observed Apple USB ID, its provenance and available
device details; an existing music database or playlist export is not required.
The existing serialized inspection owns enrollment: current mount and source
guards, FAT32/write access, the actual Apple hardware observation and descriptor readback
must agree. Missing parent directories are created. Recognized same-ID files gain
missing Apple-observed serial/model/firmware and model-catalog family/generation/
DAC facts, without requiring an export. Complete records are byte/inode no-ops;
unknown fields survive. Conflicting IDs/details, foreign files and unsupported
occupants are preserved. Enrichment uses pinned file/parent and byte/epoch CAS,
atomic complete-file replacement, durable readback and late owner checks. It
cannot replace the signing ID or mutate native catalogs. Enrollment does not inspect, replay or
modify unrelated export-recovery metadata. Startup library publication recaptures
and validates any changed source boundary without cancelling the hardware fact.
The exact active device worker/command, mount and lifecycle guards remain required.
Routine polling remains read-only. Successful exports can also enroll this file,
including an export whose media/catalogs were already up to date.

The file travels with a stock iPod when it becomes dual boot. In Rockbox mode its
ID is a candidate for header-level readiness; demanded inspection/planning must
verify it against the complete current Apple database before any export writes.
SysInfo and saved macOS IDs can supply candidates under the same signature check.
Rockbox USB serials, saved model labels and the portable file grant no physical
identity, source permissions or playback-history replacement authority. The
immutable identity fact is independent of media/catalog transaction rollback.
Saved display details require the portable ID to verify the exact captured native
catalog. Current observations win; identity conflicts suppress saved fallback.
Generation/DAC are derived from the known model rather than trusted saved labels.
Saved provenance remains visible and never becomes a fresh hardware observation
in the Mac cache or grants writer admission.

Shared-file song aliases compare exported musical values and captured artwork
contents. Identical pictures stored under different song IDs share one native
audio record; a cache filename alone is not a conflicting cover. Image epochs
and prepared image digests stay bound through planning. Genuine metadata/cover
differences retain their explicit refusal rather than silently collapse values.

The stock route validates MP3 or stereo PCM16/44.1-kHz WAV and native database
fields before publication. Media conversion for a destination produces separate
outputs; it does not rewrite the desktop original. Existing device-owned playback
history and unknown native fields remain intact.

Managed media/artwork is staged and checked before `iTunesDB` publishes. Native
artwork links, bounded format records and opaque bytes belong to that device;
SoundBox does not clone another device's identity or artwork metadata.

Artwork uses as many `F<format>_<number>.ithmb` files as needed. Each format rolls
to the next file before a new image would exceed 256 decimal MB; this bounds a
file, not the library's cover count. Classic's 1,251st distinct 320-pixel cover
therefore starts `F1060_2.ithmb`. Filenames and local offsets travel together in
native records, cache comparisons and readback, including externally segmented
layouts without a first file. Existing referenced pixels stay intact during
incremental export; unreferenced holes remain reusable.

New segments publish exclusively, receive descriptor readback and a durable
entity journal before catalog publication. Failure and composite rollback retire
only the exact new entities after both original catalogs are verified. Foreign
replacements remain untouched and require recovery. An interrupted process can
leave unfinished recovery evidence; a later successful retry does not authorize
deleting that evidence without the original ownership proof.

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

The iPod playlist page has Export, Save and Delete. Moving parents stages their
order; further moves remain local until Save, and moving back disables Save.
Save is enabled only for changed order; Delete requires checked playlists.
Unrelated refreshed device facts preserve the draft, checks and selected song.
Authoritative identity/order changes invalidate an older draft. The saved dual
order writes matching `1. Name` native titles and Rockbox catalogue filenames;
ordinals widen together beyond nine playlists to retain alphabetical ordering.
SoundBox displays the clean name from explicit manifest correspondence, never
by stripping arbitrary user-authored prefixes. Legacy clean/hyphen names migrate
through the same captured, journaled transaction. Saving order preserves native
track chunks, membership, opaque fields, Play Counts and Rockbox preferences;
pending media/metadata changes require Export first.
The optional comparison witness is renewed against the final preserved native
bytes, playlist IDs and names, then verified against actual committed readback.
It cannot retain the broader renderer's stale catalog digest after narrowing.

The stock database receives the supported subset; Rockbox playlists include that
shared media plus the Rockbox-only tracks. A track outside the stock profile does
not block this coordinated export. Files outside the validated Rockbox profile
and missing sources remain explicit omissions. Neither side changes originals.

Dual exports with shared Apple media select Rockbox's `title from tags` playlist
viewer setting so Apple's four-letter storage filenames remain internal. The
single-setting update retains unrelated preferences, comments and line endings;
pending `config.cfg.new` saves and `fixed.cfg` overrides are handled at their
effective next-boot location. The exact config
capture, minimal backup, readback and guarded rollback belong to the coordinated
transaction. A changed configuration requires a fresh plan. Explicit tag-based
display formats remain unchanged; stock-only and catalog-only operations do not
change Rockbox preferences. See the [Rockbox 4.0 setting definition](https://github.com/Rockbox/rockbox/blob/v4.0-final/apps/settings_list.c).

## Recovery and status

Stock and dual exports share one monotonic bar across the complete operation,
independent of USB boot mode. Planning iPod uses measured planning work in 0–15%.
Audio copies/rewrites show only `#/# original-name.ext` in 16–99%; source capture,
cloud waits and internal copy/verification labels never replace that filename.
Planning shows no filenames. Existing transfer/readback callbacks advance the bar
without extra audio reads or timer-invented progress; queued jobs retain their
remaining share through earlier catalog work. No-audio work uses Finalizing.
Each dual export capture refreshes the native/composite catalog before its durable
source checkpoint. A queued job therefore binds the generation just committed by
its predecessor, while the engine still checks the exact manifest before writes.
Refresh errors, cancellation and mount/source replacement stop that request;
failed callbacks cannot reuse an older view or retire a successor's queue.
The initial durable capture also reserves its device/selection for later drops.
Scan waits retain an exact callback/target binding and the dual action/selection;
an older scan retirement cannot consume a newer binding of the same callback.
Only that same device's ordinary export accepts queued additions. Drops onto a
second iPod or during an unrelated operation receive busy feedback without
changing the active batch or creating a queue with no completion owner.
Earlier completed jobs remain recorded when a later job stops. Adding jobs keeps
the active filename and bar and reserves their remaining work budget.
Failed or cancelled queued jobs still join the final dashboard and sidebar reads,
including failures during source capture, planning or precommit saving. The
original failure is reported after those reads, with any refresh failure retained;
earlier committed playlists remain saved. Failure never publishes 100% or Export
Completed. Cancellation waits for its active capture worker before final refresh.
Finalizing retains 99% until the final dashboard/sidebar reads succeed; only then
does 100% show Export Completed, followed by Ready after three seconds. Failures
and attention stay actionable, and an older completion cannot clear a successor.
An empty or stale cache cannot announce authoritative device success. Unchanged Sync
can reuse proven current metadata without touching retained media payloads.

Retain only minimal in-flight recovery and compact outcomes. Once a transaction
is verified complete, retire its copied catalog/art/media rollback payloads.
Unknown or interrupted evidence remains protected. User backups and original
music are never disposable diagnostics.

Software fixtures and signed build checks do not establish physical USB durability
or firmware behavior. [Runtime contracts](runtime-contracts.md) govern permission
and recovery; [test-release-gate](test-release-gate.md) describes offline checks.
