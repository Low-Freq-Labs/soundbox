# Native runtime

Apple Silicon/macOS 14+ audio, rendering and process guards.

- `SoundboxDeck.h`: public C ABI; `SoundboxDeck.mm`: lifecycle/ABI forwarding; [deck](deck/README.md) owns transport, audio, decoding, uploads and frame stages.
- `WaveformShader.h`: embeds [shader fragments](shaders/README.md) as one Metal program, eagerly compiled during deck initialization.
- `PresentedFrameState.h`: coherent presentation/statistics/reset; `PausedPresentation.h` retains dirty epochs until actual presentation, with bounded dropped/hidden-frame retries. Their pure C++ regressions need no AppKit.
- `PlaybackState.h` fences terminal/start transitions; `GainEnvelope.h` gives the callback sole envelope progress ownership and nonblocking command reads.
- BLUE and RGB share signed audio geometry and a whole-pixel playback position. BLUE uses its own palette and PWV5 spectral data.
- RGB filters the main lane before overlays. The [rendering guide](../docs/waveform-rendering.md) lists the weights for each zoom.
- Below 128 points/second, the RGB main lane calibrates red brightness against the same source interval at 128 points/second.
- `RGBRedOverviewState.h` owns the independent overview gains, cache keys and GPU completion state.
- The signed range index shares the audio detail allocation. Uploads preserve source timestamps and extrema.
- ABI 9 supports optional PWV4/PWV6 preview packets prepared by the selected-track worker.
- 3BAND uses PWV7 contours, continuous motion and a main-lane gain of 1.35. Its PWV6 overview uses a static 1200 × 25 image.

- Mini cues use the resident waveform timeline before decoder duration; timeline publication wakes paused rendering.
- `ProcessGuard.c`: native process observations consumed directly by the Python source guards.
- `IpodIdentity.c`: bounded, non-seizing USB IN identity reads; exact mount/BSD/USB guards and canonical plist stdout, no device files.
- [cdj](cdj/README.md): separately built Rust catalog renderer/analysis helper.
- `CMakeLists.txt` defines the libraries/helper; root `build_native.sh` builds them.

Preserve callback/thread ownership, timing, atomics, eager pipeline readiness and waveform output; never allocate or block in the realtime audio callback.
Rebuild changed native code, then affected player/waveform checks; full `./check.sh --render` before publication. Read [player contracts](../docs/PLAYER.md) and [native gotchas](../docs/GOTCHAS.md) before changes.
