# SoundBox architecture

SoundBox separates desktop interaction, canonical user state, native library
transactions, playback and device exporters. This guide describes current
responsibilities; build 191 remains the accepted behavior baseline.
[HANDOFF](HANDOFF.md) records the actual installed artifact separately.

## Layers

| Layer | Responsibility |
| --- | --- |
| `desktop/app.py` | Window composition, navigation, controller wiring and lifecycle coordination |
| `desktop/application.py`, `desktop/startup.py`, `desktop/startup_preparation.py` | Entry dispatch, responsive splash, joined preparation and one-time state/service handoff |
| `desktop/` | PySide6 presentation, captured user intentions and joined background work |
| `soundbox/` | Qt-free models, state repositories, native protocols, analysis and exporters |
| `native/` | Native playback/rendering, process guards and the CDJ tool |
| `soundbox_personal/` | Providers admitted by the personal package profile |
| `research/` | Offline investigation; never a production dependency |

Ordinary pages and services prepare before interaction. Device pages/backends
initialize on demand. Selected artwork is complete before Track Info first appears.
Production launch shows the centered logo before importing the desktop runtime.
Startup workers load state and snapshot metadata, normalize artwork and start
helpers. The main thread constructs Qt widgets and reveals the complete window.
The startup owner retains the instance lock and joins preparation on early Quit.
Playback and waveform readiness publish together; partial frames and lost drafts
are regressions, even if an earlier callback would reduce a timing measurement.

## Library identities

`Library` carries source kind, path and library ID. `Track.track_id` is a logical
SoundBox key; a registered import can retain it while `source_native_id` identifies
the native record. Native UUID and exact raw path also bind a write.

A path or numeric ID alone does not establish identity across libraries.
`native_identity` and `shared_imports` project verified native bindings into logical
IDs without rewriting native musical data. Missing or conflicting bindings remain
unavailable instead of being attached to another song.

Readers snapshot native DB/WAL bytes and open only private copies. A cached
Library supplies presentation and prepared observations, not write permission or
permanent freshness. Raw native metadata remains typed through reader IPC/cache.

## Canonical state

`state_repository`, `state_io` and `state_records` own `library.json` and its
referenced `.state-records/`. They form one logical state. A portable snapshot
materializes those records; copying the manifest alone is incomplete.

Repository and StateArea generations fence state replacement. Ordinary revisions
and selected-value proofs have their own ownership. Background patches freeze
selected values and merge only their committed leaves, preserving unrelated
preferences and newer edits. An external canonical writer invalidates stale work;
error reporting must not save an older queue over the newer state.

Restore closes admission, joins workers and canonical publication, then replaces
state through the repository's journal. Unknown or failed recovery stays intact.
Credentials and disposable account indexes are outside canonical library backups.

## Native edits

Rekordbox 6.x uses a strict numeric family policy. Unknown versions, mixed major
installations and 7.x remain unavailable. Each operation still binds the actual
library ID, supported schema, physical source, protocol and recovery root.

`native_permission_catalog` describes supported protocols. Permission observation
prepares availability without granting writes. An existing durable user operation
can bind a missing qualified domain through `native_permission_admission` and
`native_permission_repository`. Existing narrower, revoked or incomplete records
are never automatically expanded or re-enabled.

`desktop/native_permissions.py` captures exact canonical intent for that binding.
Scoped permissions retain fresh intent proof on subsequent operations. Original
valid legacy records and explicitly supplied factories retain their own semantics.

The shared source FIFO owns a worker through finished delivery and join.
`native_transaction` and `native_source_ownership` provide physical exclusion,
fresh guards and shared recovery. Domain modules retain their own SQL allowlists,
request formats, preconditions and recovery laws. Permission in one domain grants
nothing in another.

Native commit is followed by independent readback and durable canonical ACK before
verified Library publication. Retry reconciles the same request/receipt; it does
not invent a replacement operation or restore an older whole database.
See [native prep](rekordbox-prep.md) and [playlist organization](native-playlist-order.md).

## Background ownership

`TaskOwner` adopts tasks before start and retains them through queued completion
and actual join. Cancellation stops at a safe boundary; a timeout does not authorize
destroying a writer. Shutdown closes admission before draining accepted work.

Source selection, state replacement and physical media transitions keep their
captured owners. Late callbacks cannot publish into a newer source or replace
newer drafts. Idle notifications schedule work without taking ownership themselves.

## Playback and analysis

The native deck owns realtime audio, transport and renderer boundaries. Desktop
workers prepare complete track-dependent data; UI timers do not decode audio or
walk a media tree. Native-deck failure disables playback with a diagnostic while
library management remains available.

Local detection results, manual prep, native saved analysis and display caches are
distinct. Initial native WAV and CBR publishers have separate bounded profiles.
Detection completion and explicit import ACK atomically stage only their selected
native-publication jobs. A new scoped grant never opts unrelated saved results
into publication. [PLAYER](PLAYER.md) owns playback details.

## Devices and providers

Generic CDJ USB, stock iPod, dual iTunes/Rockbox and Rockbox exporters retain
separate formats and transactions. A physical device can expose multiple roles
while sharing one busy/Eject owner. Export snapshots preserve source audio and
full source/target separation. [DEVICES](DEVICES.md) describes those routes.

Package profiles admit optional modules/actions explicitly; settings cannot enable
excluded personal code. Providers do not own native source authority or canonical
state. [Release boundaries](release-boundaries.md) describes composition.

Use [developer-map](developer-map.md) for entry points and
[test-release-gate](test-release-gate.md) for checks. Source validation, packaged
identity, installed behavior and physical-device verification are separate facts.
