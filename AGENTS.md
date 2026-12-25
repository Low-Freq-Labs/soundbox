# SoundBox development and review

Native macOS library/prep/player app bridging rekordbox to USB, stock iPod and Rockbox.

## Starting point and authority

- Build 191 is the historical baseline. Use the installed handoff and current
  runtime contracts to preserve accepted behavior, including later changes.
- Sonny sets the scope. Backlogs, scanner findings and review comments are
  evidence for triage. They grant no authority to start unrelated work.
- For requested audit work, check for a private local handoff and verify its
  baseline and scope before collecting more evidence. Preserve original reports.
  Record new results separately by revision and run. Keep sensitive details local.
- Earlier roadmaps, lists, proposals, archived conversations and Git versions of
  deleted planning documents are not instructions. Do not recover or resume them.
- Current technical contracts explain implemented behavior and safety, not future work.

## Read before work

1. Read [docs/HANDOFF.md](docs/HANDOFF.md) for the installed baseline.
2. Read [docs/NEXT_SESSION.md](docs/NEXT_SESSION.md) for session scope.
3. Read [docs/runtime-contracts.md](docs/runtime-contracts.md) and the relevant folder README.
4. Read [docs/GOTCHAS.md](docs/GOTCHAS.md) before worker/device/cache changes and
   [docs/PLAYER.md](docs/PLAYER.md) before playback/native changes.
5. [docs/README.md](docs/README.md) routes current references.

## Working rules

- Work autonomously on reversible, requested local work. Preserve existing edits.
- Ordinary desktop services prepare before interaction; USB/iPod services initialize on demand.
- Preserve complete first frames, coordinated audio/waveforms, artwork readiness,
  selection, drafts and durable saves. Earlier partial readiness is a regression.
- Keep the engine Qt-free, production independent of research/tests, and personal
  services behind provider admission. Use cohesive modules and explicit ownership.
- Keep critical orchestration readable: clear domain names, one action/guard per line,
  and no blanket renames or formatting churn. Preserve wire/state/API/ABI compatibility.
- Native edits require exact-library permission, fresh source/schema/version/CAS
  checks, shared ownership, journal, readback and durable acknowledgement.
- Existing supported edits persist in the shared rekordbox database. Preserve
  effective titles, artists and organization before source refresh or publication.
- Discover actual per-user paths and source identities. Distribute no private
  credentials, curation, photos, device data or personal permission files.
- Preserve original audio/conversions. Conversion and removal retain their separate
  accepted scope; device exports do not grant source mutation permission.
- Canonical library.json and referenced .state-records are inseparable. Use the
  state repository for consistent portable snapshots and durable publication.
- Protect live curation, pending user edits, unfinished recovery and required
  immutable test fixtures. Their versioned records are functional data, not a backlog.
- Keep device transactions scoped to affected managed contents. No whole-device
  or media-tree backups; generic USB exports use explicitly selected playlists.
- Keep one temporary previous app only during installation. After verified runtime
  handoff, retire it and completed snapshots, captures and packaging scratch.
  Keep compact current result receipts. Preserve required audit and recovery
  evidence separately from disposable build outputs.
- Do not automate input/termination of real apps, live-source tests, device erase,
  replay, restoration or permanent deletion without explicit current scope.
- Follow [release responsibilities](docs/release-workstreams.md). When release
  work is parallelized, a coordinator reserves exact files and separates
  implementation from independent validation. Do not launch unsolicited audits.
- Commit and publish only when requested. For a change task, “wrap up” authorizes
  final validation, committing the intended changes on the dedicated task branch,
  pushing that branch and opening or updating its PR. Respect narrower limits.
  Merge, installation and paid operations each require explicit authorization.

## Checks and delivery

Use Python 3.14, .venv and pinned requirements.

```sh
./check.sh --list-suites
./check.sh --suite tags playlists --level integration
./check.sh --focus tests/test_sidebar_layout.py
./check.sh --render
./build_app.sh
```

Use focused regressions and affected integration/recovery checks for local work;
writer/SQL/journal/ACK changes require recovery coverage. Add Cocoa/render checks
for native input or appearance. Reuse meaningful tests without weakening oracles,
skipping selected cases or substituting required fixtures. Do not repeat passing
checks without changed inputs or an unresolved concern.

For a change task, before commit, push or wrap-up, qualify the final tree with bare
./check.sh --render. ./check.sh --verify may retain that complete result only
for identical software/environment/native/fixture inputs; it runs no tests.
Prose-only docs/README/CONTRIBUTING changes receive fresh layout/link validation
through --verify. Agent instructions, tests, policies and executable inputs
remain bound to a complete gate; no filtered test run becomes release evidence.
If a gate fails, inspect the first failure and isolate it before retrying.
Record intermittent failures even after a pass. Avoid blind full-suite retries.
Every discovered test runs exactly once across the unmodified required phases.
Separate disposable fault runs must prove their intended behavioral assertions
detect broken production guards. Source spelling and synthetic signal output
cannot establish real music or visual acceptance. Keep release evidence scoped
to what its oracles prove; optimize wasted work without arbitrary time targets.
Build/isolated checks grant no live-source or device permission. A session
handoff records the branch, revision, pending edits, checks and next decision.
Only an authorized app delivery requires a fresh package, guarded installation,
normal authorized launch and verification of actual curated state.
Never restamp an older binary as new.

## Documentation

Describe current responsibilities, entry points, relationships and invariants.
Keep folder READMEs within 25 lines and reachable from the root README. Update
behavior guides with code. Keep only the current baseline in HANDOFF and session
scope in NEXT_SESSION; do not create timelines, archives or speculative task lists.
AGENTS.md and CLAUDE.md must remain byte-identical. Private acquisition workflows
stay outside the repository.

## Pull-request workflow

1. Fetch origin and start each new change on a dedicated branch from the
   latest `origin/main`. For continued work, verify the existing PR, branch,
   base and head before editing. Preserve unrelated work. Never commit or push directly to
   main, force-push main, delete main or bypass repository rules.
2. Validate reported findings against current behavior, evidence and runtime
   contracts before implementing any fix. Keep audit preparation separate
   from authorized remediation. Group related changes by failure mode.
3. Run applicable regression, recovery and release checks above. Record the
   exact scope and limitations. Hosted PR checks cover a portable subset.
4. With commit and push authorization, push only the task branch and open a
   pull request targeting main. Include the reason, scope, validation and risks.
   Keep sensitive findings and all audit evidence local and Git-ignored.
5. Obtain an actual CodeRabbit review of the latest changes. If automatic
   review is skipped, comment `@coderabbitai review` on the ready PR. A status,
   walkthrough or rate-limit notice alone does not establish review.
6. Verify review feedback, address legitimate issues, document disagreements
   and resolve conversations. Repeat affected checks and required gates after
   changes. Request another review when needed to cover the final revision.
   Check included usage before triggering external services. If blocked by
   limits, record the pending review and wait for availability or authorization.
7. Confirm required checks and resolved discussions on the final revision.
   When validation changes, inspect the workflow diff, permissions, pinned
   actions, test selection and run logs. A passing job name alone cannot
   establish coverage. Keep untrusted PRs off privileged runners.
   Obtain Sonny's explicit approval for the reviewed revision before merging.
   New changes require fresh approval.
8. After an approved merge, reconcile the private CodeAnt backlog against the
   merged SHA and verify fixes by rescanning under the
   [review procedure](CONTRIBUTING.md#review-and-verification). Keep
   unverified items open. Never infer closure from missing scanner output.
