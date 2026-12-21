# Installed SoundBox 247

Personal build 247 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,284 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture, including 3,323 referenced records. Launch refreshed
the app preferences. One previously reported imported track remains absent
from the native Collection.
The previous app, completed captures and duplicate packaging were moved to Trash.

## Fresh libraries and browsing

[Initial cleanup](first-launch.md) groups up to 64 title and artist fields
per transaction. The [browser](browser-responsiveness.md) retains unchanged
views and prepares track identities on the readback worker. A refresh can
still briefly interrupt navigation during sustained saves. Stress tests used
disposable database copies and verified completed groups.

[Browser rows](rekordbox-prep.md#browser-rows) stay aligned directly under the
headers. Collection, Artists, sidebar and device lists show complete 24-point
rows and leave the remaining space at the bottom.

## Missing recordings

Click the orange ! or right-click a missing song and choose **Relocate Missing
File**. The [location dialog](rekordbox-prep.md#missing-recordings) offers
automatic search, a shared preview player and manual selection. Installation
left the missing links untouched. Relocation saves and recovery were tested
on disposable libraries.

## Artwork

[Review covers](soundcloud-connection.md#artwork-matching) checks synced Likes
and saved results first when Likes are available. More offers online comparisons.
Matching checks uploader and editor credits, version labels and part numbers.
Choose cover art displays liked matches first and wraps previews to fit the
window. Existing artwork choices remain protected.
The install check verified saved curation and startup. It did not perform a live
cover replacement or test online search accuracy.

## Playback and export

- Regular constant-tempo grid nudges restore earlier counts across 0:00.
  The first visible beat can be 2, 3 or 4. Automatic detection is unchanged.
- The main RGB and BLUE lanes use cached audio detail to align sharp colour
  changes with sustained attacks, including softer hits and attacks at colour
  row boundaries. The BLUE overview uses detailed blue levels
  when every native preview column lacks the two BLUE fields.
- [Playback](PLAYER.md) follows the CoreAudio clock. Play and resume start audio
  immediately. The [RGB filters](waveform-rendering.md) reduce shimmer across
  all 13 zooms. At 92 and 128 pt/s, red regions receive stronger smoothing
  while other colors retain fine detail. The overview bypasses this filter.
  Occasional visual hitches remain most noticeable at 1500 pt/s.
  Reds can still look brighter when paused.
- [iPods](DEVICES.md) use their firmware-specific route. Only generic USB drives
  offer [CDJ export](cdj-usb-export.md). Existing CDJ files on iPods stay untouched.
- Up to five devices can export concurrently. Adding playlists extends the
  active session. Completion requires readback and durable acknowledgement.
  Cancel can preserve a verified subset. iPods retain the full request for Sync.
  On a generic USB, use Export to continue.

## Qualification and limits

Bare `./check.sh --render` passed all 8,766 tests, including 8,612 offscreen
and 154 native Cocoa cases, rendering and nine mandatory fault checks.
The steady playback check uses one continuous audio clock across all 13 zooms.
Play/pause while zooming has separate coverage.

Cold USB My Settings opens and very large selections can still delay a frame.
Rapid edits on two-hour grids can queue previews for several seconds.

The personal package verified 351 runtime modules, 135 notices, signing, the
private path inventory and isolated native, process, SQL and AES checks.
Build 247 was packaged from base revision `85ce994` with local changes. Its runtime source
fingerprint is `b249f2b1f9af403d0fc19efa59e93b0c6ab21037ec84bd30a72e94f3877d83e7`.
Local installation and launch receipts are in `build/source-review/perf247`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
