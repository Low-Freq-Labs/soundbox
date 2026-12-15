# Project layout and retention

The checkout separates maintained source from generated output, user state and
required private fixtures. Ignored paths are not automatically disposable.

## Maintained directories

| Directory | Purpose |
| --- | --- |
| [soundbox](../soundbox/README.md) | Qt-free library/state models, native protocols and exporters |
| [desktop](../desktop/README.md) | UI, controllers, captured intentions and worker ownership |
| [native](../native/README.md) | Audio/Metal deck, process guard and CDJ helper |
| [soundbox_personal](../soundbox_personal/README.md) | Explicitly admitted optional providers |
| [tests](../tests/README.md) | Generated fixtures, isolated regression cases and pinned fixture manifests |
| [scripts](../scripts/README.md) | Build, package, validation and maintenance tooling |
| [.github](../.github/README.md) | Explicitly dispatched offline macOS release validation |
| [assets](../assets/README.md), [profiles](../profiles/README.md) | Bundled visuals and package composition |
| [research](../research/README.md) | Offline prototypes; excluded from production imports/packages |
| [docs](README.md) | Current behavior and technical operating guides |

Authored folders have short README files reachable from the root README. Pinned
vendor trees retain their own bytes and upstream navigation; do not rewrite them
to make an intentionally reduced vendor checkout resemble upstream's full tree.

## Generated outputs

- `.venv/` contains pinned development dependencies; the installed app is independent.
- `build/native/` and `build/cdj/` contain source-run native outputs/tooling.
- `build/check/` contains validation inventories, scoped results and compact receipts.
- Packaging intermediates and candidates live under `build/` and `dist/`.
- Python, type-checker and test caches are reproducible generated state.

Build/check scripts recreate their own outputs. Cleanup identifies exact owned
paths; it never sweeps unrelated scratch, user data or mounted devices.

## Required inputs

`soundbox-ipod-ref/`, `soundbox-waveform-ref/` and `soundbox-cdj-ref/` contain private
offline fixtures, toolchains or recovery inputs. Their filenames can encode a
capture identity. Preserve required bytes regardless of that naming.

`scripts/check_fixtures.py` and tracked manifests in `tests/fixtures/` define the
required inputs. Environment overrides select preserved offline copies; live
mounts and aliases into device roots remain forbidden. Missing or changed inputs
fail preflight, rather than being silently regenerated or rebaselined.

The current default test inputs are the iPod `offline-lifecycle/20260926-163945`,
CDJ `offline-integration-20261028` and waveform `20261001` captures, plus the
Rust `toolchain-1.99` needed to build the helper. Older device captures, copied
exports and completed experiment data are not release-check prerequisites.
Retain compact summaries referenced by current documentation and the current
interactive player's dependencies; do not retain an experiment's full outputs
merely because its regression test remains active.

## User state

AppData holds `library.json` with referenced `.state-records/`, curated artwork,
preferences, authorities, original conversions and unfinished recovery. The
manifest and its records form one logical state. Use the repository to produce
portable snapshots; a manifest-only copy is incomplete.

Never wipe AppData to solve cache/player issues. Preserve current user edits,
original music/conversions, user backups and unknown or interrupted recovery.
Credentials stay in Keychain rather than state, fixtures or packages.

## Delivery cleanup

Keep one temporary previous application during a guarded installation. Once the
new app is verified and running, retire that app rollback, duplicate packaging,
completed diagnostics/captures, copied databases and state snapshots. Keep small
completion receipts; do not accumulate full archives.

This does not remove in-flight transaction recovery or required immutable fixtures,
and does not disable atomic publication. Device transaction payloads have their
own affected-object completion rules. [Runtime contracts](runtime-contracts.md)
provide the full lifecycle boundaries; [HANDOFF](HANDOFF.md) owns installed identity.
