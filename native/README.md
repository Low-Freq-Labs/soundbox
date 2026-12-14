# Native runtime

Apple Silicon/macOS 14+ audio, rendering and process guards.

- `SoundboxDeck.h`: public C ABI; `SoundboxDeck.mm`: lifecycle/ABI forwarding; [deck](deck/README.md) owns transport, audio, decoding, uploads and frame stages.
- `WaveformShader.h`: embeds [shader fragments](shaders/README.md) as one Metal program, eagerly compiled during deck initialization.
- `PresentedFrameState.h`: coherent presentation/statistics/reset; `PausedPresentation.h` retains dirty epochs until actual presentation, with bounded dropped/hidden-frame retries. Their pure C++ regressions need no AppKit.
- `PlaybackState.h` fences terminal/start transitions; `GainEnvelope.h` gives the callback sole envelope progress ownership and nonblocking command reads.
- Main BLUE uses native LUT/encoded gradients over a resident raw PWV5 spectral proxy; exact native pixel parity is unclaimed.
- BLUE shares protected RGB geometry;3BAND keeps its own PWV7 contours/detail with main-only gain1.20→1.35 and continuous motion.
- Auxiliary BLUE inner colors are lattice attributes, not a translated RGBA texture.
- RGB red brightness uses the 128-point source-area reference below 128 points/second; the miniature uses its own whole-track footprint.
- `RGBRedOverviewState.h` owns immutable miniature gains, source/geometry cache keys and queued completion lifetime; main RGB brightness also fences height changes.
- BLUE/RGB query one finest signed curve across all zooms; a small upload-owned range index shares the detail allocation.
- ABI9 groups optional PWV4/PWV6 preview packets (1200×6/×3 bytes), preloaded on the selected worker; no cache/DSP/source mutation.
- Main3BAND uses exact joint encoded seven-color coverage; PWV6 mini is a static1200×25 premultiplied encoded opaque-stack image with a mini-only baseline floor.
- Native mini formulas do not establish whole-frame or final resampling parity; keep independent 3BAND gain1.35 and BLUE protected.
- Mini cues use the resident waveform timeline before decoder duration; timeline publication wakes paused rendering.
- `ProcessGuard.c`: native process observations consumed directly by the Python source guards.
- `IpodIdentity.c`: bounded, non-seizing USB IN identity reads; exact mount/BSD/USB guards and canonical plist stdout, no device files.
- [cdj](cdj/README.md): separately built Rust catalog renderer/analysis helper.
- `CMakeLists.txt` defines the libraries/helper; root `build_native.sh` builds them.

Preserve callback/thread ownership, timing, atomics, eager pipeline readiness and waveform output; never allocate or block in the realtime audio callback.
Rebuild changed native code, then affected player/waveform checks; full `./check.sh --render` before publication. Read [player contracts](../docs/PLAYER.md) and [native gotchas](../docs/GOTCHAS.md) before changes.
