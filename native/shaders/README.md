# Embedded Metal waveform program

[WaveformShader.h](../WaveformShader.h) includes adjacent raw C++ literals in dependency order.
Their contents form one eagerly compiled Metal program, without runtime source-file loading.
These headers are literal fragments, intentionally without include guards or host declarations.

- `Types.h`: GPU packet layouts, transfer functions and full-screen vertex entry point.
- `Sampling.h`: waveform/detail interpolation, finest signed-range queries and occupancy.
- `Palette.h`: BLUE palette, shared RGB/BLUE transition timing and red-reference calibration.
- `Attributes.h`: attribute evaluation and main/overview compute kernels.
- `Coverage.h`: pixel-area integration, signed intervals and independent 3BAND composition.
- `Waveform.h`: overview sampling, waveform composition and RGB horizontal filtering.
- `Overlays.h`: beat/cue projection, local masking and overlay vertex/fragment entry points.

Host packet layouts live in [deck/WaveformTypes.h](../deck/WaveformTypes.h).
Mode geometry, palettes, signed source lattice, transfer/attachment semantics and buffer slots are contracts.
Legacy and 3BAND specialize both selectors. RGB specializes inactive 3BAND only. BLUE stays generic.
Specialized/generic pixels are checked byte for byte.
The [numerical/native oracles](../../tests/native/README.md) compile this same program.
See the [rendering map](../../docs/waveform-rendering.md) for the full path and evidence limits.
