# Handoff before the December2 release replan

Historical source/install/validation evidence; current work and boundaries are in
[HANDOFF](../HANDOFF.md), [NEXT_SESSION](../NEXT_SESSION.md) and the
[current execution plan](../rc-beta-checklist.md). Old pending instructions and
completed action approvals grant no new work or replay scope.

# SoundBox — metadata integration, December2,2026

## Stop point and source/install identity

The guarded mixed metadata integration is installed and verified as personal189
at `/Applications/Soundbox.app`, following Sonny's explicit Install and reopen
approval. Source is uncommitted on `main`, revision
`96091501fcb26fa80befa39825258fdab7ce1191`, dirty=true. Current source fingerprint:
`df9ba3dc63ba6e0a86c6818bd3a9de28308b73caf0c95c39d0482e637c53467f`.
Installed executable SHA256:
`0df1f4e4e5145b07f516215332f50140310436350050ef7579e2ae999d7de101`.

Actual startup exposed two small corrections after the6903-test checkpoint:
retain the closed historical `retained-exact-native-row` proof shape without
resolving old diagnostic paths or granting absence/write authority; retry
Graveyard snapshot preparation/commit only after a newer same-owner canonical
revision, preserving source/Restore/repository/cancel fences. Current focused
checks pass169 offscreen cases (72 history/UI/core,28 presentation,49 state/backup,
20 shutdown) plus2 Cocoa first-frame cases. Lint,181-file engine types, layout/
links/instruction parity, signature/composition and isolated packaged native/
SQLCipher/ORM/AES checks pass. This is focused validation of those later fixes,
not a new full-tree pass. A complete gate remains required before commit/push or
wrap-up; nothing has been committed or pushed.

The corrected app is running with the native engine,3300 source tracks and86
playlists; startup has no errors and unnecessary preparation is zero. Existing
curation, all15 authorities, preferences and custom icon are retained. The16-row
Graveyard and534 history rows, including all5 legacy proof records, validate.
Normal source refresh added one artist-origin record without changing/removing
existing origins; ordinary quit saved the UI column preference. Disposable
provider metadata refreshed for the same account; private receipts distinguish
that permitted refresh from retained curation. General6.8.8 enrollment remains
closed. The sole186 rollback, copied install state/provider payloads, captures,
duplicate distributions and packaging scratch are retired after verification.
Only compact receipts remain under
`~/Library/Logs/Soundbox/install-personal189-20261203T023729Z/`.

Sonny also authorized tests using the current latest Turn Up song, conditional
on original-state restoration. That scoped test is complete below; no new test
or restoration is pending. It creates no general field authority or device scope.

The scoped December2 Turn Up native checkbox reference is complete and its
original musical fields, raw switch encoding, WAV and all three analysis files
are verified restored; canonical SoundBox curation and all unselected Content
rows stayed exact. Native revision/time/USN and registry bookkeeping advanced.
Normal native quit rewrote playlist XML bytes; playlist SQL stayed unchanged, and
XML byte equality is not claimed. Original UI layout/accessibility settings were
restored and rekordbox quit normally. Completed payloads/helpers and the shared
restoration backup are retired; only compact private receipts remain at
`turn-up-metadata-20261203T014016Z/{completion,restoration-verification}.json`.
No general authority was provisioned or historical authority changed.

That reference exposed uppercase native `ON` on an analysed105 local WAV,
distinct from the bare pilot's measured lowercase `on` to empty-string Off.
The source now presents both observed spellings as On while retaining exact
raw CAS, and refuses unmeasured ordinary On gestures before admission, including
an initially unchanged On queued after Off. Historical scalar pilot requests
retain their own reconstruction. Sanitized facts are in
`tests/fixtures/native-hot-cue-auto-load-analysed-688.json`; they grant no broader
writer profile. Its complete bare `./check.sh --render` passes6903 unique tests:
6818 offscreen in913.598s and85 Cocoa in85.922s, zero skips/expected failures and
exact phase reconciliation. All1181 frozen source/test/build inputs stayed exact;
lint,181-file engine types, layout/links/instruction parity, native builds,13 Rust
cases and243 pinned vendor sources pass. The12-track/zero-device render is
inspected and retired. Six extra native Cocoa metadata-editor checks pass in0.301s.
Turn Up follow-up checkpoint source SHA256:
`3e783efd2a5b0fd50c71252f897c8913461dd9a7a1486071f6a651483673122f`.
Compact receipt: `build/check/metadata-turnup-gate.json`. The earlier6896-test
gate below is a prior checkpoint. It produced the first signed189 candidate;
its source/privacy/module and isolated-runtime receipt remains at
`build/check/metadata-personal189-candidate.json`. The later corrective install
and current focused validation are recorded above; completed candidate payloads
and screenshots are retired.

The working branch is `main`. Published source/runtime checkpoint
`28531a5ebc58fb1cd6c20740189ef22d88b18461` contains the later source fixes and
bounded pilot protocols; its commit/remote evidence is in
`~/Library/Logs/Soundbox/wrapup-20261202-source/publication.json`.
The subsequent December2 readiness update changes only this handoff and
NEXT_SESSION; its publication is recorded as `publication-readiness.json` in that
same private root. That published readiness update retained its source/test/build
inputs and full gate; the current working tree below has changed since then.
[The beta checklist](../rc-beta-checklist.md) remains the single release queue;
[NEXT_SESSION](../NEXT_SESSION.md) gives the first next task. This is not beta release
closure or general6.8.8 enrollment.

The prior accepted personal186 had build revision
`ce9f4a43cd6102ebee55ebbf1a32f1419ec78984`, dirty=true. Executable SHA256:
`78cca2b3ae1ccb344977943051765433f79d3e580c41131d1bfd26f6ac646f03`.
Its recorded runtime fingerprint is
`51f9d71ef7ce0b23f533c95f7d551e3cd95ab0b7628d87f9fdd6c6cc0bfe5554`.
The accepted186 delivery/migration preserved the16-row Graveyard view and live
curation. Its temporary rollback is retired after the corrected189 acceptance;
do not restamp186 or repeat its completed migration/install.

## Completed source work

- December2 metadata integration: `metadata_fields` owns the14 raw/display
  contracts. Reader/helper/cache14 preserve exact Content cells and selected
  related UUIDs; complete Key/Color rows live once per Library. Historical cache
  widths stay readable without inventing native facts. Track Info detaches its
  opening raw/catalog facts, preserves NULL/zero/switch distinctions, and uses
  actual Key/Color IDs behind captions. Lyricist is editable for native sources.
- `metadata_save` and `desktop.metadata_save_controller` now admit complete mixed
  gestures on the existing FIFO/source lane through prepared field permissions
  or an explicit generated-store factory. Title/Artist resets, frozen raw origins, manual ownership and title
  shields stage with the entire gesture in one durable commit. All native
  requests freeze before any source SQL. Each exact readback ACK saves its cursor,
  successors, overlay tokens, curation pins and receipt retirement together.
  Failed storage replays the existing receipt; later equal-text/other-field
  drafts survive. Legacy queues/batches keep their own formats and semantics.
- `rekordbox_metadata_field_store` gives the12 measured expansion protocols and
  bounded bare-local ASCII Title/Artist semantics independently default-false
  authorities, typed CAS and separate journal/ACK/retirement formats. Sequence
  planning proves all remaining real requests before earlier SQL. Read-only
  transaction assertions also bind remaining no-ops and completed fields,
  including seeded related UUIDs; fresh ACK rechecks the completed prefix.
  A factory cannot redirect a Save to a same-ID database copy or another recovery
  owner. Changed Artist+Album composition, broader row/text profiles and actual
  exact-library permission enrollment stay guarded.
  This code grants no general6.8.8 activation or pilot replay permission.
- Production wiring now prepares independently accepted per-field permission
  availability for each exact verified Library, without IO during admission.
  Worker stores reload the permission and reject revoked/foreign/old/pilot formats.
  Pure Title/Artist keeps its legacy route without separate text permissions.
  Startup recovery discovers only each journal field's own permission and checks
  all distinct roots; a stale earlier DBID cannot mask a later pending root.
  A saved whole Save can identify a missing-permission root but cannot authorize
  recovery. That integration creates no permission file or source write;
  the separately scoped native reference and restoration are recorded above.
- Current area proof: the named `metadata` recovery suite passes882 cases in
  191.764s with zero skips. The198-case permission/source/reader/state/Quit cohort
  passes in76.989s. Subsequent35 legacy/complete-admission checks pass in0.768s
  after eliminating historical-permission IO during text planning; the in-flight
  verification-loss regression passes in0.974s. The11-case actual startup-recovery
  module passes in3.855s after bounded permission discovery. Generated helper
  UUID readback/cache evidence preserves source bytes and prior models exactly.
  Reports are under `build/check/`; these area results are not a full gate.
  Whole engine types (181 files), full pyflakes, layout/links/instruction parity
  and whitespace checks pass. The first complete offscreen run executed all6811
  cases: two workers passed; one older artwork test still expected the pre-change
  Info save signature. Its expectation now checks captured native facts across
  refresh while preserving its complete-cover/draft oracles;25 affected artwork/
  Info cases pass in1.583s. The subsequent complete bare `./check.sh --render`
  passes6896 unique tests:6811 offscreen in897.188s and85 Cocoa in85.010s, zero
  skips/expected failures, exact inventory reconciliation. Native builds,13 Rust
  cases,243 pinned CDJ sources and required offline fixtures pass. The isolated
  12-track/zero-device render is visually verified; its completed PNG is retired.
  Compact receipts: `metadata-core-gate.json` and `metadata-first-gate-result.json`
  under `build/check/`. Source SHA256:
  `31ba376fdf7a64a9a2e00b293a9eec944a86df4b6f0dead2140bfa8085d60616`.
  This metadata-core checkpoint is uninstalled; broader/native acceptance remains separate.
- META-017: Track Info callbacks fence the opening repository identity and
  repository/area generations before/after manual-artwork join. Same-song
  Restore/repository replacement refuses stale actions; ordinary saved revisions
  and complete prepared selected artwork remain usable. The17-case actual Cocoa
  editor/first-artwork cohort passes in0.947s. No foreground app control occurred.

- GAP-012/STATE-011: paired canonical/cache publication, verified refresh,
  explicit native ACK models and source selection, complete cold first frames,
  exact pre-delete pins and joined import/preference ownership. Unverified cache
  never supplies source truth or regenerates presentation authority.
- GAP-013: independently accepted tag-order startup recovery discovery and
  save/shutdown ownership. GAP-014: CLI incomplete/conflicted exports fail
  truthfully, omit unplayable M3U entries and preserve prior artifacts on cancel.
  Native-reader malformed responses invalidate and join
  their owned helper. Sidebar scroll tests use actual nonzero model ranges.
- GAP-003: mixed-smart confirmation/recovery and retained-clock ACK ownership.
  GAP-004/PREP-015: import identity, selected-file confirmation, local music/queue
  transfer, source-scoped analysis/conversion scheduling and foreign Quit custody.
  GAP-007: durable filter changes and rollback, preserving newer drafts.
- GAP-008/PREP-022: portable scoped historical Graveyard identities in ordinary
  backup/restore, bounded metadata-only capture and interrupted publication.
  This does not implement lossless native Restore.
- STATE-012: published manifest bytes prove private repository identity; changed
  or unavailable publication requires reload. Preserve later independent state.
- UI-009/GAP-009: native transport/EOF/gain ownership and actual short-tail/clip/
  envelope/newer-command cases; no cause is claimed for earlier callback failures.
- USB-026: Save Global My Settings preserves independent pending USB drafts.
  It adds no USB publication/admission scope.

Detailed dated cohorts, failed-attempt limits and compact receipt locations are
preserved in [the historical session record](../archive/handoff-2026-12-01-before-source-wrap.md).
These source fixes retain their separate installed/native/device acceptance.

## Completed6.8.8 baseline and exact metadata pilots

The installed rekordbox version is6.8.8.0308. The approved read-only baseline
matches the configured library/schema and preserved curation. All15 ordinary
historical authorities still name6.8.7.0303; none was restamped or activated for
6.8.8. Source writes in the completed pilot session used independently accepted frozen exact-pilot
capabilities, physical source identity and the actual shared writer/lock/journal.

Title/Artist passed their scoped writes and Sonny's native reopen acceptance.
All12 separately approved expansion fields then passed native references,
generated recovery, controlled source writes and automated native reopen/readback:
Album, Genre, Year, Release Date, Comments, DJ Play Count, Rating, Label, Color,
Hot Cue Auto Load, Key and Lyricist. Final counter383293/revision43. Every source
save matched independent complete-DB expectations and preserved unselected rows,
XML, the latest entire WAV container and portable SoundBox curation. Native UI
retagged RIFF metadata during reference edits; original PCM samples stayed exact.

These are bare-local measured profiles. Album/Genre/Label related-row rules are
independent; Genre creation with unrelated native cleanup is not admitted.
Rating uses native0–5 integers; Color raw IDs and Key catalog IDs remain distinct
from display names. Key8A/Am→9A/Em binds full actual catalog rows without changing
them. The bare Hot Cue Auto Load reference measured lowercase `on` to empty-string
Off only; Publish stayed intact. Its former ordinary On admission is now guarded.
Lyricist is direct ASCII text, preserving artist/composer roles and catalogs.
Other clearing, multiline/Unicode, analysed/synced/cloud, catalog-creation and
unmeasured envelopes remain guarded. Ordinary desktop admission/readback/ACK and
new-field editor integration are still unfinished.

Compact proof lives under
`~/Library/Logs/Soundbox/native-688-pilot-20261201/` and
`~/Library/Logs/Soundbox/native-688-metadata-expanded-20261201/`.
The latter `completion.json` indexes all12 accepted operation receipts. All
completed copied DB/XML/captures and temporary helpers are retired; no next field
baseline or pending shared pilot journal remains. Info splitter is restored to
its original global1395; custom browser columns are unchanged.
**Keep the registered `SoundBox 6.8.8 Pilot.wav` at its exact original private
pilot path. It is live registered source audio, not disposable log scratch.**
Never replay completed operations or recreate their deleted diagnostic copies.

## Validation and documentation

The published checkpoint's complete bare `./check.sh --render` passed **6757 unique tests**:6672
offscreen in843.495s and85 Cocoa/native in85.406s, zero skips/expected
failures, exact inventory reconciliation. The12-track/zero-device isolated
render is inspected. Lint,177-file engine types, native builds,13 Rust cases,
243 pinned vendor sources and required offline fixtures pass. All1115 frozen
source/test/build inputs remained exact at that checkpoint; final receipt is `final-gate.json`.
The current December2 metadata-core checkpoint has its separate6896-test full
gate above. Any later source changes need fresh appropriate validation and a
complete gate before publication/wrap-up.
Offscreen playback is unavailable by design; the separate Cocoa tests supply
actual native playback/drawable proof. This does not close GAP-015, certify
new native profiles/hardware or establish installed acceptance of this source.

Latest pilot-focused evidence before wrap-up:150 scalar/metadata-pilot recovery
cases pass in38.181s, zero skips, including real process exits for creation and
replacement, exact SQL/profile denial, receipt/predecessor tampering and preserved
catalog/role identities. The shared transaction engine has earlier242-case
recovery evidence. Focused results alone are not a whole-tree release result.

Source fingerprint for this gate cohort:
`c252eacbd9218f7cb28efbe3244cabba044892dcc91708294c9dadbf0ac53bb0`.
The private wrap-up root above contains frozen source/test/build inputs,
per-file documentation reviews, code reviews, final gate and publication receipts.
Documentation review covers161 files:78 current first-party full-content
reviews,30 historical archive scope/hazard reviews,39 pinned vendor integrity
checks,12 setup/build/lock references and2 bundled license-text integrity checks.
All56 installed dependency pins match. Final corrected deltas, local links and
instruction parity are checked. External-link, legal, upstream semantic and
hardware certification are not claimed; per-file depths/limits remain explicit.

## Next session and protected boundaries

Sonny wants sustained autonomous local implementation in the next session, with
small tested sections and progress updates instead of routine requests to keep
going. NEXT_SESSION supplies the first concrete slice, relevant code/tests and
the execution policy. Prepare a concrete proposal for any newly required live
scope while continuing independent authorized source work. This does not renew
the completed pilot's app-control delegation or change native/device authority.

Start with desktop editor/queue/raw-CAS/readback/ACK integration (META-014–020),
using generated libraries and existing recovery tests. Bind each field's raw
value and display codec, preserve newer same-field and unrelated drafts, and
validate/durably admit an entire mixed Save before source writes. Do not simply
widen Title/Artist enums or enable ordinary6.8.8 permissions from pilot success.

GAP-001/002 USB preservation remains open. Sonny approved helper-proposal
exploration only; no helper deployment, privileged mount or physical experiment
is approved. GAP-015 crash-prefix investigation remains explicitly skipped;
do not replay it or inspect its crash report unless Sonny reopens it. Passing
later tests do not establish the old failures' causes or repair that finding.

Recipient OS/RB versions are TBD. Sonny plans manual macOS26/27 and later RB7
tests. Friend uses USB/CDJ; full iPod/stock/Rockbox readiness remains required
separately. CDJ artwork display is user-confirmed; desktop native cover publishing
and broader firmware/version/recipient/release gates remain open. Rust stays
behind beta. No broader release-ready claim follows from this source checkpoint.

## Protected retention

Preserve live canonical `library.json` plus referenced `.state-records/`, curation,
original audio/conversions, immutable offline fixtures and unfinished recovery.
Keep the saved failed compressed-format conversion idle; never clear/retry it
merely to empty a queue. Keep `.venv` and active native/CDJ/check outputs. Completed
payload cleanup retains only compact receipts; no new rollback archive is created.

## December2 cleanup and development readiness

The needed-only cleanup retired189 audited generated targets totaling
12,784,923,254 logical bytes, including the old malloc recording, duplicate export
outputs, an aborted partial capture and compiler/type/bytecode caches. The earlier
leftover personal186 packaging copy (251,206,962 logical bytes) is also retired.
These are file-byte totals, not measured physical APFS gains. The original OS
crash reports and compact cause-unestablished GAP-015 evidence remain; no skipped
investigation or source/device operation was performed for cleanup.

All34 protected metadata scopes, eight binary/audio/report hashes,1115 tested
source/test/build inputs,161 reviewed document hashes and56 installed dependency
pins matched after cleanup. Required offline fixture preflight,243 pinned vendor
files and latest full6757 report reconciliation pass. The full suite was not
rerun for artifact deletion. Source/runtime fingerprint remains unchanged.
Compact audits, retirement and verification are under
`~/Library/Logs/Soundbox/cleanup-20261202-needed-only/`.

Readiness checks confirm retained Cargo/rustc1.99 and offline locked dependency
resolution for the production CDJ and fixture-adapter workspaces. Source binaries,
native outputs, required fixtures, .venv and current full reports remain ready.
Future builds regenerate retired compiler caches; no old payload restoration is
needed. Current frozen implementation proof can be reused while only these
handoff documents change; changed implementation needs its own affected checks
and the complete final gate before publication.

Publication transport: the earlier source push used the existing GitHub CLI
keyring credential over HTTPS because the SSH agent had no identity. Origin's
SSH configuration was preserved. Use the same authenticated repository with
per-command Git credential options when needed; do not print tokens, replace
global credentials or require SSH reconfiguration merely to publish.
