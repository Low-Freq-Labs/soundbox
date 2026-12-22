# Installed SoundBox 249

Personal build 249 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,284 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. After startup, the full portable state matched
the pre-install capture. All 3,324 referenced records were verified before launch.
The pending grid and title edits and conversion warning remain saved.
One previously reported imported track remains absent from the native Collection.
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

- [Grid edits](rekordbox-prep.md) preserve the parent tempo and beat phase through
  repeated Half, Double and nudge operations on supported constant grids.
  A blocked save can stay pending across quit and reopen.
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

The complete render gate passed 8,860 cases including 160 Cocoa cases.
All 13 fault checks detected their intended failures. Separate stress checks
passed 15,936 row comparisons across 2,656 real constant-tempo WAV grids.
Copied-library checks verified Set, tempo changes, nudges and cold reopen.

Across three copied tracks, three waveform modes and 13 zoom levels, 116 of
117 playback windows met the 120 Hz timing criteria. One BLUE window at
256 pt/s showed a 25 ms gap against a 17.5 ms limit. No audio underruns
were recorded. Intermittent presentation gaps remain unresolved.

Cold USB My Settings opens and very large selections can still delay a frame.
Rapid edits on two-hour grids can queue previews for several seconds.

The personal package passed composition, signing, private path inventory
and isolated native, process, SQL and AES checks. Build 249 was packaged
from base revision `d6883e0` with local changes. Its runtime source fingerprint
is `e5cd6645845ed20367fdd2fa6e685d1605210add9a341c5767478860b7d40b7c`.
The local installation receipt is in `build/source-review/install249`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
