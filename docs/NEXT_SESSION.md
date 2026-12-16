# Installed baseline and next-session scope

SoundBox 227 is installed. Build 191 remains the accepted ground-zero baseline.
The complete unfiltered `./check.sh --render --workers 3` passed all 8,305 cases
exactly once: 8,177 offscreen and 128 Cocoa, plus rendering and seven mandatory
assertion faults. [HANDOFF](HANDOFF.md) records actual package/runtime evidence.
The installed binary retains its honest Git build 198/local dirty-build provenance;
source wrap-up does not restamp it. Sonny's wrap-up authorizes committing/pushing
the completed work and these notes.

## Stop here until Sonny returns

Sonny explicitly deferred the following new reports to the next session. Do not
implement them, replace/quit the app, cancel work, scan the connected device or
eject it during wrap-up. His actual 2,023-track folder export was still running;
screenshots show 92/2,023 at 19%, then 152/2,023 at 21%. Completion, final refresh,
firmware artwork display and ejection have not been verified. Earlier permission
to eject after testing does not authorize interrupting this user export.

## Requested work

1. **Time column:** long durations are elided (for example `1:02…`). Show full
   `HH:MM:SS`, including two hour digits, with suitable measured minimum/default
   width. Preserve shared/saved column behavior. Screenshots also contain many
   `0:00` rows; investigate whether those mean missing cached duration separately
   rather than assuming the audio is zero length.
2. **Live iPod dashboard:** managed tracks, iTunes tracks, Rockbox-only tracks and
   playlist counts should reflect export progress. Distinguish pending progress
   from committed catalog counts; use existing worker/cached facts instead of
   repeatedly scanning the device or reporting unsaved work as committed.
3. **iPod USB/CDJ role:** during the iPod export its USB page loses identity and
   storage facts, remains at Reading device/Reading playlists, and shows every
   My Settings value as Unavailable. Finder sees the volume, Contents, PIONEER/
   rekordbox and DEVSETTING.DAT, DJMMYSETTING.DAT, MYSETTING.DAT, MYSETTING2.DAT.
   Existing files alone do not establish valid parsed settings/catalogs. Trace
   role-keyed facts/cache ownership, blocked/deferred reads and retry/finalization;
   retain complete last-good presentation and make waiting/errors accurate.
4. **Independent export work:** Sonny wants the iPod role (including its coordinated
   iTunes/Rockbox transaction) and the USB/CDJ role to export concurrently with
   separate workers/queues and failure/cancellation outcomes, comparable to two
   separate CDJ USB targets. This is a requested change to current physical-command
   serialization, not existing support. Keep native iTunes+Rockbox as one dual
   transaction. Prove disjoint managed namespaces, fresh mount/source guards,
   journal/readback/ACK safety and Eject blocked until all physical owners join;
   simply removing the shared busy guard is insufficient. Cover separate USBs too.
5. **Fast local Track Info:** pressing `i` or the Info button in device Songs or
   expanded device-playlist tracks must open useful read-only information from
   cached/local snapshot metadata. The current iPod footer redirects users to the
   device view instead. Cover stock/dual and USB/CDJ selection routes. Bind exact
   device/role/song/occurrence ownership, show unknown fields honestly, and avoid
   synchronous device/source reads, media decoding or accidentally authorizing
   native metadata edits merely to open the dialog.
6. **Ordinary USB discovery:** a normal USB visible in Finder did not appear in
   SoundBox. Reproduce attachment while another export is active as well as idle;
   inspect mount discovery, role admission, polling suppression and deferred retry.

## Entry points and verification

Start with [devices](DEVICES.md), [gotchas](GOTCHAS.md) and the folder READMEs.
Relevant code: `desktop/stock_device_view.py` (Time and dashboard),
`desktop/usb_device_view.py` (facts/playlists/settings), `desktop/track_info.py`
(current iPod redirect), `desktop/app.py`, `desktop/devices.py`, mount watchers,
`desktop/device_browser.py`, `soundbox/device_operations.py`, and CDJ transactions.

Use disposable actual-widget/writer/readback journeys and independent review,
including dual-role contention, hot-plug while busy, retained first frames,
selection/drafts, isolated failure/rollback, fresh final refresh and joined Eject.
Check the local Info route with device reads deliberately unavailable, and duration
layout under Cocoa. Reuse existing fixtures and preserve meaningful oracles.
No hardware reconnection should be required for reproducible simulation failures.
Keep cohesive modules together; avoid mechanical splits or a new broad audit.

The prior segmentation/maintainability work is complete. Compact current receipts
and its comparison live in `build/source-review/artwork-segmentation-current`.
Initial actual launch preserved all captured bytes; later only the canonical
revision token and SoundCloud refresh timestamp advanced, with saved values,
3,317 referenced records, permissions, preferences and icon unchanged. That proof
predates Sonny's subsequent export and must not be presented as its current state.
BLUE/RGB pumping remains unresolved; it is not the next task ahead of these reports.
