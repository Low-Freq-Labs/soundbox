# Beta compatibility and verification

SoundBox targets Apple Silicon on macOS 14 or later. The supported native
write family is rekordbox 6.x. The [installed baseline](HANDOFF.md) records
the local package, release checks and runtime verification. Each installation
requires its own source, permissions and device checks.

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

## What the checks cover

| Area | Evidence and limits |
| --- | --- |
| Playback | [Native checks](waveform-rendering.md#what-the-checks-establish) cover waveform geometry, motion and presentation across all 13 zooms. They cannot establish physical audio latency or guarantee smooth scrolling on every display. |
| Editing | [Native transactions](runtime-contracts.md#source-transactions-and-recovery) verify permissions, source identity, captured values, readback and durable acknowledgement for each operation. |
| Devices | [Export checks](test-release-gate.md) use isolated fixtures. Physical playback, transport and eject behavior depend on the actual device. |
| Performance | [Player](player-performance.md) and [browser](browser-responsiveness.md) probes distinguish complete results from early callbacks. Timings depend on the workload and hardware. |
| Distribution | [Package verification](release-boundaries.md) covers profile, payload, provenance and privacy. The [local installer](macos-installer.md) is unsigned and the app is locally signed. There is no Developer ID notarization. |
| Development | The complete gate requires the [private offline inputs](PROJECT_LAYOUT.md#required-inputs) in addition to the checkout. |
