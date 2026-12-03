# Fixture manifests

Tracked identities for private immutable inputs and generated native references.

`waveform-reference.json` pins source/cache/images; `cdj-reference.json` pins the CDJ integration capture.
The large inputs live in ignored reference roots, never in app packages.
`native-metadata-retirement-v2.json` pins generated Content/model/Main-SQL with Main UTC clock seeds.
The unsuffixed file retains rejected Agent 12-hour clocks for refusal, without Main cleanup credit; both hashes are pinned.
`native-metadata-album-cloud.json` pins24 generated album compositions and16
cloud update stages, with independent exact remote-USN SQL text casts. Its
component/static proof excludes Main execution and native source acceptance.
`native-album-pilot-688.json` pins native6.8.8 creation/replacement rows, revisions,
clocks/counters; shared/synced/reused/cleared albums remain outside that profile.
`native-genre-pilot-688.json` pins exclusive local replacement with Content/Genre clocks;
initial creation with unrelated cleanup is excluded from that writer profile.
`native-label-pilot-688.json` independently pins creation and exclusive replacement with NULL/identity/clock facts.
Scalar references: `native-scalar-pilot-688.json` (Year), `native-release-date-pilot-688.json` (dates).
`native-comments-pilot-688.json`, `native-play-count-pilot-688.json` and `native-rating-pilot-688.json` pin separate field transitions.
`native-color-pilot-688.json` pins Blue/Green ID strings; preservation tests use generated catalog rows.
`native-hot-cue-auto-load-{pilot,analysed}-688.json` separately pin bare Off and analysed105 native uppercase On; `native-key-pilot-688.json` pins manual Camelot selections with anonymized IDs and generated catalogs.
`native-lyricist-pilot-688.json` pins independent ASCII creation/replacement without artist-role changes.

Run `PYTHONPATH=. ./.venv/bin/python scripts/check_fixtures.py` from the root.
Missing/mismatched input fails explicitly; never regenerate or rebaseline it during cleanup.
See [provisioning](../../docs/test-release-gate.md) and [retention](../../docs/PROJECT_LAYOUT.md).
