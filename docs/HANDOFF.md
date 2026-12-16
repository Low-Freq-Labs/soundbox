# Installed SoundBox 227

Personal build 227 is installed at `/Applications/Soundbox.app`, normally launched
and verified Ready. The complete unfiltered `./check.sh --render --workers 3`
passes. Build 191 remains the accepted ground-zero baseline.

## Current behavior

Each queued dual export freshly reads the native/composite catalog before freezing
its durable source capture. It therefore uses its predecessor's committed
generation while preserving the engine's exact manifest CAS. Later additions
retain the active filename/progress and reserve their remaining work budget.
Earlier completed jobs remain recorded and saved when a later job stops.

Failed or cancelled queued jobs still join dashboard and sidebar refresh before
the terminal report, including capture/checkpoint, planning, precommit-save and
commit failures. Cancellation first joins its active capture worker. The original
failure and any refresh failure remain visible; failure never publishes 100% or
Export Completed. Only the captured queue generation retires, and controls release
after owned workers and refresh complete. See [devices](DEVICES.md).

Stock and dual exports share one monotonic bar regardless of USB boot mode.
Planning iPod uses measured work in 0–15% without filenames. Actual audio
copies/rewrites show `#/# original-name.ext` in 16–99%; source/cloud waits and
internal phase labels do not replace it. Existing callbacks advance progress
without additional audio reads or invented timer ticks. No-audio work uses
Finalizing. Successful final dashboard/sidebar readback owns 100%, Export
Completed and the three-second return to Ready. Newer operations retain status.

The iPod playlist page offers Export, Save and Delete. Parent drags stage order
locally; Save enables only for a changed draft and Delete only for checked rows.
Unrelated refreshed facts retain drafts, checks, expansion and selected song;
changed authoritative order/identity invalidates an older draft. Dual Save writes
matching `1. Name` native titles and Rockbox filenames, widening ordinals together
beyond nine playlists. Explicit clean/native correspondence hides export numbers
in SoundBox while preserving user-authored prefixes. Save preserves track chunks,
membership, opaque native data, Play Counts and firmware preferences through the
scoped journal/readback/rollback protocol. Pending media/membership changes need
Export first. Stock-only ordering retains its opaque-chunk permutation contract.

Apple-mode inspection creates `.soundbox/ipod-identity.txt` from the directly
observed signing ID without requiring an export or existing catalog. Same-ID
connection inspection atomically fills missing factory model, family, generation,
DAC, serial and firmware details while retaining existing and unknown fields.
Conflicts, stale ownership and replaced paths refuse publication. Saved details
serve display only after full current native-signature verification; direct
observations take precedence. Saved provenance cannot become observed host facts
or establish write-format admission. Connection-only signing enrollment and saved display facts retain prior physical
acceptance for the unchanged implementation. This release adds no new physical
export claim.

Shared source aliases compare effective musical metadata and bounded captured
artwork content, allowing identical covers at different cache paths. Rendering
rechecks picture digests/epochs; genuinely different metadata or cover contents
retain their conflict guard. Generated stock/dual child-then-folder exports prove
reuse, duplicate occurrences and repeat no-op behavior. Captured dual order Save
renews its comparison witness against the final narrowed native payload and IDs.
The opaque native preservation and transaction protocol remain intact.

Artwork grows across canonical per-format ithmb segments at the 256 MB per-file
policy. Filename and local offset remain one pixel identity through native
readers, rendering, shadows and deletion. Existing oversized files retain their
referenced pixels without growth. New files publish exclusively with readback and
entity journals before catalogs reference them; rollback retires only exact owned
files after both catalogs are restored. Empty native artwork catalogs can acquire
their first covers. Tested cold retries converge while unfinished recovery
evidence remains protected; automatic cold retirement is not claimed.

Shared audio capture rejects nonregular sources initially and at descriptor
admission, using nonblocking/no-follow opens while retaining its digest, four
epochs, cloud retries and original audio. The native decode-thread cloud probe
likewise refuses nonregular descriptors without waiting for a pipe peer; regular
aliases and empty-file availability remain supported. It is a readiness probe,
not source authority or audio validation.

Pending dual export admission retains its exact target, callback, action and
selected keys through scan/source capture. Cross-target and stale callbacks cannot
consume or silently lose later drops. Application deactivation releases pointer
Cue/jump holds while preserving latched Play. CDJ folder/alias, cancellation,
interrupted commit and recovery behavior have generated writer/readback coverage.
No new physical source-alias export, order Save or CDJ export is claimed.

Configured song-selection bindings follow the visible browser after sidebar and
control clicks. Settings disables hidden browser navigation; Escape closes it
unless a popup/recorder owns Escape. Player shortcuts remain available outside
text entry and binding capture. Keyboard search is click to focus, sections expand
independently and Cue labels are consistent. Connections identifies its saved
field-grant revocation list. See [Keyboard](KEYBOARD.md).

Startup returns to the GUI timer dispatcher between complete library-window and
Settings preparation, retaining the splash and owned helpers. All six tabs,
44 My Settings controls and browser presentation are ready before reveal. Direct
MainWindow construction remains eager. Quit between stages and construction
failure close the owned helpers. Complete first frames, coordinated audio/
waveforms, durable saves, source permissions, Metal cleanup and ABI 9 remain intact.
BLUE/RGB pumping remains unresolved across zooms; no color remedy or perceptual
acceptance is claimed. See [runtime contracts](runtime-contracts.md),
[player](PLAYER.md) and [rendering map](waveform-rendering.md).

## Qualification and delivery

The complete unfiltered `./check.sh --render --workers 3` passes all 8,305 cases
exactly once: 8,177 offscreen across three workers and 128 Cocoa. There are zero
failures, errors, skips, expected failures or unhandled callbacks. Dependencies,
lint, layout, types, native/CDJ builds and Rust tests, rendering, protected fixtures
and actual execution inventory pass. All seven mandatory faults produce their
intended assertions. Additional scoped artwork, editor and source-admission
controls retain their own exact input bindings and limits.

Actual generated journeys connect stock/dual child→folder→Collection→repeat,
1,250→1,251 Classic covers, a 257-cover nested CDJ export with both catalog
readbacks, and queued writer failure→rollback→joined refresh→Eject release.
Grid/BPM/Cue, rapid clicks, failed canonical ACK retry and Track Info Save/cold reopen
journeys run under Cocoa in the complete gate. Widget/input simulations and
catalog readback do not establish physical firmware, listening or visual acceptance.

The engine remains Qt-free. Reviews retained cohesive transaction modules,
clarified allocation/reuse and desktop owner guards in place, and found no
prohibited static layer imports. Test fixtures restore their module overrides
and require joined teardown. The ordinary queue test event loop removes Cocoa
polling starvation under its original deadline. Validation refuses optimized
Python that strips assertions, binds actual/inherited optimization, and keeps
static integrity checks separate from behavioral claims. This is targeted
semantic review plus broad structural inspection, not proof of every source line.

The current complete gate is run `0b7761b622ed4a348e375571ab3a4514`.
`build/check/release.json` binds software, environment, artifacts, fixtures and
actual execution. Prose updates receive fresh layout/link validation through
`--verify`; changed software still requires the complete gate.

The fresh personal package uses Python 3.14.10 and pinned requirements, Git revision
`dbb9aa20ebccd5173f683d41afd4bac4f8f2ebe2`, Git build 198, dirty source and explicit
local build 227. Actual inspection verifies 331 first-party modules, startup hooks,
135 runtime notices, strict signing and a clear known-private-path inventory.
Its source fingerprint is
`0488b38aae5b204e10cb4bb6c3353ee70304e36c4210b32a658c5fb0d2ee6ab3`.
Packaged native/process/SQLCipher/AES checks pass without live state or devices.
Three disposable 3,740-row launches reached complete desktop readiness in
3.316/3.268/3.291s; these do not establish a 1.5-second target.

The comparison uses the actual accepted 226 package because no complete old
textual source snapshot exists. Of its 330 packaged modules, 324 match normalized
compiled code. Five existing engine modules have behavior changes; desktop
orchestration retains its complete AST with two compiler NOP additions. The new
transaction module owns segment publication. Startup entrypoints match; the deck
changes for readiness while the process guard, identity helper and CDJ pre-sign
hashes match. Comments, tests and docs cannot be reconstructed from old hashes.

Guarded installation held actual AppData ownership, checked exact bytes/epochs
before exclusive app moves, preserved the custom icon and passed the original
process guard. No actual-app termination, source replay or restoration was used.
Normal launch maps the new executable, Python and deck and shows Ready without
Cancel, with curated browser counts preserved. Initial runtime matched all 3,336
captured paths and 3,317 referenced records exactly. After startup, only the
canonical revision token and SoundCloud connection refresh timestamp advanced;
all other fields, referenced record bytes, permission/preference inventories and
icon bytes/attributes/mode remain equal. These deltas are separately recorded.
No live export or source edit was automated and no iPod connection was needed.

The exact previous app, duplicate candidate, packaging scratch and private
captures have been retired after independent runtime verification.

Current compact receipts and the human-readable comparison are under
`build/source-review/artwork-segmentation-current`. The installed package retains
its as-built provenance through the authorized source commit/push. Newly reported
device/UI issues and the requested next-session work are recorded in
[NEXT_SESSION](NEXT_SESSION.md); those reports are not fixed or accepted by this
release evidence. Sonny's live folder export was still running at wrap-up and was
left undisturbed; its completion and physical firmware acceptance remain unverified.
The requested usable-partial Cancel behavior and same-name CDJ replacement with
shared-song retention are also deferred in NEXT_SESSION; the installed build's
existing cancellation/replacement behavior is not claimed to satisfy them.
