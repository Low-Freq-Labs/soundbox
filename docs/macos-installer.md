# macOS installer

`Soundbox-macOS-arm64.pkg` installs the personal application on Apple Silicon Macs
running macOS 14 or later. The same package supports a first install and an upgrade.
It contains `/Applications/Soundbox.app`, without credentials, musical curation,
media, device identity or another user's native permissions.

## Install and update

Quit SoundBox normally and let its workers finish before opening Installer. Keep
it closed until installation finishes, then open it from Applications. First
launch chooses the user's library and independent cleanup/artwork options; see
[first launch](first-launch.md). Each library uses its own native admission.

The installer replaces the application bundle and preserves AppData, Keychain
items, source libraries, artwork, original conversions and unfinished recovery
outside that bundle. It never launches or terminates SoundBox. Its native
preinstall checker refuses a running app/helper or an unverifiable process
observation. It checks enclosing apps even for renamed helpers. An exact
SoundBox identifier takes precedence. An unrelated app with unreadable
metadata can also block installation through the existing verification error.
For an existing target it accepts up to 1 MiB of metadata
from the bundle’s own regular `Contents/Info.plist`. It refuses symbolic links
at the bundle, `Contents` or plist. A per-user AppData instance check protects
existing users without assuming a particular home directory. App launch during
replacement is unsupported.

The application is locally signed; the installer is unsigned and not Apple
notarized. This is not a Developer ID distribution. If macOS blocks an official
download you trust, review the named item in System Settings → Privacy & Security.
Do not disable Gatekeeper globally or change another application's attributes.

Settings → General → Updates provides an explicit **Check for Updates…** action.
It reads the latest stable release from `Low-Freq-Labs/soundbox`, using the system
trust store. It accepts tags of the form `v1.0.0-build.N` and one exact
`Soundbox-macOS-arm64.pkg` asset. A newer personal build offers **Download
installer**, which opens that official asset in the browser. There is no startup
request, background download, automatic installation or automatic quit. Public
builds do not use this personal update channel.

## Build the package

Run the [complete gate](test-release-gate.md) on the intended final source, then
build the personal app. A distributable package requires clean source and complete
signed provenance. A local personal build with an explicit number remains a local
candidate and cannot bypass the distributor's provenance checks.

```sh
PYTHONPATH=. .venv/bin/python scripts/package_macos.py \
  --app dist/personal/Soundbox.app \
  --output dist/installer/Soundbox-macOS-arm64.pkg
```

Use the app path produced by `build_app.sh`. The package tool verifies the strict
signature, build profile and first-party runtime modules against source. It stages
one app, compiles the recipient preflight checker and invokes Apple's
`pkgbuild`/`productbuild`. It then expands the finished package and compares the
complete app payload. An existing output path is refused. The adjacent receipt
records actual package/executable hashes, source identity, build and signing scope.

The official stable asset name supports
`/releases/latest/download/Soundbox-macOS-arm64.pkg` across versions. Source gate,
package verification, publication and installed runtime identity are separate
facts. Never restamp an older app to claim a new build.

Installer tests build/expand generated packages and use an owned helper process.
They do not invoke Installer, write `/Applications` or read live AppData. Actual
installation follows [runtime contracts](runtime-contracts.md): retain one
previous app temporarily and retire it after the replacement is verified running.
See [release boundaries](release-boundaries.md) for package privacy and profiles.
