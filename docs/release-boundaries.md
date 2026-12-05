# Package and provider boundaries

SoundBox has one shared core with explicit personal/public package profiles.
A profile describes the modules and actions included in an artifact. It is not
permission to write a native library, access an account or operate a device.

## Shared core

Both profiles retain library browsing, local metadata/curation, player/prep,
canonical state, local artwork, supported native editing, USB/CDJ export and
firmware-specific iPod management. Removing an optional provider must not remove
core persistence, source guards, device recovery or local file selection.

| Owner | Responsibility |
| --- | --- |
| Core | Library/state identities, native authority, source transactions and exporters |
| Provider registry | Resolve admitted module/action availability |
| Personal discovery provider | Optional online artwork/search implementation |
| Personal connection provider | User-supplied account credentials and public-likes index |
| UI | Present only actions available in the signed package profile |

Public excludes the personal SoundCloud modules and their withheld dependencies.
It retains local Choose artwork and source/device functionality. Optional online
ranking/search is unavailable when its implementation is excluded; it cannot be
enabled by changing a preference or environment variable in a packaged app.

## Composition

`Soundbox.spec`, `profiles/` and `scripts/build_composition.py` define composition.
The signed manifest and bundled module inventory are checked together. Personal
is the source build default; public is explicit. Development may select a public
profile before startup, while packaged admission comes from the bundle.

```sh
./build_app.sh personal 191
./build_app.sh public
```

Personal output and public output are separate. Compare their complete first-party
code inventories, startup bytes and expected native components; a successful
PyInstaller invocation alone does not prove composition or provenance.

## Provider contract

`soundbox.providers` defines typed interfaces and action admission. Personal code
stays behind that boundary. Core does not import research/tests or infer a
provider's presence from saved account metadata.

Providers return observations and optional results; canonical curation remains
core-owned. Account changes do not erase manual artwork, blocks, edits or recovery.
Local matching and export use captured effective data rather than a live account.

Code preparation before interaction does not read credentials or make requests.
Actual account/network jobs run on an owned worker and remain serialized through
cancellation, completion and join. Test/isolated modes suppress real account access.

## Privacy and delivery

Packages carry no personal library, authority, curation, artwork/photo collection,
account registration, credentials, tokens or device identity. Users supply their
own optional connection and select their own native source. Native grants bind
the actual source/version/schema and existing durable operation.

Credentials live in Keychain, never source, logs, canonical backups or build output.
Disposable provider indexes remain separate from library state. Personal packaging
does not itself establish account/service compatibility or redistribution rights.

Source validation, package composition, installer payload verification, installed
runtime identity and another user's external-service/device experience are
separate checks. Describe only the scope actually verified.

See [SoundCloud connection](soundcloud-connection.md),
[macOS installer](macos-installer.md) and [test-release-gate](test-release-gate.md).
