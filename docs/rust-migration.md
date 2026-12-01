# Staged Rust rebuild

Sonny chose a staged rebuild on November28,2026: move SoundBox toward Rust while
preserving the working app and its proven behavior. The goals are fast interaction,
predictable background work, durable musical edits and a strong alternative to
rekordbox. This is the implementation plan; no Rust cutover or UI framework has
been implemented or accepted by this document. Current checks and installation
remain in [HANDOFF](HANDOFF.md).

Sonny's subsequent instruction is **defects first**. This plan remains the chosen
direction; implementation stays behind prioritized defects and the private-beta
completion/acceptance work. No Rust rewrite is required for the first tester.

## Existing foundations and target

| Layer | Current owner | Migration direction |
| --- | --- | --- |
| Desktop and orchestration | Python/PySide6 in `desktop/` | Keep the usable shell during engine migration; replace through a later macOS UI prototype |
| Library, curation, state and native writers | Qt-free Python in `soundbox/` | Rust domain model, prepared views, ordered state owner and separately ported writer domains |
| CDJ parsing/rendering/analysis | Rust `native/cdj/` | Reuse the existing engine; strengthen identity/preservation admission before expanding its role |
| Audio and Metal rendering | Objective-C++/C in `native/` | Preserve the working C ABI initially; evaluate a later Rust implementation against audio/render oracles |
| macOS integration | Existing C/Objective-C and Python adapters | Small explicit platform boundaries with owned handles and tested failure behavior |

Rust ownership can improve how lifetimes and concurrent work are expressed.
Catalog ambiguity, stale identities, native SQL semantics and filesystem races
still require explicit contracts and tests. The new duplicate-playlist finding
already crosses Python admission and Rust merging. A language change alone does
not close it or the existing expected-absent publication/recovery failures.

The duplicate track/playlist-ID guards subsequently shipped in personal186's
Python write admission; generated preservation controls and the installed
identity are recorded separately in HANDOFF. The Rust graph-validation slice
below remains a migration proposal, not a claim that those original triggers
are still unguarded. CDJ late-arrival publication/recovery remains open. Native
profiles also require fresh6.8.8 acceptance after Sonny's November30 update;
porting older6.8.7 behavior cannot grant that acceptance.

## Sequence and acceptance

1. **Freeze behavior and measure the boundaries.** Use the current audit findings,
   independent preservation oracles and the existing fixture inventory as the
   starting specification. Keep supported behavior and incomplete native features
   distinct. Record GUI event delay distributions, time to a complete selected
   deck, gesture-to-durable-save latency, startup, export phases and peak memory
   on identical inputs. Agree budgets from these baselines; no speed claim follows
   from a Rust microbenchmark alone. Complete a green final-tree release gate before a
   production cutover; pure isolated implementation can proceed independently.
2. **First Rust slice: catalog identity and graph validation.** Add pure validation
   to the existing CDJ engine before identity maps can discard rows. Cover duplicate
   track and playlist IDs independently in each firmware, parent cycles, missing
   parents, duplicate occurrences and valid cross-catalog ID overlap. Keep raw
   read-only observations available for diagnosis. The new generated selected-
   export case must refuse before mutation and preserve both catalogs and the
   unselected peer. This slice grants no device publisher or new source authority.
3. **Move prepared library work and disposable caches.** Introduce a cohesive
   Qt-free Rust domain crate when the first shared consumer needs it. Move typed
   identities, bounded indexing/serialization and expensive pure transformations
   behind an explicit adapter. Compare results with the current Python path and
   independent fixtures before switching one consumer. Preserve manual provenance,
   duplicate order and exact source/library/native UUID/path ownership. Measure
   complete request-to-publication latency, including transport and model updates.
4. **Port canonical state and operation ownership.** Preserve the current manifest
   plus referenced records, locks, journal/recovery ordering, portable snapshots,
   newest-draft fences and durable ACK meaning. Keep the file format stable during
   the first owner cutover. Prove storage refusal, interruption at each boundary,
   restart/replay, Restore and Quit. A queued response cannot mean a durable save.
5. **Port native writers and device transactions separately.** Each accepted
   metadata/tag/playlist/prep/import/conversion/removal domain retains its exact
   authority, profile and independently checked rows/opaque values/clocks. Preserve
   shared serialization and recognize existing journals/receipts before dispatch.
   Migrate one domain at a time with one physical writer. Device publishers need
   exact entity/reference ownership, late-arrival tests and real private FAT32/
   exFAT image coverage. Replacing rename cannot implement expected-absent safety.
   General compatibility, new native fields and hardware acceptance stay separate.
6. **Replace desktop orchestration and UI.** Prototype the actual macOS workflow
   before selecting a toolkit: large-library scrolling during saves, editable
   tables, selection/drafts, drag/drop, menus, physical key holds, text input,
   accessibility, Retina layout and Metal embedding. Preserve eager ordinary
   pages, on-demand devices and complete first frames. Select using the measured
   prototype and maintenance/dependency review. Retire Python/Qt only after its
   consumers, saved state and recovery obligations have replacements.
7. **Evaluate the audio/render implementation last.** Keep the accepted C ABI and
   native engine through earlier stages. A later Rust port must preserve transport,
   source timing, every waveform mode/zoom and complete audio/waveform readiness,
   with no allocation/blocking on the audio callback. Apple framework glue may
   remain platform code. A working Rust shell does not require recooking audio or
   changing accepted visuals.

## Integration rules

The existing owned helper process is a useful boundary, but
`soundbox.worker_protocol` encodes Python primitive values with Python `marshal`.
A Rust helper needs a separately versioned language-neutral schema, bounded
framing/resources, request identity and explicit cancellation/backpressure. Choose
its encoding after measuring real payloads. No Qt objects, executable values or
authority inferred from a successful response cross that boundary.

Pure implementations may compare the same detached inputs without publishing.
Only one selected backend may own a domain's live writes; comparison never runs
two source/device writers. Do not switch an owner while it has admitted work or
unrecognized recovery. A Rust panic, process exit or timeout retains the unresolved
operation and truthful attention. Cancellation/shutdown still drains accepted
owners and joins actual completion.

Backout means selecting a compatible implementation that understands current
state and recovery. It never means restoring an older whole-library snapshot over
newer curation. Preserve current formats until their migration has an independent
recovery plan. Retire old compatibility only after saved state, backups and pending
recovery have been checked. Avoid permanent duplicate app/state archives.

Every production cutover needs relevant integration/recovery tests, independent
before/after evidence, complete final-tree checks and guarded package/install/
runtime verification. New library/version/profile acceptance remains independent;
porting an accepted algorithm does not provision authority for another library.
Current persistence gaps stay visible until their real targets are implemented
and accepted. No live-source tests, real-app control or device experiments are
authorized by this roadmap.

See [runtime contracts](runtime-contracts.md), [architecture](ARCHITECTURE.md),
[performance evidence](performance-audit.md), [critical audits](critical-audit-2026-11.md)
and [shared native feature coverage](shared-library-audit-2026-11.md).
