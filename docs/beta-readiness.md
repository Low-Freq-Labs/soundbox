# Current beta and developer readiness

This assessment covers Sonny's explicitly requested finishing pass against the installed
[build 197](HANDOFF.md). The friend beta target is Apple Silicon/macOS 14+ with
rekordbox 6. Version 7 support is outside this pass. Exact source/schema/domain
admission remains narrower than a major-version label.

## Evidence and limits

| Area | Current evidence | Remaining limit |
| --- | --- | --- |
| Functional baseline | Installed 197 has all 7,720 passing tests from the complete bare gate and fresh package/runtime checks; guarded replacement preserves current state | Automated tests do not qualify another user's hardware, source or device; retained cadence variability is not a claimed rendering fix |
| Data protection | Source-bound permission, physical ownership, captured predecessors, journals, native readback and durable canonical ACK | Each supported edit still requires its own admission; browsing grants nothing |
| Layering | Qt-free engine; explicit desktop/native/provider boundaries; static dependency checks | MainWindow still concentrates presentation, application and device responsibilities |
| Cached player loading | Native cached/uncached load, generated two-hour surface, 10k browser/startup, switching RSS and offline planning probes | Generated/pinned single-host workloads; no cloud, real two-hour fresh analysis, physical output or recipient qualification |
| Rendering and transport | Complete-surface, cue, stale-generation, rapid-switch, clock and cancellation regressions | Loader timestamps are not actual first-pixel or physical audio-latency measurements |
| Distribution | Profile/privacy/runtime-code checks and app-only guarded installer tooling exist | Installed 197 retains its as-built local/dirty provenance; an outgoing package requires its own clean-source provenance and verification |
| macOS signing | Local application signing and package payload verification | No Developer ID notarization; current installer is unsigned |
| New developer entry | Setup, developer map, contribution guide, terminology and test-selection documentation | Private pinned fixtures are required for the full gate; a fresh clone alone is insufficient |
| Source collaboration | Focused regression/recovery tooling and local complete gate | No checked-in hosted CI workflow or top-level project license was found |
| Whole-code review | Repository-wide structural inventory and detailed review of selected paths | Manual semantic review of every source line is incomplete |

No claim of defect-free software, maximum possible speed or completed recipient
qualification follows from this evidence. There is no dated framework checklist
that establishes those properties. Current [Apple performance guidance](https://developer.apple.com/documentation/xcode/improving-your-app-s-performance)
uses measurement, focused improvement and verification; [Qt threading guidance](https://doc.qt.io/qt-6/threads-qobject.html)
keeps GUI work on the main thread and blocking preparation on workers.

Supported cue/grid/BPM and metadata gestures now have ordered pending feedback
and background admission. Representative accepted cue/grid handler p95 measured
1.38/7.37 ms and metadata enqueue p95 0.214 ms. Extreme two-hour grids still have
roughly 0.49 s GUI outliers; these are finite local observations. RAM acceptance
precedes durability. Manual normal window sizes survive native Startup and reopen;
maximized/fullscreen behavior was not changed. The [measurement guide](player-performance.md)
retains every observation and refusal with its exact source and workload.

## Loading measurement

The finishing pass has matched before/after measurements for complete synthetic
startup, 10k browser/search, generated/pinned native loads, a two-hour cached
surface, repeated-use RSS and actual generated stock/dual dry-run plans. Clearing
search improved from about 82 ms to 35 ms median, view changes from 143 ms to 87 ms,
and CDJ catalog reconciliation from 109 ms to 94 ms. A separate browser run
confirmed the larger interaction improvements. Source startup changed modestly
from 3.82 s to 3.64 s median. Cached waveform readiness remains roughly 9 ms.

The [measurement guide](player-performance.md#finishing-pass-workload-and-results)
defines sample counts, medians/p95, complete-readiness checks, input preservation
and scope. Memory plateau results include generated fixture/analyzer allocator
retention; they are not app idle-footprint or leak claims. The earlier slow load
and cadence observations remain recorded; a clean rerun does not identify a cause.

These are local observations, not beta service guarantees. The
[probe documentation](player-performance.md) separates the pinned MP3 loading
probe from broader generated browser/startup/long-timeline/planning workloads.
Live source acquisition and a playing track's fade remain outside these timings.
The main-window route is traced in the [developer map](developer-map.md).

The existing memory/trace probe had a stale call to a removed private section
decoder. It now uses the public waveform-section codec. Regression coverage
reconstructs and verifies a complete disposable record and rechecks all pinned
fixture hashes. This fixes development tooling without changing player behavior.

## Confirmed maintainability findings

These are present-tense code findings, not a claim that large files are all
incorrect or permission to rewrite safety-sensitive operations wholesale.

| Location | Current structure |
| --- | --- |
| `desktop/app.py` | 11,626 lines; browser/occurrence/autoplay policy and accepted-load submission have separate owners; composition, library presentation, devices and lifecycle remain connected |
| `desktop/player.py` | 1,686 lines; transport/composition and load/readiness ownership remain here; Qt decode, preparation worker, waveform interaction and cue controls have separate owners |
| `soundbox/stock_ipod.py` | 5,027 lines; pure byte-proved content selection has a separate owner; filesystem observations and guarded sync/commit remain here |
| `soundbox/dual_ipod.py` | 3,123 lines; captured playlist snapshot composition has a separate owner; firmware-specific planning/publication/recovery remain here |
| `desktop/metadata_controller.py` | 2,384 lines; bounded RAM admission, worker canonical admission, whole-Save routing and ordered legacy dispatch; native source/readback/ACK proofs remain guarded |
| `tests/test_ui.py` | 10,746 lines sharing a module-level application/window fixture |

The source cleanup removes the obsolete cue/grid-roadmap and eight-track-LRU
comments. Browser policy receives captured inputs rather than a window; metadata
queue turns are typed, and pure device selection grants no filesystem authority. Its accepted-load adapter uses typed captured inputs/results and
explicit GUI callbacks without a MainWindow reference. Short private names and
broad dictionary handoffs still make other boundaries harder to follow. The [naming guide](code-style.md) defines current terms and conventions
without renaming supported records or native ABI symbols.

The safest structure improvements retain phase ordering, explicit owners and
existing behavioral/recovery oracles. Moving methods into another object with
unrestricted access to the window would leave the coupling intact. No broad
transactional refactor or standalone database migration was performed in this pass.
