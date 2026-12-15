# Testing qualified before color pumping

Sonny requested a testing-system rebuild before the color pumping investigation:
trustworthy regression/release coverage with wasted work removed, without a
numerical runtime target. [Release checks](test-release-gate.md) describe the
shared local/CI gate, exact evidence and real-media/fault-detection boundaries.
Installed build 216 passes all 8,127 cases with zero skips or uncaught exceptions,
plus seven deliberate-fault checks. The final gate measured 17m01s including a five-minute rebuild of deleted Rust
compiler caches; this is a measured result, not a time target. Current evidence is `build/check/release.json`.
Unchanged inputs verify in about half a second; prose-only updates get fresh
layout/link validation while retaining the unchanged software's test evidence.
The source also refuses delayed waveform preparation after window shutdown;
its regression delivers the captured callback after C++ window deletion.
Fresh build 216 is installed and verified running with the existing curated
state preserved. All issues found during testing and independent review are
resolved; retained regression tests are current coverage, not unfinished work.
[HANDOFF](HANDOFF.md) records its actual runtime handoff. No color remedy is accepted.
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
