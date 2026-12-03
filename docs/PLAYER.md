# SoundBox player

Player behavior below is distinct from native write acceptance. Sonny installed
rekordbox6.8.8.0308 after personal186 acceptance; prior6.8.7 cue/grid/analysis
profiles do not certify that update. Fresh exact-version/domain and native-reopen
checks remain pending in [HANDOFF](HANDOFF.md) and the [beta checklist](rc-beta-checklist.md).

Sonny's November17 requirement protects the current fast local-song load and
first complete waveform above other player work. Measure native source readiness
and full waveform visibility separately; partial first paint does not count.
Unpinned/cloud sets have a separate acquisition wait. Cue/background-save changes
must retain the accepted local load path and bounded selected-track work.

The complete selected overview/detail surface gates audible Play/autoplay and
`track_ready`. Decoder preparation overlaps waveform work; immediate grid/cue
metadata still positions the paused deck before the complete surface arrives.
Newer Play/Pause, Stop, seek and held/released cue intentions retain ownership
through that wait. A failed current waveform reports the existing playback error;
explicit Play retries that selected waveform without discarding a valid cache.

Sonny accepted the visuals on November9,2026, then reopened a targeted main-lane
comparison on November21. BLUE follows RGB's exact outline and motion; his latest
3BAND clarification preserves its own PWV7 shape/detail, thickens it and corrects
edge-color resolution without replacing those curves.
RGB remains the fixed pixel-exact reference. Each mode retains its own palette;
BLUE/RGB geometry, audio and separate source-format/device gates stay protected.

## Transport requests and browser occurrences

Requested Play/Pause ownership is separate from the decoder's observed state.
Pause cancels an accepted native start even while its snapshot still says paused;
clickless ramps and held cue behavior remain. Source-error retry can reopen only
the decoder while keeping the complete resident surface and cues. The current
seek/cue target waits for the new header and complete waveform before Play.
Newer Pause, Stop, seek, cue or source commands supersede older continuations.
Native polling fences its remaining snapshot after reentrant signals/commands,
so an old source cannot publish errors, position or state onto its replacement.

Native startup retains the ordinary4096-frame threshold while decoding can
continue. A clean decoder EOF admits a shorter tail, including an exact-EOF
zero-frame callback; a decoder error does not grant that readiness. Startup and
terminal publication share a command epoch, so old work cannot clear a newer
Play/Pause, seek or source request. Header publication preserves a seek admitted
while opening. Each accepted Play/seek rearms the Qt terminal edge even when the
next observed snapshot is already terminal. Positive sub-millisecond clips use
raw frame duration for readiness and expose at least1ms through the integer
duration interface; zero still means an unavailable timeline.

Gain commands are published separately from callback-owned envelope progress.
The callback takes one nonblocking stable command observation per block; a
coalesced hard mute followed by a ramp still starts muted. Clean EOF stops the
transport and leaves the decoder parked, while silent output callbacks finish
the active envelope and its exact completion token. No callback takes a command
mutex, reads files or allocates. These source contracts still require actual
CoreAudio/installed validation; HANDOFF records the current evidence.

`playback_navigation.py` owns source/song pins and occurrence cursors. Requested
navigation advances while a load fade is pending; only its accepted load commits
the supplying order/highlight. Cancellation retains the previous committed song.
Native membership tokens or visible duplicate ordinals distinguish repeated
songs. Filtering/selection made after a load request keeps its own seat. Accepted
conversion path changes retain these cursors through an exact old/new handoff;
unknown source/song replacements cannot inherit them. Stable SoundBox import IDs
retain their logical identity when native registration supplies new native facts.
Distinct native aliases additionally require the conversion owner's matched
source/local/native ID/UUID and original raw-path witness. Presentation compares
captured scalars without resolving paths or writing source data; occurrence and
latest-load fences remain in force.
Artists actions resolve a visible leaf in the active browser rather than hidden
ordinary-table or filtered-tree selection. Loaded Info fallback requires the
committed source/song/path, not a matching numeric ID alone.

Collection and USB loads share PlayerBar's load-request ownership. An accepted
USB gesture captures its device snapshot and token before scan/preparation;
resumption keeps both. A newer accepted load or Stop invalidates it before source,
error/status or autoplay-context publication. Refused file/device gestures do not
replace the admitted request. Only accepted source loading installs USB context.
The request carries ordinary play intent across an obsolete fade; a newer
transport command supplies the latest intent instead. Internal fade continuation
keeps the same token, and device/mount/worker ownership remains independently
required. These are in-memory presentation owners, not source-write permissions.

## Artwork decode ownership

Review and Track Info decode selected artwork off-thread through
`desktop.image_decode`. Captured bytes use a private temporary snapshot that is
removed after decoding; existing image paths go directly to Qt. The filename
reader owns a native QFile, avoiding Python device callbacks under Qt's plugin
mutex while retaining the same Qt formats, full Review pixels and Info scaling.
Cancellation and source/selection guards still precede GUI publication. Track
Info appears only after its complete selected cover is ready; an existing cover
stays visible until a replacement is complete.

## Mini cue readiness — November23

Hot/Memory markers share the pads' immediate selected-track cue publication.
Decoder duration publication requests a redraw even while paused. Before decoded
duration is available, the resident waveform count/rate supplies a display-only
mini projection; it never marks audio loaded or changes transport duration.
Grouped waveform publication still prevents partial frames. No new wait, source
read or preparation precedes audio, artwork or complete waveform readiness.
ABI9 adds a bounded opt-in full-surface trace for first-frame mini marker checks;
normal rendering and the existing main-only trace retain their behavior.

## Main-lane mode geometry — November21 requirement

BLUE and RGB use RGB's signed audio contour when present, and RGB's
resident display contour otherwise. They share its song lattice, footprint/LOD,
phase, motion and bounded faint-coverage shoulder at every zoom. Mode changes
select resident palettes without analysis, cache rewriting or new source reads.
BLUE uses the palette policy below. The latest3BAND clarification supersedes the
earlier all-mode common-contour proposal: keep its original three PWV7 layer
contours, detail reconstruction and continuous motion. Their display gain changes
from1.20 to1.35, a12.5% nudge with the existing per-band ceiling. Main edges now
resolve the exact joint area of seven palette regions in encoded space; zero-height
bands are absent. Never substitute RGB/audio geometry for those PWV7 layers.
The new3BAND mini preview is separate from this main-lane profile. Complete
grouped publication still precedes audible playback and `track_ready`.

## BLUE palette — November21 follow-up

The main lane uses four native spectral-ratio LUT families and three encoded-
color gradient layers. Its input is the accepted resident raw PWV5 RGB song-color
field, sampled at the fixed92pt/s reference on the attribute lattice without
RGB's25% occupancy correction. That field is a spectral proxy: the native physical
filter amplitudes are not available in the cache. PWV7 is not a substitute for
those filters, and this change does not claim exact native BLUE pixel parity.
Inner colors occupy an auxiliary tail of the existing attribute allocation;
gradient fractions use its spare geometry fields. This is no RGBA texture or
new DSP/cache format. RGB's output and BLUE's shared RGB contour, LOD,
motion and coverage remain protected. An unclassified audible cell uses native
base blue `(51,134,206)`; zero geometry stays empty without an opacity floor.

The mini BLUE palette optionally reads native PWV4's signed selector for eight
colors, white underlay and palette-alpha shading; its geometry stays unchanged.
The selected worker reads the bounded1200×6-byte payload before the first
complete grouped surface, in every mode. Missing/unstable data uses the existing
derived fallback. ABI9 uploads or clears that generation's palette inside the
group; no late repaint, cache write/migration, reanalysis or source write occurs.
Native palette facts and proxy-based appearance are distinct from exact pixel
acceptance; current validation and installation state belong in [HANDOFF](HANDOFF.md).

## 3BAND preview and edge resolve — November21 reference

The mini uses dedicated1200×3-byte PWV6 rows from `.2EX`, not a downsample of
150-Hz PWV7 detail. ABI9 preloads both PWV4/PWV6 previews on the selected worker
before complete grouped publication, with stable reads, cancellation and generation
guards; unavailable data retains a derived fallback without recooking/migration.
The mini's bottom-to-top opaque bands are blue `(0,85,225)` low, orange
`(255,166,0)` mid and white high; CPU paint order is white, orange, then blue.
It has no seven-color overlap palette. All1200 rows supply the global
normalizer `M=clamp(max(l+m+64*(1−cos(πh/128))),1,128)`; cumulative heights are
`1.2l`, then `+0.6m`, then `+76.8*(1−cos(πh/128))`, scaled by24/M.
The CPU prepares a1200×25 premultiplied encoded image before rendering. Native
baseline24 leaves row23 blue and row24 transparent even for a zero row: that
one-source-pixel floor is mini-only. Main zero-height bands remain absent.
Main PWV7 attributes/gain1.35/motion stay unchanged; exact joint seven-region
area replaces products of separately averaged masks and linear-light edge blends.
Native formula/palette facts do not establish whole-frame or final mini-resampling
quality parity; captures and acceptance remain separate in HANDOFF.

## Cleanup delivery — November8

At the November8 cleanup checkpoint, personal build169 was installed and accepted. Eager readiness shifts work to
startup: matched 3,740-row signed snapshot proxies measured 3.37s median versus
build167's 1.90s. These synthetic measurements do not establish fresh-source or
compositor latency; [HANDOFF](HANDOFF.md) records provenance and remaining costs.

Ordinary scientific runtime code is prepared during desktop construction;
audio decoding and selected-track analysis still start for the requested track.
Both Track Info tabs exist before the dialog appears, and its selected artwork
retains the complete-first-frame contract. Artists prepares its full collapsed
tree when library presentation materializes; first open/expand only reveals
ready rows. Per-song field/art updates reuse existing items, and refresh preserves
selection, current column, expansion and scroll. USB/iPod pages remain on demand.
Graveyard history/storage metadata starts in its existing worker when the source
materializes and native verification permits it, independently of tab visits.
Opening the tab reuses the prepared snapshot or its truthful loading/error state;
source changes discard late results. This performs no audio read or hydration.

The unavailable-player diagnostic and queued terminal-track advance are bound
to the player lifetime, so deleting it before delivery cannot emit through a
deleted Qt object. Existing transport epoch checks still reject stale advances.
Queued USB scroll restoration has the same page-lifetime boundary.
Read-only merge/relink/row-warm completions reject shutdown or state restoration.
Admitted shutdown unregisters the window's application event filter before
draining workers or retiring children. The application-owned theme controller
remains active for other windows; normal Quit first drains accepted saves.
Queued device successors also reject those states before importing a backend or
presenting a prompt; accepted durable source acknowledgements still reconcile.
Device requests waiting for discovery resume from the scan owner's existing
retirement path, including a scan whose finished signal was already emitted.
Replacement ownership, cancellation and mount/volume identity invalidate a request.
The production Metal literal now lives in `native/WaveformShader.h`, included by
`SoundboxDeck.mm`; shader bytes, eager pipeline creation and the C ABI are unchanged.
This cleanup ships in build169; [HANDOFF](HANDOFF.md) distinguishes its true signed
source base from subsequent source publication. The delivery below is historical.

The November4–5 responsiveness delivery reuses exact aligned range
levels while loading/reducing cached waveforms. Every output byte and
partial final cell stays exact; cache schema, DSP, palette, geometry, clocks,
audio transport and native rendering are unchanged. Settings is prepared during
startup at Sonny's request, and Track Info still prepares the selected full cover
before appearing. Validation and installation status are in [HANDOFF](HANDOFF.md).

At the November5 checkpoint, personal build167/runtime3fb0ff60… was installed.
That delivery preserved the player/renderer contracts below, including the earlier
idle-decoder and duplicate cue-style corrections. Its 66 Cocoa cases passed within
the dated 2,795-test release gate. Read this with `ARCHITECTURE.md` and `GOTCHAS.md` before
changing the deck; exact signed provenance and dated preservation checks remain
in [HANDOFF](HANDOFF.md).

The later November4 whole-app audit adjusts decoder waits and removes duplicate
cue-button repolish. Unloaded,
EOF and paused-full-ring decoding parks until a control generation wakes it.
Active ring pacing and cloud cancellation remain bounded by their existing waits;
the render callback, DSP, clocks, samples and waveform geometry remain unchanged.
Generated parked/replay/seek/replacement/shutdown tests and the final native gate
are recorded in HANDOFF; ten cue-style states also remain pixel-exact after
removing redundant manual repolish. This is not new hardware playback acceptance.

Initial shared analysis is installed for full BPM/Grid+Key and native waveforms
on bare stereo PCM16/24 WAV44.1/48kHz and, through its independent accepted domain,
bare unlocked MPEG-1 CBR/no-Info/Xing stereo44.1kHz MP3. Other profiles and
existing-analysis replacement remain gated; [HANDOFF](HANDOFF.md) records exact
installed proof and the published-source versus signed-build provenance.

## November2–5 behavior checkpoint

The November4 USB/theme follow-up preserves the native player, audio, waveform
and musical-data contracts below. Shared progress lettering uses the saved
accent-text color over the fill and light text over the empty region. Export
controls and the artwork-review spinner follow the current/live accent; fixed
transport/cue/waveform colors keep their semantic meaning. USB/iPod browser
containers expand/collapse without selection highlighting; only tracks select.
Generic USB browsing is an explicit read, independent of playback: connection,
idle polling, source edits, export completion and eject do not refresh catalogs.
These USB rules do not replace stock/Rockbox iPod sync behavior.

The supplied Gorilla Glue RGB screenshot at92pt/s is the fixed color reference.
Its rendered frame remains pixel-exact. Main-lane RGB evaluates that same
song-anchored color field at every zoom, including its25% reference fine-area
correction; it no longer switches between wide dimming, close occupancy dimming
and different color interpolation curves. BLUE also uses the same reference
color sampling footprint at every zoom. Three-band retains its fixed seven-color
native palette and, at this historical checkpoint, independent layer heights.
The latest November21 correction keeps3BAND's own contours with display gain1.35;
BLUE follows RGB geometry/motion. Palette transfer remains separate. All13 zooms keep
each mode's filled palette in the native drawable regression. This supersedes
the historical per-zoom color/occupancy policies described below.

Automatic BPM/key detection skips songs over900 seconds, including new imports
whose duration becomes known only from captured container headers. Existing
native/manual/saved musical data is preserved; explicit analysis remains available.
Long cached zero-anchor fallback grids no longer fabricate tempo for sets.
Interactive loading publishes the complete overview, native mode streams and
signed contour as one visible surface for every duration. Manifest/grid/cue
readiness remains immediate; a partial cache waits for repair before painting a
provisional waveform. A selected-load worker upgrading its own valid older cache
saves the replacement for the next load instead of republishing that worker's
already displayed surface. Separate preparation completions, explicit reanalysis
and native metadata refreshes retain their targeted refresh paths. Interactive reads skip
the unused spectral master; default/full cache APIs and audits retain it.
A bounded128KiB native signed-transfer lookup is bit-exact across all65536 inputs.
Grouped uploads recheck their guard under the render lock before snapshotting
buffers, so an in-flight draw cannot expose the intermediate compact silhouette. The attribute-cache revision is captured in that same locked snapshot, so newer
uploads cannot tag older buffers with their revision.
The public compact fallback still uses positive upper/lower magnitudes; only
BLUE/RGB intervals use a negative lower bound. Its earlier lower-half bug remains
covered. A valid cache remains readable when new publication is blocked, which
alone must never force an AAC/ALAC decode.

Captured import prep stays available while native analysis saves or reports a
per-song failure. Ctime-only cloud metadata drift preserves each exact cue/grid
intention immediately; the existing source worker verifies its original SHA-256
before renewing identity. Real byte changes retain intentions with an error.
Late proofs recheck the current library/track binding before presentation. No
full-file hash runs on the UI thread and no audio reload is required for ordinary
hydration. Native publication verifies every saved adaptive-grid row, tempo and
endpoint; the headline BPM does not require all beat rows to share one tempo.
An errored song keeps its intent while other imported songs continue saving.
Normal window close/Cmd+Q keeps editing and source pumps running while captured
import/analysis/source saves finish, then closes automatically. Failed durable
intentions may remain queued for next launch only after a fresh canonical
checkpoint proves they are retained. Unsaved RAM intentions or failed checkpoint
storage keep the window open with an attention message. Ordinary waveform/artwork
reads do not prevent Quit; teardown joins admitted workers.

Playlist saves do not reload audio, seek, replace a grid or reset a held cue/scrub.
Unrelated saves leave Collection rows intact. Relevant refreshes preserve current
and selected track IDs plus the top visible song, column and scroll offset.
Sidebar reconciliation retains item objects/expansion and avoids selection
signals. Artists is virtual-only and enqueues no native organization work; the
source worker runs background playlist work at low priority. Edit Tags keeps stable
geometry across save-status changes. Scroll feedback clears after120ms of
inactivity following ScrollEnd, bridging
rapid trackpad reversals; phase-less wheels use the same interval.

Graveyard auditions use the same loaded deck and playback keys (Space, held C,
existing cue triggers and zoom), with no supplying autoplay queue. Its selected
track is the Load target. Existing cues stay playable; cue creation/deletion
waits for restoration or an ordinary browser load. Auditioning does not restore
membership or persist hidden waveform records. The prep-strip i button uses the
current highlighted Graveyard row while that tab is visible, including playlist
removals; clicking the button can move focus without changing its target. Empty
or unavailable rows never fall back to a stale browser or loaded-deck song.
Other tabs retain the ordinary browser/deck information target.
Native-deleted rows can use a source-bound historical native identity for this
read-only dialog; no unrelated loaded song is substituted. Confirmed Graveyard
disposal stops a selected loaded track only after the committed receipt, and
preserves its stored musical data. Unaffected decks are not reloaded.

Graveyard's context-menu Load captures the clicked song's source and native/path
identity before the menu runs. A compatible row rebuild or changed selection
does not retarget it; a replaced source/song refuses before loading. The retained
action never owns a tree item that a normal refresh may delete. Direct row Load
keeps the same audition and transport behavior.
All Graveyard menu actions also retain opening source/history/repository/restore
ownership. A newer source publication or source round trip requires reopening,
as do maintenance/shutdown and repository replacement. Ordinary saves and row
rebuilds keep the menu valid. Restore/Delete use the current same-source selection
when activated; Load keeps the originally clicked song.

## October31 taller-player layout and saved-accent icon

Sonny confirmed the RGB motion fix and requested a taller rekordbox-like player.
The approved source prefers a200pt waveform view, with the header's minimum derived
from actual layout content. Standalone WaveformBar minimum and native waveform/
audio/motion math stay unchanged. Refinements now use42×28 nav/jump buttons,
20×16 navigation icons, centered vertical48×48 CUE then PLAY with6pt between,
12pt additional space below the jump selector, and12pt dropdown top inset for
logo clearance. Hot/Memory tabs are equally28pt tall with9px text, taking a small
equal share from the four pad rows. The actual tall view reaches205pt under this
left stack. Fit/containment checks cover four window sizes; Qt enforces the usable
minimum rather than overlapping controls. This layout, corrected original-SB icon
and fixed-green PLAY/orange-CUE/no-hover behavior are installed;
HANDOFF records exact package and preservation evidence.

PLAY now uses the same transparent interior as CUE, with existing light-gray
outline/icon while paused and a fixed green outline while playing, regardless
of theme accent. Hover/press stay unfilled. The existing PAUSE glyph and transport-intent behavior remain; CUE's
held ring is orange until release, with the same transparent interior. Idle CUE
uses gray like idle PLAY. The latest correction removes hover changes entirely
and isolates fixed-orange CUE from generic theme hover rules.

The Dock icon also uses the committed accent after color-picker OK and restores
it on launch. Live picker motion and Cancel leave the icon unchanged. The supplied
SVG's letter outlines, dark tile, transparency and authored highlights are
preserved. The tiny white streak in the upper gray shine now matches its gray
surroundings; other1024px pixels/alpha remain exact.
Sonny's original-SB icon replaces the earlier bar design. The tracked purple
PNG/ICNS remain authored references; builds render the default white bundle icon
from that same vector. Only the named accent shapes/border change. The
saved icon also persists after exit using NSWorkspace custom-icon metadata on
the app root. Contents, the signed ICNS, executable and signing identity remain
unchanged. Isolated/development runs never customize the installed app.
Repeated application of the same saved color within one app process does not
recook the icon. A fresh frozen launch still renders/encodes the saved icon and
reapplies its native metadata; the startup snapshot timing excludes persistent
icon readiness. HANDOFF records exact package and preservation evidence.

## Implemented player behavior

The player has a header, a deck, and a prep strip beneath it:

- Header: supplied SVG wordmark in the original 270×55 slot (white SOUND,
  theme-colored BOX), centered artist/title with three stacked
  autoplay controls. Its title frame ends flush with the waveform's right edge.
  The logo-to-title gap matches the logo's left window inset.
- Deck: centered transport stack on the left, waveform in the middle, and the
  two-page cue panel on the right, spanning the header and deck height.
- Prep strip: five grid buttons (enabled for a ready accepted track) and a BPM entry field on the left;
  a Q Quantize toggle after the grid buttons, the three-line track menu immediately
  to its right, then an elapsed/total playback clock.
  Controls use evenly distributed flexible gaps across the waveform width. The first grid button aligns with
  the waveform's left edge. The track information button sits
  immediately before My Tags, followed by Settings and Search. Info and Settings
  use the same dark inner background, 44×28 button size and corner radius as the
  grid controls. Both icons use centered vector geometry. The player layout popup
  matches its selector field's width. Search aligns beneath
  the cue panel, and My Tags sits to Settings' left.
  Settings ends at the waveform's right edge. There is no separator before
  My Tags; space outside cue buttons matches the surrounding header panel.

The track menu exposes waveform color, Beat Count Display, standalone Export to
USB for the loaded native song, and Analyze Track. Current Position retains the
bar.beat ruler. The two Memory Cue modes count to the next strictly later memory
cue using fractional positions on actual adjacent grid intervals, rounding a
partial beat up. Bars show four-beat bars plus remainder; Beats shows one integer.
No next cue or unsupported grid position leaves the countdown blank. This is
resident render-state work; modes persist without a new timer, seek or recook.
The selected USB mount/UUID remains bound through deferrals and a song export
creates no visible playlist. See [the analysis/playlist stage](analysis-playlists-next.md)
for the bounded detection engine, durable results, accepted initial WAV/CBR MP3
publication and remaining codec/replacement gates. Existing native/manual grids
and source cues are retained.

The playback clock shows `M:SS/M:SS` (for example `1:23/3:15`). Tracks at least
one hour long show hours on both sides, such as `0:01:23/1:02:03`. Its monospaced
label reserves room for hours; seeks, cue jumps, duration updates and waveform
drag previews use the existing transport updates. Only a changed displayed second
publishes new label text; no extra polling timer, audio load or library read is
introduced. A source change resets it to `0:00/0:00` while duration loads.

Below the player, the browser reaches the window's right edge without a utility
rail. Its persistent vertical scrollbar and thumb start below the 26-point
column-header row. The footer retains one full-width top divider.

The Playlists sidebar keeps Collection's home icon, Artists' person icon and
folder expansion icons fixed. Only playlist icons are configurable: right-click
the icon for Star, Music note or Vinyl crate. These scoped local preferences
preserve navigation and do not enqueue native database writes. Right-clicking
row text retains the ordinary playlist menu. A smart playlist adds approved B's
bolder bright four-point sparkle, slightly overlapping the normal icon's upper-right
corner with a row-background halo; selected sparkles follow
the accent foreground. The sidebar divider stays
one pixel wide, with Qt's wider invisible mouse grab area for resizing.

Columns can reach the frame’s right edge, including FORMAT. The visible scrollbar
overlays the row edge below the header; it reserves no column-width gutter.
Manual header drags resize only the
dragged column, using any free width and stopping at the right edge without taking
space from Title or another column. Narrow a column first to make room when the
row is full. Window resizing gives spare space to Title; narrowing the window or
showing more columns can reduce other widths only when necessary to keep every
column reachable. Saved layouts are constrained on restore; Artists shares the
same widths and visibility. Ordinary layouts keep horizontal scrolling off. Deliberately selecting fields
whose combined minimum widths exceed the viewport enables horizontal scrolling
so the rows remain reachable. Sorting, editing and 24-point
per-item vertical scrolling are unchanged. USB playlists use the stock device's
independent three-column frame; library widths, visibility and order do not alter
it. Device headers use the same 26-point line; Overview/Playlists use the
same 24-point rows and empty alternating backgrounds.

Loading a USB playlist song uses its actual device audio and ANLZ companions,
after mount/path validation in the shared device lane. The player reads that
exported cue/grid analysis without substituting Mac source audio or source cue
session overlays. Device track IDs cannot use desktop source cue/grid editing.
Each launch starts a device at Overview; later visits in that session retain its
tab. Expanded playlists, selected rows and scroll keep their saved-view behavior.

Accepted foreground prep/tag edits use the existing bottom-left footer label, with its normal font,
color and spacing: `Updating beatgrid…`, `Updating BPM…`, `Updating hot cue…`,
`Updating memory cue…` or `Updating My Tags…`. Verified completion shows `Done`
for two seconds, then returns to `Ready` (or ongoing preparation). Queued edits
retain progress until the last verified save; failures show the operation and
error instead. Focus-return saved-grid checks are silent and never report a save.

Routine title/artist enrichment and its canonical save checkpoints stay out of
the footer, including while the backlog is paused. The PLAYLISTS header menu
shows prepared progress counts, Pause/Resume and retry controls. Lifecycle busy
state and durable acknowledgement remain unchanged; actual failures still retain
their attention notice without replacing an active device operation's status.

My Tags remains open for multiple checkbox changes. Clicking back into a song
browser dismisses that modeless panel and delivers the same pointer gesture;
one double click loads the song. Escape, button toggle, app deactivation and
shutdown dismiss it too. The panel keeps transport shortcuts scoped to its own
controls until it closes.

Tag clicks update their checkboxes immediately and retain the full captured song
selection through ordered background admission and source saving. A new tag is
available immediately for assignments and smart-playlist creation; those dependent
intentions wait for its exact native creation and verified library publication.
Literal names such as `R&B` retain their ampersand. Pending presentation never
claims native save success, and failures retain the exact intentions for retry.
iPod export/sync/delete ownership does not block desktop tag or cue/grid capture;
each export keeps its frozen generation while later edits save independently.
Native source writers still serialize through their shared guarded worker.

Drag a tag label to reorder the two-column grid when that source's order
capability is available; assignment readiness is independent. Native DB order
uses its separately accepted shared-source FIFO, exact category/tag bindings and
fresh native readback. Further same-category drags can move the same or other
tags while earlier saves finish; the latest order and existing controls remain
visible through each acknowledgement. Its authority defaults off until native acceptance; an
old display preference never overrides native order. XML/public sources retain
the source/UUID-scoped display preference. A stale source/catalog gesture is
refused. A normal label click changes an available checkbox; right-click offers
Rename Tag and Delete Tag for the exact captured definition. Each native edit
requires its own accepted capability and rechecks source/category/tag identity
after the form or confirmation.

Regular playlists, smart playlists and folders can move between native folders,
including nested and empty destinations, under the separately accepted node-move
capability. A folder row has three targets whether expanded or collapsed: its
upper quarter inserts before, lower quarter inserts after, and middle half appends
inside at the bottom. The inside target draws both row-edge lines. Expanded
children also accept precise sibling placement. Root whitespace appends at the
top level; root sibling edges allow explicit placement. Self/descendant cycles,
stale bindings and unsupported source states are refused. The older smart-only
append capability remains separately scoped. Pending moves preserve the current
song selection and computed membership in presentation, while authoritative
source and export state wait for verified publication and durable acknowledgement.
Creating from an existing row's context menu captures placement directly after
that row; changing the destination in the form clears that captured placement.

Smart playlists show the latest matching My Tag assignment first by default.
The native snapshot supplies active assignment creation dates, including tags
assigned before this update or in rekordbox. Only positive tags used by that
playlist's rule contribute; unrelated or removed tags cannot promote a song.
Unknown dates retain the existing default order, with verified local display
ranks as a fallback; equal source dates use those ranks and then stable default
order. Local ranks bind exact source/library/track/playlist identities and rule
hash, and cannot override newer source dates. User header sorts override this
default; Collection, regular playlists, native rules and export order remain
unchanged. These read-only dates grant no source-write authority.

The transport layout field has matching rounded corners and an inset chevron;
its themed Qt popup retains keyboard/navigation behavior and a right check gutter.
The field text has an 11-pixel left inset.
The centered track title uses15px semibold type. Track/jump rows and columns use
equal5-pixel gaps. Q uses semibold lettering and checked red#ed3343.

Quantize uses a checkable **Q** after the five grid controls: red when on, grey
when off, independent of theme accent. It is a global SoundBox setting, initially
off and saved across restarts/restores. On snaps newly created Hot/Memory Cues
and a newly relocated session CUE point to the nearest current beat row. Equal
distances choose the earlier beat; unavailable/out-of-audio rows are never
invented. Without a valid grid the exact position is retained. Live edited grids
supply snapping targets immediately. Toggling alone never moves playback or cues.
Existing cue previews retain their saved positions and immediate press/release
behavior. Hot/Memory creation never seeks playback; paused session-CUE relocation
moves to its snapped point once, without starting preview. The timestamp is
captured before queueing, so later toggles/grid edits cannot change an accepted
cue intent. No database/analysis reads occur in the snapping operation.
This setting never reads or changes rekordbox's global Quantize preference.
Loop authoring remains outside the current prep UI. Settings → Keyboard →
Beatgrid exposes unassigned bindings for all five operations and Toggle Quantize;
BPM Value is excluded. Paused bar-start edits use the visible cursor; playing
edits capture the native playhead. Q never snaps a grid-edit target.
Captured imports use a durable per-song prep journal for cue/grid intentions,
even while registration, initial native analysis, playlist/export work or refresh
is busy. Accepted cue gestures update the loaded markers and preview immediately;
ordered canonical admission and native saves continue in the background. Pending
views survive song switches and an older acknowledgement cannot erase newer cues.
Actual save/binding errors retain the original intentions and usable, correctly
bound cues with an explicit retry; they never imply native save success. Grid
intentions retain their existing admission rules. Initial analysis publishes
only its captured grid IDs; newer clicks remain queued. Cues publish separately
through the accepted cue API after durable admission. A finished detector waits behind queued cue admission
or an active canonical ACK, retaining its joined Python result and exact job/
source/repository ownership rather than failing or repeating detection. Its cue
refresh uses the current per-track view, including a newer pending gesture.
Tested source also supports DB-only cues on a
verified registered bare track without a DAT; an already queued initial-analysis
intent goes first because its accepted profile requires zero existing cues.
Cue and Grid saves require only their own accepted write authority. Fresh
companion reads share recovery guards but grant no second writer; missing/corrupt
ANLZ cannot block DB-only cues or replace their unrelated private grid cache.
Cue-first followed by later analysis still needs a preserving analysis protocol.
Exact prepared
requests persist before source writes, and committed receipts prevent duplicate
replay after a failed local acknowledgement. Native writes still wait for closed
rekordbox/agent and existing accepted profile/identity/Analysis Lock guards.
Unstarted intentions survive restart; cache/audio reload is unnecessary.

For other native tracks, once the deck is loaded, a grid click can be captured while its initial saved-grid
check is running. Its loaded RAM rows update both waveform scales, native grid,
BPM, beat jumps and Q targets immediately. The FIFO retains track/UUID/path and
position. Loaded rows are presentation only: the checked snapshot must match
that base and pass identity, format and Analysis Lock validation before saving.
Failure cancels the unconfirmed tail and restores the prior rows. A later seek or track change
cannot retarget the captured edit, and normal shutdown drains it.
Before native end metadata arrives, a provisional doubled grid uses the shared
row arithmetic without extrapolating one final half-beat. The verified source
preview reconciles that trailing boundary; it never changes the audio clock.

Transport controls:

- The layout dropdown above transport defaults to **1 Player**. **2 Player**,
  **Simple** and **Browser** are visible, disabled placeholders in that order;
  no layout-switching behavior or saved layout setting is implemented. The
  transport column/divider spans the waveform and prep rows.
  Its field uses matching rounded corners and an inset chevron; its Qt popup
  follows the shared theme and matches the field width.
- Previous/next track follows the active table/view order and preserves ordinary
  playback intent: paused stays paused; playing continues at the next first beat.
- Cue pads center their icon/letter/time group, use 12px semibold text and 10px
  color squares, and outline populated slots with their cue identity color.
  Empty/disabled slots retain their distinct inactive presentation.
- Grid left/right steps follow zoom: 50 ms at 24–32, 25 ms at 48–64, 10 ms at 92–128,
  5 ms at 184–256, 3 ms at 384–576, 2 ms at 864 and 1 ms at 1152–1500 points/s.
  Shift triples that step. Tooltips show the current amounts; each click captures
  its integer delta before entering the existing ordered background save queue.
- Back/forward jump uses a persistent selector: 4 beats, 8 beats, 16 beats,
  4 bars, 8 bars, or 16 bars.
- Grid-aware jumps preserve the current offset inside the beat and follow
  Rekordbox's exact timestamps, including variable-tempo grids. Edge buttons
  clamp oversized jumps to the available audio at0/duration; only the reached
  boundary disables that direction. Held mouse buttons and shortcuts repeat after
  300ms at100ms intervals until release, focus loss or track change.
  Audio before the first saved grid row uses that grid's first interval for
  jump counting, so a forward jump from audio zero or a cue just before the
  grid start can be reversed back to that position. This extrapolates transport arithmetic only;
  it never changes stored grid rows or enables a seek outside the audio.
- Session CUE and memory cues use gated preview. Paused hot cues do too: press
  starts from the exact saved cue, holding previews, release pauses and returns.
  During ordinary playback, hot cues jump and keep playing after release. A
  transient backend PAUSED state during refill does not cancel that intent.
- Pressing Space/play while any cue is held latches the preview into normal
  playback. Releasing the cue then leaves it running; Space/play stops it at
  its current position. Another hot cue keeps ordinary playback; a session/memory
  cue begins a new momentary gate.
  Session CUE state is never written to Rekordbox or the audio file.
- The transport state is visually unambiguous: every held cue lights the white
  CUE ring orange, returning to gray on release, with no interior fill. During
  a paused audition PLAY stays gray; ordinary playback uses fixed green `#00c301`.
  Space promotes a held audition into transport playback; release clears only
  CUE. Hovering changes neither button in idle, held or playing states; only
  click/Space transport intent or held click/C cue intent changes the rings.
  The first paused C press that sets/relocates the session cue also holds the
  orange ring until release, even though it starts no preview.
  CUE orange remains independent of the theme accent. Both interiors match the
  parent panel. The PLAY glyph becomes PAUSE only
  with that active transport state; decoder playback
  during an unlatched cue preview continues to show the PLAY glyph.
- By default, `C` is the keyboard equivalent of pressing/releasing CUE while a
  browser surface has focus. The packaged entrypoint disables Cocoa
  press-and-hold for the Soundbox bundle before importing Qt; non-text browser
  views also opt out of the macOS text-input client, and SoundBox consumes
  repeat events. Holding C therefore remains a clean momentary gate instead of
  opening the system accent-character panel, including on the first track load.
  The setting is bundle-local, so other apps keep normal accent entry. Delegate
  editors remain separate text widgets; text fields and Command-C retain normal
  behavior apart from held-letter accent selection inside Soundbox.
- Each loaded track has one orange, upward-arrow-only session deck-CUE marker
  in both the whole-track overview and scrolling waveform. It has no vertical
  stem through the audio. It initially follows the first-grid-beat load point.
  After a paused manual playhead move, exactly the next deck-CUE press relocates
  the marker without starting audio; following presses use normal gated preview
  until the playhead is manually moved again. Recalling a Memory Cue also moves
  this temporary anchor to the exact saved position, without quantizing it or
  creating a cue. Hot Cue recall leaves the anchor unchanged. The marker is
  separate from canonical cue data and is never persisted or
  exported.
- Session CUE is an explicit five-state machine: `unset`, `set`,
  `relocation_pending`, `previewing`, and `latched_playback`. Pausing ordinary
  transport or moving a paused playhead enters `relocation_pending`; the next
  press sets without preview and its release is inert.
- Play/pause and all transport/source changes use short gain ramps so starts,
  stops, seeks, and track replacement do not click.
  Cue retriggers/releases use 3-ms envelopes and seek only once to their target;
  ordinary pause/source fades retain their existing timing and exact visual hold.
  A release before the native PLAYING poll cancels the decoder's pending start.
  Transport edges never refresh library-wide artwork or request device discovery;
  artwork callbacks and independent mount/device timers own that work.
- CUE and play/pause are equal-size circular controls.
- Header autoplay is mutually exclusive: blue up follows the frozen source
  playlist upward, green down follows it downward, and red `R` uses a shuffle
  bag so every playable track is visited before a new cycle and the cycle
  boundary cannot immediately repeat the current track. Browsing elsewhere
  does not change that source snapshot. Deliberately starting a track from
  another playlist replaces it. Manual pause/resume preserves the mode; only
  the native terminal playback edge advances. Auto-advance eligibility follows
  the ordinary playback request independently of the button's polled state:
  temporary PAUSED snapshots during seek/refill or activation cannot disarm it.
  Explicit pause/stop, source replacement, and playback errors cancel that
  request; resumed playback arms it again. Each terminal event is consumed once,
  and a newer transport command or source invalidates deferred advancement.
  A newer terminal flag overrides a stale PLAYING snapshot before that deferred
  source swap. Cue playback promoted with Play/Space also advances after release;
  an unlatched cue preview does not. Device discovery does not gate advancement.

Keyboard settings expose the transport and cue actions with remappable modifier
combinations and multiple bindings per action. Space, C and Command-R retain
their defaults. Library → Select all defaults to Command-A on macOS and selects
the active browser's rows; text editors retain normal text selection. A new
default never displaces an existing explicit conflicting binding.
Numbers 1–8 trigger populated slots on the selected Hot/Memory
page, or create empty slots at the captured native playhead (nearest beat when Q
is on); Command-1–8 deletes.
9 selects Hot Cue and 0 selects Memory Cue. `=` zooms in and `-` zooms out by
default. Cue keys use the same playback-preserving hot-cue and paused-preview
contract as mouse presses. A held slot retains its original page/control through
page switches, modifier release and focus changes. Keyboard cue bindings use the
active page; the separate direct Hot/Memory actions are retired. Creation does
not start preview, and its release stays inert even when saving finishes while
the key is held. Text fields retain normal input. Cue editing needs accepted
library/version authority, fresh identity metadata and closed rekordbox/agent.
See [keyboard settings](KEYBOARD.md) for editing and context boundaries.

Cue panel:

- `HOT CUE` and `MEM CUE` are separate pages with eight slots each, arranged
  as two columns by four rows.
- The cue grid spans the header and waveform rows, with taller, equally spaced
  slots down to its page tabs. The tabs align with the waveform's bottom edge;
  the separate elapsed/duration label was removed.
- Existing cues are imported from `djmdCue` in the read-only live database
  snapshot. Hot cues retain every canonical slot (including I–P) and memory
  cues retain chronological order; the calm panel displays A–H / the first
  eight memory cues while the canonical cache and exporters keep the overflow.
- `djmdCue.Kind` has a reserved gap: A/B/C are 1/2/3 and D–P are 5–17.
  SoundBox translates that encoding explicitly; value 4 and unknown values
  are never guessed into a letter.
- Labels, loops, positions, and verified color information are preserved.
  ANLZ PCOB/PCO2 remains a fallback when no live database cue source exists.
- The loaded, source-normalized `Track.source_cues` rows are injected directly
  into the deck and override cache/ANLZ sidecars. A successful library refresh
  immediately updates an already-loaded track's cue panel and waveform markers,
  including deletions, without seeking or reloading audio. A queued older cache
  manifest cannot restore stale cues; different track/source identities are ignored.
  Exact cue identity therefore
  does not wait
  for background waveform preparation; V5 still receives the same rows atomically
  for long-term SoundBox ownership.
- Populated slots emit separate press/release edges for gated playback. Empty
  slots can be clicked or keyed to create; Command-number deletes the active
  page's exact native ID/UUID. Hot letters stay fixed; Memory cues reorder by time.
  WAV/MP3/AIFF authoring follows native references, with unknown sync metadata
  blocked. Existing loops, colors, comments, seek fields and hidden overflow remain.
- Cue edits capture a fresh native position and source generation, optionally
  snapping that captured timestamp when Q is on, without changing the session CUE marker. A single source-save lane
  serializes tag/cue writes, probes, refresh, source selection and maintenance.
  A small per-track session overlay publishes edits immediately to the loaded
  panel and both waveform scales; a subsequent press can preview them while the
  background save is running. A FIFO retains captured positions and stable cue
  identities. Each write rebases onto the preceding verified revision; pending
  Memory deletions follow cue identity through chronological renumbering.
  Successful saves publish only the target's verified Track/Library metadata;
  they neither reload audio nor reparse/prepare the whole library. Immutable
  publication keeps background/cache readers on their original snapshot. Ordinary
  native/import cue placement publishes an exact pending per-track session view
  immediately, while ordered canonical admission and native saving continue.
  A newly placed cue is usable before either save finishes, and switching songs
  retains each song's pending edits. This is pending presentation, not a claim
  of durable/native success. Grid edits and exact prepared native requests keep
  their separate durable boundaries. Failure retains those intentions and reconciles
  source/receipts before retry; unknown recovery blocks writes. Normal Quit keeps
  the window and source pumps usable until captured saves finish. Teardown then
  closes admission and drains the owners. RAM presentation
  alone is not proof of native success; durable intentions survive restart.
- `source_cue_revision` and `source_cue_refs` retain raw edit identities outside
  display cues/waveform fingerprints. Snapshot cache schema14 reads older4–13
  caches; cached data cannot grant write permission. No whole-library recook is
  required for these fields. Source audio and ANLZ/XML remain untouched.
- Whole-track and scrolling memory arrows are slightly wider than hot-cue
  stems and terminate flush on the waveform edge, fully covering a coincident
  red grid line.

Loading semantics are deliberate:

- Double-click loads a browser track; ordinary single-click selection does not.
  The configurable **Load selected track** action also loads the active visible
  browser selection. Both preserve
  ordinary playback intent: a playing deck starts the new track at its first
  grid beat; a paused/empty deck loads it paused. Rapid replacements retain the
  newest request through fade-out and pending grid/media loading. A temporary
  backend PAUSED snapshot does not cancel that intent. Momentary CUE previews
  remain separate; only a preview latched with Play carries playback forward.
  Previous/next deck controls use that same intent-preserving load path.
- Space only toggles play/pause for the already-loaded track. Browser selection
  is ignored, and Space does nothing when the deck is empty.
- A non-empty, successfully parsed Rekordbox beat grid is authoritative and a
  new track begins at its exact first timestamp. When no valid Rekordbox grid
  exists, SoundBox's constant-tempo fallback is anchored with beat 1 at
  exactly `0:00`. That decision is based on grid availability/provenance, never
  file extension. A loaded legacy fallback is zero-anchored for its first paint
  even if the incremental metadata migration has not reached that record yet.
- CloudStorage audio admission reads one byte on the native decode thread before
  opening AVAudioFile. ENEEDAUTH alone permits two cancellable three-second waits;
  persistent failures name the cloud file and clear pending Play/cue intentions.
  Play retries a failed audio source without rebuilding its resident waveform.
  This is readiness handling, not a source-integrity proof or a cloud sign-in fix.
  A cold cloud-only source can still delay first playback while its provider
  supplies bytes; a ready waveform cache does not make source audio local.
  Keeping intended tracks downloaded avoids that dependency.
- Starting or resuming from a nonzero position holds that exact visual position
  until CoreAudio's future presentation timestamp reaches it. It never extrapolates
  backward before the start; steady playback retains the existing continuous PLL.
- Rapid-fire source replacement is supported and tested.
- The centered now-playing title has no duplicate hover tooltip. Clicking its
  box clears a hiding search and returns browser focus to the exact loaded
  track by ID, preserving the current view when possible and otherwise falling
  back to the SoundBox Collection.

## Waveform interaction

October 28 RGB edge update implements Sonny's selected original B: main-lane
RGB integrates display-encoded channels with joint pixel coverage, blends the
opaque background in that same space, then decodes the final pixel for Metal's
sRGB attachment. This reduces edge glare while retaining both existing visibility
lifts, source colors, signed extrema, LOD, song lattice and timing. At that stage,
BLUE, 3BAND and the overview retained their existing compositors. Later lift-removal/direct-pixel
C/D/E trials are set aside at Sonny's request. On October28 he accepted this build
and initially closed further waveform comparison/tuning. The later native-reference
follow-up addresses Gunslinger (Bemah Flip), bars 24.1–30.1, at RGB 576/864:
one logical-point motion, a logical-pixel detail footprint (2-ms compact detail
on Retina), and fine-interval occupancy weighting of encoded color contrast.
This preserves the original painted amount when a wider peak interval contains
fine gaps, avoiding the brighter unweighted 2-ms trial. Sonny accepted the
combined comparison for both motion and color. Source/cache samples, palette,
height curve, overview, BLUE/3BAND and other RGB stops remain unchanged.
At that historical checkpoint the wide-zoom color-brightness report remained
open. The November2 fixed92pt/s reference policy above supersedes those
zoom-specific color corrections; geometry and increased wider-view fill remain
separate. Release/install status is in HANDOFF.
The later RGB overview follow-up matches the main lane's display-space blend and
bounded faint-only coverage shoulder: below 18%, c′=c×(1+1.5×(1−c/0.18)²);
stronger coverage receives no lift. The final opaque RGB pixel is decoded once
for the sRGB attachment. The former overview-wide cubic/linear-light resolve
brightened ordinary partial coverage. Geometry, authored colors, height transfer,
sampling, caches and transport were unchanged at that October30 checkpoint.
BLUE/3BAND then retained cubic/linear-light overview colors; the November21
PWV4/PWV6 preview work supersedes those palette/mini policies. Those dated captures retain identical main
lanes in all modes and identical BLUE/3BAND complete frames.

Full native appearance equivalence was not established. Earlier private comparison
captures and experimental builds were deleted with approval. The November23
cleanup also retired completed Gunslinger and later diagnostic captures; small
acceptance receipts and required regression fixtures remain. Completed captures
are not permanent archives or inputs to replay after cleanup.
See [HANDOFF](HANDOFF.md).

October 1 test audit: production Metal helpers now run against independent
GPU numerical oracles, with a separate required Cocoa drawable gate. Tiny
clipped color moments use stable local midpoint arithmetic; the accepted
geometry and sampling footprint are unchanged. October 2 corrects the signed
coverage intersection and retires its expected failure. The retained five-probe
profile approximation remains explicit. The later October 2 close-zoom follow-up
replaces BLUE radial-centroid evaluation with branch-split color quadrature. See the
[test audit](archive/waveform-test-audit-2026-10.md).

September 30 installed correction: BLUE/RGB retain the original
premultiplication weight in the existing eight-float song attribute. Color
recovery divides by that interpolated weight, never by the magnitude of the
interpolated signed bounds. The latter shrinks at polarity/dominant-boundary
crossings and can spuriously whiten colors. No geometry, clock, cache or LOD
change accompanies this fix. CPU arithmetic, native frames and Cocoa gates pass,
but remaining motion artifacts required the October 1 sampling fix: RGB/BLUE
at 256/384/576/864 now include every lattice corner within one physical pixel.
Sonny describes B in the live A/B preview as “rock solid.” Detail, footprint,
clocks and other zooms remain unchanged. October 2 promotes corrected joint
coverage after numerical and native comparison; it does not smooth source detail. See the
[pulse audit](archive/waveform-reuse-audit-2026-09.md#september-30-color-pulse-correction).

The fixed cyan playhead sits over three waveform lanes:

1. A small, unzoomed whole-track overview in the selected display mode. Clicking
   or dragging it seeks anywhere in the song.
2. A ruler showing only the current `bar.beat` at the playhead, avoiding
   triple-digit label clutter.
3. A zoomed, scrolling detail waveform in that mode with Rekordbox beat/downbeat
   lines.

The `−` and `+` controls change only the detail lane. The overview never zooms.
Waveform dragging, overview seeking and these zoom controls use the left mouse
button. Secondary presses/releases leave transport, zoom and an existing left
drag's origin/preview untouched; only that left release commits its one seek.
There are thirteen persistent scales governed by one UI/native zoom contract:

`24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500 points/s`.

The 24 px/s stop shows about 38 seconds in a 900-point lane. The 1500 points/s
maximum matches the September 29 reference scale (3000 physical pixels/s at
Retina scale two). Visible duration depends on the lane width. The native ABI returns its
applied scale, so persisted zoom, paint, grid translation, and scrub math can
never disagree about a silently clamped value.

The main grid uses continuous full-height guides with paired edge ticks and
red downbeat triangles. Width stays 0.9 points for ordinary beats and 1.1 for
downbeats at every zoom. Interior alpha grows from 0.28/0.58 to 0.45/0.75
(ordinary/downbeat) as local spacing grows from 32 to 80 points; guides never
disappear in wide views. Edge ticks retain opaque timing colors. Spacing comes from adjacent authoritative beat
timestamps, including variable tempo, not a guessed BPM. Analytic horizontal
coverage preserves continuous subpixel travel. The overview, cues, grid times,
playhead, and transport clocks are unchanged.

Wide and middle framing uses two points of vertical padding through 256 points/s,
smoothly increasing to four points at 384 and above (previously seven everywhere). This reclaims
unused lane height without changing the amplitude curve, cached data, horizontal
detail. Close views gain a little height too, with more breathing room than
wide views. It applies only to the large scrolling waveform.

BLUE/RGB select the conservative physical-pixel extrema footprint except
at576/864, where both select one logical pixel. 3BAND retains its own layer LOD. The October29 wide-view follow-up
removes the former half-pixel footprint at 24/32/48 and extends the existing
same-LOD reconstruction to wide BLUE/RGB. Compact detail is2ms at Retina384 and BLUE/RGB576/864; the
other close cases retain 1 ms. One song-anchored mip and the final
one-pixel profile integral preserve detail without mixing adjacent mip levels.
The former four-pixel close footprint and divisor-dependent height gain were
removed after comparison with the new reference.

October 27 historical coverage follow-up: Sonny accepted C in the live STOP CAPPIN RGB 384
comparison: exact joint pixel-area coverage plus continuous fractional translation
removed the distracting red/dark-red oscillation while preserving detail. The
October27 C coverage combination (distinct from rejected October28 C lift trial)
initially changed only RGB 384. The later player follow-up
initially extended continuous RGB translation to every zoom and removed broad
RGB column brightening elsewhere. The later native-reference follow-up below
uses logical-point motion and an occupancy-weighted logical source footprint at
RGB 576/864. Source extrema, authored palette, caches, clocks and export data
remain unchanged. BLUE/3BAND retain their policies. The full release gate and installed
curated-runtime checks passed; see HANDOFF. A final minimum-stroke refinement was
not retained: across 96 actual track phase captures it changed at most two display codes in 0.0051% of pixels,
with no meaningful improvement over C.
`scripts/profile_player.py` exercises hash-verified offline fixtures with muted
audio, bounded native frame captures and repeated-load memory observations.
Those controls diagnose color versus contour motion; they do not establish a new
palette, exact rekordbox appearance or CDJ-export acceptance. Presentation changes
must never alter authoritative musical samples or become native export payloads.

Settings exposes three persistent waveform displays:

- `BLUE` uses the November21 native LUT/encoded-gradient palette over the
  resident raw PWV5 spectral proxy; the optional PWV4 mini palette is separate.
  PWV3 remains an imported/derived cache stream, not the main lane's color
  classifier. Main geometry follows RGB: thin signed carriers stay thin and
  dense bins widen naturally. Earlier PWV3 luminance/white-center policies are
  historical; they do not establish exact native BLUE appearance acceptance.
- `RGB` uses the exact packed PWV5 stream. Each row is one display color plus
  one compact height—not three band layers. PWV5 owns color and distant-scale
  amplitude. Its scrolling geometry uses the same signed min/max trace as
  BLUE, with linearly interpolated full-range PWV5 colors on their song clock.
  Every zoom evaluates the fixed92pt/s reference color field and applies the
  same faint-detail shoulder below18% exact coverage, including384points/s;
  ordinary coverage stays exact. Conditional visible color comes from the
  joint interval integral. RGB384 retains continuous display motion. These
  policies do not smooth or change source detail.
  October 8 color-only correction: a zero PWV5 compact height no longer turns
  its valid RGB code black before blending at wider zooms. Positive color
  weights cancel exactly; a zero weight uses the authored row color. Quiet
  greens, blues and every other encoded hue retain their source colors.
  Signed geometry, coverage, LOD and scrolling are unchanged; no recook.
- `3BAND` main uses exact packed PWV7 display rows for three-band membership.
  Empirically calibrated band scales are applied separately and composited as
  blue lows, brown mids, white highs, and the measured cream/pale-blue
  membership colors over its own independent PWV7 contours. Only the main-lane
  gain changes1.20→1.35; interpolation/detail remain unchanged. The mini instead
  uses the dedicated PWV6 stacked preview above. Full-rate rows are preserved; historical independent
  layer-height parity was never established. See the October 1
  [recording verification](archive/waveform-reference-check-2026-10.md).

Historical October30 upstream-reference tuning preserved the then-current main
policies. The3BAND mini then resolved its resident PWV7 layer profiles with all seven
membership colors, replacing the former single dominant-band color. Source rows,
main geometry/coverage, clocks and cache formats are unchanged. Before/after
native drawables at all13 zooms in all three modes are byte-identical for the
frozen Nuclear main lane. The [reference audit](rbxport-reference-audit-2026-10.md)
records exact upstream values and why its approximate rendering paths were not
blindly substituted for the accepted main compositor.
The November21 dedicated PWV6 stacked mini supersedes that overview policy.

All three streams are imported or derived in one cache preparation pass and
remain resident as separate native GPU pyramids. Switching the selector is
immediate and never recooks the track. BLUE/RGB share persisted signed
minimum/maximum cells rather than
filling positive and negative envelopes back to zero. That shared geometry
keeps tonal passages as continuous oscillating traces and lets noisy passages
widen naturally; BLUE/RGB differ in palette, not the outer contour. 3BAND keeps
its own PWV7 layer outlines and details.
Both use output-footprint-selected extrema. Compact supplements hold signed
1-ms cells at close zoom; spatial antialiasing resolves their coverage.
BLUE/RGB64/128/184 use physical-pixel translation; BLUE/RGB576/864 use
logical-point translation. Their other stops and every3BAND stop remain continuous. At64–256,
signed-interval reconstruction retains the center tap’s peaks instead of
averaging them away. This restores middle-zoom height without gain changes,
new cache data. Historical separate BLUE motion is superseded by the common
RGB motion policy. Audio, seek and grid clocks remain continuous in every mode.
The minimum signed stroke is one physical pixel before antialiasing, replacing
the fixed 3.6-point width that made thin carriers visibly thick on Retina.
3BAND retains original150-Hz PWV7 layer contours, interpolation and one-row
offset, with main-only gain1.35. Its mini uses independent PWV6 preview rows.

Main-waveform scrubbing is relative and precise:

- Mouse-down atomically captures the last Metal drawable whose presentation
  time has actually occurred, makes that exact source frame the relative-drag
  origin, freezes the visual preview, hard-mutes, and pauses native playback
  synchronously. The ordinary pause envelope is deliberately bypassed because
  it advances to its fade endpoint after the hand already owns the waveform. It
  never substitutes a newly predicted between-refresh position or the older
  coarse Python poll.
- Press/release without horizontal movement performs one authoritative seek to
  the exact held timestamp, then resumes only if playback was active before
  the grab. A paused deck remains paused.
- Relative movement begins continuously with the pointer. There is no
  three-pixel dead zone whose first update can appear as a small jump.
- Dragging gives live visual position feedback without repeatedly seeking the
  decoder.
- Release performs one authoritative seek and resumes only if playback was
  active before the drag.
- A newer Stop, Pause, CUE, manual move, load or error cancels the held gesture;
  its old mouse-up cannot seek or resume the newer state. Space/Pause observes
  the held playback intent rather than the temporarily paused decoder. Manual
  seeks, jumps and new grabs invalidate an earlier deferred end-of-track advance;
  an ordinary fresh terminal event still advances once.
- The main lane never walks or beat-snaps from a stationary grab. The
  whole-track overview remains an absolute click/drag navigation lane.

## Native playback boundary

Artwork review exposes a compact Play/Pause, click/drag scrubber and time display
beside Keep/Replace/Next. It auditions the selected local library track through
the existing PlayerBar/CoreAudio deck and its normal load/grid/origin rules.
Selecting a review row alone never loads audio. Changing rows, closing review,
or application shutdown cancels the audition and pending play/source-change
intent; no second audio engine or SoundCloud audio is opened. Review playback
does not capture the playlist autoplay context, and terminal playback cannot
advance it. Ordinary playback is not stopped merely by opening review.
The public compact transport snapshot, pause/resume and bounded seek entrypoints
retain clickless ramps and pending grid-load ownership. The review
button retains ordinary requested Play through transient PAUSED/refill snapshots
and also observes actual native playback, so running audio still offers Pause.
An explicit pending pause takes precedence; a quick resume can cancel its fade.

`PlayerBar` owns the transport behavior; one native backend owns playback and
the scrolling waveform. There is no engine selector and no compatibility
playback path.

Files:

- `native/SoundboxDeck.mm` — CoreAudio playback and Metal renderer host.
- `native/WaveformShader.h` — the included production Metal source literal.
- `native/SoundboxDeck.h` — versioned C ABI9, required by the Python backend.
- `desktop/native_deck.py` — small Qt-facing adapter over the native C ABI.
- `build_native.sh` / `native/CMakeLists.txt` — arm64 macOS 14+ build.

Playback pipeline:

- `AVAudioFile` decoding runs on a background thread.
- Decoded stereo floats feed a lock-free ring buffer.
- The Audio Unit render callback is the authoritative sample clock. It never
  decodes, allocates, performs file I/O, enters Python, or takes a blocking
  mutex.
- `CAMetalDisplayLink` presents moving/interactive surfaces at the active
  display's negotiated cadence (120 Hz on the built-in ProMotion panel).
  SoundBox does not force 120 Hz onto a fixed-60 Hz or throttled display. A
  paused/static deck draws one dirty frame and then pauses the display link
  until state or size changes.
- The Qt waveform host synchronously commits its new point size to the embedded
  AppKit view and Retina drawable on each host resize. Generic child-widget
  resizes only defer background preparation; they do not wake Metal. Maximize,
  restore, and live resize therefore render the final geometry in the same UI
  turn instead of briefly stretching a smaller drawable.
- Python polls state at 8 ms only while playing, loading, or gain-ramping and
  drops to 125 ms while paused. Commands and app activation request an immediate
  authoritative snapshot; Python never repaints the native waveform. Ordinary
  coarse position publication cannot wake Metal through the preview API once
  preview is already inactive.

The CoreAudio presentation timestamps feed a continuous visual PLL. Device
clock drift changes visual velocity by a microscopic bounded amount; it never
changes position at an audio-callback boundary. Predicted positions retain
fractional source samples into Metal.

Qt Multimedia remains only as an analysis decoder for AAC/ALAC. If the native
deck cannot initialize, the library, curation, and export surfaces stay usable,
but playback controls are disabled and SoundBox reports the native failure.
There is no silent fallback whose timing or visuals differ from the tested
player.

## Analysis ownership and read-only Rekordbox import

The September29 reuse implementation is a retained historical reference: it
reuses complete imported waveform streams and adds a1-ms signed detail supplement.
Sonny accepted its isolated visual comparison; current production validation and
installed provenance are in [HANDOFF.md](HANDOFF.md).
The [reuse audit](archive/waveform-reuse-audit-2026-09.md) separates measured evidence from
remaining visual/format acceptance. Existing caches remain usable during gradual
conversion; launch does not invalidate the whole library.

V5 analysis is owned by SoundBox. For an existing Rekordbox library track, the
live DB snapshot supplies authoritative cue rows and its `AnalysisDataPath` is
resolved beneath Rekordbox's `share/` directory for analysis fallback:

- `ANLZ0000.DAT` / `PQTZ`: beat-in-bar, exact millisecond position, BPM.
- `master.db` snapshot / `djmdCue`: active memory/hot cues, loops, and labels.
- `ANLZ0000.DAT` / `PCOB`: fallback cue positions and types.
- `ANLZ0000.EXT` / `PWV3`: approximately 150 Hz BLUE waveform.
- `ANLZ0000.EXT` / `PWV5`: approximately 150 Hz RGB waveform.
- `ANLZ0000.EXT` / `PWV4`: optional1200-row native mini BLUE palette.
- `ANLZ0000.EXT` / `PCO2`: fallback cue comments and explicit RGB colors.
- `ANLZ0000.2EX` / `PWV7`: approximately 150 Hz 3BAND shapes.
- `ANLZ0000.2EX` / `PWV6`:1200-row stacked3BAND mini preview.

SoundBox then persists the complete canonical record independently. Prepared
geometry reuses that record; selected playback additionally reads only the bounded
optional PWV4/PWV6 previews before complete publication. Exact normalized grid and cue
fingerprints are refreshed into V5 through atomic manifest-only updates until
a verified source edit supplies a newer revision. Correcting Rekordbox's initial
automatic beat grid therefore reaches SoundBox on the next live-library
refresh without reanalyzing audio, and waveform payload bytes never change
during either metadata refresh.
Complete, consistent PWV3/5/7 imports with a grid use `waveform_detail.DetailSupplement`:
no FFT, filter bank or beat detector runs. The source is decoded once in bounded
chunks for exact song-anchored 1-ms stereo-midpoint signed extrema. The overview
comes from PWV5. Incomplete imports or unsupported supplemental decoders retain
the existing full analyzer and its generated display modes/spectral master. Playback/render code does not open native files for writing. My Tag, Cue/Grid
and initial shared-analysis publication use separate accepted APIs through the
shared source worker. Playback/cache generation does not change source audio;
authorized compatibility conversion is a distinct recoverable domain.

## SoundBox-owned caches

Runtime waveform caches use SBA5 only. V4 container reading/conversion belongs
only to offline test support; it is excluded from the app. Current signed-mip
and compact imported V5 records remain supported with unchanged rendering math.

These caches accelerate reads and playback under
`~/Library/Application Support/LowFreqLabs/Soundbox/`. Their derived nature is not
blanket cleanup permission: preserve current musical metadata and warm waveform
records under the retention/readiness contracts, rather than forcing a library
recook to recover space.

| Directory/file | Owner and purpose |
|---|---|
| `libcache.json` | Last read-only library snapshot for instant first paint |
| `track_analysis/*.sba5` | Canonical V5: checksummed Zstandard sections for source identity/provenance/export eligibility, full grid/cues, 150 Hz BLUE/RGB/3BAND streams and overview; compact imported records store one signed 1-ms base, while generated records retain spectral analysis and signed-range mips |

Each V5 record is atomically replaced, keyed by track ID plus audio identity.
Interactive loads validate only the requested section SHA-256; cache audits
also verify the complete compressed payload. A
changed/new track prepares only its own record. Storage-only cue/grid mutation
support is used by the accepted prep-grid editor; source authority remains separate.
File-provider storage migrations are not audio changes. If size/mtime identity
drifts, SoundBox recomputes the record's existing inexpensive fingerprint using
its recorded size/mtime and the current first/last 128 KiB. An exact match
stores a tiny cache-bound extended-attribute proof and reuses every waveform
section without rewriting or decoding the source; any content/size mismatch
remains a normal recook. A dataless File Provider placeholder is never hydrated
by startup verification: matching logical size provisionally retains its
existing cache, while a new or size-mismatched placeholder remains stale
without being background-decoded. Playback, export, or an explicit recook may
deliberately access the source, after which the ordinary verifier can prove the
new local identity. Healthy exact or
previously proven identities remain metadata-only checks on later scans.
Tracks globally removed from Collection are outside this active cache universe:
the removal drops their exact V5 records, recurring preparation skips them,
and an in-flight bulk or interactive cook cannot republish after the Graveyard
change. Startup also reclaims records left by older builds. Selection-scoped
restore returns a globally removed track to ordinary bounded preparation.
The read-only analysis audit uses this same reachable-track boundary, reports
offline dataless misses as deferred rather than broken, and lists any records
outside that boundary as orphans without deleting them.
The read-only audit reports deferred/missing sources and invalid current V5
separately. V5 checksum failures are invalid analysis and never fall back to an
older container. Cache verification does not validate every source
audio byte or prove that offline placeholders can be decoded.
Background late-waveform recooks also defer dataless sources; queued recooks
recheck after playback/storage waits. Metadata-only cue/grid changes can still
use an existing valid cache, and explicit forced reanalysis may hydrate audio.
Playlist-only removals retain analysis because the track remains active in
Collection or other playlists. No cleanup touches source audio or read-only
Rekordbox analysis.
The recurring scan also detects the narrow late-Rekordbox case when sidecar
identities change (with a bounded fallback retry), without polling all ANLZ bytes.
A current compact record stays on the small-manifest path. A legacy detail model
or mode whose provenance still says `soundbox-analysis` may probe its current
read-only PWV3/PWV5/PWV7 payload; unchanged ineligible records reuse receipts. A newly valid stream
queues only that track for a normal atomic recook. The browser's per-track
**Analyze Track** action includes waveform rebuilding and deliberately
bypasses the ready-manifest shortcut for only the selected record. Both routes
decode the unchanged source again and publish a verified V5 replacement. The
old playable cache stays in place if decoding or storage fails. Initial or
explicitly forced preparation can hot-refresh the loaded deck after success;
an interactive upgrade of an already valid cache saves for the next load and
must not replace the current surface. Neither route writes source audio or
Rekordbox data.

The fallback analyzer streams PCM in bounded memory, derives approximately
6144 peak windows/second, keeps a normalized 24-band master, and builds the
three 150 Hz display-mode fallbacks from overlapping second-order Butterworth
paths:
LP 100 Hz, HP 300 + LP 3000 Hz, and HP 1500 Hz. One-millisecond band peaks use
approximately 25/3/1 ms low/mid/high holds before a local per-column energy
transfer, overlap correction, green restraint, blue lift, and compact
quantization. For tracks up to900seconds without a valid native/manual/saved
grid, the analyzer may derive a constant-tempo FFT-autocorrelation fallback and
anchor beat1at exactly`0:00`. Longer sets receive waveform preparation without
an invented automatic BPM/key or fallback grid; explicit musical analysis remains
available. This beat-grid fallback is NumPy-only and has no runtime JIT; the
waveform filterbank separately uses SciPy's bounded streaming filters.
For incomplete imports, Qt/FFmpeg feeds the same analyzer for AAC/ALAC set rips.
Complete imports use the compact native-rate supplement below. The canonical
waveform cache's legacy eligibility labels are separate from native CDJ export
admission. CDJ export captures fresh native identity/analysis and validates actual
media headers; compatible AAC-in-M4A is supported by that path. ALAC/FLAC need the
separately accepted compatibility conversion for the conservative original
CDJ-2000/CDJ-3000 profile. None of this broadens initial source-analysis publication
beyond the independent accepted bare-WAV and narrow CBR MP3 profiles described
above. See [the CDJ guide](cdj-usb-export.md).

Fallback/legacy geometry is analyzed at approximately 6144 cells/second from the
stereo midpoint, which preserves the
attack/decay contrast lost when the louder channel was allowed to inflate every
row. A 1/16 peak-channel safety floor retains genuinely wide or anti-phase
signal that cancels at the midpoint. V5 persists the literal signed per-cell
minimum/maximum after exact song-anchored extrema reduction at divisors
`8/13/18/25/35/50/66/99/132/192/256` under
`soundbox-polarity-range-mips-i16-v5`. Those levels are the union selected by
all supported zoom stops at macOS scale 1 and Retina scale 2. The renderer
uploads them directly; it does not reconstruct and retain four redundant
6144 Hz base streams. Mirroring one unsigned height cannot reproduce the
oscillating trace. The compact overview remains a symmetric maximum for its
28-point-high lane. The 150 Hz overview uses complete,
non-overlapping 1/150-second cells; it never reuses the wider spectral FFT
window, which previously looked ahead about 46 ms, rounded attacks, filled
decay valleys, and omitted the final seven rows.

Current native upload uses linear amplitude, a 0.84 ceiling and the continuous
low-end shoulder; digital zero remains zero. The former `height^1.4` curve was
superseded by the September 29 comparison. RGB channels use divisors 14/7/7.
PWV7 retains its separate band scales and membership palette.

Background eligibility discovery reads packed PWV3/PWV5/PWV7 rows and PQTZ
directly; it never expands whole-library per-sample color lists or generic ANLZ
objects just to schedule upgrades. Full cue/display parsing remains per-track.

Compact V5 is distinguished by `soundbox-rekordbox-supplement-i16-v1` and
`rekordbox-pwv5-rgb-v1`, not by a new file extension. It stores only divisor 1;
load builds `1/2/3/4/6/8/12/16/24/32/48/64` mips in memory. It omits the unused
24-band master. Legacy V5 remains ready/playable while the recurring background
worker upgrades eligible local records one at a time, without requiring selection.
A complete import is required; incomplete imports retain their valid fallback.
An interactive load can finish a selected upgrade ahead of the queue. The queue
rechecks completion and dataless status after waiting, never runs a full analyzer
when a compact upgrade fails, and retains the prior record on cancellation/failure.
Manual grid/cue ownership and authoritative DB cues survive conversion. Preparation
receipts include the compact model, so older ready receipts cannot suppress the
new work. Analyze Track's waveform rebuild uses the same import-first path. Dataless old-cache
upgrades defer until the source becomes local; no background download is requested.

The compact import path also supports local AAC/ALAC through QAudioDecoder when
libsndfile cannot open the source. It retains the decoder's native sample rate
and channels and feeds the same absolute 1-ms signed-cell reducer, without a
full analyzer or another spectral/color pass. Source identity is checked around
the whole decode; cancellation/failure cannot publish partial detail.

October 9 rapid-load correction: the native waveform host skips materializing
an unused Qt envelope on the UI thread. Packed PWV5 visibility repair uses
vector operations with the same nearest authored-color/tie behavior. Cancelled
workers recheck after detail decompression, and native display-stream uploads
check their track generation before preparation and again under the publication
lock. Cue slots avoid repeated refreshes for equal data. Their local stylesheet
owns filled-state repolish; the November4 audit removes the earlier duplicate
manual call. Shader geometry, palettes, zoom levels and scrolling are unchanged.
Regressions cover production native delivery of four-minute detail, stale stream
rejection, scalar/vector color equivalence, and native-rate AAC/ALAC supplements.

Tagged MPEG-1 Layer III LAME files have an explicit source origin derived from
Info/Xing frame length, encoder delay and 529 synthesis samples. Both supplemental
analysis and native playback restore that lead-in; seeks subtract it when mapping
to decoded PCM and duration includes it. Native header reads occur only on the
decode thread. The native decoder must match the header's valid-frame count and
sample rate or reports an error. Unknown headers retain the decoded clock; never
apply Nuclear Bass Face's 2257 samples as a universal constant. Legacy signed
contours are sampled with the same origin shift until replaced. Imported grid,
cue timestamps and colors remain unchanged.

Frozen numerical oracles retain the old V4 input codec outside production.
Their conversion and a fresh audio cook must produce identical V5 waveform
sections; runtime no longer probes, plays or migrates V4 containers.

The legacy generated RGB fallback retains its earlier filterbank compensation;
this is separate from the tagged-MP3 source-clock mapping above. Compensation is
format-specific. Lossless PCM (WAV/AIFF/FLAC) has no correction. MP3 retains
the measured seven-row / 46.7 ms decoder correction. Applying that MP3
correction globally made lossless color arrive seven rows late, so a kick
could inherit the preceding clap/snare hue. `soundbox-rgb-filterbank-v2`
versions this corrected timing contract.

The zero-anchor contract has a one-time metadata-only migration for legacy grid
provenance. It reads only the small read-only DAT/PQTZ grid, never EXT/2EX
waveform/color sections. It atomically replaces only the canonical manifest
while preserving the compressed waveform payload byte-for-byte.

The background `WaveformFillWorker`:

- scans the library incrementally;
- starts for both newly detected rekordbox tracks and direct SoundBox imports,
  then rechecks source identities every 60 seconds after the preceding pass
  completes. Disposable `preparation-index.json` receipts bind source/cache and
  DAT/EXT/2EX identities, cue inputs, BPM and analysis policies. Unchanged entries
  need stats only; changed entries share one manifest-header read. A 30-minute
  fallback retries silent sidecar parse failures. Late sidecars invalidate their
  track's receipt, allowing a targeted read-only probe for fallback modes and
  recooking only that track. Forced reanalysis bypasses receipts; player section
  validation and source-identity proof requirements remain independent;
- keeps the currently loaded track in a persistent foreground-critical lane;
  that track bypasses playback, interaction, Low Power Mode, and bulk battery
  deferral, and its completed canonical color/detail hot-loads into the deck;
- yields bulk work inside the current file while playback, scrolling, resizing,
  or app focus transitions are active, then resumes 750 ms after interaction
  settles;
- batches Qt/FFmpeg PCM into bounded chunks so a long AAC/ALAC set cannot hold
  the Python GIL across the UI event stream;
- runs bulk work uncapped at background/utility priority on AC, budgets 45% of
  one worker CPU on battery, drops a backlog of at least 25 items to 20% below
  50% charge, and pauses only bulk preparation in Low Power Mode;
- imports grid/cues as seeds, copies complete PWV3/PWV5/PWV7 display rows
  read-only over the derived mode fallbacks, and refreshes live-DB cue metadata
  until SoundBox user data claims that field;
- uses a direct, bounds-checked PQTZ row reader to fingerprint current
  Rekordbox grids and migrate legacy grid metadata, so it never inflates generic
  Rekordbox objects or opens EXT/2EX waveform/color analysis just to determine
  grid ownership;
- uses a 16 MiB worker stack and a 20/25 GiB full-cook pause/resume guard;
  one-record compact V5 replacements use the 5/7 GiB
  reserve and run before full cooks; each keeps only one replacement in progress;
- names low disk space in its pause status and exposes the applicable resume
  threshold on hover; status text fits its full message and the pause is restored
  after higher-priority device work finishes;
- keeps the discovery scan silent and reports `Preparing your library…` only
  after actual analysis or metadata work is found; progress uses a separate,
  width-reserved count rather than changing the operation label on every track;
- can hot-load newly completed detail for the current track;
- is interrupted and joined during shutdown.

Interactive PlayerBar waveform workers now share `TaskOwner`: close admission,
request interruption, dispatch Qt events through exact worker retirement, then
close the native backend. Late analysis results cannot update the deck during
shutdown. The unchecked five-second waits identified in the September 27
[software audit](software-audit-2026-09.md) have been removed.

A prepared canonical cache hit is staged off the UI thread: the small manifest
positions transport first, the packed overview is decompressed, and the
BLUE/RGB/3BAND plus ultra sections are prepared together. All display pyramids
and ultra geometry are committed inside one native presentation transaction:
the display link skips incomplete grouped uploads, so a long set's first
visible waveform is already its final silhouette rather than a smaller
overview that visibly inflates. Selecting another resident mode never
re-uploads or recooks the payload. Native decode starts
before those reads; audible playback waits for complete GUI-accepted waveform
readiness. Repeated stages reuse only JSON parsing of identical freshly reread
header bytes within that selected worker; source and section validation remain
fresh. Every stage carries a monotonic track generation;
`begin_track(generation)` atomically clears the previous waveform, grid, cues,
session marker, and detail before the replacement source appears. Late stages
from an older track are rejected in both Python and native code. No phase
expands packed cache rows into nested Python lists.

The BLUE/RGB whole-track overview normalizes every positive amplitude color weight
exactly, including quiet tails. Imported PWV5 can round height down to zero
while preserving valid color; the imported compact overview may contain that
same zero, so it cannot independently prove silence. When compact color weight
is zero, BLUE/RGB overview coverage uses the existing high-precision audio
envelope and retains authored hue. BLUE/RGB true zero audio stays background;
3BAND's separate PWV6 mini follows its native baseline rule above. Existing nonzero compact shapes, the main
waveform, clocks, canonical cache bytes and source audio remain unchanged.
The correction applies to all tracks through the shared runtime compositor,
without recooking or per-track exceptions.

Current analysis clamps filterbank group-delay
sampling to the first valid color rather than writing black leading rows. Time
before `0:00` is deck background, true signal silence remains zero-height (the
PWV6 mini-only baseline is paint, not audio amplitude), and overview,
ultra detail, grid, and cues share one origin.

Exact imported PWV5 also has a separate runtime edge case: a row may contain
zero height and zero color even when SoundBox's independent decoded overview
and ultra envelopes prove that the source audio is nonzero. That row used to
leave the correct Metal contour present but black, which looked like missing
waveform. Before upload, SoundBox now gates on the overview height, borrows only
the nearest valid PWV5 color bits, and assigns the minimum representable PWV5
height as a color carrier. The canonical cache remains byte-for-byte unchanged,
true-silence rows remain zero, and the rule applies to every track rather than
one reference passage.

SoundBox-derived RGB has a provenance-gated compatibility repair of its own.
Early V5 cooks correctly stored the compact overview RGB but mistakenly passed
those already-quantized channel codes through a second display-range quantizer
when packing PWV5 detail. The remaining red code landed in PWV5's green field,
so SoundBox-only files could appear green at close RGB zoom. On upload, only a
stream whose manifest says `soundbox-analysis` reconstructs its PWV5 color bits
from the canonical, same-clock compact overview and preserves every cached
height/control bit. This takes a bounded vectorized copy, leaves canonical cache
and source bytes unchanged, and never applies to Rekordbox-authored PWV5. New
cooks pack the compact codes directly and therefore need no compatibility
repair; existing long Sets need neither hydration nor audio recooking.

October29 wide-view phase proof uses the hash-verified frozen Nuclear fixture,
all 13 RGB zooms and wide BLUE/3BAND. RGB 24/32/48 registered redraw falls 36–63%
with 31–42% less silhouette change; RGB 256–1500 captures remain pixel-identical.
These are numerical/display comparisons, not Sonny's acceptance of every track.
All modes/zooms now integrate complete lattice corners. The accepted close RGB
motion/footprint/occupancy policies remain unchanged; no clocks, audio, cache or
export data change. Evidence: `~/Library/Logs/Soundbox/choices-graveyard-waveform-2026-10-29/`.

## Why the waveform remains stable

The following combines current rendering rules with explicitly labeled historical
measurements. The compact-cache and source-clock contracts above take precedence.

- RGB supplies BLUE/RGB's signed minimum/maximum interval trace and display-
  contour fallback. 3BAND retains its original independent PWV7 layer geometry,
  detail and bounded main display gain1.35. Joint encoded region coverage
  resolves its seven membership colors without changing those attributes.
- Pyramid levels remain song-anchored. Exact display pyramids retain peak
  geometry and amplitude-weighted color. The higher-rate signed detail uses
  compact runtime ladder `1/2/3/4/6/8/12/16/24/32/48/64`, or the legacy
  persisted ladder for older/fallback records. Blending adjacent lattices
  made them beat against each other while moving, so every frame still selects
  exactly one song-anchored level. There is no alternate wide/close geometry
  shader. A second
  RMS/translucent envelope was rejected because it reads as a ghost waveform
  rather than additional useful detail.
- Main display color remains a compact ~150 Hz mode buffer rather than being
  duplicated into millions of ultra samples. RGB uses PWV5; main BLUE classifies
  that raw resident color field through its native LUT/gradient proxy policy.
  3BAND uses measured low/mid/high PWV7 display layers with `0.40/0.43/0.40`
  transfers to retain its original independent layer shapes and relationships.
  Its compositor uses the exact seven-color membership
  table instead of alpha-compositing three generic paints. Each pyramid is
  song-anchored, so
  adjacent colors converge instead of alternating at far zoom. For derived
  records, per-column normalization retains the real low/mid/high relationship
  instead of making weak independently normalized FFT bands falsely
  competitive. Fallback records retain the 24-band master independently and neither Metal
  nor Qt may remix it into display color. PWV5 RGB expands its compact channels
  with `14 / 7 / 7` divisors and linear interpolation, and only PWV7 enters the
  layered 3BAND compositor.
- `color_model` versions the persisted RGB analysis independently of the V5
  container schema. Old records remain playable during background or selected-track upgrades; each temporary record lives beside
  its target, and SoundBox-owned grid/cue rows survive the upgrade.
- Derive one footprint-matched LOD and select one peak level. BLUE/RGB
  use RGB's one-logical-pixel source footprint at576/864; other detail policies are
  described above. High-rate detail never changes authored palette or timing;
  color sampling uses the fixed92pt/s reference independently of geometry LOD.
- Print height and amplitude-weighted RGB onto a fixed, global song-coordinate
  attribute lattice, then translate those attributes. The lattice stores no
  alpha or vertical coverage, so it is not a pre-rendered waveform texture and
  the final drawable never refilters an already-antialiased edge. Every zoom
  uses four attributes per physical pixel. BLUE follows RGB:
  logical-point motion at576/864, physical-pixel motion at64/128/184, and
  continuous fractional translation at the remaining stops. 3BAND retains its
  original continuous motion at every stop; its own LOD/reconstruction stays intact.
  RGB384's earlier exact-area compositor with continuous translation was one
  accepted historical combination. The current faint shoulder applies at384
  too; its continuous motion remains. A detail-replacing envelope is a different
  policy. Earlier one-attribute
  integer-motion experiments had different source/coverage rules and were
  rejected; their evidence is historical, not acceptance of the current path.
- **The display-stream LOD is footprint-matched and `kLodBias` must stay 0.** A physical
  pixel cannot display more than about one envelope value. Selecting a mip
  two levels sharper (`kLodBias = 2`) was tried on the theory that
  supersampling buys mip bias back as recovered detail; it does not. The
  surplus four-to-eight values per pixel become content above the pixel
  Nyquist, and that is per-frame flicker, not detail. Measured on a real
  track as the share of coverage energy above the pixel Nyquist, bias 2
  scored 0.062 mean / 0.147 worst against bias 0's 0.029 / 0.066 — worse at
  every one of the thirteen zooms, with the peak in the middle where the
  fractional LOD stranded the most unresolvable values under each pixel.
  The taps still earn their keep by feeding `profile_coverage` a dense
  profile to integrate; they simply must not buy undisplayable detail.
- **Select one conservative level for the declared source footprint.** Compact
  signed mips use integer millisecond divisors; current signed-mip V5 uses its
  persisted ladder. BLUE/RGB576/864 use their accepted logical-pixel footprint; other stops
  use physical pixels. Wide stops use the same footprint as the middle stops;
  the former half-pixel source footprint exposed undisplayable detail.
  Earlier power-of-two PWV alias measurements are historical, not a description
  of the compact signed ladder.
- **Use one mip level, never a blend of two.** Levels remain song-anchored.
  Blending independently quantized levels can create phase beating; the thirteen
  fixed zoom stops do not require such a blend.
- **Preserve source cells at close zoom.** BLUE/RGB use held signed extrema;
  3BAND connects the original 150-Hz rows linearly. The former paired-row
  rule, four-pixel close footprint and height compensation are historical.
- **BLUE/RGB close detail uses a physical-pixel source footprint, except576/864's
  accepted logical-pixel footprint.** One selected signed mip
  feeds the fixed four-attributes-per-pixel song lattice; it does not broaden
  the final spatial integral or apply divisor-dependent height gain.
- Rebuild the small private attribute buffer only when analysis, zoom, Retina
  scale, or its guarded song-space margin changes. The buffer is deliberately
  wider than the drawable, and every recenter is computed from an absolute
  integer song coordinate, so overlapping regions are identical and no tile
  seam can enter the viewport.
  Each canonical 128-attribute clock block has CPU-double-derived sample anchors
  and local phases. Different overlapping tile origins must reproduce the same
  cells; recomputing large local phases per tile could round held cells onto
  opposite sides of a boundary. The October 2 regression checks both origins.
- Rasterize final vertical coverage exactly once at each Retina drawable
  pixel. There is no moving RGBA texture, coverage resampling, accumulated
  frame, or refresh seam. Height and hue move together, while final edge
  antialiasing remains tied to the destination pixel. The scrolling lane uses
  joint signed-interval integration without the overview vividness curve.
  BLUE/RGB retain RGB's exact area and the bounded faint-detail
  shoulder described below. Historically, boosting20% coverage to nearly49%
  made saturated red/orange edges visibly pulse even at 24 px/s. The small
  BLUE overview retains the continuous cubic vividness curve for true
  subpixel peaks; RGB overview uses the main lane's bounded faint-only shoulder.
  The dedicated PWV6 mini instead uses its native opaque stacked source image.
  This distinction affects only compositing, never main height,
  hue, LOD, or detail.
- Integrate the fixed height/hue profile over exactly one physical pixel before
  final vertical coverage. Every mode and all thirteen zooms use the pixel endpoints plus
  every integer knot of the four-attributes-per-pixel lattice, weighted by
  their actual spans; this is the complete piecewise-linear profile and avoids
  a fractional-phase knot hiding between fixed probes. Premultiplied color uses
  the same spans.
  Store premultiplied RGB on the lattice so color energy and height are both
  piecewise linear and their trapezoid integrals are exact. Interpolating
  straight color and height separately before multiplying them introduces a
  phase-dependent quadratic edge signal that reads as a faint color pulse.
  This removes subpixel needles and edge pulsing without the multi-pixel
  softening of the retired B-spline.
- BLUE/RGB interval color must be conditioned on the portion of the signed
  interval that actually covers the destination pixel. Upper/lower boundaries
  intersect pointwise before integration, rather than after it. Within that coverage,
  clipped-linear moments integrate PWV5 display channels with premultiplied coverage;
  a horizontally hidden color sample cannot tint a visible RGB edge. RGB blends
  that encoded result with the encoded background and decodes the final opaque
  pixel once for the sRGB attachment. Main BLUE also resolves encoded gradient
  colors before final decode. 3BAND integrates exact joint seven-region areas
  in encoded space; products of average layer coverages invent false colors.
  RGB uses the fixed92pt/s reference color field, including its25% fine-area
  correction, at every zoom. This replaces the historical576/864-specific
  fine/coarse occupancy correction without changing those stops' geometry or
  motion. This RGB reference policy adds no final-pixel blur, per-frame palette
  gain, new cache format or source read. All RGB stops apply a hue-independent
  visibility shoulder only when exact coverage c is below0.18, including384:
  c′ = c × (1 + 1.5 × (1−c/0.18)²). It is smooth and monotonic, adds at most
  0.04 coverage, leaves zero empty and joins unmodified exact area at 0.18.
  Premultiplied color scales by c′/c, preserving hue. The prior broad occupied-
  column boost is removed. All source cells, extrema, LOD and colors remain.
  BLUE evaluates its native LUT/three-layer encoded gradient within that same
  interval. It splits at coverage/gradient branch changes and integrates each
  smooth branch with four-point Gauss-Legendre quadrature; a single coverage-centroid color evaluation is
  insufficient for the nonlinear field. Averaging color independently from interval
  coverage creates an internal brightness/color tick even when the silhouette
  itself is stationary.
- **There is no temporal shutter. The integration window is the physical
  pixel and nothing else.** Rendered motion blur is correct for content the
  eye does not track. A DJ stares at the scrolling waveform and tracks it, so
  under smooth pursuit the waveform is stationary on the retina and any
  rendered blur is smeared onto it permanently — it destroys exactly the
  detail it was meant to protect, rounds every edge, and, because a grab
  freezes the last rendered frame, hands back a blurred still. On top of that
  the display's own sample-and-hold already supplies ~25 Retina pixels of
  persistence blur at 1536 px/s, which no software can remove and which a
  shutter only doubles. Taps stay flat weighted across one physical pixel to keep a moving contour
  crisp. Coverage integrates the resulting profile intersection; profile sampling is
  separate from the coverage integral.
- Filter final silhouette coverage—not raw peak height. Geometry and color are
  reconstructed from the same level and phase, preventing the contour from
  acquiring a separate translucent edge.
- The direct fallback path still integrates exact area under its tap profile,
  never the mean of the taps' individual coverages. The normal audio-detail
  path instead interpolates height/hue first and applies one continuous
  one-physical-pixel vertical coverage band at final compositing. In neither
  path may per-tap alpha be averaged or an already-rasterized edge be sampled
  again.
- The small RGB overview uses the main RGB faint-only shoulder and encoded-space
  compositing. BLUE retains its overview coverage policy;3BAND uses the dedicated
  native PWV6 stacked source image, including its mini-only baseline floor.
  The scrolling lane uses joint geometric coverage with the explicit RGB column
  policy above; applying overview-wide cubic vividness there made saturated edge
  pixels pulse.
- Address audio detail and compact color with integer sample anchors plus local
  float phase. Never multiply a large absolute float time back into a sample
  index.
- Address beat-grid vertices with integer milliseconds plus local phase.
  Absolute float-second subtraction loses precision late in a track.
- The PLL may change slope, never phase-step the visible frame. The removed
  0.15 ms callback correction could become almost half a Retina pixel at
  maximum zoom.
- Keep the Metal child view opaque and let it own waveform pixels. Reblending
  previous translucent frames recreates the original shimmer.
- A display-link target is a submission deadline, not proof that its drawable
  reached the screen. Presentation diagnostics and waveform grabs use
  `MTLDrawable.presentedTime`; zero-time dropped drawables are ignored.
  `PresentedFrameState` serializes generation/latest-frame admission, diagnostic
  counters and reset under one mutex. Count/FPS/max-gap reads use one detached
  snapshot; delayed handlers for presentations before reset cannot enter its new
  measurement window. This protects measurement consistency, not display-rate
  guarantees or permission to relax cadence thresholds.
  Latency is one frame, and a grab holds the newest fresh presented or already
  committed source frame so an in-flight drawable cannot land and then rewind.
  Moving and held frames share the same one-physical-pixel spatial footprint.

Cue markers share one native-renderer contract:

- hot cues use a fixed A–H identity palette (A pink-red, B blue, C green,
  D purple, E emerald, F orange, G deep blue, H yellow) and their exact slot
  letter in a thin black-outlined box; imported RGB remains preserved metadata
  for exporters;
- marker boxes sit directly on the overview/detail boundary and the cue-colored
  stem begins below the box, so no one-pixel color seam can show above it;
- memory cues are always red upward arrows, regardless of imported palette
  metadata;
- both identities appear in the whole-track overview and scrolling waveform,
  while the existing cue panel remains the direct seek surface;
- late cue-sidecar refreshes update the panel and both waveform renderers
  together without reanalyzing audio.
- the orange session CUE is an upward arrow with no waveform stem and is
  rendered from a separate ephemeral channel, so it cannot be mistaken for or
  serialized with imported hot/memory cues.

Transport state has one authority boundary. Gain completions are tagged with a
monotonic intent epoch, and the native snapshot owns actual playback/position.
Returning from another application synchronously rejoins the Qt buttons and
both waveform scales to that snapshot before the next focused command. Space
and C defaults remain focus-only and never steal shortcuts from Ableton, Terminal, or
Rekordbox.

## Regression coverage and manual references

Automated coverage:

- `tests/test_track_analysis.py`: exact filter coefficients and RGB transfer,
  synthetic low/mid/high tones, 25/3/1 ms holds, calibrated row timing,
  chunk/cancellation invariance, unchanged ultra geometry, cache versioning, and
  user-data-preserving upgrades.
- `tests/test_native_deck.py`: real native load/play/seek/ramp/rapid replacement,
  cache/cue upload, same-turn host/view/Retina resize geometry, active display
  cadence, static display-link sleep, inactive-preview wake suppression,
  adaptive polling, continuous visual clock, atomic mouse
  holds/complete-surface commits, and source immutability.
- `tests/test_native_shader.py`: shader/source contracts for one continuous
  geometry/color LOD, amplitude-weighted RGB mips, coverage filtering, vivid
  thin-contour color, one-pass final-pixel rasterization, cue coordinate modes,
  integer/local-phase addressing, PLL correction, future presentation
  timestamps, and exact already-presented-frame holds.
- `tests/test_ui.py`: transport-only Space, double-click loading, keyboard CUE,
  cue-panel/overview/detail marker identity, activation resynchronization,
  stale-completion rejection, beat/bar jumps,
  exact native-anchored scrubbing, autoplay transition/shuffle semantics,
  overview, zoom persistence, rapid loading, preparation, and window state.

Historical experiments and installation measurements are preserved in the
[player history](archive/player-history-2026-07-to-09.md). They are evidence,
not current implementation instructions or pending work.

## Grid editing and deferred prep work

The [prep protocol](rekordbox-prep.md) has accepted My Tag, Hot/Memory Cue and grid
source APIs. Sonny's November17 cue feedback requires visible, usable cue placement
before background save completion, including while playing and across track changes.
Ordinary native tracks and captured imports retain exact per-song pending cue
views while durable admission continues. Grid edits retain their existing durable
presentation boundary. Unrelated registration, detection, conversion,
export or refresh does not veto local cue/grid capture. Actual source publication
still requires exact identity, the domain's accepted authority, a valid grid when
needed, Analysis Lock off, closed rekordbox/agent and a verified shared recovery
state. A real error can block the affected action; it retains durable intentions
for exact reconciliation/retry rather than discarding them.

Cue-only native capture uses ordered asynchronous canonical admissions; it does
not clone or upload an unrelated beat grid, and it does not synchronously save
the library on the gesture thread. Staged cue positions allocate rapid successive
slots immediately in the loaded panel and waveform/native markers; playback can
use them while saves are pending. Canonical acknowledgement still precedes
native DB pumping and a saved-success claim. Failed admission retains the pending
cue view and an explicit error/retry; it cannot silently erase the user's gesture.
Failure/retry retains accepted intentions and exact source ownership. Track
selection changes cannot discard an admitted cue; actual source/restore changes
fence publication. Shutdown drains accepted admissions before worker teardown.

Grid controls set a bar start, nudge by the zoom-scaled50/25/10/5/3/2/1-ms step
(Shift triples it), double/halve constant BPM, or enter manual constant BPM under
its separate acceptance flag. Mouse and shortcut holds repeat until release;
track change/focus loss stops the hold. The BPM field shows000.00 empty and two
decimals loaded;138,138.0 and138.00 submit the same exact hundredths. Enter submits;
Escape/focus loss cancels typing, and track changes abandon unfinished input.

Captured-import drafts preserve raw detector results and capture provenance. Native
prep v2 uses exact accepted writer arithmetic: retain terminal rows beyond EOF
while shifting, allowing later opposite nudges to bring them back. The separate
unregistered draft route clips to its capture duration. Manual-BPM endpoint proof
still uses the accepted bounded PCM header protocol when required; unknown formats
or endpoints remain guarded. A stale waveform never requires reload before using
an already completed valid grid.

Edits update resident grid, cue markers, jump geometry and bar labels without
seeking/reloading audio or regenerating waveform payloads. Opening partial bars
count as bar0. RAM previews and live cues override late older cache uploads. Only
verified native readback updates source metadata/cache; durable presentation is
not a successful-save claim. Native grid receipts contain track/content-file AFTER
rows plus DAT/EXT hashes; only Cue receipts contain after_revision. Exact legacy
receipt/base proofs reconcile already committed nudges without repeating them.

Normal UI close/Cmd+Q keeps the usable app and source pumps open while captured
imports/detection/source saves remain, then closes automatically after completion
or a verified retention checkpoint for failed durable intentions. Unsaved RAM
intentions keep Quit guarded. Ordinary waveform/artwork/read-only preparation
does not block it. Explicit teardown drains accepted active work and preserves
unstarted durable intentions. Unknown recovery stays guarded; no whole-library
restore, cache purge or detector rerun is part of retry. Variable-tempo scaling
retains its separate acceptance boundary. Positive My Tag ANY/OR smart-playlist
creation uses its own accepted source protocols, described in
[the prep guide](rekordbox-prep.md). Active supported native Collection audio is
already discovered without playlist membership.

## Explicit analysis default — October30

Automatic and manual analysis run in the background, without a popup, progress
bar or routine success footer. Settings supply manual Analyze Track options.
Folder drops expand off the GUI thread; all admitted songs enter Collection
before container metadata probing and detection. Each finished song saves and
updates its BPM/Key row independently and is immediately editable; later songs
continue in the queue. Existing completed imports use this same edit route.
Pending detection persists before worker admission; each result and its job
retirement save together. Interrupted jobs resume after the matching library
loads, using their captured settings; failed jobs wait for explicit Analyze Track.
Both the loaded-track and browser context menus offer Analyze Track, which also
rebuilds the disposable waveform. There is no separate Rebuild Waveform menu
action. With detection components unchecked it performs waveform-only repair. Neither detection admission nor restart displays an analysis popup/bar.
Playback verifies unchanged captured bytes across cloud metadata drift instead
of silently dropping completed analysis for a waveform fallback.

Analyze Track uses the pinned RBXport adaptive/high-precision pipeline: tempo
following, attack placement, arrangement downbeats and the existing default key
rules. The selected BPM range still applies. Normal/Performance/Power saving are
scheduling priorities, not genre presets. The head is bounded to30minutes/96M
mono samples; the tail is streamed and checked before carrying the last measured
tempo to its duration. `analysis_scope` and sample counts record the measured span.
Native/manual grids and source cues remain authoritative. Detected analysis is
captured provenance; the separately accepted initial WAV and narrow CBR MP3
analysis profiles publish native components. Other codec/replacement profiles
remain gated. Legacy
constant-v1 results remain usable; partial/inconclusive reanalysis preserves
previous components for the same bytes and records their actual engine provenance.
This separate explicit detector does not replace the waveform fallback analyzer
or invalidate existing caches. See the [audit](rbxport-reference-audit-2026-10.md).

The retained whole-v3 refinement evaluates a nearby integer only for fully measured
steady results, using three-section onset fits and consistent captured attack
phase before regenerating the grid. Raw estimates and the fit measurements remain
available; fractional/variable and legacy results stay valid. This policy is
independent of manual input, native grids and the automatic-analysis toggle.
The current caller records `rbxport-b739d369-whole-v4` and additionally restores
an opening beat only from bounded measured attack evidence. BPM confidence
below0.5 produces no new BPM/grid; same-byte partial reanalysis retains previous
valid components and their engine provenance. These detection rules grant no
additional native source-write authority.

## November1 control follow-up

The bar-start glyph uses the same fixed#ed3343 as enabled Q. The on-screen left/
right grid buttons repeat after a300ms hold at80ms intervals, using the existing
per-edit durable source/draft path and stopping on release/disable. Keyboard
**Set cue** is unassigned by default, immediately below Toggle cue page, and
captures the first empty slot of the active page using the normal edit/Quantize
guards. A full page reports that no slot is available; existing cues are preserved.
Global Search includes Graveyard metadata and Restore keeps its visible anchor.
Trackpad/momentum briefly colors the actual scrollbar thumb in the current theme;
feedback ends after120ms of inactivity following ScrollEnd; phase-less wheels
use the same interval. An inactive axis receiving only ScrollEnd stays inactive.
Dialog lists and scroll areas, including Create Smart Playlist's tag choices,
use the same rest, hover and gesture feedback as the main browser. Hiding a
surface clears gesture feedback when Qt omits ScrollEnd.
See HANDOFF for tested versus installed state.

Native prep intentions use v2 exact native grid arithmetic, retaining terminal
rows beyond EOF during shifts so later left nudges can bring them back. Native
grid receipt verification uses track/content-file AFTER cells plus DAT/EXT hashes;
only cue receipts provide after_revision. Exact legacy intention/receipt proofs
permit reconciliation without replaying an already committed shift. Ordinary
native tracks share durable local capture while source publication serializes.

Historical November1 visual refinement (per-zoom color policy superseded by
the November2 fixed92pt/s reference above): BLUE middle zooms preserve signed center
peaks as RGB does, while3BAND preserves each independent band's center peak.
RGB24/32/48/64/92 use a gentle25% linear-light correction toward measured fine
signed-interval occupancy. The first two full-strength candidates were rejected
as too dark; the quarter-strength actual render was approved. Close zooms retain
their accepted color transfer, geometry and source footprint.

Historical November1 follow-up (color policy superseded above): BLUE main-lane signed amplitudes gain6%
and3BAND’s independent main-lane layers gain20%, bounded to the lane. RGB height,
overviews and saved musical/display payloads are unchanged. RGB24/32/48/64 use40%
of measured fine-area contrast correction plus82% encoded contrast against the
background; RGB92 retains25% occupancy correction without that dimming. Sonny
rejected the first subtle candidate and approved this visibly darker RGB render.
The November21 BLUE common-contour requirement supersedes its6% height change.
The latest3BAND correction restores its own layer shapes with gain1.35 rather
than this historical1.20. The per-zoom RGB color policy is also historical and must not be
reinstated.
A separate grid-ready signal refreshes edit admission when the manifest arrives
after audio readiness. Session CUE is disabled during physical Hot/Memory holds.

November3 correctness/efficiency follow-up keeps rendered waveform bytes and
musical policy unchanged while reducing channel temporary allocations. Source
capture now pairs exact bytes with a stable descriptor/path epoch even when SHA
is already known. A single-song dispatch snapshots saved-record identities on
the GUI and detaches only its canonical record in the worker; newest cue/grid
drafts still merge at completion. Track Info drains owned artwork decode before
its modal widget/image tree is deleted. No playback/transport inputs into the
user's app were used for this validation; current delivery is in HANDOFF.
