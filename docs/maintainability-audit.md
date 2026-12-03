# Human readability and architecture audit

Independent static review for the December 2 release replan; no production changes,
real-app control, source/device writes, network calls or new functional bug claims.
[S9](release-workstreams.md#s9-human-readability-and-architecture) owns execution;
the [ledger](rc-beta-ledger.json) retains DEV-001–010. Installed identity is in [HANDOFF](HANDOFF.md).

## High-level repository overview

| Layer | Responsibility / entry points | Boundary to preserve |
| --- | --- | --- |
| Desktop | `desktop/app.py` composes the window; controllers, workers and `TaskOwner` coordinate interaction and completion | Qt stays here; make host services and lifecycle ownership explicit |
| Domain engine | `soundbox/library.py`, source-specific stores/planners, `state_repository.py`, `native_transaction.py` | Qt-free; source-specific SQL/authority and exporter rules stay separate |
| Native playback | `native/SoundboxDeck.mm` and focused state headers, reached through the desktop/native adapter | C ABI, decoder/audio/render thread ownership, realtime and pixel/audio contracts |
| CDJ renderer | First-party `native/cdj/` plus separately pinned dependency sources | Exact catalog/output and offline/local-workspace guards; do not reformat vendor code |
| Optional providers | `soundbox/providers.py` admits `soundbox_personal/` discovery/account work | Signed profile admission, explicit network policy; credentials differ from disposable metadata |
| Research and tests | `research/`, `tests/` and protected offline inputs supply independent proofs | Production never imports them; preserve test isolation, independent oracles and fixture lifetime |
| Build resources/tools | `profiles/`, `assets/`, `scripts/`, bundle specification and build scripts | Exact signed composition/privacy/licensing; no user state or credentials in packages |
| Documentation | Root/folder READMEs route responsibilities; HANDOFF records current delivery; audits/archive retain evidence | Current contracts/plan must be understandable without chronological chat history |

This is a navigation overview, not a complete call graph. DEV-001 still requires
an independently reviewed end-to-end Save and device plan/commit/recovery map.
A **canonical** value is SoundBox's durable state; an **ACK** records a verified
native result there. An **owner/generation** identifies which source/session or
Restore epoch may still publish a result. **Scoped acceptance** proves one stated
version/library/profile/artifact, not all possible variants.

## Main finding

Substantial readable architecture and domain vocabulary already exist. Main debt is concentrated in a few very large orchestration/planning modules, compressed branches, informal cross-module private APIs and hidden MainWindow host contracts. This justifies staged maintainability work, not a wholesale rewrite or renaming every underscore helper.

The review scanned824 first-party Python modules (16758 functions,1585 classes)
and inspected first-party native/Rust, provider, test and documentation boundaries.
Vendor/generated code is excluded from proposed style work. Counts are static
navigation signals; size/semicolons alone do not establish a defect or a target.

Documentation observations below refer to the pre-replan snapshot. This wrap-up
has already shortened HANDOFF/NEXT_SESSION and separated plan, ledger and archive;
DEV-010 remains partial until the wider current-contract/onboarding work is reviewed.

## Ranked hotspots

### 1. MainWindow combines composition with most desktop workflows

The 11388-line module contains a10906-line MainWindow class with 12 bases. Startup, model refresh, playback, source/device operations, preferences and shutdown still share one host object.

**Human cost:** A newcomer must infer many attributes and call-order assumptions across mixins/controllers before safely changing one workflow.

**Next bounded step:** Build an explicit responsibility/host-interface map, then extract one cohesive non-authority workflow at a time into a controller owned by the composition root.

**Evidence:** [desktop/app.py:394](../desktop/app.py#L394), [desktop/app.py:400](../desktop/app.py#L400), [desktop/app.py:10921](../desktop/app.py#L10921)

**Limit:** Size is a navigation/coupling hotspot, not proof of a functional bug. The existing eager desktop/on-demand device preparation contract must survive.

### 2. Metadata orchestration is dense and phase order is implicit

MetadataController spans 2100 class lines; pump spans 372 lines. Its module has278 semicolon-bearing lines. Example1752 combines status/error handling and return; Publication initialization stores several ownership flags on one line.

**Human cost:** Readers must mentally reconstruct FIFO, migration, receipt, capture, source reservation and canonical publication states from dense branches and generic local aliases.

**Next bounded step:** First expand compound statements without semantic changes; document a phase table, then extract one clearly named phase guarded by the existing ownership tests. Keep the public Qt pump entrypoint.

**Evidence:** [desktop/metadata_controller.py:81](../desktop/metadata_controller.py#L81), [desktop/metadata_controller.py:1746](../desktop/metadata_controller.py#L1746), [desktop/metadata_save_controller.py:143](../desktop/metadata_save_controller.py#L143), [desktop/metadata_save_controller.py:174](../desktop/metadata_save_controller.py#L174)

**Limit:** A semicolon count includes some strings and is only a triage signal. No blanket rename of standard pump/run/current methods is justified.

### 3. Stock and dual planners/committers are unusually long and parameter-heavy

plan_stock_ipod_sync is 1314 lines with many keyword parameters; plan_dual_ipod_sync is 857 lines. Commit methods are649 and 613 lines. Names themselves are descriptive.

**Human cost:** A change can accidentally cross media acquisition, catalog reconciliation, artwork, cleanup, shadow and recovery phases because their boundary is inside one function.

**Next bounded step:** After the active preservation P1 slices settle, extract a single pure planning phase with a frozen typed input/result and independently compare complete old/new plans. Keep stock/dual authority and recovery rules distinct.

**Evidence:** [soundbox/stock_ipod.py:2094](../soundbox/stock_ipod.py#L2094), [soundbox/stock_ipod.py:3541](../soundbox/stock_ipod.py#L3541), [soundbox/dual_ipod.py:1589](../soundbox/dual_ipod.py#L1589), [soundbox/dual_ipod.py:2569](../soundbox/dual_ipod.py#L2569)

**Limit:** Do not split by an arbitrary line limit or introduce a generic exporter that merges firmware semantics. No device run is authorized by a refactor plan.

### 4. Cross-module private helpers form an informal protocol API

The ordinary writer composes pilot/legacy modules and calls helpers such as scalar._require_catalog, metadata._one and _inner. _inner specifically strips the ordinary raw/catalog wrapper before the historical protocol sees a request.

**Human cost:** The names are locally reasonable, but a human changing their meaning can unknowingly alter another domain or historical journal reconstruction.

**Next bounded step:** Create a closed documented internal protocol interface and name the adapter operation by domain, e.g. protocol_request/strip_field_wrapper; migrate callers in one bounded slice while retaining required aliases and all wire markers.

**Evidence:** [soundbox/rekordbox_metadata_field_store.py:17](../soundbox/rekordbox_metadata_field_store.py#L17), [soundbox/rekordbox_metadata_field_store.py:183](../soundbox/rekordbox_metadata_field_store.py#L183), [soundbox/rekordbox_metadata_field_store.py:202](../soundbox/rekordbox_metadata_field_store.py#L202), [soundbox/rekordbox_metadata_store.py:185](../soundbox/rekordbox_metadata_store.py#L185)

**Limit:** Underscores are normal Python privacy, not a defect. _rows/_one/_sha/_u32 are understandable local implementation names. Do not rename persisted JSON keys, authority formats, SQL columns or C ABI symbols for style.

### 5. Desktop controllers depend on an implicit host and reverse-call MainWindow

QuitSaves lazily imports MainWindow and calls MainWindow._pending_save_reason with a window. Controllers also reach many private host attributes using getattr; SharedImports.pump spans 401 lines.

**Human cost:** Method extraction can look modular while still depending on a large hidden host API and ownership flags. Lazy imports avoid initialization cycles but do not make the dependency understandable.

**Next bounded step:** Define a narrow typed host Protocol/callback bundle for one controller and remove its reverse MainWindow dependency without changing authority or lifecycle admission. Repeat incrementally.

**Evidence:** [desktop/quit_saves.py:57](../desktop/quit_saves.py#L57), [desktop/quit_saves.py:82](../desktop/quit_saves.py#L82), [desktop/shared_imports.py:149](../desktop/shared_imports.py#L149), [desktop/state_commit.py:160](../desktop/state_commit.py#L160), [desktop/app.py:10921](../desktop/app.py#L10921)

**Limit:** The concrete reverse import is observed; no runtime circular-import failure or arbitrary mutable-state bug is claimed. Type interfaces must not become structural write permissions.

### 6. Large UI tests retain module-global fixture and cross-test context

test_ui.py is 10685 lines, and StockIpodUI alone is 2955 lines. One QApplication/MainWindow is intentionally shared; many tests restore selected host attributes manually.

**Human cost:** A human can miss fixture prerequisites or restoration ownership when adding a focused test, and broad class names make navigation difficult.

**Next bounded step:** Extract pure fixture builders and group tests by user contract first; preserve exact discovered inventory, Qt fixture lifetime, isolation and all restoration assertions. Only then consider smaller modules when lifecycle semantics are explicitly understood.

**Evidence:** [tests/test_ui.py:1](../tests/test_ui.py#L1), [tests/test_ui.py:32](../tests/test_ui.py#L32), [tests/test_ui.py:49](../tests/test_ui.py#L49), [tests/test_ui.py:1025](../tests/test_ui.py#L1025)

**Limit:** One QApplication is a valid Qt requirement. Do not casually change QApplication/window teardown or replay held GAP015 crash prefixes to justify test reorganization.

### 7. Rust inspection maps a long SQL SELECT through positional numeric indexes

The first-party Rust main is 365 lines; inspection uses a large SELECT and column indexes 18–33 followed by dense JSON construction. Query names/data are clear, but index meaning is distant.

**Human cost:** A reader adding/reordering one SQL column can silently change metadata fields without a nearby named mapping.

**Next bounded step:** Extract the inspect track-row projection into a small first-party module with named column constants or typed projection, preserving the exact SELECT/JSON/unsupported-value behavior and local-workspace guard.

**Evidence:** [native/cdj/src/main.rs:20](../native/cdj/src/main.rs#L20), [native/cdj/src/main.rs:67](../native/cdj/src/main.rs#L67), [native/cdj/src/main.rs:70](../native/cdj/src/main.rs#L70)

**Limit:** Only first-party code is in scope; the pinned rbxport/vendor code must not be reformatted or rewritten. Existing 13 Rust cases and native/catalog fixtures remain the independent oracle.

### 8. Native deck aggregates decoding, realtime audio and Metal rendering

SoundboxDeck.mm is 4716 lines and owns several independent locks/lifetimes. Extracted PlaybackState/GainEnvelope/PresentedFrameState headers already provide useful focused seams.

**Human cost:** Reader navigation across command, decoder, audio callback and rendering ownership is expensive; style-only reorganization could accidentally change realtime order.

**Next bounded step:** Document thread/lock/command ownership at the native entrypoint and extract only a separately testable pure rendering/math utility when justified. Preserve C ABI, pixel references, memory ordering and allocation-free/nonblocking callback behavior.

**Evidence:** [native/SoundboxDeck.mm:318](../native/SoundboxDeck.mm#L318), [native/SoundboxDeck.mm:339](../native/SoundboxDeck.mm#L339), [native/README.md:3](../native/README.md), [native/PlaybackState.h:1](../native/PlaybackState.h#L1)

**Limit:** Large native implementation is not itself evidence of a race or GAP015 cause. No lifetime/GC/dependency speculation or held crash work is authorized.

### 9. Personal-provider interfaces are clearer than some orchestration, but mixed resources need a map

Provider operation_scope has a small immutable operation record and explicit deadlines/cancellation. Connection owns Keychain, account metadata, locks and service operations in one moderate module.

**Human cost:** A newcomer could confuse disposable metadata with credentials or network consent if the provider boundary is bypassed during cleanup.

**Next bounded step:** Preserve provider admission and explicit operation scope; document resources, credential ownership and cancellation in the developer map. Extract only independently coherent transport/state components when a concrete change needs them.

**Evidence:** [soundbox_personal/operations.py:23](../soundbox_personal/operations.py#L23), [soundbox_personal/operations.py:33](../soundbox_personal/operations.py#L33), [soundbox_personal/connection.py:236](../soundbox_personal/connection.py#L236), [soundbox_personal/README.md:3](../soundbox_personal/README.md)

**Limit:** No credential/network behavior audit was executed; no new helper or live account action is requested.

### 10. Documentation is navigable but current behavior and dated status are repetitive

Short folder guides and checked link reachability are strong. Long handoffs/audits retain overlapping dated statements and stale implementation claims, which made unchecked release boxes appear to mean code missing.

**Human cost:** A human needs a current developer entry map and vocabulary instead of reconstructing the project from chronological conversation/evidence.

**Next bounded step:** Keep current responsibilities/contracts and one release ledger separate from dated evidence. Add domain vocabulary and traceable end-to-end flow maps; archive superseded status without dropping requirements or evidence.

**Evidence:** [README.md:5](../README.md), [docs/README.md:3](../docs/README.md), [docs/HANDOFF.md:1](../docs/HANDOFF.md), [docs/critical-audit-2026-11.md:1](../docs/critical-audit-2026-11.md), [scripts/check_layout.py:109](../scripts/check_layout.py#L109)

**Limit:** Do not erase historical failure/acceptance limits or compress all docs into a long README; root navigation and 25-line folder guides remain useful.

## Naming and change rules

Improve purpose and ownership, not appearance alone. For long-lived coordinator
state, prefer names such as `track_id`, `source_library`, `prepared_request` and
`acknowledged_result` over aliases that require reading hundreds of lines. A short
local loop variable can remain short when its meaning is immediate.

**Preserve:**

- Qt conventional run/pump/event handlers when the owning class makes their role clear
- normal private helpers and standard _sha/_rows/_one/_u32 names inside a cohesive module
- source-native SQL column spellings, persisted keys/formats/profile markers and C ABI names
- descriptive domain names such as plan_stock_ipod_sync, StockCatalogWitness and TaskOwner

**Improve:**

- cross-module helpers whose contracts are only known through legacy implementation context
- generic adapters such as _inner without a domain-purpose docstring/type
- single-letter aliases spanning long state-machine branches
- implicit boolean/attribute ownership where a named transition record/interface can make the contract explicit

**Do not do:**

- mass search/replace of private names
- rename persisted schema for style
- replace domain-specific authority/export/recovery rules with an unproved universal abstraction
- expand style changes into performance/native lifetime/GAP015 speculation

Changed critical orchestration should put one action/guard on a line and make
phase transitions visible. A helper should have one cohesive responsibility and
a domain-revealing name or a clear owning class/module. Document who owns work,
what is immutable, what can write, and why a guard exists. Preserve existing
request/journal/cache/state formats, SQL column spellings, profile markers and C
ABI; use explicit adapters/migrations when an interface genuinely changes.

## Existing good practices to retain

- **Source-neutral Qt-free engine and enforced package boundaries:** No engine->desktop/Qt or production->tests/research imports; personal code only through provider admission.
- **Meaningful domain names and explicit versioned authority/proof formats:** Source/library/UUID/path identity, raw-vs-display distinction and independently accepted domain profiles.
- **Dedicated lifecycle and transaction primitives explain ownership:** Adopt before start, joined retirement, fresh guards, scoped backup/journal and canonical publication ordering.
- **Strong scoped behavioral, recovery and real Cocoa oracles:** Exact inventory, no skips/expected failures, isolated AppData/network/source/device state and no weakened fixtures.
- **Typed immutable ownership records and native pure-state seams already exist:** Prefer small cohesive seams already used successfully rather than new universal abstractions.
- **Research/tools/vendor separation is documented and checked:** No production dependency on research/tests, no changes to pinned vendor code or protected offline fixtures for style.

## New maintainability requirements

| ID | Required outcome |
| --- | --- |
| DEV-001 | Create a current human developer entry map and domain vocabulary. A reader without chat history can trace selection/Save/source writer/readback/canonical ACK and USB/iPod plan/commit/recovery; define source, local/native ID, UUID, scope, owner, generation, intent, observation, proof, request, journal, receipt and ACK. |
| DEV-002 | Adopt an incremental readability convention for compound Python control flow. Changed critical orchestration uses one action/guard per line, readable continuations and domain-revealing local names; any format-only slice retains equivalent AST/control order, all external strings and wire values. |
| DEV-003 | Make one desktop controller host interface explicit before broader extraction. A narrow typed Protocol/callback bundle enumerates required host services/state; remove its reverse MainWindow dependency with existing ownership/Restore/Quit/refusal behavior unchanged. |
| DEV-004 | Document and stabilize cross-module internal protocol APIs. Domain adapters expose a closed named interface; local private helpers stay private or are intentionally documented. Legacy requests/journals/authority markers/raw IDs/SQL semantics reconstruct exactly. |
| DEV-005 | Extract long stock/dual planning phases only through captured typed inputs/results. One bounded pure phase has independently equal complete old/new plans, selected/unselected preservation and no new I/O/authority; stock and dual semantics remain separate. |
| DEV-006 | Reduce MainWindow responsibility one cohesive workflow at a time. Composition root retains construction/lifecycle; extracted owner has explicit inputs/callbacks and no growing implicit window attribute surface; complete first frames, selection/drafts and on-demand devices remain unchanged. |
| DEV-007 | Make tests easier to navigate without changing isolation or fixture lifetime. Extract pure builders and group by user contract; discovered IDs/case count, independent assertions and cleanup/Qt lifetime policy remain exact. No skipped or weakened tests and no held GAP015 replay. |
| DEV-008 | Improve first-party native/Rust reader structure with ABI/output/performance compatibility. Named Rust row projection and documented native thread/lock boundaries preserve exact JSON/SQL/ABI/pixel/audio contracts and realtime constraints; vendor pins remain byte-identical. |
| DEV-009 | Add lightweight maintainability review evidence and incremental checks. Track module/method size, compound control flow, documented cross-module private APIs and host dependencies as review signals; do not equate arbitrary thresholds or underscore names with defects or add broad format churn. |
| DEV-010 | Separate current architecture/contracts/release disposition from dated evidence. One current plan/ledger and concise responsibility docs remain reachable from root; superseded status is archived with acceptance limits intact. A human can locate owner, entrypoint and check without reading session history. |

These 10 requirements are new human-maintainability obligations, not retroactive
claims that the original product implementation was absent. DEV-009/010 already
have an audit/replan foundation; code/interface and independent onboarding work
remain. The original 269 requirement counts are kept separate.

## Safe order and acceptance

1. Current map/glossary and incremental naming/review convention; independent
   onboarding walkthrough. Docs can advance beside source work.
2. A small named Rust inspection projection when the renderer file lease is free;
   compare exact existing catalog/JSON/unsupported-value output.
3. One metadata protocol adapter/readability slice after S1 releases its files.
4. A narrow QuitSaves host interface after lifecycle owners release the shared
   desktop files. Do not begin with a whole MainWindow rewrite.
5. Only then one captured pure stock/dual planning phase or cohesive MainWindow
   workflow; keep firmware/source-specific ownership distinct.
6. Test organization and native thread/lock maps come with explicit fixture/ABI/
   realtime constraints; no casual Qt teardown change or held GAP-015 replay.

For every packet an independent reviewer must demonstrate:

- A reviewer without session/chat history can locate the entrypoint, data owner, persistence target, acceptance authority, failure/retry and test selector for one representative workflow in each layer.
- Every changed internal API has a domain-revealing name/type/docstring or a documented reason for its conventional short name.
- Selected refactor packet demonstrably reduces the targeted implicit dependencies/compound branch count/phase span; no arbitrary whole-repo line-limit promise.
- All current supported request/journal/cache/ABI/output shapes, source permissions, recovery order, first frames, selection/drafts and source audio behavior remain compatible.
- Existing meaningful focused integration/recovery/Cocoa/native checks pass; full bare gate remains required before publication/wrap-up.
- No new acceptance or physical/native/network claim is derived from readability-only work.

Full per-packet file leases, separate implementation/review briefs and exit checks
are in [agent packets](release-workstreams.md#human-readability-packets). This audit
does not authorize broad refactoring or turn native/device acceptance into a style test.
