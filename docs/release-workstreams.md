# Release workstreams and agent packets

This is the dispatch specification for the [execution plan](rc-beta-checklist.md).
The [ledger](rc-beta-ledger.json) keeps full requirements/evidence. It is not a
second queue. Current source/install facts and protected state live in
[HANDOFF](HANDOFF.md); behavior/safety rules remain in [runtime contracts](runtime-contracts.md).

## Coordinator and agent contract

- Root keeps a file reservation table: packet, owner, exact writable files,
  read-only dependencies, validator and next handoff. Agents share a workspace;
  do not overwrite another agent's uncommitted work or assume worktree isolation.
- Each section gets at least two distinct agent assignments: implementation and
  independent validation. The validator owns separately reserved tests/review,
  does not edit the implementation, and does not derive all expected results
  from its output. A planner may become implementer, never its own validator.
- Root plus three reusable worker threads is the current limit. Start the concrete A/B/C roster
  below. After contract review, two disjoint implementers can share a rotating
  independent validator. Waiting agents prepare the next disjoint packet rather
  than start duplicate broad tests or speculative unrelated edits. If future tool
  capacity increases, scale complete disjoint implementer/validator pairs; root
  records the actual capacity and still keeps one owner per file/native writer.
- By default root owns `desktop/app.py`, `desktop/state_commit.py`,
  `desktop/tag_controller.py`, `soundbox/native_transaction.py`,
  `soundbox/state_repository.py`, `soundbox/state_io.py`, suite registration,
  instruction files, ledger, package/install and publication. Root may delegate
  an explicit exclusive file lease; it then stops editing that file until handoff.
- Only root coordinates real native writers and actual app/device acceptance.
  Different copies can be tested independently; the real shared writer/lock/
  journal is never parallelized. Existing authority is never borrowed by a packet.
- Freeze affected inputs before tests that import another active owner's files.
  Run meaningful focused checks per slice; root selects combined recovery/Cocoa
  coverage and runs one complete frozen gate before commit/push/wrap-up.
- An agent reads its assigned packet/ledger rows and relevant domain entrypoints;
  follow AGENTS/runtime instructions once, then avoid repeating the whole inventory
  or copying all reports into every worker context. Reassign completed threads to
  new packets while preserving independent implementer/validator identities.
- Report: packet/requirements, exact behavior before/after, files, checks and
  scope, independent result, remaining risk, next unblocked packet. Root alone
  merges the result into release status. No agent commits/pushes/installs itself.

## S1 Native compatibility, enrollment and metadata

**Credit:** installed complete 14-field Save/raw-CAS/readback/ACK/recovery path,
Key/Lyricist controls and bounded native references. Preserve old pilot/ordinary
records and current Off-only admission. General 6.8.8 permissions are not enabled.

**Implementation agent:** owns reserved metadata protocol/codec/request files;
implements P04 only after P03 contract review. Root integrates shared controller,
permission discovery and version hooks. Later own P05 and one chosen broader
field/profile at a time, not an unbounded “finish metadata” task.

**Independent validator:** owns separate generated profile/request/FIFO/recovery
regressions. Prove old/new records coexist, exact raw case/NULL/zero/IDs, no-op and
completed assertions, causal successor rebasing, permission revocation and real
child-process recovery. Prepare exact native acceptance scripts separately.

**Exit:** ordinary per-user version/schema/profile admission and the offered
field matrix work durably, with supported profiles explicitly accepted. Message,
Publish, Date Added/Created, analysed/cloud/Unicode/clear/reuse and Artist+Album
are separate named boundaries; rejecting them does not implement them.

## S2 Organization and media preparation

**Credit:** existing tag/playlist/folder writers, native grid, import/registration,
conversion/relink and cue add/delete paths. Already fixed ownership/rollback
subcases are not starting defects to reproduce again.

**Implementation agent:** take P12 first for a local sparse-grid slice, or P13/P14
once their independently measured operation contract is ready. Reserve exact
leaf controller/protocol files; root integrates shared native/source hooks.

**Independent validator:** owns fixed long-input GUI-work/musical-output oracles
for P12, or independent full DB/companion/table/counter expectations for the
chosen category/cue operation. Cover rapid edits, failure/retry/restart,
source/Restore/Quit and unselected data without broadening writer permissions.

**Exit:** named missing category/cross-category, cue-property, format/analysis and
Restore behaviors are implemented and accepted in their supported envelopes;
ordinary operations do not need rekordbox to finish an omitted step. Lossless
Restore requires a concrete original-data/Trash/identity contract, not local unhide.

## S3 Artwork and accounts

**Credit:** provider admission, search/review, explicit/automatic policy, manual
covers, originals/provenance and exported art already exist.

**Implementation agent:** start P09 or P10 in narrow owned files. Tune matching
or networking only after independent expected labels and measurement. P11 is a
separate native cover-publication protocol, not a local ImagePath overlay.

**Independent validator:** owns match/abstain truth, false-positive and manual-
ownership controls, source/Restore/newer-choice tests and deterministic network
failure fixtures. Account/real-corpus/live-service acceptance stays explicitly
scoped; no personal photos, likes, credentials or acquisition workflows in fixtures.

**Exit:** reviewed accuracy and abstention, bounded throughput, cancellation,
opt-in/account isolation and durable native/local/export artwork behavior have
separate evidence. A synthetic corpus alone does not certify real accuracy.

## S4 Export and device safety

**Credit:** substantial CDJ/stock/Rockbox/dual exporters and generated/physical
results. Actual foreign-arrival failures and filesystem limitations remain.

**Implementation agent:** P01 then P02 own `soundbox/cdj_transaction.py`; do not
quietly expand into shared primitives. P06 owns `soundbox/sync.py` only with a
fresh reservation. P07 stock artwork is another disjoint leaf task after inventory.

**Independent validator:** independently inject exact final-boundary arrivals;
assert full survivor bytes/entity/reference and retained recovery, plus successful
fresh/replacement/restore controls. Verify the actual supported filesystem scope.
Refusing every operation or proving APFS alone does not close FAT32/exFAT support.

**Exit:** data-loss/wrong-target P1s and named format/ownership gaps are closed;
then exact scoped physical export/reconnect/cancel/firmware scripts pass. Friend
USB/CDJ evidence never substitutes for local stock/Rockbox/dual readiness.

## S5 State, recovery and ownership

**Credit:** canonical manifest/records, portable snapshots, paired publication,
worker drains, source partitioning and installed Graveyard fixes. Preserve all
originals, pending recovery and newer user edits.

**Implementation agent:** P17 addresses one actual remaining caller/failure gap;
never rewrite already sparse storage wholesale. Root may grant an exclusive
shared state-module lease. Treat STATE-010 password-backup semantics as an explicit
scope decision; native SQLCipher backup tests do not prove user password backups.

**Independent validator:** owns exact paired-generation, failure/restart,
backup/restore, newer-intention and foreign-source oracles on disposable roots.
Check actual assembly and independent authority discovery, not only injected seams.

**Exit:** the named operation/caller/recovery matrix and source round trips are
proved; native lossless Restore remains P15, distinct from portable local history.
No full snapshot rollback over current curation and no guessed cleanup sweeps.

## S6 Player, waveform and responsiveness

**Credit:** native playback, waveform, navigation and many real Cocoa controls.
Normal required gate coverage continues.

**Implementation agent:** P08 is a narrow deferred-view ownership slice; P18
measures complete usable startup, long-set behavior and memory before optimization.
Do not improve a number by publishing partial art/audio/waveform readiness.

**Independent validator:** owns actual queued Qt gestures, positive restoration,
newer-scroll/selection/draft controls, fixed input/cadence/latency/memory measures
and required Cocoa tests. Measure before changing implementation or thresholds.

**Exit:** concrete remaining UI defects and agreed complete-readiness/performance
budgets pass with realistic concurrency. GAP-015 stays held: no crash-prefix replay,
crash-report inspection, speculative lifetime change or weakened oracle.

## S7 Clean-user delivery

**Credit:** packaging/composition/privacy scan, installer/preflight/updater and
accepted local 189 delivery. A developer account is not clean-user acceptance.

**Implementation agent:** fix only reproduced setup/update/portability gaps;
prepare P19's exact artifact and concise clean-account/recipient script. Coordinate
INSTALL-007 admission with S1 rather than shipping someone else's authority JSON.

**Independent validator:** checks a different user's paths/account/Keychain,
quarantined download, install/update/no-repeat-setup, no developer dependencies,
license/service distribution and absence of personal state in the full closure.
Do not create a real account or publish/share an artifact without its scope.

**Exit:** exact first-tester artifact, supported version/OS matrix and clean-user
install/update handoff pass. Recipient versions remain observed/TBD until supplied.

## S8 Integration and release evidence

**Credit:** existing action/write audits, focused suites, full gates, preserved
mutation oracles and compact installed receipts. These are useful foundations.

**Implementation agent:** implement only assigned cross-cutting missing behavior
or a proven repeat-work bottleneck. Root owns release ledger/suite integration.
Do not turn repeated release obligations into claims that features are missing.

**Independent validator:** reconciles every action/write/requirement to its owner,
version, persistence target, failure/no-op/recovery proof and actual acceptance.
Verify operation/byte/latency counts on identical inputs; pure planning is not a
thousands-of-durable-writes performance result.

**Exit:** P20 freezes the intended artifact, runs the complete gate exactly once
per discovered case, builds/verifies the clean RC and completes required native/
physical/clean-user acceptance. Publication is root-owned and separately scoped.

## S9 Human readability and architecture

**Credit:** several good cohesive/typed engine modules, source-domain separation,
shared transaction/state owners and explicit provider/native boundaries exist.
A separate whole-repo human-readability audit supplies concrete hotspots and DEV
requirements; this section is required work, not a generic “rewrite it all” task.

**Implementation agent:** use the audit's small DEV packets. Write descriptive
domain names, explicit interfaces/ownership and short cohesive modules. Start with
one leaf extraction or naming/interface repair; reserve monolithic/shared files
before touching them. Do not apply repository-wide renames or formatting churn.

**Independent human-readability validator:** trace a user action without author
context, explain its owner/persistence/error path, review naming and navigation,
and compare behavior/compatibility on exact existing tests. Legitimate Qt `run`/
`pump` hooks and short local private helpers are not automatically bad names.

**Exit:** a developer can find and explain the selected flow from the repo map
and module docs; public/coordinator names describe domain behavior; opaque dynamic
cross-module contracts are reduced; changed legacy API/request/journal/cache/state
and C ABI surfaces retain explicit adapters/migrations and replay proof.

## Executable packet queue

`depends_on` below means accepted deliverable/file handoff. Full requirement IDs
are traceability links, not prerequisites to finish whole feature families first.

| Packet | Next action and writable scope | Depends on | Independent completion evidence |
| --- | --- | --- | --- |
| **P01 CDJ final publication** | A: reproduce the arrival after baseline check and before final publication; own `soundbox/cdj_transaction.py` and `tests/test_cdj_transaction.py`. B owns a separately reserved `tests/test_cdj_late_arrival_preservation.py`. Read shared staging primitives; propose changes to root if needed. | Exact file reservations | Foreign bytes/entity survive; both catalogs/manifest remain coherent; fresh and intended managed replacement still work; no unsupported-filesystem claim. |
| **P02 CDJ recovery** | Separate final backup-restoration arrival interval in the same production file; B defines positive old-generation restore and conflict-evidence controls first. | P01 hands off that file/interface | Actual recovery reproducer, foreign preservation and successful owned restore; no whole-device replay. |
| **P03 Hot Cue profile contract** | C reads existing sanitised analysed 105 fixture and metadata routes; write a compact API/compatibility proposal only. Explicit version/profile marker, coexisting permissions, pure codec, assertions, latest causal predecessor, factory/startup recovery/retirement. | None; ready now | Different agent reviews exact measured directions/row/counter/clock facts and old-v1 reconstruction. `ON`→Off remains unmeasured. No permissions created. |
| **P04 Profile routing** | Implement the reviewed P03 source-only slice in reserved `metadata_fields`, `metadata_save`, `rekordbox_metadata_field_store` and leaf Save controller files; root integrates shared tag/version hooks. | P03 independent review | Validator owns `tests/test_metadata_fields.py`, `tests/test_metadata_save.py`, `tests/test_metadata_save_controller.py` and `tests/test_rekordbox_metadata_field_store.py`; implementer does not edit them. Prove old/new journal/ACK/request coexistence, strict raw case/types, no-op/completed/causal/revocation/crash behavior. Guards remain off without acceptance. |
| **P05 Per-user enrollment** | Design/implement accepted source/version/schema/domain/profile admission, not hand-authored user JSON; one bounded domain first. | Reviewed capability model; P04 for multiple metadata profiles | Independent source/profile/version/revocation and first-launch tests; separately scoped exact-library/native acceptance. |
| **P06 Export-root first pin** | Reserve `soundbox/sync.py`; create requested raw engine root exclusively and pin immediately. Reviewer owns `tests/test_sync.py`. | Shared safety interface reviewed; no concurrent `sync.py` owner | Positive absent-root export; arriving/aliased/replaced root retained; desktop existing-root behavior preserved. |
| **P07 Stock fallback artwork** | Inventory modern624-byte MHIT zero-explicit-link behavior; reserve only the identified stock artwork leaves and new independent tests. Do not adopt old prototype blindly. | Exact source/fixture comparison and file reservation | Signed positive commit/reopen preserves unselected fallback art, refuses ambiguity; firmware proof separate. |
| **P08 Deferred USB view** | Own `desktop/usb_device_view.py`; bind delayed scroll restoration to current view/gesture generation. Reviewer owns `tests/test_usb_device_view.py` and `tests/test_device_navigation_publication.py`. | None; disjoint ready local packet | Actual queued Qt positive/no-op/newer gesture/source/mount/draft controls; measured traversal/copy scope. |
| **P09 Manual art lead** | Reproduce or retire ART-034 in reserved artwork ownership/controller tests before changing production. | None; disjoint ready local packet | Compatible preference save preserves accepted manual work; source/Restore/newer-choice fences still refuse. Negative reproduction can close the lead honestly. |
| **P10 Artwork truth corpus** | Start only ART-004/005/007: bounded synthetic query/match/abstain cases, separate expected-label review. Keep scorer/providers read-only. | None; no service calls | Independent labels and false-positive/abstention controls; privately reviewable real-corpus proposal, no personal covers committed. |
| **P11 Native cover publisher** | Prepare independent ImagePath/related/file lifecycle protocol and one bounded source-only implementation after measured semantics. | Offline protocol preparation needs available reference evidence only. Implementation: reviewed protocol + file lease. Real execution: exact native scope. | Independent selected/unselected DB/files, failure/recovery/native reopen; local/export covers are not source persistence. |
| **P12 Sparse grid intent** | Reserve `desktop/grid_controller.py`, `soundbox/local_grid.py`, `desktop/prep_state.py` and a clear Qt-free intent module; remove full beat-array GUI admission/ACK work. | Small protocol/ownership contract reviewed | Validator owns new `tests/test_grid_edit_intents.py` plus `tests/test_prep_grid.py` and `tests/test_local_grid.py`; implementer owns production only. Same long-input musical output/native behavior, bounded GUI work, failure/source/Restore/Quit/newer-draft and legacy-request replay. |
| **P13 One category operation** | First inventory category rename and cross-category tag move in actual version-specific native code/UI evidence; prepare the category-rename contract first if supported. Reserve tag definition/order and leaf controllers; follow-up operations get separate bounded packets. | Independently measured operation, root shared hooks | Exact memberships/counters/tombstones/unselected state plus queue/ACK/restart and native acceptance. Leaf ordering is not category support. |
| **P14 One cue property** | First inventory cue-name editing and its DB/companion contract; implement the supported name-edit slice before separate color/position/slot/loop follow-ups. Reserve cue protocol/store/session/local-cue leaves. | Independently measured operation and loop/slot scope | Full DB/DAT/EXT/2EX and pending-overlay/refusal/recovery preservation; add/delete authority is not borrowed. |
| **P15 Native Restore contract** | Define recoverable originals/Trash, identity and membership/companion restoration; implement only where exact original data is available and owned. | Safety claims and recovery payload/retention design reviewed | Lossless chosen scenario or explicit limitation; no adoption of a foreign row/file and no local-unhide substitute. |
| **P16 Native acceptance packets** | Offline preparation is ready once domain code/refusal/recovery evidence is complete: prepare one current 6.8.8 script/artifact with expected selected/unselected results. Root separately owns real execution/activation. | Preparation: domain evidence ready. Execution only: reviewed artifact + fresh exact scope. | Native normal quit/reopen and independent intended/unselected state; old 6.8.7 or generated success is not activation. No permission request blocks offline preparation. |
| **P17 Legacy-history round trip** | A owns new `tests/test_legacy_history_roundtrip.py`: generated retained-exact-native-row history through ZIP/folder/library.json into empty roots and source A→B→A with reused local IDs. B owns separate `tests/test_legacy_history_restore_ownership.py`: competing prepared-cache callbacks during Restore. Read existing backup/history/state code; production fix only after reproducing a named gap and reserving exact files. | No live scope needed; shared state-file lease only if a fix is proved. | Exact proof/path/record bytes retained, no provenance-path IO or native authority, both histories survive conflict, newer canonical state survives stale callbacks. Negative reproduction can retire a lead; no live-state corruption tests. |
| **P18 Complete readiness budgets** | Fixed cold/warm/long-set inputs, GUI operation counts and memory/latency measures before one bounded optimization. | Reviewed input/budget/oracle | Complete selected artwork/audio/waveform/readiness and responsiveness; no partial-frame target gaming or GAP-015 replay. |
| **P19 Clean-user acceptance** | Prepare exact personal artifact, distribution/license closure and concise independent-account/recipient install/update script. | Offline license/closure/script preparation can start now. Actual acceptance: required feature/safety/admission scope + exact artifact/account/device authorization. | Actual quarantine/own paths/credentials/no-tooling/update preservation; friend versions observed, not guessed. |
| **P20 Final RC** | Root reconciles residual ledger/acceptance, freezes source, runs full gate, clean build/composition/package and scoped handoff. | Required P1/missing behavior and lane evidence closed | Exact source/artifact/version identity; no skips/false success; compact receipts and proportional cleanup. |

## Human-readability packets

The [independent whole-repo audit](maintainability-audit.md) supplies concrete
file/line evidence and DEV-001–010. These are new quality requirements, not
retroactive missing product features. Apply the naming/readability rules to new
slices immediately; schedule existing-code cleanup through bounded file leases.

| Packet | Implementation agent | Different validation agent | Dependency / completion |
| --- | --- | --- | --- |
| **S9-P1 Human entry map** (DEV-001/010) | Own `docs/developer-map.md`; trace one metadata Save and one device plan/commit/recovery flow, resource owners and vocabulary. Root coordinates `docs/README.md`. | Start without chat history; follow the map into source and independently explain identity, permission, persistence, failure/retry and retirement owners. | Ready beside source work. Done when a reader can trace both flows using current docs/code and existing check selectors, not dated session notes. |
| **S9-P2 Readable metadata boundary** (DEV-002/004) | After S1 releases `soundbox/rekordbox_metadata_field_store.py`, expand compound flow and document/name its ordinary-to-historical request adapter; no wire/profile/SQL change. | Own necessary compatibility regressions in reserved metadata tests; review every private cross-module call and old request/journal/ACK/retirement reconstruction. | Serialize with P04/P05. Exact old/new full-plan/oracle equality, strict guards, affected recovery/lint/types; no blanket MetadataController rewrite. |
| **S9-P3 Named Rust projection** (DEV-008) | Reserve `native/cdj/src/main.rs` plus new `native/cdj/src/inspect_projection.rs`; extract only inspection row projection into named fields/indexes. | Own `tests/test_cdj_catalog.py` and any separately reserved new projection regression module; compare complete old/new JSON/SQL/unsupported-value/alias output and local-workspace guards. | Can run beside unrelated Python publication work if Rust files are free. Rust/native/catalog checks and vendor pins unchanged; no Rust rewrite or device authority. |
| **S9-P4 Explicit Quit host** (DEV-003/006) | Reserve `desktop/quit_saves.py` and an exclusive root-approved `desktop/app.py` lease; replace the reverse MainWindow class-method dependency with one narrow callback/Protocol. | Own `tests/test_save_shutdown.py`; independently trace pending failed jobs, canonical checkpoints, foreign/source/Restore changes, newer preferences and helper retirement. | Wait for lifecycle owners. Preserve all refusal/retention/normal-Quit behavior; no broad worker-lifetime redesign or real-app control. |

After those reviewed examples, DEV-005/006 target one pure stock/dual planning
phase or cohesive MainWindow workflow; DEV-007 targets pure test builders first;
DEV-009 records maintainability deltas as review evidence. Any later test-module
move needs an explicit old→new inventory mapping and suite updates with identical
cases/oracles exactly once. Do not casually change Qt fixture lifetimes.


## First-session handoffs

1. Root reads HANDOFF/NEXT_SESSION, checks source/agents and reserves P01/P03 files.
2. Spawn A=P01 implementation, B=P01 independent validation, C=P03 contract.
3. B defines expected survivor/success outcomes independently before validating A.
4. Root reviews C's proposal while A/B work. After review and a separate validator
   assignment, P04 can proceed in disjoint files alongside the S4 lane.
5. After P01 acceptance A/B rotate to P02; after each handoff release the file lease.
6. Use P08/P09/P10/P12 or an independent DEV leaf task when a dependency stalls.
   A blocked native/device request never idles all local agents.
7. Root integrates a small coherent result with appropriate checks and updates
   implementation and acceptance separately. Do not close all 269 rows from one
   gate, republish partial UI readiness or repeat already delivered fixes.

## Boundaries that never become implicit permission

No real-app automation, source writes, native upgrade/migration, hardware replay,
privileged mounts/helpers, device erase, permanent user deletion or live-service
corpus collection follows from these briefs. Prepare the concrete scoped proposal
when ready. Preserve exFAT and all existing positive export controls; no
whole-device/media-tree backup. Current Turn Up/install experiments are complete.

GAP-015's recorded crash-prefix/report investigation remains held until Sonny
reopens it; normal required full gates are unaffected. No wider public release,
Rust rewrite, feature removal or personal-workflow publication is in this plan.
