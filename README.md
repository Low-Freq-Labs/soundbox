# SoundBox

Native macOS music-library app: rekordbox to USB, stock iPod and Rockbox, with a CoreAudio/Metal player.

**Build 191 is ground zero.** New work comes from Sonny's testing and explicit decisions.
There is no standing roadmap or backlog.

- [Installed baseline](docs/HANDOFF.md) · [Next session](docs/NEXT_SESSION.md) · [Instructions](AGENTS.md)
- [Start and build](docs/getting-started.md) · [Current documentation](docs/README.md)
- [Desktop](desktop/README.md) · [Engine](soundbox/README.md) · [Native](native/README.md)
- [Profiles](profiles/README.md) · [Optional personal providers](soundbox_personal/README.md)
- [Assets](assets/README.md) · [Offline technical tools](research/README.md)
- [Tests](tests/README.md) · [Tooling](scripts/README.md)
- [Contributing](CONTRIBUTING.md) · [Naming and structure](docs/code-style.md)

Use Python 3.14, Apple Silicon/macOS 14+, pinned requirements and .venv.
Choose local checks with ./check.sh --list-suites or --focus.
Before commit/push or wrap-up, run complete bare ./check.sh --render.

Preserve complete UI readiness, source audio, curation, durable saves and recovery.
Native source and device mutations retain separate exact permissions and guards.
Building does not authorize real-app input or source/device writes.
