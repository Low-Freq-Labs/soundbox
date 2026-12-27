# Controls and background writes

Deck commands and native source transactions have different owners. A tag save
must not reserve Play/Pause, Session CUE, existing Hot/Memory cues, seeking or the
next load. Pending edits remain attached to their captured source/song and input
order while physical writes serialize. RAM feedback never means durable success.

| Boundary | Current ownership and failure behavior |
| --- | --- |
| Browser load | Every complete prepared browser reserves the gesture immediately. A joined worker captures the supplying occurrences and checks selected media. Same-source readback cannot retarget the request; source/Restore/path drift refuses stale publication. |
| Loaded highlight | Prepared positions or selected-song scalar checks locate the exact occurrence without a second full playback-order capture. Duplicate identity, filtering and raw native paths remain guarded. |
| Tag readback publication | Pending sidebar projection invalidation precedes replacement preparation. Collection uses its own visible-pool context for sparse row updates; native playlist revisions and artwork owners still fence reused projections. |
| Shared source worker | Tags, cues, grids, prep, playlists, metadata, registration, analysis, conversion, removal and tag definitions retain one serialized source lane. A ready My Tags assignment yields its queue reservation to priority prep. Active workers and outstanding acknowledgements still exclude competing writes. Failed launches deliver owned failure callbacks and release busy state. Empty exception messages remain explicit failures. |
| Canonical publication | StateCommitter checkpoints and saves retain the exact worker/result through launch failure, actual join and durable continuation. A failed readback or local ACK retains its captured request or committed receipt; retry does not invent a new operation. |
| Worker retirement | TaskOwner polls the actual zero-timeout join after `finished`. Cleanup retains ownership while ordinary Qt input continues; no timeout destroys a worker. Reentrant retirement cannot publish twice. |
| Tag Quit | Explicit Quit finishes active work and healthy RAM admission, then freshly verifies the retained durable tag queue on an ordered checkpoint. It starts no further tag assignment transaction. New tag/prep gestures cancel that tag Quit. Unsaved RAM failures remain attention. |
| Devices and other domains | Their existing separate leases, guarded publication, safe cancellation and recovery remain in force. Desktop transport does not acquire device ownership or native write permission. |

The footer distinguishes edits awaiting local storage from the local queue.
Counts refer to operations, including each cue and tempo change. Hover over
the footer for the complete message. The elapsed time starts when work is
observed in this session and resets after verified library acknowledgement.
An idle minute without progress prompts a source and storage check. Active
writes and readback confirmations keep their own status. A failed save takes
precedence over ordinary activity, including after reopening.

The footer warns as My Tags approaches 256 assignments, including clicks
still waiting for local storage. Prep tracks have a separate limit of 256,
with 2,048 operations per track. Deferred long-grid preparation checks the
128-task lane limit. A rejected gesture must be repeated after space opens.
Previously accepted intentions remain queued.

The isolated Cocoa regression holds tag admission, source mutation, readback and
canonical ACK separately. At every boundary it loads another generated song,
operates existing cues, Session CUE and Play/Pause by pointer and keyboard, seeks
through the waveform, loads with both track arrows, and accepts another cue.
Separate generated tests cover ordinary 1-track/3,283-track browsers,
100,000-row occurrence lookup, source-worker launch failures, post-commit failure
with receipt retry, thread cleanup, and durable tag retention on Quit.

These checks use private state, synthetic source writers and generated audio.
They do not establish a live native-source or physical-device qualification, or
a universal latency guarantee. Complete waveform/decoder readiness and actual
media availability still gate audible starts; newer transport intentions remain
owned while preparation runs. Storage/permission/conflict failures must remain
visible and recoverable instead of being acknowledged as successful writes.

The transport checks cover controls during writes. For scrolling cadence,
see the [waveform diagnostics](waveform-rendering.md#what-the-checks-establish).

See [player behavior](PLAYER.md), [browser responsiveness](browser-responsiveness.md)
and [runtime contracts](runtime-contracts.md).
