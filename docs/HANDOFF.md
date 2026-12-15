# Installed SoundBox 216

Personal build 216 is installed at `/Applications/Soundbox.app`, normally opened
and visually verified Ready. Build 191 remains the accepted ground-zero baseline.
The [testing rebuild](test-release-gate.md) is complete before the
[color pumping investigation](NEXT_SESSION.md).

## Current behavior

Delayed waveform preparation refuses shutdown before reading library state or
accessing services/widgets. Its regression delivers the retained callback after
C++ window deletion. The existing complete-readiness, controls, background-write,
source permission, durable-save and recovery behavior remains; see
[runtime contracts](runtime-contracts.md) and [controls/writes](control-write-reliability.md).

The Metal cleanup and ABI 9 remain intact. BLUE/RGB pumping is unresolved across
all zooms. This build contains no color remedy or visual acceptance of one.
The [rendering map](waveform-rendering.md) records current ownership and invariants.

## Qualification

The complete `./check.sh --render` passes 8,127 cases exactly once: 8,007
offscreen and 120 Cocoa, with zero skips, expected failures or uncaught errors.
Dependency pins, lint, layout, types, native/CDJ builds and Rust tests, protected
fixtures, rendering and exact execution inventory pass. Seven deliberate faults
are caught by behavioral assertions in disposable copies. Evidence lives in
`build/check/release.json`; unchanged software retains it through `--verify`,
with fresh layout/link checks for prose-only documentation.

The fresh personal package uses Python 3.14.10 and pinned requirements. Its signed
metadata truthfully records Git revision `3cd7fa3091af0973e7c8d20c5b0f47f0582763ca`,
Git build 197, dirty source and explicit local build 216. It was built before the
wrap-up commit; it has not been restamped. Strict signature, profile/privacy/
notices, actual packaged Python code and all file-backed native sections match
the qualified inputs. Isolated native/process/SQLCipher/AES runtime and complete
10,000-row packaged browser readiness pass. This is local package qualification,
not physical-device or perceptual color acceptance.

## Installation and runtime

Guarded replacement held the actual AppData lock, refused state recovery,
captured canonical bytes with every referenced record, permissions, preferences
and the full Finder icon/resource fork, and verified them before normal launch.
Exclusive no-replace moves retained one previous app through runtime verification.
The native process check retained all refusals, with an independently reviewed
exact-boot/process/code-identity observation for an inaccessible Apple system
process. No elevation, real-app input/termination, source replay or restoration
was used.

The launched executable/native/Python mappings match build 216. Canonical state,
referenced records, curation, permissions, logical preferences and custom icon
matched the capture at handoff. Subsequent live zoom/autoplay changes were
preserved. The normal browser showed Ready; playback behavior was qualified in
isolated tests, without automating input in the real app.

The previous app, installation capture, duplicate package, compiler/test scratch
and completed experiment outputs were retired after verified handoff. Compact
current package/install/runtime/retirement receipts remain under
`build/source-review/testing-current`. Live curation, originals, unfinished
recovery, required fixtures and current interactive player dependencies remain.
