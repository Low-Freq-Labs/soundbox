# CoreAudio/Metal deck internals

`../SoundboxDeck.h` is the stable public ABI; `../SoundboxDeck.mm` owns lifecycle and ABI forwarding.
`Deck.h` declares the private shared owner and documents synchronization; it is not a second API.

- `Transport.mm`: requested playback, seek, gain and preview/hold intentions.
- `Audio.mm`: realtime callback, output-device lifecycle and audio-owned visual clock.
- `Decoder.mm`: joined decoder worker, source opening, seek/refill and terminal publication.
- `WaveformUpload.mm`: generation-bound authored mode/overview surfaces and grouped upload admission.
- `AudioDetailUpload.mm`: signed detail validation, display transfer, range-index preparation and atomic publication.
- `Overlays.mm`: immutable beat/cue geometry, ruler labels and playhead packet construction.
- `Renderer.mm`: AppKit/display-link lifetime, eager pipelines, draw orchestration and actual-presentation callbacks.
- `WaveformFrame.mm`: complete surface snapshot, overview gains, attribute cache, RGB scratch texture and render encoding.
- `Diagnostics.mm`: snapshots/statistics, bounded trace reservation/copy and off-frame file output.
- `WaveformTypes.h`: host/GPU layouts; `WaveformPreparation.h`: upload-only scalar/range helpers.
- `WaveformPresentation.h`: pure displayed-pose policy; `WaveformFrame.h`: strong per-frame surface ownership.
- `AudioRing.h`: single decoder producer/audio consumer; `FrameTrace.h`: asynchronous trace lifetime.

`renderMutex_` binds a surface revision to its complete buffers, mode, grid/cue packets and counts.
Frame capture rechecks grouped upload admission under that lock, then encoding uses retained buffers after unlock.
Attribute-cache clocks follow exact audio position; waveform, guides, cues and ruler share one displayed pose.
The display thread alone owns cache mutation. GPU/presentation handlers retain shared state without the deck.
Preserve callback allocation/locking rules, teardown joins, first-frame completeness and paused presentation debt.
See [player/render contracts](../../docs/PLAYER.md), [rendering map](../../docs/waveform-rendering.md) and [native checks](../../tests/native/README.md).
