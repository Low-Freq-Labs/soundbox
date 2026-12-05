# Ground zero — SoundBox 191

Build 191 is Sonny's accepted starting point. It is installed and running at
/Applications/Soundbox.app. Future work comes from his testing and decisions;
there is no inherited roadmap, task list or release backlog.

## Installed identity

- Build: 191, personal profile, explicit local build number.
- Recorded source revision: 9a809123d40e5d954e22862efc806b2a5c5aa942.
- Recorded Git build: 190; recorded source contains uncommitted changes.
- Application-code fingerprint: 06c29908fad41a92b5bb9056ea992f9905b08d97bf3aeb9c831508b026af13a6.
- Executable SHA256: 1a3f485ea10ceebe47150880d99852f410c5a0fcd347b51bb61f0380fb0724b1.
- Signed Contents SHA256: 882dfc3c1793dc298801a1e87ffb4fe2a11a6b35b09afc555b3150ac3c7b453b.

These identify the actual installed binary. A source-control wrap-up does not
restamp or rebuild it; the package's recorded provenance remains accurate.

## Baseline behavior

The everyday Title, Artist, Album, Genre, Year, Comments, Rating, Label, Color
and Key editors persist through the shared rekordbox writer and durable ACK path.
Existing normal writers admit compatible rekordbox 6.x versions with exact source,
schema, protocol and recovery guards. Version 7 and unknown formats remain guarded.
Permissions bind to each user's actual library; private personal grants are not shipped.
Track Info fits its complete form. Hot Cue Auto Load and Publish Track Information
remain in Track Info and have no browser columns.

Native playback is active. Actual cue SQL/readback and the pending cue's recovery
are verified. Titles, artists, playlists, original permissions, preferences and
icon are preserved. Current source-proof hashes and same-account provider metadata
may refresh normally; these do not replace curation.

## Validation and retention

The baseline passed complete ./check.sh --render: 7,551 tests exactly once,
7,466 offscreen and 85 Cocoa, zero skips or expected failures. Native cadence,
render, lint, engine types, native/Rust builds and required fixtures passed.
Independent package checks verified signing, all 295 packaged first-party modules,
privacy, frozen workers and isolated native/process/ORM/AES runtime.

The guarded install preserved closed canonical state and referenced records.
Temporary previous app, copied state, captures and duplicate packaging output
are retired. Live curation, original music/conversions, required fixtures and
unfinished recovery remain protected. Keep only compact build191 verification.

Read [runtime contracts](runtime-contracts.md) and [the documentation map](README.md)
for current technical behavior. No older plan or archived approval supplies work.
