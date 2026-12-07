# Current beta and developer readiness

This assessment covers Sonny's requested polish pass against the installed
[build 193](HANDOFF.md). The friend beta target is Apple Silicon/macOS 14+ with
rekordbox 6. Version 7 support is outside this pass. Exact source/schema/domain
admission remains narrower than a major-version label.

## Evidence and limits

| Area | Current evidence | Remaining limit |
| --- | --- | --- |
| Functional baseline | Current runtime code passed 7,561 tests; installed 193 passed package checks and a guarded actual-state handoff | Automated tests do not qualify another user's hardware, source or device |
| Data protection | Source-bound permission, physical ownership, captured predecessors, journals, native readback and durable canonical ACK | Each supported edit still requires its own admission; browsing grants nothing |
| Layering | Qt-free engine; explicit desktop/native/provider boundaries; static dependency checks | MainWindow still concentrates presentation, application and device responsibilities |
| Cached player loading | Repeatable real-native loader probe for a verified three-minute MP3 in all three waveform modes | No cloud, fresh analysis, long-set, other-codec or full-library contention benchmark |
| Rendering and transport | Complete-surface, cue, stale-generation, rapid-switch, clock and cancellation regressions | Loader timestamps are not actual first-pixel or physical audio-latency measurements |
| Distribution | Profile/privacy/runtime-code checks and app-only guarded installer tooling exist | Installed 193 retains its as-built local/dirty provenance; an outgoing package requires its own clean-source provenance and verification |
| macOS signing | Local application signing and package payload verification | No Developer ID notarization; current installer is unsigned |
| New developer entry | Setup, developer map, contribution guide, terminology and test-selection documentation | Private pinned fixtures are required for the full gate; a fresh clone alone is insufficient |
| Source collaboration | Focused regression/recovery tooling and local complete gate | No checked-in hosted CI workflow or top-level project license was found |
| Whole-code review | Repository-wide structural inventory and detailed review of selected paths | Manual semantic review of every source line is incomplete |

No claim of defect-free software, maximum possible speed or completed recipient
qualification follows from this evidence. There is no dated framework checklist
that establishes those properties. Current [Apple performance guidance](https://developer.apple.com/documentation/xcode/improving-your-app-s-performance)
uses measurement, focused improvement and verification; [Qt threading guidance](https://doc.qt.io/qt-6/threads-qobject.html)
keeps GUI work on the main thread and blocking preparation on workers.

## Loading measurement

The current isolated source-player run used the unchanged production code
fingerprint recorded in HANDOFF, with 20 warm forced loads per waveform mode.
Cues and grid arrived in roughly 3–4 ms median; complete waveform readiness in
roughly 9 ms median. Across modes, warm complete-waveform p95 was roughly
10–11 ms and settled p95 roughly 16–17 ms. Separately retained first loads settled
in roughly 14–57 ms. Warm heartbeat gaps peaked below 8 ms in that run.

These are local observations for one offline MP3, not beta service guarantees.
The [probe documentation](player-performance.md) defines every endpoint and
records all samples. Browser navigation, its synchronous path existence check,
source acquisition and a playing track's fade are outside this measurement.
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
| `desktop/app.py` | 11,416 lines; composition, library presentation, device orchestration and lifecycle remain closely connected |
| `desktop/player.py` | 3,172 lines; transport, Qt decode, preparation worker, waveform interaction and cue controls share one module |
| `soundbox/stock_ipod.py` | 5,037 lines; sync planner 1,314 lines and commit 649 lines |
| `soundbox/dual_ipod.py` | 3,181 lines; planner 857 lines and commit 613 lines |
| `desktop/metadata_controller.py` | 2,255 lines; queue pump 393 lines with dense guards and multiple actions on lines |
| `tests/test_ui.py` | 10,705 lines sharing a module-level application/window fixture |

The source also contains stale explanatory comments: the player module mentions
a cue/grid roadmap and an eight-track runtime LRU that is absent from its
current implementation. They are documentation debt, not performance features.
Short private names and broad dictionary handoffs make some boundaries harder to
follow. The [naming guide](code-style.md) defines current terms and conventions
without renaming supported records or native ABI symbols.

The safest structure improvements retain phase ordering, explicit owners and
existing behavioral/recovery oracles. Moving methods into another object with
unrestricted access to the window would leave the coupling intact. No broad
transactional refactor or standalone database migration was performed in this pass.
