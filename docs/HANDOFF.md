# Installed SoundBox 238

Personal build 238 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,282 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture. Only connection metadata and application preferences changed at launch.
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
Read-only checks preserve Ready and both USB roles use the same table geometry.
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

Bare `./check.sh --render` passed all 8,665 tests, including 8,516 offscreen
and 149 native Cocoa cases, rendering and nine mandatory fault checks.
The final run passed the unchanged playback timing and editor draft checks
that were intermittent in earlier runs. Device and cloud failure checks for
this build used isolated fixtures. They do not measure physical export speed
or live cloud availability.

The personal package verified 349 runtime modules, 135 notices, signing, the
private path inventory and isolated native, process, SQL and AES checks.
Source fingerprint
`0867ef40f83d029ba44b674bc2c07f630c571eb5c06bcdf9ce0e3f456dabd706`
retains dirty local provenance. Receipts are in `build/source-review/footer238`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
