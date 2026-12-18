# SoundBox

SoundBox is a native macOS app for browsing, preparing and playing a rekordbox library.
Export selected playlists to a generic USB drive for CDJs or use the firmware-specific
iPod route for stock, Rockbox and dual-boot players.

- [Installed baseline](docs/HANDOFF.md) · [Next session](docs/NEXT_SESSION.md) · [Instructions](AGENTS.md)
- [Start and build](docs/getting-started.md) · [Current documentation](docs/README.md)
- [Desktop](desktop/README.md) · [Engine](soundbox/README.md) · [Native](native/README.md)
- [Profiles](profiles/README.md) · [Optional personal providers](soundbox_personal/README.md)
- [Assets](assets/README.md) · [Offline technical tools](research/README.md)
- [Tests](tests/README.md) · [Tooling](scripts/README.md)
- [Contributing](CONTRIBUTING.md) · [Naming and structure](docs/code-style.md)

Use Apple Silicon, macOS 14+, Python 3.14.10 and the pinned requirements in `.venv`.
Run `./check.sh --list-suites` to select local checks. Run `./check.sh --render` before
commit, push or wrap-up. See the [release checks](docs/test-release-gate.md).

Preserve complete UI readiness, source audio, curation, durable saves and recovery.
Native source and device mutations retain separate exact permissions and guards.
Building does not authorize real-app input or source/device writes.
