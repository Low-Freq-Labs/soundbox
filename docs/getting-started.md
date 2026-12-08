# Getting started

SoundBox browses and prepares a rekordbox library, plays tracks and exports
selected playlists to USB or supported iPods. These guides describe the 191
baseline; [HANDOFF](HANDOFF.md) identifies the actual installed artifact.

## Install

The Apple Silicon package replaces the application without copying another user's
library, credentials, curation or native permissions. Quit SoundBox normally and
let accepted work finish before installing. Open it from Applications afterward.
See [macOS installer](macos-installer.md) for signing and package checks.

Fresh setup has three pages: choose the library, choose cleanup or original
metadata, and independently opt into automatic artwork. [First launch](first-launch.md)
describes source binding and cancellation. Existing installations retain settings.

## Run from source

Use Apple Silicon macOS 14+, Python 3.14.10, CMake 3.24+, Apple's command-line tools and
the pinned requirements. CDJ rendering uses the pinned isolated Rust kit.
`SOUNDBOX_RUST_KIT` can select its equivalent installed toolchain. A packaged app
needs neither Python nor that kit.

```sh
python3.14 -m venv .venv  # verify python3.14 reports 3.14.10
./.venv/bin/python -m pip install -r requirements.txt
./build_native.sh
./build_cdj.sh
./.venv/bin/python soundbox_app.py
```

The scripts expect `.venv`. Source launch uses real AppData. Use the supplied
isolated test/render harnesses for development rather than a live source/device.
Native-deck failure disables playback with a diagnostic while library work remains.

## Everyday use

1. Browse a stable native snapshot or explicitly import audio.
2. Edit supported metadata, My Tags, organization, cues and grids. Native changes
   persist through their own permission, writer, readback and durable ACK path.
3. Double-click to load a track. Space plays/pauses; C is held CUE. See [Keyboard](KEYBOARD.md).
4. Export selected playlists to a chosen destination. Generic USB uses explicit
   Export/Delete; supported iPods retain firmware-specific Sync.
5. Eject before disconnecting; Eject does not start a final catalog scan.

Regular playlists retain authored occurrence order; Collection and intelligent
playlists default newest first. Header sorting changes only the view.

A stock iPod can also expose a separate USB/CDJ role sharing the same physical
busy/Eject owner. Configure creates missing CDJ setup after consent without
formatting. [DEVICES](DEVICES.md) describes media/firmware and transaction limits.

## Check and build

```sh
./check.sh --list-suites
./check.sh --suite metadata rb-db --level recovery --plan
./check.sh --focus tests/test_sidebar_layout.py
./check.sh --render
./build_app.sh personal 191
./build_app.sh public
```

The full gate runs directly before publication/wrap-up. Focused results are not a
full gate. A local personal build number labels the actual new artifact; it does
not change Git revision, dirty state or an installed binary's identity.

Build outputs are `dist/personal/Soundbox.app` and `dist/public/Soundbox.app`.
Building does not install or authorize real-app/native/device control.
[Runtime contracts](runtime-contracts.md) govern a guarded handoff.

User state is under `~/Library/Application Support/LowFreqLabs/Soundbox/`; logs are
under `~/Library/Logs/Soundbox/`. Never wipe state to fix a cache/player issue.
Use bounded Fix Missing Links rather than guessing replacement paths.
