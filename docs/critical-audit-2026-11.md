# Continuous critical-path audit — November2026

Sonny requested ongoing parallel audits on November17 while focused fixes ship.
An audit does not authorize live-source/device tests or real-app control. Trace
actual production assembly as well as fixture paths; reproduce in isolation.
Record the trigger, code location, consequence, evidence, fix scope and status.
Completed full diagnostic payloads cited below follow the November23 retention
policy; small receipts and required offline test fixtures remain distinct. A dated
path does not imply that its original full capture or private prototype still exists.
Keep uncertain leads distinct from confirmed findings. Focused releases need not
wait for unrelated audits to finish; only validated changes join an update.

## December2 installed metadata acceptance corrections

The first189 startup reproduced two issues missed by the prior6903-case gate.
`graveyard_history._proof` rejected the exact old retained-native-row proof
shape in five saved records. Preserve its lexical provenance and row digest
without resolving retired diagnostics or treating it as native absence/write
authority; generated round-trip/refusal/merge tests and existing history/UI/core
coverage pass72 cases. The534-row live history now validates without data repair.

`GraveyardPresentation` could prepare against an older canonical revision while
a preference/import save completed, then leave a terminal obsolete-patch error.
Catch expected contention inside preparation, discard the old payload and retry
after the canonical lane drains only for the same source/repository/generation
with an advanced revision. Stale prepared commits use the same rule; foreign
disk failures, Restore/cancel/shutdown and genuine storage errors retain their
fences. All28 presentation cases,49 adjacent state/backup cases,20 shutdown cases
and2 Cocoa first-frame cases pass. These are focused proofs of the corrective
slice, not a new complete-gate claim. Corrected189 startup and the16-row Graveyard
are verified; HANDOFF owns installed identity, retained curation and cleanup.

At the earlier November28 documentation checkpoint, the source fixes and focused results
below remain distinct from delivery. Personal182 is still the installed runtime;
signed184 is an uninstalled candidate. Its full6284-case gate failed with an
isolated worker signal and1933 cases without a report, so it has no complete-gate
or installed-acceptance credit at that checkpoint. The later inherited baseline
passes6284 unique tests; current repairs and final validation are separate.
See [HANDOFF](HANDOFF.md) for the operational
blocker and [the dated source record](background-source-2026-11-27.md) for the
overlapping fifty work chunks; those chunks are not fifty delivered fixes.

The November30 personal186 migration/install later closes the saved-state hold
recorded below; HANDOFF owns its actual identity and validation. Sonny subsequently
installed rekordbox6.8.8.0308. Earlier6.8.7 native-domain acceptance remains dated
evidence, not certification or permission for the updated version. The later
read-only6.8.8 baseline and exact generated Title/Artist plus12-field expansion
pilots are accepted, including recovery and native reopen. General per-domain
activation, desktop integration and remaining profiles stay guarded. The [field/operation completeness audit](shared-library-audit-2026-11.md#november30-field-and-operation-completeness)
and [beta checklist](rc-beta-checklist.md) retain the full offered-feature scope,
including local iPod readiness alongside the friend's USB/CDJ test lane.

## Metadata expansion integration audit — December2

This review maps to META-014–020 in the single beta checklist. The accepted
6.8.8 exact pilots do not connect the additional fields to ordinary desktop
saves or activate a new-version authority. The following source findings were
reproduced without reading live state, controlling apps or touching devices.

The native reader normalized several distinct source cells into one display:
NULL/zero Year and Rating became empty text, NULL/zero Play Count and Color
became `0`, and NULL/empty-string Hot Cue Auto Load became Off. Uppercase `ON`
also became On. Raw KeyID was absent. `Track.source_metadata_raw` now retains
the separately observed native columns with their exact types and missing-key
semantics. The ordinary display is unchanged. Fresh readback, logical identity
projection, helper IPC and schema14 library snapshots preserve those values;
older snapshots supply an empty raw map rather than inventing observations.
Cached cells confer neither freshness nor native writer authority.

The legacy `MetadataController` rows and dispatcher remain Title/Artist-only;
their companion/readback/provenance assumptions must not consume other fields.
A separately versioned whole-Save wrapper now has its own validation and
coordinator, described below. Production permission admission defaults off.
Mixed Title/Artist plus expansion fields now stage the existing origin/migration
bookkeeping in one complete gesture; old queue rows retain their own dispatch.
Related and scalar pilot stores retain their ordinary ACK/retirement refusals;
the exact-pilot capability is not an integration shortcut.

`MainWindow._row_for` unconditionally layers legacy `settings.track_info` over
native display values. Legacy `metadata_provenance` still owns only Title/Artist
overlays. The new `metadata_save` path separately captures source/song/field,
older leaf and edit token, and retires only an exact matching older overlay.
Its complete request set must persist before source dispatch; value-codec
preflight alone supplies no row eligibility, catalog proof or SQL permission.
Legacy Title/Artist resets retain their frozen automatic origins.

Reader/cache proof:78 focused cases pass in8.005s across `test_rekordbox_db`,
`test_native_reader_process` and `test_libcache`;57 additional disjoint cases
pass in1.869s across cache-process, native-identity, prepared-publication and
export-snapshot modules. Generated encrypted sources prove fresh NULL/zero/text
readback, exact source-byte preservation and helper/cache round trips. Prepared
reuse retains newer raw cells while preserving imports. All135 cases run once,
with zero skips; these focused runs are not a full release gate. Changed-file
pyflakes, three-file engine mypy and whitespace checks pass. HANDOFF retains the
separate installed186 identity and the remaining integration/acceptance scope.

### Guarded ordinary field writer — December2

`rekordbox_metadata_field_store` now supplies source/test infrastructure for the
12 expansion fields through one explicit field/profile per instance. Its own
default-false authority binds source, DBID, schema and6.8.8.0308; no authority
file or enrollment writer was added in that initial slice; the subsequent
permission/startup wiring below reads separately accepted field permissions.
It shares the existing physical-source guards, lease, lock, journal and encrypted
baseline, reusing the measured semantic/SQL helpers. New requests additionally
freeze the exact typed raw predecessor. Retry verifies that unchanged request
or its receipt, without refreshing its identity, seeds or expected value.

New journal/ACK/retirement formats preserve the old protocol meanings and pilot
ACK refusals. Typed snapshot comparisons and complete selected catalog/related
rows plus name/UUID lookup evidence guard replay. Private proof compaction
requires a current canonical repository verification, then freshly verifies the
exact retirement leaf before publication. Source commit alone cannot compact it.
The shared inactive-journal recognizer adds only this new transaction format.

The268-case recovery cohort passes in68.433s:11 new field-store cases plus257
legacy metadata, exact-pilot, Album/Genre/Label/scalar and shared startup-recovery
cases, zero skips. It includes all12 capture/apply/readback/ACK/replay paths and
six real child-process exits across scalar/related journal-ready, before-commit
and after-commit boundaries. After explicit operation-ID/clock admission was
hardened, its exact affected case passes in0.824s. A subsequently added isolated
planner regression passes in0.400s: Album and v3 Artist requests each plan from
the original bare row, but Album's result invalidates that Artist profile.
Freezing independent requests is therefore insufficient proof of that mixed
structural sequence. This is a guarded integration boundary, not a claimed UI
fix or activated source capability. Changed-file lint/types/whitespace pass;
these focused checks are not a whole-tree release result.

### Guarded desktop whole Saves and bounded presentation — December2

`desktop.metadata_save_controller` coordinates complete mixed Save wrappers on
the existing metadata FIFO/source worker, with an explicit generated-store seam.
Admission, the complete captured request set and each joined native readback ACK
are separate durable phases. A source reservation lasts through canonical
publication. ACK saves exact prefix results, dependent successors, older-overlay
retirement, curation pins and receipt retirement together; newer same-field tokens
and unrelated drafts survive. Legacy batching stops at wrapper boundaries.
Missing factories refuse new admission; saved failures remain eligible for the
ordinary exact canonical Quit checkpoint. A genuine external CAS change stays
attention on Retry; no automatic source recapture is implied.

Opening raw fields and Key/Color catalog rows bind the dialog's selected meaning.
Changed selected cells refuse before publication; changed catalog captions/pitch
refuse the entire capture before any field writes. Pending Key uses Camelot
presentation while its raw ID stays exact; Color retains its existing raw-ID
model. Matching analysis prerequisites still precede uncaptured Saves. Selected
iPod export checkpoints include the entire nested envelope. An explicit factory
may recover only a journal matching this Save's frozen request digest; this is
separate from the subsequently added independent startup-discovery route below;
it grants no native acceptance or activation.

Mixed text fields stage the existing Title/Artist origin/reset/title-shield
transaction before publication, then commit its curation with the whole Save.
Text ACK uses the field operation and captured provenance token; rollback restores
settings/titles/artists together. A later queued text edit keeps its origin token
and receives only its exact predecessor's verified raw result. The factory is
also bound to the exact source/library/field/profile/recovery root: a same-ID
cloned source cannot redirect an intent.

Audit reproductions exposed two complete-Save holes: an unchanged later field
could become stale before earlier SQL, and an already acknowledged field could
drift before final completion. Transaction assertions now check remaining no-ops
and completed raw/name/catalog results before real SQL; fresh ACK checks the
completed prefix again. Completed seeded Artist/Album/Genre/Label assertions and
fresh readback also compare the exact related UUID. Equal IDs/names cannot
substitute a new actor. Assertions grant no additional write permission.

The earlier129-case controller/batch/refresh/iPod cohort passes in35.921s with zero
skips, including all25 new coordinator/schema cases. Its compact report is
`build/check/metadata-save-presentation-focused.json`. Earlier broader289-case
lifecycle/conversion/relink/backup/maintenance evidence passes in140.327s on its
then-current inputs; it is not final-tree release proof. The controller cases
cover three actual child-process journal boundaries, storage refusal, receipt
replay, causal On→Off, typed stale results, opening-cell conflicts and saved
failed-intention Quit custody. Subsequent61 whole-Save/controller/catalog cases
pass in26.072s, plus the fresh related-UUID ACK case in0.931s. The30 writer cases
pass in17.921s, including no-op/catalog/name/UUID drift refusal. Full metadata
recovery validation and current-reader proof belong in HANDOFF; none of these
focused reports is a full release gate.

An isolated pure500-row/20-one-field-Save projection measured0.319387s before
and0.017368s after selected-only presentation validation. This is one synthetic
CPU pass, not installed timing. The deterministic regression reduces full Save
validations from10,000 to20; complete source/FIFO validation remains on admission,
pump and ACK. Malformed selected envelopes supply no display, while valid
unrelated drafts remain visible and malformed global queues still block writes.
Changed-file lint/whitespace checks pass; ordinary activation, broader profiles
and installed/runtime acceptance remain separate.

### Prepared field permissions and cold recovery — December2

Production `MetadataController` now uses `TagEditController`'s prepared field
permission catalog; no factory injection is required. New exact-format field
files bind source, library ID, schema, field/profile, version and explicit
acceptance. These readers create no authority files, adopt no pilot/old format
and restamp no current permissions. Availability is prepared for an exact verified
Library before a gesture, then checked without IO. Worker construction reloads
the permission and rechecks Library ownership; same-object unverified state,
revocation and source replacement cannot resume captured writes. Historical text
routing stays separate unless all requested text fields have their own permission.

Startup preflight dispatches the journal's own field authority before the reader,
without requiring a verified Library. It checks every distinct authorized root;
a stale earlier same-path/different-DBID permission cannot hide the current root.
A validated canonical whole Save supplies root identity after permission removal,
never permission. Missing/disabled/foreign/old permissions retain journal/baseline/
source bytes and block an unreconciled read. Permission discovery is bounded and
rejects symlinks; no new permission/activation UI or broader profile is implied.

Four generated actual-process-loss/RefreshWorker cases pass in2.540s, followed by
the strengthened missing-permission case in0.877s. Two strict permission-reader
cases pass in0.007s. Normal prepared-store/mixed admission, revocation, fallback
text routing and unverified-owner checks have focused proof; HANDOFF owns the
combined lifecycle cohort and its exact count. The named metadata recovery
suite passes882 cases in191.764s; the198-case permission/source/reader/state/Quit
cohort passes in76.989s. Subsequent35 controller/admission cases pass in0.768s
and the in-flight verification-loss case passes in0.974s. New installed/native acceptance
remains separate from this source-only connection.

## Track Info Restore ownership — December2

META-017: `desktop/track_info.py` previously bound source/song/path and artwork
scope, but not the opening canonical repository/generations. A Restore or
repository replacement preserving those visible identities could leave an old
dialog's save/artwork callbacks usable. The local fix captures the repository
object by identity plus its repository/area generations before manual-artwork
join, and rechecks through dialog actions/artwork publication. Ordinary saved
revisions and compatible readbacks remain usable; transient canonical publication
defers mutation without discarding the prepared first frame.

All10 `test_track_info_selection` cases pass under Cocoa in0.630s, including
repository replacement, both generation fences, Restore during artwork join,
shutdown/maintenance and ordinary revision preservation. The new replacement
regression first caught value equality in the ownership comparison; explicit
object identity fixes it. This is a focused local fix, uninstalled and not proof
of ordinary expanded metadata admission or native acceptance.

## Wrap-validation hold — November30

The first fresh bare `./check.sh --render` completed all6296 offscreen cases with
zero skips/expected failures, then failed one Cocoa BLUE92 cadence assertion:
20.833291ms maximum gap exceeded18.333333ms. The unchanged exact focused case
passed once in2.969s. That diagnostic does not turn the failed full gate green.

The unchanged bare repeat's offscreen worker0 then exited with SIGTRAP and no
result report. Its OS crash record explicitly reports libmalloc free-block
memory corruption; the detecting allocation is `QString::fromLatin1` during
QListView/QComboBox layout/polish.358 progress dots place the next assigned case
near `DeviceNavigationPublication.test_sidebar_playlist_mouse_drag_keeps_device_navigation_and_selection`,
whose MainWindow construction prepares the global MySettingsEditor. This is
detection context, not proof of which earlier allocation/write caused corruption
or that the test's drag code ran. Other workers were still finishing at this
recording checkpoint; the repeat has no complete-gate success.

A bounded read-only lifecycle/code/crash assessment establishes no causal owner
bug or repair. Neither event is equated with the earlier worker signals or cue
deadline. No crash loops, test/oracle/timeout changes, dependency changes or GC
workaround were performed. Small receipts are under
`wrapup-20261130-beta-checklist/` in the private SoundBox log root, including
`gate-attempt1.json`, `blue-focused-diagnostic.json` and
`qt-malloc-crash-assessment.json`; no full crash copy was retained there.
[HANDOFF](HANDOFF.md) owns the operational hold and installed186's separate dated
evidence; [GAP-015](rc-beta-checklist.md#confirmed-defects-to-reconcile-before-rc)
retains the unresolved validation finding. No publication success is claimed at
that interrupted checkpoint.

The subsequent source fix serializes generation/latest-frame/statistics admission
and reset in `native/PresentedFrameState.h`, and provides one detached C/Python
count/FPS/gap snapshot. Six deterministic accumulator/binding tests cover callback
interleaving, reset cutoff, generation/order/invalid timestamps, snapshots and
old-library capability refusal. This proves an independent measurement defect;
it does not attribute the original BLUE miss or heap corruption to that race.
The existing timing thresholds and test inventory remain intact.

Sonny requested skipping the blocked low-level crash investigation and completing
the original checklist wrap-up in a fresh session. The investigation is deferred,
with its evidence and GAP-015 open. No further low-level diagnostic work or
security-control change is part of this continuation. The fresh complete gate,
source publication and any new package/install identity are owned by HANDOFF.

Sonny subsequently reopened the diagnostic work in bounded source-only sections.
One lifecycle-observed DeviceNavigationPublication class run exited138/SIGBUS
after the sidebar click/keyboard case's success dot, while ordinary stopTest
dispatched DeferredDelete. The OS report names QWidgetItemV2/QGridLayout and
QScrollArea destruction. Twenty earlier saved windows had settled shutdown,
no active owned QThreads/pending TaskOwners and main-thread destruction of the
tracked windows/views/models. No production/test input changed. The observer's
callbacks, reference access and receipt IO perturb execution; this neither proves
an authored layout bug nor identifies the original allocator/painter corruptor.

The unobserved24-case class and separate24-case layout-observed, source-debugger
and MallocScribble comparisons passed. Pre-delete inspection covered1308 grids
with no invalid/duplicate widgets; all grid/parent destruction was witnessed.
Independent widget/itemAt/takeAt ownership and active-scrollbar-timer deletion
probes passed. Worker handoff/retirement and native cadence/cue checks also pass
with existing oracles. A passing comparison is not a causal repair. The next
useful observation must identify the actual failing item/widget/owning grid at
destruction and its earlier lifetime. No speculative lifecycle rewrite follows.

The first recorded361-case prefix launch was aborted before dispatch without a
stated reason. An unchanged retry ran, then exited133 after358 CASE END markers
without producing an aggregate report. Sonny explicitly requested skipping this
section and moving on. Preserve its failure without further replay or new crash
inspection until he reopens it. Compact follow-up receipts are under
`wrapup-resume-20261130/` in the private log root; HANDOFF owns exact scope and
source/installed status. No complete-gate rerun or new installation is claimed.

## Read-helper error handling — November30

Backend review independently reproduced a malformed reply at each request
exchange boundary: a three-field error tuple reached response[3], raised
IndexError and left NativeReaderProcess available with no invalidation. This is
an inconsistent-helper failure path, not a normal worker response or a cause of
the skipped Qt failures. It maps to WRITE-013/015/019 in the beta checklist.

The source fix validates the complete four-field error, exact typed version/
request identity and string payload before access. ProtocolError then uses the
existing invalidation and owned-process join path. Four regressions cover all
three exchange boundaries, malformed shape/types/identity, preserved valid error
details and a real private actor's invalidation/EOF/join with the Library unchanged.
All64 affected process/snapshot, reader/routing, refresh/framing and cache/cleanup
checks pass with zero skips, plus changed-file lint and engine types. No native
SQL, authority, wire-version or valid-response change is introduced. HANDOFF
separates this uncommitted source fix from installed186 and prior full gates.

## Sidebar scroll fixture — November30

Sonny requested continuing the shown sidebar investigation in very small chunks.
A single observed drag case found both scrollbars at value0/maximum0 after normal
layout, despite the fixture's earlier forced0–1000 ranges and72/240 values. The
old passing comparison therefore supplied no nonzero scroll-preservation proof.
The fixture now uses generated device rows and repeated playlist occurrences to
produce actual Qt geometry. Both drag cases and the four-role metadata/full-refresh
case assert nonzero ranges/positions after settling layout, then preserve the
existing navigation, selection, expansion and scroll comparisons.

All24 affected offscreen cases, three Cocoa scroll-preservation cases and two
offscreen sidebar gestures under GuardMalloc pass with zero skips. Changed-test
lint and whitespace checks pass. An independent bounded sidebar source review
found no demonstrated production lifetime defect; duplicate alias clearing and
signal-block restoration remain unproven leads, with no speculative code change.
The test correction does not establish the cause of the earlier allocator,
painting or teardown failures. The skipped361-case prefix was not rerun and no
new OS crash report was inspected. Source-only evidence is retained in
`wrapup-resume-20261130/sidebar-scroll-fixture.json`; installed186 is unchanged.

## Reentry review — November28

The [reentry review](reentry-review-2026-11-28.md) reproduced duplicate Classic
playlist IDs dropping an unselected raw peer during generated selected export.
The local source now guards that namespace, closes explicit benchmark-input
isolation, and repairs conversion metadata/origin/pin ACK plus registered-reimport
Locator completion. Fresh per-ID raw-before captures support distinct native
aliases; legacy evidence never acquires missing proof. Immutable requests settle
before conversion, and transition ownership covers failed ACK, cancellation and
restart. The current-disposition row below and review record retain the bounded
focused evidence; neither source changes nor earlier gates imply installation.

Both CDJ late-arrival preservation failures remain open. Native-analysis suffix
routing and unstarted same-profile renewal are source-fixed, while actual
converted-WAV publication can still refuse stale native FileSize. Native SQL and
authority profiles are unchanged. Exact final-gate and installed identities belong
in [HANDOFF](HANDOFF.md); no live source/device experiment ran in this review.

## Actual-install Graveyard compatibility hold — November30

Fresh closed-app prelaunch captures confirm an actual saved-state compatibility
hold. The source-bound disposal matcher correctly refuses520 older unscoped
receipts, but the installed policy had suppressed their IDs globally. On this
captured source, the candidate would change verified Graveyard contents from16
to538 row occurrences (536 distinct IDs, including two playlist-removal rows).
These additional rows become available to ordinary explicit Restore/Delete
actions; filtering itself does not restore or delete audio. None of the520 has
an active curation pin. Passing generated source-scope tests did not establish
compatibility with this installation's historical receipts.

The bounded supplemental review independently matches all520 records to five
original immutable removal plans by their raw-byte SHA256, terminal committed
results, confirmed selections, exact source/library/file identity and stored
path/trash/kept values. It does not infer operation ownership from the separate
historical identity archive. Of the520 selected entries,502 have raw native-path
proof in the plan/target;18 selected non-active entries do not. Sixteen of those18
have native UUIDs; two are imported entries without UUIDs. Those missing raw paths
remain missing evidence, even though operation/source ownership is now proved.
No attribution, migration, replay or canonical mutation has been applied.

The proof used a fresh closed application lease and original captured metadata
epochs. Full plan bytes were hashed in memory under a64MiB cap chosen after the
known maximum30.17MB plan size; the single-link guard remained intact. No native
DB, XML or audio was read or copied. Compact evidence is
`wrap-restart-20261130/supplemental-removal-proof.json` under the SoundBox log root.
The retained failed compressed-format conversion job stays idle and unchanged;
it is not this installation blocker.

At this November30 checkpoint, the clean185 candidate had passed the full6348-case
gate, strict package, isolation and readiness checks, while the installed182 copy
remained unchanged and the swap was held for compatibility. Sonny then selected
keeping that installed182 copy and finishing a clean published source checkpoint
before restart. No installation or migration was performed. Current operational
status belongs solely in [HANDOFF](HANDOFF.md). This finding records no accepted
repair design or migration.

Post-restart source work introduces explicit `graveyard_legacy.adopt` and a distinct
compact display-only receipt, retaining the original key/value history. Original
plan bytes, supported historical authority metadata, terminal result, confirmation,
source/library/original-file identity and path/Trash/kept facts must agree. Missing
raw-native facts stay missing; verified absence yields to reappearing local/native/
UUID identity and unexplained bindings. Native rows still need exact raw proof.
Unregistered imports match their exact captured identity. For one kept import,
the same original operation's retained canonical-file entry and full unselected
active native reference independently prove its saved alias; that fact does not
become a missing selected native path or native matching permission.

Fresh closed-state metadata projection proves all520 original operations/receipts,
retains all old values and reproduces the exact16 visible rows on the cached source
model and after the ordinary saved-binding/import projection. The first strict
projection exposed17 rows until that original kept-file proof was accounted for.
The production assembly then exposed an intentionally absent bound import; a
blanket issue veto had blocked every absent-history match. The exact original
terminal identity plus unique saved binding and current imported path now explain
only that disposal. New relinks, replacements and unidentified aliases refuse;
the issue/binding remain unchanged. All18 missing native paths remain absent. No current
native DB/XML, audio or Trash contents were read; no state migration or install
ran. Kernel device numbers changed after reboot, so original file identity remains
historical rather than a renewed current write guard. Small receipts are in
`graveyard-adoption-20261130/` under the SoundBox log root. At that source-only
checkpoint, fresh native absence, canonical publication, first-frame behavior and
installed acceptance remained open.

Later the same day Sonny authorized completing the upgrade. A separate saved-view
receipt now compares independently observed native and cached suppression, binding
all display dependencies without marking cache data verified. A real synthetic
MainWindow constructor test proves the native-scoped first Settings frame before
callbacks. The final6375-case bare gate, package/isolation and actual closed-state
migration/install pass. Personal186 normally runs with the exact16-row current
view, all original receipts and the unchanged failed conversion. Postlaunch
canonical/settings/provider/artwork and native DB/companion checks pass; only three
derived caches refresh. Completed rollback/capture payloads were retired after
accepted verification. Current identity and bounded evidence are in HANDOFF and
`graveyard-upgrade-20261130/` under the private SoundBox log root. This closes the
actual saved-state install hold, not the independent maintenance finding below.

## Saved-history presentation maintenance — November30

**Confirmed separate P2 follow-up; not a failed current-install proof.** The
installed186 receipt remains valid for its current refreshed cache and16-row view.
At the audit baseline the presentation signature correctly refused changed
identity dependencies, but no runtime caller renewed it. The later bounded
verified-refresh owner addresses that route; the subsequent canonical ACK and
fresh-selection coupling below are also source-implemented. Installed acceptance
remains separate from186's accepted current view.

Pure synthetic reproduction: create an adopted disposed `local` row, prepare its
presentation from agreeing verified/cached models, then add either an unrelated
native Track, an unrelated imported path or an unrelated valid disposal receipt.
For each change, `disposed_ids(..., verified=False)` no longer suppresses `local`,
while `verified=True` still suppresses it. The complete identity/history/import
signature changed as designed. No live state, source, media or app was involved.

At baseline `graveyard.prepare_presentation` had only API/test callers. Normal
`MainWindow._on_refresh_done` / `_cache_library` publishes newer cached identities;
removal ACKs and ordinary import/binding commits change durable history/input
owners. Neither coordinated a replacement presentation receipt. A later startup
can expose old rows and their local Restore action until fresh verification.
Collection exclusions remain intact; filtering performs no automatic restoration
or deletion. The accepted actual-install cleanup need not retain full snapshots
for this separate source task.

Add a Graveyard presentation owner coordinated with verified source publication,
durable history/binding/import ACKs and exact cache publication generation. Capture
detached verified inputs, use the canonical state lane, preserve newer intentions
and source/repository/restore ownership through joined delivery, and coordinate
crash recovery for both publications. Updating only after the cache callback leaves
a restart window. Do not loosen receipt validation, label unverified cache fresh,
invent curation pins or introduce native write authority. Regressions must cover
later edits, stale/failed publication, restart, source round trips, restore and
Quit through actual production assembly. This remains ahead of Rust implementation.

The first implementation slice adds optional immutable `library_cache` bytes to
`StateRepository.commit_patch`. Cache/manifest/changed records share the existing
journal in both storage layouts; all no-op exits retain cache-bearing work.
Patch ownership and fresh canonical/record/Restore guards remain. Independent
review found that the general journal could replace an unexpected cache directory;
the dedicated cache admission now requires absence or a regular file before any
backup and again before publication. Linked paths remain refused.

Nine regressions include16 process-interruption combinations, both existing and
absent caches, old/new commit-marker outcomes, failed-storage reload/retry, Restore,
stale payloads and unrelated directory/link preservation. All182 affected state,
cache, backup and Quit cases pass with zero skips; changed-file lint and170-file
engine types pass. This demonstrates simulated process-loss recovery, not hardware
power-loss behavior. `graveyard-paired-state-layer.json` retains the compact result.
The primitive remains unused by runtime callers. Desktop cache publication must
switch to preparation before a presentation owner uses it; its independent
publisher does not share the state lock. Explicit verified incoming models must accompany native
ACKs, and proof must use the actual serialized/projected/imported cold-start
model. No generic save hook or later callback closes those remaining gaps.
GAP-012/STATE-011 remain open; no new full gate or runtime delivery is claimed.

The next slices add cache protocol2 preparation: the real helper returns the
existing encoder's exact immutable snapshot bytes after staging cleanup, leaving
both live caches untouched. Receive declarations are bounded before allocation;
non-encoding protocol failures immediately close admission. Independent review
caught the abort-read-after-partial-response risk, and real ordinary/fragmented
declaration regressions prove immediate refusal with the same actor joined.
`libcache.decode` reuses cold-load validation, and Graveyard's prepared-cache proof
recreates saved bindings/imports without source inspection or metadata repair.
Pure regressions cover unrelated native/import/history additions, lost/recreated
binding issues, returned identities and disagreement refusal. An actual-window
constructor proves its complete first Graveyard frame after helper preparation
and paired commit with changed identities and a removed bound import.
All327 affected offscreen cases and two Cocoa startup cases pass with zero skips.
A final test-only actor-exit change was rechecked separately so a regression
cannot wait forever on its own incomplete response; production inputs were
unchanged throughout the327-case run. Changed-file lint and170-file types pass.
`graveyard-cache-preparation.json` retains the compact result. Automatic desktop
renewal, canonical ACK integration, complete runtime lifecycle coverage and new
full-gate/runtime acceptance remain pending; GAP-012/STATE-011 stay open.

The verified-refresh runtime slice now routes native cache requests with disposal
history through `desktop.graveyard_presentation`. Preparation uses detached
post-patch canonical inputs without reserving source/canonical admission; a
competing save obsoletes the original recipe. Source activity, model replacement,
Restore generation and cancellation fence the result before the final paired
commit. A separate browser-only helper checkpoint preserves warm rows without
rewriting the library cache. `_oneshots` registration closes backup/Restore and
shutdown retirement; old independent publishers join before a pair can start.
Explicit deferred selections retain their target instead of rereading the old
source. Covering all durable history IDs prevents later Hide from reusing an
otherwise valid receipt with an incomplete suppression set.

Review also caught a final-save handoff race: owner.drained auto-pumps could start
preferences/checkpoints before a waiting direct save resumed. The synchronous
waiter now temporarily prioritizes that staged save and waits through any already
accepted canonical continuation. Pure preparation/browser encoding never enter
this wait. Actual save-adapter cases prove import persistence during preparation,
stale-candidate refusal, and retained input with a pair/preferences/checkpoint
queued together. The final454-case affected offscreen run and14 Cocoa cases pass
without skips. The actual-window first-frame fixture was strengthened afterward
to include the disposed identity in both hidden sets and rechecked on both
platforms; no production input changed after the broader run began. Lint/types and
structural checks pass. `graveyard-runtime-refresh.json` retains the compact result.

This closes the ordinary verified-refresh cache route in source, not GAP-012's
whole ACK/startup contract. `_accept_source_curation` still saves selection before
assigning the incoming Library. Metadata and shared import/cancellation ACKs carry
explicit readbacks before persistence; pair those at the ACK. Ordinary removal,
absence dismissal and conversion/locator paths need verified resulting models.
Do not turn current `w.lib` into fresh readback authority or claim installation,
new source permission or a full release pass from this bounded slice.

The next ACK continuation now carries explicit resulting models through metadata,
registration/cancel, removal/dismissal and locator conversion persistence. A
dedicated joined full-checkpoint worker uses the original revision and sparse
unchanged-record reuse. Nested canonical continuations borrow only their exact
source token; newest preferences and joined folder/probe deliveries retain their
owners. Fresh parsed XML/native source selection pairs the snapshot before model
publication, including stable scoped empty sources. Cold startup cannot renew.

Independent review caught actual-cache retention and accepted-import delivery
holes before acceptance. Retention now checks the real cold file and recomputes
pin-dependent suppression, covering native/XML round trips, missing/corrupt caches
and curation changes. Default disposal first persists independently observed
pre-delete identities with confirmation; Hide need not have awaited a refresh.
Modern removed-import aliases need exact pins, unique binding/import facts and
complete native/UUID absence. Missing-proof replay and a reappearing dismissed
native ID preserve actionable intentions instead of falsely acknowledging them.
The actual-window regressions include immediate Hide→Delete/bound-import cold
reopen and joined folder/metadata results arriving during another canonical save.
HANDOFF records this continuation's final validation separately; earlier failed or
interrupted fixture runs are not passes. No native authority or installed app
changed, and no new live source/device acceptance is claimed.

## RC ownership recheck — November26

After personal180 delivery, current production reproduced four open preservation
failures on owned disposable fixtures: CDJ expected-absent publication and recovery
overwrite late foreign files; removal rollback overwrites unrelated arriving audio;
stock acknowledged-copy compensation deletes a foreign replacement. Six adjacent
existing controls passed but omit those final-boundary arrivals. No real music,
source database or device was used. Subsequent uncommitted source fixes cover
stock copy compensation, removal recovery, ordinary-folder confirmation, relink
safety, manual-value presentation and the installer zombie guard. Focused passes
are separate from the integrated gate and installed/native acceptance.
Independent follow-up reproduced cold removal-parent replacement and equal-byte
resource adoption. Durable original-parent guards and original audio identity
checks now pass51 affected cases, including five actual cold subprocess tests;
equal-byte live resources cannot retire a retained original claim. November27
source-only restore markers additionally bind republication without an original
claim;52 affected removal cases pass, including six new cold/storage/entity
regressions. Final claim retirement and broader legacy ownership remain open,
so the entire removal family is not certified. Manual relink refusal leaves legacy identity
and native Locator functionality open. The CDJ prototype was rejected and removed
from production; both CDJ P1 findings remain blocking, including on exFAT where
tested atomic no-replace rename is unsupported. No filesystem success oracle was
weakened and no replacing fallback was admitted.
See the [current write ledger](rc-write-ledger.md#gap-001-and-gap-002--current-disposition-november26)
for triggers, current boundaries, compact evidence and required regression oracles.
The [RC results](rc-beta-results-2026-11-26.md) also record the generated manual-ACK
browser display defect, installer zombie refusal and provider-cache proof gap.
These current dispositions do not broaden the older acceptance or action grants.

## Omitted membership after a successful no-write Sync — November24 late evening

Confirmed actual follow-up: DUBSTEP gained Turtle Club (237720321); its current
negative observation is stereo PCM24/48kHz WAV, outside the stock export profile.
The full selected planner correctly found no native mutation, but the accepted
no-op saved only its catalog witness. The Mac shadow retained old full source
membership, so the next advisory comparison reported one playlist change forever.
This is distinct from the earlier629 omitted-artwork scope error.
A second route case matters on upgrade: the earlier no-op already renewed its
witness, so inventory reuse could bypass the still-old shadow. The catalog
shortcut now also requires matching selected full-source shadow fields. Generated
two-stage completion tests and the actual DUBSTEP saved-input guard cover this.

Acceptance must freshly verify the pinned mount, native catalogs/playback and
captured selected source epochs before conditionally replacing the exact old Mac
shadow's source/art/playlist comparison rows. Planning alone must not acknowledge
musical changes. Keep its device generation/commit time unchanged, preserve all
unselected baselines and refuse a superseded cache entity. This creates no device
write or media ownership. Later eligible additions, source/metadata/cover changes
must remain pending. Current fix/validation/install status belongs in HANDOFF;
actual read-only diagnosis is in `~/Library/Logs/Soundbox/noop-baseline-20261124/`.

## Persistent post-Sync status — November24 evening

Confirmed cause: source playlist manifests contain1546 linked source IDs, including
629 songs omitted from stock export. Artwork drift used that entire source set;
all629 omitted IDs with local images lacked exported art records and therefore
looked permanently dirty. The real production BoundArtCache reader plus bounded
current native catalogs reproduced exactly629 artwork changes. The earlier
manual audit considered only917 exported witness rows and missed this scope.

Artwork observation now intersects linked source IDs with actual shadow-source
track IDs plus exact-source/device witness exported members. Existing external
catalog observation keeps its own live-ID fence. Full source membership diff is
unchanged, and previously unarted exported songs still require Sync for a new
manual cover. Five real plan/commit regressions cover unsupported WAV/MP3/M4A art,
omitted-cover edits, exported-cover edits, witness-only exports and full-source
membership drift. The same read-only production replay changed629→0 with byte-
identical native catalogs and no device write. Broader final validation/install
status belongs in HANDOFF.

The separate generated stale BoundArtCache revision bug and one-poll caption
publication delay were also fixed in the interim9b package. They were not the
cause of629. Another generated full Sync confirmed the lost-link notice could
misdescribe an intentionally retired selected song; only pairs required by an
unselected binding now produce that notice. No blanket flag clearing or source-
format policy change was introduced. Diagnostic receipts are under
`~/Library/Logs/Soundbox/post-sync-status-20261124/`.

## Repeated omitted-source reads and artwork capacity — November24 evening

Confirmed: omission-bearing playlist Sync always forced full capture, while
bounded header misses and process-local negative facts allowed unchanged rejected
sources to hydrate/read repeatedly. Installed log diagnosis isolated the large
DAVERT source cost; the current cached binding exports one of 83 LIVE SETS tracks.
Implemented exact epoch/profile persistent negatives, bounded RF64/provider-header
retry and worker-only verified catalog no-op routing. Changed/unknown inputs and
actual catalog mutations retain full capture. Strict witness+shadow native hashes,
source/batch handoff fences, alias rejection and zero-open/no-target-write controls
cover the fast path. Real source wait/byte telemetry now appears in the footer.

Classic cached cover dimensions and generated pixel/native links are correct;
no mounted device was available. New/growing per-file ithmb performance capacity
is checked before mutation. Existing oversized no-growth/free-slot cases remain
usable. Larger archives need future segmentation; no device firmware hang cause
or physical throughput gain is claimed. See [evidence](performance-audit.md#rejected-source-sync-and-artwork-sizing--november24-evening).

## Minimal transaction and cover follow-up — November24

Confirmed generated regressions: repeated equal-audio sources could lose their
original DBID correspondence and manufacture duplicate exports; selected manual
art pending during capture could freeze the previous fallback; artwork-only
changes could leave linked playlists falsely clean. Candidate pools retain exact
source ownership, selected capture waits for its manual choice, and advisory
status observes current cover choices without granting write authority. Actual
MHIT/MHII links and every prepared pixel slice are checked in generated Sync.
Turn Up's local manual JPEG/prepared pixels are intact. Its reported physical
placeholder remains unobserved; no firmware-display root cause is asserted.

Delete previously compacted surviving artwork. It now prunes the small metadata
graph while preserving original pixel offsets/owners, with zero retained-pixel
IO in a 134 MB generated commit and rollback failures. Duplicate native playlist
IDs fail before ownership can collapse into an unsafe deletion plan.

Completed stock/dual transactions retained catalog/art/media rollback payloads.
Exact-owned payloads now retire after success or complete rollback, retaining
compact receipts and bounded pending recovery. Interrupted/unproved ownership
remains recoverable; no old archives are guessed safe or swept. Repeated private
native archive hashing now reuses first full verification only within a locked
operation and fresh complete local file/parent epochs. Source observations,
authority, constrained SQL, durable publication and readback remain guarded.
Completed later-generation dual rollback receipts also stop qualifying as
interrupted exports: the recognized complete-retirement marker plus completed
transaction state excludes them. A real generated rollback returns to clean
drift and no-op planning; executing or unknown markers retain recovery attention.
See [measurements and scope](performance-audit.md#minimal-native-and-ipod-transactions--november24-follow-up).

A separate existing cost remains after failure late in a dual commit, once its
inner stock save already published a Mac shadow: physical catalog rollback can
leave that disposable shadow stale. A generated late-manifest failure reproduced
clean drift followed by about 101 KB of artwork reconciliation on retry. This
is separate from completed-receipt classification, and no shadow restoration
rule was added without its own ownership proof. The private iPod IO audit receipt
records the reproduction; this lead remains open for a later focused update.
The older dual interrupted-generation lookup still enumerates recovery receipt
names independently of the new bounded cleanup index. Its cost is unmeasured;
retiring completed payloads does not constitute removing that legacy lookup.

## All native save paths and rapid tag ordering — November24

Parallel source/profile audits separated intention admission, native application,
fresh readback and durable acknowledgement across all accepted writers. Generated
profiles put repeated full-byte protection and pure plan/revision construction
ahead of Python-level atomic flush cost. Common changes overlap independent fresh
archive hashes, reuse only the immediate private capture's digest during copy
comparison, and avoid repeated pure scalar-row/revision/clock transformations.
Every fresh source/authority check, journal, constrained SQL, readback and durable
publication remains. [Measured scope and remaining costs](performance-audit.md#all-rekordbox-writers--november24-profiling)
include the much smaller complete large-song-move gain; no instant-save or
physical/live-source benchmark is claimed. Package status belongs in HANDOFF.

The tag controller previously blocked a second order gesture behind the first
save. Exact source/category BEFORE→AFTER chains now form a bounded durable FIFO;
controls stay under the pointer and older acknowledgements cannot replace the
latest projected order. External catalog changes stop new capture before a
broken chain can be staged. Held admission/ACK, repeated same-tag moves, multiple
categories, restart, source/restore and failure/publication retry regressions
cover this path. A real generated MainWindow drains four gestures without visible
order jumps. Structural tag edits retain their separate queue barrier.

Full-library readback remains fresh because a partial result lacks an exact
whole-source BEFORE correspondence. Large playlist JSON replay and survivor SQL
also remain measured leads. Removing those costs needs its own authority,
mutation and recovery proof; cached source truth or unguarded batched SQL is not
an accepted shortcut.

## Delivery checkpoints — reviewed November23

The broader fixes below shipped in personal 174,
`7a5cf06d3e00c8e332abd5b6d1d0d6463de4093afad003f475b60c570f797eba`,
installed November21. It includes the cleanup/approved sparkle B, wider
responsiveness work, selected iPod capture/quiet actions, source-edit coexistence,
immediate tag intentions, normalized creation and generic node/folder placement.
It also preserves authored regular-playlist order, persists song reposition
through the accepted membership composition, and includes the final BLUE/PWV6
3BAND presentation changes. The later mini-cue readiness delivery retains these
fixes. [HANDOFF](HANDOFF.md) records the current package/process identity,
fresh-state preservation and protected-retention evidence.

The 539-case cleanup integration scope and c53c's reconciled 5202-case checkpoint
are historical. The final waveform/pipeline proofs are focused November21 scopes;
the November23 wrap-up gate is recorded separately in HANDOFF. No historical
count here claims a fresh full-suite result for that wrap-up.
Dated source/frozen/
pending-install statements below retain their checkpoint meaning; they are not
current permission or a claim that those delivered fixes remain uninstalled.
The confirmed queued findings remain separate future work unless explicitly
marked implemented or delivered. This November23 document review reconciles
current source with dated evidence; it does not claim all listed P1/P2s fixed,
perform live reproductions or broaden source/device authority.

## QOL recheck — November23 after mini-cue delivery

A parallel audit of `dd27368` reproduced seven current issue families with
private generated/offscreen controls. Sonny subsequently authorized all seven
fixes. All seven shipped in signed personal175, runtime fingerprint
`762b27a79eb96dd1521884aedc3febdd8d72965e4842dac6a18c6486f5d6f96e`.
The complete5365-case gate and guarded install/runtime verification passed; source
publication status is recorded in HANDOFF. The initial audit did not exercise
native audible timing or
the real app; later synthetic Cocoa checks and passive installed-state proof are
recorded separately in HANDOFF.

That first QOL delivery's fingerprint/test count is a dated checkpoint. The
final restore-guard follow-up below and HANDOFF supersede its artifact identity
and release totals without changing the seven delivered outcomes.

The original audit confirmed two additional gaps, both fixed in build175:

- A source/decoder error clears the pending load in `PlayerBar._on_error`.
  Pressing enabled Play before the still-valid waveform completes restores the
  play intent but not its pending owner/target. Complete surface delivery then
  leaves the deck paused with zero Play calls. Normal pre-surface Play and a
  retry after surface completion each play once. Preserve the new request until
  complete readiness without recooking; newer Pause/Stop/source must still win.
- Ordinary automatic artwork publication updates the cache/browser but omits
  the matching open Info notification. A real generated Info stays `No artwork`
  after the image is accepted; its existing target-refresh path loads it. This
  is stale content after later acceptance, not a missing already-accepted cover
  on first show. Define a source/track-bound prepared-image handoff; do not turn
  delayed pop-in or an indefinite future-fetch wait into a first-frame fix.

The same pre-fix audit also reproduced five queued families: post-ready decoder refill
can outlive Pause; an old native poll can deliver its error after a fade loads a
new track; Artists Load/filtered Info can target stale or hidden songs; manual
Next/highlight/autoplay capture collapse duplicate occurrences; and bare artwork
keys can supply another library's cover for a reused numeric ID. The last probe
rechecks the first-show consumer only, not the older source-switch/delete proof.

Each family had controls, source hashes, fix boundaries and explicit
limits under `~/Library/Logs/Soundbox/qol-audit-20261123/summary.json` and its
referenced receipts/scripts. The nested Review-picker retarget lead remains
unconfirmed. Prioritize transport cancellation and exact action targets while
preserving complete art/waveform readiness, drafts and durable save ownership.

The delivered implementation separates requested transport intent from decoder observations,
fences reentrant native snapshots, and preserves retry readiness ownership.
Navigation binds the active visible browser, exact source/song and occurrence;
accepted-load callbacks commit the cursor after held fades. Artwork uses scoped
source/song ownership, prepared notifications and compatible-session handoffs.
Saved-owner adoption preserves existing covers/defaults and original bytes;
unproved legacy ownership is rejected before publication. Final validation and
actual installed identity belong in HANDOFF, not these source-review statements.

## Final wrap-up legacy-art restore follow-up — November23

Independent review found `_prepare_legacy_art_restore` supplementing a selected
old backup's missing song pins from the current installation's ownership bindings.
A reused logical ID could therefore assign unproved historical art to a current
song, even when both snapshots named the same library. The correction uses only
the selected backup's saved song pins and refuses missing historical ownership
before publication. The new full `restore_backup` regression requires every
synthetic current file to remain byte-identical on refusal; proved legacy and
stable-import restores retain their successful paths. The28-case backup/artwork
identity selection passed. Full-gate, package and installed-delivery status are
recorded separately in HANDOFF; this review performed no real-state restoration.

## Image-plugin lock cycle — November24 wrap-up follow-up

The fresh release gate exposed a production deadlock between a GUI pixmap decode
and a review-cover worker: Qt's image-plugin mutex and a Python QBuffer callback
waited on each other's GIL/mutex ownership. Review and byte-backed Info now share
a native-file QImageReader helper, preserving captured bytes, exact pixels and
scaling, cancellation and complete publication. Existing paths remain direct;
byte snapshots add bounded private scratch I/O. A deterministic old-path timeout,
replacement GUI-heartbeat control and 75 affected checks support the correction.
The new TIFF comparison fixture's own device-lifetime crash was separately fixed.
Independent source/lifetime review found no blocker. Full release and installed
status belong in [HANDOFF](HANDOFF.md); [UI evidence](ui-polish-audit.md) records
the measured costs and limits. No native waveform/source/device code changed.

## My Tag drag admission — November24 source correction

Dragging a My Tags label crossed the input threshold but never created a
platform drag. `desktop.trees._start_chip_drag` accepted only plain text or a
native-playlist MIME; the caller supplied tag-order MIME alone. Existing gesture
tests replaced that helper, masking its early return. The helper now explicitly
admits the tag-order type. A regression exercises the real label/threshold/helper
path through platform QDrag construction and exact MIME delivery, then verifies
the resulting order without assigning a tag. Source/catalog fencing and the
separately accepted native order writer remain unchanged. Validation and installed
status belong in [HANDOFF](HANDOFF.md); no real app/source input was automated.

## Stock Sync read costs — November24 independent audit

Read-only logs attribute 133.242 s of a 140.313 s stock plan to source preparation,
with 49 acquisition attempts/2.214 GB read for a later 3-copy/909-reuse commit. The
cloud-only inventory correction and its limits are in
[performance evidence](performance-audit.md#stock-sync-source-hydration--november24).
Independent review confirmed commit preflight still checks copies/rewrites with
their expected bytes; retained metadata-only inventory does not reacquire audio.

Sync prune still streams the expected owned media:
one logged 22-file/530.6 MB pass took 35.514 s; the latest 2-file/44.4 MB pass took 2.965 s.
Confirmed Delete's indexed-entity protocol has separate admission, so it does
not automatically replace these Sync checks.

A generated `soundfile.write` fixture using `format='WAVEX', subtype='PCM_24'`
also reproduced a negative-probe gap: the bounded header returned `None`, while
the full format check rejected PCM24 after acquisition. The source correction
recognizes only complete 40-byte extensible PCM/float framing with its standard
GUID and valid field relationships, proving the existing rejection without
reading audio. Unknown or malformed extensions still acquire normally; WAVEX
PCM16 remains outside the unchanged stock profile. A 512 MiB sparse fixture reads
at most 60 header bytes and plans without acquisition; rewriting to supported
ordinary WAV still reacquires. This generated proof does not identify the 13
acquisition basenames absent from the current shadow, or establish that a
particular live file uses WAVEX. No physical latency gain is claimed.

## Independent cleanliness review — November21 source follow-up

Three independent reviews rated pre-cleanup source cleanliness6.5/10 and7/10,
and build/runtime hygiene8/10. Installedc53c matched its source; no older bundle
was mapped by its running process. Dormant sync/media helpers nevertheless
remained inside its Python archive. Source now removes those four private
helpers, the unused artwork alias and dependency installer/non-SQLite packaging.
All23maintained directories have short notes reachable from the root README;
layout checks now enforce that navigation as well as guide length and presence.
Runtime V4 retirement used the verified one-time own-install scheduling receipt
conversion, preserving current V5 records and warm preparation reuse. That
completed conversion is not an ordinary startup/maintenance action to rerun.
These changes first shipped in d82c and remain in `7a5c`. At the d82c checkpoint,
the completed conversion preserved3278eligible warm hits at installation's retry
epoch and startup prepared0tasks. Canonical state and all6433records/217protected
JSONs matched that fresh snapshot. Current counts, installed identity and
retention remain in HANDOFF.

The major remaining organization debt is MainWindow's roughly10000-line shared
state/controller surface and the large iPod planners. Reducing a file by moving
methods alone would not resolve their coupling. Future extraction should assign
real responsibilities and preserve selection/drafts, complete readiness and
worker/state ownership. This pass does not justify a9/10 source rating or a
zero-dead-code guarantee. Exact findings and bounded proofs are under
`~/Library/Logs/Soundbox/cleanliness-review-20261121/`.

## Immediate source-write follow-up — November20

The candidate passed focused checks and was installed as personal174 after
Sonny quit the old app himself. Fresh guarded install/reopen, complete curation
preservation and package/native checks pass; exact evidence is in [HANDOFF](HANDOFF.md).

- `desktop.metadata_controller.MetadataController.schedule` retained an active
  two-second contention timer after source ownership released. The scheduler now
  promotes that timer on a fresh wake while preserving the measured native-owner
  and verification-retry deadlines. Two regressions in
  `tests/test_metadata_controller.py` drive actual idle/changed signals, next-turn
  admission and repeated wakes during native-owner refusal. The controller,
  background-pause and async-state modules passed50focused cases, including
  failed storage, exact ACK/retry, shutdown and saved paired intentions.
- `soundbox.rekordbox_playlist_store.PlaylistStore._apply` reconstructed its own
  freshly proved plan again when the journal first became visible. Preparation
  now seeds the existing one-entry semantic proof only after matching the exact
  proved before/after DB bytes and both XML payloads to their archived transfers.
  The private before-to-after DB transfer is checked too; after DB integrity is
  bracketed against the exact closed-writer standalone bytes. Every later guard still
  hashes all payloads and checks source identity, authority, apps and SQL. Cold
  instances reconstruct normally; changed records cannot borrow the seed.
  `tests/test_playlist_fresh_transition.py` faults all five transfers plus the
  post-integrity capture boundary before any source connection and requires
  one plan build on success;
  `tests/test_playlist_batches.py` retains cold-recovery, changed-payload,
  changed-journal, scope and closed-app controls. The15selected cases pass together;
  a further passing WAL-stage regression verifies checkpointed standalone bytes
  and retained WAL mode without another plan reconstruction.
- Generated encrypted TEMP rename measurements were0.4291–0.4318s with two plan
  builds,0.4322–0.4336s with bracketed proof seeding alone and0.0154–0.0164s with
  seeding plus the separate in-memory SQLCipher derivation reuse. The latter is about96% lower
  for this tiny generated DB; it is not a live-library or UI latency measurement.
  Isolate seeding with `native_cipher.key_connection(..., reuse=False)` and run
  `PlaylistStore.apply_with_transition` on the encrypted `SourcePlaylists` fixture.
- Complete tag/cue/metadata/smart readback remains a separate cost. A generated
  3298-track warm reader profile measured0.632s under cProfile, including0.286s in
  track normalization and0.236s in cue edit-state reconstruction. A scalar ORM
  projection experiment saved only20–60ms and was not integrated. Full fresh
  readback, source-writer serialization and durable ACK/recovery remain required.

## Native reader and prep handoff audit — November20 candidate

This section preserves the November20 candidate comparison. The reader changes
subsequently shipped and remain included in `7a5c`; current identity is in HANDOFF.
`soundbox.native_snapshot` shares only the accepted salt/KDF derivation with each
new private ORM engine, then closes its session, compiled statements and pool.
Reader failures retain their original exception even if cleanup also fails.
`rekordbox_db`, selected analysis context and CDJ capture use that owner. My Tag
links now read bounded raw scalar rows from the same fresh snapshot, retaining
offset-preserving timestamps, duplicate definitions, deleted endpoints and exact
selected IDs. No source data, cue revision, smart membership or freshness is cached.

Paired complete generated metadata reads used3298tracks,85smart plus one ordinary
playlist and9892tag links. Every round preserved exact complete Library values and
source DB bytes. Baseline median612.0ms versus candidate516.9ms is about15.5% lower;
the actual candidate helper measured531–551ms after warming. This is synthetic
fixture evidence, not live gesture latency. Eighty-three focused reader, helper,
selected CDJ/analysis, failure/retry and full prep-freezing cases pass. Private
receipts and self-contained benchmark inputs/scripts are under
`~/Library/Logs/Soundbox/code-speed-audit-20261120/`.

The prep-list GUI transfer cost remains unresolved. A fresh generated MainWindow control
with eight two-hour grids still encoded4,118,955bytes in49.7ms, decoded its GUI ACK
in53.9ms and reached a309.4ms heartbeat gap; immediate cue admission stayed0.64ms.
An ordered-record candidate reduced transfer work but omitted an exact GUI versus
canonical grid witness and an intervening mutable-grid fence. Its production
changes were removed completely. Private validation of canonical grids alone
cannot prove that a detached GUI grid is equal. A later bounded design needs
accepted immutable/revision-observed GUI witnesses, retaining all source, state,
record, operation, recovery and lifecycle fences. The ordinary full frozen patch
remains authoritative; two `test_state_prep_patch` regressions retain changed-grid
intentions and show that later caller mutation cannot alter frozen durable bytes.
Rejected timings are labeled unaccepted and are not a shipped speedup claim.

### Selected-grid control availability — November20 source follow-up

Attribution of the generated long-grid control found seven full230,400-row prep
validations on the GUI for one cue: one source-pump check and six availability
checks from three `_sync_grid` refreshes. Each walk cost53–55ms. The source candidate
now computes grid/BPM presentation reasons together once per refresh. Its prep
availability check validates every queue identity, header, cue, operation and
prepared request, plus every grid's outer list type/length and the complete
selected grid. Unselected grid row walks remain in ordinary edit admission and
the source pump. Source binding, errors, Analysis Lock and manual-BPM acceptance
still gate the controls. There is no persistent validation cache, immutable-grid
carrier, canonical format or persistence change.

The actual production route over the same generated isolated MainWindow workload
reduced maximum heartbeat gap313.7→100.4ms on the final source (an earlier source
round measured86.9ms); immediate cue placement measured0.65ms.
The complete4,118,955-byte ordinary patch still encoded in49.84ms and GUI-applied
in53.75ms; durable acknowledgement took3.185s. The earlier selected-projection
prototype's67.6ms gap and2.99s ACK are feasibility evidence only. Full-value frozen
carrier proof reduced handoff work but retained a326ms GUI gap and added261ms cold
grid freezing; it was not integrated. These are generated offscreen observations,
not real-library latency or a claim that remaining transfer/storage costs are fixed.

Six `tests/test_cue_gesture_hotpath.py` regressions exercise the actual MainWindow
refresh, selected in-place grid corruption, unrelated malformed headers/cues/
operations/requests, full admission/pump rejection and lock/binding/BPM/error
eligibility. Blocked load/shutdown/manual-grid controls skip BPM-specific reads
while retaining source-error precedence. `tests/test_prep_grid.py` compares native
snapshot eligibility and requires one shared general check. The affected49 focused
tests pass with no skips,
including authority separation, queued state and both full-patch grid-freezing
regressions. A separate128-case adjacent player/prep lifecycle run also passes.
Production measurements and reproducible generated script:
`~/Library/Logs/Soundbox/code-speed-audit-20261120/prep-availability-production.{py,json}`.
This is source evidence; installed identity remains in HANDOFF.

## Wide state/native pass — November20–21 source candidate

The separate per-file receipt `state-native-depth.json` under
`~/Library/Logs/Soundbox/wide-speed-audit-20261121/` now inventories103 state/native/
controller files and33,372lines, including15helpers absent from the first scoped
census. Explicit semantic-reviewed ranges cover11,707lines across all103files;
unlisted portions of larger files remain structural census only. This is not a
claim of full semantic coverage of every module. Hashes bind that scope to the
inspected source and distinguish later edits from installed6f.

`PilotGridStore._record` rebuilt the same pure grid recovery transformation on
every guard. One generated encrypted28,800-beat save constructed eight plans.
The source candidate retains one per-store proof only after a complete first
reconstruction and comparison of both output images, SQL rows and optional
contentFile metadata. Its key binds exact serialized authority and the complete
semantic journal; only the separately validated prepared/committed decision is
excluded. Every call still validates paths, marker, backup and all four payload
hashes and freshly reacquires any exact PCM endpoint. Cold owners reconstruct
independently. Before images are captured once for both hashing and reconstruction;
there is no unchecked second read, fresh-plan seed, retained plan or DB owner.

Three paired complete saves against the exact installed baseline measured
1136–1148ms versus303–306ms for28,800beats, medians1142.30→304.02ms (about73% lower).
The252-beat control measured22.47–23.36→14.43–16.58ms. Every SQL table remained
exactly unchanged for the file-only shift; every beat shifted exactly1ms and full
DAT/EXT/2EX hashes matched baseline/candidate. These are generated TEMP timings,
not live-library or physical-player acceptance. Reproducible baseline/current
script, code hashes and complete observations: `grid-plan-production-paired.{py,json}`.
Twenty-six grid-store cases pass, including process-loss/WAL recovery and seven
new warm/cold/payload/request/authority/decision/marker/endpoint/contentFile tests.
The full named prep recovery selection also passes252 cases in119.721s, with zero
skips; its scope includes actual cue/grid stores, shutdown, durable state commits,
pending cue overlays and domain-authority separation. Lint, affected engine types,
layout/links/instruction parity and diff checks pass. This is focused source proof,
not a new full release gate or installed runtime identity.

`playlist_retirement.legacy_flat_playlists` scanned every manifest file once per
selected playlist to locate optional pending-retirement rows. The source now
captures those candidate rows once per call, preserving their exact order,
every proof/ownership/path/size/hash condition and complete legacy fallback.
Empty selections retain zero traversal. Four lookup regressions and74 migration/
sync/name tests pass, including changed/foreign files, first-valid ordering,
failed/cancelled publication and repeated retry. Three exact installed6f versus
final-production pairs measured38.19–38.88→2.65–2.77ms for6433files/86playlists;
the25,000file/500playlist stress measured875.88–887.14→49.78–50.29ms. All returned
paths/rows match exactly. This is generated lookup evidence, not physical export
timing. Final production proof: `playlist-retirement-production-paired.{py,json}`;
the original `playlist-retirement-scan-proof.json` remains a private prototype.

Prep handoff and own-backup renderers remain private proposals. Worker-prepared
fresh publication leaves shrink the GUI merge54ms→0.03ms, but actual traced
heartbeat still reached114ms: caller encoding and worker JSON decoding can hold
the GIL consecutively. Per-record standard decoding did not establish an
additional robust benefit. Full actual intended grids and ordinary persistence
remain unchanged. A byte-identical own-record portable-backup renderer retained
fresh manifest and record captures/hashes and measured339–353→76–82ms for18.18MB;
the combined MainWindow prototype shortened first durable completion3.37→2.37s
but did not improve its worst GUI gap (102→109ms). Neither proposal is integrated,
and no responsiveness claim rests on moving work to a thread alone.

A separate remaining GUI cost is confirmed in `wave_conversion.acknowledge`,
called by `desktop.shared_imports`: the complete pending prep queue is validated
twice per conversion receipt. With eight unrelated two-hour grids, generated
one-receipt ACK cost102.7ms;16receipts cost1.643s and performed32full scans.
Original caller values remained unchanged. A later batch-wide pre/post validation
needs receipt/error-order, empty-input, selected identity, replay and lifecycle
regressions; it is a proposal only. No audio conversion, persistence or ACK policy
changed. Receipt: `wave-ack-queue-scans-proof.{py,json}`. The process/Trash/media/
worker helpers retain fresh authority and joined lifecycle rules; no audit invokes
real-app controls, source edits or physical devices.

An additional unmeasured read-only lead remains in `plan_grid_edit`: it decodes
before/after beats after transformation even for shift/downbeat, while only the
BPM SQL branch uses those variables. No further decoder change is implemented;
this observation is neither a measured speedup nor part of the frozen release.

## Active tracks

Approved sparkle B adds an8.2×9.6pt bright upper-right modifier with a1.8pt
row-background halo. A separate rendering check caught Base leaking through the
antialiased clip under opaque selected/custom panels; those panels now supply
their own background. Ordinary transparent panels retain Base. Focused Cocoa
pixel checks preserve icon body, complete label and actual selected/custom/
alternate row backgrounds. This presentation change adds no native write scope;
installed identity and user acceptance are recorded in HANDOFF.

| Track | Scope | Current status |
| --- | --- | --- |
| Writes/persistence | All native completion saves, curation pins, exact preference leaves, failure/retry and source ownership | Metadata/preferences, tag and playlist sparse admission/ACK work is implemented; remaining per-path costs and protocol limits stay explicit |
| Playback/artwork | Transport/load/gesture lifetimes, duplicate occurrences, image choices, modal dialogs and GUI I/O | Complete waveform/audio readiness, latest pending-load positioning and artwork-choice ownership are delivered; personal175 adds requested transport/refill cancellation, exact occurrence/source navigation and scoped artwork; other findings retain their individual disposition below |
| Devices/export/recovery | CDJ/stock/Rockbox admission, cancellation/eject, stale results and file/recovery ownership | Indexed Delete/cancellation passed de410 delivery; later identity/sidebar and selected export capture have separate HANDOFF status. Stock acknowledged-copy entity/claim/catalog barriers are implemented; final disposal and other CDJ/recovery gaps remain separately open. Physical acceptance stays separate |
| Browsing/editing | Selection/filter/sort, model resets, inline edits, menus and hidden preparation | Inline drafts/context targets, bulk tag selection and accepted nested folder placement are delivered; separate relink/adoption/artwork findings below remain queued |

## Connected workflow follow-up — November18

The installed9de3756 physical DNB export committed31new/2reused files, then
misclassified an optional folder/UUID association note as attention and displayed
the entire success/omission report. Export from Collection also left a hidden
native snapshot stale; the next action refused its old iTunesDB digest. Automated
coverage missed that joined real frontend/backend sequence. Publication stopped.

Source corrections now separate typed diagnostic notices from actual issues,
bound failure dialogs, refresh hidden native caches without navigation, and
preserve exact associations across separate exports and device-only Delete.
Bindings retain complete source occurrences and rendered labels separately from
the included iTunes subset, so intentional omissions are not perpetual additions.
Explicit Sync reevaluates eligibility; bounded reject-only WAV headers prevent
reacquiring unsupported payloads. Delete asks one short question before planning,
then renews proven surviving fast baselines after actual native readback.
The cheap Export/Sync header now consumes background metadata-only pending
detection. Cold witness and changed DB/art catalog observations converge through
one existing serialized view read; unchanged observations update only scalars.
At this checkpoint source and presenter integration was frozen for a fresh full
gate. Independent generated controls and old-path failures remain private; that
checkpoint's pending gate/install statement is historical. Actual connected
Export/Delete/Sync acceptance is separate from generated coverage.
See [current handoff](HANDOFF.md) for exact status and evidence. Sonny explicitly
requested those ordinary device writes/deletions; that does not authorize source
music changes, device erase, raw replay, restoration or live fault injection.

## Physical export follow-up — November18

The installedc9d1 physical test rejected Favorites before planning because a
selected32kHz MP3 retained a conservative CDJ conversion-policy refusal. Its
actual iTunes media check passes and read-only recovery/staging observations
show no replacement in progress. Source correction separates policy from actual
physical transition fences; no error-string bypass or source conversion occurs.
Generated stock/dual/Rockbox checkpoint controls retain active/alias/receipt,
later-transition and source/mount/canonical guards. XML/no-native-domain exports
retain their independent path.

Stock planning also acquired full excluded M4A containers before omitting them.
Full export and incremental addition now reject excluded suffixes before
acquisition/hydration, with old-source failing/new-source passing controls.
PCM24 WAV still receives actual header proof and stays outside iTunesDB; dual
generated commit preserves it and ALAC on the Rockbox side. This optimization
does NOT complete Classic AAC/ALAC/AIFF new-copy support: the application profile
is narrower than hardware support. Codec-aware native metadata, classification
versioning and retained Rockbox-only promotion remain a separate feature batch.

Legacy dual device Delete/Order also inherited CDJ-wide metadata waits. They now
use the selected durable checkpoint and exact confirmed manifest; missing-source
retained rows must equal that catalog, and deleting the last playlist does not
depend on conversion of a removed song.

Successful Cancel left a visible button and generated warning/completion dialogs.
The source correction keeps controls through actual worker/checkpoint join and
retires only that operation's controls, quietly. Actual failures and recovery
warnings remain visible. Maintained held-worker/checkpoint controls cover stock,
dual, recognized-catalog Sync and shared batch cancellation. Current release and
installed/physical acceptance status remain in HANDOFF.

### External-source transition probe

The separate later read-only audit confirmed a boundary mismatch for
selected media on another `/Volumes` source. The conversion scanner can queue a
conservative CDJ policy job there; the mutation store correctly refuses external
replacement, but the new read-only transition probe repeats its desktop-only
location restriction before observing physical evidence. A generated external
job demonstrates the refusal with zero filesystem-observation calls. The current
home-library NOXIOUS fix is unaffected. The narrow source correction removes
only the read-only external-location veto, retaining actual recovery/staging,
native/AppData separation, target overlap and fresh source-acquisition guards.
All19generated transition tests pass, including external source absence, actual
recovery evidence and source separation. External mutation remains prohibited.
No device/source experiment was performed; installed status stays in HANDOFF.

### Quiet actions, measured progress and new-file copy work

The physical Favorites export committed156included songs/4,178,375,080audio
bytes in the installed log; Sonny also saw the iPod syncing. The application
still displayed an unwanted plan question and a15%-to-done progress jump.
Normal Export/Sync/Apply Order now proceeds from the existing gesture, with
quiet routine completion. Initial destructive consent and actual attention remain.
Stock progress consumes checked entries, actual within-file transfer/readback
bytes, artwork/database/cleanup work and required joined final readback.

Generated plan→commit→unchanged-Sync measurement found six logical payload reads
during new-file commit: two original, two Mac snapshot and two device reads.
The scoped source change reduces this to four: original preflight/acquisition
remain, while one hashing snapshot copy and one published-FD device readback
replace the duplicate hash passes. New files publish exclusively before that
readback and remain unindexed until it succeeds; no existing file is overwritten.
Immediate receipts retain exact session/path/size/digest and live descriptor
ownership. Corruption, source replacement, late foreign occupants, cleanup claim/
restore races, short writes and cancellation have isolated negative controls.
Default copies and rewrites keep their earlier semantics. Unchanged retained
Sync still reads zero audio. More fresh descriptor checks make tiny generated
APFS commits slightly slower; reduced logical reads are not a measured physical
USB speedup. Current release validation/installed acceptance stays in HANDOFF.

The new helper's ownership ends after successful immediate receipt consumption.
A later database failure still reaches the previously queued stock/dual
path-based copied-media rollback. Reusing the retained generated foreign-inode
replacement control against the new source reconfirms that separate P1; it is
not fixed by safe cleanup before copy acknowledgement. Dual outer recovery-outcome
masking remains separate as well. Retain those receipts and require entity-bound
transaction rollback without reviving an expired copy receipt as authority.

## Selected iPod export checkpoint and quiet status — November18 source

The source implementation freezes durably saved selected effective metadata at
one ordered canonical checkpoint while bulk metadata is paused or running.
Selected conversion/locator/registration/structural/local-admission fences remain;
later ordinary edits cannot alter accepted output and later Sync sees them.
Stock/dual/Rockbox share the capture; generic USB retains its native CDJ barrier.
Legacy stock requests without source-bound correspondence ask for selection;
Rockbox managed-key Sync pins exact raw schema-2 manifest bytes/absence and asks
for selection if no managed key remains current. No historical source authority
is inferred from the device manifest.

Generated actual-controller controls cover paused/running backlog, current and
later ACKs, selected alias/conversion fences, mixed legacy/new wait queues,
source/restore/mount refusal and cancellation before/after capture. Read-only
checkpoint cancellation joins its owner and stops between manifest chunks and
selected path checks. Database-write and Quit drains remain unchanged. Warm
production-row capture measured about28ms for212selected songs and200ms for3,300;
these are isolated projection timings, not end-to-end export or device latency.
Routine metadata/preference ownership now stays quiet in the footer, with prepared
progress and Pause/Resume in PLAYLISTS controls; foreground/errors remain truthful.
The full release/install outcome belongs in HANDOFF, not these component checks.

Read-only installed-log inspection also found complete export failing with
`TypeError: Object of type set is not JSON serializable`: playlist exclusions
were copied directly into immutable JSON. Exact installed-bytecode generated
reproduction fails; the correction normalizes only typed membership maps to
sorted lists and restores detached private sets. Ordered occurrences, selected
generic-USB scope and full source-overlap paths remain. Actual stock/dual capture
regressions use a persisted exclusion generation. Invalid other musical objects
still refuse, without a generic JSON default or original mutation. The119-case
frontend/state/snapshot cohort passes; this is source proof, not a physical export.

## Export outcome integration review — November18 source

A dual plan could pass its worker but fail the required local custom-membership
save before commit. The failure presenter omitted the current batch target error;
the finished-result adapter then inferred success from an already-started plan.
The source correction records that exact failure before releasing presentation.
The maintained joined-result regression uses the real local save refusal/rollback
and batch collector: no commit worker or engine starts, the refused target fails,
and a later successful target retains its own complete result. Both scenarios
failed before the correction and pass afterward. The38-case export-entry/dialog
cohort passes; fresh full-gate/package/install status remains in HANDOFF. This
adds no source/device write scope and is not physical iPod acceptance.

The final engine seam review also found resync converted any playlist error
into `cancelled=True`, so the presenter hid a selected-cover refusal as Cancel.
The correction computes actual cancellation separately from the shared stop-for-
error-or-cancel cleanup gate. A real generated export/resync, canonical cover
replacement, presenter and batch control now preserve the specific error; actual
Cancel remains cancelled. Both retain source/copied audio and suppress pruning,
removed-key publication and sidecar cleanup. All115related controls pass; the
fresh complete release gate and actual installed identity remain in HANDOFF.

## Stuck stock Delete / device cancellation — November18

The user started deleting the connected iPod's Favorites playlist. The old
read-only plan hashed whole orphan audio before confirmation, with no bounded
cancel checkpoints; metadata status obscured that work. Delete has no source
metadata barrier, and unknown-to-Mac songs were not the cause. After the explicit
stop request, a complete canonical checkpoint and read-only descriptor check
preceded exact-process SIGTERM. Normal macOS eject succeeded without force.
The app was stopped and the device ejected; no agent device Delete was executed.
The earlier closed-app observation later became stale. The install guard found
8e5 running again with progressing metadata and preserved its newer checkpoint.

The installedde410 correction uses native indexed-file entity witnesses and exclusive
claimed disposal instead of audio scans. Device workers share the coordinator's
actual cancellation event. Generic exports retain honest resumable partial
manifests, Rockbox media loops stop between bounded reads, and source/catalog
wait cancellation preserves newer device/format owners and pending source edits.
Committed Delete cleanup has its own truthful cancelled outcome. Shared copy
checkpoints also exposed dual rollback requiring cancellation suppression; its
original-session recovery and durable outcome boundaries are now fenced. Native source
writers, permission profiles, player paths and database Quit drains are unchanged.
Focused isolated controls and the full4261test gate pass; package and actual
curated-state startup verification pass. Sonny then took control of the app;
remaining cleanup is terminal-only. Exact evidence/status remains in HANDOFF.

The later private production-assembly audit confirms seven controls for the
already queued refill/occurrence problems. Two Next presses during a held fade
also request B twice rather than advancing to C. Four generated current-source
rollback controls separately confirm that copied-media cleanup can remove an
external replacement (different inode with equal or different bytes, or modified
same inode). Original publication authority and an explicit descriptor budget
are required for its later fix; indexed Delete witnesses cannot mint that authority
after replacement. The copied-media ownership controls remain future-update findings. Personal175
subsequently fixes the held-fade occurrence navigation described at this checkpoint.

## FAT32 publication refusal — November18, corrective work

The installed shared-art correction's next physical Sync failed with
`Device temporary file changed before publication`. Read-only post-failure
catalog/pixel capture and the retained temporary prove it stopped at the first
`iTunesDB.before` backup, before plan journaling or native publication. iTunesDB,
ArtworkDB and all three ithmb files remain exact. Preserve newer Play Counts;
the user listened between captures. The live abandoned stage is evidence, not
permission for cleanup or recovery.

A generated, privately mounted FAT32 image reproduces the exact refusal in
write/copy/concatenate, manifest and CDJ publishers. Its open empty-file inode
changes when the first data cluster is allocated; the original check retained
that stale inode. Failure/cancellation cleanup has the same defect. The narrow
correction compares the current retained descriptor with the no-follow entry
through publication and cleanup. Parent/mount authority and byte verification
remain separate. FAT deleted-open files can still report one link, so link count
alone is insufficient. Real FAT32/exFAT regression coverage, copied full Sync
and later-phase rollback checks passed and the correction was installed8e5.
APFS copied-catalog proof did
not establish this boundary. Source/install and current checks stay in HANDOFF;
no physical device retry or replay has been performed by the agents.

## Connected-iPod Sync correction — November18

Sonny accepted installed19d1 local loading and playing cue creation/deletion,
then Sync on the connected iPod failed before confirmation. The actual native
catalog has two MHIT tracks explicitly referring to MHII107. One reference's
DBID differs from the artwork record's header owner, which is valid shared art;
the incremental renderer and final validator incorrectly assume a bijection.
The source correction preserves original record ownership, ordering, unknown
bytes and unselected pixels, splitting a selected changed cover into a separate
record. Shadow rows describe actual referring tracks independently of the
physical record's header owner. Missing or unsupported links still refuse
publication. The actual capture also exposed MHIT artwork sizes one byte below
the physical MHII source size; unchanged covers now retain those exact native
fields instead of normalizing them during a no-op.

A read-only mount/UUID-bound capture contains the current iTunesDB, ArtworkDB,
Play Counts and all three complete ithmb files. Full copied capture/materialize/
planning/commit/reopen/no-op coverage passes with the current 211 selected songs:
207 metadata records, 621 fields and 211 covers, no audio opens/copies. Planning
took 3.30s, TEMP commit 1.19s and repeated no-op planning 0.80s. All original
artwork prefixes, playback history and playlist memberships remain exact. The
unmatched 212th entry stays preserved with an honest remaining warning. A real
QtCore worker/TaskOwner run kept maximum planning heartbeat gap at16.39ms for a
10ms timer; it is not a compositor or audio-latency measurement. The installed
19d planner and old shadow loop independently fail their new controls. Prior
raw-library planning and mocked artwork paths had not established this path.
Private root: `critical-ipod-current-sync-audit-20261118/`. The actual device
remains untouched by these diagnostics. Current source/install and gate status
stay in [HANDOFF](HANDOFF.md).

The independent Rockbox audit also reproduced a hash/encode race at all three
cover sizes: source A is hashed, a replacement B is encoded under A's key, then
restoring exact A reuses B's self-consistent cached pixels. The source correction
hashes and encodes one stable captured buffer with one instability retry, keeps
the warm no-read path bound to device/inode/size/time, and invalidates the poisoned
v6 profile. Generated replacement, cancellation, legacy-cache and warm-reuse
controls pass; the three new regression methods reject the prior implementation.
No source audio or physical Rockbox device was accessed. Private proof and
validation receipts are in `critical-browsing-ux-audit-20261117/`.

A generated StockArtworkCache control separately replaced an image with another
of identical size/mtime: the prior source index incorrectly reused the old image
despite changed inode/ctime. Its source correction binds all five epoch fields,
drops legacy incomplete index rows, and captures one stable miss buffer for both
hashing and encoding. The unchanged warm no-read path remains.

The Rockbox phase-target and raw-source-boundary leads are also confirmed and
fixed in source. Original device sessions cross manifest reads, nested Sync,
publication, pruning and final cleanup; deferred engine/CLI/GUI cleanup carries
the original mount identity as pure data and checks it before traversal.
Descriptor-relative pruning cannot unlink a replacement volume after the last
path guard. Raw engine/CLI entry points now include catalog, hidden media,
analysis and native aliases in their source boundary. An empty GUI written-dir
set skips cleanup instead of triggering a recursive volume walk. Eighteen new
generated controls plus104 existing controls pass; prior code fails the new
adversarial scenarios. Only two generated XML fixture locations moved into the
existing source directory, preserving every oracle. These changes passed the
complete gate and guarded installation in [HANDOFF](HANDOFF.md); physical iPod
acceptance remains separate. The complete gate also corrected one public-core
fixture's declared catalog directory, preserving every original assertion.

## Additional confirmed follow-ups — November18 private proposals

All probes below use generated/private disposable state; none expands the frozen
shared-art release at that checkpoint. Prototypes remain private review material;
later implemented outcomes are explicitly identified below.

- A valid empty ArtworkDB with zero-length supported ithmb files hits a second
  empty-to-allocated inode assumption in `DeviceSession.write_verified_range`.
  Real private FAT32 catalog planning/commit reproduces one refusal per newly
  allocated file across Video and both signed Classic profiles. Nonempty ranges
  pass; failed attempts preserve old small catalogs but intentionally retain
  unreferenced appended pixels. The current connected iPod has nonempty files,
  so this does not explain its first-backup failure. A private candidate is
  separate from the frozen staging correction. Proof:
  `critical-ipod-current-sync-audit-20261118/device-staging-fat-ownership/empty-art-range-followup.{py,json}`.
- Dual rollback can downgrade a nested stock `recovery required` outcome to
  `rolled back`, including journal/adapter/UI claims, when stock ArtworkDB was
  published and its exact restore failed. Generated actual-method controls retain
  changed artwork and prove the contradictory success text. A private candidate
  passes ten required/unknown/complete nested/outer rollback and committed-success
  controls, preserving full exception chains and both journals. No shared change
  is applied; current device is stock-only. Proof/candidate:
  `critical-device-failure-outcome-audit-20261118/nested_stock_failure_status.{py,json}`
  and `nested_stock_status_private_candidate.json` in that private area.
- A held actual Import My Settings worker can overwrite a newer saved Global
  profile with the earlier USB import, and reset a newer draft on another
  currently selected USB. A generated TEMP StateRepository/control probe proves
  both promotions through actual callbacks; ordinary import succeeds and shutdown
  blocks obsolete promotion. Independently, normal import retires its owner but
  leaves Export/Eject disabled because action availability updates before
  `_exporting` clears; a later explicit refresh enables them. This is not proof
  of an indefinite hang. Both findings remain unapplied, separate from the six
  equal-baseline editor cases below. Proof:
  `critical-browsing-ux-audit-20261117/usb-late-global-import-ownership-proof-20261118.{py,json}`.
- Generic USB General, Category, Sort, Column, Color and My Settings can retain
  A's edited controls when equal saved baselines from B arrive. Actual Save
  buttons then admit A's changes through B's valid target guards. Refresh/older
  ACK can also erase newer drafts. A private owner-bound prototype passes14
  generated cases plus2 existing controls; prior code fails10of14. Unavailable
  choices, conflict affordances and global-import ordering remain under review.
  Proof: `critical-browsing-ux-audit-20261117/usb-equal-baseline-draft-ownership-proof-20261118.json`;
  prototype: `usb-draft-owner-candidate-20261118/` in that private root.
- Catalog Sync deferred behind a read-only device scan could strand its active
  batch after source change or cancellation. A private97-line proposal passes7
  real controller/lifecycle controls, preserving newer batches/unrelated owners,
  retaining the scan and producing one honest owned terminal result. That proposal
  was subsequently integrated with owned source/catalog wait cancellation in the
  de410 correction above. Maintained lifecycle/batch/format-owner controls retain
  newer operations; the later selected-capture route also covers mixed wait queues.
  Original reproduction and private proposal:
  `critical-ipod-current-sync-audit-20261118/catalog-deferred-batch-*`.
- Supported modern624-byte MHIT catalogs may use zero explicit artwork links
  and a unique MHII song-ID fallback. Unselected fallback covers can disappear
  during Sync or unrelated playlist deletion. Current iPod capture has no such
  art-bearing row. A private candidate passes39 generated signed commit/reopen,
  preservation and refusal controls across Video/two Classic profiles. Existing
  short0x104-header write refusal remains; firmware fallback is pinned-reader
  documented, not physically tested. Proof/proposal:
  `critical-ipod-current-sync-audit-20261118/legacy-zero-link-followup/`.
- An absent raw engine/CLI export folder can appear after the final exists check
  and be adopted by `mkdir(exist_ok=True)`, admitting writes to the replacement.
  This is separate from original mounted-root session preservation now shipped.
  Exclusive creation closes the reproduced injection; creation-to-first-pin
  authority still needs review. Proof:
  `critical-browsing-ux-audit-20261117/rockbox-new-root-admission-race-proof-20261118.json`.

November30 source-only reconciliation of the November18 proposals above:
`UsbDevicePages.set_snapshot` now resets each settings editor on a different
device and retains same-device drafts, so the original equal-baseline A→B
prototype is not evidence that those reset guards are still absent. Current
`dual_ipod` also retains an inner exception's `recovery required` outcome in
its failure set; do not reopen the original nested-outcome downgrade from this
diary alone. This read-only reconciliation adds no fresh test or hardware credit.
The independent late-failure disposable-shadow retry cost remains recorded above.

The dormant `_import_usb_my_settings` has no offered UI caller; its older late
promotion/availability findings do not require introducing that action. Current
`DeviceSession` still creates a requested export root with `exist_ok=True`
before first identity pin, and `write_verified_range` still compares the landed
entry with a prewrite inode. Those source observations retain the original raw
root-creation and empty-FAT-allocation boundaries for separate generated proofs.
Modern zero-explicit-link MHIT artwork preservation also retains its distinct
profile/acceptance work; ordinary explicit-link success does not certify it.

December1 USB-026 follow-up reproduced one current Global-save issue on an owned
synthetic MainWindow: a distinct Global My Settings profile saved durably while
a USB write was held, but reset the pending USB control to its older baseline.
Global comparison updates now use the existing draft-preserving path.77 affected
checks, seven Cocoa widget cases and the final strengthened offscreen case pass;
the latter uses independent USB/Global values and verifies both after ACK. The
separate failed-ACK→newer-return-to-baseline→Retry lead passes while observing
every publication: synchronous staging already protects it, so no ownership
rewrite was made. The two-input fix follows the earlier6558-case full gate and
does not claim another full gate, installation or physical USB acceptance.

## Reproduced follow-ups for later updates — November17

Five generated headless scenarios independently reproduce these scopes while the
stock Sync/cue release remains frozen. Private evidence is
`critical-browsing-ux-audit-20261117/frozen-gate-critical-qol-followups.json` and its
small generated script/observations. No real app/window/source/device activity.

- Manual/startup relink callbacks publish RAM and “Relinked” after a real isolated
  StateRepository refuses the save; canonical bytes stay unchanged and restart
  loses the apparent repair. Commit the exact proposed leaf before success.
- Manual Fix Links results carry only local ID→path and overwrite a newer saved
  relink; the existing startup expected-path control correctly refuses the same
  stale result. Bind source/track/old-path ownership through completion.
- Duplicate-add confirmation retains old IDs/list across native adoption or a
  source switch, then saves locally without a native append. Rebind/revalidate
  the modal's exact source, playlist UUID, adoption state and current membership.

These are confirmed queued findings, not changes in this release. Disposable
per-profile index overwrite remains only a cache-waste lead; no new playback
failure/reset defect was established in this audit.

Later read-only passes also recorded **unconfirmed static leads**, with bounded
TEMP-only reproduction recipes, outside the frozen stock/Eject release:

- Equal generic-USB settings' draft-ownership lead is now confirmed above, with
  actual save admission and a separate unapplied prototype/limitations record.
- Rockbox schema-2 phase helpers' root recapture lead is confirmed and corrected
  in the source candidate above, with generated publication/prune/caller controls.
- Rockbox derivative preparation's separate-open lead was confirmed and has
  the source correction described above. Stock RGB565 preparation already uses
  one captured data buffer and is excluded from that race.
- Raw engine/CLI Rockbox inputs' incomplete source boundary was confirmed and
  corrected above; generated overlap controls stop before device reads.

Private records: `generic-usb-draft-target-static-followup-20261117.json` and
`rockbox-sync-persistence-next-static-leads-20261117.json` under the source/recovery
audit area. The browser audit's `later-import-location-membership-fix-map-20261117.json`
maps the already reproduced relink/duplicate-add work to one durable selected-leaf
adapter and post-modal identity guards. These are later work, not current fixes
or newly granted native/device authority.

## Dated cue/Sync candidate findings — November17

Pending/install statements in this section describe their original rolling
checkpoints. Later accepted deliveries supersede those statuses; HANDOFF records
the current artifact. Preserve original failures and physical-acceptance limits.

Hardware acceptance of installed169a found an integration gap: the GUI recognized
the manually transferred native Favorites playlist, but immutable export capture
omitted its UUID and the real worker planner correctly refused the association.
Selected ID/UUID/deletion-state capture is now opt-in for stock Sync, with an
actual capture/materialize/planner regression. The existing raw-library proofs
and mocked planner tests had not covered that boundary. Focused controls pass;
the corrected source is not yet installed. Generic USB retains explicit Export.

The corrected binding review also reproduced an unknown-extra dirty-status gap:
equal labels and clean matched metadata/art could report no Sync needed despite
unmatched device entries and unsafe membership. The candidate includes those
entries in pending status, retaining the preservation warning and refusing guessed
membership changes. Binding/snapshot/catalog controls pass95cases.

Sonny then required immediately usable cue markers ahead of canonical ACK.
The candidate retains exact per-track overlays through stalled saves, A/B song
switches, older ACKs and explicit failure/retry. Durable intention still precedes
native publication. Focused controls pass144distinct cases. An actual native
playing/marker/held-ACK/Memory-preview control also passes; its near-target Hot
timing is command/readiness only. Full gate/install remain separate; see HANDOFF.

November17 next candidate: actual metadata publication reproduced unwanted
Collection navigation for stock, dual, Rockbox and generic USB pages. Pending
native-playlist deletion, local adoption and delayed first-load completion had
related escape paths. Navigation guards now retain the current live view, with
isolated controls for genuine current-playlist deletion/disconnect/source change.
This navigation release is installed as f502b7e9; Sonny verified that the iPod
page stays selected while saves finish. Exact identity/proof is in HANDOFF.

The parallel export audit also reproduced schema-2 Rockbox cover-only no-op and
retained-audio cover skipping. Source fixes keep artwork identity/policy separate
from media, with generated cancellation, conflict, shared-reference and no-audio-read
controls. The next source candidate expands existing-playlist Sync to supported metadata,
art and stock incremental membership, with stable playlist binding and no retained
audio reads. Video and Classic preserve separate observed catalog/art profiles;
Classic signing binds the actual per-mount USB ID. Cue admissions are ordered
and asynchronous. Full release/install/hardware acceptance remain separate from
component and private copied-catalog proofs; see HANDOFF.

The final Sync review independently reproduced a selected-cover race: replace
the cover after its worker plan finishes but before finished delivery, and the
old plan could still commit. The release was held before Cocoa. The selected
canonical-owner/policy fence now rejects changed selected artwork while allowing
unrelated cover/policy updates, without GUI image/file work. Forty-nine focused
controller/API and45existing artwork cases pass; full release/install are pending.
Private evidence: `critical-browsing-ux-audit-20261117/catalog-cover-choice-late-plan-reproduction.json`.

The final device review also reproduces manual Sync → Eject during finalization
→ another device reconnecting at the same path → old Sync success delivered to
the replacement. Actual worker/coordinator/retirement methods run over TEMP
metadata; physical inspection/eject boundaries alone are stubbed. The eb57260c
gate's4,004offscreen passes are retained, but its Cocoa phase was held for this
critical session/callback ownership correction. Fast idle Eject must retain its
joined-read behavior; terminal refresh completion and queued Eject must retain
their original mount identity and retire exactly once. Unrelated later findings
remain outside this release.

The narrow correction now passes502combined focused tests, including nine new
refresh and ten new Eject controls. Idle Eject waits for reader retirement/join;
its request and OS process pin the accepted mount session and unique owner.
Terminal refresh owns both reads; stale/shutdown/new-owner callbacks retire
without replay or replacement cache/progress/result mutation. Physical commit
truth remains explicit when a final refresh fails. Full gate/install are next.

| Finding and trigger | Consequence | Fix/validation status |
| --- | --- | --- |
| Own metadata ACK uses full library initialization | Repeated preparation, media/device/art work and slow backlog | Prepared snapshot publication implemented; exact saved import-time compatibility corrected after live conservative fallback |
| Collection/custom refresh unconditionally resets the model | Every ACK re-sorts/refilters rows and disrupts scrolling | Unchanged-row guard now covers these views; selection/filter/model-owner regression passes |
| Production tag-definition and smart-create callbacks call an unset loader | Native commit can succeed while local ACK fails | Shared complete default readback implemented; actual default-controller assembly regressions pass |
| Status-only wakes trigger analysis discovery; media scan rejects a new Library object | Repeated GUI inventory work and discarded format scans | Relevant-owner discovery filter and exact media inventory handoff implemented; synthetic changed-media/visibility regressions pass |
| Each scalar canonical save repeats record-directory/file checks | About0.51s GUI stall per save on6,433-record checkpoint | Fresh checks retained; sparse metadata commits now run on an ordered worker, reusing unchanged private record specifications; latest scratch median~0.125s |
| Import membership ACK resolves all media again; removal ACK saves twice/discovers devices | Avoidable repeated work after already verified commits | Compatible follow-up readback/publication and single durable removal ACK implemented; focused suites pass |
| Cache worker competes with Python model paint callbacks for the GIL | Cache-only scrolling gaps reach~148ms despite low GUI CPU | Production cache helper implemented; private Cocoa bounded-batch control reaches19.05ms with exact bytes. Combined source path retains measured cold/GC limits; complete release installed and accepted |
| Fresh native readback rebuilds the complete ORM graph in the GUI process | Worker still blocks Python paint callbacks during cue/ref parsing | Prewarmed read-only helper implemented with complete dataclass/source parity, joined retry and large-record compatibility; native writer/SQL/authority unchanged |
| Compatible refresh destroys/reseeds an active inline draft | Unrelated reorder loses typed text; same-order own ACK replaces text without a model reset | Exact source/song/field/occurrence preservation and copy recovery implemented;17 actual-typing/lifetime regressions plus complete3,753-case release pass; installed and accepted |

| Finding and trigger | Consequence | Fix/validation status |
| --- | --- | --- |
| Context-menu Edit can open another song after a model reset | Real offscreen menu/model/delegate reproduction: right-click A at row0, reset/sort puts B at row0 during the nested menu loop, then actual Edit action emits a title edit for B. `app.py` captures an ordinary QModelIndex and later trusts its row. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Capture source/track UUID/path/field/occurrence and revalidate/relocate on activation, or reject an obsolete target. A persistent index alone is insufficient across reset. |
| Manual seek/drag does not cancel queued auto-advance | Actual offscreen PlayerBar/fake deck: queue terminal callback, then seek700 or begin waveform drag; processing Qt still emits track_ended for the current song. Those gestures do not advance the guarded transport epoch. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Invalidate earlier terminal continuations on seek/drag while retaining ordinary end-of-track behavior and loaded-track identity. |
| Collection confirmation can hide a refreshed replacement | Actual source admission/hide methods: while confirming A's Collection removal, a same-source refresh replaces its numeric ID with a new UUID/path. Yes hides the replacement and cleans its disposable analysis. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Capture exact track/source identity before confirmation and reject changed scope before hide/cache mutation. Share the stable action binding with context-menu Edit. |
| An old waveform drag overrides newer transport commands | Actual production PlayerBar/WaveformBar with native construction disabled and fake deck: drag A, then Stop/Pause/error, then release resumes A. Loading paused B before release seeks B to A's20s position and starts B. No audio or source/device access. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Bind drag to source/transport epoch; cancel on newer load/stop/pause/error and reject obsolete release. Preserve ordinary drag audition/resume. |
| Common Export dialog polls forever after a terminal source error or pause | Actual multi-target export pump makes four repeated100ms polling passes for both a known metadata error and an explicit background pause, retaining the target and generic Waiting message. Its sibling direct-action paths already check the actionable source error. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Check the existing source-error helper before polling; stop/report the blocked batch, preserving source intentions and another device owner's progress. |
| Committed CDJ export is reported as uncommitted when cleanup fails | Actual second-generation TEMP export commits manifest/journal, then injected unlink denial in post-commit cleanup becomes a plain failure. Adapter reports committedFalse/recovery not needed, and desktop retains its old USB snapshot; exact recovery subsequently finishes cleanup. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Propagate committed-with-cleanup-attention through the existing committed-error contract, invalidate stale view and retain journal/recovery. |
| Artists context menu acts on an older selection | Real offscreen Artists tree: select A, right-click unselected B, trigger actual Open in Finder action; handler receives A. Add to Playlist uses the same wrongly captured IDs. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Use the clicked row/group when it is outside the existing selection; capture exact action identity before the nested menu loop. |
| Discard removes durable proof after a worker starts during confirmation | Actual playlist and tag-definition controllers plus TEMP StateRepository: the confirmation admits the head, Yes clears its queue while owned, fake native commit follows, and late completion publishes no ACK. Playlist exclusion remains; actual Library.resolve then hides a fresh native re-add, while the normal saved-proof ACK would retire that exclusion. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Capture reviewed source/queue before the modal; afterward recheck unchanged queue, source, closing/maintenance and physical/state ownership before durable discard. Refuse/reconfirm changed scope; hold no native lock during human confirmation. |
| XML source selection strands an accepted grid shift during debounce | Actual `GridEditController.request` accepts a shift with `grid_waiting=True` and no physical worker. `MainWindow._source_selection_reason` checks busy/checking but omits that logical ownership; direct `open_library` publishes another XML through the normal curation staging. After debounce, the missing original track makes `_start_probe` return, leaving one ready group, no worker/error and Quit indefinitely reporting Finishing saves. Native database selection already checks complete ownership. Private `xml-grid-source-switch` receipt/script uses no window/source/audio/device access. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Candidate correction adds complete tag-controller ownership to source selection, including queued cues/grid debounce, and retains the post-chooser guard. Actual grid/cue admission during the chooser now blocks parsing without queue loss; normal fake source acknowledgement releases admission. Source-selection16 and background-pause/refresh20 focused cases passed before the subsequently accepted delivery named at the start of this cell. |
| Backup/restore disables the UI before an invalid cancellation or cue/grid drain | Actual AnalysisWorker exposes a noncallable stop Event plus callable cancel; maintenance called the Event after closing admission, raising before its drain/save boundary. A separate bounded actual-method reproduction cancels the last analysis, retains its durable queued job and leaves an accepted cue waiting for analysis priority while maintenance waits for the cue. | Installed35f52167 (or prior accepted ca549), complete3,830-case gate and user acceptance; Candidate uses callable cancel before callable stop/interruption and refuses cue/grid logical holds before touching flags, UI, timers, source actors or canonical state. Actual cue/grid controls preserve FIFO and durable analysis intentions, drain through the ordinary fair source turn, then permit retry. Thirty focused admission/cancellation/source/pause cases passed before the subsequently accepted delivery named at the start of this cell. General arbitrary cancellation exceptions retain their prior policy. |

The previoused9db9fc/4caf9787 candidates failed actual scrolling. The ca5491fc
helper release then passed3,753cases and Sonny reported **Smooth**. The next
35f52167 QOL release was subsequently installed and accepted: **Looks good and still
smooth**, with resumed song updates and context-menu interaction. Its complete
bare gate passes3,830cases, zero skips/expected failures. See [HANDOFF](HANDOFF.md)
for current identity, guarded moving-progress curation verification and retention.
Queued findings below are separate from the accepted releases.

The wider November17 audit is evidence-driven, not a request to add features.
Static desktop inventory finds101 explicit synchronous `_save_state` call sites
across18 modules containing persistence calls; this is not101 distinct actions
or a timing claim. My Tags, tag definitions, playlists, prep, analysis, imports,
conversion, removal and adoption still need independently ordered durable ACKs.
The private completion inventory records each native callback and proposed
selected-leaf continuation; do not make synchronous bool APIs report queued
success. Exact UI preferences now have installed asynchronous routing, tested
with a held metadata commit, real navigation/scrollbar input, failure, newer RAM
values, restore fencing and explicit Quit retry. The complete3,753-case release is accepted.

## Confirmed critical findings — current disposition

The original queue retains its isolated failures as evidence. **Delivered** rows
refer to accepted earlier releases; **source fix** and **covered source** rows
describe bounded implementation evidence, with current delivery status in HANDOFF.
Rows without a covered disposition remain queued. An earlier release's acceptance
does not establish fixes for every row or authorize live reproduction.

| Priority | Finding | Production trigger and isolated evidence | Disposition / next fix scope |
| --- | --- | --- | --- |
| P2 | Explicit re-import keeps stale positive metadata cache | Real Collection file drop reuses the imported ID but leaves1s/88244-byte cache after the WAV becomes2s/176444 bytes. Positive values bypass the probe. | **November28 source50 fix:** explicit accepted imported IDs refresh via existing asynchronous observed probe; ordinary refresh remains zero-IO for complete caches.139 affected cases pass in121.464s plus pyflakes/review, preserving IDs/order/curation/membership/durability. Skipped duplicates/native-only IDs do not probe; native-bound Tracks stay source-owned. No SQL success/conversion/automatic policy or installed change. |
| P1 | Same-catalog duplicate track IDs mask an unrelated CDJ row | Structurally valid generated Classic IDs/entry IDs collide; read-only browse retains both raw rows. Ordinary selected update commits and silently drops masked source18 row. | **November28 source49 guard:** fresh write baselines require unique native IDs per firmware; browse and valid cross-firmware/source-ID duplicates remain allowed.135 affected cases pass in251.658s plus8 overlapping diagnostic/settings controls13.325s, pyflakes/catalog mypy/review. Refusal preserves every target file/entity/time and performs no source capture/catalog render. No repair/remapping/live/firmware acceptance claim. |
| P2 | Startup backfill combines different physical-file versions | Ordinary generated inject reads WAV1 duration, then replacement/rewrite/disappearance occurs before size read. Baseline records mixed or partial positive fields and reports successful repair; three cases fail. | **November28 source48 fix:** stage only missing fields under shared transient canonical/regular epoch and apply together after stability.182 affected cases pass in108.660s plus pyflakes/imports mypy/review. Complete typed positives stay zero-IO, positive legacy fields/error ordering stay unchanged and unproven, size-only skips headers and startup skips bookmarks. Fresh retry/mixed entries pass; no schema/source/audio authority or installed change. |
| P2 | Late import header facts survive same-path file replacement | Actual generated WAV probe finishes before replacement or same-inode/size/restored-mtime rewrite; joined publication persists old duration/size/bookmark and replaces Track. Three baseline cases fail, including a change inside the worker read. | **November28 source47 fix:** transient canonical/regular five-field epoch before/after worker probe and at joined staging; stale/missing/linked entries retain owners, healthy batch entries may finish.203 affected cases pass in129.266s plus pyflakes/imports mypy/review, including explicit same-ID durable re-import retry, optional bookmarks/unknown values and save order. No hash/audio/native authority, saved schema or automatic retry. Startup backfill has its separate source48 proof in the row above. |
| P2 | Folder import recreates a renamed/deleted local playlist | Actual table drop into Set holds expansion while enabled local organization durably renames/deletes Set; late completion recreates it and admits a fresh import. Four controlled real-task cases fail, including equal-name round trips/recreation. | **November28 source45 fix:** per-name RAM lineage plus logical source/repository/restore/adoption/lifecycle and exact-name ownership, checked through expansion and after duplicate confirmation before staging.113 affected cases pass in115.129s, including valid membership/tree/save/source-snapshot and failed-save controls; pyflakes/layout/review/configured engine types pass. Internal named-picker protection does not imply a current named-picker menu. Extra duplicate-confirmation ABA is controlled callback evidence, not actual modal input. No native SQL/schema/live/installed change. |
| P1 | Case/composition aliases hide surviving CDJ audio references | Actual playback resolves generated Classic case/NFD peer to owned canonical Plus audio; ordinary selected Delete commits then removes that audio. Two full survivor assertions fail. | **November27 source44 fix:** Python compares survival with conservative NFD/casefold keys and retains original physical names; Rust row retirement uses pinned NFC/lowercase.148 affected cases pass in249.901s plus renderer7+4+2, lint/types/layout/review. Exact requested removal and peer bytes/entities/raw rows remain proved. Already locked0.1.26 gains direct edges only. No universal Unicode/filesystem/firmware or GAP-001 closure claim. |
| P1 | Lexical CDJ audio aliases split survival identity | Audited generated Classic `Contents//…` reaches canonical Plus audio through actual playback. Successful changed export overwrites the peer; normal selected Delete removes it. Four pure dot/repeated fresh/known subcases also fail. | **November27 source43 fix:** shared Python lexical reference identity plus equivalent Rust retirement comparison; raw catalog strings and publication guards stay exact.144 affected cases pass in243.237s plus3 strengthened overlapping controls in8.794s; renderer7+4+2, lint/types/layout/reviews pass. Compiled repeated-separator proof, pure/Rust dot proof only. Source44 separately addresses audited case/Unicode retirement aliases; GAP-001 stays open. |
| P1 | Fix Links can select different audio by filename alone | `soundbox/imports.py:424–436` rejects a known-size mismatch only with multiple candidates. A missing123456-byte `Track.wav` accepted the sole same-name10-byte `OTHER SONG` file. Unregistered imports then play the wrong file; registered imports retain the old native path while incorrectly reporting success. Native DB is not silently rewritten by this callback. | **Covered current local-import source; November27 read-only reconciliation:** complete search requires independently saved valid audio SHA plus stable candidate hash/epoch; known size mismatch and symlinks refuse even sole-name candidates. Legacy name/size/duration matches stay suggestions without audio hashing. Existing `test_imports` proof/impostor/replacement cases and actual `test_import_relink_controller` refusal cases cover this trigger. No new fix/fresh execution; ordinary imports do not automatically gain prior SHA, and native Locator integration stays separate. |
| P1 | Optional root slash splits CDJ path ownership | Structurally valid generated Classic relative audio/analysis paths are admitted by read_library and prepare_playback and resolve the same assets as rooted Plus paths. Reservation keys differed; a successful changed export overwrote foreign audio. Six pure cases also fail. | **November27 source fix:** strip optional leading slash only in comparison keys before existing Unicode/case folding; preserve raw catalog strings.107 catalog/export/no-op/Delete/IO cases pass in219.546s with lint/types/review and matching-owner reuse controls. Source43 separately addresses the audited lexical aliases; no traversal/backslash/firmware or GAP-001 closure claim. |
| P1 | CDJ placement overwrites another firmware catalog's recording | Classic and Plus share an owned audio/analysis path with differing master/source owners. Last-wins reservation and known-path bypass admit a changed selected reexport over that path, even when catalog allocation correctly preserves unrelated identities. Two compiled generated successful commits fail exact foreign-audio survivor checks; six pure cases reproduce12 failures. | **November27 source fix:** sticky normalized ownership conflicts across both catalogs; known paths require unique matching audio+analysis owners. Separate unowned reservations preserve native first-drop reuse while blocking fresh overwrite; rejected known paths lose reuse exemption.104 catalog/compiled export/no-op/Delete/IO cases pass in215.439s with review/lint/types. Successful reexports preserve peer rows/full asset bytes/inode/mtime and deliver changed selected PCM to a distinct path. This is independent of the still-open concurrent-arrival/exFAT protocol. No live-device/installed acceptance. |
| P1 | Generic CDJ export can overwrite a concurrently created unrelated file | `cdj_transaction.commit` checks vacancy before copy, but `device_staging.py:86` publishes with replacing rename. In disposable USB/candidate directories, an external file arriving after the check was overwritten, commit succeeded and no backup retained it. No physical device was used. | Atomic no-replace for expected-absent leaves; exact baseline/identity protection for replacements and rollback. Audit other exporters sharing the primitive. |
| P1 | Startup misses independently admitted conversion/locator recovery | `desktop/tag_controller.py:331–341` omits both authority loaders from startup discovery despite journal dispatch supporting them. Each valid authority by itself resulted in zero recovery calls in an isolated production-assembly check. A pending journal may remain until later work. The current real library has other authorities; this is not evidence of its corruption. | **Covered current source; November27 read-only reconciliation:** startup discovery includes both exact authority loaders and runs before the native reader. Existing `test_prep_cues` cases cover each sole authority, six actual generated process-loss subcases, DELETE/WAL, idempotence, unknown journals and foreign/invalid permissions. The [archived handoff](archive/handoff-through-2026-11-28.md#active-source-safe-rc-follow-up) records the earlier47-test result; no new fix or fresh execution is claimed. The controlled reader and generated permissions do not establish installed/native-backend acceptance. |
| P1 | Conversion leaves logical bindings and metadata intentions at the old path | `media_conversion_jobs.acknowledge` originally updated imports after accepted conversion/Locator but left logical bindings, uncaptured metadata paths and provenance behind. A registered logical ID disappeared on refresh; a new FLAC import edited before conversion kept an unmatched old-path intention. Registered reimport separately omitted Locator completion. | **November28 source fix:** one exact-source ACK transfers selected bindings, uncaptured FIFO paths, complete origins/manual tokens and active curation pins. New immutable per-ID raw-before plan/receipt facts support distinct aliases; absent legacy proof stays guarded. Registered reimport joins independent Locator completion before ACK. Captured/frozen work settles unchanged, and new generation/derived/batch dispatch respects transition ownership through failed saves, Discard and receipt-only restart replay.283 affected cases and six overlapping lifecycle cases pass; the later restored-attention ordering correction passes60 affected cases with assertions unchanged. Actual generated alias/native-row preservation and a real disposable state-storage obstruction/cold replay are covered. No new SQL/profile/authority, live or installed acceptance. Compact exact hashes/commands: `reentry-review-20261128/conversion-composition-review.json` and `conversion-restored-attention-followup.json` under the SoundBox log root. |
| P1 | Old Fix Links completion overwrites a newer accepted link | Two isolated production callbacks applied in reverse completion order replaced the newer path with the older result; callback carries no expected-path/source/generation pin. | **Covered current local-import source; November27 read-only reconciliation:** chooser/worker capture binds original Library/source, repository/restore epoch, reviewed records and song/binding facts. Worker-owner and completeness checks precede staged exact-candidate recheck/save/publication; a newer record/song or source expires the old result. Existing actual-window canonical save/refusal/stale/source/restore/binding controls cover this trigger. No new code/fresh execution; native location repair remains independent. |
| P2 | Relink/Restore report success after canonical save failure | Isolated `_apply_relinks` and `_grave_restore_selected` mutate RAM, ignore `_save_state` returningFalse, then report Relinked/Restored success. Failed Restore also starts waveform preparation. | Local Relink's existing staged save-before-publication/refusal controls are covered by `test_import_relink_controller`; native Locator integration stays separate. November27 source-only Graveyard Restore stages selected owners and saves before publication; failure preserves exact owners/rows/selection/audition and starts no preparation.23 actual-window plus22 adjacent offscreen cases and3 Cocoa cases pass. No native source permission expands. |
| P2 | Late USB playback replaces a newer Collection choice | Actual `_load_usb_song`, `_open_track` and device-result completion methods in an isolated mock-deck test played the newer local song, then replaced it when the older USB request completed. Device identity checks do not order playback intents. | **November27 source fix:** PlayerBar load ownership is reserved after accepted preflight and carried through USB scan/preparation and internal fade. Newer loads/Stop invalidate it; rejected gestures do not. Fresh completion checks before errors/source/context, with USB context at accepted load only.90 affected navigation/player/device-wait/cue-overlay/legacy USB cases pass, including stale source/error/Stop, deferred snapshot retention and fade-playing intent with newer Pause override. Controlled preparation/silent-deck evidence; physical USB/audio/native acceptance remains separate. |
| P2 | Foreign-source conversion head stalls current-source work | Source selection omits native-analysis/media queues. Isolated production methods permitted A→B with a valid A media job; adding a valid B job then admitted no worker and repeatedly armed retry because the A head stayed first. No wrong-source SQL or loss occurred. | Define consistent source-switch admission/partition policy for both domains and retain foreign intentions without indefinitely blocking current-source work. |
| P2 | Folder import races completion of legacy playlist adoption | Folder expansion captures a legacy custom name; unification may finish before its callback. Isolated production methods then registered the song into a terminal hidden legacy custom bag without appending it to the adopted native playlist. Ordinary post-adoption drops are correctly routed. | **November27 source fix:** migration's existing wait gate includes pending import-task ownership through join/callback publication.57 affected cases pass, including running/finished-unretired holds, a production-shaped callback durably captured to TEMP canonical state, real registration/native membership completion and empty/cancelled resume. No migration activation, destination-remap or SQL/authority expansion is introduced. |
| P2 | Retained local menu creates hidden organization after adoption | Actual retained QAction opened before customs_done then activated after terminal adoption calls `_new_local_playlist` and saves Late Playlist only in the now-hidden local bag; native enqueue remains0 and terminal migration does nothing. This is another trigger of the adoption callback race above. | **November27 source fix:** retained actions/dialogs/inline callbacks bind opening library/source, repository/restore epoch and adoption; direct local commits refuse terminal adoption.49 affected organization/icon/columns/folder/registry cases pass with actual modal/editor, XML success and native-route controls. Folder-expansion adoption is covered in the preceding row; later local destination rename/Delete ownership has its separate source45 row. |
| P2 | Late load positioning/autoplay overrides newer transport intent | Actual PlayerBar with isolated fake backend and delayed manifest produced Play at0 then Seek375 for both initial autoplay modes. Follow-up controls show Stop and released Memory preview overridden by first-beat seek5s/restart, and released Hot/Memory positions30s overwritten even without autoplay. Held Hot also jumps. Untouched-load positioning remains correct. | **Delivered** in the complete-readiness pass and retained in `7a5c`: latest explicit positioning/Play/Pause/Stop and held/released cue intent survive late manifest/decoder/surface completion. Complete waveform readiness gates audible start; focused `test_player_gesture_freshness.py` controls cover both arrival orders, pending toggles, double-Space, errors/retry and stale tracks. The separate post-ready native-refill fix was subsequently delivered in personal175 below. |
| P2 | Pause fails to cancel a native decoder start still reporting paused | Actual fully prepared PlayerBar with a native-protocol fake: Play retains a paused snapshot during refill; second toggle sends Play again, and explicit Pause sends no backend pause. Refill then starts playing despite the newer UI pause. Stop control cancels correctly. Native source independently has a pending playRequested state below the startup threshold. This is command-dispatch proof, not native audible timing. | **Delivered** in personal175: PlayerBar tracks requested ordinary playback independently of transient decoder observations, so toggle/Pause cancel pending starts. `test_player_gesture_freshness.py` covers command ordering; native/Cocoa and Review transport controls retain fade/readiness behavior. This does not claim universal audible-timing parity. |
| P2 | Shortcut recorder consumes release of an already held cue | Genuine offscreen QApplication delivery through the actual MainWindow router and BindingDialog: hold mapped Session CUE or Hot1, open KeyboardPage capture, release inside recorder, then Cancel. Router holds and preview remain active/playing; explicit release_all stops them. Text-focus and ordinary-modal controls correctly release. No real audio/native SQL. | **November27 source fix:** Settings' KeyboardPage releases existing router holds before constructing the recorder/filter.49 affected keyboard/cue/jump/registry cases pass, including actual modal/filter ordering, Session CUE/Hot1, shared aliases, exclusive modifier/repeat capture, Cancel, real canonical refusal and ordinary modal release. This is source/offscreen evidence with a silent deck; native/input and installed acceptance remain separate. |
| P2 | Local hide/custom removal reports success after save failure | Actual local Collection-hide and legacy custom-removal methods with injected storage failure mutated RAM and reported Removed success; Collection hide also discarded disposable analysis. Independently guarded native-removal ACKs are unaffected. | **Covered source fixes; November27 read-only reconciliation:** Collection hide stages detached hidden/date owners, restores exact prior owners on canonical refusal and returns durable success before view/analysis cleanup; existing freshness tests cover lifecycle/pins, refusal and later unrelated hides. Legacy custom Remove separately saves detached membership/root before refresh (chunk8:27 offscreen plus2 Cocoa cases). Native removal ACK retains its independent durable presentation path; installed acceptance remains separate. No new implementation or fresh execution is claimed. |
| P1 | Ordinary folder Delete absorbs descendants added during confirmation | Initial baseline: ordinary-only folder controller captured no subtree envelope, then built a fresh recursive delete after the dialog. Isolated confirmation added child4000 to the original subtree; pending projection and native planner included that unconfirmed child. Existing regression covered only a smart subtree. | **Covered source fix:** ordinary folders capture exact subtree/node/membership semantics before confirmation and revalidate at renewal, admission, projection and native planning. `test_playlist_tree_delete.py` covers late children, changed membership/identity, newer queued edits, source/restore and large-folder capacity. Ordinary native multi-row clocks/capacity stay separate from smart-tree command caps. Current source validation and installed acceptance remain separate. |
| P2 | Artist Pictures rename reports acceptance after refusal | Actual default metadata controller rejected admission, leaving aliases/jobs unchanged, but catalog callback unconditionally reported success and renamed the dialog row. Its “rekordbox is never touched” text also contradicts the accepted shared-DB merge route. | **November27 source fix:** propagate durable admission/save outcome, retain rejected rows and distinguish accepted native pending work.27 affected alias/catalog/thumbnail cases pass. Separate modal opening-source ownership has seven generated controls; installed acceptance remains separate. |
| P2 | Multi-file import leaves an unsaved partial record after I/O failure | Actual import loop inserted the first file in RAM, then an explicit stat failure on the second escaped before save/jobs/rollback. An unrelated later save could persist that local-only partial import. | **November27 source fix:** Finder staging stays detached through validation and modal admission. A controlled second-file late-stat failure preserves exact RAM owners/canonical bytes and cannot leak through a later unrelated save; the handler now reports the I/O refusal. Nine affected error/refusal/Collection/legacy cases pass. Installed acceptance remains separate. |
| P2 | Late artwork fetch overwrites newer explicit removal | Actual one-shot worker and disposable real ArtCache: Fetch → Remove persisted blocked → old fetch completion persisted ok/manual, silently losing the newer removal. Generic fetch/URL/picker completion lacks the profile action's guard. | **Delivered** through `desktop.artwork_requests`, retained in `7a5c`: exact source/track/repository, current artwork selection and latest per-target token are checked after worker join. `test_artwork_requests.py` rejects a late result after block/removal, newer image, source replacement or restore generation. This does not solve the separate cross-source canonical artwork-key finding. |
| P2 | Restore does not drain accepted directory-import expansion | TEMP restore through actual TaskOwner/engine methods allowed a late folder callback to add an imported record and registration job to the freshly restored empty state. Normal shutdown finds all TaskOwners, while the maintenance barrier uses a narrower inventory. | **Covered current source; November27 read-only reconciliation:** backup/restore refuses `_import_tasks.pending` before maintenance/cancellation starts. TaskOwner retains finished-unretired expansion/probes through join and callback publication. Existing actual-window tests cover held expansion blocking both operations, real joined canonical import/backup/restore, post-restore exactness, fresh import and finished probe ownership. No new fix or fresh pass is claimed. |
| P2 | Native playback stalls on a very short remaining tail | Muted hidden Cocoa probe of the unchanged existing deck:150ms control reaches end;50ms/20ms tails remain paused after450ms; exact EOF emits no end; a23ms clip never starts. Static startup/EOF branches support the cause; observed duration is450ms, not a proven indefinite wait. | Handle decoder EOF below the4096-frame startup threshold and preserve one end event, seek cancellation and normal playback. |
| P2 | Failed import prevents verified Quit retention of its metadata dependency | Actual default controllers/TEMP canonical state: accepted metadata before native binding stays error-free after registration fails durably. Ordinary Quit cannot canonically retain both queues and never reaches its close continuation. Curation remains durable; initial status can show the import error. | **November27 source fix:** controller-owned proof accepts only a wholly failed/nonrecovering producer FIFO and exact current verified local dependencies for every uncaptured/unbound metadata row. Fresh canonical proof verifies both full queues, then rechecks runtime owners/pins; metadata rows/IDs/values stay unchanged.175 affected cases pass; final106 lifecycle/Quit/state/import cases pass after owner strengthening (overlapping coverage), with review/lint/layout. Runnable/independent/invalid/active/unretired cases refuse; native admission stays blocked. No native SQL/installed acceptance or general source-switch queue-policy claim. |
| P2 | Discarding import registration strands a dependent metadata edit | Actual default controllers and canonical TEMP state: metadata edited before registration, then Discard empties import jobs but leaves an uncaptured error-free metadata intention. Four pump passes plus Retry admit no worker; normal Quit keeps saying Finishing saves. Curation survives and manual reimport can recover. | **November27 source fix:** cancellation's single canonical save stages an actionable failure only for exact uncaptured/unbound dependencies without a surviving import or freshly projected native binding. Curation/IDs/values remain; failed saves restore the exact queue owner. Retry requires exact runnable reimport or verified native readiness; normal Quit verifies durable retention.100 affected cases pass with actual-window canonical controls, controlled prepared readback and genuine synthetic registration→durable promotion. The separate failed-producer Quit fix is recorded above; metadata SQL completion remains outside this cancellation chunk. |
| P2 | Retained Graveyard Restore/Delete acts on a newly published source | Controlled queued source-selection completion through real handlers/canonical known A/B partitions switches to B while A's menu is retained. Old Restore durably unhides B's reused ID1; old Delete durably queues B review. | **November27 source fix:** all menu actions share existing row-publication source/controller-generation/repository/restore ownership and lifecycle guards. Source round trip and18 action×owner/lifecycle controls refuse; compatible rebuilds, ordinary saves and current same-source Restore/Delete selection remain valid.82 affected plus11 legacy cases pass with lint/layout/review. Controlled QObject/real QAction evidence does not claim threaded source reads, real popup/native input or disposal; writer/permissions unchanged. |
| P2 | Retained Graveyard Load follows deleted rows or replacement songs | A playlist rename acknowledgement rebuilds Graveyard during an open menu, deleting the captured item; activating Load raises deleted-QTreeWidgetItem RuntimeError. Without a rebuild, source/native/UUID/path replacement can load the current reused ID. Actual-window controlled QAction baseline reproduces the item failure and seven refusal failures. | **November27 source fix:** capture detached clicked ID and existing track/source pins; shared guard refuses replacements before resolving. Compatible rebuilds and later selection preserve the clicked song, direct audition args remain exact.60 Graveyard/browser-menu/readiness cases pass with lint/review. First real-popup fixture attempt exits139/no report/zero credit; established controlled-menu fixtures preserve all oracles. Native-menu/audio/installed acceptance is separate. |
| P2 | Graveyard disposal history crosses source scopes | Actual source-partition staging plus offscreen UI: A's disposal of numericID1 hides unrelated known-source B's hidden ID1 from Graveyard, despite distinct UUID/path. Global disposal records lack source identity. No audio is removed, but B cannot be selected for normal Restore. | **November27 source fix:** new compact records use distinct source/song-bound keys and one shared row/controller matcher. Canonical/raw paths remain distinct; known-scope pins cover absent originals, scoped UUID-less absence stays separate, and unknown formats cannot become legacy.114 affected Graveyard/removal/source-scope/recovery cases pass, including actual known A→B partitions, two receipts plus untouched legacy, raw alias validation, old active-plan compatibility and pending ambiguous historical ACK. No legacy attribution, authority/SQL change or installed acceptance; review existing ambiguous history before delivery. |
| P1 | Removal rollback can overwrite new unrelated audio | Initial baseline: actual RemovalStore.apply against generated encrypted TEMP DB/audio replaces another song arriving between the absent-path check and rollback rename, reports rolled-back and retires its journal. | **Bounded source recovery fixes:** original parent/entity and restored-byte proofs cover this baseline and later cold/resource cases, as recorded in the RC ownership section. Final claim retirement and broader legacy ownership remain open in the [write ledger](rc-write-ledger.md); the removal family is not certified. |
| P2 | Full backup omits historical Graveyard identities | Actual TEMP full-ZIP roundtrip retains the hidden flag but omits the separate graveyard-identities path/UUID/display archive. After native row removal, the restored song has no verified file path. Same-directory tests mask the omission by retaining the old archive. | Include bounded source-bound history in full snapshot/restore validation without exporting native DB/audio/authority. |
| P2 | Old native poll error fails a newly loaded song | Actual NativeDeckBackend poll with mock native API: old fade completion reentrantly loads B, then the same poll emits A's decoder error and marks B failed. No audio/native probe. | **Delivered** in personal175: source-command and poll epochs retire the remainder of a reentrant old snapshot. `test_native_deck.py` covers every signal boundary, nested polls and current-source error delivery. |
| P2 | Native-analysis completion memo crosses library identity | Actual owned controller fixture publishes A, then accepted source switch to B with same logicalID/audio digest but different DB/library/UUID suppresses B's independent publication. Clearing only the global memo admits the exact B job. No wrong-source SQL occurs, but B stays local-only. | **November27 source fix:** discovery and canonical completion key the memo by source/library/local/native-ID/UUID/profile, with full result digest as value. Legacy entries remain untouched and uninterpreted.101 affected queue/readback/WAV/CBR/recovery cases pass, including persisted cross-source admission/completion, same-identity fresh-reader/no-save, each scope component and process-loss recovery. No authority, source SQL or live-state/version migration changed; installed acceptance remains separate. |
| P1 | Truncated relink scan mistakes a partial match for unique audio | Actual capped index on two TEMP files: cap1 returns only same-size Other song.wav, while the complete scan finds Wanted.wav. Production's200,000-entry cap silently returns partial candidates without completeness status. | **Covered current source; November27 read-only reconciliation:** `_index` reports incomplete at its200,000-entry cap or I/O failure, and `find_moved` refuses partial evidence. Complete searches require saved-content SHA proof; legacy name/size matches stay suggestions. Existing generated capped/unreadable/renamed-file/impostor tests and the actual controller's incomplete-result refusal cover this trigger. No new implementation or fresh execution is claimed; native locator integration remains separate. |
| P1 | Per-track artwork crosses source identity and loses curation | Actual source-switch admission/curation plus real TEMP ArtCache: otherwise-empty A→B with reused numericID1 and different UUID shows A's manual cover on B. Actual Remove on B deletes A's canonical image; switching back to A leaves it blocked without its manual cover. Cache keys omit source identity. | **Delivered** in personal175: `artwork_identity.py` scopes track covers/blocks to source and verified song ownership; guarded saved-owner adoption preserves original curation/defaults. `test_artwork_identity.py` covers reused IDs/paths, source ABA and legacy ownership refusal. |
| P2 | Autoplay order follows reused numeric IDs into another source | Actual MainWindow methods: play A1 with captured order1,2, select idle source B with different UUIDs/paths, then A1's EOF opens B2. Playback and captured order survive the admitted source switch without an exact source pin. | **Delivered** in personal175: captured playback orders bind source and complete song identity; source replacement invalidates advance, while accepted-load callbacks commit the cursor. `test_playback_navigation.py` covers source switches, canceled/held loads and exact occurrence ownership. |
| P2 | Manual Next gets trapped on duplicate playlist occurrences | Actual MainWindow relative navigation on rendered[A,A,B,C] loads[A,A,A] across three Next commands because each request finds the first A with `order.index`. Automatic Down already retains its numeric occurrence. | **Delivered** in personal175: immutable browser occurrence tokens and requested/committed cursors preserve duplicate positions through Next/highlight/autoplay, including rapid navigation during held fades. `test_playback_navigation.py` retains supplied-order and canceled-load controls. |
| P3 | Right/middle waveform clicks alter playback and zoom | Genuine synthetic RightButton/MiddleButton QMouseEvents on actual WaveformBar hard-pause, seek20s and resume a fake deck; right/middle plus also changes zoom92→128. | **November27 source fix:** press/release reject secondary buttons before zoom/drag state. Three actual-event regressions reproduce12 failing subcases and now pass, including preservation of a held left origin/preview through secondary presses/releases.35 affected gesture and existing legacy left-drag/overview/zoom cases pass. Silent deck/offscreen source evidence only; native/Cocoa and installed acceptance remain separate. |
| P2 | Deferred Eject can target a replacement device | Actual `_eject` plus Qt finished/resume: original mount identity11/A is replaced by22/B at the same path; the deferred callback invokes macOS eject for B. OS eject is mocked; no physical volume is touched. | **Delivered** in the mount-owned lifecycle correction above: captured session/owner survive deferral and OS completion; replaced mounts retire only the old request. `test_eject_session_ownership.py` covers queued same-path remount, stale process success and preservation of newer owners. This does not claim physical eject stress acceptance. |
| P3 | Search/header sort drops still-visible multi-selection | Actual TrackModel/reset and MainWindow reseating reduce selected[A,C] to[A] after sort; a query matching every row likewise reduces[B,C] to[B]. | **Delivered** in the responsiveness pass, retained in `7a5c`: sorting remaps persistent occurrence indexes, unchanged search preserves its projection, and membership-changing filtering restores surviving selections/current/viewport. `test_model.py` and `test_browser_readiness.py` cover repeated row objects, multiple selections and filtered-out rows. |
| P3 | UI-preference saves claim song-edit status ownership | Real held canonical preference ACK for device_views/stock_ipod_models reserves the tag state token and displays Saving song details; Ready can briefly replace it while background pause remains suppressed. The held-ACK test-isolation proof identifies the exact preference owner. Existing presentation design, separate from the current cue correction. | **Delivered** quiet status separates `TagController.footer_status_text` from lifecycle busy ownership, while ordered preference commits and error/retry/Quit interlocks remain. This is a presentation correction, not permission to skip durable preference publication. |
| P2 | Artists Load and filtered Info use the wrong visible context | Actual configurable Load with Artists B selected calls ordinary table `_play_row` and loads stale A through a fake load. Separately, filtering Artists to hide its current B leaves actual Track Info opening hidden B. No native/audio access. | **Delivered** in personal175: Load and Track Info use the active visible Artists selection and reject hidden stale rows; USB keeps its separate bound route. Actual MainWindow/Artists regressions are in `test_playback_navigation.py` and `test_track_info_selection.py`. |
| P1 | Stock-iPod export rollback deletes a foreign replacement | Initial baseline: actual two-song generated TEMP stock export verifies its new copy at inode294; a simulated external atomic replacement installs other audio at inode295 before a later database-write failure. Rollback unlinks that new foreign recording and reports rolled back. Source audio/native DB remain exact. | **Covered source fix:** capture inside the live verified receipt and exact claim/catalog barriers reject replacement/adoption. Final claim-disposal and other GAP-001 siblings retain their separate status in the [write ledger](rc-write-ledger.md); the path-only trigger is historical. |

November18 later-only controls extend this existing ownership family without
adding a duplicate P1. A valid external native generation can adopt an unchanged
acknowledged stock copy: SoundBox detects catalog drift and preserves that catalog,
but compensation still unlinks its newly referenced audio. Original file identity
alone is therefore insufficient; rollback deletion also needs the exact current
native/reference baseline. A separate CDJ control installs different audio after
whole-set recovery preflight but before backup restore; replacing rename overwrites
it and retires the journal. Both controls use generated TEMP transactions only.
At that November18 checkpoint, the proposed first stock stop-loss was not in the
candidate. Later source work implements verified-copy ownership and catalog
barriers, with replacement/adoption/claim-arrival regressions. The initial CDJ
publication/recovery trigger remains open; see the current write ledger for its
portable protocol hold and the separate static final-unlink stock lead.
Compact evidence:`critical-device-failure-outcome-audit-20261118/`
`acknowledged-copy-future-audit/later-transaction-ownership-scope.json`.

Entries marked source-fixed or covered retain their stated bounded validation;
remaining open findings need separate validated work. None authorizes live reproduction.
The historical November17 shortcut-recorder private prototype was never applied
to that frozen source or installed. Its pending-source status is superseded by
November27's ordinary source edit/regressions in the row above; no private runtime
loader or source overlay was revived. The old private diff/receipt names were
`keyboard-recorder-release-future-candidate-20261117.diff` and
`keyboard-recorder-release-private-prototype-20261117.json`. Those historical
paths grant no execution or retention authority. The prep-delta prototype remains separate. The earlier private player-intent
candidate passed eleven focused groups plus six unchanged
gesture/EOF cases; its baseline reproduces14failing subcases. It covers delayed
manifest commands and native-refill command cancellation with silent backends,
not audible/native readiness timing. Pre-duration/sample-rate commands still
needed native proof at that checkpoint. Exact candidate/validation remain under
the source/recovery audit's `player-intent-prototype-20261117/`; that prototype
alone implied no source application. The later complete-readiness delivery superseded its pending-load status;
personal175 subsequently delivered the separate requested-intent/refill correction
with generated and native/Cocoa controls described above.
The preserved cursor31 checkpoint has no active conversion job or registered
FLAC/AIFF binding (one existing failed MP3 job remains), so the codec-rebinding
finding is not a current metadata-rollout blocker. Import/relink/restore proofs
and a proposed strict-size patch are retained under private logs
`critical-import-persistence-audit-20261117/`; the bounded export receipt is under
`critical-write-audit-20261117/`. Generated synthetic payloads were removed.

## USB view-state follow-up — November18 method controls

The earlier full-tree/all-device state-capture lead now has counted production-
method proof. `UsbDevicePages._remember_view` queries expansion for every
materialized row:320and1280rows produce320and1280queries. Its assembled
`CdjDeviceMixin._save_device_views` callback also deep-copies untouched devices'
saved state. This confirms repeated GUI work, not its elapsed latency.

A separate deferred-restore owner gap is also reproduced in actual methods:
snapshot restoration queues scroll from stateA; newer expansion replaces it
with stateB, then newer scroll saves17inB. The old same-device callback restores
viewport80while the saved value stays17. Untouched, scroll-only and switched-
device controls preserve their expected values. No QApplication, widgets,
windows, media or hardware IO were used; actual Qt event timing/incidence is
unmeasured. Later fixes should publish only the changed device state and bind
queued restoration to the current view/gesture generation or state owner.
Private evidence:`critical-browsing-ux-audit-20261117/`
`frozen-e8f-gui-followup-20261118.{py,json}`. The frozen iPod candidate is unchanged;
these are separately queued findings, not release blockers or shipped fixes.

## Deferred source-review leads — November18 inventory

The November18 post-freeze reviews retained additional UNCONFIRMED recipes:
direct USB settings-save
mount pin across source waits; explicit CDJ recovery overlap inventory; stock/dual
cleanup/shadow warning loss and local-ACK refusal mislabeled complete; raw-ID track
MIME rebinding; local Add/storage failure and sidebar rename/adoption. The shortcut
recorder held-release lead now has a genuine event-delivery reproduction above.
Source hashes and generated-only
recipes are in current HANDOFF's private audit roots. None blocks the accepted
release or grants new live tests. No timing claim is inferred from static loops.

That classification belongs to the November18 checkpoint. Later local Add,
organization/adoption, import and recorder dispositions appear in the current
findings table and dated source record; do not reopen them from this old list.
The remaining recipes have no additional reproduction or fix claim here.

New source-hashed unconfirmed leads are retained privately: sidebar rename drafts
still use a separate delegate; common Export selection rebinds native numeric IDs
without UUID capture; cold manual metadata enqueue still derives whole-library
origin/registry context. Do not claim these fixed by current helper/ACK work.
The initially static empty-folder deletion lead subsequently received the bounded
source coverage recorded in the folder-Delete row above; installed acceptance
remains separate.

The previously listed waveform, duplicate-navigation and Discard leads now have
isolated runtime reproductions above. The manifest-stat lead is also reproduced,
but its production boundary is narrower and stays separate below.

## Confirmed defensive freshness gap

Actual generated legacy and record-store StateRepository cases allow engine-only
writer B to publish after A's real StateArea.publish and before A records its
post-save identity. A records B's identity with its own older private document;
current_commit and selected-value verification accept that stale private state,
and A's next small commit_patch silently overwrites B. Both journals retire.
Normal same-process serialized writers are correctly detected/preserved, and the
application's instance lock prevents two normal app processes. The reproduction
bypasses that entrypoint through an external engine writer; it does not establish
ordinary two-app data loss. Exact-byte/epoch proof after publication is the narrow
defensive fix. Private script/receipt/proposal are under
`critical-state-publication-audit-20261117/`; no production change was applied at
that audit baseline. The later STATE-012 source fix verifies published bytes and
invalidates stale private identity, as recorded above and in HANDOFF.

## Foreign-work source switching — November28 read-only decision draft

This draft preserves the original alternatives. The later December1 source
implementation now drains accepted selected-library publication before departure,
retains foreign queues unchanged and schedules matching selected-library work.
Source/library/repository identity and physical-path ownership remain guarded;
foreign Quit custody needs its exact fresh checkpoint. See PREP-015 and HANDOFF
for source validation and separate runtime acceptance. The historical unresolved
policy statements below do not override that implementation or grant new writes.

The confirmed media stall is not the same behavior as native-analysis handling.
`MediaConversionController.pump` picks the first error-free global row, then
schedules again when its source/library differs from the selected library.
`NativeAnalysisController.pump` also selects before checking source, but marks
the foreign selected row with an identity error and does not issue wrong-source
SQL. No fresh execution or broader loss is claimed by this reconciliation.

These settings queues are global: `source_truth._SCOPED_SETTINGS` partitions
organization/presentation/unification, not media/native/local-analysis jobs.
`MainWindow._source_selection_reason` inventories several saved edit domains but
omits those queues. It already checks active source ownership and directory-import
TaskOwners through retirement. A path-only same-source refresh is not proof of the same
native library identity if the database at that path is replaced.

Two coherent directions need a return-time product decision:

| Policy | Bounded implementation direction | Required additional handling |
| --- | --- | --- |
| Finish accepted work before leaving its library | Include these saved domains in departure admission, preserving genuine same-source refresh and return-to-original recovery. | Existing mixed-source backlogs still need recovery; malformed/failed/prepared jobs and same-path changed library identity cannot be hidden or discarded. |
| Park other libraries' work while the selected library progresses | Choose eligible matching-source jobs without rewriting stored order/IDs; preserve existing eligible ordering/dependency rules and shared worker/ACK ownership. | Discovery and validation must agree with scheduling. Native analysis currently deduplicates globally by local ID; conversion deduplicates by physical path. Filtering only the pump is incomplete. |

One physical audio path retains one conversion owner. Do not create independent
per-source transformations of the same original or update an unselected library's
locator under the selected library's authority. Local-ID reuse, shared files and
pending conversion/locator ACKs need an explicit ownership/recovery contract before
partitioning. The earlier conversion controller test-wait timeouts and selected
metadata/origin/raw-alias ACK defects were subsequently resolved within their
existing source domain. That does not resolve this global foreign-work policy
choice. This design draft changes no scheduling or capability.

Required generated proof: actual chooser/direct source selection and canonical
queue preservation; existing foreign backlog and return to its source; same-source
refresh and same-path changed native identity; malformed/failed jobs, active and
finished-unretired owners, prepared receipts, failed saves and restart. Scheduling
also needs matching-source progress with foreign rows/errors/IDs unchanged,
within-source eligible ordering/dependencies, reused IDs, shared paths and exact-library/profile
refusal. Reuse `test_source_selection`, `test_media_conversion_controller` and
`test_native_analysis_controller`, including mixed WAV/CBR FIFO, failed-song
continuation and exact receipt replay. Ready native-analysis rows may already
progress ahead of detection-blocked rows; preserve that proved exception rather
than imposing a new strict FIFO. No implementation/policy change is made
as part of this read-only draft; no automatic foreign-library write or intention discard is
an acceptable shortcut.

## Open performance follow-ups

- Real isolated MainWindow/PrepStateLane/StateCommitter controls confirm deferred
  cue admission still encodes and GUI-ACK decodes the complete pending prep list.
  Generated eight two-hour grids (230,400rows/4.12MB) cause52.35ms GUI encode,
  49.16ms GUI decode and296.81ms maximum heartbeat gap; sixteen/8.24MB cause
  108.23/97.10ms and583.27ms. Zero-grid control is0.04/0.06ms and13.80ms.
  Cue marker admission itself stays~0.62ms and every operation becomes durable.
  This stress proof does not establish such a queue in current AppData. Canonical
  storage already separates jobs into stable-ID records; reuse it through an
  ordered-record delta and immutable worker capture instead of whole-list GUI
  handoffs. Preserve older ACKs, retry/restart and source/restore/Quit ownership.
  Private proof: `player-prep-admission-size-probe-20261117.{json,py}` in the
  browser audit area. The frozen immediate-cue release remains unchanged.
  A private engine-only ordered-record prototype reduces the eight-grid handoff
  from4,118,724to907bytes, caller preparation53.885→0.034ms and publication
  48.967→0.129ms. It preserves exact portable/record bytes and untouched record
  epochs/GUI owners, with older-ACK/tail/failure/foreign-epoch controls. It is not
  production-integrated and establishes no Qt heartbeat or native receipt proof.
  Receipt: `sparse-prep-record-delta-prototype-20261117.json` in the same area.
- At the November17 checkpoint, all three disposable pyrekordbox consumers
  (`rekordbox_db.load_live`, `analysis._source_context` and `cdj_source.capture`)
  called session-only close; pyrekordbox's database/registry cycle left owned pool
  and compiled-cache reclamation to GC. Explicit owned-engine cleanup released the
  measured eight cache entries in~1.6ms but has not reduced isolated GC stalls.
  Treat this as resource-lifecycle work, not an established explanation of the
  recurring whole-app50–60ms pause. The delivered reader above now owns
  complete cleanup; no reduction of that separate GC stall is established.
- Analysis queue validation visits saved beat arrays on unrelated idle wakes.
  Fresh admission validation remains mandatory; investigate a bounded scheduling
  distinction without trusting mutable payload identity.
- Native analysis completion reconfigures unrelated selected-grid preparation.
- Pending playlist projection compares the complete scalar identity inventory
  even on cache hits. In-place mutation detection must survive any optimization.
- Metadata's ordered background canonical commit and exact UI preference/source-
  curation ACK corrections are installed. The November19 follow-up also gives tag
  and playlist intentions/ACKs sparse background routing; it does not make every
  other save equally fast. Full-state checkpoints remain in parts of metadata
  admission, import, conversion, analysis and removal. The per-writer audit and
  current performance record separate measured paths from remaining costs while
  retaining durable acknowledgement, fresh recovery and exact owner fencing.
- Consistent current-checkpoint continuous-scrollbar proof advances176→179:
  zero GUI saves, all native compatibility checks pass, registry semantics stay
  unchanged, Artists preparation1.18–2.23ms and no Qt groups constructed. Maximum
  timer gap is161.5ms during successive library-cache serialization, browser
  fingerprinting and row-cache serialization; separate125–158ms gaps occur
  during cue edit-state readback. Per-call fetch/revision JSON probes rule out
  a single long encode/read as sufficient explanation. GUI event/paint and
  temporary-object cleanup attribution remains open. GC maximum is59.4ms.
  Split readback profiling remains open. An earlier~600ms
  hidden Artists fallback used historical97 state with a newer native DB;
  retain it as a diagnostic mismatch, not this live-route attribution.
- Cache-only controls and own-PID native samples isolate contention independent
  of native SQL: GUI paint10–12ms CPU takes~150ms wall while PySide table callbacks
  wait for the worker-held GIL. Temporary cue cleanup is only3.725ms maximum.
  Record-bounded encoding already exists and alone is insufficient. Failed
  scheduling variants keep exact bytes but trade additional medium pauses and
  cache wall time (best24.44ms maximum at~2.35x time); they were reverted exactly.
  A native table control improves worst gap to50.25ms but also has more medium
  gaps and2.4s preparation. Both remain private experiments. A prewarmed-process
  cache prototype was under investigation at that checkpoint. The later installed
  helper/accepted scrolling outcome is recorded above; these private measurements
  remain historical, not a new no-hang guarantee.
- The earlier local-artwork GUI read/normalization lead is delivered through the
  owned request worker described in [the UI audit](ui-polish-audit.md). Its
  generated 3000px input control separates near-unchanged complete publication
  from reduced GUI blocking. Guarded canonical publication and review's exact
  CoverSnapshot capture remain GUI-owned costs; no all-artwork-I/O claim follows.
- Random autoplay's earlier full-playlist `is_file` sweep is removed. Scalar bags
  are built without I/O and only drawn candidates receive fresh availability
  checks; `test_autoplay_candidates.py` covers missing/reappearing files, bounded
  all-missing attempts, cycles, no immediate repeat and directional modes. A slow
  chosen-path stat can still block its handler; this is not an off-thread media
  resolver or a measured filesystem/audio-latency guarantee. Separate duplicate
  occurrence and source-switch autoplay findings were subsequently delivered in
  personal175 as recorded above.
- At the sidebar/Classic identity checkpoint, new iPod export waited for the global native-source backlog, including unrelated
  cues/tags/analysis. Existing cached catalog Sync already captures selected
  effective metadata independently. A generated real stock plan/commit/reopen
  proves the intended frozen-generation approach, but removing the new-export
  barrier alone exports stale raw migration/alias titles and artists. Implement
  a durable selected effective capture, selected conversion/locator/structural
  fences and an exact postcommit comparison witness so later edits remain
  Sync-needed on reconnect. Preserve Quit's DB drain. Dual reconnect must update
  Rockbox membership/metadata through the composite planner; Apple catalog-only
  Sync cannot claim both players current. Generic USB keeps its own explicit
  export contract. This was future work in the sidebar/Classic identity candidate,
  which retained its barrier. Reproducible design and generated
  controls: `critical-device-failure-outcome-audit-20261118/`
  `ipod-export-snapshot-design-20261118/` in the private SoundBox log area.
  Further generated proof confirms that repeated selected checkpoint attempts
  can starve behind unrelated canonical publications. A private FIFO checkpoint
  prototype completes accepted selected generations without draining the native
  backlog; full dual commit/reopen preserves later membership/order/metadata and
  unchanged media. This is not production integration or live Qt timing proof.
  Another current stock case silently collapses distinct song identities sharing
  one canonical audio path to the first song's metadata. Distinct paths with
  identical bytes remain separate; the dual planner already refuses conflicting
  shared-path metadata. Existing witness bijection rejects naive first-track
  alias seeding. Selected conversion fencing must include canonical-path overlap
  and failed selected jobs, not only local IDs. Preserve these controls when
  implementing export snapshots. The selected-checkpoint source section above
  records subsequent integration; it does not retroactively change that identity release.
- Pause/status controls reproduce a confusing `Resume background song updates`
  menu alongside `Updating song details…`. No pause bypass is reproduced: an
  already admitted pair drains, new backlog targets remain stopped, and explicit
  user edits continue by design. Shared busy status hides the paused context.
  Keep paused state visible independently and distinguish captured-pair completion
  from explicit saves in a later QOL update; preserve DB/Quit drains. This does
  not establish the exact queues in the user's historical session. Generated
  production-method proof: `pause-status-ownership-audit-20261118/` under the
  private device-failure audit area. No behavior changed in that original probe;
  the later quiet-status source correction above preserves the same scheduling rules.

## December1 bounded local repair, filter and mixed-tree source sections

Explicit imports now produce a stable independent audio digest off-thread; startup
backfill stays header-only and conversion ACKs transfer verified AFTER hashes.
The legacy selected-file picker preserves source/state/song/file ownership through
confirmation and canonical save. Review found existing detached musical drafts and
stale queued paths in relink publication. Exact matching saved analysis/grid/key/cue
owners and eligible same-source uncaptured local intentions now transfer together;
prepared/native/foreign work, active detector/waveform inputs and same-operation
physical conversion receipts retain their evidence and refuse retargeting. Changed
or independent destination music cannot be overwritten. Failed-save rollback keeps
unrelated newer drafts.43 focused and six Cocoa caller cases plus the1705-case
library/state/metadata recovery cohort pass. Native Locator/current-version and
full release/runtime acceptance remain separate.

A generated actual-window probe independently confirmed that failed hide-filter
saves retained checked controls, changed Library visibility and an unsaved threshold.
Master/subrule and active/inactive threshold gestures now persist before publishing
effective filters/counts and restore touched controls/settings on failure/refusal.
Track Info reuses its successful checkpoint instead of saving twice.45 affected
checks, two continuation cases and four Cocoa cases pass. No live AppData/source
or real-app input was used by those fixtures.

Mixed-smart folder confirmation originally compared descendant identities only.
An actual isolated dialog callback queued a child rename, then the old source
admitted both that rename and deletion. The new versioned semantic scope binds
names/order, raw smart rules/history and exact active song occurrences, checked
through renewal/admission/preview/native planning/pre-apply. Ordinary protocol/hash
and independent smart-profile/membership guards remain unchanged. Exact legacy
baselines, interrupted recovery and committed replay keep their request shape;
a changed legacy baseline needs new confirmation, never invented historical proof.
564 affected playlist recovery cases and13 Cocoa gestures pass. The later ACK
review reproduced mutation of a failed legacy child's XML clock under its old
operation ID. Failed/noncausal requests now reserve their existing clock ledger
without mutation;76 affected ACK/controller/transition/tree checks and its Cocoa
case pass, including full request equality and subsequent sibling clock ordering.

HANDOFF and the compact continuation receipts own source hashes, exact test cohorts,
failed-attempt limits, the inspected synthetic render and unchanged installed186
identity. Native short-tail source/control checks remain distinct from unaccepted
real CoreAudio output: retained/candidate/silent-unit probes received no callbacks,
including a temporary process-bound power assertion. Current6.8.8 live-source
baseline scope, exact-version/domain acceptance, USB isolation/product choices and
the full bare gate remain separate. No source/device write, authority activation,
new package/install, commit/push or skipped GAP-015 replay was performed.

## December1 exact-library queues and canonical save observation

The foreign-work policy section above is historical. Current source drains
accepted current native/media intentions before departure and parks unstarted
local detection. Already-foreign queues no longer starve selected-library work.
Discovery/Retry/status/dedup/dependencies share exact source/library scope; native
operation IDs and physical conversion paths remain global. Conflicting foreign
originals/WAVE destinations persist actionable attention without audio mutation.
Same-source compatibility prerequisites retain their analysis ordering. Unknown
native queues keep unification closed. Source-bound fresh canonical Quit proofs
retain valid foreign namespaces; a foreign error cannot retain runnable selected
rows. Maintenance/publication/active owners precede attention writes, and deletion
ACKs retain another library's reused IDs. HANDOFF owns100/88 integration controls,
371 state recovery cases and separate33/12/12 Cocoa selections with their overlaps.

The engine-only post-publication gap is independently reproduced on generated
temporary state: an actual child repository writer publishes after the parent's
completed transaction. Flat and record-backed parents previously accepted a later
file identity with their older private data; newly retired records instead raised
an unowned file error. Actual stable manifest bytes now precede identity adoption;
failed adoption invalidates private receipts and requires reload before more saves.
Backup recovery has the same guard. Existing record digest/error contracts remain.
No ordinary second-app failure or new cross-process writer admission is claimed.
The app instance lock remains in force. HANDOFF and its compact receipt preserve
failed baselines, corrected fixture/error-type controls and exact input cohorts;
the2228-case attempt was not green. Installed186 remains unchanged. Live6.8.8,
CoreAudio, USB/product, full release and skipped-crash boundaries stay open.
