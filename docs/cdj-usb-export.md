# CDJ USB export

Generic USB and the USB surface of an iPod provide explicit CDJ export. They never
perform automatic sync, idle catalog comparisons or background verification.
Stock iPod and Rockbox use their separate routes in [DEVICES](DEVICES.md).

## Target and source boundaries

The writer supports recognized writable FAT32/exFAT targets and the native classic
`export.pdb` and Plus `exportLibrary.db` catalogs. Plus uses the supported schema
version 1000. Classic pages/indexes and both catalogs are validated from private
copies. Stable DB/WAL capture is separate from live SQL; unknown layouts and active
or unreconciled companions refuse writes. Device ownership is shared with every
other operation on the physical mount, including an iPod's separate USB role.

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
targets run serially with fresh source and mount checks for each. Cancel clears
the remaining targets. New exports need no second prepared-plan confirmation;
replacement of named existing playlists keeps its overwrite confirmation.

Export is additive. Only selected playlists are reconciled; unrelated native
playlists, collection-only songs and differences between classic and Plus remain.
A selected replacement removes its old memberships, but shared assets survive
while either catalog references them. There is no whole-drive orphan sweep.
Unchanged explicit exports can finish without rewriting data.

Delete reviews exact native leaves and IDs. A folder checkbox explicitly captures
subtree deletion, including empty folders; checking every leaf does not authorize
its parent. Delete preserves shared, unselected and unowned contents and rechecks
both catalogs and the manifest before applying the confirmed operation.

## Planning, publication and recovery

The renderer receives only a local workspace and copied catalogs, never live source
or USB paths. New audio is captured into exact local placements; compatible source
audio remains unchanged. Required changed-set staging and peak transaction space
are checked before publication. Normal retained inventory does not walk or hash
all existing media, analysis and artwork and is not an integrity certificate.

Track IDs and playlist/folder IDs must be unambiguous within each catalog. Path
reservation compares conservative FAT/Unicode identities across both catalogs.
Known placement reuse requires its observed owner; a rejected reuse never grants
permission to overwrite an unowned path. Raw retained strings stay unchanged.
Fresh no-follow component checks reject links, ambiguous spellings and mount
changes. These checks do not establish exclusion from an independent concurrent
writer: publication and recovery still have concurrent foreign-arrival gaps.
An unsupported exclusive-rename mechanism must not fall back to replacing a
foreign object. Software checks do not establish complete race safety.

A local receipt and USB journal bind affected baselines and candidates. New
payloads use streaming checksums; small metadata and affected originals remain
available for the in-flight transaction. Catalogs precede the manifest commit.
There is no second full audio readback. Interruption preserves resumable work and
restores only transaction-owned affected objects. Unknown or mismatched journals
preserve evidence. A later coherent native export supersedes an older interrupted
catalog generation; recovery must not roll it back over the newer native library.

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

My Settings edits 44 player/mixer fields. Global settings seed once from a
recognized USB. Save to Global promotes a saved USB profile; Load Global
intentionally copies logical global values to that target. New configured targets
receive the global profile. Global edits do not rewrite connected USBs; unknown
bytes remain device-local. Playlist exports preserve player/mixer files exactly.
rekordbox desktop global Quantize is never read or changed.

Selected USB songs load their own audio and analysis, without substituting Mac
media or desktop cue overlays. USB Track Info is read-only. Its selected native
cover is captured through pinned no-follow descriptors, bounded at 8 MiB and
decoded off-thread before the first visible frame. It never substitutes the Mac
artwork cache. Hierarchy, selection, scroll and settings drafts survive navigation.

Progress separates checking, copying, library writing and finalization. Copying
uses actual bytes and unique completed songs; other phases avoid guessed totals.
Completion requires the joined successful result. A successful write invalidates
visible song rows without starting a final device scan; a deliberate visit reads
current metadata. Failed, cancelled and unchanged actions retain the previous view.

## Reformat and Eject

Generic USB exposes Export, Delete playlists, Reformat USB and Eject. iPod USB
omits Reformat. Formatting binds the exact target role, mount session, volume UUID,
external physical disk and affected partitions; it rechecks source separation and
shows real capacity plus FAT32/exFAT choice before destructive confirmation.
It reserves all mounted partitions on that disk and verifies the resulting map,
filesystem and identity. Stock, dual, Rockbox, iPod USB and HFS+ are outside this
format surface. Cancellation before erase is honored; an already-running macOS
erase remains owned and reaped. Other device work retains its own lane.

Eject drains accepted saves and submits normal macOS eject, without catalog reads,
integrity checks or another scan. An active worker keeps ownership until finish.
An OS refusal is reported without force-unmount. See
[runtime contracts](runtime-contracts.md), [media compatibility](cdj-media-compatibility.md)
and [validation](test-release-gate.md). Software, package and offline reference
checks remain separate from physical player acceptance.
