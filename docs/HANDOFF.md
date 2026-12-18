# Installed SoundBox 243

Personal build 243 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,284 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture. Launch updated the application preference file.
The previous app, completed captures and duplicate packaging were moved to Trash.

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

Bare `./check.sh --render` passed all 8,699 tests, including 8,545 offscreen
and 154 native Cocoa cases, rendering and nine mandatory fault checks.
The steady playback check uses one continuous audio clock across all 13 zooms.
Play/pause while zooming has separate coverage. The packaged deck matched
the approved main waveform previews pixel for pixel at 47 positions in each
of RGB and BLUE at 1,500 points per second. These frame comparisons do not
measure live audio.

Cold USB My Settings opens and very large selections can still delay a frame.
Rapid edits on two-hour grids can queue previews for several seconds.

The personal package verified 349 runtime modules, 135 notices, signing, the
private path inventory and isolated native, process, SQL and AES checks.
Build 243 was packaged from base revision `4cf57e3` with local changes. Its runtime source
fingerprint is `39e3d3aa14db6b885fc4cdaf6037677d96ae97b7903f34973929c90c3ba14313`.
Local installation and launch receipts are in `build/source-review/detail243`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
