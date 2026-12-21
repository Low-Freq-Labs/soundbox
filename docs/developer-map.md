# Developer map

Use [runtime contracts](runtime-contracts.md) for invariants and
[HANDOFF](HANDOFF.md) for actual installed identity. This map follows current code.

## Entry points

| Area | Start here |
| --- | --- |
| Launch and readiness | `soundbox_app.py`, `desktop/application.py`, `desktop/startup.py`, `desktop/startup_preparation.py` |
| Window composition | `desktop/app.py`, [desktop guide](../desktop/README.md) |
| Source-neutral models | `soundbox/library.py`, `soundbox/engine.py` |
| Canonical state | `state_repository.py`, `state_records.py`, `state_io.py` |
| Background ownership | `desktop/task_owner.py`, `soundbox/device_operations.py` |
| Browser playback policy | `desktop/browser_playback.py`, `desktop/playback_navigation.py`, `desktop/playback_loading.py` |
| Pure device-plan choices | `soundbox/device_plan_selection.py`; filesystem proof and commits stay with their firmware owner |
| Native reads/writes | `rekordbox_db.py`, `native_transaction.py`, domain `rekordbox_*` modules |
| Native playback | [PLAYER](PLAYER.md), [native guide](../native/README.md) |
| Device routes | [DEVICES](DEVICES.md), `stock_ipod.py`, `dual_ipod.py`, `cdj_*`, `sync.py` |
| Optional providers | `soundbox/providers.py`, [personal guide](../soundbox_personal/README.md) |

Normal window geometry restores from already loaded settings before UI construction
can create a native player host and top-level QWindow. This keeps queued native
resize events consistent with the saved rectangle. Successful shutdown captures
the final browser/window preferences once across close and about-to-quit callbacks.

## Identity vocabulary

A source is kind/path/library ID together. `Track.track_id` is the logical key;
`native_id`, native UUID and exact raw native path identify its source record.
Verified registration bindings can preserve a local key across native registration.
They cannot attach stale curation to another same-ID song.

Observations include cached cells, catalog rows and file epochs. They grant no
write permission or lasting freshness. Requests freeze selected identities,
typed predecessors, desired values and native protocol clocks. Journals retain
in-flight effects; receipts reconcile completed effects without granting another
operation. ACK means verified native results are durably incorporated in canonical
state, not merely that SQL committed or a widget repainted.

## Trace a metadata Save

1. `desktop/track_info.py` and `inline_metadata.py` capture the selected
   source/song, raw cells, catalog IDs and repository/Restore owner. Track Info
   also prepares complete artwork before showing the editor.
2. `metadata_admission.MetadataIntentAdmission` validates prepared facts and
   accepts bounded, ordered RAM gestures with native permission epochs. Pending
   cells appear immediately while active writers finish. Authoritative settings
   remain unchanged; acceptance is not durability.
3. Once the shared lane and artist context are ready, the helper constructs the
   existing complete Save or legacy Title/Artist plan. `state_commit` persists
   sparse queue, curation and token leaves on its worker before source dispatch.
   Local/XML edits use sparse override/information leaves without a native job.
4. `MetadataController` and `MetadataSaveController` retain the existing ordered
   capture/write/readback phases. Prepared profile facts choose a protocol; the
   source worker verifies actual canonical values, fresh authority and native
   eligibility. A qualified missing permission binds there. All changed field
   requests freeze before the first SQL apply.
5. `native_transaction` holds physical source exclusion and recovery locks.
   Domain SQL allowlists, full-row CAS, bookkeeping and journals remain owned by
   their existing protocols. Same-field successors name exact predecessor
   operations; only their verified ACK results transfer raw predecessors.
6. Independent readback checks native ID/UUID/raw path and values. A worker
   canonical commit advances cursor/results, successors, curation and retirement
   work together. Joined ACK publication preserves newer drafts and unrelated
   state. Receipt compaction requires a fresh exact canonical ACK proof.

`metadata_fields` separates display values from raw types; `metadata_save` owns
whole-gesture framing. `metadata_queue.MetadataQueueTurn` carries the admitted
legacy group/import owner. Neither prepared display facts nor a queue grant
source authority. Failed RAM admission retains its input and any frozen plan.

`desktop/metadata_presentation.py` prepares artist registries, context and changed
base rows on a worker. The window publishes only under the original library,
curation roots, repository epochs and row-generation guards. Sparse pending-cell
updates retain occurrence, selection and draft owners; artwork retry follows
local durability and the prepared artist context, preserving existing covers.

## Trace a bulk cleanup

[First launch](first-launch.md#cleanup) records the cleanup choice.
When cleanup starts, `soundbox/source_truth.py` prepares the frozen targets.
`desktop/metadata_controller.py` selects eligible groups and
`desktop/metadata_batch.py` tracks the ordered requests and shared readback.
`soundbox/metadata_transaction.py` rehearses each group and verifies its
journal against the recovery copy. The controller stages acknowledgements
in order and publishes the group after the state worker commits it.
See [browser responsiveness](browser-responsiveness.md) for view reuse.

## Trace a Graveyard Delete

`removal.RemovalController` opens one immediate cached-selection confirmation.
Its approved review uses `SourceIntentAdmission`; a derived ID mask hides pending
rows while the persistent footer leaves normal browsing and editing available.
Pure `rekordbox_removal_plan` approval checks bind source, IDs, paths and cached
physical epochs without gesture I/O. Selected earlier edits settle first.

Fresh native planning and apply retain their source/resource/journal checks on the
shared source worker. The controller keeps its logical source turn across the
asynchronous `removal_checkpoint` confirmation, final ACK or proven-absence local
checkpoint. `StateCommitter` persists the sparse state/cache pair before the
helper publishes owned leaves, preserving newer RAM work. Its callback-scoped
readback proof admits only that exact already-durable model publication. It cannot
be reused for a source switch or ordinary refresh. Errors retain exact custody;
prephysical refusals reveal rows, while possible physical effects remain pending.

## Trace cue and grid edits

`prep_controller.PrepEditController` and `prep_state.PrepStateLane` retain ordered, track-bound RAM
commands across mixed cue/grid gestures and cross-track revisits. Pending cues
and grid previews remain separate from durable state. Prepared grid commands
carry issued observed-queue captures; other admissions compose against current
jobs and their acknowledged operation prefixes on the shared state lane.
`GridRequest` covers shift, downbeat, BPM, double and halve operations;
`CueRequest` carries Hot/Memory changes.

For local analysis, the pending prep queue and matching `analysis_results`
grid/cue drafts publish in one canonical patch. Native jobs retain their existing
source capture, permission, transaction, readback and ACK protocols. An older
in-flight source result precedes newer queued gestures; failed or stale owners
remain attention instead of silently losing accepted input.

## Native permission and recovery paths

`native_permission_catalog` describes closed domain capabilities. Admission and
repository modules bind first use to actual source facts. The desktop broker
captures source/repository ownership plus exact canonical selected values.
Browsing prepares candidates; a durable operation owns permission publication.

Existing narrower, revoked and incomplete records keep their meanings. Settings
metadata revocation blocks while RAM metadata admission or its error remains,
then drains admitted source/ACK/retirement owners. `metadata_permission_lifecycle`
uses shared locks and exact namespace/slot epochs to disable only the selected
grant; it does not issue or re-enable one.

An exact configured legacy metadata grant can admit a gesture without a first-use
broker candidate. That prepared fact grants no SQL authority: the source worker
still reloads its permission and verifies the actual source before writing.

`native_recovery_scope` discovers standard shared-root journals before refresh.
Only original scopes and their reloaded permissions may recover them. Unknown
records and same-physical aliases with unfinished recovery block publication.

## Trace device publication

1. [Device classification](../soundbox/device_profile.py) selects a single
   route from the mounted layout. [Connection preparation](../desktop/device_connections.py)
   reads the USB browser snapshot before the sidebar exposes the target.
2. For generic USB playlist exports, `MainWindow._begin_cdj_export` calls
   [CdjExports.enqueue](../desktop/cdj_exports.py). Settings requests use
   [CdjDeviceMixin](../desktop/cdj.py). The export controller waits for the
   required source edits, then plans or extends the selection through
   [cdj_export](../soundbox/cdj_export.py).
3. [cdj_transaction](../soundbox/cdj_transaction.py) checks the mount and
   candidate hashes. The USB journal and matching Mac receipt precede mutation.
   The manifest publishes last. Both generic and legacy CDJ requests must
   refuse an iPod layout before publication.
4. [IpodExports](../desktop/ipod_exports.py) owns iPod sessions. Stock, dual
   and Rockbox exports use durable checkpoints and firmware-specific writers.
   Dual boot coordinates the stock database and Rockbox files in one transaction.

The [device guide](DEVICES.md) describes cancellation and recovery.
`transaction_outcome` owns retirement of affected rollback payloads. Changed
or ambiguous foreign objects stay protected.

## Worker and state boundaries

Task adoption precedes start; ownership lasts through finished delivery and join.
Cancellation is cooperative. Source departure, Restore and Quit include RAM
metadata/prep admission and joined canonical/source writers in their drain gates.
Unpersisted failures keep the transition open; durable failure retention requires
its existing exact recovery proof. Accepted work cannot land in a newer owner.

`desktop/state_commit.py` decodes committed leaves on its worker before guarded
GUI publication. Prep queue conversion fully validates the fresh canonical queue
and may reuse observed grid/cue subtrees from an exact current issued capture
after exact JSON comparison. Repository generations and recursive revisions
fence reuse. Numeric type or zero-sign changes prevent component reuse; expired
captures refuse publication.
These presentation owners grant no source authority. A durable commit whose GUI
preparation fails remains a durable attention result.

`library.json` and referenced records are inseparable. Use the state repository
for snapshots, patches and Restore. Canonical error handling must preserve another
writer's newer saved intention, including when reporting permission failure.

Production stays independent of tests/research. Inspect fixture setup before
adding IO: an isolated AppData directory alone does not disable devices, native
configuration discovery or account access. Use [test-release-gate](test-release-gate.md)
to select checks; writer/SQL/journal/ACK changes require affected recovery coverage.

## Trace a selected-track load

1. `MainWindow._open_track` validates the selected source/song and occurrence.
   `playback_loading.PlaybackLoadController` reserves the `PlayerBar` load token,
   stages navigation and asks the window to capture `PreparedTrackLoad` inputs.
   Its start/cancel callbacks commit only their navigation sequence. A typed
   `StartedTrackLoad` returns the accepted token, captured selection stamp and
   committed cursor for the window's GUI publication. Browsing elsewhere does
   not replace the accepted load owner.
2. `PlayerBar.play_track` advances the analysis generation, clears old surface
   ownership and starts native decoder opening alongside
   `waveform_preparation.WaveformWorker`. `audio_decode.qt_detail_peaks` supplies
   analysis decoding to selected, background and explicit analysis workers.
3. The worker validates the source-bound SBA5 manifest and sections. The manifest
   can publish cues/grid before complete overview/detail; it is not ready playback.
4. `NativeDeckBackend.set_complete_analysis` groups both waveform scales under
   the generation guard. The main thread receives prepared data, retaining live
   cue/grid overrides and the latest transport intention.
5. `PlayerBar._try_pending_autoplay` positions the deck, waits for its full
   waveform gate and then honors Play/Pause or held CUE intent. A nonzero seek
   also waits for decoder duration. Native code owns actual audio readiness.
6. `TaskOwner` retains each waveform worker through finished delivery and join.
   New selection fences stale results; shutdown drains before native teardown.

`waveform_view.WaveformBar` owns waveform interaction and prepared marker geometry;
`cue_panel.CuePanel` owns Hot/Memory controls. `player.py` re-exports the existing
player entry points while retaining transport, load generations and worker joins.
`browser_playback` consumes per-call rows/scalars and owns occurrence mapping,
selection stamps and autoplay candidate policy. Arrow refresh checks the bound
song and visible occurrence scalars without constructing every song pin; an
unloaded player needs no browser projection. Deliberate loads still capture a
complete supplying order. `app.py` retains widget reads and GUI publication and
remains a large composition/orchestration owner. See [load measurements](player-performance.md) and
[naming](code-style.md).
