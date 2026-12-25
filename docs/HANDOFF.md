# Installed SoundBox 264

Personal build 264 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,284 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. After startup, the full portable state matched
the pre-install capture. All 3,326 referenced records were verified before launch.
Startup rewrote the manifest without changing portable state.
Collection preserves original audio. Legacy conversion recovery remains available.
Desktop playlist edits and song registrations each retain one verified
before/after database pair. Unfinished recovery stays protected.
One previously reported imported track remains absent from the native Collection.
The previous app, completed captures and duplicate packaging were moved to Trash.

Battery Eco limits preparation only on battery at 25% charge or less.
New scans clear the previous Eco label. macOS Low Power Mode still pauses
bulk preparation on battery.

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
Visible rekordbox entries that resolve to one recording share the displayed
cover across Collection and export. Manual choices take priority. Each record
keeps its own original artwork, cues and native path.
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
  The RGB filter preserves partially covered edges. Pausing keeps the last
  moving RGB or BLUE pose at the held sample. An immediate grab after a seek
  or reload ignores earlier frames. Keyboard and mouse holds share cue and
  jump controls without releasing the other input prematurely.
- [iPods](DEVICES.md) use their firmware-specific route. On a confirmed blank stock-only
  Classic, the first music export creates the music database and the first
  cover creates the artwork database. Stock export supports HFS+ and FAT32.
  On an empty FAT32 dual-boot Classic, one Apple USB connection saves the
  hardware ID and initializes the signed music library without a prompt.
  Rockbox connections verify the catalog against the saved ID.
  Only generic USB drives offer [CDJ export](cdj-usb-export.md). Existing CDJ files on iPods stay untouched.
- The Device overview shows confirmed counts and notices. Selecting an idle
  iPod leaves the footer at Ready. Eject can wait for a background probe to
  finish and rechecks the attachment. Playlist dragging highlights the drop
  target until release or cancellation, preserving the selected device.
- New dual-boot playlists can export in batches while up to eight macOS
  File Provider workers prepare and verify complete files concurrently.
  Replacements and interrupted exports keep their full plan.
- With an existing dual catalog, a new Rockbox payload write or flush I/O
  failure stops the batch before catalog publication. Pending reads finish
  with a reconnect message. Sync on a fresh mount must verify existing copies.
- Stock and dual-boot iPods use the first 10% for planning. The first
  transfer starts at 11%. Reused tracks still count toward the total.
  Recovery counts verified files once, including redirected copies shared
  across queued playlists. Cloud batches keep measured progress visible.
  Song counts can pause during artwork writes. Final publication and cleanup
  show their current stage at 99%.
- Select playlists by clicking their names. Expand using the disclosure arrow.
  iPod order changes require Save. USB order changes save automatically.
- Up to five devices can export concurrently. Adding playlists extends the
  active session. Completion requires readback and durable acknowledgement.
  Cancel can preserve a verified subset. iPods retain the full request for Sync.
  On a generic USB, use Export to continue.
- Pending playlists show Needs Sync. The header and Playlists buttons
  use the same Sync or Export action. A matching reconnected iPod offers
  Sync or Later once. A new export can include pending sync work or proceed
  separately. Clean devices export directly. Changed source identities can
  require fresh selection.
- Playlist exports exclude Finder sidecars from transactional orphan cleanup.
  Missing or unreadable source songs identified during planning appear in
  a compact report with expandable paths. Device write errors remain fatal.

## Qualification and limits

The complete render gate passed 8,994 cases including 168 Cocoa cases.
All 13 fault checks detected their intended failures.
Disposable device tests covered concurrent reads, delayed downloads,
ordered duplicate occurrences, cancellation, failure and queued Eject.
A three-row macOS test checked highlight restoration at release and cancellation.
A generated dual-boot retry reused a verified file and copied the remaining
track. Tests also covered failed worker launches and cloud cleanup.
A disposable FAT32 volume recovered from two injected flush failures
during an 83-track export. Five subsequent repeats copied no audio.
Eight authorized cloud files passed read-only preparation on the Mac.
Provider throughput improvement remains unverified.
The latest physical export stopped on a device write error before catalog
publication. The number of surviving new files remains unverified.
All ten pending requests matched after launch. The two saved playlist
selections resolved against the cached library. Reconnect and retry were
tested on disposable targets. Physical retry remains unverified.

Intermittent presentation gaps remain unresolved.
Rapid edits on two-hour grids can queue previews for several seconds.
Sustained metadata saves still produced event gaps up to 113 ms in stress tests.

The personal package passed composition, signing, private path inventory
and isolated native, process, SQL and AES checks. Build 264 was packaged
from base revision `819018c` with local changes. Its runtime source fingerprint
is `50bb8ecc8560e2bb4365038b7beed495d3792455371a5b99bce54aea2409a6e1`.
The local installation receipt is in `build/source-review/install264`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
