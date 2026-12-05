# Local CDJ renderer

`soundbox-cdj` renders and inspects explicit local catalog workspaces.
Python captures source/device inputs and owns mounted-device publication,
confirmation, cancellation and transaction recovery. The Rust helper does not
discover devices or acquire permission to edit a user's native library.

## Implementation boundaries

- [main.rs](src/main.rs) owns command dispatch, workspace guards and inspection.
- [lib.rs](src/lib.rs) defines render requests and completes native metadata.
- [merge.rs](src/merge.rs) reconciles selected content in copied catalogs.
- [preferences.rs](src/preferences.rs) applies supported browse/settings values.
- [upgrade.rs](src/upgrade.rs) transforms the requested local catalog representation.
- [analysis.rs](src/analysis.rs) performs bounded analysis of captured audio.
- [saved_analysis.rs](src/saved_analysis.rs) renders packets from an explicit grid.
- [inspect_projection.rs](src/inspect_projection.rs) maps native rows into JSON.

Production callers live in `soundbox.cdj_*`; their source capture, mount identity,
selected-playlist scope and publication guards remain authoritative.
Research adapters call the same library rather than maintaining a second writer.

## Build and pinned dependencies

Build from the repository root with `./build_cdj.sh`.
The output executable is `build/cdj/release/soundbox-cdj`.
The script requires the isolated Rust 1.99.0 kit and locked Cargo dependencies.
`SOUNDBOX_RUST_KIT` can select that kit without changing system Rust.

`./build_cdj.sh --test` also runs the release-profile helper regressions and
the fixture adapter's tests. These are validation commands, not assigned work.

The vendored rbxport revision is
`b739d369665b492534dc2eae0733322c040a26d5`, licensed GPL-2.0-or-later.
`scripts/check_cdj_vendor.py` verifies the pinned 243-file crate inventory and
normalizes only the approved nested-workspace manifest adaptation.
Upstream sources and notices remain under `vendor/rbxport`.
Do not rewrite vendor Markdown to repair links to omitted upstream material.
Package notices and corresponding-source obligations are described in the
[distribution boundaries](../../docs/release-boundaries.md).

## Workspace and command protocol

The general command shape is:

```text
soundbox-cdj COMMAND LOCAL_WORKSPACE [COMMAND_ARGUMENTS]
```

The workspace must already exist and canonicalize to a local directory.
Filesystem root, `/Volumes` and `/dev` are refused.
Input files must canonicalize beneath that workspace.
Output parents must already be local; commands requiring a fresh output refuse
an existing destination. Callers supply disposable workspaces explicitly.

Successful commands print one JSON value on stdout.
Invalid arguments, paths, schemas or inputs return an error instead of a
partial success value. The caller owns subprocess completion and cancellation.

| Command | Arguments after workspace | Responsibility |
| --- | --- | --- |
| `inspect` | none | Read copied catalogs and return rows, playlists and settings. |
| `catalog-check` | none | Check agreement of the complete copied native catalog set. |
| `defaults` | optional classic PDB path | Write a local `settings.db` template. |
| `initialize` | request JSON, fresh output | Create an empty local catalog candidate. |
| `render` | request JSON, output | Render a complete candidate from captured inputs. |
| `merge` | request JSON | Reconcile selected content into a fresh output. |
| `settings` | changes JSON | Apply supported settings to a copied catalog. |
| `upgrade` | copied baseline, cue JSON | Transform the requested local catalog representation. |
| `analyze` | request JSON | Analyze one captured local audio file. |
| `saved-analysis` | request JSON | Render packets from captured audio and a saved grid. |

## Complete render inputs

`Request` in `lib.rs` is the wire contract. Its main fields are:

- `native_profile`: the exact released export metadata profile tag.
- `tracks`: captured `SourceTrack` values with source paths and fresh cues.
- `playlists`: IDs, parent IDs, names, folder flags and ordered track indices.
- `my_tags`: explicit source tag records.
- `settings_database` and optional `settings_pdb`: copied settings inputs.
- `settings_files`: supported player-settings filenames and captured paths.
- `db_id` and `tag_master_db_id`: captured native library identifiers.
- `classic_background`: the selected classic catalog background value.
- `track_extras`: native source IDs, links, update counters and legacy fields.

The profile tag is `rekordbox-6.8.7.0303`; it names a wire protocol, not an
independent installed-application version observation or source-write grant.
Each track needs complete local DAT/EXT/2EX inputs and authoritative cue data.
Optional artwork and every settings input must also remain in the workspace.
Retained-device authority and unavailable source tracks are not render inputs.

The supported settings-file names are `DEVSETTING.DAT`, `MYSETTING.DAT`,
`MYSETTING2.DAT`, `DJMMYSETTING.DAT` and `djprofile.nxs`.
Unknown destinations are refused.

`complete_metadata` fills fields omitted by the upstream renderer using the
explicit request. It does not transplant a reference output database.
It preserves the defined classic row/string layout, lookup relationships,
counter values, tag membership and corresponding Plus metadata.
Browse/color inputs come from copied settings rather than guessed defaults.

The candidate passes upstream verification and a fresh local inspection.
Its resulting track count must equal the requested track count.
The local advisory `.rbxport-write.lock` and exporter bookkeeping are removed
from the completed candidate; they are not player assets or USB payload entries.

## Pre-staged audio

`pre_staged=true` allows the caller's captured audio to occupy the local
output's `Contents` tree. The output must exist in this mode.
Every requested audio path must be unique and inside that tree.
The complete existing file set must equal the requested audio set.
Metadata, linked entries and unrelated files are refused.
Without this flag, rendering requires an absent output directory.

This reuse concerns disposable candidate audio only. It does not authorize
reusing arbitrary files on a mounted device or changing original source audio.

## Inspection and format agreement

`inspect` reads Device Library Plus when `exportLibrary.db` is present and falls
back to classic PDB inspection otherwise. Plus-only display is supported.
Plus inspection checks the released schema, one property row, version 1000 and
SQLite integrity before returning catalog values.
Display limits are 100,000 tracks, 10,000 playlists and 200,000 memberships.

The JSON view includes track rows, ordered playlists, native tags, preferences,
reserved image IDs and available classic/Plus divergence information.
Duplicate playlist members and stable equal-position ordering remain visible.
Classic browse tables retain their raw rows.

`catalog-check` is a separate whole-catalog agreement check requiring the three
native catalog files. A full-catalog difference does not automatically veto a
selected merge whose requested records and unrelated baselines are preserved.

## Selected merges and retirement

Merge requests name an explicit copied baseline, optional partial candidate,
fresh output and selected playlist/content identities.
Both formats retain their own unrelated baseline; allocation reserves identities
from both namespaces. Selected playback records and memberships are checked
against their corresponding format.

Only removed members of selected playlists become retirement candidates.
References from unrelated playlists in either format protect shared assets.
Comparison collapses optional root slashes, repeated separators and dot
components without rewriting raw rows or resolving parent traversal.
Rust row retirement uses the pinned exporter's NFC/lowercase path policy.
Python asset survival keeps its conservative NFD/casefold keys and original
publication spellings.

A merge reuses one parsed baseline for its own retirement and preservation
checks. Candidate inspection remains fresh. No mounted catalog is cached here.
The Python transaction retains affected originals until durable commit and
retires completed affected payloads under the current retention contract.

## Analysis of captured audio

The `analyze` request supplies `audio`, `bpm`, `key`, `min_bpm` and `max_bpm`.
At least one component is requested, and the BPM range must be one of the
released choices implemented in `analysis.rs`.
The decoder accepts 8–192 kHz and 1–8 source channels, with finite samples.
Input duration is bounded to 4 seconds–24 hours.

The retained mono analysis head is limited to 30 minutes and 96 million samples.
The remaining stream is decoded and checked through EOF without retaining
its samples. A changing audio format or truncated declared endpoint is refused.
Tempo beyond the retained head is extrapolated from measured material; the
result does not claim to detect later transitions.

BPM analysis uses attack placement and the bounded tempo policies in
`component_tempo.rs` / `whole_tempo.rs`. Key-only analysis keeps its separate
component route. Beat rows use `[beat_number, milliseconds, BPM]` order.
Results include duration, component values, frame counts, measured seconds and
whether the analysis covered the full input or its bounded head.

## Saved-grid packet rendering

`saved-analysis` requires a canonical private TEMP workspace and regular
captured inputs. The request is bounded to 1 MiB and names the exact original
audio filename plus a strictly ordered saved grid.
The complete measured track must fit the packet renderer's bounded sample head.
Beat numbers cycle 1–4; positive tempos and endpoints remain inside the audio.

The helper writes DAT, EXT and 2EX beneath a new local `packet` directory.
Its JSON result reports the captured endpoint, format, packet sizes and
`source_write_authority=false`.
Rendering packets does not publish them into rekordbox or create source
permission. The Python domain owns native row eligibility, fresh CAS,
request durability, source publication, readback and canonical acknowledgement.

For parent transactions and mounted-device rules, read the
[CDJ contract](../../docs/cdj-usb-export.md), [media rules](../../docs/cdj-media-compatibility.md)
and [runtime ownership](../../docs/runtime-contracts.md).
