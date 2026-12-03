# SoundBox beta execution plan

This is the execution queue. [Agent packets](release-workstreams.md) define who
works on each slice; the [requirement ledger](rc-beta-ledger.json) preserves every
original requirement and its evidence. [HANDOFF](HANDOFF.md) owns installed/source
identity. Start a session with [NEXT_SESSION](NEXT_SESSION.md).

## Progress that the old checkboxes hid

The independent reconciliation of all **269 original requirements** found:

| Implementation disposition | Requirements | Meaning |
| --- | ---: | --- |
| Implementation present with scoped evidence | 146 | Keep the code and proven behavior; finish the named variants/acceptance. |
| Partly implemented | 74 | Existing work is credited; the ledger names the missing behavior. |
| Missing implementation | 7 | A specific required behavior is absent. |
| Investigation or scope decision | 8 | Establish the actual capability/defect before choosing a fix. |
| Recurring gate | 34 | Repeat a safety, performance or acceptance obligation for the intended release. |

These are coverage categories, **not an effort or completion percentage**. One
partial requirement can contain substantial work. The old 267 unchecked boxes
measured unclosed release sign-off and were never a valid “99% coding left” metric.
“Implemented/scoped” does not mean all variants are enabled or release-accepted.
Missing broader profiles remain real work in partial/remaining rows; this does not
mean there are only seven small tasks left. New human-readability requirements
are tracked separately under S9.

### Completed foundation — preserve and build on it

- [x] Guarded 14-field metadata editor/complete-Save/readback/ACK/recovery integration is installed in personal 189. Broader native profiles and ordinary 6.8.8 enrollment remain closed.
- [x] Current Graveyard compatibility and canonical-contention fixes are installed;16 visible entries and 534 historical identities are preserved.
- [x] Canonical records, portable state, shared transaction lanes, source ownership, many existing organization/prep/player/device paths and meaningful regression suites already exist. Their exact scopes are in the ledger; they are not blanket release acceptance.
- [x] Local 189 package/runtime/install/curation verification and proportional cleanup are complete. Do not replay the install, migration or completed pilots.

## Nine workstreams

Each section has **an implementation agent and a different validation agent**.
Root coordinates file reservations, shared changes and integration. See the linked
briefs for exact tasks, files, dependencies and completion evidence.

| Section | Present foundation | Concrete remaining work | First packet |
| --- | --- | --- | --- |
| [S1 Native compatibility, enrollment and metadata](release-workstreams.md#s1-native-compatibility-enrollment-and-metadata) | Installed 14-field Save pipeline; bounded 6.8.8 metadata references; permission guards | Explicit profile routing/enrollment; analysed/Unicode/clear/reuse envelopes; Message/Publish/date semantics; later observed 7/coexistence lane | P03 → P04 |
| [S2 Organization and media preparation](release-workstreams.md#s2-organization-and-media-preparation) | Tag/playlist/folder, grid, import, conversion/relink and add/delete cue paths with scoped proof | Category/cross-category operations; cue property edits; sparse large-grid intents; broader analysis and lossless native Restore | P12, then P13/P14 |
| [S3 Artwork and accounts](release-workstreams.md#s3-artwork-and-accounts) | Discovery, review/manual covers, account metadata and export art | Independent accuracy corpus; targeted ownership/policy leads; native cover publication; measured throughput/network acceptance | P09/P10 |
| [S4 Export and device safety](release-workstreams.md#s4-export-and-device-safety) | Existing exporters, generated and bounded physical evidence | CDJ late-arrival publication/recovery P1s; root first-pin ownership; stock artwork/profile gaps; separate firmware acceptance | **P01 → P02** |
| [S5 State, recovery and ownership](release-workstreams.md#s5-state-recovery-and-ownership) | Sparse canonical records, paired publication, backup/history, source queues and delivered Graveyard fixes | Remaining caller/failure/source-roundtrip matrix; owned cleanup siblings; resolve password-backup scope separately | P16/P17 |
| [S6 Player, waveform and responsiveness](release-workstreams.md#s6-player-waveform-and-responsiveness) | Native engine, waveform and Cocoa control coverage | Deferred device-view gesture ownership; complete-startup/long-set budgets and soak; preserve held crash investigation | P08/P18 |
| [S7 Clean-user delivery](release-workstreams.md#s7-clean-user-delivery) | App-only installer/preflight, composition/privacy scan, updater and local install | Recipient compatibility/license closure; independent-account install/update/quarantine/credentials and actual tester handoff | P19 |
| [S8 Integration and release evidence](release-workstreams.md#s8-integration-and-release-evidence) | Action/write audits, area suites, full gates and compact receipts | Close explicit residual defects; consistent operation/performance matrix; frozen clean RC and final acceptance | P20 |
| [S9 Human readability and architecture](release-workstreams.md#s9-human-readability-and-architecture) | Cohesive engine modules and several good explicit ownership boundaries | Independent whole-repo audit, clear naming rules, small safe extractions, typed interfaces and human onboarding/review | DEV packets |

## First launch roster for the next session

Use the **four available slots: root + three agents**. Do not create an imaginary
fleet or spend the first turn doing another whole-project audit.

1. **Agent A — P01 implementation:** reproduce and fix the CDJ final-publication
   arrival interval in its reserved production file, retaining positive export controls.
2. **Agent B — P01 independent validation:** build foreign-survivor and positive
   commit/recovery oracles in a separate test file; do not edit A's code/tests.
3. **Agent C — P03 profile contract:** turn the existing analysed 105 Hot Cue facts
   into a small explicit profile/request/permission contract, with no activation.
4. **Root:** review C's contract, integrate A/B's accepted result, own shared-file
   hooks and update the ledger. No new app/device/native experiment is implied.

After P01 releases its files, A/B take the distinct P02 recovery interval.
After P03 review, C can implement P04 while B becomes its independent verifier
when free. This permits **two disjoint implementation lanes plus a rotating
reviewer**; no packet closes through self-review. If one lane is blocked, use a
ready disjoint packet such as P08, P09/P10 or a DEV leaf task.

## Execution waves and dependencies

| Wave | Work that can advance | Gate to the next dependent work |
| --- | --- | --- |
| 1: safety and explicit contracts | P01/P02 device preservation, P03 metadata contract, S9 audit/naming guardrails | Independent positive + refusal/recovery evidence; accepted file/interface ownership |
| 2: independent source slices | P04 profile routing, P06 root ownership, P08 view gestures, P09/P10 artwork, P12 sparse grid, DEV leaf extractions | Integrate one coherent tested slice at a time; preserve complete first frames and old records |
| 3: missing product operations | P05 enrollment flow, P07 stock art, P11 native cover planning, P13/P14 category/cue operations, P15 Restore scope | Independently measured native semantics before source activation; explicit supported envelopes |
| 4: current-version/native/physical acceptance | P16 controlled domain scripts, P18 realistic performance, P19 clean-user/device/recipient lanes | Concrete reviewable artifacts and exact user/source/device scope; observed 6 before 7 |
| 5: release | P20 final matrix, full gate, clean package and handoff | All required missing behavior/P1s closed and acceptance recorded for the actual artifact |

These are dependencies, not instructions to stop unrelated source work. Packet
`depends_on` and exact file reservations decide dispatch; requirement cross-links
are traceability, not circular scheduling barriers.

## Confirmed defects to reconcile before RC

GAP-001/002 retain real foreign-arrival/preservation blockers; copying a previous
fix or making all operations refuse is not closure. GAP-003–014 contain substantial
source-fixed subcases: use the ledger's **remaining** field before changing code.
**GAP-015 is explicitly held**: do not replay its crash prefix or inspect the
report until Sonny reopens it. The required ordinary full gate remains intact.

## Acceptance lanes and scope

| Lane | Present position | Required before claiming support |
| --- | --- | --- |
| Prior6.8.7 | Historical accepted domains and migration retained | No downgrade/replay; no transferred authority |
| Current 6.8.8.0308 | Read baseline + exact metadata pilots + installed guarded integration | Remaining domain/profile recovery/native reopen and independent per-user enrollment |
| Observed 7 and 6/7 coexistence | Not yet accepted; installed-version discovery intentionally guards mixed versions | Recheck actual offered version, migrated/new library behavior and selected-source binding after 6 closure |
| Independent user/clean account | Installer code exists; developer local install is proven | Actual quarantined download, first-run choices, own credentials, update and portability |
| Physical targets | Some generated/physical CDJ evidence exists | Exact artifact/filesystem/model/firmware; friend USB/CDJ does not certify stock/Rockbox/dual |

Current completed app-control/install/Turn Up scopes are receipts, not standing
permission to repeat experiments. Prepare the next exact acceptance proposal only
when its artifact is ready. No privileged mount/helper deployment, erase/replay,
whole-device backup, unconfirmed source write or inferred network opt-in.

## How progress is updated

- Every result names packet ID, requirement IDs, changed files, evidence type,
  checks, version/source/artifact scope and concrete residual work.
- Root updates the ledger and this section summary after independent validation.
  Implementation and release acceptance advance separately; recurring gates are
  recorded per lane/run rather than labelled permanently “not implemented.”
- A packet closes only with its stated behavior and independent evidence. A
  source fix awaiting hardware moves to acceptance, not back to the coding queue.
- No guessed overall percentage. Report closed/ready/blocked packets, requirement
  implementation categories and acceptance lanes. Estimate remaining effort only
  after sizing the actual remaining packets.
- Add new findings under a stable requirement ID and a packet; never create an
  untracked competing backlog. All 269 originals remain in the ledger, including
  unclear scope such as STATE-010 password backups.

The [old checklist](archive/rc-beta-checklist-before-2026-12-02-replan.md) is dated
history only. Rust rewrites, unrelated product expansion and broad public release
remain deferred. Human readability is a required active workstream, not a rewrite
of every working subsystem before useful fixes can ship.
