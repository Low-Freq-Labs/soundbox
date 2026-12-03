# Documentation

- [Handoff](HANDOFF.md): current source/install state; [next session](NEXT_SESSION.md): exact parallel start roster and scope.
- [Getting started](getting-started.md): prerequisites, source launch and build commands.
- [Architecture](ARCHITECTURE.md) · [Player](PLAYER.md) · [Devices](DEVICES.md)
- [Runtime contracts](runtime-contracts.md): detailed source/state/lifecycle safety rules.
- [Gotchas](GOTCHAS.md): implementation traps; [Keyboard](KEYBOARD.md): action/hold semantics.
- [Release gate](test-release-gate.md) · [Public/personal boundaries](release-boundaries.md)
- [First launch](first-launch.md): library selection, cleanup/artwork choices and curation rules.
- [macOS installer](macos-installer.md): app-only beta installation, upgrades and signing scope.
- [Release execution plan](rc-beta-checklist.md) · [Agent packets](release-workstreams.md) · [Requirement ledger](rc-beta-ledger.json) · [Human-readability audit](maintainability-audit.md)
- [RC execution](rc-beta-results-2026-11-26.md): dated results, confirmed blockers and action/write inventories.
- [Physical USB execution](usb-physical-results-2026-11-26.md): authorized TEST-2 evidence and separate manual/firmware boundaries.
- [RC write ledger](rc-write-ledger.md): ownership/proof; [USB isolation proposal](usb-write-isolation-design.md): unaccepted architecture option.
- [Roadmap](ROADMAP.md) · [Rust rebuild](rust-migration.md): accepted direction and migration sequence; [Ideas](IDEAS.md): uncommitted UX proposals.
- [Project layout](PROJECT_LAYOUT.md): fixtures, generated output and protected retention.
- [Performance evidence](performance-audit.md): dated measurements and remaining costs.
- [Shared-library audit](shared-library-audit-2026-11.md): current feature coverage, curation preservation and native gaps.
- [Native prep](rekordbox-prep.md) · [Playlist ordering](native-playlist-order.md): accepted source domains, exact occurrences and durable pending edits.
- [Critical-path audits](critical-audit-2026-11.md) · [Reentry review](reentry-review-2026-11-28.md); [background source record](background-source-2026-11-27.md): dated local checks and holds.
- [Archive](archive/README.md): historical evidence, never new action authority.

Keep folder READMEs within 25 lines; link to a focused reference rather than copying it.
Separate current behavior, proposed work and dated evidence. Never copy old approvals into new work.
Run `PYTHONPATH=. ./.venv/bin/python scripts/check_layout.py` from the root after documentation changes.
