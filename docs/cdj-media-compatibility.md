# Collection media compatibility

The common CDJ-2000 and CDJ-3000 profile describes file compatibility.
SoundBox preserves the original audio on import, during background scans and
on retry. File format, sample rate, bit depth, extended headers and clipping
never trigger a Collection rewrite. A format outside the accepted native
registration or analysis profile may remain pending with its original intact.
USB exports preserve source audio. Header qualification cannot guarantee
physical player acceptance.

## Common profile

Compatible files stay byte-identical. The conservative common uncompressed profile
is integer PCM WAV/AIFF, 16 or 24 bits at 44.1 or 48 kHz. Supported MPEG-1 Layer III
and AAC LC use their format limits at those rates. FLAC/ALAC support differs
between the two players and does not make them part of their common profile.
32-bit float and signed integer WAV files are outside that conservative profile.

Actual bounded media headers determine technical facts; suffixes and cached native
bit-depth fields are insufficient. Dataless cloud files remain deferred rather
than being counted as healthy or hydrated automatically. Missing files and unknown
layouts remain explicit. Native placeholders and Graveyard-only paths are not
conversion targets. An extended PCM header alone does not establish a playback
failure. Collection keeps these files as supplied.

## Historical transactions

Audio conversion is discontinued. A retained job records past intent. It cannot
start a worker, publish staged audio, change a locator or acknowledge an edit.
Keep original files, backups, stages, plans, journals and receipts together.
A common conversion journal blocks source recovery. For a selected import or
export, conflicting physical evidence or an uncertain observation stops the
affected operation through existing failure reporting. Cancellation and repair
must also preserve the identifiers that locate unresolved transactions.

Completed import receipts still pin the original operation, target and expected
digest. Registration rechecks the current bytes. The import readiness checkpoint
orders analysis and registration without rendering a replacement file.
Read-only inventory for previously admitted libraries can correct stale header
facts in Track Info and export metadata. It never updates native technical columns.

Explicit reconnect of a missing recording uses its own identity proof, locator
authority and journal. Its SQL recovery remains separate from historical
conversion locators. Registration and analysis keep their own permissions.

## Device copies

Desktop originals stay byte-identical. Rockbox and dual-device copies retain
the existing display tags and artwork handling. Verify the audio content, title,
artist and cover matching independently. A device copy grants no permission
to modify the source. See [USB export](cdj-usb-export.md),
[rekordbox prep](rekordbox-prep.md), [runtime contracts](runtime-contracts.md) and
[retention](PROJECT_LAYOUT.md). Current installed identity is in [HANDOFF](HANDOFF.md).
