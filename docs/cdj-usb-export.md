# CDJ USB export

Only generic USB drives support CDJ export. They never
perform automatic sync, idle catalog comparisons or background verification.
Stock iPod and Rockbox use their separate routes in [DEVICES](DEVICES.md).

## Playlist order

Drag playlists or folders within their current parent in the USB Playlists tab.
The insertion line marks the new position. The tree moves immediately and saves
automatically after a brief pause. More moves during a save update the desired
order. The next save uses the last verified catalogs. Revisiting a pending USB
keeps the requested order visible. Quit waits for pending saves.

A complete sibling
order and matching catalog files are required. The renderer updates sequence
fields in Classic and Plus, then checks both trees. Track order, folder membership,
audio, analysis and artwork are preserved. A failed save
refreshes the selected USB and reports the error. A new attachment never
inherits an earlier attachment's pending moves.

## Target and source boundaries

The writer supports recognized writable FAT32/exFAT targets and the native classic
`export.pdb` and Plus `exportLibrary.db` catalogs. Plus uses the supported schema
version 1000. Classic pages/indexes and both catalogs are validated from private
copies. Stable DB/WAL capture is separate from live SQL; unknown layouts and active
or unreconciled companions refuse writes. Separate physical devices export in
parallel. Physical Eject
still requires all affected owners to join.

CDJ export owns the selected changes beneath `PIONEER`, `Contents` and
`.soundbox-cdj`; it does not claim exclusive ownership of the drive. Configure may
initialize the missing native namespace after consent. It does not format a drive.
Reformat is a separate destructive action with its own physical-device review and
confirmation. Source audio, source analysis and target paths must remain disjoint,
including aliases and native analysis locations.

Before writing, the source lane drains accepted native/registration/analysis/prep/
metadata work and rejects unresolved errors. Selected native playlists are rebound
by stable identity after that drain. The frozen input captures DB/WAL identity,
track IDs/UUIDs, metadata/counters, cues, playlist order, the global My Tag tree,
locked artwork and relevant overrides. Explicit membership queries capture the
selected source rather than borrowing stale browser membership. A changed source
or replaced mount refuses publication. Missing required native analysis is an
explicit failure; there is no silent omission or audio-transcoding fallback.

## Explicit selection

Export accepts selected playlists/folders or the loaded native track. A selected
nested folder begins at that folder and includes its descendants without adding
unselected ancestors. Track export adds the song to the collection without a
synthetic playlist. Authored duplicate occurrences and distinct native records
sharing a media file retain their separate identities.

A sole connected target is preselected; multiple targets start unchecked. Checked
CDJ targets use independent expandable sessions. Additional playlists are
acknowledged immediately and planned in the background against retained captures
and reservations. Initial review shows 0% and the selection count. Additions to
a running export immediately increase the displayed total while a spinner replaces
the percentage. The resolved count includes retained audio and counts shared
files once. Reused files do not need another copy.
Successor catalog publication checks the actual predecessor's readback and current
source/mount authority. Cancel affects only that target's session and additions.
New exports need no second prepared-plan confirmation;
replacement of named existing playlists keeps its overwrite confirmation.

Export is additive. Only selected playlists are reconciled; unrelated native
playlists, collection-only songs and differences between classic and Plus remain.
A same-name replacement matches within the resolved destination folder, retaining
exact known source bindings and refusing ambiguity. It replaces old memberships;
removed songs stay in the collection while any surviving playlist references them.
Shared assets survive while either catalog references them, and physical cleanup
requires exact ownership. There is no whole-drive orphan sweep.
Unchanged explicit exports can finish without rewriting data.

Delete reviews exact native leaves and IDs. Selecting a folder explicitly
includes its subtree, including empty folders. Selecting every leaf does not
authorize deletion of its parent. Delete preserves shared, unselected and unowned contents and rechecks
both catalogs and the manifest before applying the confirmed operation.
Each delete owns its CDJ target through confirmation, planning, publication
and readback. Another USB can export or delete independently. Writes sharing
a physical disk wait for the current writer. Switching devices after confirmation
keeps the original target bound and refreshes only its catalog.

## Planning, publication and recovery

The renderer receives only a local workspace and copied catalogs, never live source
or USB paths. New audio is captured into exact local placements; compatible source
audio remains unchanged. Required changed-set staging and peak transaction space
are checked before publication. Normal retained inventory does not walk or hash
all existing media, analysis and artwork and is not an integrity certificate.

Track IDs and playlist/folder IDs must be unambiguous within each catalog. Path
reservation compares conservative FAT/Unicode identities across both catalogs.
For new incremental placements, an existing artist or album directory can supply
its spelling only when both names identify the same unique on-volume directory.
This happens before rendering audio and analysis paths. File aliases remain guarded.
Known placement reuse requires its observed owner; a rejected reuse never grants
permission to overwrite an unowned path. When a native track’s size or information
counter no longer matches, SoundBox reserves a fresh audio path and analysis
directory if it lacks ownership of the old pair. Raw retained strings stay unchanged.
Fresh no-follow component checks reject links, ambiguous spellings and mount
changes. Use one writer at a time. Close rekordbox before updating the USB. SoundBox
checks for SQLite companions before changing the catalogs, again during Plus
publication and before recording the final decision. A detected conflict
stops the operation. No sequence of file checks excludes a simultaneous writer
inside a final filesystem call.

New files use exclusive rename where supported. On exFAT, SoundBox creates the
public file exclusively and writes through that descriptor. An interrupted
write can therefore be visible before the export is complete. Ordinary
cancellation can remove the incomplete file while its original descriptor
still proves ownership. If the connection fails or a file changes, preserve
the pending work. Never treat a partial catalog or matching filename as proof
of a completed export.

A local receipt and USB journal bind affected baselines and candidates. New
payloads use streaming checksums; small metadata and affected originals remain
available for the in-flight transaction. Affected originals move to temporary
slots on the same volume. Recovery checks file identities against local
publication records as well as checking bytes. An unrecorded or disputed file
blocks automatic repair. Catalogs precede the manifest commit.
There is no second full audio readback. Interruption preserves resumable work and
restores only transaction-owned affected objects. Unknown or mismatched journals
preserve evidence. If an earlier interrupted export has no file identities,
leave that USB unchanged and export the selected playlists to a clean destination.
Do not remove the pending journal or its local receipt. Plans exceeding the
8 MiB journal read limit stop before the first device write.
A later coherent native export supersedes an older interrupted
catalog generation; recovery must not roll it back over the newer native library.

Local metrics separate baseline and candidate reads, publication, catalog
readback, flushes and recovery. Approval, preflight and the last check before
moving an original can observe different generations. Each still checks
actual bytes. Read-only recovery preview uses its bounded catalog capture
once, and a subsequent repair independently checks the current files.

If the USB reports an I/O error while writing or flushing staged files,
moving an original or reading back a published catalog, SoundBox leaves
the journal and local receipt for fresh verification. Eject normally and
check the connection before reconnecting. Recovery checks the actual journal
decision and affected bytes before restoring originals or finishing cleanup.
Both explicit recovery and export retry keep verified new audio and analysis
from an interrupted export. Reuse requires matching local and USB receipts
and fresh verification of the files. On repeated rollback, only unchanged
assets approved by both the prior receipt and the interrupted plan can
carry forward after a fresh read through a pinned descriptor. Catalogs and player settings revert to
their prior state when rolling back an uncommitted generation.
A local candidate failure still runs normal recovery on a healthy target.

`CommittedCleanupPending` means output was committed but affected-object retirement
is unfinished. It is not a failed export to roll back. Completed retirement
reclaims affected recovery space; unfinished recovery survives shutdown. Device
workers remain owned through actual finish/join, and shutdown keeps Qt events alive
while draining them. Completed work retains compact receipts rather than whole
catalog/media backups.

## USB controls

Tabs are Overview, Playlists, Category, Sort, Column, Color and My Settings.
The native USB name is distinct from the macOS volume name. Category/Sort enable
and order their native lists while keeping mandatory entries. Column selects the
native default column; Color edits eight comment titles. Preference gestures use
the shared durable queue, retain failed drafts for Retry/Discard and prevent an
older ACK from overwriting a newer edit. Playlist sorting changes the view only.

A failed settings request holds later requests for the same USB in its library
generation until Retry. Restore can change that generation. For the same USB,
role and source, the queue uses admission order to identify the latest group
because generation numbers can repeat after restart. Retry never transfers
older edits into another generation. Only after verified USB readback does
the local acknowledgement also clear superseded fields in older failed
requests. Unrelated fields stay pending. Color comments and player settings
are independent fields, while each browse order is a single preference.
If another library's failed save blocks this USB, its waiting library sees
the reason in the existing settings error area without private error details.
Only the original library can retry that save.

My Settings edits 44 player/mixer fields. Global settings seed once from a
recognized USB. Save to Global promotes a saved USB profile; Load Global
intentionally copies logical global values to that target. New configured targets
receive the global profile. Global edits do not rewrite connected USBs; unknown
bytes remain device-local. Playlist exports preserve player/mixer files exactly.
rekordbox desktop global Quantize is never read or changed.

Selected USB songs load their own audio and analysis, without substituting Mac
media or desktop cue overlays. USB Track Info is read-only and opens from the
presented local snapshot during exports. Selected native cover preparation uses
pinned no-follow descriptors, bounded at 8 MiB, on an owned worker before opening.
The Info gesture performs no device reads or decoding; uncached artwork is
explicitly unavailable. It never substitutes the Mac artwork cache. Hierarchy,
selection, scroll and settings drafts survive navigation and deferred refresh.

Progress separates checking, copying, library writing and finalization. Copying
uses actual bytes and unique completed songs; other phases avoid guessed totals.
Completion requires the joined successful result and bounded destination-catalog
readback before manifest acknowledgement. Last-loaded songs/settings remain
visible with an accurate refresh status until a deliberate visit reads current
metadata; ordinary exports start no final catalog scan.

Explicit Cancel stops new songs and finalizes usable verified media and its
required analysis/artwork in both catalogs. Replacing a playlist publishes the
usable portion of the new requested membership. Zero usable songs preserve its
previous version; unrelated/unstarted playlists remain. A separate versioned
local receipt retains the full intention. Cancel reports saved/intended songs
after readback without 100% or success. Later Export continues; CDJ has no Sync.
When a partial generation directly succeeds a rollback, its acknowledged local
receipt binds the prior reuse proof to the exact published manifest. An immediate
retry can reclaim matching unpublished media after checking the bytes. Missing
evidence or an intervening generation leaves unclaimed files protected.
Disconnect, stale authority, ordinary failure and shutdown do not authorize a
partial generation. Publication/readback failures keep recoverable prior state.

## Reformat and Eject

Generic USB exposes Export, Delete playlists, Reformat USB and Eject.
Formatting binds the exact target role, mount session, volume UUID,
external physical disk and affected partitions; it rechecks source separation and
shows real capacity plus FAT32/exFAT choice before destructive confirmation.
It reserves all mounted partitions on that disk and verifies the resulting map,
filesystem and identity. Stock, dual, Rockbox and HFS+ are outside this
format surface. Cancellation before erase is honored; an already-running macOS
erase remains owned and reaped. Other device work retains its own lane.

Eject drains accepted saves and submits normal macOS eject, without catalog reads,
integrity checks or another scan. An active worker keeps ownership until finish.
An OS refusal is reported without force-unmount. See
[runtime contracts](runtime-contracts.md), [media compatibility](cdj-media-compatibility.md)
and [validation](test-release-gate.md). Software, package and offline reference
checks remain separate from physical player acceptance.
