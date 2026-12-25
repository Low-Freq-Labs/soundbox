# Contributing to SoundBox

Start with [setup](docs/getting-started.md), the [developer map](docs/developer-map.md)
and [runtime contracts](docs/runtime-contracts.md). [HANDOFF](docs/HANDOFF.md) records
the installed build; source changes can exist beyond that artifact. Read the
repository [instructions](AGENTS.md) before working on a change.

## Find the owner before editing

The [desktop](desktop/README.md) owns widgets, captured gestures and ordered
publication. The [engine](soundbox/README.md) owns source-neutral models, state,
native protocols and exporters without Qt. The [native runtime](native/README.md)
owns realtime audio and Metal rendering. Optional integrations go through the
[provider boundary](docs/release-boundaries.md).

Trace a change from its entry point to its worker, result and durable publication.
The [developer map](docs/developer-map.md) walks metadata saves, track loads and
device exports. A successful SQL call or a repainted control does not establish a
durable save. [Naming and structure](docs/code-style.md) explains the vocabulary.

## Make a reviewable change

Describe the concrete trigger and intended result. Keep one responsibility in a
change; preserve existing edits and public record/IPC/ABI formats. Prefer a
cohesive extraction with explicit inputs and results over moving methods into a
second class that still reaches through the whole window. Do not mix behavioral
changes with blanket formatting, renaming or test-fixture replacement.

Use disposable state and synthetic sources for development. Running the ordinary
source launcher opens real AppData. Device discovery, native library lookup,
Keychain and network access need their own isolation; test AppData alone is
insufficient. Follow [test isolation guidance](docs/GOTCHAS.md#hermetic-checks-and-frozen-packages).

Choose [focused checks](docs/test-release-gate.md) for the changed owner and its
callers. Writer/SQL/journal/ACK changes also require recovery checks. Before final
delivery, run the complete bare `./check.sh --render` with every discovered test
exactly once and no skips. Include actual coverage and remaining limits in the
change description; a focused pass is not the complete release gate.

## Provisioning limits

The full gate requires the pinned private offline references described in
[release provisioning](docs/test-release-gate.md#protected-offline-inputs). A fresh
clone does not contain those bytes. Request authorized fixture access from the
maintainer; do not substitute recordings, regenerate expected outputs or mark
missing references as skips. The suite planner can identify focused work that
does not need those references without importing tests.

The repository currently has no top-level project license declaring general
source reuse terms. Contribution and reuse terms remain a maintainer decision;
dependency notices describe their own components.

## Report evidence

Record the changed behavior, why the owner belongs there, relevant checks and
their source scope. For performance changes, retain first-use and repeat results
and explain what the measurement ends at. The [track-load probe](docs/player-performance.md)
measures complete cached player readiness without a live library.

Update the relevant behavior guide and short folder README. Keep private library,
account, device, permission and fixture contents out of changes and reports.
Building, testing and code review do not authorize operating somebody's real
library or device. Commits, publication and installation have their own scope.

## Review and verification

Fetch the latest main and branch from it. Use a dedicated pull request to
main for every change. Never commit or push directly to main. Include the
failure mode, regression evidence, user impact and remaining limits. Check
the [workflow scope](.github/workflows/README.md) and [agent rules](AGENTS.md).

CodeRabbit owns conversational review. Mark the PR ready and verify an actual
review covers the final changes. If automatic review is unavailable, comment
`@coderabbitai review`. Recheck legitimate findings, repeat validation for
changed inputs and resolve each discussion with evidence. Wait for Sonny's
explicit approval of the final revision before merging, even when GitHub
allows a solo maintainer to merge.

CodeAnt owns repository analysis and complementary PR security checks.
Keep all reports in an ignored, access-restricted `.audit/codeant/` directory.
Verify ignore status before writing. Never publish raw findings, credentials,
private fixtures or scanner exports in reviews, commits, CI output or artifacts.

1. Record the full baseline SHA, branch, scanner versions, filters, categories,
   run identity and errors. Preserve original exports and hashes. Track evidence
   by file and scanner, including unsupported, skipped and unknown paths.
2. Validate a candidate locally before scheduling a fix. Map the private record
   to the authorized task, regression evidence and PR. Keep public descriptions
   free of sensitive details. Preserve rejected findings with their rationale.
3. After an approved merge, check for an existing completed run on the merged
   SHA before triggering any scan. Confirm scope, trial or plan entitlement,
   incremental cost and retention of prior results. Obtain explicit approval
   before any charge. Keep supplemental requests on hold until verified.
4. Archive results separately by SHA and run. Compare equivalent scanner scopes
   and reconcile findings by rule, location and context. Confirm the regression
   check passes and the relevant scanner covered the changed file before
   marking a fix verified. Track missing coverage or failed scans as open.
