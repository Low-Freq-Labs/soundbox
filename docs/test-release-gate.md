# Validation and release gate

The gate validates the current source tree. It does not certify a real rekordbox
session, a recipient account, physical player behavior or an installed app's identity.
Current artifact and installation facts belong in [HANDOFF](HANDOFF.md).

## Environment

Use the project `.venv` with Python 3.14 and pinned `requirements.txt`. Native
checks require Apple Silicon macOS 14 or later, Apple's build tools, CMake and
the pinned Rust kit. Fixture encoders require the configured FFmpeg/LAME tools.
Build the native audio and CDJ helpers through the repository scripts; do not
substitute a globally installed helper or silently omit an unavailable backend.

Tests use owned temporary roots and isolated settings. Qt test mode alone does
not suppress source, account or device discovery: each harness must also install
the relevant discovery and credential guards before constructing its services.
Never point generated writer fixtures at live AppData, a real native library,
Keychain, a physical device or another application's session.

## Choose focused coverage

```sh
./check.sh --list-suites
./check.sh --suite tags playlists --level integration --plan
./check.sh --suite tags playlists --level integration
./check.sh --focus tests/test_sidebar_layout.py
```

Named suites combine without duplicating tests. Levels are cumulative:
`quick`, `integration`, then `recovery`. `--plan` lists the selected coverage
without importing the tests. Focus selectors accept a test file or dotted
module/class/method; use the runner's selectors rather than pytest syntax.

Choose coverage by the changed responsibility and its callers. Native SQL,
authority, journal, receipt and canonical ACK changes require the affected
recovery cases, including process loss and refusal before mutation. Combine the
shared native infrastructure with the affected domain. Worker/state changes also
need lifecycle, cancellation, Restore and shutdown coverage. UI appearance or
macOS input changes need the relevant Cocoa/render checks.

Focused evidence is recorded as focused evidence. It does not become a full-gate
pass because several modules passed separately. Repeat a passing focused check
only when its inputs changed or an unresolved concern requires it.

## Complete gate

Run the complete gate on the intended final tree before commit, push or wrap-up:

```sh
./check.sh --render
```

Run this command directly. A wrapper, selected subset, skip, substituted fixture
or weakened assertion is not an equivalent release gate. The gate includes
layout/dependency/lint/type checks, native builds, protected fixture validation,
and the complete discovered test inventory. Offscreen/UI/GPU work is partitioned
across isolated Qt processes while keeping a module's fixtures together. Native
Cocoa checks run serially with fresh process ownership.

Every discovered test must run exactly once. Missing or duplicated tests,
failures, errors, skips and expected-failure substitutions prevent acceptance.
The final verifier compares inventory and selected/executed reports across the
phases; process exit status alone is insufficient. Timing weights affect
scheduling only, never eligibility. The timing updater accepts complete passing
reports rather than learning from partial or failed runs.

Reports under `build/check` identify selection, platform, outcomes and timing.
Keep compact current result receipts. Completed copied databases, state captures,
package scratch and other diagnostic payloads follow the cleanup rules in
[PROJECT_LAYOUT](PROJECT_LAYOUT.md); unfinished recovery is preserved.

## Protected offline inputs

`scripts/check_fixtures.py` validates the required reference roots and their pinned
manifests. These inputs live outside the documentation tree and remain protected
when documentation is replaced. The supported overrides are:

- `SOUNDBOX_IPOD_CAPTURE` for the offline iPod lifecycle capture.
- `SOUNDBOX_WAVEFORM_REFERENCE` for native waveform references.
- `SOUNDBOX_CDJ_REFERENCE` for the CDJ integration reference.

The waveform and CDJ manifests in `tests/fixtures` pin the required bytes.
Unavailable private fixtures are a setup failure, not permission to regenerate,
rebaseline or replace them with weaker samples. Live `/Volumes` and `/dev` inputs,
including aliases and symlink escapes into those locations, are rejected by the
offline reference path checks.

Filesystem cases use disposable FAT32/exFAT images with temporary non-browsable
mounts. They do not enumerate or erase physical devices. Detach only the captured
owned session without force; retain its backing image if detach fails. A mount or
filesystem failure stays a failure rather than becoming an APFS fallback or skip.

## Evidence boundaries

Meaningful native writer checks use encrypted temporary databases, real source
observations, typed CAS, shared ownership, journals, readback and canonical ACK.
An injected store can test orchestration but cannot stand in for production
admission. Positive synthetic schema bindings must be identified as synthetic;
they do not establish new native Main/reopen acceptance.

Package checks compare the actual built runtime and profile composition with the
validated source. They do not restamp an older binary or install it. A runtime
handoff follows the guarded install/relaunch procedure in
[runtime contracts](runtime-contracts.md). Building or testing grants no automated
control of real applications, live-source writes, account access or device work.

See [getting started](getting-started.md), [developer map](developer-map.md),
[installer](macos-installer.md) and [device boundaries](DEVICES.md).
