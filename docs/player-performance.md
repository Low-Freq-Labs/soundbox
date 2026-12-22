# Measuring player loading and presentation

Use the [player guide](PLAYER.md) for transport and readiness behavior and
[waveform rendering](waveform-rendering.md) for the display pipeline. The
[installed baseline](HANDOFF.md) records which package was actually verified.

## Choose a measurement

| Question | Check |
| --- | --- |
| When is a new track ready? | [Whole-player probe](#whole-player-probe) with generated audio and separate cold and warm loads |
| How long does a cached track take? | [Cached-track probe](#pinned-cached-track-probe) with the protected offline MP3 |
| Does the waveform scroll evenly? | [Presentation cadence](#presentation-cadence) using actual Metal presentation times |
| Are colors and geometry stable? | [Waveform checks](waveform-rendering.md#what-the-checks-establish) using captured pixels and numerical references |
| Is the UI blocked during an edit? | [Browser and prep probes](browser-responsiveness.md#measuring-responsiveness) and [control checks](control-write-reliability.md) |

Run from the repository root on macOS with the pinned environment. Rebuild the
native deck with `./build_native.sh` after native changes. Keep the source and
native library hashes, hardware, refresh rate, workload and sample count with
the result. Separate first use from repeat loads and retain slow observations.

## Presentation cadence

Run the native checks with a visible Cocoa session.

```sh
./check.sh --focus \
  tests.test_native_deck.NativeDeckContract.test_populated_rgb_playback_cadence_at_every_zoom \
  tests.test_native_deck.NativeDeckContract.test_player_pause_resume_during_zoom_never_rewinds_a_presented_frame \
  tests.test_native_deck.NativeDeckContract.test_rgb_scroll_matches_fresh_signed_detail_through_incoming_edge \
  --cocoa
```

The cadence check plays one generated track continuously through all 13 zooms.
At each zoom it allows 150 ms for the change, then measures one second of
playback. It checks the number of presented frames, average frame rate,
longest gap, audio position advance and underruns. It avoids pixel readback
during that timing window. The other two checks cover play/pause during zoom
changes and the pixels entering at the right edge.

Cadence windows arm a bounded timing trace without drawing markers or
copying pixels. On failure the test adds the submitted target count,
zero-time drops, pending callbacks, GPU completions past targetTimestamp and
maximum callback, commit and target spacing. The reported timing window
selects submitted frames by target presentation time. The pass decision uses
actual presentations. A skipped target, a zero-time drawable and a late GPU
completion are separate observations. None establishes the cause on its own.

For a standalone trace use diagnostic_begin_timing_trace, then
diagnostic_finish_frame_trace with an empty output directory. The CSV includes
both display-link timestamps, the time immediately before commit, GPU start
and end, and reported presentation. Finalization can wait for outstanding
callbacks. Run it outside the measured interval.

At 120 Hz a refresh takes about 8.33 ms. A 16.67 ms interval can be visible
even when the average rate is high. Report the longest gap and distinguish
startup, steady motion, zoom changes and seeks. A GPU completion timestamp
only records when rendering finished. A positive drawable presentation time
records a frame the system reported as displayed. Neither measures physical
speaker output.

[Temporal capture](../scripts/capture_waveform_temporal.py) reads an existing
track cache and source. Use it only with authorized inputs. Its default zoom
list covers the five closest stops. For a full sweep, pass
`--zooms 24 32 48 64 92 128 184 256 384 576 864 1152 1500`.
Compare target intervals, actual intervals, dropped presentations and GPU
completion times. A preview sweep alone cannot validate moving playback.

## Loading and paused presentation

The selected-track worker checks the cache header, section checksums and audio
identity before publishing a complete surface. Signed detail and its range index
share a Metal allocation. Superseded loads must release their workers without
publishing over a newer request.

For a paused deck, [PausedPresentation](../native/PausedPresentation.h) keeps
a repaint pending until the system reports a positive presentation time.
Dropped frames get up to eight attempts per burst. Retry delays increase from
100 to 250, 500 and 1000 ms. A new request bypasses that delay. Continuous
playback and interactive preview have separate scheduling.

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
The report records the loaded library hash alongside the source and probe hashes.

```sh
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python \
  scripts/benchmark_track_load.py --out build/check/track-load.json --runs 20
```

Use `--mode BLUE`, `RGB` or `3BAND` to narrow an investigation. The default checks
all three. The report includes source fingerprint, Python/Qt versions, architecture,
fixture hash, every sample, median, nearest-rank p95, minimum and maximum.
It does not drop slow observations or apply a hardware-dependent pass threshold.

### Cached-track timing fields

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

### Limits and complementary checks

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

## Broader workload

[The combined benchmark](../scripts/benchmark_finishing.py) runs startup,
browser, player and export-planning workloads in isolated child processes.
Use a fresh report path. The optional `--app` argument selects a packaged
application for the isolated startup check.

```sh
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python scripts/benchmark_finishing.py \
  --out build/check/finishing.json --runs 5 --tracks 10000 \
  --planning-tracks 250 --long-minutes 120 --uncached-seconds 12 --switches 40
```

Keep long cached loads separate from uncached analysis. Generated export
planning does not measure physical device throughput. Compare runs only when
their inputs, completion criteria and sampling methods match.
