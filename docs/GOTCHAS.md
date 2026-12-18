# Engineering gotchas

Concrete traps in the current SoundBox runtime. Read the
[runtime contracts](runtime-contracts.md) before state/source/device changes and
[player guide](PLAYER.md) before playback or waveform changes.

## Qt ownership and event ordering

- A `QThread.finished` signal precedes complete thread-local cleanup. Retain the
  captured worker through queued delivery, call its actual join, then retire it.
  `deleteLater`, a stopped timer or an expired wait is not a join.
- `TaskOwner` adopts before start, closes admission on stop and drains with Qt
  events alive. A callback must retire its own instance, not a newer field value.
- Parent ownership can retain closed image/dialog trees. Stop callbacks and drain
  their owners before deletion; check Python closed state before touching widgets.
- Dialog selection signals do not clear busy state. Retained contexts require
  source, selected identity, repository/Restore and lifecycle checks on activation.
- Signal delivery can reenter a controller. Recheck the command/owner after a
  signal or nested dialog before publishing the rest of an older result.
- Qt roles and enum wrappers are not plain integer/string contracts. Preserve
  typed roles, item identity and explicit selection masks instead of relying on
  accidental coercion or a stale `QTreeWidgetItem`.
- An application-wide input filter sees top-level `QWindow` mouse events before
  QWidget dispatch. Filtering by allowed QWidget ancestry at that stage can
  block otherwise permitted waveform gestures and controls. Let owned-window
  ingress reach widget dispatch, then enforce widget permissions. Calling a
  button's `click()` does not test this path. QTest QWindow events also bypass
  AppKit hit-testing on macOS; include native window delivery and real user
  confirmation before claiming physical mouse controls work.
- Device ownership lasts through joined finalization. Keep busy/attention state
  until the exact result and any real confirmation have retired.

## Prepared desktop interaction

Ordinary desktop pages, models and services prepare before interaction. Device
pages stay demand-driven. Avoid imports, filesystem scans, source queries,
full-library projections and image decoding in a gesture or row renderer.

- Complete selected artwork precedes Track Info's first frame. A placeholder
  followed by artwork pop-in is not equivalent readiness.
- Track Info captures opening raw values/catalogs and source/song/Restore owner.
  Newer selection or source publication cannot retarget its eventual save.
- Browser columns are keyed by field name, not hard-coded positions. Shared
  layouts must survive field removal, visual-header reorder and hidden columns.
- Title/Artist retain their existing text budgets. New metadata editors must not
  inherit blanket trimming/truncation; preserve exact Comments and native IDs.
- Key/Color/Rating controls carry raw tokens. A displayed musical alias or caption
  is not an ID lookup rule. Missing native IDs remain visible as their baseline.
- Inline drafts belong to source/song/field and occurrence, including editor type,
  cursor and newer-intent ownership. A failed save cannot look like source success.
- Sparse ACKs require detached painted inputs. An already-mutated Track can equal
  readback while the visible cached row is older. Global artist-context changes
  invalidate affected derivations beyond one selected row.
- Preserve duplicate playlist occurrences, current cell, multiple selection,
  filters, authored order and newer inline drafts during model replacement.
- My Tags is modeless. Dismissal must deliver the same outside browser gesture;
  a double click loads once. Escape/deactivation/shutdown close the panel.
- Sidebar folders expand without retargeting the active track view. Collection
  and smart playlists have their own default ordering; regular playlists retain
  authored occurrence order. Header sorting is presentation only.

## Timers and shared test windows

Unscoped single-shot callbacks can outlive window shutdown and C++ widget
deletion. Background preparation checks `_shutting_down` before library/service
access; stopping a periodic timer alone does not cancel an earlier single shot.
Test fixture teardown must complete shutdown, close visible editors/windows and
then delete them. Unhandled callback/thread/destructor exceptions fail the gate.

A single-shot timer need not be active while its work is already owned.
Waveform preparation stops the periodic timer during a pass and rearms it, or
queues the required rescan, from the joined completion callback.

A shared-window test that needs the idle rearm phase must first retire prior
queued passes and join their fixture worker while dispatching Qt events. Keep
strong scheduling/readiness assertions; do not replace them with sleeps that
merely hide unfinished work or clear a worker pointer without joining it.

Coalescing and backoff are separate. Repeated `changed`/`idle` signals must not
promote a native-open retry before its monotonic deadline. Debounced views still
need a source/generation fence when their queued callback executes.

## State and copied metadata

- `library.json` can be a record-backed manifest. `json.load` on that file is not a
  complete user snapshot. Use the state repository's logical/portable readers.
- Never construct `StateArea` to inspect a live publication: its constructor can
  recover. Use the actual injected owner and refuse pending recovery markers.
- Repository verification must read current selected canonical values. Comparing
  two stale RAM objects does not detect another completed canonical writer.
- Preserve key presence as well as value: absent and explicit NULL differ. Native
  booleans, integers, floats, strings, zero and empty switches are not interchangeable.
- `Track.source_metadata_raw` is separate from display text. Old caches with no
  raw cells cannot acquire eligibility from defaults. Source catalogs travel once
  per Library; selected catalog rows remain complete exact preconditions.
- Default and explicit selectors must both perform required cached eligibility
  validation. A selector choosing a profile is not evidence that its row fits it.
- Existing non-common-field profiles retain ambiguity refusal. Never silently
  choose a bare profile just because its file appears before another profile.
- Canonical ACK retires only the exact captured overlay leaf/edit token. Newer
  equal-text edits and unrelated state must survive.
- Receipt retry is not recapture. Keep operation IDs, seeds, timestamps, native
  predecessors and causal dependencies frozen through restart and failed ACK.
- A modern Artist save can causally normalize NULL AlbumID to an empty string.
  Its later Album request/no-op needs the explicit frozen causal proof; never
  coerce the original Save's NULL observation or accept foreign NULL→empty drift.
- Same-content permission replacement still changes its slot epoch. Revocation
  and first-use publication compare captured bytes, parents and lifecycle facts.

## Native database and protocol details

Read-only source observation is not native write authority. Native source workers
retain exact source identity, schema, DBID, profile, process and recovery guards.

- Strict rekordbox 6.x compatibility is a family check, not string equality with
  one reference patch. Unknown/mixed-major installations and version 7 refuse.
  Do not rename saved profile IDs or rewrite authority/journal versions.
- Namespaced permissions suppress legacy fallback once their domain/pair marker
  exists. An empty directory or missing payload is semantically meaningful.
- Load and parse the same bounded verified authority bytes. Returning a checked
  path and opening it later introduces a replacement race.
- Store construction and copied-source observation can acquire locks or recover.
  Preserve physical-source → permission mutex → canonical-area ordering; do not
  nest an independent source owner around an already owned writer accidentally.
- SQLite row factories/ORMs may normalize clocks or values. Protocol comparisons
  need the exact driver values, raw timestamp offsets, UUIDs and opaque columns.
- SQL `WHERE` can select a different cue index/order. Exact cue readback preserves
  table traversal plus explicit identity filtering, including equal-time Memory
  ordering/colors; sorted musical values alone do not prove identity.
- Grid and cue receipts have different revision proofs. Grid confirmation uses
  encoded AFTER rows and actual DAT/EXT hashes; do not invent cue-style fields.
- Artist retirement, Album bookkeeping and related-field assignment have distinct
  counter/clock laws. Shared roles and synced/opaque rows cannot be treated as
  disposable local actors. Never run global orphan cleanup.
- Trigger side effects and unqualified cascades are not ordinary field changes.
  Preserve schema qualification, SQL authorizers and actual connection behavior.
- DB-only cues do not need a valid grid companion and cannot rewrite one. Initial
  full analysis has independent zero-cue/format/lock prerequisites and scheduling.
- Cached proof reuse requires immutable request/authority/payload inputs plus
  every fresh guard that operation normally requires. Hash archived bytes before
  seeding a reconstruction proof; a later hash cannot bless an unchecked copy.

## File-provider and media acquisition

A matching digest proves captured bytes, not an arbitrary newer file's identity.
Require stable before/opened/closed/after epochs and canonical path ownership.
Use bounded retry, cancellation and captured local bytes for transformation.

- Reject nonregular audio both at the initial stat and on the opened descriptor.
  The canonical source opener uses nonblocking/no-follow flags so replacement by
  a pipe cannot wait for a peer before cancellation is reachable. Keep the stable
  four-epoch/digest proof and existing hydration retry; a changed regular file is
  still governed by that retry rather than an invented earlier conflict.
- Dataless placeholders are not missing files. Background preparation does not
  hydrate them just to verify a cache; playback/export/explicit reanalysis have
  their own intentional acquisition paths.
- Ctime-only cloud metadata changes can preserve a committed sync contract without
  renewing its original source proof. New/changed/relocated sources still verify.
- Preserve all native aliases when a shared source converts. Conversion and
  locator publication keep separate receipts but the original content identity.
- File conversion is not bare native registration. Do not INSERT a duplicate row
  or use a chooser to approximate an existing locator transaction.
- Source originals retained by conversion are user data. Do not delete them as
  diagnostics or replace a newer source with an older recovery copy.
- macOS can permit an exact rename into Trash while denying Trash enumeration or
  directory fsync. Use the existing exact-target/resource transaction; do not
  require broader Trash access or enumerate it to recover one known operation.
- Stream adapters must preserve decoding, short reads, buffer validation,
  cancellation and primary exceptions. Bypassing a wrapper's read transform is
  not a safe performance optimization.

## Artwork and cache freshness

- Prepared image results bind source/song/selection and artwork revision. Reject
  late images after changes; no decoder/Python work belongs in the first paint.
- Another legitimate publisher can advance shared artwork state. Obtain a detached
  current observation from the same owner, without constructing recovery state or
  rebalancing assignments merely to inspect drift.
- Cache default assignments are path-dependent. Preserve intermediate pure
  assignments and recheck current covers/manual blocks under the artwork lock.
- A valid record/checksum is not a complete source-byte or device-content proof.
  Selected section validation, background audit and source acquisition differ.
- Periodic waveform validation is reachable-track scoped. Globally removed songs
  cannot be republished by an in-flight cook; playlist-only removal keeps analysis.
- Color selection changes resident rendering. It must not recook audio or rewrite
  source/native analysis. Keep each waveform mode's distinct geometry and palette.
- Apply a saved accent icon through its existing macOS metadata path outside
  signed Contents. Preview/cancel and isolated runs must not mutate the installed
  app or re-sign it. FinderInfo/ResourceFork handling uses structured xattr argv.

## Device and export traps

- Mount paths, display names, iTunesDB DatabaseID and remembered model facts do not
  identify hardware. Use actual volume/session/physical identity and role guards.
- Rockbox USB serials are not Apple signing IDs. The portable identity text file
  supplies only a candidate: full current-catalog signature verification precedes
  writes. Apple connection enrollment runs on the owned inspection lane. It may
  atomically fill missing display details in a recognized same-ID file under
  byte/epoch/parent CAS; unknown fields and foreign/conflicting occupants survive.
  Saved details remain signature-gated display facts and must never enter the Mac
  cache as fresh observations. The immutable signing ID must not depend on
  media export history or incomplete unrelated recovery directories.
- `DeviceOperationCoordinator.current()` verifies the mount token, not active
  command ownership. Device fact publication also checks the exact active worker/
  command and freshly validates replacement library source boundaries.
- Discovery/polling is independent of playback. Generic USB has no idle catalog
  comparison; device ownership, not player state, suppresses competing work.
- Device tables have their own frames/layout. Never borrow library column widths,
  duplicate handling or selection tokens for a device catalog.
- Shared audio references may have byte-identical artwork at different cache
  filenames. Compare captured image contents, then retain image epochs/digests
  through preparation. Preserve genuine musical/artwork conflict refusal.
- An artwork offset identifies pixels only together with its ithmb filename.
  Format descriptors specify pixel sizes, not a mandatory first file. Pinned
  Clickwheel retained-art helpers assume `_1`; segmented preservation must use
  captured filename-aware reads. Filename digit growth also changes UTF-16
  padding and nested binary lengths. Full rendering must freeze existing output
  entities before rendering rather than adopt a newly appeared destination.
- Order-only plans preserve opaque native bytes. Renew comparison witnesses
  against their final rows/playlist IDs/titles before verifying readback; a broad
  renderer's witness hash is not the order writer's final catalog.
- Native/source correspondence and payload existence are different. A retained
  manifest may support normal Sync without walking/hashing all media.
- Explicit Repair may restore missing owned paths only after proving absence.
  Existing occupants, inaccessible paths and symlinks are not absence.
- Stock, Rockbox, dual and generic USB capabilities are separate. Do not approximate
  a dual transaction by invoking independent exporters against the same volume.
- Shared Apple media uses four-letter filenames. Dual exports select the verified
  Rockbox tagged-title viewer setting with exact configuration CAS and journaled
  readback/rollback; other firmware preferences and newer edits survive.
- Keep managed Rockbox playlist files at the expected top-level directory and
  preserve numbered filenames/order. Unknown firmware configuration lines survive;
  unsupported keys such as `sort playlists` must not create perpetual drift.
- Stock special indexes may have multiple native representations. Preserve their
  exact deletion/reference rules; do not equate a display name with ownership.
- User-created backups are not application scratch. Keep minimal in-flight
  rollback and compact receipts, not whole-device or media-tree copies.

## Hermetic checks and frozen packages

Set QStandardPaths test mode and disposable AppData before app creation. Stop or
replace actual discovery/provider entry points, not only their eventual timers.
Never let an offscreen test access real libraries, accounts, devices or Keychain.

- An explicit fixture DB path can still trigger pyrekordbox configuration discovery.
  Fixture readers must pin their synthetic provider/config and reject real roots.
- Prepared-version fixtures use the real source/epoch observation API. They do
  not remove gesture-time source guards or quietly inject an accepted factory.
- Preserve real default selector/service wiring assertions as those APIs evolve.
  Keep behavioral value/SQL/ACK/recovery oracles intact.
- Source SQL tests use disposable encrypted fixtures and compare unrelated state.
  Native component, source transaction, installed runtime and hardware validation
  are different claims. Do not substitute one for another.
- Frozen worker hooks run before Qt/desktop entry. A cache worker has no source
  authority; native-read bootstrap readiness is not a successful SQL preview.
- Build checks inspect actual PYZ code/startup order, signing, profile, source
  fingerprint, native binaries, notices and known private paths. Build-number
  overrides retain actual Git/uncommitted provenance and require a fresh build.
- Preserve zero-skip full-gate coverage and explicit focused scope. Never fix a
  failure by weakening an oracle, skipping a case or changing immutable inputs.

Entry points and focused checks are listed in the [engine](../soundbox/README.md),
[desktop](../desktop/README.md), [native](../native/README.md) and
[tooling](../scripts/README.md) folder guides.

## Profiling and runtime qualification

A cross-thread live-frame sampling diagnostic crashed its isolated Python 3.14.4
process in `mark_stacks` during GC. The cause is unconfirmed; this does not prove
an ordinary product defect, an introspection API misuse, or a sampler-only fault.
Do not repeat that diagnostic method or disable GC to obtain passing evidence.
Use finite ordinary workloads and primitive phase timings; qualify a patch-runtime
change separately and compare source performance under the same interpreter.

The personal requirements explicitly pin the Requests adapter and its dependencies.
A clean environment must retain that adapter's HTTP/decompression regressions;
an older environment's unlisted packages are not a reproducible dependency set.
