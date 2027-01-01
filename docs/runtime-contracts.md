# Runtime contracts

These rules describe the current implementation. They grant no permission to
operate a live application, source library or device. See the [installed baseline](HANDOFF.md)
for the package identity and verification scope.

## Ownership boundaries

- `soundbox/` is the Qt-free engine. Desktop controllers own presentation, user
  intentions and ordered publication; native code owns realtime audio/rendering.
- Prepare ordinary desktop services before interaction. Device pages and device
  backends initialize on demand. Selected-track preparation follows selection.
- Complete first frames, selected artwork, waveform/audio readiness, selection,
  scroll, inline drafts and durable saves are part of correctness.
- If background preparation replaces the selected waveform cache before upload,
  reopen it at most once. Require unchanged audio, matching waveform sections
  and the same playback data. A newly confirmed empty cue list is equivalent
  to the original empty list. Never repeat the grid or cue update. If the
  replacement fails verification, use Play to retry after preparation settles.
- Discover each user's paths and bind operations to the actual selected source.
  Provider admission controls personal integrations. Never ship user accounts,
  credentials, curation, photographs, device state or authority files.
- Playback, import and export preserve desktop originals byte-for-byte.
  Preserve unresolved conversion evidence without replay or cleanup.

## Canonical state

`state_repository` owns logical state; `state_io.StateArea` owns journaled file
publication. `library.json` may be a manifest referencing `.state-records/`.
Those records and the manifest are inseparable.

- Use `read_state` for logical reads and `portable_state` under the actual area
  lock for a complete standalone snapshot. Copying only a manifest loses data.
- Preserve exact physical bytes and referenced records for an in-flight migration
  or installation. A user-requested ZIP materializes complete logical state.
  Ordinary saves and successful restores do not create historical copies.
  A damaged library or a missing library with recovery evidence opens read-only.
  Restore requires explicit selection and confirmation in Settings. Never choose
  a historical snapshot by timestamp.
  Preserve existing backups and damaged state needed for recovery. Keep local
  cleanup tickets out of portable archives. Restore cannot change pending native
  requests, even when a snapshot contains an older copy of the same library.
- Check the finished ZIP, including its README, against the import limits
  before replacing an existing backup. A read error must leave the prior ZIP
  intact. Readable legacy state can still be exported within the archive limits.
- Enforce the 64 MiB logical-state limit before replacing canonical bytes.
  Preserve legacy readable formats and existing record/digest semantics.
  Before restoring, also check that the next save fits the logical limit
  and, for records, the 64 MiB manifest and 100,000-reference limits.
  On load, validate each distinct record once. Count every reference toward
  the logical limit and give each entry an independent copy.
- Ordinary saves compare the actual canonical owner, generation, revision and
  selected values. Another completed writer cannot be adopted onto stale RAM.
- Publish a worker's committed leaves into current state; unrelated preferences
  and newer edits survive. Restore/source changes fence old owners and results.
- `StateArea` construction can recover state. Observation and permission workers
  use the injected actual owner and refuse pending `.state-transaction` or
  `.state-retired`; they never construct a hidden recovery owner.
- Restore closes admission, drains joined results and writers, flushes preferences,
  publishes validated state, then reloads. Failed rollback retains its journal.
  Unknown recovery is attention, never permission to delete or overwrite it.

## Native source compatibility and permissions

`rekordbox_compatibility` accepts strictly parsed rekordbox 6.x versions. Multiple
installed 6.x versions use a deterministic representative. Unknown versions,
mixed majors and version 7 remain unavailable for native writes. Application
family compatibility does not replace exact DBID, property-version, full-schema,
physical-source or operation-profile checks.

`native_permission_catalog` enumerates the existing domain protocols. Its evidence
classification distinguishes measured native references from tested parameterized
laws; it does not claim every value or codec was independently observed natively.
`metadata_protocol_catalog` separately defines supported ordinary field profiles.

- Source browsing and candidate observation issue no grant. The first existing
  explicit, durable operation can bind a missing qualified permission on its worker.
- The worker checks actual source/version/schema/recovery facts and freshly reads
  its selected canonical intention at each publication boundary.
- Domain and field/profile grants live in private source-bound namespaces.
  Descriptors bind source identity, schema and qualification; domain descriptors
  also hash their payload. Slot captures retain exact authority bytes/epochs.
  Loaders parse the same bounded bytes whose required identity/hash they verified.
- A scoped directory has permanent precedence over a legacy singleton. Disabled,
  incomplete, malformed or missing scoped payloads never fall back to old grants.
- Existing narrow, pilot-scoped or disabled authorities are not expanded or
  overwritten. Preserve independent libraries and their original file bytes.
- Presentation refresh may recapture AppData slots using prepared source facts.
  It is not a fresh source observation or worker write proof.
- The lock order for publication is physical source ownership, AppData permission
  mutex, then the injected canonical area lock.
- Historical locator permissions can authorize explicit reconnect only.
  Preserve their original enrollment provenance and require fresh selection,
  resource and row guards. No new locator grants are issued.

Cues, grids/manual BPM, tag assignments, tag definitions/order, playlists,
registration, initial analysis, metadata, explicit reconnect and collection
removal retain separate authority types and protocol restrictions.

## Source transactions and recovery

`native_source_ownership`, `NativeTransactionLease` and domain stores share source
exclusion and recovery transport. Domain-specific SQL, payloads and replay remain
with their own stores.

- Keep the current library, its integrity metadata and unresolved recovery.
  A native edit may need temporary database copies, XML, analysis files and
  receipts. A completed edit must not leave an automatic database backup.
  Preserve existing user backups and historical recovery evidence.
- For queued writes, persist the exact intent before mutation. After independent
  readback, publish the local acknowledgement ticket atomically with the
  successful queue change. Queue absence, cancellation and an in-memory
  callback cannot authorize cleanup.
- Explicit reconnect has no desktop queue. Verify the unchanged XML, the
  exact SQL outcome and the saved receipt. Confirm the location through a
  fresh connection and persist the receipt digest in the recovery journal
  before retiring temporary files. Clear the journal last.
- Reacquire source ownership before the state lock. Check the source identity,
  committed receipt and every sealed file before retiring a transaction. A
  shared baseline waits for every changed field. Recheck the canonical ticket
  and file identities before removal. Retire the ticket last so a restart can
  finish interrupted cleanup. Preserve unfamiliar or changed evidence.
- Limit each recovery inventory to 64 MiB both before publishing the seal
  and when reading it during cleanup or restart. A single removal can cover
  thousands of analysis and artwork files. Preserve the archive if its
  inventory exceeds the limit.
- Before retiring a removal or rolled-back registration, check the affected
  rows on a verified temporary database snapshot under source ownership.
  For rolled-back removals, verify the original rows and check live XML
  and analysis or artwork files against any remaining recovery copies.
  Repeat these checks on restart without opening the original audio.
  Recheck database and sidecar identities under the state lock. Keep the
  removal plan or registration receipt until all other file deletions in
  that archive are durable. If the proof is missing, preserve any payloads.
- Resume an interrupted database copy only after verifying its allocation,
  source identity and exact byte prefix. Verify the complete copy before SQL.
  For metadata, the first changed field owns the allocation across a retry
  with refreshed preconditions or a batch split into individual writes.
  The full requests still govern rehearsal, mutation and acknowledgement.
- Preserve verified legacy analysis evidence separately when a retry needs
  its original path. Refuse a conflicting destination. An older preparation
  cannot grant permission to retire historical files.
- Joined source releases offer waiting domains a rotating turn scoped to the
  selected library, using the same cursor between analysis phases. An ineligible
  head retains its place in its domain. Active transactions, outstanding ACKs
  and unresolved prepared requests retain exclusive ownership.
- Native SQL runs on owned workers with fresh closed-rekordbox/agent checks.
  A prepared UI badge or cached process result cannot grant source access.
- Bind actual source path, physical identity, DBID, full schema, domain/profile,
  native IDs/UUIDs and exact raw predecessors. Recheck after lock acquisition.
- Freeze a complete request before mutation. Compare full affected rows and
  counter state; SQL authorizers restrict the exact allowed tables/columns.
- Preserve opaque/native sync metadata, unrelated rows, sidecars and originals.
  Do not infer a mutation rule from a column name or an ORM setter.
- Persist the domain journal and required minimal payloads before publication.
  Verify native readback and then durably acknowledge canonical state.
- Retry the captured request or committed receipt. Do not generate new seeds,
  clocks or predecessors to make an unfinished operation fit newer source data.
- Preserve existing request, authority, journal, ACK and retirement formats.
  Profile/version markers describe their original semantics; never restamp them.
- Startup/refresh checks standard shared recovery roots before copying source
  bytes, even if a grant or queue was removed. A queue can identify a recovery
  root but cannot authorize recovery without that domain's own permission.
- Same-physical pending work under another source spelling blocks reads/writes.
  Do not adopt aliases, rekey journals or create sidecars to bypass it.
- Setup preview has no recovery owner. Pending selected-source recovery refuses
  preview; main startup retains its independent recovery preflight.

## Metadata intentions and acknowledgement

The ordinary editable browser fields are Title, Artist, Album, Genre, Year,
Comments, Rating, Label, Color and Key. Factual fields remain read-only. Track
Info and dedicated BPM/My Tag routes retain their own existing controls.

`Track.source_metadata_raw` and source catalogs preserve native cells independently
of display text. Missing, NULL, zero, empty string, raw switch spelling and ID
strings remain distinct through reader IPC, cache and canonical requests.

- Editors use actual catalog IDs for Key/Color and exact source facts. Display
  labels, aliases and placeholders cannot reconstruct native IDs.
- Bounded RAM metadata gestures retain source/song/repository/Restore and native
  permission epochs, input order, exact values and catalog IDs. They show pending
  cells immediately and yield to active writers. RAM acceptance is not durability;
  failures retain the captured plan, and departure/Restore/Quit include this owner.
- Preflight the whole Save against its declared profiles before canonical
  admission. Every changed request freezes before the first source write.
- Default and explicit profile selection share required analysed-profile cached
  eligibility checks. Missing/typed-ineligible facts cannot create an intention.
  Actual source eligibility is checked again at the writer.
- Profiles outside ordinary preference routing retain unique-profile selection;
  ambiguous permissions refuse instead of depending on file order.
- A complete Save has its own format, operation IDs, frozen requests, cursor and
  typed result prefix. It is not a reinterpretation of old Title/Artist jobs.
- Verify remaining no-ops and completed fields before each mutation and ACK.
  Their raw values, names and selected catalog rows remain exact assertions.
- The modern Artist-to-Album chain is ordered before first durability. It projects
  only the preceding Artist's exact Album bookkeeping, without source writes
  during capture. Its explicit NULL-to-empty causal proof retains the original
  NULL observation and survives a cold cursor/retry. Other profiles keep their
  original combined-edit restrictions.
- Related assignment uses exact active name/UUID lookup. Preserve shared, synced
  or nontrivial predecessor rows; cleanup is confined to the profile's proven
  exclusive local shape. Do not sweep unrelated unused definitions.
- Canonical ACK binds fresh source/song/raw results and the captured overlay edit
  token. Newer edits survive, including newer gestures with equal text.
- Same-field successors name the exact earlier operation. Transfer its verified
  raw result and advance the cursor in the same canonical patch; arbitrary later
  equality cannot rebase an intention.
- A failed local acknowledgement leaves the committed receipt available for
  replay. Check the exact persisted request before applying it again. A value
  returning to an earlier title or artist cannot authorize an old request.
  Retain unresolved legacy receipt entries and their recovery evidence.

Frozen title/artist cleanup can share a bounded transaction on the original
metadata authority. The complete ordered requests must match canonical queue
entries and frozen targets. A fresh baseline yields the initial snapshots,
ordered transitions and final snapshots. The batch journal binds all three
to the source, profile, schema, XML and encrypted baseline. Recovery derives
the proof again on a private copy and accepts only the complete original or
complete committed group. Missing individual receipts can be completed after
an interrupted commit. A conflicting receipt or unexpected state retains the
journal. A fresh library readback remains mandatory before canonical ACK.

Clean/Keep, artist aliases, manual origins and local organization are curation.
Freeze their intended values before native refresh/write. Preserve unresolved
identities and exact export/adoption bindings; names alone never justify adoption.
Permission revocation drains admitted source/ACK/retirement owners, captures exact
slot bytes/epoch, and disables only the selected grant. Unfinished RAM metadata
admission blocks revocation before admission closes. It grants no native SQL.

## Prep, analysis and media

Battery Eco limits background preparation only when unplugged at 25% charge
or less. macOS Low Power Mode separately pauses bulk preparation on battery.

[Collection media](cdj-media-compatibility.md) stays byte-identical on import
and discovery. Conversion jobs and grants are historical evidence. No worker
may resume them or enroll a conversion or conversion locator permission.
Device export uses separate copies and preserves audio content.
Import refuses private stages and archives. A redirected archive prevents
admission. When an archive directory exists, a multiply linked file on its
volume may be an original, so import leaves it untouched without scanning the
archive. Export checks selected file identities against historical jobs on
the worker and repeats the comparison before publication.

Cue/grid intentions retain their exact source/song/UUID/path and original order.
Immediate previews are pending presentation, not native success. A newer gesture
survives an older save. Explicit Quit finishes active prep writers and admissions
without starting another native prep transaction. A failed storage admission
gets one automatic retry after verification of the original owner and saved
queue. Cancel Quit keeps unsaved edits. Retry rechecks ownership. Only Quit
Without Saving discards unsaved gestures. Durable intentions and recovery
remain for normal restart.
Deferred full checkpoints during prep Quit preserve the canonical prep leaf or
absence under the checkpoint's original revision, while saving unrelated curation.

Window close and Command-Q can leave validated idle analysis, import,
playlist, tag definition, metadata and USB settings queues for restart. An unresolved
prepared grid reserves the source writer. A worker may release that reservation
for a retained tempo endpoint refusal after checking recovery, the exact native
predecessor and the grid digest. The observation expires on restart. It cannot
clear an error or authorize a write. Metadata dispatch stops before a reserved
native row to preserve its prepared revision.
If a permission check refuses a request prepared in this session before its
first native attempt, another prep track may reach its own checks. Other
writers remain excluded. Restored requests have no such proof. Later gestures
on the same track retain their ordered predecessor. The worker verifies the
request again before writing. Quit verifies the complete ordered
queues against the current repository on a worker and rechecks source ownership,
runtime values and active writers before closing. Unregistered metadata also
requires a matching import and unchanged track and binding evidence. Verification
grants no native acknowledgement or permission to retry. An active backup or
restore finishes and publishes its result before the pending close is reconsidered.
Unsaved admissions and unverifiable state still require attention.

- Cue and Grid writers require their own permissions. DB-only cues do not acquire
  grid/analysis authority and need no unrelated ANLZ rewrite.
- Grid edits preserve exact native row arithmetic, endpoint/rounding and Analysis
  Lock restrictions. A provisional RAM preview must reconcile with its source base.
- Initial native analysis has separate bounded WAV and CBR-MP3 profiles. Local
  detection, a manual-grid capability or successful registration cannot grant
  existing-analysis replacement, broader format or gain publication.
- Durable analysis results bind path, audio digest/identity and component
  provenance. Partial/inconclusive results preserve native/manual/newer components.
- Audio acquisition proves captured bytes with stable before/opened/closed/after
  identity and bounded retry. Transform/copy from that local capture.
- Only explicit reconnect can publish a locator for a missing recording.
  Its journal can reconcile committed or rolled-back SQL. Legacy conversion
  journals stay intact and block conflicting work.
- Confirmed removal binds the exact selection, native/resource state and shared
  references. Database commit and exact resource disposition remain recoverable.
- Graveyard opens its existing confirmation from prepared selection facts before
  canonical or native preparation. Approval freezes source/track/native identities,
  exact raw and canonical paths, cached existence, physical epoch and size. A fresh
  worker plan may retain shared files; it cannot newly authorize changed or appeared
  audio. Legacy unmarked reviews keep their existing prepare/confirmation route.
- Confirmed rows disappear through a pending presentation overlay. Canonical review
  admission precedes native planning; a logical source turn spans the confirmation
  checkpoint, native apply/readback and durable ACK. Other tracks' cue/grid/BPM and
  metadata gestures remain responsive while physical source writes serialize.
  Earlier accepted work on selected tracks settles before removal preparation.
- Removal confirmation, final ACK and proven stale-entry dismissal use joined worker
  checkpoints and sparse durable publication. Their ephemeral readback proof permits
  the matching view publication without another synchronous save or forcing newer
  RAM drafts into durability. Native/Trash success with failed ACK retains its exact
  operation and pending state; retry reconciles rather than repeating effects.
- Prephysical refusal restores rows with inline attention. Durable failed native
  intent custody retains the existing verified normal-Quit path; genuinely unsaved
  admission or publication errors still block teardown. Historical archive workers
  compare their original bytes and source/generation before replacement.

## Worker and presentation lifecycle

Startup returns to the GUI timer dispatcher between window construction,
library restoration and Settings preparation, retaining the splash and owned
helpers. It reveals the desktop only when all stages and the browser are ready.
Direct MainWindow construction retains synchronous, fully prepared controls.

Adopt a worker before start. `TaskOwner` retains it through queued `finished`
delivery and actual join. Retirement uses a zero-timeout join and a queued retry
while thread cleanup remains unfinished, keeping ordinary input dispatch alive.
Timeout never permits destruction or force-kill. Shared source-lane and
StateCommitter launches use owned failure delivery; a failed launch cannot strand
a busy reservation.
Exceptions without text still report an explicit failure, never a success.
Close admission before shutdown/restore and keep Qt dispatching while draining.
Delayed waveform-preparation callbacks refuse shutdown before reading library
state or touching preparation services, including callbacks retained past widget deletion.
Callbacks retire their captured instance, not whichever worker now occupies a field.

Retained menus, dialogs, editors and results bind source/song, occurrence, load,
repository/Restore and lifecycle ownership. Reject stale callbacks before touching
Qt objects or publishing state. Compatible sparse ACKs preserve complete rows,
selection, drafts, prepared media and navigation; incompatible changes use normal
full preparation. Reuse proofs only for exact immutable inputs with fresh required
source/path/hash guards. Cached UI state grants no filesystem or native authority.

See [player behavior](PLAYER.md) for transport/readiness and [gotchas](GOTCHAS.md)
for concrete implementation and test traps.

## Device operations

- Device activity and desktop playback/editing are independent. Role ownership
  serializes competing work through joined finalization. Up to five physical iPods
  and USBs export in parallel with independent outcomes. Eject reserves all
  known partitions of its physical device and waits for every affected owner.
- Generic USBs export selected playlists explicitly. They have no idle source
  comparison, Sync badge or automatic sync operation.
- Stock, Rockbox, dual and generic USB targets have distinct capabilities.
  Capture physical mount/session/UUID and role; names or display model facts do
  not grant writes. Recheck source separation and target identity before commit.
- Stock-only writers accept FAT32 or confirmed HFS+. Stock-only setup requires
  a current Apple Classic attachment, an empty native layout, an explicit
  selected export and exclusive publication of the journaled empty baseline.
  Rockbox and dual writes remain FAT32-only. On a verified empty dual-boot
  Classic, owned Apple USB inspection initializes the signed empty iTunesDB
  after portable identity enrollment. Recheck hardware, attachment, layout,
  command and source ownership, journal before exclusive publication and
  verify readback. Polling never initializes catalogs. Artwork waits for export.
- Only generic USBs admit CDJ operations. Reject legacy secondary roles and
  iPod, Rockbox or hidden `.PIONEER` layouts at setup and publication. Preserve
  any existing CDJ files on an iPod.
- Dual libraries use their composite schema/manifest, stock shadow and shared
  payload ownership. Do not migrate unknown schemas or approximate one composite
  transaction with two independent exporters.
- Apple-mode connection inspection may enroll the immutable portable signing-ID
  text file from directly observed Classic/Video Apple USB hardware under fresh
  source/mount/command guards, without requiring a catalog, playlist export or
  unrelated recovery history. Ordinary polling is read-only. Portable IDs enable
  preparation in Rockbox mode but never replace current signature verification or
  physical identity. Recognized same-ID files may gain missing Apple-observed
  display facts through pinned byte/epoch CAS and atomic durable readback;
  conflicting/foreign occupants and unknown fields survive. Saved details require
  current signature verification, retain saved provenance and never become fresh
  host hardware observations. The signing ID and source/native data stay intact.
- Device exports use immutable selected generations. Later library edits retain
  their own saves without retargeting an admitted export. Playlist additions extend
  the same target/role/attachment session through delta preparation and guarded
  successor catalogs. Reuse admitted media and bindings; do not restart full target
  scans or old-media preparation. Show initial selection size at 0%. Pending
  additions immediately update the count while the percentage is recalculated.
  Within an export the current song number never decreases. The estimated
  total can shrink when overlaps resolve or an addition fails. Counts include
  retained audio. All-reused selections wait at zero until publication.
  Transfer receipts count copies separately.
  Native iPod playlist names use leaf names without folder prefixes.
- Reserve 100% and the completion message for successful joined readback and
  durable request acknowledgement. Intake during acknowledgement extends the
  same session. A failed acknowledgement preserves its full source intention;
  a current verified no-op can acknowledge it without copying media again.
- Explicit user Cancel can finalize a verified subset while retaining the full
  source intention and separately versioned partial receipt. iPod Needs Sync
  survives reconnect; CDJ continues through Export. Non-user stops do not acquire
  partial-publication authority. Zero usable songs preserve existing playlists.
- During stock or dual-boot export, projected playlist rows and their drag order belong
  to that request and attachment. Only Save queues an order for publication.
  Successful joined readback and matching
  catalog membership precede local order admission. Automatic ordering cannot
  widen into a media sync. Preview rows never authorize deletion or playback.
- Playlist order Save retains its exact intention durably before planning.
  Failed attempts preserve the draft and Needs Sync; drag history is irrelevant.
  Retain committed destination projections with unchanged source ancestry, and
  acknowledge only matching actual native/composite order after readback.
- Preserve authored playlist occurrences, stable native/local bindings and foreign
  contents. Native playlists never adopt device-side changes into rekordbox.
- Regular stock playlist deletion and the exact supported Videos index have
  distinct native representations/reference rules. Music, Movies, TV Shows and
  Audiobooks special indexes remain protected. Source audio is never device cleanup.
- Normal Sync trusts its owned manifest inventory. Verify/Deep Verify/Repair have
  explicit scopes; poll hints and a clean badge are not content-integrity proofs.
- No whole-device/media-tree backups. Keep only necessary in-flight recovery and
  compact completion receipts; user-created backups remain user-owned.
- Cancellation stops at safe boundaries and joins finalization. Idle eject needs
  no sync/verification; never force-unmount automatically. Formatting, erase,
  restoration and deletion retain concrete confirmation and exact target scope.

## Checks, packaging and handoff

Use Python 3.14 and `.venv`. Choose affected named suites/depth or exact selectors;
writer/SQL/journal/ACK changes require recovery coverage. The complete
`./check.sh --render` runs every discovered test exactly once in its unmodified
inventory, without skips, weakened oracles or substituted fixtures. Separate
disposable fault runs require assertions to detect intentionally broken guards.
The gate binds exact inputs and actual execution; `--verify` retains an existing
complete result only while its software/environment/native/fixture inputs match;
prose-only documentation gets a fresh layout/link check. Focused checks are not
a full-gate pass. Real music, numerical behavior and visual judgment have distinct
evidence boundaries in [release checks](test-release-gate.md).

Personal/public packages use `Soundbox.spec` and `build_composition`. Verify signing,
actual packaged code, startup hook order, source fingerprint, profile, native
binaries, notices and private-path inventory. A fresh local build number preserves
real Git revision/build and uncommitted-source provenance; it cannot relabel an
older binary. Isolated checks use disposable state and do not authorize live work.

Installation requires current scope, fresh process preflight, the actual AppData
QLockFile, no pending state recovery, and guarded state/record/permission/icon/
preference capture. Stage absent, verify signed Contents, preserve saved icon
metadata outside Contents, and publish with exclusive no-replace moves. Restore a
previous app only into an absent destination. Keep one temporary previous app.
After verified handoff, retire that app and completed diagnostic/capture/build
payloads; keep small receipts, live curation, originals, required fixtures and
recovery for unfinished operations. Never wipe AppData or force a full recook.
