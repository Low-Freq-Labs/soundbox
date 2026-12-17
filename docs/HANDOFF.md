# Installed SoundBox 231

Personal build 231 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
the rekordbox library and playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture. The existing notice about a missing imported binding remains.
Previous apps and completed installation captures were moved to Trash.

## Current behavior

Native iPod and CDJ exports have independent target sessions across up to five
physical devices. Each physical disk has one copy stream; its other role may
prepare work in the background. Playlist additions extend their existing session
with retained captures, delta planning and cumulative unique progress. Native
playlist names use leaf names; CDJ retains folders. Device discovery and last-good
presentation are independent of another target's export. Local device Track Info
uses prepared read-only snapshots. See [devices](DEVICES.md) and
[CDJ export](cdj-usb-export.md).

Explicit Cancel publishes verified usable partial selections and preserves full
iPod intentions for later Sync. Zero usable requested songs preserve the existing
catalogs and unrelated playlist signatures, including during later additions.
Retained songs outside that request do not count as completed new work. Same-name
CDJ replacement matches within the same folder and retains songs used by other
playlists. Completion requires joined readback and durable intention ACK; 100%
during Finalizing is allowed. Source audio and conversion/removal permissions
remain separate from device export authority.

The footer has no Desktop/device dropdown and its panels use the surrounding
background. Selected device progress remains visible while browsing the library.
Order Save is disabled while its scoped device/durable owner remains active.
Duplicate Save cannot queue a stale writer after successful publication; a newer
durable arrangement survives an older writer and intermediate native capture.
Only matching joined final readback acknowledges an in-flight order. Cached facts
cannot acknowledge a future order merely because the catalog hash changed.
Native popup scrollbar ownership survives Python wrapper collection until actual
Qt view destruction. Hidden implicit device Sync cannot start from Settings;
explicit target-bound background requests retain their supported behavior.

## Qualification and limits

Bare `./check.sh --render` passed all 8,550 tests, including 8,408 offscreen and
142 Cocoa cases, rendering and seven mandatory fault checks. The fresh personal
package verified 346 runtime modules, 135 notices, signing, the known private
path inventory and isolated native, process, SQL and AES checks. Source fingerprint
`b6cde4f02976c36b011e10b5ee9d3559a4d1d0b9314431d29a0f4456f57d9c9f`
retains dirty local provenance. Receipts are in `build/source-review/device-export-current`.

The dual-boot iPod passed physical engine tests over Rockbox and Apple USB.
Rockbox covered reversal of the managed playlist order, additions, zero-usable Cancel,
three-song copy/Delete and partial cancellation with guarded recovery. Apple
covered two additions, temporary order changes and cancellation after one of
three copies. Both restored the original native database byte for
byte, stable manifest ownership, playlists, M3Us, artwork and settings.
The Apple partial test verified retained audio and artwork file identities and three source
digests. Temporary selections and audio were removed. Test copies omitted new
artwork. Firmware playback, physical GUI additions and five simultaneous physical
devices were not exercised.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
