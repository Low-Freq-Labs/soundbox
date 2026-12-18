# Installed SoundBox 241

Personal build 241 is installed at `/Applications/Soundbox.app`. Build 191 remains
the accepted ground-zero baseline. Guarded installation preserved canonical state,
referenced records, preferences, permissions and the icon. Normal launch loaded
3,282 tracks and 86 playlists. The executable and native deck mapped from
the installed bundle. Saved titles, artists, aliases and other curation matched
the pre-install capture. Only the application preference file changed at launch.
Previous apps and completed installation captures were moved to Trash.

## Playback and export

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

Bare `./check.sh --render` passed all 8,689 tests, including 8,537 offscreen
and 152 native Cocoa cases, rendering and nine mandatory fault checks.
The steady playback check uses one continuous audio clock across all 13 zooms.
Play/pause while zooming has separate coverage. The packaged deck matched the
approved preview at two positions across all 13 zooms in the isolated
In Da Club fixture. All 26 overview captures matched the prior installation.
Only the 92 and 128 pt/s main lanes changed. These captured frames establish
pixel agreement at the sampled positions. They do not measure live audio.

Cold USB My Settings opens and very large selections can still delay a frame.
Rapid edits on two-hour grids can queue previews for several seconds.

The personal package verified 349 runtime modules, 135 notices, signing, the
private path inventory and isolated native, process, SQL and AES checks.
Build 241 records local changes relative to its base revision `affd6a8`. Its runtime source
fingerprint is `b04d9d75c6b91ae45405633d44db27a62600cecca79018243291a785ec7b76ce`.
Local installation and launch receipts are in `build/source-review/detail241`.

Preserve the older partial-cancel recovery evidence. A remount may change the
filesystem device number. A matching directory number and old committed plan
without a retirement record confer no authority to adopt or discard old payloads.
See [current scope](NEXT_SESSION.md).
