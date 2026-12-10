# Measuring player loading and presentation

## Zoom reconstruction and measurement scope

[HANDOFF](HANDOFF.md) identifies the installed package. [PLAYER](PLAYER.md)
records the current BLUE/RGB reconstruction: one finest signed curve, continuous
physical time footprint and constant vertical scale through all thirteen zooms.
The range index changes query cost, not waveform data. Source packets, authored
palette fields, overview, 3BAND, grid styling and audio timing retain their owners.

Independent numerical Metal checks compare interpolated boundaries and interior
knots against float64 source-space oracles, including quiet/asymmetric carriers,
all zooms and drawable scales, dense intermediate footprints, padded indexed
ranges and track boundaries. Actual Cocoa pixels separately check invariant
constant-source height and physical palette positions. Neither evidence alone
establishes every media/display combination or user visual acceptance.

The runtime index is built once during the existing selected waveform upload,
inside its shared Metal allocation. An isolated extracted-helper workload at
300,000 finest cells measured 2.27 ms median index preparation and 262,144 extra
bytes, 4.15% over its original mip allocation. This is an index-only synthetic
measurement, not complete track-load latency or audio response. The source and
workload receipt is `build/source-review/zoom-scale/range-index/helper-receipt.json`.
Current rendering receipts are under `build/source-review/zoom-scale`; loading
measurements retain the independent source identities below.

The paired headless renderer comparison is pinned to source
`60938854d5b394427f968b6f114e69bcac8ddeaea1076f1d2782fddbdd2ded6c`.
It executes the production compute/vertex/fragment paths against the signed
installed renderer's extracted shader, using identical buffers and viewports.
Across 104 performance cases, the immutable-fixture Retina median GPU command
cost is 2.496→2.215 ms. A derived 6300-Hz representation changes 1.886→2.334 ms;
its worst warm zoom median is 3.771 ms. These finite sequential measurements
include attribute printing and drawing, exclude compilation/upload, and establish
neither a general speedup nor input/audio/track-load latency.

Twenty-four synthetic groups span three difficult signed patterns, four physical
footprints and both drawable scales. Selected actual RGB pixels match an
independent float64 dense pixel model within one display code. Across 2,304
fractional-phase column comparisons, the worst grouped photometric RMS error is
0.149% of mean energy. Dense carriers can show more high-frequency contrast than
the older coarse representation; some whole-crop energy pulse metrics also rise.
Those counterexamples remain in the receipt. The independent model explains the
selected changes without demonstrating added sampling error; this does not
establish universal alias reduction or every pixel/media/display combination.
The comparison movie shows the same passage through all thirteen stops and does
not establish user visual acceptance.

The responsiveness-pass player loading/upload results below remain pinned to build-201
source `400415f461d99f8341ce54f51e51deda4288b91aaeeb47327e800040c3bdc550`
and native library
`4a8d9a828f8cf6b00227c8deab607564e781f128104c486e13e877b8a2f14b24`.
Their matched earlier source is
`e7438fe658eba446ba265861db2e4818747c6728d7cfab2cd604cffe30291082`.
They are not new performance measurements of the current renderer. Other scoped comparisons
below retain their original source/build pins. Loading receipts remain in their named player measurement directories.

## Whole-player probe

`scripts/benchmark_player_readiness.py` measures distinct generated WAV, MP3,
AAC and ALAC sources through the actual muted PlayerBar and optional isolated
MainWindow. Corpus generation precedes fresh measured children. Each codec has
separate first-use, genuinely distinct cache misses, repeated hits, alternating
hits and unique hits. It never substitutes repeated requests for distinct media.

```sh
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python \
  scripts/benchmark_player_readiness.py \
  --corpus-dir build/check/player-corpus --out build/check/player.json \
  --seconds 12 --unique-tracks 20 --runs 30 --modes BLUE,RGB,3BAND
```

`--autoplay` includes replacement of an actively playing source and its outgoing
fade, with native output muted. `--main-window` adds the generated library/browser
path. `--qt-paint` is a separate widget-paint proxy. Generated sources are
nonsparse, content-distinct and hash-checked. Protected reference media/cache
bytes, complete source ownership, cue positions, surfaces, worker joins and
transport must remain exact. Reusing another corpus specification is rejected.

The request's expected generation fences every observation, including a forced
reload of the same track while its old decoder is still fading. Positive decoder
duration means header readiness; polled PLAYING is a transport proxy. Complete
native surfaces and a subsequent actual presentation counter are required.
The latter is a post-completion dirty-frame proxy, not a generation-tagged first
pixel or physical input/audio latency measurement. Native bounded frame traces
separately verify pixels and positive actual presentation timestamps.

Memory observations use current task RSS, natural allocation/GC and joined
shutdown. A retained allocator plateau alone does not prove a leak. No Python
live-frame sampler, forced GC or GC suppression qualifies these measurements.

## Current native loading behavior

Paused requests retain a generation/request ticket until a positive actual
presentation. GPU completion and zero-time dropped callbacks do not retire the
request. The display link stays awake for that acknowledgement, then sleeps.
Eight dropped-frame attempts bound a wake burst; missing callbacks and unavailable
drawables/geometry use bounded deadlines and 100/250/500/1000 ms backoff. New
requests bypass backoff. Continuous playback and cue preview retain their cadence.

Signed audio-detail mips fill one shared Metal allocation directly. Original
signed LUT values and envelope payload bytes remain exact. Current intentional
rendering changes are scoped separately above. Periodic
generation checks abandon superseded fills before publication. Selected-cache
reads share one descriptor/header within a single checked receipt, retaining
section checksums and fresh audio/cache epoch checks. Mutable standalone reads
retain their existing validation. Worker manifest transfer preserves immutable
grid geometry while detaching mutable metadata. Quiet Qt decoders poll worker
cancellation, stop and dispose on their owning thread.

The native phase probe uses identical generated 1 kHz signed envelopes, no
decoder/source I/O and five warm uploads per size. Its two-hour input is an upload
stress case, not fresh analysis of two hours of music.

| Native upload | Before warm median | After warm median |
| --- | ---: | ---: |
| 10 minutes | 5.52 ms | 2.62 ms |
| Two hours | 55.51 ms | 30.81 ms |

Observed two-hour post-upload RSS fell from 757.45 to 607.09 MB after removing a
151.5 MB temporary envelope allocation. Exhaustive signed-value/mixed-mip output
matches the pinned pre-change 961,200-byte oracle. Before the separately requested
non-red grid color and zoom-policy adjustments, six sampled paused/playing BGRA
captures matched exactly. That earlier result is not whole-frame parity for the
current appearance. Current ordinary guides and the BLUE/RGB 48-scale change have
the separate scoped checks above. All three modes across thirteen zooms retain
their palette/cadence checks. After the measured eight-attempt wake policy,
the isolated dirty/seek/geometry traces observed actual presentation roughly
41.5–41.6 ms after the first display callback and flat paused idle counters.
These are bounded local observations, not universal latency or pixel-parity
claims. Native component receipts are in `build/source-review/player-native`;
broader player reports use `build/source-review/player-readiness`.

Audio decode, playback and Metal rendering already run natively. The measured
paused-display lifecycle, cache ownership and redundant-copy costs do not require
a Rust port; replacing their implementation language would not fix those policies.

## Broader pinned player measurements

The matched RGB muted-autoplay runs use the same frozen probe, generated
12-second corpus, twenty distinct tracks per codec and thirty repeats, with
unchanged protected inputs. Each run contains 401 samples, including a separately
identified pinned reference. Complete-waveform timing includes the outgoing
playing source's fade; it is not just cache-read/upload time.

| Codec | Before repeated complete p95 | Final repeated complete p95 |
| --- | ---: | ---: |
| WAV | 48.32 ms | 49.63 ms |
| MP3 | 44.28 ms | 46.23 ms |
| AAC | 53.99 ms | 46.71 ms |
| ALAC | 46.25 ms | 45.34 ms |

These results are mixed; they do not establish a universal faster playing-track
replacement. Median settled time remains roughly 82 ms, including the explicit
post-completion presentation proxy. Observed pre-shutdown RSS in this workload
is 390.31 → 344.56 MiB, and joined shutdown 371.78 → 326.11 MiB; allocator/codec
retention and this finite workload limit that comparison.

Final paused checks cover all three modes, with 401 samples each. RGB repeated
complete median/p95 is WAV 6.24/7.14 ms, MP3 3.07/3.67 ms, AAC 3.98/4.73 ms and
ALAC 3.24/4.03 ms. The pre-change broader paused workload failed actual-presentation
readiness, so no successful before paused timing is invented for that workload.

A separate final four-minute corpus has four distinct sources per codec and
273 3BAND samples. Repeated complete medians are 8.29–12.27 ms, p95 10.00–12.80 ms;
maximum warm GUI gaps by codec are 4.05–24.64 ms, retaining an AAC outlier. First
uncached complete analysis is 1.31–1.99 seconds across those four codec firsts,
with a 24.64 ms largest GUI gap over the entire workload. This measures real generated nonsparse decode and
analysis, unlike the separate two-hour native-upload stress. Fresh waveform
analysis still costs work proportional to its source.

The final 400-sample MainWindow lane additionally exercises generated library/source
acquisition, complete selection/loading, joins and Qt painting. An explicitly
reused already-complete selection (120 samples) is labeled reuse, not a new
preparation. Its maximum observed GUI gap is 61.67 ms; the Qt-paint proxy and
first-use callbacks remain visible costs rather than an instant-click claim. None
of these probes operates Sonny's installed app, library, accounts or devices.

The same pinned-reference probe also retains thirty forced warm loads per mode
before and after. Complete-waveform p95 is BLUE 11.11 → 10.06 ms, RGB 9.80 →
9.10 ms and 3BAND 9.68 → 9.21 ms. That smaller cached-track improvement is distinct
from the larger native-upload stress gain. It has no actual-presentation endpoint.

## Pinned cached-track probe

`scripts/benchmark_track_load.py` loads the pinned offline MP3 and waveform
reference through the actual `PlayerBar`, `WaveformWorker` and CoreAudio/Metal
adapter. It reconstructs a disposable cache; it never resolves the historical
audio path embedded in the fixture. The probe checks the protected bytes before
and after, and requires the disposable waveform record to remain unchanged.

No main application window, live library, AppData, account, device discovery or
audible playback is involved. Each mode gets a fresh player and one separately
reported first load, followed by repeat loads. The native backend and Cocoa
platform are required. Preparation of the fixture cache is outside the timing.
Run `./build_native.sh` first after changing native sources; the report records
the actual loaded library hash as well as the source and probe hashes.

```sh
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python \
  scripts/benchmark_track_load.py --out build/check/track-load.json --runs 20
```

Use `--mode BLUE`, `RGB` or `3BAND` to narrow an investigation. The default checks
all three. The report includes source fingerprint, Python/Qt versions, architecture,
fixture hash, every sample, median, nearest-rank p95, minimum and maximum.
It does not drop slow observations or apply a hardware-dependent pass threshold.

## What each timestamp means

All timings start immediately before the accepted `play_track` request in the
isolated probe. This excludes browser/source acquisition and an old playing
track's fade-out. All loads are paused and explicitly force a new generation.

| Report field | Endpoint |
| --- | --- |
| `request_return_ms` | The synchronous load call returned to its caller |
| `cues_grid_ms` | The current manifest's cue/grid publication reached the player |
| `complete_waveform_ms` | Both native waveform scales were accepted and the UI received their completion |
| `track_ready_ms` | The current player's readiness signal arrived after its waveform gate |
| `decoder_ready_ms` | The current native decoder reported a positive duration |
| `settled_ms` | Player readiness, decoder readiness and joined preparation workers all observed |
| `max_event_gap_ms` | Largest observed gap in a 2 ms GUI heartbeat during this load |

The probe additionally requires both native surfaces, the expected UI cue
positions, two native cue markers, a positive decoder duration, paused transport and
zero playback errors. A fast partial surface or unfinished worker is a failure.
The report retains the first load separately; it does not flush the OS disk cache.

## Limits and complementary checks

`track_ready` can precede a zero-position decoder header. `settled_ms` accounts
for both; neither timestamp proves the physical first pixel or first audible
sample. The existing `first-audible-output` player diagnostic is a polled PLAYING
state observation, not a CoreAudio output-latency measurement, and is not used by
this paused probe. End-to-end presentation/audio work needs its own native trace.

The single local MP3 fixture does not establish cloud hydration, fresh analysis,
all codecs, hour-long sets, main-window/library contention or another Mac's speed.
Correctness checks for stale generations, cues on both scales, complete first
surfaces, rapid replacement and joined cancellation remain in
`tests/test_native_deck.py`, `tests/test_ui.py` and the waveform suites.

`scripts/profile_player.py` separately measures resident memory during switching
and can capture bounded rendering traces. It uses the same verified fixture and
the public `waveform_sections.decode_sections` codec. Timing and memory probes
are diagnostics; they do not replace the [full release gate](test-release-gate.md)
or authorize tests against a live source.

## Prepared-load extraction comparison

The preparation/view/accepted-load extraction used the same native library,
probe, protected fixture and 20 warm forced loads per mode before and after.
Every sample remains in `build/source-review/cleanup-load-before.json`,
`cleanup-load-after.json` and `cleanup-load-confirmation.json`. First loads are
reported separately in those receipts; these are local observations, not budgets.

| Mode | Before complete waveform median / p95 (ms) | After median / p95 (ms) | Confirmation median / p95 (ms) |
| --- | --- | --- | --- |
| BLUE | 9.30 / 10.80 | 9.27 / 10.15 | 9.04 / 11.19 |
| RGB | 9.01 / 9.46 | 9.09 / 10.07 | 8.78 / 9.47 |
| 3BAND | 9.04 / 10.52 | 9.11 / 10.91 | 8.98 / 9.76 |

The after run retained one slow 3BAND load: 55.75 ms complete waveform,
61.17 ms settled and a 30.56 ms maximum heartbeat gap. It prompted the full
confirmation run, whose warm heartbeat maxima were 5.28 / 4.09 / 3.95 ms for
BLUE / RGB / 3BAND. The slow observation did not recur in that run; its cause
is unresolved, and it is not discarded from the comparison.

Warm settled p95 stayed between 16.25 and 16.54 ms across all runs/modes.
The BLUE first load settled in 73.04 ms before and 51.74 ms after; first use
includes lazy preparation and is not a cold-disk measurement. All recorded
loads retained complete surfaces, expected cues, paused transport and joined
workers, with unchanged disposable cache and protected fixture bytes.
No repeatable loading regression was observed in this bounded measurement;
cloud, uncached, long-set, full-window and physical-output limits still apply.

## Finishing-pass workload and results

`scripts/benchmark_finishing.py` runs each component in a fresh owned child with
private Qt state, public-provider/discovery guards and generated or pinned inputs.
The same frozen probe, native library and arguments produced `finishing/before.json`
and `finishing/after.json` under `build/source-review`; each retains all samples,
first use, medians/p95, CPU profiles, source fingerprints and input-preservation
assertions. A separate browser confirmation retained another full sample set.

```sh
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python scripts/benchmark_finishing.py \
  --out build/source-review/finishing/after.json --runs 5 --tracks 10000 \
  --planning-tracks 250 --long-minutes 120 --uncached-seconds 12 --switches 40
```

| Endpoint | Before | After | Scope |
| --- | --- | --- | --- |
| Complete source startup, warm median / p95 | 3,819 / 3,903 ms | 3,638 / 3,648 ms | Five warm launches; synthetic 10k snapshot |
| Initial complete browser projection | 1,419 ms | 1,207 ms | One first projection per run, including paint proxy |
| Clear search, median / p95 | 82.37 / 87.61 ms | 35.05 / 36.94 ms | Five complete table/Artists results |
| Collection/Artists view switching, median / p95 | 142.97 / 212.05 ms | 86.94 / 152.62 ms | Ten view changes |
| CDJ catalog reconciliation median | 108.76 ms | 93.57 ms | Separate identical 3,300-track/660-playlist fixture |

The browser confirmation measured clear-search median/p95 36.27/38.63 ms and
view-switch median/p95 88.32/149.89 ms. A separate pure loaded-song navigation
comparison at 10k rows measured 10.06 ms for full-order reconstruction versus
3.58 ms for the new bound-song/scalar resolution, with equal index/count output;
this is policy computation, not a loaded-window paint or audio measurement.
The initial browser paint/projection still has substantial Qt item-construction
cost. Startup improved modestly; these observations establish no cold-disk or
maximum-speed guarantee. Startup heartbeat gaps during complete preparation
remain roughly 1.7 seconds at this generated scale, not ordinary interaction stalls.

Pinned cached waveform medians remain 8.7–9.3 ms. The generated two-hour cached
surface measured roughly 169–175 ms median before and 167–170 ms after, with GUI
heartbeat maxima under 9 ms in the baseline. The long source is sparse silence
with a generated varying signed waveform: 7.2 million 1-ms cells, about 27 MB
compressed cache. It tests full native upload/timeline/decoder readiness, not
fresh analysis of two hours of music. Initial 12-second generated analysis includes
lazy analyzer imports; later modes share imports and are reported independently.

Forty alternating short/long loads retain joined workers and show bounded RSS
plateaus around 951/1,187 MiB before and 950/1,187 MiB after. Long-to-long growth
was under 0.4 MiB in either run. Fixture generation precedes the first RSS sample;
the separately reported analyzer profile precedes shutdown, so allocator retention
is included. These samples do not establish a leak or normal app idle footprint.

Actual generated stock/dual dry-run plans cover 250 distinct WAV sources and
preserve source/target bytes and selection. Stock warm median was 275.63→270.92 ms;
dual was 187.08→188.15 ms. These are substantially unchanged. No physical device,
commit, cloud hydration, fresh native source query or recipient hardware is tested.

## Track-edit pressure comparison

[benchmark_edit_pipeline.py](../scripts/benchmark_edit_pipeline.py) compares frozen
source `859af2e…` with measured source `a439c7c…` using the same probe `848c10f…`, all
60 pinned dependencies and private Python 3.14.10 runtime. The summary receipt is
`build/source-review/edit-pipeline/release-source-comparison.json`. Independently
verified `release-measurement-samples.json` in that directory retains every raw
sample, refusal, source/runtime/artifact hash, median, nearest-rank p95/p99 and
maximum from its six normal before/after reports. Full generated state/grid
payloads are represented by hashes. No profiler, OS sampler, live-frame access
or GC configuration change was used in these comparison runs.

Those edit-pressure timings qualify source `a439c7c…`, before the separately
packaged window-geometry, playlist-input and pending-deletion changes at
`81c435d3…`. They have not been relabeled as measurements of the installed build.

Each GUI burst mixes 194 cue/grid/metadata commands over three generated orders,
with repeated track switches and a 200 ms held local writer. It covers all eight
Hot and Memory slots, grid shifts, downbeat, double/half, manual BPM and ten ordinary
metadata fields. The representative case has 1,000 grid rows (about eight minutes
at 128 BPM) and 10,000 browser rows; the extreme case has 15,360 rows/two hours.

| Workload | Before accepted / missing previews | After accepted / missing previews |
| --- | --- | --- |
| Small: 64 grid / 2 browser rows | 132/194 / 33 | 192/194 / 0 |
| Representative: 1,000 grid / 10k browser rows | 131/194 / 31 | 191/194 / 0 |
| Extreme: 15,360 grid / 10k browser rows | 131/194 / 31 | 191/194 / 0 |

| Accepted handler, p95 / maximum (ms) | Before | After |
| --- | --- | --- |
| Small cue | 2.00 / 2.51 | 1.35 / 1.98 |
| Small grid | 3.69 / 225.03 | 1.25 / 1.33 |
| Small metadata | No accepted samples | 0.51 / 2.08 |
| Representative cue | 2.03 / 2.46 | 1.38 / 5.26 |
| Representative grid | 12.47 / 241.97 | 7.37 / 8.53 |
| Representative metadata | No accepted samples | 4.50 / 57.12 |
| Extreme cue | 2.26 / 4.23 | 1.60 / 160.43 |
| Extreme grid | 370.93 / 581.93 | 247.23 / 278.97 |
| Extreme metadata | No accepted samples | 4.82 / 96.07 |

The before metadata requests were refused during canonical publication; their
short refusal times are not successful-edit performance. Each after run accepted
all 60 metadata commands with immediate pending feedback; every accepted preview
and canonical final state was exact. Two small-case and three larger-case grid
requests retained existing unqualified lead-in/end-bound refusals. Handler return
is timed before snapshot inspection/Qt paint; independent
expected-state replay follows the timed burst and joined local writes.

The representative natural GUI heartbeat p95 improved 108.31→80.81 ms, while its
maximum worsened 139.91→171.99 ms. Extreme heartbeat p95 improved 311.24→119.10 ms,
with a maximum of 563.46→493.22 ms. Cue handler maxima also worsened at the larger
scales. Callback/allocation outliers remain; these finite observations do not
establish universally instant interaction.

The MainWindow lane uses an inert decoder and source sentinel: it proves local
intent durability and actual controller/widget previews, with Qt paint as a proxy,
not physical input-to-pixel, audio loading or native SQL performance. Separate
disposable SQLCipher/controller fixtures accepted all 90 metadata inputs, proved
each request canonical before SQL, matched exact readback/ACK operations and
drained canonical/retirement queues. Their enqueue p95 was 25.33→0.21 ms, with
maximum 34.01→0.62 ms; native apply medians were 20.40→19.65 ms. Separate real
cue/grid stores verified all
22 operations; [shared-database regressions](../tests/test_mixed_track_native_writes.py)
cover mixed native domains. No live library or device was touched. These normal
controls neither identify the earlier instrumented crash's root cause nor prove
that a runtime patch fixed it.

## Why the finishing pass keeps the hybrid runtime

Profiles found repeated browser order/song-pin construction and empty-overlay
validation. Arrow refresh now observes its bound song and occurrence scalars;
valid empty overlay state returns no cells without validating unrelated queues
for every row. Edit admission, scheduling, workers and ACKs keep their own guards.
The CDJ improvement avoids repeated PurePosixPath suffix construction, retaining
case/Unicode/parent/backslash spelling, deep-copy ownership and publication guards.

Analyzer CPU was largely in NumPy/SciPy/FFT; stock/dual planning spent substantial
time in filesystem observations and existing parsers. The native CoreAudio/Metal
and Rust CDJ components already own their compute paths. This evidence supports
removing repeated Python work, not a new Rust bridge or a whole-application port.
No native ABI, saved record, source permission or journal protocol changes result.

The fresh build 197 package separately passed first plus five complete packaged
10k startup samples under Python 3.14.10 and all 60 pinned dependencies. Complete
readiness took 4,220 ms first use. Warm samples were 3,977, 3,974, 3,962, 4,034
and 3,992 ms (median/p95 3,977/4,034 ms). The exact receipt is
`edit-pipeline/package197-final-startup/receipt.json` under `build/source-review`;
there is no matched package speed comparison. Four frozen native Startup/normal
quit launches retained saved manual client sizes 1417×917 and 1320×880. Separate
Cocoa regressions cover actual resizing, close events and fresh-process reopening.

The 7,720-case gate for that pinned comparison passed the original native
cadence criterion on its 120 Hz display, including the 114 FPS minimum. Earlier retained observations
included about 113 FPS. A separate visible native diagnostic joined all 120
drawables to their command buffers and system presentation requests: every CPU
request and GPU completion preceded its deadline, including one unpresented
drawable. This bounds that observation's application-side timing; it does not
establish a cause for every missed presentation or a rendering fix. Neither the
cadence threshold nor the full-gate case was weakened or waived.
