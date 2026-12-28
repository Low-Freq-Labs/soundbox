# Browser responsiveness

Browser visits select retained complete projections. `soundbox.browser_views`
prepares Collection order, custom memberships and native authored occurrences
when presentation inputs change. Duplicate native membership pins remain distinct.
Each playlist keeps the first membership for a track directly and queues only
its additional occurrences in track-number order.
`browser_rows.RowStore` shares scalar musical cells through stable acyclic handles;
an exact structural fingerprint permits a prepared cell-store pointer swap while
retaining projections. These caches provide display data, never write authority.

`desktop.browser_refresh` owns compatible large readback preparation through
joined `BrowserPreparation` workers. Source, repository, Restore, row generation,
structure revision and source-session ownership fence publication. A newer scalar
edit retains any unfinished structural refresh obligation. Changed organization
constructs fresh projections; sparse edits replace only affected musical cells.
On compatible synchronous readbacks the browser rechecks the exact order,
membership pins and aliases. Unchanged occurrences retain their handles. Only
projections containing changed display cells lose their cached searches. An
unchanged active projection can keep its current table, selection and scroll.
Native metadata readback prepares the logical track IDs on its worker even
before the first import. Adding a binding invalidates that unbound result.
Artist registry rebuilds count identical raw credits before splitting
collaborations. A repeated name within one credit gets one vote per track.
For Artists readback, each snapshot indexes My Tags by catalogue position.
Each track looks up only its assigned IDs. Labels retain catalogue order and
duplicate catalogue entries, even when track assignments repeat or arrive out of order.
My Tags uses prepared support for enabled controls during selection changes.
Uncertain cases still check legacy grants. Edits keep their own permission checks.

Multi-song publication and grid edits space full-heap scans for one second.
Single-song saves share that policy starting with the second metadata
publication less than a second after the previous one. Empty readbacks do
not extend the interval. Navigation during active cleanup extends that interval to 2.5 seconds after
input. Shorter bursts cannot cut it short. Full scans remain enabled, younger
collections run normally and custom collector settings remain untouched.
Artists uses a model with lightweight group/track handles allocated on access.
When a title changes the sort order, unchanged songs retain prepared search
text by track ID after comparison with their previous detached model rows.
The empty tree receives its accent before the first library is attached. Group
and track flags are constant. Restoring an offset flushes pending layout work
without requesting a second full layout.

Shift selection checks the exact shortcut and its navigation aliases in one
pass over current bindings. Bare modifiers skip lookup. Physical key releases
still reach their original hold owner before shortcut resolution.

Header sorting and occurrence reordering notify Qt of a vertical permutation.
Persistent indexes follow each occurrence. Track drags and inline draft capture
read complete selection ranges in order, falling back to Qt for partial cells.

With 1,000 to 9,999 artist rows, typing within one Qt event turn applies
the latest query once. Finishing the edit flushes pending input. Clearing
and programmatic changes still dispatch immediately.

The query worker prepares full-Collection selection diagnostics. Reuse requires
the exact distinct membership and matching native IDs and source UUIDs.
These diagnostics confer no authority to publish edits.

For inventories of at least 10,000 tracks, `BrowserQueries` owns a resident Qt-free
helper with bounded search/sort caches and compact occurrence offsets. All existing
searchable display fields and every matching row remain available. No result cap,
column removal or reduced search vocabulary is introduced. New queries, clearing,
sorting and selection retain the latest source/view owner and inline drafts.
Clearing search anchors the highlighted occurrence at its current screen row
within normal scroll bounds; surrounding tracks follow the active playlist or
header-sort order. Deferred query publication preserves the latest selection.

The track table selects rows. Its horizontal header keeps a separate empty
selection so painting a sort or resize handle never checks every selected cell.
My Tags counts memberships in one pass over selected occurrences. Equal sets
can share immutable display values within a refresh when no pending assignment
changes them. Edit requests still capture each track and its own preconditions.

Prepared playback gestures at every library size reserve their transport/navigation intent immediately.
`PlaybackPreparation` freezes the complete supplying order and checks selected
media on a joined worker before guarded deck submission. Browsing or metadata ACKs
cannot retarget that captured gesture. Backup/Restore suspends and joins these
owners; shutdown closes admission and drains them before player teardown.
Loaded highlighting resolves one exact occurrence without recapturing every song.
Sidebar refresh invalidates its previous projections before building replacements;
it retains the complete replacement through browser publication. Collection sparse
refresh uses its visible-pool context independently of native tag/playlist layout.
Native playlist activation still rejects a changed source catalog revision.

Local playlist changes enter an ordered RAM lane and show pending feedback before
background canonical publication. RAM acceptance does not mean durability. Failed
saves retain their captured retry/discard ownership. Track Info prepares the
selected complete dialog and artwork outside its opening gesture. During bulk
metadata changes the hidden editor waits for the navigation burst to settle.
An explicit open requests preparation immediately. Browser missing
file hints are background observations and do not authorize filesystem mutations.
Editing display values keeps the existing library scan schedule. If a save
invalidates import hints, the worker checks those imports without advancing
the full scan. Source changes, replaced imports and full row invalidations
still request a fresh inventory check.

Removal review preserves earlier accepted metadata/prep saves and their durable
ACKs before preparing Delete. Waiting for a selected predecessor uses the existing
400 ms bounded retry instead of a zero-delay review loop. Source/changed/idle
wakeups still request an immediate review; no pending-save or native guard is
bypassed. Ordering tests observe the actual canonical/request/native/ACK phases
individually rather than treating several durable transactions as one timer tick.

## Measuring responsiveness

Use isolated workloads for the interaction being investigated.

| Probe | What to inspect |
| --- | --- |
| [Browser](../scripts/benchmark_responsiveness.py) | Generated 10k and 100k collections, authored duplicate occurrences, fresh and repeated queries, complete Qt paints, event gaps and memory use |
| [Input bursts](../scripts/benchmark_input_bursts.py) | Seeded key, wheel, click and controller sequences without waiting for each result. Inspect each dispatch, the longest event gap and final state |
| [Prep](../scripts/benchmark_prep_responsiveness.py) | Full prep data captured on a bounded worker queue and independently replayed after timing |
| [Edit pipeline](../scripts/benchmark_edit_pipeline.py) | Cue, grid and metadata bursts, queue pressure and durable completion under load |

Run a burst replay in a fresh Cocoa process with a generated library.

```sh
.venv/bin/python -m scripts.benchmark_input_bursts --tracks 10000 --tags 100 --rounds 10 --seed 1500 --out build/input-stress/replay-1500.json
```

Each round shuffles the actions within a group. The probe gives Qt 5 ms
between dispatches and checks the final view after outstanding queries settle.
`gap_after` counts dispatches completed before the delayed timer callback.
The selection and filtered groups exercise Select All with diagnostics.
`gaps_over_50_ms` records each long timer interval and its dispatch count.
The preceding input helps locate a stall, but a delayed callback can also
include other queued work. Settings and generated device pages exercise local
presentation. Device discovery, live storage, native playback and source
writes stay outside this probe. The USB editor can be cold on first open.

Report first use separately from repeated samples. Record handler return,
complete paint and the longest GUI event gap. A handler can return while rows
are still being prepared. A Qt paint callback cannot establish physical display
timing. For writes, measure canonical durability and native acknowledgement
separately from visible feedback.

Keep the source fingerprint, fixture size and sample count with each result.
A successful run alone does not establish responsiveness on another machine
or qualify writes to a live library or device. See [player measurements](player-performance.md)
and [controls during background writes](control-write-reliability.md).
