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
| Native reads/writes | `rekordbox_db.py`, `native_transaction.py`, domain `rekordbox_*` modules |
| Native playback | [PLAYER](PLAYER.md), [native guide](../native/README.md) |
| Device routes | [DEVICES](DEVICES.md), `stock_ipod.py`, `dual_ipod.py`, `cdj_*`, `sync.py` |
| Optional providers | `soundbox/providers.py`, [personal guide](../soundbox_personal/README.md) |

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

1. `desktop/track_info.py` captures the selected source/song, raw cells, catalogs,
   opening repository owner and complete artwork before showing the editor.
2. `MetadataController.enqueue` and `MetadataSaveController.enqueue` validate the
   complete gesture and stage curation, overlay tokens and a versioned Save record.
3. Canonical admission precedes source dispatch. Default profile selection uses
   prepared facts; a supplied factory remains an explicit separate route.
4. The source worker verifies actual saved selected values. A qualified missing
   permission binds there, before a store captures native requests.
5. `rekordbox_metadata_field_store` freezes all changed field requests before the
   first apply. Same-field successors wait for the exact predecessor ACK result.
6. `native_transaction` holds physical source exclusion and recovery locks;
   each domain keeps its SQL allowlist, full-row CAS and bookkeeping law.
7. Independent readback checks native ID/UUID/raw path and values. `state_commit`
   atomically saves cursor/results, successors, curation and receipt-retirement work.
8. Verified Library publication follows joined canonical ACK. Receipt compaction
   requires a fresh exact ACK proof; newer drafts and unrelated state survive.

`metadata_fields` separates display values from raw types. `metadata_save` owns
whole-gesture framing and causal predecessors. `rekordbox_ordinary_*` adapts the
bounded everyday fields without reinterpreting existing requests or journals.

## Native permission and recovery paths

`native_permission_catalog` describes closed domain capabilities. Admission and
repository modules bind first use to actual source facts. The desktop broker
captures source/repository ownership plus exact canonical selected values.
Browsing prepares candidates; a durable operation owns permission publication.

Existing narrower, revoked and incomplete records keep their meanings. Settings
metadata revocation uses `metadata_permission_lifecycle` under shared locks and
exact namespace/slot verification. It does not issue or re-enable a grant.

`native_recovery_scope` discovers standard shared-root journals before refresh.
Only original scopes and their reloaded permissions may recover them. Unknown
records and same-physical aliases with unfinished recovery block publication.

## Trace device publication

`desktop/cdj.py` captures explicit selection/target, drains required source work
and calls `cdj_export`. `cdj_source` takes native metadata/cue/tag snapshots;
`cdj_transaction` binds candidate hashes, affected old objects and the manifest.
The USB pending journal and matching Mac receipt precede mutation; the manifest
publishes last. Recovery preserves changed/ambiguous foreign objects.

Stock/dual/Rockbox use selected durable export checkpoints and separate transaction
engines. Dual boot coordinates inner stock and outer files as one operation.
`transaction_outcome` owns affected rollback-payload retirement. A device role,
physical attachment and a remembered identity are distinct.

## Worker and state boundaries

Task adoption precedes start; ownership lasts through finished delivery and join.
Cancellation is cooperative. Source departure, state replacement and shutdown
cannot discard accepted work or deliver it into a newer owner.

`library.json` and referenced records are inseparable. Use the state repository
for snapshots, patches and Restore. Canonical error handling must preserve another
writer's newer saved intention, including when reporting permission failure.

Production stays independent of tests/research. Inspect fixture setup before
adding IO: an isolated AppData directory alone does not disable devices, native
configuration discovery or account access. Use [test-release-gate](test-release-gate.md)
to select checks; writer/SQL/journal/ACK changes require affected recovery coverage.

## Trace a selected-track load

1. `MainWindow._open_track` captures the selected source/song and navigation
   context. Its accepted `PlayerBar` load token fences deferred acquisition and
   fade continuations; browsing elsewhere does not replace that accepted owner.
2. `PlayerBar.play_track` advances the analysis generation, clears old surface
   ownership and starts native decoder opening alongside `WaveformWorker`.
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

`player.py` currently also contains Qt decoding, waveform interaction and cue
controls. `app.py` remains a large composition/orchestration owner. The file map
does not imply those responsibilities have already been fully separated.
See [load measurements](player-performance.md) and [naming](code-style.md).
