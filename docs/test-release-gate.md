# Testing and release evidence

`./check.sh` is the shared local/CI entry point. A passing count establishes the
modeled behaviors that executed. It does not establish musical accuracy,
perceptual waveform quality, physical-player compatibility or an installed app's
identity. [HANDOFF](HANDOFF.md) records the installed baseline independently.

## Development

```sh
./check.sh --list-suites
./check.sh --suite concurrency --level recovery --plan
./check.sh --suite tags playlists --level integration --plan
./check.sh --suite tags playlists --level integration
./check.sh --focus tests/test_sidebar_layout.py
./check.sh --focus test_real_media_native --cocoa
```

The concurrency suite exercises independent device starts, opposite finish orders,
per-device cancellation, retries, playlist changes, import, playback and editing.
The complete gate requires explicit scenario IDs in both test reports combined.
Verification recomputes the executed count and workflow evidence from those reports.
Generated mounts exercise the writers and native catalogs. Physical transport,
throughput and eject still need separate hardware evidence.

Select the changed responsibility and its callers. Levels are cumulative: quick,
integration, recovery. SQL/permission/journal/receipt/ACK changes require affected
recovery cases. Worker/state changes need lifecycle, cancellation, Restore and
shutdown checks. Native appearance/input need Cocoa checks. Planning imports no
Qt or tests. Focused results remain focused evidence; never promote their union
to a full release. Repeat passing checks only for changed inputs or an unresolved
failure/performance concern.

## Complete source release gate

```sh
./check.sh --render
./check.sh --verify
```

Bare `./check.sh` and `--release` run the same complete gate, including rendering.
`scripts/validation.py` concurrently prepares installed dependency pins and
requirements, lint, layout, types, native/CDJ builds/Rust tests and protected
fixtures. Tests start after preparation joins. Up to six isolated offscreen
processes keep module fixtures together; available cores/RAM bound concurrency.
Cocoa follows serially. `--workers N` selects one through six offscreen processes.
Measured module costs balance work; every discovered case remains eligible.
Workers log failures as cases finish. Cocoa also logs each case at entry.
If the native runner goes five minutes without advancing to the next case or
finishing, an independent watchdog dumps thread stacks and exits unsuccessfully.

Every discovered case must execute exactly once in the unmodified inventory
across offscreen/Cocoa. The gate reconciles actual test-start identities, selection
and durations, with zero failures, errors, skips or expected failures. Every
worker carries the current run identity. Unhandled Qt/Python callbacks, thread
exceptions and destructor errors fail independently of unittest's assertion
count. Missing reports, changed inventories, process exits and earlier green
results cannot grant a pass. JUnit retains these failures too.

[Release coverage](../scripts/release-coverage.json) declares required workflow
evidence and its limits, from durable state and permissions through prep, playback,
media, drafts, artwork, removal, devices, providers and package boundaries. Every
declared selector must execute. These are scenarios, not a coverage percentage
or a claim that every possible regression has an oracle.

Complete journeys connect boundaries that component checks replace. Export
scenarios run real writers and independent readers through first export, folder
overlap, size/count boundaries, repetition, cancellation and interrupted commits.
Editor scenarios deliver actual widget actions through encrypted native writes,
durable acknowledgements and cold reopening. Disposable source captures and
physical transport replacements remain explicit limits. A test proving safe
refusal does not prove that a normal supported user operation succeeds; an export
size boundary needs a successful beyond-boundary readback as well.

The final stage deliberately breaks production behaviors in a disposable
copy. It exercises stale-save refusal, waveform integrity, source-audio integrity, duplicate
playlist occurrences, physical source identity, disabled write permission,
newer-draft preservation during ACK, physical disk write exclusion and artwork
identity during concurrent import. It also reintroduces the restored prep error
that blocked the first cue, lets an old cue refill outlive a seek, offers
a cancelled Sync to the wrong iPod firmware profile and lets a duplicate
confirmation overwrite an already accepted removal. Behavioral tests must
catch each fault with assertions. Survivors, import errors, crashes, test errors,
unhandled exceptions, skips and process timeouts get no detection credit. The full gate supplies unmodified
controls; fault runs are separate experiments.

One exclusive gate owns `build/check`. Its current `release.json` binds exact
tracked/new/deleted inputs, environment, native binaries, protected fixtures,
stage timings, workflow evidence and fault outcomes. `junit.xml` supports CI;
phase/worker logs retain failures. New runs invalidate earlier success before work.

`--verify` runs no tests. It checks that complete passing evidence still matches
software, environment, native binaries, protected fixtures and actual execution
reports. Each phase uses the same parsed report for its digest and execution
checks. Prose-only changes under `docs/`, folder READMEs or CONTRIBUTING receive
a fresh layout/link check and update the current documentation receipt, retaining
the unchanged software's test evidence. Executable Markdown, symlinks, agent
instructions, tests, policies, workflow configuration and all other software
inputs require a complete fresh gate. This avoids repeating thousands of runtime
checks after writing handoff notes without hiding a changed test/program input.

When a native cadence assertion fails, the test keeps the original timing-only
`frames.csv` and `window.json` under a private `build/check/cadence-*` directory.
Match the run and case with the native report and receipt. The window records
monotonic bounds and the measured count, FPS and maximum gap in milliseconds.
The CSV includes warmup and trailing frames. Target times and actual presentation
times can cross different window edges. Keep these files local.

## Oracles and fixtures

Choose the smallest check that proves the behavior at risk, then connect the
affected boundaries with a complete journey:

| Question | Useful evidence |
| --- | --- |
| Is a calculation or format rule correct across many inputs? | Independent expected values, boundary cases or parameterized properties |
| Does a supported action actually finish? | Real controller/writer execution, output readback and persisted values after reopening |
| Does interruption preserve accepted work? | Failure at the affected publication/ACK boundaries, exact retained data and a real retry |
| Does an optimization avoid extra work? | The same durable result plus observed reads, writes or worker ownership |
| Will this test notice a broken guard? | A disposable mutation caught by its intended assertion, alongside an unmodified passing control |
| Is a dependency or ABI boundary intact? | Explicit static/integrity checks, described as such |

Keep fast rule tests, complete journeys and recovery tests for their different
purposes. Do not copy a whole journey for every parameter when independent rule
coverage already proves those combinations. Conversely, a mocked writer result
cannot replace a journey through actual publication. Share fixture construction
when it removes genuine duplication; keep expected values and critical assertions
visible in the test. Remove a test only when its claimed behavior has equivalent
or stronger retained evidence, not because its name or runtime is inconvenient.

Assert observable values and failures at the responsible boundary. Generated
records, malformed packets, exact PCM signals and disposable databases are useful
for boundary/recovery tests. They do not prove real music sounds right or a
waveform looks right. Helper names, source substrings and preferred implementation
choices are not behavioral oracles. Architectural dependencies, byte formats and
compiler/source parity have explicit static/integrity purposes.

Real-media journeys use the pinned supplied recording and temporary 16/24-bit
WAV, 24-bit AIFF, FLAC, MP3 and AAC derivatives. FFmpeg independently checks samples
and channel order where libsndfile supports the codec; ffprobe checks container
and packet clocks, including encoder delay/padding. Production analysis, complete
cache readback/corruption, retagged export and muted native load/switch/play/pause/
seek/end run against real music. Actual Metal presentation checks overview/detail
in BLUE/RGB/3BAND at wide, middle and close zooms. This is one recording, not a
representative music-quality corpus or a colour-pumping/listening verdict.

Compiled numerical tests retain independent oracles and mutation controls where
present. Frozen palette checks describe their reference pixels. Neither can
overrule an observed visual defect. Sonny's interactive review controls visual
acceptance; do not encode an unresolved appearance as approved.

Tests own temporary AppData/settings and suppress discovery, credentials and
network at the relevant boundary; test mode alone is insufficient. Encrypted
fixtures prove transaction/refusal/recovery behavior, without granting new native
compatibility. Preserve pinned native evidence, originals and unfinished recovery.
Never point tests at real AppData, Keychain, a native library, another app or a
physical device. FAT32/exFAT cases use private disposable images; detach only the
captured owned session without force, and retain images on failed detach. No
APFS fallback or skip replaces required filesystem evidence.

## Protected offline inputs

Release, receipt verification and packaging require Python 3.14.10 in `.venv`
before creating outputs. Follow [setup](getting-started.md) to rebuild it with
the pinned requirements. Portable PR checks remain separate. Package metadata verifies
installed pins/dependencies; pip need not be installed. Native checks need Apple
Silicon macOS 14+, Apple build tools, CMake, pinned Rust 1.99, FFmpeg/ffprobe and
configured fixture encoders. Cocoa needs a logged-in GUI session. Unavailable
backends/private inputs fail setup, never skip.

Validation requires enabled Python assertions. Release, retained-receipt checks,
focused workers and owned probe construction refuse `-O`/`-OO` or an inherited
setting that enables optimization. The environment fingerprint records both the actual
interpreter level and `PYTHONOPTIMIZE`; a stripped subprocess oracle cannot count
as passing evidence.

`scripts/check_fixtures.py` validates protected offline inputs. Overrides:

- `SOUNDBOX_IPOD_CAPTURE`: preserved offline iPod lifecycle capture.
- `SOUNDBOX_WAVEFORM_REFERENCE`: immutable source/cache/native reference frames.
- `SOUNDBOX_CDJ_REFERENCE`: immutable CDJ integration capture.
- `SOUNDBOX_RUST_KIT`: pinned Rust kit root.

The Python test runner gives CDJ renderer children a disposable home. Both
Cargo test commands in `build_cdj.sh --test` also use a disposable home.
This isolates implicit player profile lookup while preserving the runner's
home and explicit fixture paths. Profile-dependent cases supply generated
settings. Run CDJ tests through these entry points for isolation.

Tracked manifests pin waveform/CDJ bytes. The release receipt also fingerprints
every consumed iPod iTunes/artwork/device file and directory membership, refusing
redirects or changes during hashing. Never regenerate/rebaseline inputs for green. Live device roots and redirects remain forbidden.

## Continuous validation

The [GitHub workflow](../.github/README.md) is explicitly dispatched to a
`self-hosted, macOS, ARM64, soundbox-offline` runner. It runs the identical complete
command. Keep fixture/toolchain roots and pinned `SOUNDBOX_CI_VENV` outside its
disposable checkout; the workflow links `.venv`. Reports stay on the runner;
private payloads are not uploaded. Workflow files do not register or activate a
runner. Routing follows [GitHub's labels contract](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/use-in-a-workflow).

Package qualification and actual installation remain separate from source tests.
A release handoff still needs a fresh package, composition/signing checks and
[guarded installation](runtime-contracts.md). Tests grant no live-source writes,
automated real-app input or physical-device work. Follow [retention](PROJECT_LAYOUT.md)
for completed scratch. No runtime or test-count target justifies reducing
meaningful coverage.
