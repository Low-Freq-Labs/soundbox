# Installed SoundBox 239

Personal build 239 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,282 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture. Only the application preference file changed at launch.
Previous apps and completed installation captures were moved to Trash.

## Current behavior

The approved RGB filters reduce shimmer at each zoom. Playback starts immediately
and moving frames follow the CoreAudio clock. Occasional missed refreshes remain
visible, especially at 1500 pt/s. See [waveform rendering](waveform-rendering.md).

iPods use their firmware-specific export. Generic USB drives use CDJ export.
Up to five physical devices can export independently. Each disk has one copy
stream. Playlist additions extend their existing session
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
playlists. Completion requires joined readback and durable intention ACK.
The device export footer reserves 100% for acknowledged completion. Source audio and conversion/removal permissions
remain separate from device export authority.

The footer keeps up to five active exports on one row at minimum window width.
Each target starts at 0% with its selected count. Additions update the count
immediately while the percentage recalculates. Cancel stays put until finalizing.
Successful exports briefly show Playlist Export Completed before returning to Ready.
Eject retires idle status for the departing attachment even on the Collection page.
When a mount disappears during eject, its rows remain disabled until the result
arrives. The sidebar and footer then update together.
CDJ preparation reports progress after confirmation while the counter tracks
songs transferred. The open USB playlist view refreshes after publication even
when a different drive is still exporting.
Custom iPod identifies dual boot. Newly written dual manifests include native tag
signatures. Exact saved numbered names no longer imply a source rename.
Export errors use short reasons without file paths, including on hover.
Failed operations clear after 12 seconds or when another export begins. CDJ reserves fresh paths for unowned placements
that fail native reuse checks. Repeat exports avoid duplicate database staging.
iPod drift checks decode a valid manifest once per fresh observation.
The USB overview is prepared before the connection publishes its sidebar row.
Read-only checks preserve Ready.
USB playlist and folder moves within their parent save automatically to Classic
and Plus. New moves during a save supersede the earlier desired order. Reopening
the page presents the draft until verified publication.
iPod Order Save is disabled while its scoped device/durable owner remains active.
Duplicate Save cannot queue a stale writer after successful publication; a newer
durable arrangement survives an older writer and intermediate native capture.
Only matching joined final readback acknowledges an in-flight order. Cached facts
cannot acknowledge a future order merely because the catalog hash changed.
Native popup scrollbar ownership survives Python wrapper collection until actual
Qt view destruction. Hidden implicit device Sync cannot start from Settings;
explicit target-bound background requests retain their supported behavior.

CDJ deletes have independent progress and cancellation per device. Catalog merges
retain native sibling positions where other rows are preserved. New siblings
append after the highest existing position in each format. CDJ captures prep
edits for the current selection before copying. Later edits apply on re-export.
Unrelated fresh local imports preserve active selected artwork and final iPod
observations. The current stock snapshot controls write format admission.
The browser reads complete selection ranges directly and asks Qt to resolve
partial selections.

## Qualification and limits

Bare `./check.sh --render` passed all 8,670 tests, including 8,518 offscreen
and 152 native Cocoa cases, rendering and nine mandatory fault checks.
The steady playback check uses one continuous audio clock across all 13 zooms.
Play/pause while zooming has separate coverage. Real-music trials also included
seeks and reported no audio underruns. Occasional visual hitches remain possible.
Device checks used isolated fixtures.

The personal package verified 349 runtime modules, 135 notices, signing, the
private path inventory and isolated native, process, SQL and AES checks.
Source fingerprint
`9dedf5b8658e5e90ff352a28606277298bbf99cb9fe3e657c875c75931f2c76d`
retains dirty local provenance. Receipts are in `build/source-review/scroll239`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
