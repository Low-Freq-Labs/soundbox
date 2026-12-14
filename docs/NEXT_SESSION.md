# Color pumping investigation

Sonny chose a deep dive into the color pumping issue for the next session.
[HANDOFF](HANDOFF.md) records installed build 215 and its actual runtime handoff.
Preserve the completed Metal cleanup and controls/background-write fixes.

The RGB/BLUE darkening/pulsating report remains unresolved across all zooms.
No color remedy has been accepted. Do not repeat rejected color experiments or
interpret the cleanup, numerical checks or captured pixels as a pumping fix.

## Current references

The [rendering map](waveform-rendering.md) describes ownership and invariants.
`native/deck/` separates renderer, uploads, frame stages, presentation, overlays,
audio and decoding; `WaveformFrame` carries one coherent surface snapshot.
`native/shaders/` separates the embedded program by responsibility. Eager legacy/
3BAND mode specialization shares generic palette/coverage math; BLUE/RGB retain
the generic pipeline. Public ABI 9 and accepted paused appearance remain intact.
[PLAYER](PLAYER.md) and [controls/write boundaries](control-write-reliability.md)
record the behavior that the investigation must preserve.

## Visual testing preference

Use the familiar interactive test player with visible Play/Pause, seeking,
BLUE/RGB and all zoom controls. Start paused and let Sonny operate it; live
judgment controls acceptance. Keep independent 3BAND behavior and complete first
frames, coordinated audio/waveforms, source ownership and durable saves intact.
