# Player and prep

Current SoundBox 191 behavior and implementation boundaries. Playback is separate
from native source-write permission. See the [runtime contracts](runtime-contracts.md)
for source/state/device ownership and [gotchas](GOTCHAS.md) for lifecycle traps.

## Components and readiness

New SoundBox detection extends a first downbeat within 50 ms (and 15% of a
beat) to true zero when opening audio supports it. Only the first timestamp
changes; later fitted beats and BPM remain exact. An omitted opening row after
a short lead-in is recovered only with a matching attack, preserving bar phase.
The missing beat-1 recovery also remains available. Saved native/manual grids retain their existing authority;
no automatic migration or source rewrite applies this policy to earlier results.

`desktop.player.PlayerBar` owns user transport intentions, view composition and
selected-track worker lifetime. `desktop.waveform_preparation.WaveformWorker`
owns cache reads, optional analysis and generation-checked complete surface upload;
`desktop.audio_decode` supplies worker-only Qt analysis decoding. Waveform pointer
interaction and marker geometry live in `desktop.waveform_view`; Hot/Memory slot
controls live in `desktop.cue_panel`. Existing imports from `desktop.player` remain
available. `desktop.native_deck` adapts the native C ABI. One CoreAudio/Metal
deck owns playback and the scrolling waveform; there is no alternate playback
engine with different timing or visuals.

- `native/SoundboxDeck.h` defines ABI 9; `SoundboxDeck.mm` owns decode, transport,
  audio and rendering. `WaveformShader.h` supplies the production Metal source.
- Decoder preparation overlaps waveform preparation. Complete selected overview
  and detail surfaces gate audible Play/autoplay and `track_ready`.
- Prepared cue/grid metadata can position the paused deck before that surface
  arrives. A partial first paint does not satisfy readiness.
- Retain newer Play/Pause, Stop, seek and held/released cue intentions through
  readiness waits. Failures stay attached to their current source/load owner.
- A waveform failure reports the playback error. Explicit Play retries the
  selected preparation without discarding a valid resident cache.
- Local fast loads and cloud/unpinned acquisition waits are distinct. Do not
  trade complete first frames or native save correctness for earlier partial UI.

## Load and navigation ownership

`playback_navigation` supplies exact source/song pins and occurrence cursors.
`browser_playback` owns per-call occurrence/selection/autoplay policy over captured
rows and scalars. Navigation arrows validate their one bound song and scan visible
occurrence tokens; they do not pin every visible audio path. Deliberate loads keep
the complete supplying order. Captures are not retained as a source/model cache.
`playback_loading.PlaybackLoadController` stages a desktop occurrence, reserves the
PlayerBar load token, captures typed preparation inputs and commits/cancels only
its navigation sequence. Its start result carries the committed cursor (including
an accepted conversion rebind), captured selection stamp and load token. The
window retains source validation and browser/autoplay/cue GUI publication through
explicit callbacks; the controller has no window reference.
Collection, Artists and USB loads share PlayerBar's accepted load-request owner.

- Requested navigation can advance while a fade is pending; only the accepted
  load commits its supplying order/highlight. Refused loads do not replace it.
- Duplicate playlist occurrences use native membership tokens or visible duplicate
  ordinals. A matching numeric song ID is not enough to inherit a loaded context.
- Browsing, filtering or selecting after a request retains its own seat. Artists
  actions resolve the visible active browser leaf, not hidden table selection.
- A newer accepted load or Stop fences deferred source/context/error/autoplay
  publication. Reentrant callbacks cannot publish an old source's remaining state.
- Exact conversion path handoffs can retain a logical song/occurrence. Unknown
  source/native UUID/raw-path changes cannot inherit those bindings.
- USB playback validates the captured device/mount and reads exported audio and
  analysis. It never substitutes desktop audio or grants desktop prep authority.

## Transport

Requested Play/Pause is independent of an observed decoder snapshot. Pause cancels
an admitted start even if the latest snapshot still says paused. A temporary
refill/seek PAUSED snapshot does not cancel ordinary requested playback.

- Play/pause, seek and source changes use clickless gain envelopes. Cue edges use
  their own short envelope and seek once to the captured target.
- Session CUE, Memory Cue and paused Hot Cue use gated preview: press seeks and
  auditions; release pauses and returns. A Hot Cue during ordinary playback jumps
  and keeps playing after release.
- Play/Space while a cue is held latches normal playback. Release then clears the
  held cue indication without stopping the latched transport.
- Session CUE is temporary deck state. It is never written to audio, the native
  cue tables or export data. Its marker appears on both overview and detail.
- Moving a paused playhead makes the next Session CUE press relocate its anchor
  without auditioning. Following presses gate preview until another relocation.
  Memory recall moves that anchor; Hot Cue recall leaves it unchanged.
- The session state machine distinguishes unset, set, relocation-pending,
  previewing and latched playback. An old release cannot undo a newer command.
- Held cue state lights the CUE ring; ordinary playback lights PLAY. Unlatched
  audition does not masquerade as ordinary transport playback.
- Previous/next follows the supplying view's order and preserves paused/playing
  intention. Grid-aware jumps retain the within-beat offset and variable-tempo
  intervals, clamp only at available audio boundaries, and never alter saved rows.
- Jump sizes are 4/8/16 beats or bars. Held controls repeat with their captured
  direction until release, focus loss or track change.
- Autoplay up/down retains its supplying playlist snapshot. Shuffle uses a bag
  without an immediate cycle-boundary repeat. Browsing elsewhere does not retarget
  it; a deliberate load from another supplying view does.
- Only a native terminal playback edge advances autoplay, once. Pause, Stop,
  source replacement, errors and newer commands fence deferred advancement.
  Unlatched cue preview does not auto-advance.

The clock uses elapsed/total time, including hours for long tracks, and updates
when its displayed second changes. It does not create another playback clock.
Only the implemented one-player layout is active; disabled layout choices have
no transport or persistence semantics.

## Keyboard and pointer input

`desktop.keyboard` is the shared action catalog for the router and Settings.
Bindings may have multiple combinations, and held actions retain press-time
ownership independently of later modifier/page changes.

- Defaults include Space for Play/Pause, C for Session CUE, 1–8 for active-page
  slots, Command-1–8 for deletion, 9/0 for Hot/Memory pages and `=`/`-` for zoom.
- A populated slot uses its cue behavior. An empty slot captures a create intent
  at the native playhead; creation does not audition and its release stays inert.
- Text editors retain normal text entry and selection. Browser shortcuts cannot
  consume their edits; a new default cannot displace an explicit conflicting map.
- Cocoa press-and-hold is disabled for this bundle before Qt import. Browser
  views do not invoke the accent-character input client during a held C gate.
  Other applications keep their own input preferences.
- Keymap replacement/recording hands off held releases before changing routing.
  Focus loss, source change, shutdown and successful remapping retire holds.
- Only the accepted left-button waveform gesture controls scrubbing/zoom. A
  secondary press/release must not commit or cancel its pending seek.

## Cue and grid presentation

The cue panel has Hot and Memory pages, each showing eight slots. Canonical data
and exporters retain supported overflow slots, loop metadata, positions and colors.
Native Hot Cue Kind has a reserved gap; never guess unsupported encodings into a
letter. Memory ordering and equal-time identity/color information stay exact.

- Live native cue rows override stale cache/ANLZ cues. A source-matching refresh
  updates the loaded panel/markers without seeking or reloading audio.
- Marker timelines can use resident waveform duration before decoder header
  duration. A new timeline wakes paused rendering; wrong-source manifests cannot
  restore older markers or grid state.
- Quantize is SoundBox-local, initially off and persisted with settings. It snaps
  new cue/session-anchor captures to the nearest valid current beat, choosing the
  earlier beat on a tie. No usable grid means the original exact position.
- Toggling Quantize alone moves nothing. Recall preserves the saved cue position;
  grid editing is not quantized. No snapping gesture performs source I/O.
- Five grid controls set bar start, shift left/right, double and halve. Shift
  amounts follow zoom and are captured as exact integer deltas before queueing.
  BPM entry uses the dedicated manual-BPM path and its separate capability.
- Loaded RAM grid previews update both waveform scales, BPM, jump and Quantize
  targets immediately. Their checked native base still must match before SQL.
  A refused gesture leaves the prior state intact. Background admission failure
  reports attention and retains the exact intention for retry; its preview is
  never a durable or native acknowledgement.
- Native grid terminal rows may extend beyond audio after a nudge. Preserve the
  writer's exact arithmetic; cue capture itself remains within actual audio.
- Analysis Lock, native UUID/path, supported grid shape and endpoint/rounding
  guards remain independent of a visible grid or an enabled-looking button.

## Durable prep and native persistence

`prep_controller`, `prep_state` and the engine prep records retain accepted cue/grid
intentions through selection changes and background work. `grid_controller` binds
the dedicated grid/BPM actions. These controllers never grant arbitrary source SQL.

- Mixed cue/grid/tempo gestures use their captured song and value in input order;
  they update pending presentation without synchronously draining a writer. Local
  drafts and their queue persist together. Pending RAM is not a durability ACK.
- A supported native gesture requires prepared version/source readiness. Its
  canonical intention and exact request precede native publication.
- First-use permission binding occurs only for that existing durable intention;
  browsing or local detection cannot grant a Cue/Grid/analysis writer.
- Cue and Grid permissions are independent. DB-only cues can save on a registered
  bare track without requiring DAT/EXT or rewriting an unrelated private grid.
- Initial native-analysis jobs have their own prerequisites. If an admitted
  initial-analysis profile requires zero cues, that job precedes a waiting cue.
- Immediate pending markers remain usable, but only fresh native readback and
  durable canonical ACK count as source success. Older ACKs cannot erase newer
  cues, grids or manual drafts.
- Closed rekordbox/agent, exact native identities, source/profile/recovery and
  fresh row guards remain mandatory on every writer/replay.
- A failed local ACK replays the committed receipt, not the source mutation.
  Unstarted/captured intentions survive normal restart with their own formats.
- Shutdown drains admitted work while Qt callbacks remain alive. No timeout or
  source switch can authorize destruction of an owned writer.

## Waveform surfaces and rendering

The deck contains an unzoomed whole-track overview, a bar/beat ruler and a scrolling
main waveform beneath a fixed playhead. Overview seek and detail drag share the
transport's source/load ownership; the overview never inherits detail zoom.

- Persistent scales are 24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152 and
  1500 points/second. The native applied scale is authoritative for paint and seek.
- BLUE shares RGB's geometric footprint and motion while retaining its own palette.
  3BAND uses its own PWV7 contours/detail and main-lane gain 1.35. Do not replace
  one mode's shapes with another mode's colors.
- Optional PWV4/PWV6 preview packets are selected-track worker inputs. The 3BAND
  mini uses its distinct static encoded stack; preview math must not alter main
  geometry, audio timing, source packets or DSP.
- Blend encoded colors/coverage and resolve the final attachment according to the
  production shader. Independent-channel peak or coverage shortcuts can brighten
  edges and alter overlap colors even when the outline looks similar.
- Signed extrema, source lattice, interpolation weights, fine occupancy and LOD
  preserve detail through motion/zoom. Do not replace signed data with magnitudes
  or recover colors from a varying geometric-bound denominator.
- Paused/static rendering draws a dirty frame then pauses the display link.
  Moving/interactive rendering uses the display's negotiated cadence; it does not
  force a high refresh rate onto a slower display.
- Resize commits the actual AppKit point size and Retina drawable synchronously.
  Final geometry must not appear stretched from an earlier frame.

## Native audio boundary

AVAudioFile decodes on a background thread into a lock-free stereo-float ring.
The Audio Unit render callback owns sample time and gain-envelope progress. It
never decodes, reads files, allocates, enters Python or takes a blocking mutex.

Native commands and terminal/start transitions use epochs. Startup normally needs
4096 decoded frames; clean EOF can admit a shorter tail, including a zero-frame
terminal callback. Decoder errors cannot grant readiness. Header publication
preserves a seek admitted while opening. Positive sub-millisecond audio remains
playable even when the public integer duration must expose a minimum millisecond.

Visual prediction retains fractional samples and uses CoreAudio presentation
clocks without jumping at buffer boundaries. Python snapshots are authoritative
state observations, not a second audio clock or waveform renderer.

A native initialization failure disables playback and reports the failure while
library management stays usable. Qt Multimedia may decode analysis input; it is
not a playback fallback. Artwork-review audition uses the same deck and cancels
its own pending commands on row/close changes without acquiring autoplay context.

## Analysis and cache ownership

`track_analysis` owns canonical SBA5 records. `libcache.json` and browser rows are
derived presentation snapshots. `settings.analysis_results` and prep drafts are
logical user state, not disposable waveform records.

- Current signed-mip and compact imported V5 records retain their own rendering
  representations. Runtime does not convert an older container as a fallback.
- Each record binds source identity/provenance and checksummed sections. Selected
  loads validate required sections; full audits additionally verify the payload.
- Reuse a complete healthy record without decoding. File-provider identity drift
  can reuse content only through the existing bounded fingerprint/identity proof.
- Background scans defer dataless sources rather than hydrating them. Explicit
  playback/export/reanalysis may acquire them under its own source checks.
- Periodic rechecks stop while preparation is owned. Completion rearms the timer
  or queues a needed rescan. Never equate an inactive timer with lost work.
- Globally removed tracks are outside reachable cache preparation. In-flight
  cooks cannot republish them; playlist-only removal retains their analysis.
- Local detection preserves native/manual grids and cues. Partial/inconclusive
  components retain prior data and provenance. New results cannot overwrite a
  newer captured manual draft while their worker was running.
- Supported initial WAV and CBR native publication is a separate transaction after
  durable local results. Detection or registration alone is not native persistence.
- Do not wipe warm records or recook a library to simplify cleanup, mode switching,
  cue saving or a failed selected load.

The [desktop](../desktop/README.md), [engine](../soundbox/README.md) and
[native](../native/README.md) guides identify implementation entry points and checks.
