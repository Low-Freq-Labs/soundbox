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

## Conversion recovery

Collection runs in recovery-only mode. A compatibility result describes the
file and cannot authorize a new conversion. An old unstarted job retires
without changing audio. A prepared plan, published receipt or unfinished
journal must still reconcile its frozen identities and exact original bytes.
Keep recovery evidence if those checks fail.

The copy renderer and transaction stores remain available for previously
prepared work and isolated recovery tests. Neither background discovery
nor the import fallback starts a new transaction. Recovery preserves the
original file, revalidates content and ownership, and verifies the prepared
output before acknowledgement. File recovery grants no source SQL authority.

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

An existing global conversion grant allows format inspection and recovery.
Neither a legacy grant nor a scoped permission enables new audio replacement.
Registration and analysis retain their own permissions, source identities and
durable checkpoints.

Conversion, locator publication and native analysis have distinct permissions and
shared source/device exclusions. Retry resumes the frozen operation under fresh
guards rather than selecting a broader protocol. A later independent source edit
is preserved; failure reporting must not overwrite newer canonical work.

USB/device conversion uses separately prepared copies and cannot borrow permission
to modify Collection originals. See [USB export](cdj-usb-export.md),
[rekordbox prep](rekordbox-prep.md), [runtime contracts](runtime-contracts.md) and
[retention](PROJECT_LAYOUT.md). Current installed identity is in [HANDOFF](HANDOFF.md).
