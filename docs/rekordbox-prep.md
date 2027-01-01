# Rekordbox library and prep editing

SoundBox persists supported edits to the selected shared rekordbox database.
The supported application family is strictly parsed rekordbox 6.x. Unknown
versions, mixed majors, 7.x, unsupported schemas and unsupported row states remain
guarded. A version-family match does not replace source or protocol validation.

## Browser rows

Collection, Artists, the sidebar and device lists scroll in 24-point rows.
Resizing leaves any unused space below the last complete row. The header,
footer and device actions stay in place.

## Artist profile artwork

**Set cover art to artist profile** uses the picture shown in **Artist pictures**
for the same displayed artist. If no saved profile picture is available, SoundBox
tries the online profile lookup. Only the selected track receives the manual cover.

## Missing recordings

An orange ! before a title in Collection, playlists or Artists opens **Relocate
Missing File**. You can also right-click the missing track. In Collection and
playlists, **Relocate Missing File** appears directly below **Analyze Track**.
The marker is a decoration. It never enters the title, editor,
search index or export. Background file checks do not open audio for playback.

**Find Automatically** searches nearby folders and Spotlight. A single native
candidate with matching source title, media format, duration and sample rate
reconnects without another prompt when its available artist and version hints
agree. Missing artist tags, accent and punctuation differences, and tag edits
that change file size alone do not prevent a match. For conflicting artists,
different mixes, multiple candidates or an uncertain match, review the file
name, folder and modification date. **Choose File** opens the macOS picker for
a renamed recording. Select **Relocate** to use the reviewed file.

The header shows the missing song’s saved artwork. One player previews the
selected file. Switching rows during playback starts the new preview. Switching
while paused stays silent. **Show location** starts collapsed and stays open
across row changes until hidden or the dialog closes. Space for the path is
reserved so the window and buttons stay put. Long paths end in an ellipsis on
the second line. Hover to see the full path. The track ID, cues and
playlists stay attached. The audio files stay in place.

Native repair needs the selected library’s locator permission and a closed
rekordbox. It rechecks the missing path, selected recording, format, duration,
known sample rate and row ownership through the locator journal and readback.
Shared import bindings and redirected native paths require repair in rekordbox.
Unregistered local imports retain their saved audio digest and local save checks.

## Everyday metadata

The editable everyday fields are Title, Artist, Album, Genre, Year, Comments,
Rating, Label, Color and Key. Factual file properties remain read-only. Track Info
keeps its complete existing presentation, including native states that are not
browser columns. Complete artwork and the full form precede the first frame.

Supported input first enters a bounded, source/song/Restore-bound RAM FIFO with
immediate pending cells. Ordinary writer activity does not refuse a new edit.
Each accepted gesture retains its own values and order across track changes;
Key/Color retain native IDs separately from captions. The free canonical lane
prepares and persists the existing complete Save before native dispatch. RAM
pending feedback is not a durable acknowledgement. Local metadata uses sparse
canonical leaves without native requests.

Whole Save validates every selected field before publishing native intent. It binds
exact native ID/UUID/raw path, typed raw predecessors, catalog/related identities,
overlay tokens and source/repository ownership. Missing raw facts are unavailable,
not SQL NULL or an empty string.

Year admits native integers 0–9999; Rating 0–5. Desired Comments are bounded to 255
Unicode characters, including newline/empty, while existing raw values retain the
reader's 4096-character bound and NULL identity. Color and Key use exact native catalog IDs;
zero is a supported clear sentinel, not a display-name alias.

Ordinary related changes preserve shared Artist/Album/Genre/Label records and
apply only their qualified creation/retirement rules. Title/Artist keep their
established broader protocol. Ordered Artist/Album composition preserves typed
NULL intent and only its proved causal normalization. Existing request, authority,
journal and receipt versions retain their meanings.

Manual origins, reset semantics, title shields, aliases and newer equal-text
edits survive queueing and ACK. Cleanup and Keep original are source-bound choices;
metadata cleanup never rewrites audio tags or original audio bytes.

## Permission and source ownership

Settings → Connections lists saved metadata-field edit permissions for revocation.
It is not a global Read Only / Read and Write selector. An empty list means there
are no prepared field grants to revoke, not that every editing path is disabled.
Cue, grid and playlist permissions retain their separate existing boundaries.

Selecting or browsing a library prepares support but issues no permission. The
default worker may bind a missing qualified domain only for an existing durable
user operation. It observes the actual source/version/schema and physical owner,
then publishes source-scoped slots under shared locks and fresh canonical proof.

Existing narrower, revoked and incomplete grants are not expanded or re-enabled.
Scoped grants keep actual selected-value verification on later operations. Original
valid legacy grants and explicit supplied factories retain their own routes.
Frozen experimental pilots keep their exact reference-version pin.

All source writers share a FIFO, physical source exclusion and recovery root.
Each domain retains its own SQL allowlist, native counters/clocks, full-row CAS
and identity checks. Native apps must be closed. Unknown journals, changed source
files and mismatched recovery remain intact and block affected work.

## My Tags and organization

Assignment adds create independent native identities. Local unsynced links
hard-delete; supported synced links tombstone while preserving their history and
sync metadata. Each changed association advances the local counter; no-ops do not.

Tag definition create/delete/rename/order are separate capabilities. Creation
composes constructor and naming windows. Rename preserves category/identity and
assignments. Order composes bounded adjacent leaf swaps within a category.
Unsupported synced siblings, association states and category changes remain
refused. A create/delete grant does not imply ordering or rename permission.

The tag deletion preview reports an incomplete count when an intelligent
playlist rule contains a document type or entity declaration.

Intelligent playlists use exact My Tag ANY/OR rules. Ordinary, smart, normalized
constructors, ordering, moves and deletion each retain their own bounds.
[Native playlist organization](native-playlist-order.md) describes them.

## Cues

New Hot/Memory cues are usable immediately in the captured deck context while
canonical admission and native saving continue. Pending feedback is distinct from
durable native success. Failed tails remain for Retry/reconciliation.

The DB-only cue protocol preserves analysis, audio and companion XML. It binds
raw cue/aggregate revisions and existing unknown fields; it does not normalize
existing comments, colors, loops, microseconds or MPEG metadata. Hot slots retain
fixed identity; Memory display sorts by position.

Creation uses exact integer milliseconds and native frame arithmetic. Each edit
advances CueUpdated and the global counter by the protocol's two steps; aggregate
identity/creation time survive and an empty aggregate remains present. Cue-only
permission does not require a grid-writing permission or readable DAT/EXT.

Quantize affects capture of a new cue against the current RAM grid. Existing cue
recall retains its exact saved position. Held keyboard cues keep their original
page/slot through page or modifier changes. [Keyboard](KEYBOARD.md) covers input.

## Beatgrid and manual BPM

Constant-grid controls provide bar start, shifts, double/halve BPM and manual BPM
within supported row/analysis states. Analysis Lock blocks edits. Preview uses the
loaded rows; native persistence still requires exact source metadata, bounds and
full byte-preserving transforms. Prepared grid commands share the ordered
cue/grid admission lane, including mixed nudges, first beat, tempo changes and
track revisits; a gesture does not synchronously drain an earlier save. Native
commands are recomputed and verified on their worker. For long grids the
preview worker freezes the edited rows and builds beat positions, jump times
and native upload buffers in one pass. Rapid edits still wait for earlier
intentions to save in order. Local grid/cue drafts and
their queue publish atomically through the same canonical worker.

A nudge moves existing beats by the requested amount. On a regular
constant-tempo grid, it also restores any earlier beats that fit between
0:00 and the first surviving beat. The count can begin on 2, 3 or 4.
An exact whole-millisecond opening interval takes precedence over later
drift. Without saved clipping history, inferred beats depend on the surviving
timestamps. Saved clipped beats retain their own timestamps and tempos.
Set bar start changes the numbering separately. Variable-tempo grids do
not gain extra rows. Opening a track leaves its saved grid alone.

When the last timestamp repeats, playback and edits use its first beat if
the extra rows continue the bar count at the same tempo and an earlier
anchor exists. Only a grid edit that changes the rows writes the compacted
grid. Conflicting repeats or duplicate times inside the grid block edits.

When a prepared nudge still targets the original revision, the worker
checks both the starting rows and the proposed result against the saved
intention before applying it. A mismatch preserves the pending edit.

Primary DAT/PQTZ edits preserve unrelated sections. EXT secondary-grid invalidation
has its own exact native form; other EXT/2EX/XML/audio stay intact. Nudges/downbeat
do not rewrite DB musical fields. BPM and manual BPM have separate bookkeeping;
manual saves also bind the primary contentFile hash/size/revision.

An MP3 whose constant grid runs at half the library BPM requires a separate
check. The primary file must match its catalog identity, hash and size.
The secondary grid must agree on the count and both anchors. After verification
the deck displays the grid tempo. Use Double or type the exact library BPM
to align the grid. Phase edits wait for this choice because they would clear
the secondary evidence. Opening the song leaves both sources unchanged.
Other metadata conflicts still block tempo writes.

PQTZ and SQL store integer hundredths of a BPM. Half retains the native
floor and original odd-beat timestamps. SoundBox saves each discarded bit
starting at the first odd hundredth. A matching Double takes one bit back,
so 143.97 → 71.98 → 35.99 reverses to 71.98 → 143.97. Ordinary Double
keeps its native midpoint and pickup rules.

For a constant grid with verified intervals, each Half also saves its parent
phase, tempo, timestamps and clipped opening beats. Up to 15 levels fit the
native tempo range. Each level uses a checksummed, fixed-width encoding of at
most 400,000 timestamps. The projected job, local draft and precision receipt
carry this history. A matching Double recovers the original integer times
and terminal count, including after cues and whole-grid nudges. A nudge and
its reverse can still expose a legitimate earlier pickup. Set bar start or
manual entry discards earlier subdivisions.

Preview, source planning and cold recovery check the saved intervals, tempo,
phase and translation. Halving the saved parent and applying the translation
must reproduce the entire current grid. A prepared inverse carries its own
evidence in the journal and fails closed on disagreement. The expected output
digest, write permissions, SQL bookkeeping and independent readback still
apply. Without matching history the normal tempo rules apply.

If repeated halving leaves a single short-lead anchor, Double requires the
separately authorized manual BPM path. Without an exact parent, subsequent
restorations rebuild from the anchor until the remainder is exhausted, keeping
the slowest rounded period from propagating across the track.

Left nudges retain clipped timestamps and each beat’s tempo in the projected
job or local draft. A matching right nudge restores only the rows crossing
zero, including across tempo transitions. Saved native shifts use the same
identity-bound receipt as tempo remainders. Reshaping or re-anchoring the grid
clears this prefix. Variable grids still do not extrapolate missing beats.

The pending job owns the projected remainder through shifts, bar changes
and cues. Changing BPM by hand resets it. After native grid readback and
before retiring the final grid operation, SoundBox atomically saves a local
precision receipt in `grid-tempo/`. Reopening requires the same database,
library, track ID, UUID, audio path and grid digest. Missing history never
licenses guessing an earlier tempo. The receipt grants no write permission.
The journaled Double value is zero for ordinary doubling or exactly twice
the current hundredths plus one for a restored odd hundredth.

A Double gesture with a multi-row constant grid's first timestamp beyond the qualified
short-lead transform uses manual BPM at the resolved target tempo.
A verified inverse can restore a previously removed leading beat. An explicit
late manual anchor keeps its timestamp and bar phase. The manual capability and
bookkeeping apply. The native Double lead-in guard is unchanged. Deferred
large-grid gestures resolve on the worker's actual preceding queue state, before
persisting the resolved operation. A captured UI eligibility reason grants no
source authority and never replaces the writer's fresh checks.

When an older version saved a prepared Double or manual BPM request with
`Unverified grid/audio end bounds`, reopening preserves it. Only this tempo-endpoint
refusal releases the shared lane, and only after a worker checks recovery and
matches the exact native predecessor and grid digest. This observation expires
on restart. Uncertain outcomes continue to reserve the lane. The next accepted
grid or cue gesture can resume that exact request before the new operation.
Setting the existing downbeat retries just that track. Current worker errors,
changed identities and Analysis Lock still block admission. The source writer
checks the prepared revision and intended rows before publication.

Refreshing the grid clears presentation snapshots. A cue or grid write checks
the exact saved request under the source lock. Only a retry of that request
can reuse its temporary database copy, after fresh checks of the grant, source
identity, counter, digest and sealed contents. Native readback verifies the
result before the queue advances. The worker retires that copy and the edit’s
recovery files only after it verifies the durable acknowledgement. Interrupted
or disputed edits retain their evidence. Tempo and pickup data needed to
restore the current grid remain available across restarts.

Double and manual BPM use the loaded frame duration for previews. Before a
queued tempo write, the worker compares the planned rows with the saved
intention. For disputed endpoints it reads bounded PCM WAVE headers and
checks the frame count against native waveform bounds. A native folder alias
must still name the selected canonical recording. Publication and recovery
recheck that identity and the header evidence.
At an exact whole-millisecond 150 Hz boundary, a verified WAVE file can
include one final sample frame starting on that boundary. A rounded-up
boundary or a larger discrepancy does not qualify.

Double adds a trailing half-beat only before the audio ends. Manual BPM can
include an exact end timestamp. After shifts across the end, tempo changes
use the audible part of a regular grid. Double retains a shifted terminal
anchor when the inserted midpoint still fits. After repeated halves, the
last interval can be shorter than the nominal period. Double uses the two
recorded timestamps when only the last beat crosses the end and the new
midpoint is inside the audio. For MP3 and AIFF, a shifted
tail beyond the waveform can be resolved if the audible input is unchanged
throughout the end interval and both extremes give identical output. WAVE
retains its PCM check for those tails. A nudge alone keeps all
nonnegative rows. Two known EXT layouts without a secondary grid keep
their bytes unchanged. Unknown layouts, redirects and unresolved endpoints
still block the write.

## Imports, analysis and media

Bare registration supports native file types 1/4/5/6/11/12 and never uses INSERT
permission to edit an existing song. Verified bindings retain logical IDs.
Initial native full analysis has separate stereo PCM16/24 WAV at 44.1/48 kHz and narrow
MPEG-1 stereo 44.1-kHz CBR/no-Info-Xing profiles. Gain, VBR and existing-analysis
replacement are outside those profiles.

Detection completion and accepted import ACK stage only their exact native jobs in
the same canonical save. First-use analysis permission never cascades into unrelated
saved results. Import and background scans leave original audio untouched.
[Historical conversions](cdj-media-compatibility.md#historical-transactions)
remain frozen. Preserve interrupted transactions and original backups. Explicit
reconnect retains its separate locator checks. Confirmed Collection/disk
Delete uses its separate reviewed plan and recoverable Trash transaction. The
native-only Collection-removal mode remains disabled by its production feature
flag; this does not disable the existing confirmed Collection/disk Graveyard path.

Graveyard shows its existing Delete confirmation immediately from the prepared
selection. Confirming hides the selected rows as pending and keeps “Deleting
tracks…” in the bottom-left status while work continues. Browsing and other
tracks' cue, grid, BPM and metadata edits remain available; shared database writes
take ordered turns. Earlier accepted edits on the selected tracks finish before
removal preparation. Failures appear inline. A committed deletion with an
unfinished acknowledgement retains its exact receipt for Retry without repeating
the source mutation or file removal.

## Completion and failure

Freeze all changed requests before the first whole-Save apply. Independent native
readback precedes canonical cursor/curation/receipt ACK and verified publication.
A source commit with failed ACK retains its receipt for exact replay.

Verification loss transiently retries or stops in RAM attention. It must not save
an old queue/error over another canonical writer's newer intention. Quit closes
admission and drains accepted source/ACK owners. Verified idle work, including
titles waiting behind a prepared grid, remains queued for restart. RAM admission failures retain their exact plan for
Retry; departure, Restore and Quit account for these pending gestures. Permission
revocation refuses while RAM metadata admission remains unfinished. No automatic
whole-library rollback is permitted.

[Runtime contracts](runtime-contracts.md) own detailed guards;
[developer map](developer-map.md) locates the implementation.
