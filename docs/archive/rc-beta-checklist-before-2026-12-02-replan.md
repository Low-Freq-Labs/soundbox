# Archived release checklist — before the December2 replan

Historical requirements/evidence only. Its unchecked boxes do not measure unfinished
implementation. Its execution order, install state and old permissions are superseded
by the [current execution plan](../rc-beta-checklist.md) and [requirement ledger](../rc-beta-ledger.json).
Do not run its old next-context instructions or replay completed experiments.

# SoundBox full personal beta release checklist

This is the single execution checklist for the first private beta. Reconciled
December1–2,2026 with the installed186 handoff, source/action/write audits, the
6.8.8 update and Sonny's field/operation/device requirements. Supporting audits
retain reproductions and dated evidence; they do not form separate competing
release queues. An additional finding must receive a checklist ID or explicit
mapping to an existing item before it can be considered accounted for.

**Next context:** read HANDOFF and NEXT_SESSION, then continue ordinary desktop
metadata editor/queue/raw-CAS/readback/ACK integration (META-014–020). The6.8.8
read-only baseline, Title/Artist and all12 expansion pilots are complete; general
domain/profile enrollment remains guarded. GAP-012 renewal is source-implemented,
with later installed acceptance separate. Keep GAP-001/002 preservation blockers
visible alongside independent source work. The completed pilot's app-control
delegation has ended; Sonny wants work out of his foreground. No further native
experiment, device action or general authority activation follows from those
completed approvals. HANDOFF owns source/install identity and current evidence.

Requested November26,2026. Execution began after personal180 delivery; see the
[dated results](../rc-beta-results-2026-11-26.md). Unchecked work remains unproved.
Keep the complete personal build:
artwork discovery, account connections, artist tools, playback, prep and every
device function Sonny uses. The first recipient is one private beta tester.
General-user readiness means the installer and runtime work without Sonny's
username, paths, Keychain, saved curation, credentials or accepted authorities.

Read [HANDOFF](../HANDOFF.md) first for the actual source/build/install checkpoint.
The [next-session queue](../NEXT_SESSION.md) separates pending local installation,
validation blockers and independent acceptance. Current availability and signing/
install state belong in HANDOFF, not the earlier away-time plan.
Use this checklist alongside the [native feature inventory](../shared-library-audit-2026-11.md),
[critical findings](../critical-audit-2026-11.md), [runtime contracts](../runtime-contracts.md)
and [test workflow](../test-release-gate.md). Existing unresolved findings are work,
even if a complete automated gate passes. Do not rerun old private repair helpers.

## Outcome, scope and evidence

### November30 scope clarification and version change

The first friend will use USB/CDJ and has no iPod. Keep the complete personal
feature set and finish iPod/stock/Rockbox readiness with separate local evidence;
the friend's USB test cannot certify iPod firmware. Their exact macOS and
rekordbox versions remain unknown. On December1 Sonny confirmed they remain TBD
and that he will manually test macOS26 and27. Discover actual tester versions
rather than infer support from that planned matrix.

Sonny updated rekordbox6 before the earlier6 baseline was closed. Read-only
Info.plist inspection now confirms **6.8.8.0308** at
`/Applications/rekordbox 6/rekordbox.app`. Preserve prior6.8.7 results as historical
evidence; continue from6.8.8 without requiring a downgrade. The approved December1
read-only baseline matches preserved curation and all15 old schema/library scopes;
the MASTER_PLAYLIST3.0.0 companion and retained failed conversion were inspected
without source mutation. General per-domain activation remains unverified;
old authorities still name6.8.7.0303. Exact-pilot results follow. Do not restamp them. Close the
current6 lane before Sonny performs the planned7 migration/test.
The generated bare-local ASCII title/artist pilot passed its two scoped source
writes, independent whole-DB mutation checks and Sonny's native reopen check on
December1. General metadata/profile/domain activation remains separate. HANDOFF
records the later125-case affected recovery proof,173-file engine types and
completed-payload cleanup; the registered pilot audio stays preserved.
The separately approved expansion begins with Album. Native creation and local
replacement references preserve other tracks, curation, XML and exact audio
samples; their complete affected rows match the separate Album planner. Generated
recovery checks now pass139 affected cases, including real process interruptions.
The frozen Album source save passed independent complete-DB expectations and
automated native reopen, with the entire audio container/XML/curation preserved.
Genre replacement and Year integer saves also passed their independently measured
protocols, recovery checks and controlled source/native reopen. The latest
affected selection passes164 cases; completed full payloads are retired.
Complete Release Date replacement also passed native references,179 affected
recovery cases and controlled source/native reopen. Its completed payloads are
retired. Comments creation/replacement and its source/native reopen also pass,
with194 affected recovery checks. DJ Play Count also passes its bounded scalar
source/native acceptance and68 scalar/pilot recovery checks. Rating also passes
its separate star-integer source/native acceptance and82 scalar/pilot checks.
Label creation/replacement and controlled source/native reopen also pass, with242
affected recovery checks. Color also passes exact native catalog selection and
source/native acceptance, with99 scalar/pilot checks.
Hot Cue Auto Load also passes its lowercase-on to empty-string Off source/native acceptance
and115 scalar/pilot checks. Manual Key also passes exact catalog selection and
source/native acceptance with132 scalar/pilot checks plus four strengthened/
additional Key cases. Lyricist also passes its direct-text source/native acceptance
and150 scalar/pilot recovery checks, completing all12 approved expansion fields.
This does not close the missing desktop editor/queue/ACK integration finding or
grant general6.8.8 activation. HANDOFF owns exact evidence and retention.

Sonny requires complete functionality within SoundBox's chosen feature families.
Every field in his28-entry rekordbox column-menu screenshot must have an explicit
disposition: actual version-specific RB editability, SB editor or dedicated
operation, native persistence, and applicable export/readback. The column menu
alone proves visibility, not editability. Missing controls do not remove an
otherwise editable field from scope. Technical facts must remain truthful; path
changes use relink/conversion semantics rather than arbitrary text overwrites.
See the [field and operation audit](../shared-library-audit-2026-11.md#november30-field-and-operation-completeness).

For each offered family, inventory create/edit/rename/delete/move/reorder,
assign/unassign and single/bulk operations where applicable, plus clear/reset,
failure/retry/restart and source-switch behavior. Track missing implementations
separately from implemented operations awaiting acceptance. A normal offered
workflow must not require reopening rekordbox to finish an omitted operation;
manual native reopen remains an acceptance step. This does not add unrelated
rekordbox product families that Sonny deliberately left out.

- [ ] RC-009 Complete the screenshot field matrix against actual6.8.8, including manual Key, Lyricist, Message and Publish Track Information; distinguish metadata editors, dedicated operations and verified read-only facts.
- [ ] RC-010 Complete the operation matrix for every offered family, including category/tag management, smart-rule editing and cue properties; record any genuine RB limitations before promising unsupported category/loop operations.
- [ ] RC-011 Close every missing implementation and required native/USB/device acceptance row; a local override, enabled control or synthetic test alone cannot close functionality.

Every checkbox is open unless checked with a dated result and exact build/input
identity. A supported feature is complete only when its real persistence target
is correct after normal quit/reopen. A local overlay, exporter-only correction,
rejected unsupported write or copied-DB test alone does not establish native
rekordbox acceptance. Test refusals too; they do not substitute for implementing
an existing offered capability.

Use these result states: PASS, FAIL, NOT RUN, BLOCKED with reason. Also distinguish
**missing implementation**, **implemented with scoped evidence**, and
**acceptance pending**. An unchecked release item can contain already-fixed
subcases; inspect the disposition below before changing code or repeating tests.
Record whether
evidence is pure/generated, copied database, packaged app, manual native reopen,
live network or physical hardware. No status carries automatically between versions,
libraries, source identities or build candidates. New fixes get focused meaningful
regressions and the relevant integration/recovery checks; the final frozen RC gets
the complete bare gate once. Do not broaden fixture permissions to make tests pass.

- [ ] RC-001 Inventory every visible action, context menu, shortcut, Settings control and background service in the personal build; map each to one owner and checklist section.
- [x] RC-002 Record source commit/fingerprint, app executable/signature/profile/build, installer hash, OS/chip and exact rekordbox version for every acceptance run. November26 lane A baseline: [identity and limits](../rc-beta-results-2026-11-26.md#lane-a-baseline); repeat for later runs.
- [ ] RC-003 Record initial track, playlist, folder, tag, cue, grid and artwork counts plus source-bound musical identities; compare identities/content, not counts alone.
- [x] RC-004 Preserve current effective curation before refreshing native data; never restore an older whole-library snapshot over newer edits. November26 personal180 delivery: [fresh capture, paired plan and preservation](../rc-beta-results-2026-11-26.md#completed-local-delivery-with-rc-boundaries); later runs retain this obligation.
- [ ] RC-005 Build a defect ledger with reproduction, severity, affected versions, test gap, fix commit and fresh retest; close findings with evidence rather than moving them out of scope.
- [ ] RC-006 Separate existing implemented functions, existing functions with persistence gaps, and entirely new product ideas; finish the first two before the private beta.
- [ ] RC-007 Agree performance budgets from repeatable baseline measurements before optimization; keep correctness and complete first-frame readiness as independent gates.
- [ ] RC-008 Keep actual app input, rekordbox upgrades/reopens and destructive/device steps user-operated and explicitly scoped; planning is not permission to erase or replay devices.
- [ ] RC-012 Reconcile every open row and deferred review lead in the supporting audits to a checklist ID, with exact source/build/version, implementation status, required evidence and remaining work. Preserve source-fixed subcases rather than reproducing historical defects as if still unfixed.

### Reconciled evidence already available

| Evidence | Actual status and remaining boundary |
| --- | --- |
| Personal186 local delivery | Installed and user-accepted, with complete6375-case gate, package/isolation, guarded migration/install and preservation evidence in HANDOFF. This closes that local delivery; the future beta RC still needs its own frozen-tree gate and artifact. |
| Legacy Graveyard migration |520 display receipts added while preserving originals/missing raw paths; current fresh/cached/unverified16-row views agree. Verified-refresh, canonical ACK and fresh source-selection pairing are source-implemented (GAP-012); final validation/runtime acceptance remain separate, with186 unchanged. No replay of retired migration helpers. |
| Rekordbox update | Installed6.8.8.0308 and current read-only library/schema/queue baseline verified; exact Title/Artist plus12-field pilots accepted. General domains/enrollment, remaining profiles and old pending-work execution still need separate acceptance (VER-001/004/005/010). |
| CDJ hardware | November27 user report: CDJ-3000 layout, waveforms and loaded cues work. November30 user report: SB-exported artwork displays correctly on CDJs. Model/build/firmware/filesystem for the latter were not supplied; do not merge the reports into an invented exact artifact/device matrix. |
| Physical TEST-2 | Dated generated FAT32/exFAT export, settings, shared-song/delete, cancellation/reconnect and failure tests exist. Known late-arrival CDJ loss cases remain failures; physical media tests are distinct from player firmware and real-library acceptance. |
| Existing source fixes | Folder confirmation, scoped Fix Links refusal/durability, independent conversion/locator startup recovery, import/modal/save failures, local Restore, artwork menu ownership and several playback controls have regression coverage. The GAP dispositions below retain unclosed sibling/feature/native boundaries. |
| Installer | App-only packaging, scanner, preflight and update-check implementation exist. Actual clean-account quarantined download, first install and update remain unperformed acceptance. |

See [dated RC results](../rc-beta-results-2026-11-26.md),
[physical evidence](../usb-physical-results-2026-11-26.md) and HANDOFF for exact
receipts. This table does not certify a new candidate or automatically close
all variants of an item.

## Test order and version matrix

The November26 baseline reported `6.8.7.0303` from its Info.plist; the installed
version is now **6.8.8.0308**, observed November30. On November26,
AlphaTheta lists6.8.8, released November19, as a PRO DJ LINK security update.
The6.8.7 notes describe LINK EXPORT security;6.8.6 fixed a Device Library Plus
folder-move issue. Do not assume the offered6 update adds CDJ-3000X support.
[Official6 release notes](https://rekordbox.com/en/support/releasenote/page/4/).

At the November26 review the official7 download was7.2.20, released November19. Recheck when
execution starts. CDJ-3000X support first appears in7.2.2; Device Library Plus was
renamed OneLibrary in7.2.5. AlphaTheta's current OneLibrary export guide targets
7.2.11 or later and requires matching the two USB libraries.
[Current download](https://rekordbox.com/en/download/),
[7 release history](https://rekordbox.com/en/support/releasenote/page/2/),
[OneLibrary guide](https://cdn.rekordbox.com/files/20260317132052/OneLibrary-Compatible-USB-Device-Export-.pdf).

| Lane | Required purpose | Acceptance boundary |
| --- | --- | --- |
| A: prior6.8.7.0303 | Retain the pre-update functionality and acceptance evidence | Historical exact-library/domain scope; lane was not fully closed before update |
| B: installed6.8.8.0308, verified November30 | Current baseline and exact metadata pilots accepted; finish general domain/profile and USB comparisons | General activation and remaining acceptance pending; no old authority restamping |
| C: latest7;7.2.20 observed November26 | Existing6-library migration plus every write and export | Recheck offered version, app/schema/version and recovery acceptance |
| D: brand-new6 and7 libraries | Prove setup and every feature without Sonny's history | Independently created identities, empty and populated libraries |
| E: clean Mac account/recipient | Install, first launch, credentials, updates and full personal workflows | No developer tooling or Sonny state required |
| F: physical targets | Friend: USB/CDJ; local: full iPod/stock/Rockbox/dual readiness | Generated catalogs never certify firmware behavior; friend has no iPod |

- [ ] VER-001 Preserve lane A evidence and establish the current6.8.8 baseline; record actual installed version, selected database location and relevant companion formats. The update preceded lane A closure; never claim the old lane complete.
- [ ] VER-002 Establish a user-owned rollback/export backup before native version migration; keep this distinct from SoundBox's bounded transaction recovery and no whole-iPod-backup policy.
- [ ] VER-003 Use dedicated acceptance libraries/media with distinguishable names and IDs; avoid destructive experiments on the curated production collection.
- [ ] VER-004 Record6.8.8 first native open and schema/row/companion/version differences before SoundBox writes. Installation is user-reported and Info.plist6.8.8.0308 verified November30; remaining acceptance is open.
- [ ] VER-005 Repeat every writer domain on6.8.8, including crash/retry and native reopen, rather than testing only database reads.
- [ ] VER-006 Compare preserved6.8.7 reference exports where available with fresh controlled6.8.8 and SoundBox exports: both catalogs, analysis, artwork, order and settings on disposable targets. Do not reinstall/downgrade or invent missing old-version evidence.
- [ ] VER-007 Install7 only after the6 baseline is closed; observe the actual migration and whether6/7 share or copy the selected library. Do not assume isolation or downgrade safety.
- [ ] VER-008 Test7 on both a migrated6 library and a natively created7 library; compare identities, clocks, row states, XML and companion data.
- [ ] VER-009 Handle6 and7 installed together: current installed-version discovery refuses mixed versions; bind compatibility to the selected native source without guessing or requiring one app to be uninstalled.
- [ ] VER-010 Test old pending jobs/recovery after a patch/major upgrade: reconcile or refuse actionably; never execute an old request against a changed unaccepted profile.
- [ ] VER-011 Test returning to an already accepted source after selecting another version/library; preserve its own queue and curation without borrowing authority.
- [ ] VER-012 Pin supported chip/OS/version claims to observed lanes; the first Apple Silicon tester is not proof of an Intel or arbitrary future-version package.

## Current native-write completion map

### Every screenshot field

All28 names are accounted for below. Verify actual RB6.8.8 editability and
allowed/blank states before implementing or declaring a field read-only by
design; a visible RB column is not proof of editing permission. Each editable
field needs its own real editor/dedicated operation, native save, failure/retry,
restart/native reopen and applicable USB representation. The current source
findings are evidence, not6.8.8 acceptance.

| Screenshot field | Current route / remaining task | Checklist mapping |
| --- | --- | --- |
| Track Title | Inline/Info and native protocol exist; fresh version/provenance/reopen proof | META-001–018, VER-005 |
| Artist | Inline/Info and native related-row protocol exist; fresh version/provenance/reopen proof | META-001–018, VER-005 |
| Art | Exported CDJ display user-confirmed; desktop native publisher/lifecycle missing | ART-018–032 |
| BPM | Dedicated loaded-track grid editor; Track Info read-only; broader profiles open | PREP-003–007 |
| Key | Existing-catalog pilot accepted; guarded local ID editor/queue/ACK implemented; enrollment/broader profiles open | META-019 |
| Time | Source/audio fact; verify truthful display rather than arbitrary duration edits | RC-009, UI-004/008/009 |
| Format | Source/file fact; conversion is a separate operation | RC-009, PREP-013 |
| Bitrate | Source/audio fact; verify source/native/export display | RC-009, PREP-005–007 |
| Genre | Guarded local protocol/complete-Save path implemented; enrollment/broader profiles open | META-014–018 |
| Date Added | Verify actual editability and distinct native date meaning | META-021 |
| Album | Guarded local related-row/complete-Save path implemented; reuse/clear/broader profiles and enrollment open | META-014–018 |
| Year | Guarded local native Save path implemented; enrollment/reopen/broader profiles open | META-014–018 |
| Release Date | Guarded local complete-date Save path implemented; partial/blank states and enrollment open | META-014–018 |
| Comments | Guarded local native Save path implemented; enrollment/reopen/broader profiles open | META-014–018 |
| DJ Play Count | Guarded local native Save path implemented; enrollment/reopen/broader profiles open | META-014–018 |
| Rating | Guarded local native Save path implemented; enrollment/reopen/broader profiles open | META-014–018 |
| Label | Guarded local related-row/complete-Save path implemented; reuse/clear/broader profiles and enrollment open | META-014–018 |
| Color | Guarded local native Save path implemented; enrollment/reopen/broader profiles open | META-014–018 |
| Message | Display-only DeliveryComment; verify RB editing and finish its native semantics | META-020 |
| Hot Cue Auto Load | Guarded bare Off Save path implemented; separate analysed105 native uppercase On reference recorded; independent On/analysed profiles and enrollment open; distinct from My Settings | META-014–018, USB-018 |
| Publish Track Information | Display-only DeliveryControl; complete verified native editor/semantics | META-020 |
| Size | Source/audio fact; accurate original/converted identities | RC-009, PREP-013 |
| Date Created | Verify actual editability and distinct native date meaning | META-021 |
| Sample Rate | Source/audio fact; compare actual/native/converted facts | RC-009, PREP-005–007/013 |
| Bit Depth | Source/audio fact; compare actual/native/converted facts | RC-009, PREP-005–007/013 |
| Location | Dedicated controlled relink/locator flow; not free text | PREP-013–018 |
| My Tag | Dedicated assignment/management; complete category/move/deletion operations | ORG-001–004/016 |
| Lyricist | Bare ASCII pilot accepted; guarded local editor/queue/ACK implemented; broader text profiles/enrollment open | META-020 |

Installed186 still has its historical native metadata behavior. The uninstalled
December2 source now supplies complete mixed Save admission, frozen requests,
typed native readback/ACK and exact older-overlay retirement through prepared per-field
permissions or an explicit generated-store factory. Title/Artist curation, raw origins, reset values and title
shields join that one transaction. Reader/helper/cache14 preserve native cells,
selected related UUIDs and complete Key/Color rows; native controls send actual
catalog IDs and detach opening facts. No source permission follows from a codec,
cache or enabled control.

The independently default-off ordinary field store composes measured12 expansion
protocols plus bounded Title/Artist semantics on the shared source transaction.
It plans the complete remaining sequence and asserts remaining no-ops/completed
fields before real SQL. ACK checks the completed raw/name/catalog/seeded-UUID
prefix too. Generated regressions cover stale last fields, source-copy redirection,
canonical storage failures, newer drafts, exact receipt replay and journal loss.
HANDOFF owns current focused/recovery counts; none is a full release gate.

Actual exact-library6.8.8 permission enrollment and native reopen/restart acceptance and independently measured broader row/text/clear/reuse
profiles remain open. Changed Artist+Album is explicitly guarded. Message/Publish
Track Information remain display-only pending verified native semantics. Do not
mark META-014–020 complete from the guarded candidate or pilot success.

### Every offered feature family

Inventory every applicable operation, single/bulk behavior and clear/reset.
These rows retain the intentionally chosen product scope while completing it;
verified RB limitations must remain explicit.

| Family | Required completion | Checklist mapping |
| --- | --- | --- |
| Metadata/cleanup/artist aliases | Edit/reset, Clean/Keep, credits, merge/unmerge and native persistence without losing later manual choices | META, WRITE, ART-025 |
| My Tags | Assign/unassign, leaf/category management, rename/order/move where RB permits, historical/synced delete | ORG-001–004/016 |
| Ordinary playlists/folders | Create/rename/delete, nested moves/sibling order, append/remove and exact duplicate occurrence order | ORG-007–015 |
| Smart playlists | Create, existing-rule edit, name/move/order/delete and lossless exclusion semantics | ORG-005/006/009/014 |
| Hot/Memory cues | Add/edit/move/delete, names/colors, preserve imported loop data; inventory actual loop-operation scope | PREP-001/002/004, UI-010 |
| Grid/BPM/key/analysis | Manual correction/reset/lock behavior, reanalysis and all offered codec/profile persistence | META-019, PREP-003–009 |
| Artwork/artist pictures | Discover/choose/fetch/remove/review/undo/defaults/exclusions, native covers and independent device derivatives | ART |
| Import/conversion/Fix Links | File/folder/multi-import, exact registration/dependencies, original-preserving conversion and usable safe relink | PREP-010–018, GAP-004/005 |
| Collection/Graveyard | Distinct hide/remove/delete scopes, honest saves, source-bound history, lossless native Restore and maintained startup presentation | PREP-019–023, STATE-003/006/011, GAP-002/008/012 |
| USB/CDJ | Configure/export/overwrite/delete/eject, folder selection, all offered settings/browse/search controls, correct catalogs/readback and safe recovery | USB, GAP-001/014 |
| Stock iPod/Rockbox/dual | Export/Sync/delete/order/artwork/playback and supported codec/firmware/recovery operations; local readiness remains required | IPOD |
| Playback/browser/shortcuts | Every enabled transport/layout/gesture/action, complete first frames, duplicate navigation and concurrent work | UI |
| Settings/accounts/backup/updates | Every registered setting and connection action, portable saves/restores, privacy and clean-user install/update | STATE, INSTALL, ART-003/025, RC-001 |

### Native implementation versus acceptance

"Existing accepted scope" below means the implementation has a separately
accepted domain for Sonny's prior6.8.7 exact library/profile. It is not6.8.8,
blanket6/7 or another user's library acceptance. Read the linked inventory for
exact envelope restrictions and the November30 field/operation additions.

| Function family | Starting point | Required RC closure |
| --- | --- | --- |
| Title/Artist, cleanup, aliases, reset | Exact-library v5; new grouped readback/ACK candidate | Whole fresh-library workload, all manual provenance,6 patch/7/recipient acceptance |
| Broader Track Info | Native protocols missing for several offered fields | Complete album/genre/year/date/comments/count/rating/label/color/autoload, manual Key, Lyricist and verified editable Message/Publish controls |
| Curated track cover | Local cache/export works; native ImagePath/image publisher missing | Native counterpart and image lifecycle, preserving originals and manual priority |
| My Tags | Assignment/leaf create/rename/order and narrow local deletion accepted | Category management and cross-category moves where RB permits, historical/synced envelopes, queue/admission/recovery and native reopen |
| Smart playlists | Tag ANY creation and separately admitted name/order/move/delete | Existing-rule edits, older/synced deletions and exclusion representation |
| Ordinary playlists/folders | CRUD, membership, node order/moves, exact occurrence order | Every destructive confirmation, duplicate case and late callback |
| Hot/Memory cues | DB-only add/delete and initial-analysis ordering scopes | Cue name/color/move editing, synced deletion, cue-first/later-analysis preservation and codec/version matrix; inventory loop operation scope |
| Grid/manual BPM | Independently admitted profiles | Lock/codec/companion coverage and native/device persistence |
| Analysis/key/waveform | Initial narrow WAV/CBR MP3 profiles | Existing-analysis replacement, wider supported codecs and gain where offered |
| Import/registration/conversion/relink | Separate stores and authority domains | Identity rebinding, failure/restart and source-switch gaps |
| Collection removal/Graveyard | Accepted native-and-disk scope; other paths incomplete | Lossless native Restore, source-bound history and save-failure truth |

## Every-write contract and efficiency audit

Create one write ledger covering production call sites, not just SQL stores.
For each row record trigger → intended durable target → queue/controller → lock
and transaction owner → exact mutation → readback → canonical ACK → recovery
retirement. Include failures before and after each boundary. Reuse cohesive
infrastructure, while keeping authority-specific SQL and device recovery separate.

Existing optimization evidence is a baseline, not an RC-wide performance pass:
the same39-field original-copy workload fell59.568→28.551 seconds, while verified
native baseline work still took20.523 seconds. A separate generated2,400-field
end-to-end workload completed in214.254 seconds. Different DB sizes make those
per-field rates non-interchangeable; neither is a full original-library timing.
Prioritize proving which repeated baseline work can safely be shared under one
exact owned lease, rather than promising instantaneous durable commits or merely
hiding the wait. See [measured limits](../performance-audit.md).

The November30 read-helper failure fix is scoped evidence for WRITE-013/015/019:
malformed replies invalidate the owned helper before further use, while valid
error details and Library inputs survive. Four new regressions and64 affected
backend checks pass; broader release/version/recipient acceptance remains open.
See [the finding](../critical-audit-2026-11.md#read-helper-error-handling--november30).

- [ ] WRITE-001 Inventory `rekordbox_*_store.py`, tag/smart writers, conversion/removal/locator stores, native transactions and every actual controller caller.
- [ ] WRITE-002 Inventory canonical state/record publication, preferences, aliases, imports, artwork originals/index/review/defaults, caches, account metadata, Keychain and updater downloads.
- [ ] WRITE-003 Inventory CDJ, stock iPod, Rockbox/dual, settings, copy/conversion, delete/Trash, backup/restore and every rollback/cleanup primitive.
- [ ] WRITE-004 Prove a repeated accepted no-op does not write the DB, native clock, artwork, unchanged media or complete canonical state unnecessarily.
- [ ] WRITE-005 Measure admission, queue wait, fresh guards, baseline/capture, native SQL, readback, ACK and retirement separately; report p50/p95/max with byte/syscall/transaction counts.
- [ ] WRITE-006 Audit repeated full-library scans, cipher derivation, snapshot copies, digesting, JSON encoding, repeated fsync and complete cache rebuilds; retain only work justified by a concrete correctness boundary.
- [ ] WRITE-007 Keep required durable intentions, freshness, native transaction/journal and exact readback; optimize redundant work instead of removing atomicity wholesale.
- [ ] WRITE-008 Reuse proof only within its exact exclusive ownership/epoch scope; an old successful check or unchanged filename is not freshness.
- [ ] WRITE-009 Verify small edits scale with affected records wherever possible, without silently changing complete musical/recovery invariants.
- [ ] WRITE-010 Keep disk/network/native operations and expensive derivation off the GUI thread; measure continuous scrolling, inline typing and cue response during every bulk write family.
- [ ] WRITE-011 Test rapid same-object edits, multiple-object edits and mixed domains; older ACKs must preserve later accepted choices and selection/drafts.
- [ ] WRITE-012 Prove fair scheduling: a large cleanup/artwork/analysis backlog cannot starve a user tag, playlist, cue or explicit export.
- [ ] WRITE-013 Test storage full, permission loss, read-only source, process crash, canceled worker, changed native DB, replaced parent and unknown journal at every meaningful phase.
- [ ] WRITE-014 After DB commit but canonical ACK failure, restart replays the receipt without duplicating the native mutation or losing the intention.
- [ ] WRITE-015 Retry/discard must leave an actionable state and resolve dependent work; Quit/export must not wait forever on an impossible queue.
- [ ] WRITE-016 Test latest-value coalescing only before native request capture; captured requests/receipts retain immutable identity and causal order.
- [ ] WRITE-017 Test main app/rekordbox/rekordboxAgent/process-lock coexistence; never silently write while a foreign writer owns the source.
- [ ] WRITE-018 Bind every operation to selected source/library/native ID/UUID/path and relevant companion epochs; reused numeric IDs and source A→B→A must not leak work.
- [ ] WRITE-019 Test cancel, source switch, Restore and normal Quit with each accepted worker; join ownership before reporting finished or reusing its resources.
- [ ] WRITE-020 Cleanup removes only exact owned completed recovery. Unknown/foreign occupants and interrupted operations survive for reconciliation; no whole-device backups.
- [ ] WRITE-021 Publish before/after performance evidence on identical inputs and hardware, including failures and residual cost; never call pure planning a thousands-of-writes benchmark.
- [ ] WRITE-022 Retain compact receipts after completion; retire copied databases, full state snapshots, captures and duplicate packages after their acceptance purpose ends.
- [ ] WRITE-023 Compare complete schema/table/opaque-column state and DB/XML/analysis consistency against an independent expected mutation for each writer, including clock/counter/tombstone sequence and every unselected row.
- [ ] WRITE-024 Measure complete usable startup on fixed cold/warm inputs against the existing1500ms proxy target and agreed interaction budgets. Personal186's observed3.637s warm launch is not a target pass or matched improvement; optimize justified costs while preserving complete first frames and exact state.

## Rekordbox6: titles, artists and Track Info

- [ ] META-001 Run complete original-backup planning and an independent comparison against the current manually curated library; distinguish intentional manual choices from derivable cleanup rules.
- [ ] META-002 Run the complete thousands-of-fields durable native workload on an owned acceptance copy, then manually reopen its designated native library; the prior39-field and2,400-field generated runs do not replace this.
- [ ] META-003 Verify Title and Artist together before/after/restart; cleaning one must not destroy evidence needed to derive the other.
- [ ] META-004 Preserve Whiplash-style featured credits in Title; direct collaboration stays in Artist. Cover feat/ft/featuring, brackets, punctuation, multiple guests and genuine names containing those strings.
- [ ] META-005 Cover original/remix/flip/edit/bootleg/VIP/version/live-set identities; do not replace the actual editor with the original artist or erase meaningful title punctuation.
- [ ] META-006 Verify majority constituent spelling across solo and collaborations, one vote per song, manual values first, explicit aliases strongest; preserve order/separators and ambiguous group identities.
- [ ] META-007 Test tie behavior, changing majority, alias merge/unmerge, collaboration-only artists, non-Latin names, diacritics, NFC/NFD and case-sensitive brand names.
- [ ] META-008 Cover reverse `Title - Artist`, missing artist, literal Unknown Artist versus empty native artist, filenames and descriptor suffixes without per-song hardcoding.
- [ ] META-009 Verify Keep Original prevents automatic changes in browser, Artists, player labels, queries, migrations and all exports while explicit edits still persist.
- [ ] META-010 Verify Clean/Keep choice is exact-library-bound, persisted before startup work, maintained through restart and separate from artwork opt-in.
- [ ] META-011 Verify cleanup rules/drop words/aliases create durable paired successor plans without reverting newer manual edits or repeatedly requeueing fulfilled work.
- [ ] META-012 Test blank-field reset, edit→ACK→reset, failed admission, retry, dirty native refresh and interrupted migration with both modes.
- [ ] META-013 Validate inline click-away, Enter/Escape/Tab/Backtab, sorted/filtered rows, multi-selection and rapid edits in Collection, playlists and Artists under a real Cocoa session.
- [ ] META-014 Complete native protocols for each offered Track Info field: album, genre, year, release date, comments, play count, rating, label, color and hot-cue autoload; inventory any other actual controls.
- [ ] META-015 For related artist/album/label rows, prove reuse/create/deduplication, native counters/tombstones and exact unselected-row preservation; avoid dangling relations.
- [ ] META-016 Reopen Track Info after save and restart both apps; compare native values and related rows, not only SoundBox's display overlay.
- [ ] META-017 Test stale dialogs after selection/source/Restore change, concurrent inline edits and save failure; show success only after durable acceptance.
- [ ] META-018 Validate album/cloud/streaming row-state restrictions separately; existing field support must not be inferred from generic SQL access.
- [ ] META-019 Implement independent manual musical-key correction; initial analysis-derived KeyID does not supply the missing editor or native profile.
- [ ] META-020 Complete Lyricist and verified editable Message/Publish Track Information controls with their own native semantics; keep publish metadata independent of SoundBox's automatic-network opt-in.
- [ ] META-021 Verify Date Added/Date Created meaning and actual RB editability; resolve the reader's shared DateCreated mapping only against independent version-specific evidence.

## Rekordbox6: tags, playlists and folders

- [ ] ORG-001 Assign/unassign single and many tags across single/multiple tracks; reopen rekordbox and verify smart membership.
- [ ] ORG-002 Create, rename and reorder categories/tags, including literal ampersands, Unicode, duplicate-looking names, empty categories and long labels.
- [ ] ORG-003 Move the same tag repeatedly and several tags quickly without waiting for save; queue projection and pointer/selection stay stable through older ACKs.
- [ ] ORG-004 Test tag delete for newly created/local, older and synced records; preserve surviving siblings/assignments and implement missing offered envelopes.
- [ ] ORG-005 Create tag-derived ANY/OR smart playlists; verify exact native rules, destination normalization, membership and restart.
- [ ] ORG-006 Inventory and complete offered existing smart-rule edits, older/synced smart deletion and intelligent-list exclusion behavior.
- [ ] ORG-007 Create/rename/delete ordinary playlists and nested folders, including same-name siblings and mixed ordinary/smart children.
- [ ] ORG-008 Capture the complete confirmed folder-delete subtree before the dialog; children added while confirmation is open cannot be silently deleted.
- [ ] ORG-009 Reorder siblings and move ordinary/smart nodes across parents; test before/after/inside collapsed folders, root, cycles and mixed history states.
- [ ] ORG-010 Append/remove/reorder exact playlist occurrences, including duplicate songs and repeated object identities; compare native order and tombstone/clock behavior.
- [ ] ORG-011 Rapid track moves, tag operations and playlist edits retain newer projected order while background saves run.
- [ ] ORG-012 Test drag/drop from Collection, Artists, other playlists, folders and imported files; revalidate the actual destination after asynchronous expansion.
- [ ] ORG-013 Close legacy-adoption races: a delayed folder expansion or old open menu cannot create a hidden local-only organization after native adoption.
- [ ] ORG-014 Resolve retained smart-membership exclusion migration inputs explicitly; never silently substitute a broader tag removal.
- [ ] ORG-015 Verify selected/exported playlist changes become pending exactly once and accepted completion preserves later edits.
- [ ] ORG-016 Complete category management and cross-category tag movement where RB permits them. Current leaf rename/reorder does not supply category editing; current native order explicitly rejects cross-category moves.

## Rekordbox6: cues, grid, analysis, import and deletion

- [ ] PREP-001 Add/edit/move/delete Hot and Memory cues, names/colors/loops where offered; verify native DB and DAT/EXT/2EX companion effects after native reopen.
- [ ] PREP-002 Cover local versus synced cue deletion and cue-first→later-analysis preservation; complete the remaining offered profiles.
- [ ] PREP-003 Test manual BPM, grid origin, phase shift, double/half tempo, reset and locked grids without changing unrelated cues/analysis.
- [ ] PREP-004 Verify immediate usable cue overlays and complete waveform/audio readiness while selected preparation and native saves finish.
- [ ] PREP-005 Analyze and reanalyze every UI-supported local codec/profile; track initial versus replacement separately, with key/BPM/grid/waveform and gain where offered.
- [ ] PREP-006 Expand accepted persistence beyond initial narrow WAV/CBR MP3 wherever the existing app offers broader analysis; VBR, AIFF, AAC/ALAC/FLAC need their own results.
- [ ] PREP-007 Cover missing/corrupt/stale companions, very short audio, long sets, unusual sample rates/channels/bit depths, silence and analysis cancellation.
- [ ] PREP-008 Scope analysis completion memo to library/native identity/result; source B cannot inherit source A's local-only completion.
- [ ] PREP-009 Eliminate whole beat-array GUI admission/ACK serialization for large pending grids with an exact sparse protocol and full lifecycle proof.
- [ ] PREP-010 Import single/many files and folders with mixed supported/missing/unreadable entries; stage validation so an error cannot leave unsaved partial imports.
- [ ] PREP-011 Register exact imported identities once, preserve existing originals, append memberships and publish initial analysis in correct dependency order.
- [ ] PREP-012 Edit metadata/cues/tags before registration completes; test Retry and Discard without orphaned dependent queues or unfinishable Quit.
- [ ] PREP-013 Conversion preserves original audio and updates exact native locator, logical binding, pending intentions and provenance atomically; captured requests remain immutable.
- [ ] PREP-014 Verify conversion/locator-only authorities are independently discovered at startup and unfinished operations recover without another domain being present.
- [ ] PREP-015 Source policy is implemented: exact-library scheduling/discovery/retry, current native/media departure drain, unchanged parked foreign work and source-bound verified Quit custody. Foreign original/WAVE-output conflicts retain attention. HANDOFF owns focused/Cocoa/recovery evidence; full gate and installed/native acceptance remain.
- [ ] PREP-016 Fix Links must require actual matching audio identity; known-size mismatch is not acceptable even with only one filename candidate.
- [ ] PREP-017 Incomplete/capped/permission-failed relink inventories cannot assert uniqueness; report incomplete search and keep uncertain items unresolved.
- [ ] PREP-018 Late relink results cannot replace a newer accepted path, source or Restore generation; persist exact rebind before success.
- [ ] PREP-019 Verify Collection hide, playlist removal, native removal and confirmed Collection-and-disk deletion have distinct scope and honest durable outcomes.
- [ ] PREP-020 Deletion retains other playlist/native/media references and original conversions; shared files, aliases and hard links cannot be removed by logical-song deduplication.
- [ ] PREP-021 Complete lossless native Restore where offered: identity, playlists/tags/cues/analysis/art/history and audio return without adopting a foreign row or file.
- [ ] PREP-022 Full backup/restore now includes validated source-scoped historical identity records in an empty destination, including ZIP/folder/library.json and absent native-row controls. Same-scope conflicts refuse without overwriting current history; original paths/proof stay bound. HANDOFF owns focused/recovery evidence; broader installed/native/source-roundtrip acceptance remains.
- [ ] PREP-023 Inject save/Trash/rename failure: no success toast or dependent prep after failure; rollback never overwrites newly arrived unrelated audio.
- [ ] PREP-024 Complete cue name/color/position editing rather than treating the current add/delete-only planner as full cue support. Verify slot/loop operations against the chosen Hot/Memory feature scope and preserve existing imported loop data.

## Artwork accuracy, scraping performance and persistence

Artwork is a required part of this private beta. Optimize the full pipeline:
eligibility → query construction → connection/likes index → search/extraction →
candidate scoring → image download/decode → owned selection → original/index
publication → thumbnail/display → native/device derivative. A fast wrong cover is
a failure. Local artwork, artist pictures and fallback images are separate kinds
of ownership, not interchangeable successful track matches.

- [ ] ART-001 Trace every automatic and explicit entry point, including title/artist-edit retries, source-exclusion configuration, startup, resume, context Fetch, URL, picker and Rescan.
- [ ] ART-002 Verify fresh default OFF, opt-in ON and legacy preserved setting; automatic OFF prevents all automatic network admissions while explicit user Fetch/Rescan still works.
- [ ] ART-003 Test without an account, with the tester's own new account/credentials, expired token, revoked Keychain item and canceled credential prompt; never ship Sonny's connection data.
- [ ] ART-004 Build a reviewed diverse query corpus: exact originals, same-title different artists, features versus collabs, edits/remixes/VIPs, live sets, obscure uploads and unknown artists.
- [ ] ART-005 Record expected cover/provenance or expected abstention independently of the scoring implementation; review both false positives and missed covers.
- [ ] ART-006 Verify cleaned title and majority artist queries preserve editor/featured context and do not send filename garbage or trusted personal aliases from another user.
- [ ] ART-007 Test likes-first, original uploader, editor uploader, reposts, compilation/profile/default photos, excluded uploaders and ambiguous low-confidence matches.
- [ ] ART-008 Inspect query expansion and candidate rescoring cost; reuse normalized title/artist/signatures and avoid repeatedly extracting/downloading the same accepted candidate.
- [ ] ART-009 Measure cold and warm1/100/1,000+ track batches: useful covers/minute, requests per song, network wait versus CPU, cache hit rate, disk bytes, p95 latency and UI heartbeat.
- [ ] ART-010 Count search/extractor/image/likes refresh requests separately; a warm no-op must not repeat network work for already fulfilled unchanged selections.
- [ ] ART-011 Add bounded in-flight deduplication/caching only after identity-aware keys/invalidation are specified; a source change or manual removal must not be hidden by a stale cached result.
- [ ] ART-012 Reuse immutable account/likes/search observations within their valid scope; test refresh age, account change, title/artist change and exclusion change.
- [ ] ART-013 Benchmark bounded concurrency and connection reuse against serial behavior; obey provider limits/backoff and preserve manual work priority without starting unbounded workers.
- [ ] ART-014 Verify explicit deadlines/cancel checkpoints across DNS/connect/read/extractor/subrequests; socket timeout alone is not proof of a hard operation deadline.
- [ ] ART-015 Cover offline, captive portal,401/403/404/429/5xx, throttled/never-ending responses, redirects, TLS errors and partial bodies without retry storms or GUI blocking.
- [ ] ART-016 Bound response bytes, decoded pixels and image dimensions; test malicious/broken/unsupported images, misleading content types, EXIF orientation and corrupt downloads.
- [ ] ART-017 Negative/retry caches distinguish true no match from temporary outage/rate limit; restart/reconnect must retry appropriately without permanent false absence.
- [ ] ART-018 Manual image, explicit URL and sticky Remove win over every late single/bulk/default/profile result, even after source A→B→A or Restore.
- [ ] ART-019 Exact source/song/repository generation and latest per-target token are rechecked after worker join before any art/index/canonical mutation.
- [ ] ART-020 Test simultaneous manual edits and background batches; preserve newer choices, names, exclusions, sticky blocks and unrelated artists/tracks.
- [ ] ART-021 Distinguish real track cover, artist avatar, fallback/default photo and generic SB placeholder in cache and exports; Turn Up-style manual cover must never turn into fallback on Sync.
- [ ] ART-022 Original selected image remains canonical and reusable; decode/resize thumbnails once per meaningful key/size/DPR and cache derivatives without damaging originals.
- [ ] ART-023 Complete selected artwork before Track Info's first frame; verify no blank→pop-in or source-crossed image while scrolling and editing.
- [ ] ART-024 Review cover picker candidates, URL paste, preview, selection, retry, cancel and keyboard behavior with source/provider failures.
- [ ] ART-025 Artist Pictures upload/rename/delete/default pool/assignment and merge/unmerge retain independent source ownership and truthful native admission/save outcomes.
- [ ] ART-026 Bulk art saves use sparse bounded durable transactions rather than a full manifest rewrite per result; measure fsync/index/canonical work and preserve failed prefixes.
- [ ] ART-027 Test full disk, index save failure, original publication failure and thumbnail failure; keep the previous accepted image and exact retry ownership.
- [ ] ART-028 Stop/cancel/normal Quit/restart/source switch/Restore join all artwork owners and reject every late result without discarding accepted progress.
- [ ] ART-029 Compare artwork/cache/preference counts across app update; unchanged art does not trigger a full rescan or mass fetch.
- [ ] ART-030 Inventory and complete curated native rekordbox cover publishing, including ImagePath/related metadata, bounded file lifecycle and normal native reopen; exporter-only art is insufficient for a native-cover claim.
- [ ] ART-031 Verify track/artist art and provenance in canonical backup/restore; never embed service credentials in backup, logs or exported metadata.
- [ ] ART-032 Measure stock fixed-size model thumbnails, CDJ derivatives and Rockbox art independently; verify exact pixels/encoding/offsets/links and physical quick loading. November30: Sonny confirms SB-exported artwork displays correctly on CDJs; [scoped user result](../usb-physical-results-2026-11-26.md#separate-user-reported-cdj-artwork-result--november30). Other profiles/measurements remain separate.
- [ ] ART-033 Add deterministic network-server/provider fixtures and meaningful end-to-end GUI/controller tests for uncovered boundaries, then run a small consented live-service corpus with reviewed matches.
- [ ] ART-034 Determine whether an unrelated theme/column preference save incorrectly invalidates an accepted manual artwork request through the ordinary repository generation; preserve intended restore/source fences without discarding compatible work.
- [ ] ART-035 Define and test turning automatic artwork OFF during an active automatic pass: stop new automatic admissions and handle in-flight work predictably while preserving independently requested manual work.
- [ ] ART-036 Profile existing per-song pacing (`ArtFillWorker.DELAY = 1.6`) and bounded provider operations separately from useful download time; optimize justified redundancy/concurrency without blindly removing rate control.
- [ ] ART-037 Verify stock artwork capacity and actionable refusal at the current256,000,000-byte per-ithmb limit. Multi-file segmentation beyond the cap is future implementation; complete it if the supported pilot workload requires it, without presenting refusal as successful large-library export.

## Generic USB/CDJ and iPod-as-USB

- [ ] USB-001 Treat iPod USB exactly like a generic USB: actual volume name/type, explicit Export/Delete, independent choices and never automatic Sync/idle catalog comparison.
- [ ] USB-002 New unconfigured USB offers Configure; Not now is quiet for that attachment, reconnect offers again, and existing catalogs open unchanged.
- [ ] USB-003 Export-dialog behavior: exactly one target auto-selected;2+ require user selection; support explicit multiple selections and changing/removing targets while open.
- [ ] USB-004 Every applicable role-specific tab shows its actual content after eject/replug/type changes: USB Overview/Playlists/Category/Sort/Column/Color/My Settings, and stock Songs where offered. Playlist frame/order matches familiar stock layout.
- [ ] USB-005 Selected-device eject navigates to a surviving neighbor; shared stock/USB roles retain physical busy/mount ownership and cannot eject a replacement at the same path.
- [ ] USB-006 Export fresh small and thousands-track playlists to FAT32 and exFAT; compare actual both-catalog members/order/metadata and analysis paths, not just media files.
- [ ] USB-007 Complete the explicitly deferred fresh90-song SONNY.AIF export to SONNY USB; use its retained partial-media proof and only a fresh specifically scoped reset if needed.
- [ ] USB-008 Existing-playlist export asks named Overwrite; cancel writes nothing, acceptance changes only selected targets and preserves unselected catalogs/media.
- [ ] USB-009 Verify repeated songs/shared playlists/source aliases reuse appropriate media and never export duplicate audio accidentally.
- [ ] USB-010 Test NFC/NFD, non-ASCII, case/trailing-dot/space, FAT-equivalent names, collisions and long names; resolve equivalent spellings without admitting links or aliases.
- [ ] USB-011 Compare first export, unchanged overwrite, metadata/art-only overwrite, one-addition, reorder and delete; unchanged audio should not be re-read/copied without a necessary proof.
- [ ] USB-012 Throughput profile fast USB-C versus SONNY USB; separate device transfer limit from metadata syscalls, hashing, analysis/rendering and blocking UI stages.
- [ ] USB-013 Byte/filename progress advances during large files and states the actual phase; completion is joined success, not an arbitrary early100%.
- [ ] USB-014 Cancel at planning, source wait, large copy, catalog publication and cleanup; no false success, lost unselected data or silent recovery leftovers.
- [ ] USB-015 Full device, unplug, read-only remount, changed volume identity, foreign file arrival and late catalog changes preserve correct recovery and originals.
- [ ] USB-016 Replace vacancy-check→replacing-rename races with exact ownership/no-replace publication; rollback cannot overwrite a concurrently arriving unrelated file.
- [ ] USB-017 Delete selected playlists quickly, prune only unreferenced owned media/art/analysis and preserve external playlists, references and user files.
- [ ] USB-018 Validate direct USB edits and explicit Save to Global / Load Global across supported models without substituting another device's unknown bytes/defaults. The retained `_import_usb_my_settings` backend has no offered caller; it is not an accepted UI action.
- [ ] USB-019 Reopen exported USBs in current6.8.8 and later7, comparing both Device Library and OneLibrary/Device Library Plus after export, overwrite and deletion. Use retained6.8.7 reference evidence where available; do not reinstall/downgrade to reconstruct it.
- [ ] USB-020 Perform physical player checks on actual target firmware: playlist order, artwork, cue/loop/grid/key, waveforms, search/sort, settings and playback near beginning/end.
- [ ] USB-021 Validate CDJ-3000X/OneLibrary separately from legacy player support; latest desktop rekordbox compatibility does not certify the generated USB library.
- [ ] USB-022 Verify generic-USB initialization/export/delete never touches stock iTunesDB, iPod_Control or the other logical role's selection/state.
- [ ] USB-023 Verify the existing Reformat USB entry in Overview and the generic USB context menu across the remaining acceptance lanes. The initial missing-entry snapshot was superseded by personal182; the Overview flow has recorded user/readback acceptance. Further tests require a dedicated expendable generic target with exact identity/partition/filesystem confirmation, cancellation/failure and subsequent Configure/export; never use stock/dual by label alone. No new UI entry is requested.
- [ ] USB-024 Reconcile the recorded FAT32 empty-to-allocated `write_verified_range` identity failure against current source; add positive generated FAT32 write/readback and exact-entity controls before changing pre/post-allocation identity semantics. A private reproduction is not an integrated fix.
- [ ] USB-025 Recheck the engine/legacy CLI absent export-root creation-to-first-pin race; prove exclusive creation/first ownership and preserve an arriving foreign root. Keep desktop pre-existing-root guards and unprivileged filesystem support distinct.
- [ ] USB-026 Global saves now preserve pending USB My Settings choices, with77 affected checks/seven Cocoa cases and independent USB/Global values. Failed-ACK→newer-return-to-baseline→Retry already retains each visible publication; no ownership rewrite was needed. Complete remaining promotion/failure/Restore/source/mount and installed acceptance before closing the family.

## Stock iPod, Rockbox and dual

- [ ] IPOD-001 Test actual supported Video/Classic firmware/database/checksum/mount profiles; remembered model names must not grant writes.
- [ ] IPOD-002 First selected export, no-op Sync, one-addition/removal/reorder, metadata-only and artwork-only Sync preserve correct song/native identities.
- [ ] IPOD-003 Successful Sync returns both primary buttons to Export when no accepted pending work remains; newer edits stay Sync and omitted unsupported sources do not stay falsely dirty.
- [ ] IPOD-004 Already-linked playlist selected for Export uses incremental Sync; new-playlist Export batches exact linked pending work in one captured operation.
- [ ] IPOD-005 Unchanged playlists and known unchanged rejected sources are not repeatedly hydrated/read; inspect long-set and WAV header fallback paths with byte/open telemetry.
- [ ] IPOD-006 Validate each advertised source codec per destination; stock omissions and Rockbox-supported WAVs remain separate truthful profiles.
- [ ] IPOD-007 Repeat Sync, shared membership, interrupted retry and proven aliases of the same source identity must reuse media appropriately. Preserve distinct canonical-source identities/curation even when their audio bytes match; do not merge different files by digest alone.
- [ ] IPOD-008 Manual Turn Up-style cover survives export/Sync/reconnect; model-specific artwork has correct dimensions/encoding/offsets and fast physical display.
- [ ] IPOD-009 Delete one/many playlists quickly without retained-pixel compaction or unrelated media backup; shared music/artwork stays referenced correctly.
- [ ] IPOD-010 Preserve foreign files/catalog references during failure compensation; an acknowledged copied file is not always safe to unlink after an external catalog adopts it.
- [ ] IPOD-011 Test Play Counts/playback sidecars, external iTunes changes, disconnect/remount, late source edits and no-op shadow acceptance without false pending status.
- [ ] IPOD-012 Validate cancellation and recovery before/after inner stock commit and outer dual failure; restore/reconcile disposable shadow truth without destructive guesswork. Measure bounded reconciliation after late inner rollback so stale shadow cannot certify a later no-op/Sync.
- [ ] IPOD-013 Rockbox selected export/append adoption/order/artwork/playlist paths/reconnect/delete behave as offered on actual firmware. Preserve user-owned config.cfg and database_*.tcd; Sync does not configure firmware or require database auto-update.
- [ ] IPOD-014 Dual stock/Rockbox single-copy operations preserve both destinations, independent codec/art policy and exact one physical ownership lane.
- [ ] IPOD-015 No full iPod backups or idle whole-media scans; bounded current-operation recovery retires only after verified success/rollback.
- [ ] IPOD-016 Verify physical iPod playback and artwork after eject/reconnect/reboot, including very large capacity libraries and free-space/art-slot limits.
- [ ] IPOD-017 Resolve advertised stock codec support versus new-copy admission, including AAC/ALAC/AIFF where offered; separately settle retained dual promotion. Record unsupported/unoffered formats truthfully rather than treating device hardware capability as implemented writer support.
- [ ] IPOD-018 Reconcile zero-explicit-link artwork lookup for modern624-byte MHIT records against current production; verify correct artwork identity/fallback and preserve foreign/shared image references. The recorded private39-case candidate is not an integrated fix or firmware acceptance.

## Playback, waveform, browsing and daily workflow

- [ ] UI-001 Fresh and Reset appearance uses white accent/readable lettering/reference columns; existing saved user colors, columns and shortcuts remain intact.
- [ ] UI-002 Format stays beside the overlay scrollbar; BPM decimals fit at native font/DPR, and narrow/wide windows preserve readable fixed columns.
- [ ] UI-003 Collection/Artists/regular/smart/custom/device views preserve multi-selection, exact duplicate occurrence, sort/filter, scroll anchor and drafts during background publication.
- [ ] UI-004 Selection/load prepares the correct artwork/waveforms/audio together; no early incomplete first frame or older track pop-in.
- [ ] UI-005 Load/Info/context actions operate on the visible active view and current source, including filtered Artists and USB rows.
- [ ] UI-006 Late USB load cannot replace a newer Collection load; late decoder/manifest/errors cannot alter a newer track or Play/Pause/Stop/seek/cue intent.
- [ ] UI-007 Test every enabled player layout (current UI:1 Player), enabled audio devices, device loss, Bluetooth/sample-rate changes and app activation/deactivation. Verify disabled layout choices remain unavailable; unoffered multi-deck layouts are a separate product decision.
- [ ] UI-008 Play/Pause/Stop, seeking/scrub, first-beat positioning, loop behavior where offered, previous/next and EOF/autoplay work with duplicate occurrences and source changes. Existing loop data must survive even when an editor is unoffered.
- [ ] UI-009 Verify very short remaining tails, exact EOF and sub-start-threshold clips end once rather than waiting silently; include immediate seek/retry controls.
- [ ] UI-010 Hot/Memory/Session CUE momentary holds release on key-up, modal entry, source change, deactivation and shortcut recorder; no stuck playback/cue.
- [ ] UI-011 Test every editable shortcut/modifier conflict, press/release ordering and macOS accent-entry behavior; right/middle waveform clicks cannot act as left seek/zoom gestures.
- [ ] UI-012 Verify BLUE/RGB/3BAND, main/mini, zoom/LOD/beat grid, smooth motion and selected previews against approved references; keep existing RGB behavior.
- [ ] UI-013 Continue browsing, playing and editing during thousands of metadata/artwork/analysis writes and device transfers; record worst input/paint/audio gaps.
- [ ] UI-014 Review all dialogs for meaningful error/retry/cancel and stale selection safety; routine completion remains quiet and errors never imply an unsaved success.
- [ ] UI-015 Normal Quit with every active worker drains or retains actionable durable recovery, terminates helpers and does not lose later preferences.
- [ ] UI-016 Reconcile deferred same-device USB scroll restoration against newer user gestures; same `_view_key` alone cannot authorize overriding later scroll. Separately measure `_remember_view` tree walks and whole device-state copies while preserving selection/scroll/drafts and complete first frames.
- [ ] UI-017 Measure peak/resident memory and worker retirement across long sets, rapid repeated loads and analysis while browsing/playing; establish a realistic memory budget and preserve the newest complete load without accumulating obsolete PCM/waveforms/results.

## State, backup/restore and account isolation

- [ ] STATE-001 Canonical manifest plus referenced records materialize into an exact portable snapshot; missing/tampered/foreign records fail before any restoration.
- [ ] STATE-002 Small preference/curation changes update sparse records without whole-library rewrites; failed save retains exact previous state and honest UI status.
- [ ] STATE-003 Full backup/restore round-trips art originals/provenance/defaults, historical Graveyard identities, organization, pending jobs and provider namespaces into a different empty root.
- [ ] STATE-004 Restore drains directory import, artwork, analysis, native/device and preference owners; no old-generation callback publishes afterward.
- [ ] STATE-005 Interrupted `.state-transaction` recovery and retired-record cleanup preserve both generations until verified resolution; malformed recovery never triggers a guessed sweep.
- [ ] STATE-006 Source switching partitions all curation, history and pending domains using exact library/native identity; same IDs and same paths alone are insufficient.
- [ ] STATE-007 Second app instance/process helpers respect the shared lock; stale/foreign locks produce an actionable outcome without silent takeover.
- [ ] STATE-008 Test application update, OS restart, network-volume loss, permissions/full disk and shutdown while saves finish; no false success or auto-reset of existing curation.
- [ ] STATE-009 Account credentials stay in the recipient's Keychain; logs/backup/package never contain tokens, private likes metadata or Sonny's personal data.
- [ ] STATE-010 Exercise encrypted backup password/cancel/wrong-password/corrupt-archive paths, versioned restore and manual backup location selection without partial overwrite or credentials in diagnostic output.
- [ ] STATE-011 Maintain the exact saved Graveyard presentation after verified source changes and durable history/binding/import ACKs. Coordinate receipt/cache publication and crash recovery through the canonical lane with source/repository/Restore/newer-intention fences; cover unrelated additions, source round trips, failure/retry and Quit. Never regenerate authority from unverified cache (GAP-012).
- [ ] STATE-012 Engine-only post-publication replacement is reproduced on disposable state and source-fixed with exact stable byte/identity adoption, stale private-proof invalidation and reload before more saves, including backup recovery and record retirement. HANDOFF owns focused/recovery evidence; full gate remains. This establishes no ordinary two-app failure beyond the existing instance lock.

## Clean-user portability, installer and updates

- [ ] INSTALL-001 Scan shipped production code/assets/config/defaults for machine/user paths, library IDs, app versions, device names, API credentials and personal allowlists; classify developer-only references separately.
- [ ] INSTALL-002 Actual new Mac account has no Python, .venv, Rust/Xcode, repository checkout, shell configuration, SoundBox AppData, trusted local certificate or saved Keychain items.
- [ ] INSTALL-003 Download the exact app-only Apple Silicon installer through the link the tester will use, with real browser quarantine; verify bytes match the reviewed receipt.
- [ ] INSTALL-004 Install and first-open via the ordinary manual Privacy & Security flow; record precise short instructions. No security-disabling commands, quarantine stripping or developer-path requirements.
- [ ] INSTALL-005 Verify the fresh three pages: discover/choose library, clear Clean/Keep consequences/examples, independent artwork option OFF; no developer jargon or long confusing choices.
- [ ] INSTALL-006 Empty/missing/moved/read-only/external/nonstandard library paths and access denials are recoverable; cancel makes no accidental source/artwork change.
- [ ] INSTALL-007 General-user native admission is a real supported path, not a copied Sonny authority or permanent disabled cleanup checkbox; validate each offered domain against that user's exact library/version. Define supported version/schema enrollment so ordinary users do not need developer-written permission JSON.
- [ ] INSTALL-008 Clean and Keep, artwork ON/OFF and account connected/unconnected all reach usable correct state with complete existing features.
- [ ] INSTALL-009 Test thousands-track first launch and progressive durable processing; progress/pause/resume/errors are understandable and normal use stays responsive.
- [ ] INSTALL-010 Package includes all personal modules/dependencies/native helpers/licenses/resources needed for offline launch, artwork and selected exports; no feature is removed for this pilot.
- [ ] INSTALL-011 Inspect the full shipped closure, architecture/minimum OS, framework links, runtime code provenance, private fixture absence and absence of embedded recipient/Sonny state.
- [ ] INSTALL-012 Verify app-only replacement retains curation, settings, artwork, credentials, original media/conversions and unfinished recovery; no obsolete bundled code survives an upgrade.
- [ ] INSTALL-013 Installer refuses when app/native helper is running or the target identity is uncertain; never kills/starts real apps or installs onto an unrelated volume.
- [ ] INSTALL-014 Check for Updates uses the exact official personal channel, correct numeric build and stable asset URL; test current/newer/older/reordered/invalid/missing/rate-limited/offline responses.
- [ ] INSTALL-015 Download/install a newer RC and relaunch in the clean account; first-launch setup does not repeat, no full re-clean/re-art run occurs, and all curation stays exact.
- [ ] INSTALL-016 Verify the existing shared GitHub link serves the intended version across updates; private-beta artifact delivery must not accidentally become an unreviewed broader release.
- [ ] INSTALL-017 Confirm uninstall/reinstall leaves user data recoverable, and a new account cannot read/use another account's library authority or credentials.
- [ ] INSTALL-018 Give the friend build ID, download/open/update steps, expected first-run work, a concise feature test script and a privacy-conscious way to return failures/logs.
- [ ] INSTALL-019 Test a different username/home, spaces/non-ASCII paths, standard account, missing network share, renamed external drive and denied removable-volume access; actionable choices replace developer-path assumptions.
- [ ] INSTALL-020 Complete the actual private-recipient dependency/service/license and renderer-source distribution review in release-boundaries before packaging/sharing. Keep personal-beta signing scope explicit; do not imply a general public/notarized release from one accepted friend artifact.

## Confirmed defects to reconcile before RC

The critical ledger contains reproduced failures, not merely speculative leads.
Re-read current code before fixing; some rows are explicitly Delivered. The
remaining rows below must get an updated disposition, regression and retest.
No existing full-gate pass by itself closes them.

- [ ] GAP-001 Foreign file overwrite during CDJ publication/recovery; stock rollback deleting a foreign replacement or newly referenced acknowledged copy.
- [ ] GAP-002 Removal rollback overwriting unrelated arriving audio; exact no-replace/claim-and-verify ownership for all sibling primitives.
- [ ] GAP-003 Folder Delete absorbing unconfirmed new descendants; ordinary and smart subtree envelopes.
- [ ] GAP-004 Fix Links filename-only/wrong-size/partial-index uniqueness, late stale relink completion and save-failure reporting.
- [ ] GAP-005 Missing independent conversion/locator startup recovery; stale binding/metadata provenance after conversion; source queue starvation.
- [ ] GAP-006 Unsaved partial import and folder/menu adoption races; dependent metadata orphan after registration Discard.
- [ ] GAP-007 Local hide/Restore/art-picture rename success after failed save/refused admission; exact rollback and honest outcome propagation.
- [ ] GAP-008 Restore missing accepted import-task drain; source-crossed Graveyard history and backup omission of its identity archive.
- [ ] GAP-009 Late USB playback choice, held cue release inside shortcut recorder, short-tail playback and analysis completion memo source identity.
- [ ] GAP-010 Right/middle waveform action; each other undelivered row in the current ledger gets explicit disposition rather than disappearing from the plan.
- [ ] GAP-011 Any previously private prototype/candidate is reviewed against current production and validated afresh; old scripts/results are not current fix authority.
- [ ] GAP-012 Maintain saved Graveyard presentation through verified refresh, canonical history/binding/import ACKs and fresh native/XML selection (STATE-011). All three routes are now source-implemented with paired journal publication, actual-cache retention validation, observed pre-delete identity retention and deferred accepted import delivery. Missing-proof replay stays pending reconciliation. HANDOFF owns current focused/integration evidence; complete gate and updated runtime acceptance remain separate from retained186.
- [ ] GAP-013 Startup recovery discovery now includes its separately accepted tag-order authority.44 affected checks pass, including real process loss before/after commit through RefreshWorker with no verified Library and no duplicate counter increment. Disabled/foreign/unverified/malformed permissions and wrong-domain journals retain guards. New-version/native-runtime acceptance remains separate.
- [ ] GAP-014 Legacy XML CLI now fails incomplete outcomes; new M3Us omit conflicting/unprocessed audio and reports list only successful playlist writes. Exact unchanged prior playlists/manifest survive immediate cancellation with an already-set worker Event. Focused controls pass; HANDOFF owns combined validation. This does not close native CDJ/stock/source late-arrival races or alter their UI contract.
- [ ] GAP-015 Retain the unexplained bounded deferred-cue timeout, earlier Qt signal, November30 BLUE cadence-budget miss and later heap-corruption worker exit as separate unresolved evidence. The unchanged focused BLUE pass and independently fixed presentation-counter race do not establish those causes. Reopened small-section work added an observed layout-teardown SIGBUS and a recorded-prefix exit133 after358 cleanup markers without a report; their causes and relationships remain unproved. Sonny explicitly skipped that section and requested moving on. Preserve the failure without further replay or new crash inspection until reopened. The separate read-helper error fix and later real-scroll test-fixture correction do not close this item; HANDOFF records their bounded validation. See HANDOFF and the critical ledger for precise evidence. No narrow crash loops, arbitrary longer waits, oracle weakening or speculative GC/dependency workaround; required full validation remains intact.

### Current dispositions within the historical gap families

These are November30 source/evidence dispositions, not blanket6.8.8 or beta
acceptance. An unchecked family remains open for the stated work; already-fixed
subcases are not a request to reimplement them.

| Item | Implemented/scoped evidence | Still required |
| --- | --- | --- |
| GAP-001 | Stock copied-path replacement/adoption guards and CDJ lexical/case/reference fixes have regressions | Two CDJ late-arrival publication/recovery P1s, final claim disposal and broader rollback siblings; portable positive FAT32/exFAT proof |
| GAP-002 | Scoped audio/resource no-replace restoration, original-parent/entity checks, restore markers and exact byte capture have regressions | Final original/XML claim retirement and broader legacy ownership; do not call the entire family fixed |
| GAP-003 | Ordinary-folder confirmed subtree/membership/identity envelope is source-covered. Mixed-smart semantic confirmation and legacy exact-baseline/recovery preservation pass564 affected recovery checks; retained ACK clocks pass76 subsequent affected checks | Full gate and fresh installed/native-version acceptance; semantic confirmation grants no source authority |
| GAP-004 | Explicit import/re-import digest production and conversion digest transfer pass231 affected checks. Legacy selected-file acceptance, exact saved-music/uncaptured-queue transfer and frozen-owner refusal pass43 focused/six Cocoa and the1705-case affected recovery selection | Native Locator integration, prepared-work reconciliation, full relevant Cocoa/installed/native-version acceptance remain separate |
| GAP-005 | Independent conversion/locator recovery, binding/provenance/ACK and exact-source foreign-queue scheduling/departure/Quit policy are source-covered; preserve global physical ownership | Technical-field/format boundaries, full gate and fresh native acceptance |
| GAP-006 | Detached imports, chooser/menu/adoption/modal fences, probe save rollback and failed-producer Quit retention are source-covered | Complete actual caller/dependency lifecycle matrix and native/recipient acceptance; preserve current failed jobs |
| GAP-007 | Local Restore/playlist save rollback, artist rename outcome propagation and source-bound artwork modal actions are source-covered | Filter master/subrule/threshold rollback and one-save Track Info refresh pass45+2 offscreen/four Cocoa checks; complete native functionality, full gate and remaining runtime acceptance |
| GAP-008 | Restore drains accepted import tasks through join; bounded source-scoped historical identities now join portable backup/restore validation and shared publication/recovery | Lossless native Restore and broader installed/cross-source history acceptance (PREP-021/022, STATE-003/006) |
| GAP-009 | Late USB load, held-cue recorder/release and source-bound analysis memo have scoped source fixes. Current actual Cocoa clock/park/replay and all four tail/clip/envelope/newer-command cases pass after speaker confirmation | Complete gate and installed/native/version acceptance remain; earlier unavailable-clock evidence has no established cause; separate GAP-015 uncertainty |
| GAP-010 | Secondary waveform-button rejection has actual-event source regressions | Remaining native/Cocoa/installed acceptance plus RC-012 mapping of every other open audit row |
| GAP-011 | Prior rejected CDJ/cleanup/decoder experiments are not production fixes | Fresh source comparison and appropriate proof before any reuse; preserve rejected positive-oracle failures |
| GAP-012–015 | Current saved presentation/source evidence recorded; independent presentation-counter race has source fix/regressions; bounded diagnostic follow-up recorded | Explicit tasks above; crash section skipped at Sonny's request and causal findings stay open; no native source authority changes |

## Testing changes and release exit criteria

Use named suites `rb-db`, `metadata`, `tags`, `playlists`, `prep`, `analysis`,
`artwork`, `providers`, `library`, `state`, `usb`, `ipod`, `player`, `waveform`,
`ui` and `tooling`. Inspect `--plan` for exact cumulative coverage. Device suites
are separate; reader/UI smoke is not writer recovery proof. Existing focused
tests are reused only when they exercise the actual production assembly.

- [ ] TEST-001 Map every write-ledger row to success, no-op, failure-before/after-commit, retry, restart and source/Restore/Quit tests; add missing tests before declaring coverage.
- [ ] TEST-002 Use generated encrypted databases for causal failure injection and owned original-copy corpora for scale; never point tests at live AppData or a mounted real device.
- [ ] TEST-003 Native reopens and physical firmware checks have a clear manual script and independent expected values; do not turn synthetic test passes into native acceptance.
- [ ] TEST-004 Exercise real controller/MainWindow/default loader/scheduler wiring; injected happy-path mocks cannot stand in for production missing authorities or callbacks.
- [ ] TEST-005 Preserve independent raw/current-curation and artwork matching oracles; idempotence alone cannot prove cleanup correctness.
- [ ] TEST-006 Add native Cocoa gesture/pixel oracles where offscreen geometry or method calls miss actual input/paint behavior.
- [ ] TEST-007 Performance tests use fixed inputs, operation counters and robust budgets; record cache state/hardware and separate throughput, latency and UI stalls.
- [ ] TEST-008 Correct obsolete test setup without weakening assertions; no skipped tests, substituted fixtures, broad expected failures or arbitrary longer sleeps to hide races.
- [ ] TEST-009 Run affected integration/recovery checks after each focused fix; broaden only for changed dependencies or unresolved concerns.
- [ ] TEST-010 Freeze the final tree and pass bare `./check.sh --render`: exact complete inventory, zero skips/expected failures, lint/types/native/Rust/fixtures and inspected render.
- [ ] TEST-011 Build the exact clean commit, verify full signed composition and isolated packaged crypto/SQL/native startup; keep artifact provenance distinct from source checks.
- [ ] TEST-012 Run closed-state-preserving local installation and normal-startup verification under the current runtime contract; keep only one temporary previous app and retire it after acceptance.
- [ ] TEST-013 Complete clean-user install/update and native6/7 acceptance; all confirmed data-loss/wrong-target failures and required persistence gaps are closed before friend handoff.
- [ ] TEST-014 Record any remaining physical/network/OS coverage precisely; unsupported claims are not broadened by one successful friend test.
- [ ] TEST-015 Final handoff names exact artifacts/links/builds and complete versus pending evidence; remove stale pending claims and completed diagnostics without touching live curation or unfinished recovery.

## Next-context start and execution order

1. Read HANDOFF and this checklist; inspect current worktree and agents. The186
   delivery/migration/cleanup is complete. Start the source-only saved-history
   maintenance fix (GAP-012/STATE-011), preserving current curation and authority.
2. Establish the already-installed6.8.8 baseline (VER-001/004) before any native
   writes and complete the action/write coverage ledger (RC-001/012).
   Reproduce current P1/confirmed failures on owned fixtures; close data-loss and
   wrong-target defects first, then durable-success/recovery and queue deadlocks.
3. Finish existing-feature native persistence gaps and exact-library fresh-user
   admission. Benchmark/optimize every write family with the same correctness
   oracles. Run artwork accuracy and performance as a full parallel workstream.
4. Complete the already-established6.8.8 baseline's native
   reopen/device acceptance, retaining the incomplete prior6.8.7 lane honestly.
   Only then have Sonny migrate/test7 and its fresh-library lane.
5. Run the full personal clean-account first-install/update/credentials workflows,
   actual devices and realistic concurrent daily-workflow soak.
6. Freeze, complete final gate, build/package, guarded install/relaunch and exact
   artifact handoff to the friend. Publish only the intended reviewed artifact.

Rust implementation, unrelated product expansion and the broader public release
remain deferred. A source-only baseline/fix can proceed without a native write;
request one concrete manual native/device step only when its acceptance is ready.

For each acceptance session ask Sonny for one concrete native/device step with
its expected outcome. His availability enables thorough testing; it does not
justify vague repeated permission requests or automated control of his real apps.
