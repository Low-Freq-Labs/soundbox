# SoundBox restart checkpoint — November30,2026

## Current scope and source

Sonny resumed normal development rules and requested a full wrap before restarting
the computer. After the actual-state compatibility review, he explicitly chose:
**keep the current installed app and finish a clean published restart checkpoint**.
This checkpoint delivers validated source/documentation and preserves the held
candidate; it does not claim a completed runtime upgrade. No reboot command or
real-app input, termination or launch occurred. Defects remain ahead of the
accepted [staged Rust rebuild](rust-migration.md).

Branch `main`; validated runtime source commit:
`afb27e9272f064988c0a8a926a44331d274c1fb0`.
The closing commit changes documentation only. All71 intended non-Markdown paths
have an explicit reviewer; the inherited worktree was preserved. Tested runtime
fingerprint remains
`7fd4fe2e3dd6b38e6ca69e08ec54326af54338714348e896aaaf60c0b65434e3`.
Repository publication and installed identity are separate; never restamp an older
binary to match a later documentation commit.

## Validation and review

The November30 bare `./check.sh --render` exits0: **6348 unique tests**,6269
complete offscreen cases in755.066s and79 Cocoa cases in80.360s. Every discovered
case ran once; zero skips/expected failures and exact reconciled inventories.
Pyflakes,169-file engine types, native deck/process/identity builds,13 Rust tests,
243-file pinned vendor integrity and all immutable offline fixtures pass.
The sandboxed12-song/zero-device render was inspected. All56 dependency pins
match Python3.14.4; `pip check` passes. Runtime/test/build inputs stayed exact.

The earlier Qt worker SIGTRAP/SIGBUS did not recur; its cause remains
unestablished. No speculative Qt/dependency/GC workaround or narrow diagnostic
retry loop was introduced. November28 failures and focused results remain dated
in [the reentry review](reentry-review-2026-11-28.md), not the latest gate result.

All161 documentation/manifest/license items have per-file review basis, hashes,
findings/corrections and limits. Current first-party contents were read fully;
28 archives received historical/safety-context review; pinned upstream material
received integrity/scope checks. All107 authored/archive and25 pinned-upstream
Markdown files received local path/anchor checks: zero authored errors and58
explicitly enumerated omitted upstream targets. Folder navigation, instruction
parity and the final diff were checked. These depths do not imply external-link,
legal/service, physical hardware or universal-correctness certification.

Compact evidence: `~/Library/Logs/Soundbox/wrap-restart-20261130/`.
`final-gate.json`, `complete-diff-review-index.json`, `documentation-review.json`
and `final-local-doc-links.json` own those scopes; `closure.json` owns actual Git,
remote, worktree and cleanup results. Earlier repair receipts remain in
`reentry-review-20261128/`.

## Installed app and held candidate

**Installed personal182 is unchanged.** `/Applications/Soundbox.app`:
Git86351c3/dirty=true, fingerprint
`734894383c4c2876174ccdcf9751b713f59cfb05a25332fa1e4b89f9de38e90a`,
executable SHA256
`a1028b1f79f87fc7a59bb774a6c0d98e28be759d81aea59d11558b8f1a0b40a3`.
Fresh ordinary deep signature, signed Contents and saved icon checks pass.
Under a fresh closed application lease, all11561 protected files and103881
AppData inventory entries matched the captured baseline exactly, including
canonical state/referenced records, curation/art/authorities/provider/preferences
and original-conversion/recovery inventory. No stage, previous app, replacement,
normal relaunch, source/device write or authority activation occurred.
`unchanged-installed-state.json` records this bounded closed-state proof.

**Held clean personal185:** `dist/personal/Soundbox.app`, source commitafb27e9,
fingerprint7fd4fe2e… above, executable
`0e99cb2b8fb46c60fc415319450df03b598081e4f9934d57bad275ba5f8b576c`.
Strict signature/composition and256 first-party module/code checks pass;
2667 payload entries pass known-private-path admission. Isolated native deck,
process guard, SQL/ORM and AES checks pass. Complete3299-row synthetic desktop
readiness passes with unattached device surfaces/backends absent. The warm process
launch was3.603s; the earlier184 observation was3.680s. This is not a controlled
speed comparison or a1500ms-budget pass. Its window was inspected.
The obsolete184 candidate was retired after185 verification.185 is not approved
for an unchanged-behavior upgrade until the following compatibility hold is resolved.

## Actual-install compatibility hold

The captured saved state has524 disposal receipts:520 older unattributed records
and four explicit source-bound absence records. All520 old IDs remain hidden but
have no active curation pins.185 correctly refuses broad raw-key suppression;
on this captured source, Graveyard would expand from16 to538 row occurrences
(536 distinct IDs). Collection exclusions themselves remain unchanged. Preserving
bytes alone does not preserve the visible history or its explicit-action surface.

Five original immutable plans and terminal committed results match all520 old
receipts by exact operation/source/library/file identity, raw plan SHA256,
selection confirmation, canonical path, Trash result and kept flag.502 selected
rows also have raw native-path proof in their plan/target;18 non-active rows lack
it (16 with UUIDs, two imported). Historical archive/path coincidences alone
cannot supply missing disposal ownership or synthesize curation pins. No history
attribution, pin migration, restoration or native SQL was applied. The retained
failed conversion job stays idle with its existing error; it is not this blocker.
See [the critical audit](critical-audit-2026-11.md#actual-install-graveyard-compatibility-hold--november30).

Retain only the compact `legacy-upgrade-facts.json`,
`supplemental-removal-proof.json` and compatibility receipts for that unfinished
review. Original native recovery remains protected in primary AppData. The full
temporary capture was retired after the fresh unchanged-state proof. Its old
config/marker cannot be replayed; future migration/install needs fresh evidence,
exact ownership, current user data and a newly reviewed configuration.

## Other open boundaries

- CDJ GAP-001 publication/recovery still replace late foreign arrivals; broader
  GAP-002 final-claim/legacy disposal families remain open. Their generated probes
  are outside the release inventory; a green gate does not close them. See
  [the write ledger](rc-write-ledger.md).
- Private FAT32/exFAT images suffice for current filesystem proofs. Physical
  USB/player acceptance can wait. The [write-isolation proposal](usb-write-isolation-design.md)
  is unaccepted/unimplemented; no weaker preservation, dropped exFAT support,
  administrator helper or root service was approved.
- Conversion/Locator/metadata/origin/pin ACK, cancellation/restart, raw-alias
  playback and narrow native-analysis route/renewal fixes are source-validated.
  Broader native FileSize/technical/profile acceptance remains guarded.
- Foreign-source queue policy, portable history, broader shared fields/artwork/
  analysis, tag-order-only recovery discovery and recipient/version/firmware
  acceptance retain their independent holds. [NEXT_SESSION](NEXT_SESSION.md)
  orders the restart work; no broad source/profile authority follows.

## Protected retention

Keep the single signed185 candidate, active `.venv`, native/CDJ/check outputs and
required offline fixtures. Completed temporary install copies, disposable renders
and duplicate packaging intermediates were retired with exact manifests and
compact receipts; no previous installed app bundle was created. Live curation,
original audio/conversions and unfinished recovery stay protected. Never restore
an older capture over newer user edits or treat a retired payload as replay input.
