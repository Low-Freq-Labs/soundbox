# Scrolling waveform implementation

The scrolling RGB lane smooths interior colour while preserving the same
edge coverage as BLUE. [Filter weights](#geometry-colour-and-output) vary by zoom and stay
the same during playback and pause. Reds can still look brighter when paused.
A skipped refresh can make scrolling hitch even when the colors are stable.
See [presentation cadence](player-performance.md#presentation-cadence) for
the separate timing check.

## Ownership and data flow

| Entry point | Responsibility |
| --- | --- |
| `desktop/player.py` | Transport intentions, readiness and selected-track ownership; native position observations update controls |
| `desktop/waveform_preparation.py` | Joined selected-track cache preparation and complete, generation-bound uploads |
| `desktop/native_deck.py` | C ABI adapter, grouped surface upload, source/mode/zoom commands and diagnostics |
| `desktop/waveform_view.py` | Pointer interaction and Qt fallback; native mode suppresses Qt waveform repainting |
| `native/deck/Audio.mm` | Audio-owned clock and presentation-time prediction, independent of Python polling |
| `native/deck/Renderer.mm` + `WaveformFrame.mm` | Captured surface ownership, presentation pose, attribute cache, overview gains, overlays and command submission |
| `native/WaveformShader.h` + `native/shaders/` | Embedded source reconstruction, signed interval geometry, palettes, pixel-area integration and final encoded colour |

`SoundboxDeck.mm` retains lifecycle and the C ABI. The private `Deck.h` remains
the shared lifecycle/thread owner; helpers are private and compiled by domain.
`draw()` admits a frame, captures complete surfaces, prepares overlays and overview
gains, reserves bounded diagnostics, prepares attributes, encodes and submits.
`WaveformFrame` retains matching buffers, revision, counts, mode and pose after
`renderMutex_` is released. Grouped uploads are checked again inside capture.
`Diagnostics.mm` keeps trace file output outside the frame path; completion and
presentation callbacks retain shared state without a deck reference. See the
[deck guide](../native/deck/README.md) and [shader guide](../native/shaders/README.md).

There is one production CoreAudio/Metal deck. The Qt fallback is not another
waveform painted over the native child. An inactive Python visual-position update
does not supply the playing clock. Active drag preview deliberately takes visual
ownership until the accepted seek/transport handoff.

Legacy (with/without band data) and independent 3BAND draws use eager function-
constant specializations of the same fragment. RGB specializes the inactive
3BAND selector alone to preserve pixel rounding. BLUE uses the generic
pipeline. This removes unrelated branches without changing palette,
coverage, source clocks, attachment semantics or latency-one presentation.
Headless checks compare all output bytes against the generic path at every zoom,
1×/2×, three phases and with/without audio detail, including varying band layers.

## Three coordinates with separate purposes

`predictedFrame()` supplies the exact fractional source position for a target
presentation time. The trace records that observation rounded to the nearest
source frame. Rounding the display position does not seek or alter the clock.

`waveformPresentationPose()` chooses the displayed frame and global attribute
coordinate together. Playing RGB/BLUE round once to a whole backing pixel at all
thirteen zooms. That result drives waveform translation, guide/cue uniforms and
the ruler. Pausing commits the exact scheduled audio sample and retains its
displayed pose through the synchronous pause callback and seek. Reuse requires
the same seek, frame, mode, zoom and drawable scale. A manual preview, a new
source or a subsequent ordinary seek clears the hold. Other paused or preview
RGB/BLUE positions use physical-pixel
steps at 64/128/184, logical-point steps at 576/864, continuous phase at the other
stops. 3BAND retains continuous motion. Stopping requests a complete paused frame.

CoreAudio publishes the playback command with the first nonempty buffer's
timestamp. On play, resume or a playing seek, the display link stays awake
until that command owns the clock. The last image may hold briefly, then the
first new pose uses the audio prediction for its target presentation time.
Audio never waits for the display. A drawable already committed to Metal
can still appear after a command. The display refresh interval and pixel
rounding limit visible alignment. Manual preview overrides playback.
A pause hold and the reservation of the next displayed pose share a lock,
so an intervening hold rejects a moving frame still being prepared.

The attribute cache follows the exact position, independently of that display
choice. It stores four attributes per physical pixel, with a 4096-pixel margin;
canonical 128-attribute clock blocks make overlapping rebuilds reproducible.
Its key includes source revision, zoom, backing scale and main height at every
RGB zoom: occupancy and wide red calibration depend on height. BLUE and 3BAND
bypass those RGB calculations. The cache contains bounds, colour weights and palette
attributes, not an already antialiased RGBA image.

The earlier draw path separately rounded the guide clock and then overwrote the
waveform's intermediate offset. At half-pixel ties, different multiplication
orders could select adjacent pixels. The shared pose removes that disagreement.
The numerical regression reproduces it at 1.5×/3× and retains the tested 1×/2×
results.

## Geometry, colour and output

BLUE/RGB share the finest signed min/max curve. Each attribute queries the
physical pixel's source footprint using interpolated endpoints, interior knots
and the upload-owned range index. Authored colour comes from the resident mode
packets; BLUE maps the common colour field through its independent native palette.
Linear interval edges that stay entirely outside a pixel contribute nothing.
For a fully covered RGB segment the exact colour integral uses the mean of
its two endpoint colours. Partial coverage and BLUE radial colour still use
the piecewise integrator.
3BAND keeps separate PWV7 contours and bypasses the RGB audio geometry.
Each pairwise crossing splits the pixel into spans with a fixed layer order.
Within a span the centered contours are nested, so each intersection uses
the smallest participating area. Only then are the spans combined.

The BLUE overview uses the native PWV4 palette when available. SoundBox's
analyzer writes zeros in bytes two and three of every six-byte PWV4 column.
When both fields are empty throughout, the upload clears the optional palette
and the overview uses its resident PWV3 blue levels. The first frame retains
the same contour without rewriting analysis or the waveform cache.

For the main RGB and BLUE lanes with 150 Hz colour and 1 kHz signed detail, a sharp
colour change can precede the audible attack. `rgb_attack_local` in
`native/shaders/Palette.h` checks adjacent colour rows for a sustained change.
It searches the next 11 ms for a rise in waveform width that lasts at least
5 ms. When both compact heights are near zero, it checks absolute peaks
against the quiet lead-in instead. A slow oscillation can have a high peak
and little width in a single millisecond. Both rows must have colour.
When the strongest qualifying rise comes later, the lookup holds the
earlier colour and crosses the existing palette over 2 ms around the rise.
A pronounced rise at the colour row boundary can also trigger a hold.
If the main search misses, four strong widths and one smaller rise can
qualify within 8 ms. Softer attacks within 7 ms require five sustained widths
and a low preceding absolute peak to exclude rolling bass. These additional
cases cross the palette over 1 ms along the interpolated leading edge.
This estimate uses the stored audio ranges independently of beats, cues and
BPM. No grid or cache write is involved. Without matching evidence, the usual
colour interpolation applies. The overview and 3BAND keep their timing.

The shader stores premultiplied encoded colour with its original colour weight.
The fragment interpolates those attributes, recovers conditional colour using
that weight, and integrates every attribute knot inside the physical pixel.
It does not reconstruct colour weight from changing signed bounds. A faint-only
coverage shoulder applies below 18% coverage. Neither the cache nor the fragment
averages earlier frames.

RGB below 128 points/second has the accepted red-family source-area calibration;
the overview has independently cached gains. Main 128–1500, BLUE and 3BAND bypass
that correction. Zoom changes the source footprint and some reconstruction rules,
so differences between zooms must be distinguished from changes while translating
one fixed zoom. No exposure adaptation or moving-only palette change appears in
this path.

The main fragment combines encoded background and premultiplied foreground once,
then decodes the result for the BGRA8 sRGB-transfer attachment. Main-pipeline blending
is disabled. The final drawable is opaque.

For RGB, the deck reuses a drawable-sized private texture and fully renders it
each frame. In the main lane, its alpha channel marks fully covered pixels.
Clear and partially covered pixels carry zero. If any pixel in the horizontal
filter is unmarked, the centre colour passes through unchanged. This preserves
thin peaks, antialiased edges and gaps. Fully covered neighbourhoods average
display codes before overlays using the same weights in playback and preview.

| Points/second | Weights from left to right | Divisor |
| --- | --- | --- |
| 92 (red regions), 864, 1152, 1500 | 1, 6, 15, 20, 15, 6, 1 | 64 |
| 128 (red regions) | 1, 2, 2, 2, 2, 2, 1 | 12 |
| 576 | 1, 4, 6, 4, 1 | 16 |
| Other zooms and non-red regions at 92 and 128 | 1, 2, 1 | 4 |

At 92 and 128, the seven-tap result determines how much smoothing to apply.
Measure `R - max(G, B)` in its normalized display codes. Values at or below
0.025 use the three-tap result. Values at or above 0.19 use the seven-tap
result. Between them, `smoothstep` blends the two. This keeps fine detail
outside the red stripes that shimmer during motion.

The horizontal taps clamp at the edges. Overview and diagnostic marker rows
pass through unchanged. Guides/cues use their separate
blending pass on the same opaque Metal layer. The layer declares Display P3
primaries; the attachment's transfer function does not declare its primaries.
Changing these choices changes the accepted paused appearance.

## What the checks establish

`test_waveform_motion_phase.py` compiles the production pose and compares moving
and paused results across modes, zooms, 1×/1.5×/2×/3× scales, three sample rates,
six time origins through six hours and 65 phases. It also checks the draw path
consumes that pose and detects removal of its moving policy. Separate offset
checks cover paused behaviour.

`test_native_deck.py` additionally captures actual playing RGB/BLUE drawables at
every zoom, checks whole-pixel offsets and unchanged broad-body RGB across six
or more positively presented frames per case. Every submitted frame's pose and
colour are checked, including dropped drawables; a zero presentation timestamp
cannot qualify the required visible motion. Palette replacement checks first
observe a unique post-upload source pose, fencing an older draw's source snapshot
before capturing its colour. These are muted, generated regression
fixtures, not a demonstration that the real-music pumping is fixed. Existing
native checks separately cover fractional preview, retile, palette switching,
complete first frames, stopped-frame presentation, resize and cadence.
The RGB resize regression warms attributes at 166 points, resizes to 205, and
compares actual presented main colours against an identical source uploaded fresh
at 205. All eight 128–1500 zooms must agree exactly; shape-only resize checks cannot
catch a stale colour field.

`test_waveform_gpu_math.py` and `test_waveform_mode_geometry.py` check actual Metal
colour/coverage against independent numerical references and preserve each mode's
geometry. Across all zooms at 1× and 2×, the RGB check distinguishes
preserved edges from horizontally averaged edges and checks interior weights.
At 92 and 128, alternating red and blue stripes exercise the blend at
1× and 2×. The expected pixels distinguish the blend from either fixed filter.
`test_waveform_overlay_upload.py` covers immutable oversized overlays
and allocation-failure repaint debt.

In a frame trace, `source_frame` is the predicted or preview position rounded
to an integer audio frame. `attribute_offset` is the displayed offset relative
to the current tile. Compare moving images using the displayed pose and
overlapping source regions. Merely
interpolating screenshots by an assumed continuous audio displacement can add
colour differences to a whole-pixel sequence. Preview sweeps alone do not test
the playing branch. GPU pixels, positive presentation and window capture each
bound a different stage; none directly measures physical emission or eye-tracked
colour appearance.

See [player contracts](PLAYER.md) and the installed [baseline](HANDOFF.md).
