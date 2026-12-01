# Reentry checks and critical review — November28,2026

Sonny requested complete checks and reviews before resuming SoundBox, then chose
a [staged Rust rebuild](rust-migration.md). This record separates current source
checks, generated reproductions, static review and installed identity. No runtime
implementation changed during the initial review/baseline phase. Sonny then asked
to deal with the defects first; bounded source fixes and independent reviews
were completed locally, ahead of Rust implementation. At that checkpoint full
validation remained blocked by a native test-worker crash, and USB ownership
defects remained open. No commit/push, installation, real-app control, live-library
test, physical-device test or new authority activation ran during this review.
Later complete passing gates and personal186 installation are recorded in
[HANDOFF](HANDOFF.md); they do not establish the old crash's cause or close USB
ownership defects. The later6.8.8.0308 update needs fresh native-version acceptance.

## Scope and source

HEAD `2ddfedb584a434e6dc854789b2c0c9e7ff793da2`, branch `main`. The inherited
worktree had90 modified tracked files and10 untracked files. It was preserved.
A1207-file source hash receipt was captured before this session's documentation
edits. Three parallel reviews covered source/state/ACK/recovery, USB/CDJ/device
preservation, and desktop/player/lifecycle/packaging/tooling. These were focused
critical-path reviews, not a claim that every repository line or document received
a new semantic audit.

Private compact receipts and minimal generated-only reproducers are under
`~/Library/Logs/Soundbox/reentry-review-20261128/`. They contain no copied live
database, canonical curation snapshot or media tree. Required offline fixtures
and the pending signed package remain protected.

## Findings, in priority order

### New P1: duplicate Classic playlist identities lose an unselected peer

At the initial baseline, [`current_baseline`](../soundbox/cdj_catalog.py) rejects
duplicate track IDs, but does not reject duplicate playlist IDs within either firmware's catalog.
[`merge.rs`](../native/cdj/src/merge.rs) indexes Classic playlist rows by ID and
excludes selected IDs from the unselected-preservation loop. Two different raw
playlist rows sharing one selected ID can therefore collapse without refusal.

The generated reproducer exports `Unselected peer` and `Ordered Fixture`, changes
only the former Classic row/entry IDs to the selected playlist ID, then performs
an ordinary selected reexport. PDB structural audit reports no issues. A fresh
read before mutation contains both raw rows with ID3, at different parents. The
actual commit succeeds; a fresh read afterward has lost `Unselected peer` in
Classic, while its Plus counterpart remains. No audio loss or frequency on real
devices is asserted. Ambiguous existing catalogs must fail safely before writing.

Exact command and before/after output: `device-review.json` and
`prove_duplicate_cdj_playlist_ids.py` in the receipt directory. Script exit0 means
the diagnostic completed; its printed `SURVIVOR False` confirms the defect and
is not an acceptance pass. Required fix: validate unique playlist IDs separately
per firmware before mapping/rendering, retain read-only diagnostics, and add the
unselected-survivor regression plus valid cross-catalog ID overlap controls.

Source correction: the shared fresh-baseline guard now checks playlist/folder IDs
as well as tracks, separately per firmware and kind. Export/settings refuse
before capture/render; Delete retains its existing graph refusal too. Raw browse
is unchanged.140 affected tests and independent review pass. It is not installed.

### Known P1: late arrivals are overwritten in CDJ publication and recovery

The current generated-only command
`PYTHONPATH=. .venv/bin/python scripts/prove_cdj_file_preservation.py` ran3 probes.
Its uncontended export control passed; both preservation assertions failed:
publication replaced unrelated late audio, and recovery replaced an unrelated
late catalog. Exit1. These are fresh confirmations of GAP-001, not new findings.

The probes are explicitly outside the discovered release inventory. A green
release gate cannot close them. Preserve exact entity ownership, expected-absent
semantics and conflicting recovery evidence through the actual final mutation;
another path/hash preflight or replacing rename does not establish that safety.
See [the write ledger](rc-write-ledger.md#gap-001-and-gap-002--current-disposition-november26).

### Known P1: conversion can strand a queued metadata intention

The pure conversion ACK changes the imported path from generated
`/synthetic/song.flac` to `.wav`, while `pending_metadata_edits` retains `.flac`.
The real metadata controller's `_matches_track` then returnsFalse for the
converted Track. The intention survives but cannot match its current song.
The logical-binding correction does not close metadata/origin/distinct-alias
rebinding. `known-open-conversion-metadata.{py,json}` retains the exact input,
output, command and source hashes. This verifies a pure ACK/matcher failure,
not a new live source-write experiment or full controller acceptance.

The source repair now captures raw native aliases in immutable codec plans and
receipts, composes Locator completion into registered reimport, and transfers
current bindings/metadata/origins/pins in one canonical ACK. Review also exposed
and covered in-flight frozen/derived generation, grouped FIFO, failed ACK,
Discard/cancellation and restart paths.283 affected cases pass, followed by six
post-review lifecycle cases; the complete repaired-tree gate remains separate.
Exact raw-alias playback handoff has72 focused navigation/gesture passes and
keeps source/native/occurrence/latest-load ownership. No native authority expanded.

### New P2: explicit merge benchmark source bypasses offline-path admission

[`benchmark_cdj_merge.py`](../scripts/benchmark_cdj_merge.py) resolves an explicit
`--source` directly, whereas its default `cdj_reference()` resolver refuses
`/Volumes` and `/dev`. An explicit mounted-device path, including a resolved
symlink alias, can therefore be read despite the script's offline-only contract.
Writes remain confined to copied temporary output. This is static read-isolation
evidence; no live target was probed. Apply the offline input guard before reads
and add alias/path controls when implementing the fix.

The initial path guard exposed one further reproduced late-symlink interval.
The final source fix captures catalog/recipe payloads through a shared pinned,
no-follow, bounded descriptor reader, including the default immutable CDJ fixture
validator.24 focused tests and real offline benchmark/preflight checks pass;
immutable input/output witnesses remain exact. This is tooling-only work.

### New P2: unstarted native analysis retains a pre-conversion path

Actual generated discovery queued a registered FLAC result as the WAV profile.
After real conversion/Locator/ACK, its Track and saved analysis used WAV while
the unstarted native-analysis intent still held FLAC; dispatch reported a false
source-identity mismatch. Discovery now filters unsupported suffix routes. Exact
same-source/local/native-ID/UUID, same-profile unstarted work may renew its saved
record before the old-path refusal, retaining private/concrete-plan guards.
64 affected controller/readback cases pass. Actual conversion-to-backend handoff
is proved; a real native publisher still refuses stale native FileSize/technical
rows, preserving the renewed intent and complete DB. This does not implement or
accept a broader converted-file native analysis profile.

### Other boundaries remain open

- Removal/stock final claim disposal and broader legacy recovery retain their
  existing holds; this session did not newly execute those race families.
- Foreign conversion/analysis queue drain-versus-park remains an explicit design
  decision. No wrong-source SQL was established by this review.
- Broader Track Info fields, curated native artwork, analysis profiles and native
  Restore retain the gaps in the [shared-library inventory](shared-library-audit-2026-11.md).
- Recipient/clean-account installation, other rekordbox versions, live-service
  and physical firmware acceptance remain separate. Existing CDJ-3000 user
  acceptance does not certify those matrices.

No additional confirmed defect was found in the reviewed dirty import admission,
metadata observations/cancellation, Quit checkpoints, scoped history, restore
markers, player load tokens, keyboard holds, menu ownership or package guards.
That conclusion is bounded to the inspected paths and evidence.

## Automated checks and package identity

The initial bare `./check.sh --render` exits0:6284 unique cases,6205 offscreen
in810.092s and79 Cocoa in80.400s, zero skips/expected failures. The synthetic
12-song, zero-device render was inspected. The earlier worker crash did not
reproduce in this invocation; its cause remains unestablished. Pyflakes,
layout/links/instruction parity/static imports, native deck/process/identity build,
pinned243-file CDJ vendor check,13 Rust tests,169-file engine mypy and required
offline fixture preflight pass. `baseline-gate.json` retains exact report hashes
and scope. This validates the inherited runtime/test baseline. Subsequent defect
fixes require fresh final-tree validation; these passing tests do not close the
separate failing preservation probes.

The first repaired bare gate discovers6348 cases and runs all6269 offscreen
cases, with one restored-failed-metadata attention ordering error. The new path
admission accessed a missing local ID before the existing failed-job handler.
Moving that handler ahead of admission fixes the error;60 affected cases pass
without changing the tests or their assertions.

The corrected final bare gate exits1. Static/build/type/immutable-fixture stages
pass; offscreen workers report2048 and2364 passes (4412 total) in539.665s and
589.130s. Worker0 exits-5/SIGTRAP without its1857-case report, so those cases
receive zero credit. Inventory remains6348, including79 Cocoa cases. No skips or
expected failures are accepted. The gate stops before render/Cocoa. Source inputs
are frozen in `repair-inputs-final.json`, fingerprint
`7fd4fe2e3dd6b38e6ca69e08ec54326af54338714348e896aaaf60c0b65434e3`;
`repair-gate-final.json` retains counts, report hash and worker exit status.

The owned test-worker OS crash report confirms EXC_BREAKPOINT/SIGTRAP on the main
thread at malloc allocation through QString, QListView layout, QComboBox change
and QWidget polish. This allocation stack does not establish the corruptor or
root cause. The earlier crash is therefore not resolved. No speculative Qt,
dependency or GC workaround, repeated narrow reproduction or retry for a green
result was introduced. The full release gate remains failed.

The unreached phases were then completed once independently on those same frozen
runtime/test inputs: all79 Cocoa/native cases pass in80.732s, with zero skips or
expected failures, and the sandboxed12-song/zero-device render was inspected.
The offscreen harness intentionally reports the unavailable Cocoa deck; this is
not a native playback failure. The separate Cocoa phase exercises the real deck.
These results do not replace the failed aggregate gate. Current layout/links,
instruction parity and diff-whitespace checks pass.

A targeted read-only style ownership audit found no justified production fix.
The default proxy style owns a newly created base style; PySide retains widget
style references, and combo view/delegate ownership is retained. The Qt stack
narrows the manifestation to combo FontChange during polish, which can precede
SoundBox's custom lazy popup creation. It does not establish earlier heap damage.
No reproduction or code change followed this audit; its compact receipt is
`targeted-style-ownership-review.json`.

Independent checks pass: `pip check`, all56 direct pinned package versions,
`git diff --check`, and byte-identical `AGENTS.md`/`CLAUDE.md`. Documentation
links/layout were rechecked after the Rust plan was added.

Read-only app checks confirm installed personal182 and pending personal184 match
the handoff's executable hashes and signed provenance. Installed ordinary deep
signature and candidate strict deep signature verify. Candidate inspection
matches256 first-party runtime modules and startup code to source, checks2667
payload inventory entries for known private paths, and retains personal provider
composition/notices. Its fingerprint is still
`182146d2d30e04090f50fd551d2067f4c81eb9459e92eeecba041f84de56a1ca`,
equal to packaged-source inputs at the initial inspection. Subsequent runtime
fixes invalidate its match to current source without altering the signed package.
This is a known-path inspection, not
arbitrary secret/content classification or installed functional acceptance.

## Historical next implementation sequence

These were the review's next steps, not a current rollback/candidate inventory.
Use [NEXT_SESSION](NEXT_SESSION.md) for the active sequence and HANDOFF for the
installed app and completed candidate/rollback retirement.

The review required preserving its then-current installed/candidate identities. Sonny's later instruction makes
defect repair the active work, with Rust implementation deferred. Preserve the
validated bounded source repairs and open USB/native worker holds. Resolve the
crash before claiming a passing final-tree gate or publication; retain source,
package, installed and hardware evidence separately. The accepted staged Rust
direction has its own explicit sequence and cutover gates in the migration plan;
this review does not claim that a rewrite or defect fix has shipped.
