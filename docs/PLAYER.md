# Player and prep

Current SoundBox behavior and implementation boundaries. Playback is separate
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
available. The beat/bar jump menu includes 32 BARS (128 beats) and matches its button width.
The layout selector shows Single, Dual, Simple and Browser in full; only Single
is currently enabled. `desktop.native_deck` adapts the native C ABI. One CoreAudio/Metal
deck owns playback and the scrolling waveform; there is no alternate playback
engine with different timing or visuals.

- `native/SoundboxDeck.h` defines ABI 9; `SoundboxDeck.mm` owns lifecycle/ABI
  forwarding. [Deck internals](../native/deck/README.md) separate transport, audio,
  decoding, uploads, overlays, frame preparation and presentation.
  `WaveformShader.h` embeds the [production shader](../native/shaders/README.md).
- Decoder preparation overlaps waveform preparation. Complete selected overview
  and detail surfaces gate audible Play/autoplay and `track_ready`.
- Every required native detail/palette upload must acknowledge acceptance; a
  changed buffer shape or accepted overview cannot substitute for that receipt.
- Same-source refreshes coalesce behind the current uploader's actual joined
  retirement. Preparation tickets reject obsolete callbacks, including callbacks
  superseded synchronously by a diagnostic signal. Resident complete surfaces
  and transport remain available; a new track generation starts independently.
- Paused display requests remain owed until an actual positive presentation for
  their generation and request epoch. A submitted or GPU-completed drawable is
  insufficient. Dropped or unavailable frames retry with bounded backoff; a new
  user request wakes immediately, and an acknowledged static surface sleeps.
- Prepared cue/grid metadata can position the paused deck before that surface
  arrives. A partial first paint does not satisfy readiness.
- Retain newer Play/Pause, Stop, seek and held/released cue intentions through
  readiness waits. Failures stay attached to their current source/load owner.
- A waveform failure reports the playback error. Explicit Play retries the
  selected preparation without discarding a valid resident cache.
- Local fast loads and cloud/unpinned acquisition waits are distinct. Do not
  trade complete first frames or native save correctness for earlier partial UI.
- The decode-thread cloud readiness probe opens without waiting for a pipe peer
  and rejects nonregular descriptors before reading. Regular-file aliases and
  empty files retain their availability semantics. This one-byte probe preserves
  provider error/retry behavior; it is neither audio validation nor identity proof.

## Load and navigation ownership

`playback_navigation` supplies exact source/song pins and occurrence cursors.
`browser_playback` owns per-call occurrence/selection/autoplay policy over captured
rows and scalars. Navigation arrows validate their one bound song and scan visible
occurrence tokens; they do not pin every visible audio path. Deliberate loads keep
the complete supplying order. Every complete prepared browser reserves a gesture
immediately and freezes its supplying order on a joined worker, including small
libraries. Selected media availability is checked on that worker; guarded
submission still validates the current song and source. Highlighting the loaded
occurrence uses prepared positions or selected-song scalar checks without another
full order capture. Pin snapshots are disposable inputs, never source authority.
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
  previewing and latched playback. A seek, beat jump or waveform drag ends an
  unlatched audition at the new paused position. Ordinary or latched playback
  resumes there. Releasing an outgoing cue during a track-change fade cannot
  cancel the new load.
- Held cue state lights the CUE ring; ordinary playback lights PLAY. Unlatched
  audition does not masquerade as ordinary transport playback.
- Previous/next follows the supplying view's order and preserves paused/playing
  intention. Grid-aware jumps retain the within-beat offset and variable-tempo
  intervals, clamp only at available audio boundaries, and never alter saved rows.
- Jump sizes are 4/8/16 beats and 4/8/16/32 bars. Held controls repeat with their captured
  direction until release, focus loss or track change. Releasing outside the
  button stops repeats even if Qt never delivered an intervening mouse move.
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
ownership independently of later modifier/page changes. A source change
retires the previous track’s jump and grid repeats and cue releases.
New raw and quantized cues stop at the last whole millisecond of decoded audio.
Existing native cues and loop ends may already use the rounded display duration
and survive unrelated edits.

- Defaults include Space for Play/Pause, C for Session CUE, 1–8 for active-page
  slots, Command-1–8 for deletion, 9/0 for Hot/Memory pages and `=`/`-` for zoom.
- A populated slot uses its cue behavior. An empty slot captures a create intent
  at the native playhead; creation does not audition and its release stays inert.
- Text editors retain normal text entry and selection. Browser shortcuts cannot
  consume their edits; a new default cannot displace an explicit conflicting map.
- Configured player shortcuts remain active on all Settings tabs outside focused
  text editors, modal dialogs and shortcut recording. Keyboard search is click to
  focus. Unassigned Up/Down follow the visible track browser from surrounding
  controls; Settings never navigates a hidden browser.
- Cocoa press-and-hold is disabled for this bundle before Qt import. Browser
  views do not invoke the accent-character input client during a held C gate.
  Other applications keep their own input preferences.
- Keymap replacement/recording hands off held releases before changing routing.
  Focus loss, source change, shutdown and successful remapping retire holds.
- Application deactivation releases pointer-held Session/Hot/Memory Cue controls
  and jump repeats as well as keyboard holds. The captured control's own release
  returns an unlatched preview; ordinary and Play-latched transport keep playing.
  Later mouse releases cannot undo a newer Play command.
- Only the accepted left-button waveform gesture controls scrubbing/zoom. A
  secondary press/release must not commit or cancel its pending seek.
  When zoom changes during a detail drag, the last pointer position and held
  timestamp become the new origin. The overview remains absolute. App
  deactivation finishes an active grab at the last preview exactly once.
  A superseding transport command cancels the old grab and owns playback.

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
- Beat-grid stems use white cores with a thin near-black rim at close zoom.
  Lighter gray (#7D8494) triangles identify ordinary beats; red triangles
  identify downbeats. The six widest stops (24–128 points/second) show only
  slim top/bottom ticks, white for ordinary beats and red for downbeats.
  Over 24–128, a smooth focus grows ordinary ticks from 0.9×3 to 1.15×6
  points and downbeat ticks from 1.1×4 to 1.4×7, extending inward from fixed
  edges. At 184 and inward, white full strokes and colored triangles return. Triangles grow
  with guide width up to eight points wide and five points deep, extending
  inward from fixed top/bottom bases. Ordinary core width eases from 0.9 to 1.8
  points over 64–384; downbeat cores grow from 1.1 to 2 points over 128–256.
  Close rims reach 0.5 points per side over 128–256. Analytic core/rim coverage
  preserves fractional centers in one native pass. The Qt fallback shares the
  tick threshold, white cores, marker identities and thin rim policy.
- Main Hot Cue stems grow from 1.1 to two points over 128–256. Coincident
  interior guides yield before blending, while wide ticks remain visible.
  Bottom beat triangles/ticks mask only their actual footprint over a complete
  cue stem, so it joins the tip without a clearance gap and remains visible
  beside the shape. Bottom triangles and cue masking share the same continuous
  coverage and projected center, including fractional edge pixels. Only cue
  fragments in the small bottom strip query nearby
  beats in the captured immutable grid; its private twelve-vertex packet stride
  is checked during preparation. No copied grid, extra draw or full-grid frame
  scan is added. Cue/index buffers publish and reset together; distinct nearby
  guides retain their identities. Flags, letters, mini cues and Memory/Session
  precedence retain their existing presentation; no cue gets the grid tick mask.
- Quantize is SoundBox-local, initially off and persisted with settings. It snaps
  new cue/session-anchor captures to the nearest valid current beat, choosing the
  earlier beat on a tie. No usable grid means the original exact position.
- Toggling Quantize alone moves nothing. Recall preserves the saved cue position;
  grid editing is not quantized. No snapping gesture performs source I/O.
- Five grid controls set bar start, shift left/right, double and halve. Shift
  amounts follow zoom and are captured as exact integer deltas before queueing.
  Keyboard nudges step on press. Mouse clicks step on release, with held
  repeats starting after 300 ms and repeating at 80 ms intervals. Keyboard
  holds use the same intervals and ignore system auto-repeat. Moving out
  and back within the same load follows native button behavior. Deck
  replacement, deactivation and popups retire the old input.
  Nudging a regular constant-tempo grid continues its count back to 0:00.
  Earlier beats can reappear as 2–3–4–1, 3–4–1 or 4–1 without resetting beat 1.
  Only Set bar start relabels the bar during placement. Variable-tempo grids
  retain their existing rows without extrapolation.
  BPM entry uses the dedicated manual-BPM path and its separate capability.
- If halving or an existing late anchor leaves Double outside the qualified
  native short-lead transform, the gesture becomes an actual manual-BPM intention
  at twice the current tempo. That path preserves the current first timestamp
  and bar phase, requires the existing manual-BPM capability, and retains its
  own native bookkeeping/CAS/journal/readback/ACK. Ordinary qualified doubling
  keeps its existing leading half-beat behavior. Large queued grids resolve the
  gesture against their actual prepared predecessor on a worker.
- Loaded RAM grid previews update both waveform scales, BPM, jump and Quantize
  targets immediately. Their checked native base still must match before SQL.
  A refused gesture leaves the prior state intact. Background admission failure
  reports attention and retains the exact intention for retry; its preview is
  never a durable or native acknowledgement.
- Native grid terminal rows may extend beyond audio after a nudge. Preserve the
  writer's exact arithmetic. [Tempo edits](rekordbox-prep.md#beatgrid-and-manual-bpm)
  use frame duration before display rounding. Cue capture stays within actual audio.
- Analysis Lock, native UUID/path, supported grid shape and endpoint/rounding
  guards remain independent of a visible grid or an enabled-looking button.

## Durable prep and native persistence

`prep_controller`, `prep_state` and the engine prep records retain accepted cue/grid
intentions through selection changes and background work. `grid_controller` binds
the dedicated grid/BPM actions. These controllers never grant arbitrary source SQL.

- Mixed cue/grid/tempo gestures use their captured song and value in input order;
  they update pending presentation without synchronously draining a writer. Local
  drafts and their queue persist together. Pending RAM is not a durability ACK.
- A gesture arriving across a save inherits the pending selection's verified
  acknowledgement chain and latest component base. Retiring the last earlier
  native operation does not reset that chain or restore an old grid/cue preview.
- If an ordinary cue or grid save replaces the queue while another track's
  long-grid gesture waits, the waiting gesture can follow that publication only
  from its exact prior queue and revision. Its source, repository, job identity
  and complete job contents must still match. A changed target remains fenced.
- Long-grid previews can reuse the selected immutable job. Canonical admission
  still checks the complete queue and exact numeric beat data.
- During deferred grid preparation, the desktop temporarily spaces out full
  Python heap scans. Only the default thresholds (2000, 10, 10) change to
  (2000, 10, 100). Collection stays enabled. The lane restores its change
  after one second of inactivity or on shutdown, preserving other settings.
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
- Explicit Quit also parks unstarted native My Tag assignments. Healthy RAM
  clicks first become durable; active writes and their ACKs finish. An ordered
  worker checkpoint must freshly prove the exact retained queue before closing.
  A new tag or prep gesture cancels this tag Quit. Unsaved RAM/storage failures
  remain attention; this path never discards their accepted values.
- Explicit Quit stops starting native prep transactions and finishes active
  workers and acknowledgements. A storage refusal gets one automatic retry
  only after the previous saved queue and its owner verify. If edits remain
  unsaved, Cancel Quit keeps them in memory. Retry requires a safe queue.
  Only Quit Without Saving abandons unsaved edits. The last durable grid,
  intentions and source recovery records stay intact for normal restart. A prep
  error or pending native queue alone cannot hold Quit open. Another gesture
  cancels that pending prep Quit and resumes ordinary admission.
  A deferred full curation checkpoint keeps the exact canonical prep leaf or its
  absence on the worker under its original save revision; a failed GUI ACK cannot
  replace a completed durable grid with the older screen state.

## Waveform surfaces and rendering

The deck contains an unzoomed whole-track overview, a bar/beat ruler and a scrolling
main waveform beneath a fixed playhead. Overview seek and detail drag share the
transport's source/load ownership; the overview never inherits detail zoom.
The [rendering map](waveform-rendering.md) traces ownership, the final presentation
pose, colour reconstruction and the limits of motion diagnostics.

- Persistent scales are 24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152 and
  1500 points/second. The native applied scale is authoritative for paint and seek.
- Moving BLUE/RGB share one whole-backing-pixel pose at every zoom. The waveform,
  cues, beat guides and ruler use that same pose; the audio clock, seeks and cached
  song lattice remain exact. A pause keeps that moving pose at the held sample
  while mode, zoom and display scale match. Manual previews, ordinary paused
  seeks and 3BAND retain their existing phase.
  `waveformPresentationPose` chooses the displayed frame and attribute coordinate
  together, avoiding independent half-pixel rounding decisions.
- Play, resume and playing seeks wait for the first audio timestamp belonging
  to the current playback command before submitting moving frames. Audio
  starts immediately. A pause captures the last scheduled pose under the same
  lock that admits moving frames. A hold after a seek ignores both scheduled
  and presented frames from earlier seeks or source loads, including a retry
  of the same track. Manual preview retains its own clock.
- Below 128 points/second, red-dominant RGB foreground uses the occupied
  area at 128 points/second as a reference for the same source interval.
  Linear RGB scaling preserves hue. Mixed reds receive a smaller correction.
  At 128 points/second and above the correction is off. BLUE and 3BAND
  bypass it at every zoom.
- The RGB main lane smooths colour only where every pixel in the horizontal
  filter is fully covered. Peaks and gaps retain BLUE’s edge sharpness. At
  92 and 128 points/second, the filter blends from three to seven pixels
  as red becomes more dominant in the surrounding pixels. It uses five pixels
  at 576, seven at 864, 1152 and 1500, and three elsewhere. Play and pause
  follow the same rule. Each frame uses only its own pixels.
- The RGB overview derives its own source/width/scale gains independently of
  main zoom. Immutable gains publish on the tracked render queue with their
  captured source; failed work cannot satisfy readiness. Its existing zero-height
  authored-preview fallback retains its original colours.
- BLUE shares RGB's geometric footprint and motion while retaining its own palette.
  Both modes use [audio detail](waveform-rendering.md#geometry-colour-and-output)
  to time sharp colour changes independently of the beatgrid. If all PWV4
  columns lack BLUE colour data, the overview falls back to PWV3 levels.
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
- BLUE/RGB use one piecewise-linear curve through the finest signed packet
  cells at every zoom. A physical pixel's source footprint expands the queried
  interval by its excess over one finest cell; interpolated endpoints and all
  interior knots determine exact signed extrema. The nested window changes
  continuously with zoom. Finest knot timestamps and original palette fields
  remain fixed. The [RGB horizontal filter](waveform-rendering.md#geometry-colour-and-output)
  runs inside fully covered regions after this geometry step.
- Their vertical padding is always two points, so zoom changes time/detail rather
  than vertical gain. Quiet and one-sided intervals keep their signed geometry;
  genuine close carrier gaps remain visible. 3BAND and overview retain their own
  existing geometry, headroom and palette behavior.
- A dyadic index over 32-cell finest blocks bounds range queries to edge cells
  plus logarithmic interior reads. It is appended to the existing shared Metal
  detail allocation during selected-track upload; source mip rows remain exact.
  Buffer and index descriptors publish/reset together under the existing owner,
  with generation cancellation and representable-rate/count guards. This changes
  neither the cache format nor public deck ABI, and adds no audio-callback work.
- Paused/static rendering draws a dirty frame then pauses the display link.
  Moving/interactive rendering uses the display's negotiated cadence; it does not
  force a high refresh rate onto a slower display. Legacy and independent 3BAND
  fragments specialize both mode selectors eagerly. RGB specializes only the
  inactive 3BAND selector. BLUE keeps the generic pipeline. All modes retain
  the same palette/coverage math and latency-one policy.
- Resize commits the actual AppKit point size and Retina drawable synchronously.
  Final geometry must not appear stretched from an earlier frame.
  RGB attributes also refresh at every zoom when main height changes: their
  occupancy calculation depends on height even above the wide red calibration.
- Divider, playhead, ruler-label and zoom-button vertices are copied together
  into an immutable Metal buffer for each frame. The command buffer retains
  this geometry through GPU completion. Allocation precedes frame-trace
  reservation and encoding; failure leaves the complete frame owed without
  presenting a partial scene. Waveform attribute preparation also precedes
  publishing the scheduled position and reserving a trace slot. A superseded
  frame discards its unsubmitted attribute cache writes. These packets exceed Metal's 4 KB inline limit.

## Native audio boundary

Playback requires a working output unit. A failed callback installation,
initialization or start releases the unit and reports an output error.
Pressing Play retries even when the source rate stays the same. During a
default-device change the deck withholds playback until output is ready.

AVAudioFile decodes on a background thread into a lock-free stereo-float ring.
The Audio Unit render callback owns sample time and gain-envelope progress.
Silent seek/refill output completes a cue-release fade to zero; a pending fade-in
waits for actual PCM. This keeps the captured cue return from waiting on decoder
refill while retaining coordinated audio and waveform ownership. It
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
The [missing recording dialog](rekordbox-prep.md#missing-recordings) uses that
review transport with a temporary source ID and disposable waveform analysis.
Its scrubber samples the selected deck overview. A change of row follows active
playback, and closing pauses only a preview the dialog still owns.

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
- Automatic detection preserves native/manual grids and cues. Explicit Analyze
  Track refreshes the selected BPM/Key components without rebuilding waveform
  payloads or adding cues. BPM uses the existing constant-grid tempo transform,
  preserving its starting beat and bar phase. Native results use the established
  manual-BPM and exact-catalog Key writers with their normal permissions, source
  guards, journal, readback and durable ACK. Partial/inconclusive components and
  newer manual edits survive; late results remain bound to their captured audio.
  Interrupted explicit detection requires a fresh request after restart; already
  staged source saves retain their existing recovery. Separate waveform
  preparation and initial native analysis retain their roles.
- A fresh explicit request can supersede an automatic or earlier captured job.
  Only successful durable admission prunes its old queue IDs and cancels an
  obsolete detector; owned workers still join normally. Failed replacement
  admission preserves the original worker, queue and saved intention. Explicit
  retry refreshes the selected components again; legacy automatic phase-resume
  behavior remains separate.
- Supported initial WAV and CBR native publication is a separate transaction after
  durable local results. Detection or registration alone is not native persistence.
- Do not wipe warm records or recook a library to simplify cleanup, mode switching,
  cue saving or a failed selected load.

The [desktop](../desktop/README.md), [engine](../soundbox/README.md) and
[native](../native/README.md) guides identify implementation entry points and checks.
