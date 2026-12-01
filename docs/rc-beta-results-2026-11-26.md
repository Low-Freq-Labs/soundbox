# Personal beta RC execution — November26,2026

Execution began after personal180 delivery. The recorded November27 workflow and
ownership fixes are committed/pushed as `f1dd845`; installed personal182 has
runtime fingerprint734894… and Sonny's “Looks normal” acceptance. The complete
6095-case gate, native graphics/render, signed package and exact live-state
preservation pass. Temporary app/state/package payloads and completed generated
USB-test payloads are retired. The TEST-2 campaign is complete.

This is a dated result ledger for [the checklist](rc-beta-checklist.md), not an
RC approval or permission for a native/device experiment. No native authority or
installed rekordbox version changed in those checkpoints. [HANDOFF](HANDOFF.md)
and [next-session work](NEXT_SESSION.md) own the current source/candidate/install
status. Historical lane results below do not replace later acceptance.

November30 reconciliation: personal186 later completed the guarded legacy
Graveyard migration/install; Sonny then updated RB to6.8.8.0308 and confirmed
SB-exported artwork displays on CDJs. The [beta release checklist](rc-beta-checklist.md)
is now the single execution queue with source-fixed versus open dispositions.
The then-next upgrade/install statements below remain historical, not current
instructions or fresh6.8.8 acceptance.

## Lane A baseline

Repository HEAD at start: `86351c3`; installed runtime code:
`d8ce06cb850b15147a2dfb49f778f58526538d37`. Personal180/1.0.0 is clean-stamped,
source fingerprint `1725746bc06354af9442fc5f5663237f64049cd122ebc5a821fd84aef8d69138`,
executable SHA256 `4fedd1c9f2a22263a4a4829f119bbb863d2c0daa54c720e9b0f77cab4540dbc1`.
Fresh machine observation: Apple M1 Pro, arm64, macOS26.7.1 (`25G241`). The actual
installed rekordbox remains6.8.7.0303. No patch/major upgrade was performed.

The stable native reader has3297 native songs; logical projection has3299 songs,
86 playlists (66 ordinary/20 smart),5 active folders,20 tags and4 categories.
The saved reader contains12045 cue entries/12042 native cue references and3214
tracks with analysis paths. These counts do not certify every native companion
packet or grid. Exact grid enumeration remains NOT RUN. The legacy artwork index
contains3889 entries; it is not a count of accepted covers for the selected source.
Private baseline hashes bind source identity, portable curation and the reader.

## Completed local delivery, with RC boundaries

Closed capture preserved11379 protected files and103427 AppData entries. Normal
startup at18:21:20 loaded3299/86 and the native CoreAudio/Metal deck, with0
preparation tasks and0 artwork fetch/failures. Sonny confirmed “Looks normal.”
The three-track artwork eligibility advisory led to0 eligible tracks; it was
reviewed explicitly, not accepted as a network fetch or hidden preparation pass.

Fresh automatic-startup planning matched all181 independently reviewed pairs:
68 title and134 artist fields. Independent native readback verified those181
pairs, the other3116 native reader tracks and playlist/tag/catalog data. The
separate curation oracle reproduced all3297 provenance rows and202 exact durable
ACKs; every top-level curation value and8059 artwork/review/authority files stayed
exact. The metadata queue, active operation, successor and receipt-ACK queue ended
empty. No new native UI reopen or complete opaque-table oracle is claimed.

The sole previous app, complete capture, duplicate distributions/installer,
packaging scratch and completed screenshots are retired. Compact delivery,
signature, startup, paired-readback, preservation and cleanup receipts remain
under `~/Library/Logs/Soundbox/friend-ready-20261125/delivery/`.
The built installer was not published or tested through actual macOS Installer.

## November26 checklist dispositions

| Item | Status | Evidence and remaining boundary |
| --- | --- | --- |
| RC-001, WRITE-001–003 | NOT RUN to completion | [Action inventory](rc-action-inventory.md) and [write ledger](rc-write-ledger.md) begin actual caller/owner mapping; dynamic/manual reachability and per-boundary coverage remain open. |
| RC-002 | PASS for this lane A run | Fresh installed app/code/signature, OS/chip, native version and private source identity recorded. Other lanes need new identities. |
| RC-003 | NOT RUN to completion | Counts and exact source/curation hashes recorded above; grid/companion and scoped artwork-kind enumeration remain open. |
| RC-004 | PASS for this delivery | Complete closed capture, exact paired plan, independent curation and native readback; no older state restored. |
| RC-005, GAP-001–002 | Open / partial source fixes | Four initial ownership failures reproduced on disposable fixtures. Stock/removal triggers have passing regressions; two CDJ P1s and broader removal boundaries remain open. |
| RC-006 | NOT RUN to completion | Enabled1-player UI distinguished from disabled/unoffered layouts; USB maintenance/backend reachability is recorded separately. |
| META-003/011, TEST-004–005 | Source PASS; Collection/player visually accepted | Shared exact-source manual context covers rows, Artists, player labels, artwork and detached export inputs. Ten new regressions pass; Sonny's screenshot confirms Collection/player case. Artists/manual native reopening remain unclaimed. |
| INSTALL-013 | Source regression PASS; installer acceptance open | Production exact-PID/size/zombie fallback and14 generated/native packaging/preflight tests pass. Unknown live, wrong-PID, short/empty and denied observations still refuse. No actual Installer run. |
| TEST-009 | Source checks PASS | Focused coverage below plus5954 passing final-tree cases across verified offscreen/Cocoa reports. Broader family gaps remain open. |
| TEST-010–013 | Partial source evidence; RC open | Final-tree static/build/render and complete test-phase coverage pass; a fresh zero-exit bare invocation, packaged/clean-user installation and native6/7 acceptance remain separate. |

## Confirmed starting defects

| ID | Severity | Reproduction and consequence | Fix/retest |
| --- | --- | --- | --- |
| RC-D01 | P1 | CDJ new-leaf publication replaces a foreign file that arrives after vacancy checking; transaction reports success. | Open; reproduced on owned TEMP and actual TEST-2 FAT32/exFAT generated cases. |
| RC-D02 | P1 | CDJ recovery restore overwrites a late foreign payload and retires its journal. | Open; reproduced on owned TEMP and actual TEST-2 FAT32/exFAT generated cases. |
| RC-D03 | P1 | Collection removal rollback overwrites unrelated arriving audio; synthetic DB is restored and journal retired despite file loss. | Earlier arrival/cold-parent/entity fixes pass. November27 source-only resource-restore markers additionally reject foreign equal-byte republication without an original claim;52 affected store/native-only/controller cases pass, including six new cold/storage/entity regressions. Final claim retirement and broader legacy ownership remain open; GAP-002 is not fully closed. |
| RC-D04 | P1 | Stock acknowledged-copy compensation deletes an atomic foreign replacement and reports rollback. | Source regression PASS: copy witnesses captured inside live verified receipts, fresh catalog-reference barriers and exact-entity claimed retirement. Foreign/replaced/adopted copies retain recovery attention. Broader catalog/art rollback families remain open. |
| RC-D05 | P2 | A fulfilled manual title such as `Payday -Shadow Puppets (Yami Flip)` stays exact natively and in its ACK, but `engine.track_row` displays `YAMI Flip` without a physical title override. Fifteen display-only mismatches were observed; a generated fixture reproduces the missing provenance handling. | Source PASS and installed Collection/player case visually confirmed. Shared exact-source rule, detached scalar capture and cache renewal need no native rewrite. Separate Artists manual acceptance remains unclaimed. |
| RC-D06 | P2 | `installer_preflight.c` rejects an unrelated kernel zombie when `proc_pidpath` and `proc_pidinfo` cannot describe it. | Source regression PASS:14 installer tests, including a real owned zombie and synthetic exact-PID/size/state/denial controls. No installed installer acceptance claimed. |
| RC-D07 | Historical proof gap; prospective capture fixed | The180 helper captured disposable connection/index epochs but not bytes/hashes, so its historical provider rows cannot be certified. | Fresh182 capture proves all6156 likes rows/account identity retained exactly and only the connection timestamp refreshed. Do not infer the missing180 historical contents. |
| RC-D08 | P1 before restored format entrypoint delivery | Library refresh/import/relink publication can add source paths after the format dialog captured its overlap boundary. | Fixed and installed: focused ownership checks and the5978-test format gate pass; actual Overview format acceptance/readback passes. Current generic USB menu also exposes the guarded formatter below Delete playlists; separate manual menu placement is unclaimed. |
| RC-D09 | P2; legacy CLI only | Unowned audio/playlist conflicts preserve foreign files but `sync` returns0; a new M3U may reference wrong existing audio. `validate` checks existence only. | Reproduced locally and on actual TEST-2 FAT32/exFAT; open. Separate native CDJ desktop behavior is not inferred. |
| RC-D10 | P2; header interaction/style | Library headers lacked actual dragging and per-playlist visibility/order/widths; selected-only bold labels made library/device headers inconsistent. | Installed: Sonny confirms movement survives Quit/reopen and device headers look consistent. Library/legacy-restore tree27d passes5998 complete tests; current5a17 device-style correction has43 offscreen/10 Cocoa focused selector coverage, package/runtime preservation and accepted cleanup. Current5a17 has no new full-suite claim. |
| RC-D11 | P1; startup recovery ordering | With only its own accepted conversion or locator authority, startup reaches the native reader with an interrupted journal pending; six real generated crash cases reproduce it. | Minimal source discovery fix and independent review pass47 affected startup/conversion/locator tests, including DELETE/WAL, unknown-journal and foreign/invalid-permission controls. Installedc7fe: independent runtime preservation and complete bare6003-test gate pass, with otherwise-normal appearance accepted and rollback/capture cleanup complete. |
| RC-D12 | P1; Restore publication | A held folder expansion survives real Restore and durably resurrects its old song/playlist afterward. | Maintenance now refuses pending import ownership through queued finished delivery/join.98 affected tests and2 new offscreen/Cocoa cases pass, including real Backup/Restore after durable completion and subsequent fresh import. Installedc7fe and its complete bare6003-test gate pass; accepted stage cleanup is complete. Explicit source selection already blocks the owner; no reachable A→B→A bypass was reproduced. |
| RC-D13 | P2; historical portability scope | A true empty-root portable restore retains canonical curation exactly but loses numeric native historical UUID/path/display/proof because separate Graveyard archives are explicitly excluded. | Confirmed feature gap; restored missing identity remains truthfully guarded. Registered import display/UUID degradation already precedes backup; additional old-proof loss occurs after restore. Shared validation/consumer design required before expanding backup scope; no source patch. |
| RC-D14 | P2; read-only historical provenance | Inner history altered against surviving identity pins can publish a different historical path/UUID with its old native-row proof; registered import fallback can attach foreign-history proof. | Generated negative controls confirm display/provenance issues. No native writer admission, source mutation or unsafe disposal was demonstrated. A bounded shared-validator/precedence oracle matrix is retained separately; not a quick backup whitelist fix. |
| RC-D15 | P2; device sidebar navigation | Qt right-click selection highlights an inactive iPod/USB beside Collection while the browser stays on Collection; normal device keyboard selection can likewise move without the page. | Installed8b58 with runtime preservation and cleanup complete.82 focused offscreen/3 actual-gesture Cocoa checks and independent review pass; specific manual right-click acceptance is unclaimed. Prior6003 full gate belongs to c7fe only. |
| RC-D16 | P2; CDJ footer motion | Per-file byte counters reset rapidly during an actual export. | Installed98dc with bounded averaged measured speed and stable footer geometry. Sonny says the export looks much better. Follow-up phase order and truthful song progress are source-only below. |
| RC-D17 | P2; device navigation latency | Sonny reports a hitch entering a device from Collection compared with ordinary playlists; requests iPod coverage too. | Installed98dc prepares hidden USB preference tabs only when demanded, before reveal; generated Cocoa Overview504→90ms synchronous. Stock complete-value reuse and detached subtree attachment retain all rows while removing repeated button scans; rich fixture first build5.38s→524ms and actual cached clicks19–26ms.37 final stock cases, affected caller/navigation coverage,77 combined Cocoa cases and independent reviews pass; package/isolated/normal runtime preservation pass. Manual feel check is pending. |
| RC-D18 | P2; device workflow follow-up | First-entry tab persistence, source drag navigation, manual USB saves, first-tab preparation, guessed export percentages, internal cleanup counts, ancestor folder export and missing folder-delete checkboxes. | Installed/runtime-verified734894…: quiet durable settings admission/readback/ACK, session-only tabs, bounded complete preparation, selected destination-root projection, song-only progress and explicit subtree deletion. Complete6095-case gate, inspected render, package/isolated readiness and exact live-state preservation pass. Actual512-song FAT32/exFAT workflows preserve171 shared songs and generated source/audio hashes. Sonny accepts the window/library/appearance; unperformed manual feel/hardware checks remain separate. |
| RC-D19 | P2; deletion throughput | Latest actual delete spends25.957s planning and164.033s executing. | Open. The physical cleanup prototype regressed and remains withdrawn; original hash/fsync behavior remains. A later source-only immutable-count hoist removes quadratic progress bookkeeping: matched generated TEMP commit4.277→4.132s, cleanup1.360→1.199s, exact guard/hash/result/callback proof and51 affected cases. This small measured local gain is not physical throughput or native-planning proof; see the [performance record](performance-audit.md#cdj-retirement-progress-bookkeeping--november27-source-only). |
| RC-D20 | Qt binding ownership / native lifecycle | Five bare gates fail during Qt teardown. A temporary QObject also invalidates its borrowed application-thread wrapper under6.11.1. | The documented PYSIDE-3463 defect has a failing6.11.1/passing6.11.3 regression; all four Qt packages are pinned to6.11.3. The final complete6095-case zero-skip gate and18 affected Cocoa checks pass; the package is installed with exact runtime preservation. Separate runner/model/USB payload lifecycle fixes remain. Both decoder experiments are withdrawn. Earlier native failures are not all asserted to share one cause. |

November27 user hardware result: Sonny reports his export works as expected on
CDJ-3000, with the correct layout, working waveforms and loaded cues. Firmware,
other models and the complete hardware/settings matrix remain unrecorded.

November27 scaled TEST-2 campaign uses generated512-song encrypted source data,
authored duplicate order and a171-song shared survivor playlist. Actual FAT32 and
exFAT export/delete, unchanged re-export, cancellation and fresh-session recovery
pass. Explicit HAMDI root export and folder deletion preserve canonical source
ancestry and unselected songs/native rows; source bytes/epochs and unowned sentinels
remain exact. Sonny's Mac restart interrupts exFAT planning before publication;
the reconnected hardware and unchanged formatted volume are freshly rebound.
Final clean FAT32 setup has no songs/playlists, all44 saved global player fields
exact and no journal. `rc-test2-perf-20261127/campaign-result.json` records each
code identity and the limited export proof using the withdrawn cleanup variant.
These generated ANLZ packets do not establish audio-derived waveform fidelity or
new CDJ hardware acceptance. No real source DB/media/curation test or app input ran.

Private RC receipts and current generated reproductions are under
`~/Library/Logs/Soundbox/rc-20261126/`; display/provider findings also have small
delivery receipts. The initial TEMP reproductions used no actual music, source
database or device; later physical TEST-2 cases use generated payloads under its
explicit destructive scope. No fix commit or RC approval is claimed.

## Verification and next work

The focused command was:

```sh
./check.sh --focus tests/test_metadata_credits.py tests/test_metadata_curation_pins.py tests/test_metadata_refresh_integration.py tests/test_macos_installer.py
```

It passed49 cases in1.914s, with0 skips/expected failures. The unchanged final
release freeze still matches all1060 non-Markdown inputs and its5876 passing
tests. That earlier gate is historical after the source fixes; it is not final
validation of this tree. Neither initial control run exercised the missing
late-arrival/manual-ACK/zombie oracles.

Subsequent focused source validation, all with zero skips/expected failures:

- Stock ownership:79 store/filesystem tests plus136 adjacent dual/cancel/outcome/
  ordering/status tests. Separate manual-value integration passed65 stock tests.
- Shared staging:36 tests, including the unchanged positive FAT32/exFAT CDJ
  write-and-copy publication oracle after the rejected prototype was removed.
- Ordinary-folder confirmation:99 affected tests and one committed guarded
  interruption/replay case; capacity follow-up28 tests includes actual303-node UI
  capture and305-node encrypted native plan/apply matching the legacy protocol.
- Manual Fix Links:80 affected engine/MainWindow/browser tests. Known-size and
  incomplete-search refusal, stale source/Restore/record guards, candidate
  replacement, durable save and exact failed-save rollback are covered.
- Startup repair follow-up:29 file-location/MainWindow/FixLinks tests, including
  actual same-entity CF bookmark repairs and failed-save/source-ABA/Restore cases.
- Removal:51 store/Trash/Collection tests, including five new actual cold
  subprocess cases and the existing16-prefix crash matrix with WAL/spilled SQL.
- Manual metadata:10 new tests cover actual first rows/Artists/player, queries,
  detached exports, wrong scope/identity/scalar, superseded tokens and cache
  renewal. The325-case broad run had323 passes and two removed-namespace errors;
  the namespace was restored and the final40-case sync scope passed unchanged
  assertions. The integrated full gate must establish one final-tree result.
- Installer:14 generated package/preflight tests. These counts are separate
  scopes with overlaps; do not sum them into a unique full-suite total.

The first complete offscreen attempt ran all5876 selected cases with zero skips
and failed seven assertions/errors: six exposed registry preparation accidentally
hooked into grid refresh, and one required the new relink module in the named
suite catalog. The hook moved to Library loading before fingerprinting; existing
Library-preservation and grid-probe assertions stayed unchanged. Focused74+26
checks, the seven-case normalized-creation module and six catalog checks pass on
the corrected tree. The bare full gate has restarted on1063 frozen non-Markdown
inputs. The failed attempt reached neither render nor Cocoa and is not a pass.

On the corrected tree, all5876 offscreen cases passed in the next bare run;
native/Rust builds, lint, mypy168, fixture checks and inspected render passed.
Seven Cocoa subtest/assertion failures reported zero presented frames while
macOS's session was locked. After Sonny unlocked it, all78 Cocoa cases passed in
81.971s with unchanged source/assertions and a command-scoped display-awake
assertion. `verify_test_reports.py` verifies5954 unique passing tests, zero skips
or expected failures; the1063 non-Markdown inputs still exactly match the freeze.
This records complete final-tree phase coverage, not a new zero-exit bare command.
No commit/push or wrap-up has occurred. Private `final-source-validation.json`
retains the distinction and the report hashes.

The CDJ ownership prototype remains rejected. This Mac's generated exFAT volume
refuses the tested atomic no-replace rename variants; FAT32 supports the tested
move. Independent review also found cold equal-byte entity and catalog-freshness
holes in that prototype. Its patch is private diagnostic evidence only; production
`cdj_transaction.py` and its tests were restored to their pre-turn baseline.
No replacing fallback, dropped exFAT support or weakened positive oracle was kept.
CDJ new-leaf publication and recovery remain **open P1 blockers**.

Relink safety is not feature completion: legacy records lack a prior saved audio
hash and the new optional `audio_sha256` input has no production producer. They
remain unresolved suggestions. An explicit exact-file acceptance flow and native
Locator integration remain open; refusal does not certify the offered feature.
Startup location-repair durability/source guards have their own passing assembly
tests; Spotlight filename/size matches remain suggestions. Healthy bookmarks stay
on the constant-time path, and moved same-entity bookmarks remain usable.

The local handoff used a newly built/strictly inspected personal artifact and
isolated packaged runtime checks before Sonny's normal quit. The guarded install
preserved current state and appearance. Sonny's screenshot confirms the library,
saved appearance and exact title spelling in Collection/player. The separate
Artists manual check was not shown. Browsing acceptance
does not close the CDJ ownership blockers or authorize a destructive device test.
No commit/push, native version upgrade or outward release is part of this pass.

Personal182 is now built from Git `86351c3` with its truthful dirty-source stamp.
Strict signature and composition checks pass. Packaged isolated startup reports
native CoreAudio/Metal, process guards, SQLCipher/ORM and AES present, all four
personal actions, zero devices and no loaded real library/artwork worker.
Two3299-row synthetic launches pass complete desktop readiness and on-demand
device isolation:4054ms cold/3918ms warm. The1500ms summary target was not met;
there is no matched baseline or performance improvement claim. Candidate identity
and fresh guarded-delivery preparation are private compact receipts. Sonny quit
normally;11561 protected files/103809 entries were freshly captured and the
guarded staged install/closed verification preserved exact state and saved icon.
Actual182 PID98691/start/UID and open-log vnode bind normal20:05:20 startup:
3299 tracks/86 playlists, native CoreAudio/Metal, zero preparation, zero artwork
fetch/failure and empty source/ACK queues. Canonical curation/settings and
preferences remain exact, as do8059 artwork/review/authority files. One derived
Graveyard cache renewed16 database proof hashes and two display title/row hashes;
both titles already match prelaunch ACKs, with all other518 rows/fields exact.
Fresh provider proof retains all6156 likes rows and account identity exactly;
only the connection refresh timestamp changed. This does not reconstruct the
unproved180 historical provider rows.

Fresh full closed-snapshot display review finds797 recognized manual titles,
all equal to ACK/native values. The52 changed displays (23 case-only/29 literal
prefix/suffix retention) agree with independent production derivation. No current
undo-base revival was found. The earlier15 are an earlier observed scope.
Sonny replied “looks great!!” with the actual app screenshot, confirming local
appearance/library and Collection/player mixed case. The previous app, complete
capture/stage, duplicate distribution, personal packaging scratch, agent-generated
screenshots and temporary checker are retired. Three exact generated trees totaled
1,505,404,803 logical bytes; no physical disk-reclamation number is claimed.
Small `visual-acceptance.json`/`completion.json` receipts remain. Live curation,
original audio/conversions, authorities/recovery and protected build/fixture
outputs remain untouched. No new native SQL/opaque-table comparison or native UI
reopen is claimed. Artists' separate manual acceptance remains open.

Official version recheck still finds6.8.8 in the
[6 release notes](https://rekordbox.com/en/support/releasenote/page/4/) and7.2.20
on the [official homepage](https://rekordbox.com/en/), both announced November19.
Direct download-page retrieval timed out and one search copy still showed7.2.19;
verify the actual offered installer before lanes B/C. This is a documentation
recheck, not upgrade or source-write authorization.

Next: continue the RC ownership/feature-completion work and its independently
scoped acceptances. CDJ ownership remains blocked pending
a complete portable publication/recovery protocol; continue durable-success/queue and native
persistence gaps. Keep the artwork workstream and complete action/write coverage
mapping active. Current6 acceptance precedes any user-operated6.8.8 update, then7.
Clean-user/recipient, live-service and physical target acceptance remain pending;
the deferred SONNY90-song hardware check stays deferred.
