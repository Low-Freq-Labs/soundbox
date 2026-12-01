# RC native/device write coverage ledger

Initial inventory, November26,2026, against production code `d8ce06c` (personal180).
This is a partial family-level map for [the RC checklist](rc-beta-checklist.md),
not the completed action-by-action ledger required by RC-001, WRITE-001–003 and TEST-001. Test references
identify existing coverage, not fresh passes unless explicitly recorded below.
Source validation, installed delivery, independent native reopening and physical
firmware acceptance remain separate evidence.

The [beta release checklist](rc-beta-checklist.md) is the single execution queue;
this ledger owns detailed write-boundary evidence. November30's explicit legacy
display adoption and installed186 migration are in HANDOFF, separately from the
initial family inventory below. The current6.8.8.0308 native domains require fresh
acceptance; prior6.8.7 profiles are historical and must not be restamped.

November27 source-only recipient inspection finding: generated authority files,
scoped art and account metadata could pass the artifact scanner. Known private
paths are now rejected in both profiles, with positive dependency/assets controls
and case variants. Installer publication requires and retains the versioned
scoped inventory;34 affected runtime-code/installer tests pass. This is a guard
gap and source correction, not evidence the accepted artifact leaked private data.
The guard cannot identify arbitrary renamed secrets. No real artifact signing,
installation, recipient delivery or native acceptance ran.

Later named-root inventory finds six distinctive recovery/original namespaces,
three cache filenames and nine AppData-shaped data-root directories outside
that initial set. Generated artifacts reproduce72 missing-rejection subcases
across both profiles/Resources/Frameworks. The shared path guard now rejects
them while permitting ordinary nested assets and runtime modules.35 affected
runtime/installer cases pass. Exact names and root-only limits are documented in
[release boundaries](release-boundaries.md); no existing artifact leak is claimed.

Known provider-package casing is independently checked: generated raw public
paths and archive aliases reproduce12 missing rejections. Public path matching
now folds case, while canonical personal requirements stay exact and separate
noncanonical-root rejection closes the archive bypass.44 affected runtime/
installer/provider cases pass with shared-core/notices controls and review.
This is source policy evidence, not actual signed/recipient artifact acceptance.

## Shared ownership and evidence boundaries

November27 inventory expansion: [the action map](rc-action-inventory.md#my-settings-field-level-ownership--november27-source-expansion)
now lists each of44 My Settings keys and168 registered choices with its native
profile filename. Every field has explicit global-canonical versus attachment-
bound USB admission/commit/readback/ACK destinations. AST/catalog comparison
matches the actual registration. This closes that static enumeration slice only;
RC-001/WRITE-002 and model/firmware/manual acceptance remain open.

November27 source-only Graveyard Restore checkpoint: a real temporary repository
save error left canonical state unchanged while the old callback removed hidden/
removal values from RAM, released audition, started preparation and reported
`Restored`. The callback now stages detached selected owners, saves before
publication and restores exact prior roots on failure. Success publishes with
`persist=False`.23 actual-window plus22 adjacent offscreen cases and3 Cocoa
save/order/viewport cases pass. This local visibility/mask operation introduces
no native source mutation or broader historical/native restoration permission.

The local custom-playlist Remove sibling also published despite failed storage.
Its actual menu callback on generated XML state left canonical duplicates exact
while removing them from RAM, refreshing and reporting success. It now stages
the custom root/selected list, saves before publication and restores the exact
prior root on failure.27 affected menu/local-removal checks and2 Cocoa cases
pass. Existing selected-ID removal semantics preserve all remaining order and
multiplicity. Native playlist occurrences use their independent writer, and a
retained local menu refuses after terminal native adoption. No live source writes
or new native acceptance follows from this local-only legacy path correction.

The local Add sibling is separately reproduced through the actual artist-menu
action and temporary canonical repository: failed storage mutated the old list
and refreshed anyway. Actual duplicate-confirmation event loops also appended
after newer membership or song replacement. Local Add now captures existing
song/playlist/adoption admission and repository/restore epochs before the modal,
stages detached roots/lists and saves before publication. Failure retains exact
prior owners, and duplicate-only Skip does not save or rebuild.56 affected
browser/duplicate/native-playlist cases pass; final24 browser controls add two
success/no-op/lifecycle cases. Native routing and accepted occurrence rules remain
independent. No source SQL or authority changes were introduced.

Finder file drops use a separate `_import_files` route. Its generated actual
table signal/duplicate modal reproduced fresh records entering a nested save
before acceptance and old target membership replacing a later durable edit.
Fresh records now remain detached, with opening source/song, playlist/adoption,
imported-root and repository/restore admission. Current roots and native/analysis
queues are captured after confirmation; failures restore exact owners and prior
key presence. A review-derived ordinary nested Collection import reproduced a
second ID for the same fresh path; imported-owner invalidation now refuses that
stale outer drop and preserves the nested canonical result.71 final import/legacy
flow tests pass in88.003s, including Skip/deliberate duplicates, latest queues,
failure/retry and source/adoption/restore controls. Source authority and actual
native registration/readback remain the existing independent domains.

The later joined metadata-probe callback had a separate storage-refusal defect:
it mutated imported duration/size/bookmark and the loaded Track before ignoring
`_save_state(False)`. Real generated WAV/TaskOwner retirement reproduces it.
Selected records now stage from current owners; canonical save precedes Track
replacement and row invalidation/reload, with exact-root rollback on failure.
An ordinary retry verifies saved bookmark/time/size before publication and keeps
admission time.88 affected import/relink/legacy cases and independent review pass.
This does not invent a stale-source/restore exploit: existing task ownership
already blocks those transitions, and no broader file-identity change is claimed.

The Collection file chooser has its own earlier modal boundary: before any
import TaskOwner exists, an already admitted B read can publish while A's picker
is open. Actual MainWindow source publication plus a controlled picker/reader DTO
reproduced canonical registration admission for B/222 from A/111's gesture. The
chooser now captures logical source and repository/restore ownership before
opening, checks them before directory/import mutation and passes opening analysis
options. Compatible same-source refresh remains accepted; later global options
survive.84 affected import/format/legacy cases pass, including accepted-B snapshot
preservation, restore/lifecycle/Cancel controls. Native registration scheduling is
suppressed in this proof; no source SQL, authority or hardware acceptance follows.

[TagEditController](../desktop/tag_controller.py) serializes source jobs through
`_run_source_job` and retains workers through finished/join and canonical ACK.
[Native transaction mechanics](../soundbox/native_transaction.py) provide fresh
source guards and the shared writer lock; each store retains its independently
accepted exact-library authority, constrained mutations, journal and recovery.
The lease itself grants neither another domain's SQL nor recovery permission.

[DeviceOperationCoordinator](../soundbox/device_operations.py) owns a captured
mount/operation through finalization; [DeviceSession](../soundbox/sync.py) and
[CdjSession](../soundbox/cdj_transaction.py) guard individual filesystem accesses.
Coordinator serialization does not protect against an external file/catalog
arrival. A previously verified copy, an earlier vacancy check or whole-set
recovery preflight cannot authorize a later replacing rename or path-only unlink.

## Initial family inventory

| Write family / entry | Controller and durable intent owner | Publication and readback | Durable ACK / recovery | Existing coverage entry points |
| --- | --- | --- | --- | --- |
| Title/artist, aliases and Clean/Keep derivation | [MetadataController](../desktop/metadata_controller.py), `pending_metadata_edits`, source-truth generations; shared source lane | [SourceMetadataStore](../soundbox/rekordbox_metadata_store.py); complete fresh library readback and exact native ID/UUID/path plus paired values; bounded groups preserve order | Sparse canonical ACK and provenance, `metadata_receipt_acks`; store recovery and exact receipt retirement | [store](../tests/test_rekordbox_metadata_store.py), [controller](../tests/test_metadata_controller.py), [group readback](../tests/test_metadata_batch.py), [state ACK](../tests/test_metadata_async_state.py) |
| My Tag assignment/removal | [TagAssignmentIntents](../desktop/tag_assignment_intents.py), `pending_tag_assignments`; [TagEditController](../desktop/tag_controller.py) | [LiveTagStore](../soundbox/rekordbox_tags.py) / [native writer](../soundbox/rekordbox_write.py); verified tag readback before projection | Ordered tag-state lane and exact head ACK; shared journal dispatch | [intent ownership](../tests/test_tag_assignment_intents.py), [store](../tests/test_rekordbox_tags.py), [writer recovery](../tests/test_rekordbox_write.py) |
| Tag create/delete/rename/order | [TagDefinitionController](../desktop/tag_creation_controller.py); separately admitted structural jobs | [definition/deletion](../soundbox/rekordbox_tag_definitions.py), [rename](../soundbox/rekordbox_tag_rename.py), [order](../soundbox/rekordbox_tag_order.py); refreshed tag/category identity verification | Canonical acknowledgement precedes complete library publication; separate authority files/formats dispatched by tag recovery | [definitions](../tests/test_rekordbox_tag_definitions.py), [delete recovery](../tests/test_tag_deletion_recovery.py), [rename](../tests/test_rekordbox_tag_rename.py), [order queue](../tests/test_tag_order_queue.py) |
| Native playlists/folders, tag-ANY smart creation, admitted name/order/moves and membership | [PlaylistEditController](../desktop/rekordbox_playlists.py), `rekordbox_playlist_edits`; `SourceIntentAdmission` / `SourceQueueAcknowledgement` | [PlaylistStore](../soundbox/rekordbox_playlist_store.py); fresh catalog and exact committed revision edge, XML/clocks and selected Collection pins; broader existing smart-rule edits remain a separate gap | Sparse queue/canonical ACK before catalog publication; recover before each source job, refuse unproved tail rebase | [transitions](../tests/test_playlist_transition_proof.py), [tree delete](../tests/test_playlist_tree_delete.py), [sparse ACK](../tests/test_playlist_sparse_state.py), [membership](../tests/test_playlist_batches.py) |
| Native cues and grids | [PrepEditController](../desktop/prep_controller.py), `pending_prep_edits`; [GridEditController](../desktop/grid_controller.py) and shared tag lane | Independently admitted [cue](../soundbox/rekordbox_cue_store.py) and [grid](../soundbox/rekordbox_grid_store.py) stores; exact requested component digest/native receipt readback | [PrepStateLane](../desktop/prep_state.py) retains accepted queue state; cue/grid formats keep separate recovery and companion-read rules | [cues](../tests/test_rekordbox_cue_store.py), [grid](../tests/test_rekordbox_grid_store.py), [request state](../tests/test_prep_request_state.py), [async lifecycle](../tests/test_prep_async_pipeline.py) |
| Direct import registration and native membership | [SharedImportController](../desktop/shared_imports.py), `shared_import_jobs`; shared registration lane | [RegistrationStore](../soundbox/rekordbox_registration_store.py), then independently admitted PlaylistStore; exact committed bindings and native membership readback | Canonical progress/binding ACK; retained native receipts make retry idempotent; cancellation has its own reconciliation | [registration store](../tests/test_registration_store.py), [controller](../tests/test_native_registration.py), [import/analysis](../tests/test_import_analysis_flow.py) |
| Initial WAV / CBR MP3 analysis publication | [NativeAnalysisController](../desktop/native_analysis.py), `native_analysis_jobs`; shared analysis lane | Separate [WAV](../soundbox/rekordbox_analysis_store.py) / [CBR](../soundbox/rekordbox_cbr_analysis_store.py) profiles, prepared DB/XML/ANLZ plan and exact source-song readback | Canonical publication receipt and queue ACK; prepared-plan recovery/retirement remain profile-specific | [WAV store](../tests/test_analysis_store.py), [CBR store](../tests/test_cbr_analysis_store.py), [readback](../tests/test_native_analysis_readback.py), [controller](../tests/test_native_analysis_controller.py) |
| Conversion and native locator change | [MediaConversionController](../desktop/media_conversion.py), `media_conversion_jobs`; shared media lane | [ConversionStore](../soundbox/media_conversion_store.py) preserves originals and per-native-ID raw paths in new codec receipts; independent [LocatorStore](../soundbox/rekordbox_locator_store.py) uses exact per-row witnesses | [jobs.acknowledge](../soundbox/media_conversion_jobs.py), then canonical save; exact logical bindings, uncaptured metadata/origins/pins and newer values transfer with the conversion ACK. Captured requests remain immutable; same-song generations/derived work defer through physical-transition ACK. Missing-binding recovery resumes saved evidence only; Discard cannot retire unresolved physical work. Legacy receipts keep their original semantics. Exact-authority startup recovery remains independently covered by `test_prep_cues`; unsupported legacy aliases and broader RC acceptance remain open | [conversion](../tests/test_media_conversion_store.py), [locator](../tests/test_locator_store.py), [ACK](../tests/test_conversion_acknowledgement.py), [controller](../tests/test_media_conversion_controller.py), [native intent renewal](../tests/test_native_analysis_controller.py) |
| Confirmed Collection/native removal and Trash disposal | [RemovalController](../desktop/removal.py), `graveyard_delete_intent`; shared removal lane | [RemovalStore](../soundbox/rekordbox_removal_store.py), exact review/confirmation, DB/XML/resource edges and tagged audio; native-only route verifies absent native IDs | Exact committed receipt then canonical hidden/disposal ACK; new compact history binds source/song/canonical/raw facts through [shared matching](../soundbox/graveyard.py), preserving legacy without attribution. `_recover_locked` owns crash reconciliation. **GAP-002 reproduced below; final unlink remains open.** | [store/recovery](../tests/test_removal_store.py), [controller](../tests/test_collection_removal_controller.py), [native-only](../tests/test_collection_native_removal.py) |
| CDJ USB Export/Overwrite, Configure, settings and selected-playlist Delete | [ExportWorker](../desktop/workers.py), [USB setup](../desktop/usb_setup.py), MainWindow device actions; mount-owned device lane | [CDJ planner](../soundbox/cdj_export.py), [Delete planner](../soundbox/cdj_delete.py), [transaction commit/recover](../soundbox/cdj_transaction.py); candidate hashes, pinned catalogs and manifest-last publication | Device journal plus exact local receipt; joined result and owned cleanup. **GAP-001 publication/recovery races reproduced below.** | [transaction](../tests/test_cdj_transaction.py), [Delete](../tests/test_cdj_playlist_delete.py), [setup](../tests/test_cdj_setup.py), [device lifetime](../tests/test_cdj_cancellation_lifecycle.py) |
| Quiet automatic USB preference gestures | [USB settings controller](../desktop/usb_settings.py), shared canonical intent admission/ACK, attachment/source/repository capture and physical device lane | Existing CDJ settings planner/transaction, fresh source separation and native field readback; no source DB publication | Durable `usb_settings_edits`; joined readback before ACK, newer drafts retained, inline failure/Retry/Discard, Quit/maintenance and Eject ownership. Existing GAP-001 remains open. | [controller](../tests/test_usb_auto_settings.py), [actual UI routing](../tests/test_usb_settings_ui.py) |
| Stock iPod Export/Sync, selected Delete and playlist order | [catalog Sync](../desktop/stock_catalog_sync.py), [order](../desktop/stock_playlist_order.py), device workers; selected saved-generation capture | [stock plan/commit/delete](../soundbox/stock_ipod.py); exact captured catalogs, verified copies/artwork, validated rendered iTunesDB published last | Current-operation recovery/outcome, shadow/witness completion; acknowledged-copy entity/claim/catalog barriers are implemented. Final claim disposal and broader GAP-001 siblings remain separate; no-op acceptance is independent | [stock commit](../tests/test_stock_ipod.py), [Delete recovery](../tests/test_stock_delete_recovery_status.py), [selected generation](../tests/test_stock_export_sync_batch.py), [no-op guards](../tests/test_stock_noop_acceptance_guards.py) |
| Rockbox / dual stock+Rockbox | Device workers and selected capture; same physical mount lane as stock/USB roles | [dual planner/commit](../soundbox/dual_ipod.py), [sync filesystem session](../soundbox/sync.py), profile-specific media/art policies | Outer transaction owns inner stock result and exact current-operation recovery; composite rollback and shadow truth require their own oracles | [dual](../tests/test_dual_ipod.py), [cancellation](../tests/test_dual_cancel_recovery.py), [Rockbox capture](../tests/test_rockbox_session_capture.py) |

This first pass does not enumerate every gesture, supported field, request variant,
writer SQL table or syscall. Canonical state/backup/restore, artwork/provider writes,
remaining exporter sibling primitives, every family's failure boundaries and
source/Restore/Quit matrix still need individual ledger rows and independent
oracles. No RB6/7 native-app reopen or physical-device result follows from this map.

## November27 failed-import metadata retention — source40

A durably failed registration can leave an accepted metadata intention uncaptured
and error-free, waiting on that producer. Normal Quit previously retained only
the failed import queue, so its metadata dependency prevented the canonical
checkpoint/close continuation. The initial visible status can remain the import
error; this finding is not curation loss or a native-write success claim.

MetadataController now captures only exact verified current local dependencies
behind a wholly failed/nonrecovering producer FIFO. Every metadata row must be
uncaptured/unbound and covered; runnable rows, source bindings, malformed state,
independent migrations/readback/receipt work and active/unretired owners refuse.
Quit verifies both complete canonical queues and rechecks owners/pins at
completion and later retention. Metadata remains unchanged; Retry Import uses
existing durable registration/promotion. Exact checkpoint-token recognition is
read-only; ordinary native admission and canonical reservation semantics stay.

175 affected cases pass in114.336s; final106 lifecycle/Quit/state/import cases pass
in40.650s after final owner strengthening (overlapping inventories). Tests include
real canonical/default-controller retention, two metadata fields, RAM-only error,
source/restore/owner/proof races, valid runnable-tail refusal, malformed falsey
plans/ledgers, wrong token and a real finished worker callback still pending.
Review/lint/layout pass. No live source, permission activation, native SQL,
installed or generalized mixed-queue recovery acceptance is claimed.

## November27 cross-firmware placement ownership — source39

This is distinct from the late-arrival publication/recovery races below. An
externally changed Classic master/source identity can share an owned audio and
analysis path with unchanged Plus. Reconciliation keeps the existing byte claim;
catalog allocation can correctly choose a fresh selected native ID, yet placement
previously let the last Plus row erase Classic's owner. Its explicit known-path
shortcut also bypassed the conflict when the native IDs differed. Two compiled
generated reexports commit successfully then fail full foreign-audio survivor
checks. Six pure tests reproduce12 owner/order/layout refusal failures.

Source now records unique normalized audio/analysis owners or sticky conflicts
across both catalogs. Separate unowned reservations prevent fresh overwrites;
known reuse needs observed matching ownership for both paths plus exact layout.
Rejection removes the reuse exemption, retaining the old recording and sending
changed selected audio to a fresh placement.19 core catalog/compiled/no-USB-hash
cases pass in13.645s;104 affected catalog/compiled export/no-op/Delete/IO cases
pass in215.439s. Review/lint/types pass. Both actual successful reexports preserve
peer catalog rows and every referenced asset’s full bytes/inode/mtime while the
selected changed PCM reaches a distinct path. New source does not alter SQL, native helper, writer guards or journals.
GAP-001/exFAT concurrent-arrival protection remains open; no live-device or
installed acceptance is claimed.

## November27 lexical reference survival — source43

Generated valid Classic audio `Contents//…` and canonical Plus `/Contents/…`
reach the same TEMP file under actual read-only playback. With a separate foreign
analysis directory, a successful changed export overwrites that audio. A normal
selected Delete with a Classic-only outside peer successfully deletes it. Both
baseline survivor assertions fail; four pure dot/repeated fresh/known placement
subcases also fail. An earlier exploratory fixture's shared analysis masked the
export collision; the final red fixture isolates audio rather than assuming a
lexical difference alone proves loss.

Python reference sets, owned lookup and placement now share lexical device-root
normalization; Rust outside-reference retirement uses the equivalent comparison.
Raw rows remain exact, parent traversal/backslashes are not resolved, and writer,
hash/mount/manifest/journal guards remain unchanged. Compiled evidence covers
repeated separators; dot components have pure Python and Rust comparison proof.
Case/Unicode retirement aliases and concurrent-arrival GAP-001 remain separate.
No live device, source library, package or installed app changed.

## November27 case/composition reference survival — source44

Actual read-only playback reaches canonical generated audio through case-only
and NFC/NFD Classic peers. With that canonical path still owned and an outside
Classic-only playlist retained, ordinary selected Delete commits then removes
the shared file; both baseline survivor assertions fail. Exact canonical writer
guards do not identify a semantic reference through a different surviving spelling.

Python now filters removed assets with its existing conservative NFD/casefold
identity, preserving physical spellings for publication. Both planners reuse it.
Rust row retirement mirrors pinned NFC/lowercase policy; direct dependency edges
reuse already locked normalization0.1.26 without any package/vendor update.
148 affected cases pass in249.901s, including successful requested removal and
peer raw rows/membership/bytes/inode/mtime/shared Plus retention. Renderer7+4+2,
lint/types/layout/review pass; initial missing adapter lock edge corrected before
complete build success. Python full casefold is broader than Rust lowercase;
do not generalize two compiled cases into universal Unicode/filesystem or firmware
acceptance. No source authority, SQL implementation or publication protocol changed;
GAP-001 stays open.

## GAP-001 and GAP-002 — current disposition, November26

All four initial probes below ran against installed180's production baseline with
existing generated TEMP builders. No runtime/test code changed for those probes; no real AppData, native library,
network, media collection, mounted device or real app was accessed. The private
reproducer injects an arrival at the actual final publication/rollback boundary,
then asserts its loss; this confirms a defect rather than testing a proposed fix.
Each fixture and its DB/audio payloads retired through TemporaryDirectory cleanup.
Descriptions below retain the initial baseline trigger; dispositions distinguish
the current source fixes from still-open families.

| Checklist gap | Current reproduction and production boundary | Disposition / next required oracle |
| --- | --- | --- |
| GAP-001: CDJ expected-absent publication | Actual `make_plan`/`commit`; create foreign media after `_check_baseline` but before `CdjSession.atomic_copy`. `_publish` uses `device_staging.staged_output` → replacing `os.replace`. Commit succeeds, foreign bytes disappear and the journal retires. | **Confirmed open, P1.** Atomic no-replace admission for expected-absent leaves; exact ownership for intended replacements. Existing pre-plan conflict tests do not cover this late arrival. |
| GAP-001: CDJ recovery | Crash an actual commit after a native catalog publication; whole-set `recover` preflight succeeds; inject foreign bytes immediately before saved backup restoration. `CdjSession.rename` replaces them and the journal retires. | **Confirmed open, P1.** Claim/verify exact current occupants, no-replace restore and retain conflicting evidence. A whole-set hash preflight alone leaves this race. |
| GAP-001: stock acknowledged copy | Initial baseline: actual two-song stock plan/commit verifies and accepts a new copy; `on_track_committed` installs a different foreign inode; a later iTunesDB write fails. The path-only `copied` list permits rollback to unlink the replacement and report `rolled back`. Original synthetic iTunesDB stays exact. | **Covered source fix below.** Capture inside the live verified receipt, exact entity claims and fresh catalog-reference barriers now reject replacement/adoption. Retained final claim-disposal and broader rollback boundaries remain separate; the initial path-only trigger is historical. |
| GAP-002: native removal restoration | Initial baseline: actual generated encrypted `RemovalStore.apply`; Trash move succeeds then raises; another audio file arrives after `_recover_locked` vacancy preflight and before `os.rename(trashed,path)`. Rollback overwrites it and retires its journal; original synthetic DB stays exact. | **Covered source correction for this trigger.** No-replace audio/resource restoration, pinned-parent/entity guards and durable restore markers retain collisions. Final claim disposal and broader legacy recovery remain open; GAP-002 is not closed wholesale. |

Subsequent source disposition: stock acknowledged-copy rollback now captures an
exact entity inside the verified copy receipt and retires it through a no-replace
claim with fresh catalog-reference barriers. Replaced, changed or externally
adopted media retains recovery attention. Removal adds no-replace audio/resource
restoration and durable XML entity claims. Follow-up original-parent/audio-entity
guards and equal-byte foreign-resource claim retention pass51 affected cases,
including five actual cold subprocess regressions. The November27 source-only
resource-restoration checkpoint below covers republication without an original
claim. Final claim retirement remains open. Installed/native acceptance is
recorded separately; these new changes have fixture coverage only.

November27 read-only stock reconciliation: the original copied-path and external
adoption findings are already covered by source regressions in `test_stock_ipod`
and `test_stock_delete_filesystems`; no new fix is needed for those triggers.
`stock_delete.retire` still has a separate final name-based disposal interval:
its last claim/FD check precedes parent checks and session revalidation, then
`unlink`. A claim-name replacement in that interval is a static unresolved lead,
not a fresh executed reproduction. Another pre-unlink check only narrows it.
Cold conflict receipts remain non-authoritative and cannot grant automatic
deletion. Preserve that distinction rather than reviving the old path-only fix.

### November27 source-only removal resource restoration

A fresh generated process-loss regression confirms that, after a resource was
removed and its original claim retired, a different inode containing identical
bytes could satisfy rollback and retire the journal. The test fails on the
baseline because recovery raises no attention. Hash equality alone cannot supply
the missing original/restored entity ownership.

Resource rollback now accepts an existing original only by its confirmed entity.
A newly materialized backup receives a small per-resource restore marker inside
the existing operation plan folder, binding operation/source, original parent,
exact staged entity and accepted digest before no-replace publication. Cold
recovery verifies the complete set before sibling restoration and resumes that
exact stage or published entity. A foreign equal-byte occupant, changed marker
or unknown stage retains evidence and the journal. Marker publication that
succeeds before reporting storage failure retains its stage for fresh recovery.
A stage with no durable marker remains an honest manual-recovery hold; it is
never adopted by digest or silently deleted.

52 selected removal-store/native-only/controller cases pass with zero skips,
including the new original-claim-absent survivor regression, cold recorded and
published prefixes, equal-byte replacement, marker tampering, late marker-storage
failure and unrecorded-stage refusal. Existing exact SQL/XML/audio, authority,
legacy-parent, cold process-loss and durable ACK controls remain intact. Scoped
independent review found and helped cover the storage-uncertainty and unrecorded-
stage boundaries. Engine lint/types pass. Final original/XML claim unlinks and
broader legacy ownership remain open; GAP-002 is not closed wholesale. No actual
native library, app, device, Keychain or authority activation participated.

The later same-day byte-capture follow-up independently changes a generated
backup after whole-set preflight and before restoration reads it. The old path
published those different bytes while its marker kept the expected digest and
retired the journal. Captured raw bytes now match the accepted resource digest
before any stage/marker, and landed-FD verification uses that same digest.
All38 store cases pass, including the new red-to-green race, evidence retention
and correct retry after restoring only the generated fixture backup. This does
not close final claim-unlink or broader legacy ownership gaps.

CDJ's attempted ownership fix failed independent review and the generated exFAT
positive publication test. It was quarantined privately; the transaction module
and tests are restored to baseline. Both CDJ rows above remain current open P1
failures. Atomic no-replace support cannot be assumed across filesystems; an
unsupported primitive, equal-byte digest match or a fresh preflight does not
complete the portable publication/recovery protocol. No support was dropped and
the positive FAT32/exFAT oracle remains intact.

The six nearby existing controls all passed once: CDJ pre-plan unowned conflict
and crash recovery; removal pre-admission drift/shared-file retention and error
after atomic Trash rename; stock database-failure cleanup; device copy/source-drift
publication. These controls omit the final-boundary foreign arrivals above, so
their success and the earlier complete release gate do not close either gap.

### November27 source-only CDJ preservation checkpoint

The ordinary generated-data probes are now reproducible from the checkout:

```sh
PYTHONPATH=. .venv/bin/python scripts/prove_cdj_file_preservation.py
```

This is an **open-finding acceptance probe**, not a release-gate test or a fix.
It has no target/source-path option and uses only TemporaryDirectory fixtures.
The uncontended export succeeds; both explicit unrelated-byte survivor assertions
fail on the current baseline. The command truthfully exits1. `--case publication`,
`--case recovery` and `--case control` select one boundary. No expected failures,
skips or release-test exclusions were added. A green release gate does not imply
these probes pass. The future fix must promote these assertions into the affected
discovered transaction/recovery suite, alongside the real filesystem positives.

Publication injects distinct foreign media at actual `CdjSession.atomic_copy`
entry, after the final `_check_baseline`. Recovery interrupts a real commit after
its first native catalog, passes whole-set recovery preflight, then installs a
distinct foreign catalog immediately before backup-to-live `CdjSession.rename`.
The candidate overwrites the first survivor; original backup restoration overwrites
the second. No live source, mount, AppData or real app participates.

**Bounded design, incomplete:** current `staged_output` and `CdjSession.rename`
use replacing rename. Setting `replace=False` alone is invalid: observed exFAT
rejects `RENAME_EXCL`, and the positive FAT32/exFAT export contract remains required.
An exclusive `O_CREAT|O_EXCL` descriptor could reserve a new unindexed audio leaf
and allow its copy/readback before catalog publication. That is only one proposed
subprotocol: partial visibility, interrupted creation before a durable entity
witness, cancellation and cold cleanup still need proofs. It does not establish
atomic catalog replacement, backup restoration or safe retirement.

A complete protocol must distinguish absent creation, owned replacement,
restoration and disposal; retain exact entity/parent ownership through readback
and compensation; and durably record interruption states before their mutations.
After claiming an occupant, verify that exact claimed entity before any disposal.
An equal digest cannot adopt a foreign inode. Preserve unexpected occupants and
original backups with actionable recovery; never substitute a replacing fallback.
Portable atomic catalog publication is still an unresolved primitive/protocol
requirement, not an implemented claim.

### November28 filesystem primitive recheck

The defect-first pass tested newly created private128MiB FAT32/exFAT images,
using the existing image fixture's exact attachment/identity/cleanup guards.
No physical USB, live source or user media was accessed; both images detached
and retired cleanly. Compact results and the generated-only probe are in
`~/Library/Logs/Soundbox/reentry-review-20261128/`.

On this measured exFAT implementation, exclusive rename to an absent name,
swap, hard link and data exchange returnENOTSUP; occupied exclusive rename
returnsEEXIST and preserves the occupant. Exclusive create also returnsEEXIST
without changing an occupied file. FAT32 exclusive-rename controls succeed when
absent and refuse occupancy. Its swap call returns0 but behaves as replacement,
so a successful syscall return alone is not proof of swap semantics. These are
bounded observations, not firmware or universal filesystem certification.

`cdj-filesystem-primitives.json` retains results and post-operation byte checks;
`private-file-lease.json` recordsEPERM for file/directory leases on own TEMP data.
An additional generated-image/owned-child probe verifies that keeping a file
descriptor open, with or without exclusive `flock`, does not prevent another
process replacing, unlinking or editing that file on either filesystem. Original
descriptor bytes survive namespace replacement, but the public name changes;
same-inode edits change the descriptor's bytes too. `cdj-open-exclusion.json`
records all12 cases and clean image retirement. This closes the specific
open-file/exclusive-flock exclusion lead without assuming a volume capability
bit supplies mandatory ownership.
The SDK exposes no expected-entity compare-and-rename/unlink argument. Apple's
[rename contract](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/man/man2/rename.2)
conditions exclusive/swap behavior on filesystem support. Its
[lease implementation](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/vfs/vfs_subr.c)
requires a private entitlement. Ordinary advisory locks do not exclude other
exporters. The reviewed
[Disk Arbitration claim path](https://github.com/apple-oss-distributions/DiskArbitration/blob/main/diskarbitrationd/DARequest.c#L151-L250)
records arbitration callbacks/ownership; it does not establish mandatory
filesystem namespace exclusion.

Exclusive final-file creation can protect absent names, with durable creation
intent/entity records and descriptor copy/readback. A crash before its entity
record remains unknown and must preserve the occupant. Accepting temporarily
incomplete catalogs would relax visibility only; it would not solve freeing an
occupied public name or final disposal. Claim-and-verify can retain a foreign
replacement, but may already have displaced it; returning its exact entity has
the same no-replace problem. In-place descriptor writing also cannot exclude a
newer same-inode external edit. More preflight does not close those intervals.

The initial compatibility question therefore was withdrawn as insufficient.
Sonny asked whether a USB was needed and suggested hardware testing could wait;
no physical device is required for the current filesystem proofs, and that reply
does not approve weaker preservation, dropping exFAT support or a privileged
writer. No complete portable protocol was established. GAP-001/002 remain open;
keep enforced external-writer exclusion and any contract/architecture change
separate from the independently validated catalog/conversion/tooling fixes.
The [USB isolation proposal](usb-write-isolation-design.md) records a candidate
enforced-lease architecture and its first required proof. It changes the current
app-only installation boundary and is not approved or implemented.

### Required preservation proof

Proof must include arrival/replacement at the final syscall, both distinct-byte
and equal-byte foreign entities, parent/remount changes, crash before and after
each ownership/receipt transition, cancellation and fresh-process recovery.
Successful nonconflicting exports and rollbacks must pass on generated FAT32 and
exFAT images; refusal-only results cannot close the finding. Preserve both native
catalogs, unselected rows/shared media and newer coherent rekordbox exports.
The same review must cover initial journal publication, final/rollback manifest
publication, new-file rollback unlink, backup retirement and journal retirement:
they currently share earlier-observation/path-only ownership boundaries. No
transaction implementation changed at this checkpoint; RC-D01/D02 remain open.

Compact evidence: `~/Library/Logs/Soundbox/rc-20261126/gap-001-002-results.json`;
private reproducer SHA256 `f8e5f5ff2342d7b85b3da917406e288f7bf56e6ca56a1b88e8985ee12080bfb8`.
Initial reproduction: `PYTHONPATH=. .venv/bin/python` plus that directory's
`prove_gap_001_002.py`. It creates only owned temporary fixtures and asserts the
baseline loss; it is diagnostic evidence, not a fix-acceptance test. Its recorded
result was four preservation failures plus six passing existing controls. Current
stock/removal fixes use the dedicated regression modules above; do not replay a
loss-asserting script and treat its changed outcome as acceptance. Installation of180 and
its preserved native curation do not certify the RC's destructive operations.

See the [critical ledger](critical-audit-2026-11.md)
for the original findings and broader unfixed families. The [RC checklist](rc-beta-checklist.md)
retains both gap checkboxes until focused fixes and independent recovery/ownership
regressions actually pass.

[November26 RC results](rc-beta-results-2026-11-26.md) record accepted local delivery
and the separately confirmed display/manual-ACK and installer-preflight defects.

## Queued artist catalog findings — November27 source-only

These findings were reproduced with ordinary production entry points and
generated TEMP state while the combined eight-fix source gate remained frozen.
They are not fixed by that checkpoint. Both have later scoped source fixes
below, outside its frozen input set.

- **Refused rename falsely accepted (GAP-007):** actual dialog `_dispatch` calls
  `_on_catalog_action`/`_apply_catalog_action`/`_apply_merges`. The default metadata
  controller refuses unavailable native saving with zero canonical saves/native
  jobs, yet unconditional `done(True, None)` changes row text and `_ROLE` and
  reports `updated`. Required fix: propagate durable admission refusal, preserve
  the row and distinguish accepted pending native intentions from completion.
  **Later source-only fix:** `_apply_merges` returns durable acceptance, the
  dialog keeps its row/binding on refusal/failed native or legacy save, and
  accepted native work reports pending.27 affected alias/catalog/thumbnail tests
  pass with lint. No native publisher/authority changes or installed acceptance.
- **Queued source selection retargets catalog Delete:** start actual
  `_start_rekordbox_refresh(B, selection=True)` while A is current, then open A's
  actual modal catalog. A generated QObject reader's `finished` delivers through
  `_finish_refresh_worker`/`_on_refresh_done` inside that modal and real
  `_bind_library_artwork` binds B. A still-visible old row for numeric ID1 deletes
  B's unrelated avatar; A's avatar survives. Source replacement was not forced;
  only reader data and unrelated presentation/discovery adapters were doubled.
  Required fix: opening source/restore generation and row-specific track pins,
  current effective-artist checks, then existing worker artwork guards. A fresh
  same-source identity-preserving readback must remain usable. Rename/delete
  must respect shutdown/maintenance admission too.
  **Later source-only fix:** the modal captures repository/restore generation,
  artwork scope owner and per-row source/song pins; each dispatch checks those
  owners and the current effective artist before reaching the existing action.
  Exact same-source refresh stays admitted; source A→B→A, replaced song, artist
  regrouping, restore, shutdown and maintenance refuse without retargeting.
  Seven final modal ownership controls pass;46 affected ownership/alias/artwork/
  dialog cases also passed before the four additional ownership controls.

Neither result grants native authority or constitutes live source/app/network
acceptance. That checkpoint's combined full gate failed; its separate79-case Cocoa
phase passed. Later baseline/repaired-tree checks and installed acceptance have
separate scopes; use HANDOFF for current evidence.

## Follow-up recovery and Restore reproductions — November26

November27 portable-history design follow-up: a generated direct `catalog` call
accepts two logical imports claiming the same native ID/UUID/path, even when the
other alias is unselected. Unique current/history and foreign-source controls
pass without opening audio. This is a read-API inconsistency/defense-in-depth
lead, not a proved normal-GUI defect: actual refresh already rejects duplicate
claims through `shared_imports.project`, clears source verification and prevents
Graveyard scans. No production change is justified from that probe alone.

Keep the shared-validator design incomplete. The existing read API intentionally
accepts partial binding dictionaries without `canonical`; mandatory full
`Binding.validate` would break that contract. Worker capture currently includes
all bindings while its GUI publication key fingerprints only selected locals.
A future validator needs the same detached bounded conflict-neighborhood input
in both places: selected bindings and same-source aliases claiming their native
IDs. Prove legacy partial/full behavior, added-unselected-conflict invalidation,
unrelated/foreign stability and GUI cost. This does not authorize backup-scope
expansion, native Restore, authority changes or live-state inspection.

The earlier six generated process-loss conversion/locator journals demonstrated
missing independent startup discovery. Current `recover_before_read` includes
both exact authority loaders; actual RefreshWorker preflight recovers before its
reader. Existing `test_prep_cues` cases exercise each sole authority, six process-
loss subcases, DELETE/WAL, exact SQL/XML/audio/original bytes, idempotence, unknown
journals and foreign/invalid permissions. The [historical handoff](archive/handoff-through-2026-11-28.md#active-source-safe-rc-follow-up) records the earlier47-test
result. November27 read-only reconciliation corrects this stale pending-fix note;
no new execution or installed/native-backend acceptance is claimed. The separate
chunk24 controller test-wait timeout was resolved after Sonny returned. Later
source-only conversion/Locator/ACK fixes cover newly captured per-ID alias proof,
metadata/origin/pin transfer and physical-transition scheduling/recovery; see the
current row above and [conversion contract](cdj-media-compatibility.md). Legacy
receipts cannot infer missing raw-alias proof. Fresh native/device/installed
acceptance and unrelated GAP-005 queue/format boundaries remain separate.

The earlier accepted-folder Restore reproduction is also covered in current
source: Backup/Restore refuses while `_import_tasks.pending` retains running or
finished-unretired expansion/probes through join/callback. Existing actual-window
controls verify refusal before maintenance, joined durable import and exact
backup/restore; chunk28 records this reconciliation without a fresh run. Source
switch already blocks the owner; forced Library replacement is not a demonstrated
A→B→A bypass. Earlier owned-fixture receipts are under `rc-followup-20261126/` in
SoundBox’s private logs, not current live-source or restoration permission.
