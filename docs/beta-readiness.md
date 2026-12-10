# Current beta and developer readiness

The installed baseline is [build 210](HANDOFF.md). Sonny reports that the first
beta user uses **rekordbox 6.8.6**. That confirms the reported application version;
it does not establish recipient hardware, source schema, native edit acceptance
or device qualification. The distribution target remains Apple Silicon/macOS 14+
with rekordbox 6; version 7 remains outside the supported native-write family.

## rekordbox 6.8.6 compatibility boundary

The implemented version parser accepts strictly numeric rekordbox 6.x versions,
including 6.8.6. The offline compatibility matrix explicitly includes 6.8.6 in
its existing authority, encrypted writer and replay cases. These fixtures preserve
the original row, audio, journal and acknowledgement oracles while substituting
application-version observations. They do not represent a live 6.8.6 installation
or prove that another user's database matches the qualified source protocols.

Every supported edit still requires the selected source's actual identity, full
schema and operation profile, source-bound permission, fresh captured values,
shared ownership, journal, native readback and durable canonical acknowledgement.
A compatible version label grants none of those permissions. Unknown or malformed
versions and unsupported schema changes retain their existing refusals.

## Evidence and limits

| Area | Current evidence | Remaining limit |
| --- | --- | --- |
| Installed baseline | Build 210 has pinned source/native/package identity, focused static/Qt/Metal checks and guarded runtime handoff; current gate results are recorded in [HANDOFF](HANDOFF.md) | Local tests do not qualify the beta recipient's account, hardware, source or device |
| Player presentation | Progressive wide-view ticks, connected cues with bottom-marker priority, all thirteen scales and four fractional phases | These visual comparisons do not measure physical audio-output latency |
| Data protection | Source-bound permission, physical ownership, captured predecessors, journals, native readback and durable canonical ACK | Each edit requires its own admission; browsing grants nothing |
| Responsiveness | Prepared browser/player ownership and pinned complete-readiness measurements in the [measurement guide](player-performance.md) | Measurements remain tied to their source/workload and are not relabeled as build 210 performance guarantees |
| Distribution | Profile/privacy/runtime-code checks and guarded app-only replacement; saved state, records, preferences and icon survived handoff | Installed 210 retains its as-built local/dirty provenance; an outgoing package requires its own provenance and verification |
| macOS signing | Local application signing and payload verification | No Developer ID notarization is claimed |
| Developer entry | Setup, architecture, contribution, terminology and test-selection guides | Private pinned fixtures are required for the complete gate; a fresh clone alone is insufficient |

The [player guide](PLAYER.md) describes complete first frames, coordinated audio
and waveforms, cue/grid ownership and durable prep. The [measurement guide](player-performance.md)
retains measured inputs, medians/p95, readiness checks, allocator/cadence limits
and source fingerprints. Earlier loading measurements remain evidence for their
own source; the current visual hotfix does not remeasure or certify those timings.

The engine remains Qt-free, with separate desktop, native and provider ownership.
Presentation composition and lifecycle still connect substantial responsibilities;
this finishing pass does not claim a semantic review of every source line or a
completed architectural rewrite. The [developer map](developer-map.md) and
[naming guide](code-style.md) describe current boundaries without renaming supported
records or native ABI symbols. This assessment creates no standing work queue.
