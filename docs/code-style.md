# Naming and structure

These conventions make the existing ownership contracts easier to read. They
apply to new work and deliberate local improvements, not blanket rewrites of
supported state, request, journal, IPC or native ABI names.

## Name the domain and the unit

Use Python `snake_case` for functions, methods, modules and variables,
`PascalCase` for classes and `UPPER_SNAKE_CASE` for constants. Preserve the native
`sb_deck_*` ABI and existing framework naming at their boundaries.

Prefer `position_ms`, `sample_rate`, `source_epoch`, `selected_track_ids` and
`native_playlist_id` over `value`, `data2`, `current`, `ids` or an unexplained
abbreviation. Unit suffixes matter: milliseconds, seconds and sample frames are
different clocks. Collection types should describe their contents and keys, such
as `tracks_by_id`. Boolean names state the condition being tested.

| Existing term | Meaning |
| --- | --- |
| Track ID | SoundBox logical key; not interchangeable with a native song ID or UUID |
| Source | Kind, selected path and library identity together; not just a filename |
| Native | The source-specific rekordbox format/protocol, or the compiled macOS deck; qualify it where both could apply |
| Analysis | Beat/key/grid/cue/waveform observations with their own provenance; not permission to publish them |
| Preparation / prep | Accepted cue/grid intentions and the work needed before playback or publication; identify which responsibility a name means |
| Generation / epoch | An ownership or freshness fence; name the owner it fences |
| Request | A captured operation with identities, predecessors and desired values |
| Journal | Durable in-flight recovery data with its original protocol semantics |
| Receipt | Evidence of completed effects, used for reconciliation |
| ACK | Verified source results durably acknowledged in canonical SoundBox state |
| Manifest | A record describing referenced data; specify state, waveform or package |

Short local loop variables are fine when their meaning is evident. At worker,
controller and persistence boundaries use complete domain names. Existing private
player names such as `_wf`, `_dur` and `_src_path` mean waveform worker, duration
and source path; new interfaces should spell those meanings out.

## Make orchestration readable

Keep a guard or action on its own line. Early returns should state the refusal
condition visibly. Use named phases and typed results when they clarify a long
operation. Document why ordering, locks or checks must remain together.

Extract a module around a responsibility with explicit ownership and inputs,
not a line-count target. A controller that takes the entire window and mutates
unrelated fields merely relocates coupling. Keep GUI construction on the GUI
thread and blocking preparation on an owned worker. Adopt before starting; retain
through finished delivery and the actual join. Keep the audio callback free of
allocation, decoding, filesystem access, Python calls and blocking locks.

Use dataclasses or existing typed records for stable multi-field handoffs;
preserve dictionaries where they are supported wire/state formats. Do not create
a new wrapper or abstraction unless it makes a real boundary easier to use or
verify. Expected failure must retain the actual error and the operation owner;
do not turn a failed save into an apparently successful no-op.

## Explain implemented behavior

A module docstring identifies responsibility and the next boundary. Comments
explain decisions and invariants that code alone cannot show. Remove claims
about nonexistent caches or planned migrations when changing the relevant path;
verify current callers before updating them. Behavior guides describe what runs,
not a feature promise or an assumption that every format/device was tested.

Tests should assert observable values, ownership, refusal or durable outcomes.
Reuse strong fixtures and oracles. Performance reports keep slow observations
and distinguish cache readiness, decoder readiness, rendered presentation and
physical output. See [runtime contracts](runtime-contracts.md),
[player behavior](PLAYER.md) and [validation](test-release-gate.md).
