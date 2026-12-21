# First launch

Ordinary launch displays the raw SoundBox SVG at 412 × 85 on a transparent,
centered splash while owned workers
prepare runtime imports, canonical state, artwork metadata and helper processes.
Qt keeps dispatching during preparation. The complete desktop appears after
readiness and at least 1.2 seconds of splash visibility. First-launch choices
replace the splash while they need input; cancellation joins prepared helpers.

A fresh installation prepares Library, Cleanup and Artwork before opening the
browser. Existing installations keep their saved appearance, policy and curation.

## Choose a library

SoundBox discovers the current user's rekordbox location and lets them choose
another source. Preview reads a stable private DB/WAL copy through the joined
reader helper. It does not resolve media, open audio, change the source or create
editing permissions.

Unfinished selected-source recovery blocks preview until it can be handled by its
proper owner. Physical aliases do not turn pending recovery into a clean source.
The setup preview grants no recovery authority; main startup preflights again.

Choices bind to source kind, path and library ID. Another selected library does
not inherit an unrelated cleanup choice or someone else's permissions.

## Cleanup

The default is **Keep my titles and artists as they are**. Cleanup is an explicit
choice with examples derived from that library. Keep original still allows manual
metadata edits and artist aliases.

Saving the setup choice alone does not enqueue a library-wide rewrite. When a
bulk cleanup is started, the state worker saves its plan, targets and artist
origins together before the writer can start. A failed publication retains the
captured inputs for retry. Recording unchanged artist origins preserves prepared
browser rows. Each refresh can reuse its validated receipt list for display
while the writer and recovery paths check their own inputs independently.
The full SQLite integrity check on each private recovery copy uses a temporary
64 MiB page cache target. It closes with the verification connection and leaves
the source database settings unchanged.

For a fresh, uninterrupted cleanup, SoundBox groups up to 64 title and artist
fields, keeping each song together. It rehearses the edits on a private copy
and saves the exact requests before changing rekordbox. Each group shares one
recovery backup, one SQLite commit and one full library readback. SoundBox
checks each edit in queue order, stages acknowledgements in a loop and saves
them together. Retiring the callback releases the group readback without
waiting for a full garbage collection.
Manual edits, retries and interrupted queues retain individual receipt handling.
Cleanup leaves source audio tags and audio bytes untouched.

Featured credits belong in Title with the primary artist in Artist; direct
collaborations remain in Artist. Planning retains the original pair before
deriving either field. Explicit manual titles/assignments and aliases stay
meaningful inputs, including during partial saves and restarts.

Automatic case normalization chooses one artist credit per track, counts each
constituent once and resolves spelling ties deterministically. Collaboration
identity/order and ambiguous group names remain intact; it does not guess a
constituent without evidence. Keep original bypasses automatic tidying/casing.

## Artwork

Automatic artwork is an independent, initially unchecked option. No automatic
cover search starts before choices are saved. Turning it off retains explicit
Fetch and Choose commands. Settings → General can change the automatic option.
A provider-free package retains local artwork functionality.

Complete selected artwork precedes Track Info's first frame. Connecting an
optional provider does not replace manual art, erase misses/blocks or force a
whole-library fetch.

## Editing support

Rekordbox 6.x uses supported source/schema/protocol checks. Unknown versions,
unsupported schemas, mixed major installations and 7.x remain unavailable.
Library browsing only prepares support. A durable existing operation can bind a
missing qualified permission to the actual source on its owned worker.

Revoked, incomplete or narrower existing grants are not re-enabled or expanded.
Scoped permissions retain fresh canonical intent checks on subsequent operations.
No personal authority, credentials or library data are shipped to another user.

Settings → Connections → REKORDBOX can disable a selected prepared metadata
permission. It joins accepted work and disables that exact slot; unfinished
recovery refuses without altering it. Other domains remain independent.

## Save or cancel

Setup persists complete choices before constructing the main window. Failed
storage leaves the choices open. Cancel closes admission and joins the reader
without publishing a partial source or setup record.

[Native prep](rekordbox-prep.md) describes current edits;
[runtime contracts](runtime-contracts.md) own lifecycle and preservation;
[HANDOFF](HANDOFF.md) records the actual installed app.
