# Installed SoundBox 210

Build 210 is installed at `/Applications/Soundbox.app`, normally open and verified
Ready. Build 191 remains the accepted ground-zero reference; new work follows
Sonny’s explicit testing. Accepted BLUE/RGB full-zoom waveform scaling is preserved.

## Installed identity

- Personal profile; fresh local build 210, Python 3.14.10 and pinned requirements.
- Application-code fingerprint: 9a42291447d68314ab73b4c881687b9f59410790bf28d0ebf565205c284e0874.
- Executable SHA256: 0ee6ee4779bbadca4e15b9084da192c36be6b343a4fe30cdfb18572cd0a8e191.
- Signed native deck SHA256: bdb37d499c37657b51617e4312fd4de37f0865e6ac842e41ea6c2c4f7328c949.
- Signed Contents compact-manifest SHA256: 180c01a9365cebfdc398e40421059a5bd34217c542e58b3fbe7a7931a1fdc951.

Strict signing, packaged code/profile/provenance and disposable native/process/
SQLCipher/AES checks pass. All 25 file-backed native sections match the compiled
renderer and the exact signed shader literal matches source. Packaged 10,000-row
browser-helper completeness/order/sort/patch/join checks pass. No notarization is
claimed; the custom Finder icon remains outside signed Contents.

## Current player presentation

The six widest stops (24–128 points/second) show slim top/bottom ticks: white for
ordinary beats and red for downbeats. They grow smoothly over 24–128: ordinary
ticks from 0.9×3 to 1.15×6 points and downbeats from 1.1×4 to 1.4×7 points,
with fixed anchors and inward length growth. There are no triangles or interior grid
strokes at those stops. At 184 and inward, white outlined stems and colored
triangles return. Ordinary triangles use lighter #7D8494 gray, downbeats red;
both ends grow inward with guide width, reaching eight by five points at close
zoom while retaining their outer bases and song anchors.

Main Hot Cue stems retain their full height and width curve. Bottom beat
triangles/ticks cover only their actual footprint, leaving a connected cue join
without a clearance gap. Marker and cue fragments share the same continuous
coverage and projected beat center. A conservative carrier covers the bottom
triangle without changing its logical size. The renderer searches only nearby
beats in its existing immutable grid packet, with checked twelve-vertex packets
and the same captured buffer/count snapshot. No copied grid, extra draw pass,
full-grid frame scan or audio work is added.
Wide white/red ticks remain visible with cues. Exact coincident interior white
stems still yield to cues at close zoom. Flags, mini cues and Memory/Session
arrows retain their existing geometry and precedence; saved values are unchanged.

BLUE/RGB retain one finest signed curve and continuous physical time footprint
across all thirteen stops, constant two-point padding and the upload-owned range
index. Overview, 3BAND, complete-frame playback readiness, audio and durable prep
retain their contracts. [PLAYER](PLAYER.md) describes the implemented behavior;
[player measurements](player-performance.md) keep performance evidence tied to
its measured source rather than relabeling it as this visual hotfix.

## Qualification and handoff

Focused coverage comprises 55 shader methods, three corrected fallback methods
and three Qt/native cue/guide methods. All thirteen scales and four fractional
phases cover exact middle cue pixels, complete bottom marker priority, untouched
cue pixels around the shape, nearby marker intersections, full off-grid height,
grid/cue removal and protected flags/mini cues. Actual native test runs use the
unchanged standard runner against a separate source-built library; all 25
file-backed sections match that library, the standard build and signed package.
Independent shader comparison preserves waveform math and analytic core coverage.

The complete bare `./check.sh --render` passes on this application source:
all 8104 discovered tests run exactly once (7992 offscreen and 112 Cocoa), with
zero skips or expected failures. Layout, lint, type, native/CDJ builds, required
offline fixtures, offscreen render and the final inventory verifier also pass.
The frozen source/test/document inputs remained unchanged throughout the gate;
only these final handoff/session qualification notes were updated afterward.
The installed package retains its actual as-built local/uncommitted provenance.
Current beta notes record Sonny’s reported first beta version, rekordbox 6.8.6;
the existing offline compatibility matrix explicitly includes that numeric version.

Guarded replacement preserved canonical bytes, all 3317 referenced records,
permission namespaces, preferences and custom icon before normal launch.
Postlaunch repeated read-only comparisons preserve logical state, canonical
bytes, records, permissions and logical preferences. Actual runtime maps the
qualified executable/native/Python libraries and shows Ready, complete curated
counts (3281 Collection, 1574 Artists, 215 FAVORITES, 2916 ALL LOCAL) and the saved
1297×1102 client size. No restoration, application input/termination, original
audio/source database mutation or device operation occurred during handoff.

Installation uses the independently qualified session-only ordinary-user process
observer: exact boot/PID/birth/ownership and kernel-valid platform identity for
one otherwise unobservable Apple updater, preserving all other process refusals.
Its 46 negative cases and real isolated running/joined helper checks remain
pinned under `build/source-review/zoom-scale/process-review`; shipped guards and
system policy remain unchanged. No administrator dialog was used for this install.

The previous app, completed installation capture, duplicate package, build scratch
and private runtime image were retired after handoff. Current artifact receipts
are under `build/source-review/cue-bottom210`; final wrap evidence is under
`build/source-review/wrap210`. The linked waveform comparison preview and compact
measurement receipts remain; completed raw rendering diagnostics were retired
with exact ownership/epoch/hash guards. Live state, original media and required
immutable fixtures remain intact.
