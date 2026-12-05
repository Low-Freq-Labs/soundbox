# Collection media compatibility

The compatibility path prepares supported Collection media for the common profile
of the original CDJ-2000 and CDJ-3000. It is separate from USB export, which
preserves source audio. Header qualification is bounded and explicit; it is not
an every-sample corruption scan or a guarantee of physical player acceptance.

## Common profile

Compatible files stay byte-identical. The conservative common uncompressed profile
is integer PCM WAV/AIFF, 16 or 24 bits at 44.1 or 48 kHz. Supported MPEG-1 Layer III
and AAC LC use their format limits at those rates. FLAC/ALAC support differs
between the two players and does not make them part of their common profile.
32-bit float WAV is outside that conservative profile.

Actual bounded media headers determine technical facts; suffixes and cached native
bit-depth fields are insufficient. Dataless cloud files remain deferred rather
than being counted as healthy or hydrated automatically. Missing files and unknown
layouts remain explicit. Native placeholders and Graveyard-only paths are not
conversion targets. Extended PCM headers have their own canonicalization path;
this does not claim that every such file failed on hardware.

## File conversion

`soundbox.cdj_compatibility` prepares verified PCM24 output, canonicalizes supported
extended PCM headers without changing sample payloads and preserves ordered
non-format chunks. High-rate PCM uses the supported common-rate resampling path.
Float conversion keeps gain; over-range samples can clip rather than triggering
automatic gain reduction. There is no guessed downmix, loudness normalization or
analysis-detector rerun.

The file-only store handles its supported same-path WAVE replacement and
unregistered lossless-to-WAVE cases. It has no source SQL authority and cannot
rewrite native packets or XML. Exact originals and minimal recovery precede
replacement. Originals belong to the user and remain recoverable; completed
diagnostic copies are not a second whole-library archive.

Each operation freezes the real source, path aliases, current bytes and target
placement. Fresh ownership, source separation, recovery and cancellation guards
remain necessary at publication. A compatible file is not rewritten merely to
update a cached technical field. Unsupported timing or format cases remain
blocked rather than being silently repaired.

## Registered source locators

Registered lossless conversion needs the separate locator publisher. A locator
request binds the actual frozen job, selected native IDs/UUIDs, raw old paths,
replacement path and digest. File conversion permission alone cannot authorize
native SQL, registration or analysis. The locator's admitted columns are the
path/name/type linkage and its native revision/counter bookkeeping, preserving
musical identity, BPM, key, cues, analysis references, playlists and XML.

Existing native technical caches can remain stale after a file-only replacement;
SoundBox displays verified current header facts. This path does not provide a
general rewrite of existing records' technical columns. Locator readback and the
canonical operation receipt must complete before the queue retires the job.
Unfinished source or media recovery blocks conflicting work.

## Intent and lifecycle

The original legacy global conversion opt-in retains its established automatic
Collection discovery. New scoped permission binds the source/domain; every
operation still needs its own frozen selection and fresh guards. It does not
enable unrelated whole-library discovery. Only explicit accepted jobs are
scheduled through this route, and browsing alone grants no permission. Explicit
import/analysis completion stages its exact native-publication work in the
durable checkpoint so a crash cannot lose that accepted intent.

Conversion, locator publication and native analysis have distinct permissions and
shared source/device exclusions. Retry resumes the frozen operation under fresh
guards rather than selecting a broader protocol. A later independent source edit
is preserved; failure reporting must not overwrite newer canonical work.

USB/device conversion uses separately prepared copies and cannot borrow permission
to modify Collection originals. See [USB export](cdj-usb-export.md),
[rekordbox prep](rekordbox-prep.md), [runtime contracts](runtime-contracts.md) and
[retention](PROJECT_LAYOUT.md). Current installed identity is in [HANDOFF](HANDOFF.md).
