# Devices

SoundBox exposes destinations by role. A role is not ownership of the whole disk,
and detecting a mount grants no permission to rewrite it.

## Export routes

| Role | Data written | Command model |
| --- | --- | --- |
| Generic USB | Native CDJ catalogs, selected media/analysis/artwork and CDJ settings | Explicit Export, selected Delete and Eject |
| Stock iPod | Supported native iTunesDB/signature/artwork and managed media | Firmware-specific Sync/Delete |
| Dual-boot iPod (iTunes/Rockbox) | Stock database plus Rockbox files/playlists | One coordinated transaction |
| Rockbox | Managed files, M3U playlists and SoundBox manifest | Filesystem Sync/Delete |

Each device appears once in the sidebar and export chooser. Use a separate
generic USB drive for CDJ export. SoundBox leaves existing CDJ files on an iPod
alone. Up to five physical devices can export in parallel.

The mounted layout determines the route. A `.rockbox` directory selects Rockbox
or, with `iPod_Control/iTunes`, the coordinated dual-boot route. Even an incomplete
`iPod_Control` directory blocks CDJ export. Generic FAT32 and exFAT drives use
the CDJ route. Setup and publication also reject hidden `.PIONEER` layouts.
Firmware support and write permissions are checked separately.

Generic USB has no automatic Sync, idle source comparison or background catalog
verification. Connection reads the first USB browser snapshot on a worker before
the sidebar publishes the USB target. Opening a page may refresh that snapshot.
A CDJ writer reads the saved catalog before releasing its target. Its joined
callback refreshes the matching open playlist tree without changing tabs.
Idle polls reuse the prepared catalog. Only a matching active export can show
export progress. Reformat is available only on eligible generic USB drives.
A new CDJ song whose path contains unlisted audio or analysis gets a
different audio filename and matching analysis location before rendering. This
checks candidate paths only. Existing catalog bindings and interrupted copies
retain their ownership and byte checks.

Eject starts no final catalog scan. If the mount disappears first, device access
ends immediately. The sidebar row stays disabled until the eject result updates
the footer and removes the row. Success requires a normal command exit and a
fresh mount table confirming absence. A replacement stays untouched.

## Lifecycle and source capture

`DeviceOperationCoordinator` serializes conflicting work on each physical disk
until the worker joins. Each attached target owns its export session, progress,
cancellation and result. Stock and Rockbox remain one transaction on a dual-boot
iPod. Different physical devices can copy concurrently.

Discovery and status workers claim idle targets before probing and skip active
devices. Healthy targets refresh independently of blocked ones. Cached kernel
attachment changes revoke disconnected or replaced owners without opening
their filesystems.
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
Dual exports record native catalog metadata alongside the Rockbox title and artist
signature. Older records retain their original comparison until the next export
or Sync records the additional fields. A saved numbered iPod name matches only
the same playlist key and its unchanged source name.

Every export rejects overlap with the full captured source library, audio and
analysis path set. Playback and export preserve originals. Legacy conversion
recovery and confirmed Collection disposal are separate operations.

## CDJ USB

The CDJ backend writes only `PIONEER`, `Contents` and `.soundbox-cdj` under the
selected writable FAT32/exFAT mount. Configure creates missing setup after the
user chooses it; it never formats the disk. Not now leaves the device untouched.
Unsupported schemas or layouts remain readable only where supported.

Export is additive to the existing native library. It reconciles selected
playlists and retains unrelated native contents. Duplicate occurrences, selected
folder ancestry, external media ownership and exact analysis references survive.
Same-name replacement matches the same resolved destination folder; ambiguous
matches refuse. Exact source bindings retain precedence. Replacement prunes removed
members from the collection only when no surviving playlist uses them. Physical
cleanup separately requires exact ownership and no retained references. Foreign
named replacement and recursive deletion retain their explicit confirmation.

Transactions retain an affected-file journal on the USB and a matching compact
Mac receipt. The manifest publishes last. Recovery restores only owned affected
objects or preserves ambiguity; it cannot roll back over a later coherent native
export. Unknown journals and changed baselines stop writes.

USB tabs expose Overview, Playlists, Category, Sort, Column, Color and My Settings.
Opening the USB browser starts preparing My Settings in short GUI turns.
An immediate tab switch finishes the form before revealing it. The USB playlist
tree uses click, Command-click and Shift-click to select rows. Click the arrow
to expand a folder or playlist. Drag the six-dot grip to reorder siblings.
USB moves save automatically. Delete reviews the selected playlists and
folders. Selection changes do not scan expanded song rows.
Overview readback reuses fields while the attachment, available controls and
offered choices match. Refreshing values preserves drafts without activating
controls. Remounts, changed choices and explicit resets rebuild the fields.
Preference changes use a durable queue; failed drafts remain for Retry/Discard.
Eject drains accepted settings saves. Track activation reads device audio and
analysis rather than substituting the desktop source.

See [CDJ export](cdj-usb-export.md) for formats and transaction limits.

## Stock iPod

Stock iPods support writable FAT32 and confirmed HFS+ volumes, including
Journaled HFS+. A generic HFS driver name alone cannot establish HFS+.
Dual boot and Rockbox still require FAT32. Generic USB rules are unchanged.
Existing music libraries must pass the database format and signing checks.
A remembered model or directory name cannot grant write access.

The Device page shows the name and original hardware generation above the
current volume capacity, used and free space, and filesystem. The sidebar,
USB Overview and iPod Device show whole GB for capacity. Used and Free keep
one decimal place. The sidebar labels stock and dual-boot devices as iPod.
For these players the sidebar and Device page round up
to a common drive size only within 2% of that size. System estimates the gap
between this nominal size and the formatted volume. Used includes all files
on the volume. The heading combines Used and System. Hover for measured bytes.
Free space and export checks always use the actual volume. A modified iPod
can have more storage than its original model. Device and Library show hardware details
and committed counts. Supported audio lists SoundBox export formats for iTunes
and, on dual-boot players, Rockbox. Rockbox plays the shared tracks too.

### Automatic setup for a dual-boot Classic

Connect the writable FAT32 iPod to SoundBox once in Apple USB mode. Leave
Rockbox installed. SoundBox saves the Apple hardware identity and, when the
native music layout is empty and verified, creates and reads back a signed
empty iTunesDB. No confirmation, Apple Music sync or playlist export is needed.
Subsequent connections through Rockbox can use the saved ID after verifying
the current catalog signature.

Setup preserves Apple preferences, Rockbox settings and existing catalogs.
It stops if it finds unindexed Apple music, artwork, playback history,
conflicting identity, unexpected library files or prior recovery evidence.
The first playlist export establishes the shared playlist manifest. Artwork
is created with the first cover.

### First export to an empty stock-only Classic

Connect in Apple USB mode, select playlists and choose **Export**. SoundBox
prepares a proposed library in memory. The Device page shows **Ready for first
export**. It creates no music or artwork database during discovery. Eligibility
requires a writable, identified Classic, a matching USB signing ID and volume,
empty music folders and no alternate catalog, artwork, history or recovery
evidence. If the database is missing and the layout cannot be verified, the
Device page keeps Eject available. Polling checks for a catalog without
repeatedly attempting a full dashboard load.

The first export requires a supported song. It checks the attachment and layout
again, journals the operation and exclusively publishes a signed empty iTunesDB
as the rollback point. It then writes selected media and available cover art,
publishes the populated music database and verifies the result. If a transfer
fails after initialization, a verified empty library can remain for retry.
Unexpected files are preserved. First export does not format the volume or
replace the Apple control files.

### Hardware identity

Connection inspection in Apple USB mode saves a small, portable
`.soundbox/ipod-identity.txt` from observed Classic/Video hardware. This is plain
text containing the directly observed Apple USB ID, its provenance and available
device details; an existing music database or playlist export is not required.
The existing serialized inspection owns enrollment: current mount and source
guards, supported writable filesystem, the actual Apple hardware observation and descriptor readback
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

### Shared recordings and cover art

When distinct visible rekordbox UUIDs share a resolved file URI, Collection
and export use one picture even if one path passes through a folder symlink.
Manual artwork wins, then a cover beats an avatar, then the newest saved image
wins with a stable ID tie-break. Blocks and exclusions keep choices separate.
Each record retains its original image, cues and native path. A change to either
picture invalidates outstanding export selections for both records.

Shared-file aliases compare exported musical values and captured image contents.
Identical pictures stored under different IDs can share one native audio record.
Image epochs and prepared digests stay bound through planning. Conflicting
musical values or incompatible images still stop publication.

### Stock media and artwork publication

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

During a stock or dual-boot export, the Playlists tab shows every playlist
in selected folders and any playlists added separately. New rows show the requested count
and **Exporting**. These rows have no playback or deletion authority. Dragging
stages the iPod order. Click Save to queue that arrangement for the end of
the export. Later additions append to it. Further moves require another Save.
Switching views preserves the arrangement. Cancellation, disconnection
or failure discards the preview and leaves the verified device view authoritative.

After successful readback, SoundBox checks the device identity, catalog and
exact playlist membership before saving the queued order locally. On stock
iPods it reorders playlists by native ID. On dual-boot iPods it updates the
Apple and Rockbox orders together. Changed content requires review or Sync.
No second media transfer starts automatically from the queued order.

Click an iPod playlist to highlight it. Use the disclosure arrow to show or
hide songs. Command-click toggles individual playlists and Shift-click selects
a range of playlists, skipping expanded songs. Drag a selected playlist by
its six-dot grip to move the selected group in the same relative order.
Outside an export, Save applies staged moves. Moving back to the original order
disables Save. Delete acts on selected eligible playlists.
Save durably records the exact device/source-bound order before planning. A failed
attempt retains the visible arrangement for retry, and Needs Sync survives restart
and reconnect. Repeated moves and fixed positions do not change the final order
contract. Retained destination projections survive order-only recapture; required
pending export changes can continue through guarded Sync in the saved sequence.
Only matching native/composite readback retires the order intention. Save remains
disabled while its device operation or durable acknowledgement owns the order.
A newer saved arrangement survives an older writer; an intervening capture refresh
cannot acknowledge it before that writer's joined final readback.
Unrelated refreshed device facts preserve the draft, selection and expanded rows.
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

Explicit Cancel stops new song admission and finalizes fully verified/reusable
requested songs in authored occurrence order. A replacement publishes this usable
new subset; an affected playlist with no usable requested songs retains its prior
version. With no usable requested songs, the existing catalogs and unrelated
playlist signatures remain unchanged; retained songs outside the request do not
count as usable new work. Unstarted requests do not erase existing playlists. Stock and dual
results retain the full source intention, Needs Sync and a versioned recovery
receipt across reconnect and restart. Only a matching stock, dual or Rockbox
profile can resume or supersede its pending export. Changing the firmware layout
on the same volume leaves the original request saved until that profile returns.
If an iPod disconnects during a write, the old attachment retains ownership
until its workers join. It then releases the request without acknowledging
the unfinished export, so the reconnected device can retry Sync.
CDJ uses Export again. Source playlists remain complete. Incomplete files never enter a catalog. Errors, disconnect, stale source
or shutdown retain their own rollback/recovery behavior. Partial cancellation
reports saved/intended songs after readback and refresh, never Export Completed.

On FAT volumes, cleanup preserves a validated AppleDouble companion beside a
sealed partial receipt, including after acknowledgement. A stray or malformed
companion still blocks cleanup. If all playlists in a verified receipt have
been deleted, the writer preserves the receipt and any remaining rollback files
without acknowledging the unfinished export. Surviving intentions still require
completed payload cleanup before acknowledgement.

Dashboard committed counts retain their last readback. Separate pending rows use
existing worker verification events for new/updated songs and artwork activity;
they require no extra device scans or per-song journal writes. Device Info uses the exact presented
snapshot and locally prepared artwork without opening device/source files on the
Info gesture. Unknown duration is distinct from zero, and long Time cells retain
full HH:MM:SS with measured minimum widths.

Stock, dual, Rockbox and CDJ sessions accept additional playlists while exporting.
Folder leaves exported one by one and larger selections extend the same session,
without restarting target scans or preparing earlier media again. Native playlist
names use only each leaf name, without a source folder prefix; supported numbered
native/Rockbox ordering remains coordinated. CDJ retains selected folder structure.

Source work queued before capture can finish while an export waits for it.
Cue and grid edits remain interactive during device work. Native publication
of those edits waits while a CDJ planner reads the source, including a playlist
addition on another drive. Once the inputs are frozen, copying proceeds
independently. A later export picks up newer cues and beats. Cancelling an
addition after the earlier selection committed keeps that selection on disk.
An unadmitted addition cannot carry into a later unrelated request.
Reselecting a failed CDJ addition during the same export retries only the
selected failures. An unchanged repeat leaves the original USB manifest in
place for later additions. Once cancellation starts, SoundBox asks the user
to retry after the worker finishes. A disconnected drive's overwrite prompt
cannot authorize another request.

The footer shows the selected track count at 0% through initial confirmation.
Stock and dual-boot iPods use the first 10% for planning. The first completed
check shows at least 1%, and the first song starts at 11%. Copying and
verification advance the bar while the counter includes reused tracks.
The counter identifies the active track, so it can reach the total during the
last copy. The bar stays below 99% until the final transfer is verified, then
shows 99% during artwork, catalog publication and final readback. The footer
shows the artwork, library, playlist or cleanup phase when space permits.
Only successful readback and acknowledgement
show 100%.
For CDJ, matching the selection starts progress at 1% when no confirmation
is pending. Staging, rendering and destination checks account for the first
20%. The counter advances only on reuse or transfer. The remaining progress
tracks the songs and reserves 100% for successful completion.
Adding playlists to an active export increases the count immediately. Only
the percentage switches to a spinner while the added work is calculated.
The resolved count includes reused songs and counts overlapping media once.
The numerator identifies the current song during copying. An all-reused
selection waits for successful completion before showing the full count.
Each target has its own bar, stable Cancel button and space for errors after
Cancel. Five targets fit on one line. Narrow panels show Failed with a short
reason on hover. File paths and raw system diagnostics stay out of the footer
and its tooltips. A failed operation clears after 12 seconds or when a new
export starts, including an addition. Browsing does not restart the timer.
Cancel disappears at finalization. A short visual transition to 100% follows
verified success without delaying the worker. The completion message clears
automatically, and its timer cannot dismiss a newer export.
USB playlist deletions share this row. Their bars track file checks, publication
and cleanup. Each shows its stage and has an independent Cancel button until
finalization. The latest completion can appear alongside another device’s error.
A rejected addition reports its own error without stopping previously accepted
work or another target. Source capture and successor catalog publication retain
fresh source, mount, native baseline, journal, readback and ACK guards. Internal
catalog boundaries do not announce completion or reset the continuous session.

Cancellation waits for its active capture/delta worker and finalization to join.
During finalization the bar stays below 100% until readback and durable
acknowledgement succeed. Only then can the footer show Playlist Export Completed.
An addition accepted during acknowledgement extends that same session.
If acknowledgement fails, the iPod retains its full request. Sync can verify
an unchanged catalog without copying audio again. On generic USB, continue
through Export. An older completion cannot clear a newer request. An empty or
stale cache cannot establish success.

Retain only minimal in-flight recovery and compact outcomes. Once a transaction
is verified complete, retire its copied catalog/art/media rollback payloads.
Unknown or interrupted evidence remains protected. User backups and original
music are never disposable diagnostics.

Software fixtures and signed build checks do not establish physical USB durability
or firmware behavior. [Runtime contracts](runtime-contracts.md) govern permission
and recovery; [test-release-gate](test-release-gate.md) describes offline checks.
