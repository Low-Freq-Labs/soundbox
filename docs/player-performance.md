# Measuring selected-track loading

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
