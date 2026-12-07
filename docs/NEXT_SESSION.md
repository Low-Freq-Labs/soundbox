# Next session: structural cleanup

Sonny explicitly requested this plan at session wrap-up. Structural cleanup is
still outstanding. This is the next authorized scope, not a recovered roadmap.
Keep the installed build 193 as the working baseline while making reviewable,
behavior-preserving changes in source.

## Baseline and boundaries

Read [HANDOFF](HANDOFF.md), [AGENTS](../AGENTS.md), [runtime contracts](runtime-contracts.md),
[gotchas](GOTCHAS.md), [player](PLAYER.md) and the relevant folder guides first.
The latest complete gate passed 7,561 tests: 7,475 offscreen and 86 Cocoa, with
zero skips or expected failures. The production-code fingerprint still matches
installed 193; developer tooling and documentation were added afterward.

Preserve the accepted centered transparent 412 × 85 white SVG splash and complete
first frames. Opening-beat tuning applies only to future SoundBox analysis;
existing native/manual analysis remains authoritative. Preserve curation, source
audio/conversions, supported rekordbox writes, worker joins and durable saves.
The friend beta target assumes rekordbox 6 on the supported Mac platform.
Version 7, a standalone database, new features, source/device operations, choosing
a project license and setting up hosted CI are outside this cleanup session.

## Execution order

1. **Map and measure before moving code.** Recheck the current source tree and
   installed identity. Trace player preparation, GUI publication and ownership
   through shutdown. Run the existing offline cached-load probe before edits;
   retain first-use and repeat results for all waveform modes. Inspect current
   imports and test patch targets before choosing exact extraction files.
2. **Separate selected-track preparation first.** Start with Qt audio decoding
   (`qt_detail_peaks`) and `WaveformWorker` in `desktop/player.py`. Proposed owners
   are `desktop/audio_decode.py` and `desktop/waveform_preparation.py`; verify the
   boundaries before creating them. Update `desktop/workers.py` and
   `desktop/analysis_priority.py` to import the actual owner. Keep PlayerBar's
   accepted load tokens, generations, signals and transport semantics intact.
   Preserve existing entry points where callers still need them. Update tests
   to patch the correct owner without weakening their behavioral assertions.
3. **Separate player presentation in a subsequent small batch.** Move waveform
   interaction and cue controls into cohesive view modules, proposed as
   `desktop/waveform_view.py` and `desktop/cue_panel.py`. PlayerBar remains the
   transport/composition owner. Keep the native C ABI, rendering math and audio
   callback unchanged. Each extraction must pass affected checks before the next.
4. **Reduce one MainWindow responsibility at a time.** Once the player batch is
   stable, trace browser-to-player loading/navigation in `desktop/app.py` and
   `desktop/playback_navigation.py`. Define explicit captured inputs/results and
   a narrow GUI publication boundary before extracting a controller. Avoid a
   new controller with unrestricted access to the whole window. Preserve duplicate
   occurrences, supplying-view order, source pins, selection and autoplay intent.
5. **Polish the touched code and its developer map.** Use complete domain names
   and unit suffixes at boundaries, one guard/action per line, explicit worker
   ownership and accurate comments. Remove the obsolete player roadmap/LRU
   comments when touching their paths. Follow [naming and structure](code-style.md).
   Record exactly which modules received manual semantic review; a static scan
   is not an every-line review. Update short folder guides with actual ownership.

The device planners and dense metadata/playlist transaction orchestration remain
confirmed findings in [the assessment](beta-readiness.md). Keep their writer,
SQL, permission, journal, receipt and ACK semantics unchanged in this first
cleanup batch. Do not expand the work into a blanket transaction rewrite or
reorganize the shared UI fixture merely to reduce file sizes.

## Validation and acceptance

- Reserve exact files before implementation. If work is parallelized, use the
  [coordinated implementation/independent validation process](release-workstreams.md)
  with nonoverlapping reservations and evidence against exact source inputs.
- Use the suite planner to select affected player, analysis, waveform, UI and
  state-lifecycle checks. Retain complete-surface, cue/grid, rapid replacement,
  newer-intent, early Quit, failure/retry and joined-cancellation assertions.
  Native input/appearance changes need Cocoa/render checks. Writer/SQL/journal/ACK
  changes would require their recovery coverage and a separately bounded change.
- Rerun the same cached-load probe after the refactor and compare every sample,
  medians, p95 and GUI heartbeat gaps. Investigate reproducible regressions; do
  not discard slow observations or trade complete readiness for earlier partial
  paint. This probe does not measure cloud, fresh analysis, every codec, long
  sets, full-window contention or physical first-pixel/audio latency.
- A completed batch has clearer responsibilities and narrow handoffs, unchanged
  supported state/IPC/API/ABI behavior, passing affected checks and updated
  documentation. Do not call the whole repository fully reviewed or perfected.
- Before wrap-up/commit, run complete bare `./check.sh --render` on the final tree,
  every discovered case exactly once with no skips or weakened fixtures. Keep
  protected references and live/recovery data intact.
- Build a fresh package only for an intended runtime handoff. An installation
  still requires the guarded workflow and current normal quit/launch scope;
  testing and this plan do not authorize closing the user's running app or
  operating a real source/device. Choose a new local candidate number above the
  actual installed build while retaining Git provenance. Never restamp installed
  193 as a new build.

## Resume and delivery

Start with the preparation extraction above; no further broad planning pass is
needed. Check [CONTRIBUTING](../CONTRIBUTING.md), [developer map](developer-map.md)
and [performance measurement](player-performance.md) for entry points and
reproducible commands. Compact local receipts are under `build/source-review`;
portable operating guidance is in the tracked documents. Preserve build 193's
as-built provenance even after committing the matching source. A friend-ready
outgoing package and recipient verification remain separate from this refactor.
