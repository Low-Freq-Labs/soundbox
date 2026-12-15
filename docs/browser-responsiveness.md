# Browser responsiveness

Browser visits select retained complete projections. `soundbox.browser_views`
prepares Collection order, custom memberships and native authored occurrences
when presentation inputs change. Duplicate native membership pins remain distinct.
`browser_rows.RowStore` shares scalar musical cells through stable acyclic handles;
an exact structural fingerprint permits a prepared cell-store pointer swap while
retaining projections. These caches provide display data, never write authority.

`desktop.browser_refresh` owns compatible large readback preparation through
joined `BrowserPreparation` workers. Source, repository, Restore, row generation,
structure revision and source-session ownership fence publication. A newer scalar
edit retains any unfinished structural refresh obligation. Changed organization
constructs fresh projections; sparse edits replace only affected musical cells.
Artists uses a model with lightweight group/track handles allocated on access.

For inventories of at least 10,000 tracks, `BrowserQueries` owns a resident Qt-free
helper with bounded search/sort caches and compact occurrence offsets. All existing
searchable display fields and every matching row remain available. No result cap,
column removal or reduced search vocabulary is introduced. New queries, clearing,
sorting and selection retain the latest source/view owner and inline drafts.
Clearing search anchors the highlighted occurrence at its current screen row
within normal scroll bounds; surrounding tracks follow the active playlist or
header-sort order. Deferred query publication preserves the latest selection.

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
selected complete dialog and artwork outside its opening gesture; browser missing
file hints are background observations and do not authorize filesystem mutations.

Removal review preserves earlier accepted metadata/prep saves and their durable
ACKs before preparing Delete. Waiting for a selected predecessor uses the existing
400 ms bounded retry instead of a zero-delay review loop. Source/changed/idle
wakeups still request an immediate review; no pending-save or native guard is
bypassed. Ordering tests observe the actual canonical/request/native/ACK phases
individually rather than treating several durable transactions as one timer tick.

`scripts/benchmark_responsiveness.py` measures isolated generated 10k/100k sources,
first use and distinct plus repeated queries, complete Qt paint proxies, event
gaps and desktop/helper RSS. `benchmark_prep_responsiveness.py` retains full prep
witnesses on a bounded background evidence lane and independently replays them
after timing. The original edit-pipeline stress probe retains its stronger historic
heap workload. Target violations stay explicit; a successful script exit alone is
not a responsiveness qualification. No probe operates live sources or devices.

The current implementation remains Python/Qt with its existing native components.
Rust porting is a separate request; the pure projection/query and ownership
boundaries do not change source protocols, persisted formats or native ABI.

## Current measurements and limits

The retained 30-repeat generated-source run uses source `d87f8c25…` and
keeps first use separately. The focused build-200 hotfix does not repeat this
performance workload. At
100,000 tracks, the repeated p95 observations are:

| Interaction | Handler return | Complete paint proxy |
| --- | ---: | ---: |
| Collection | 1.24 ms | 36.52 ms |
| All Local, including authored duplicates | 1.15 ms | 36.31 ms |
| Custom playlist | 0.62 ms | 31.83 ms |
| Distinct new search | 0.70 ms | 87.24 ms |
| Track menu | 7.16 ms | 11.32 ms |
| Title sort | 1.95 ms | 91.57 ms |
| Track Info | 16.02 ms | 58.85 ms |

The paired menu/index improvement reduces the 100k track-menu handler p95 from
38.46 to 7.16 ms and title-sort complete paint from 106.68 to 91.57 ms. Both
runs use the same probe, interpreter and native library; operating-system caches
are not flushed. These observations are not compositor or physical-input timing.

The strict 8 ms handler / 50 ms prepared paint / 100 ms search / 50 ms event-gap
targets are not universally met. Artists, keyboard Settings, some dialogs and
large sorting still have violations. In the separate 15,360-beat two-hour fixture,
existing-grid handlers return at p95 2.26 ms, complete preparation/paint reaches
287.91 ms and canonical durability reaches 551.25 ms. Its maximum measured event
gap is 468.16 ms. All full-value replay oracles pass, with one queued evidence
frame at peak and no writer backpressure; evidence capture/serialization remains
part of that fixture's measured load. These results do not qualify arbitrary
rapid bursts, physical audio latency, live-source writes or real device exports.

The compact summary is `build/source-review/responsiveness/receipt.json`;
intermediate runs and old installation observations have been retired.
Installed identity remains authoritative
in [HANDOFF](HANDOFF.md); source measurements do not replace package or actual
curated-state handoff checks.
