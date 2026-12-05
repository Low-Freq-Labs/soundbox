# Native-library research

Offline registration/analysis tools for explicit captured inputs and disposable workspaces.

- `identity.py` / `metadata.py` / `media_workspace.py`: captured identities and input metadata.
- `registration*` / `analysis*`: workspace construction, bounded plans and explicit replay adapters.
- `component*` / `mp3_*`: component comparison and captured MP3 analysis tools.
- [renderer](renderer/README.md): local packet rendering helper.
- `source_alias_probe.py` / `source_lock_lifetime_probe.py`: opt-in generated lock diagnostics.

Production APIs have independent accepted authorities; research never provisions them.
Tool availability does not authorize replay, new imports or native-app inputs.
Preserve unresolved recovery, required offline inputs and small proof receipts; retire completed diagnostic copies after accepted delivery. Never run tools against guessed live paths.

Run synthetic proof suites through the root `./check.sh`.
See the [current source contract](../../docs/rekordbox-prep.md) and [runtime ownership](../../docs/runtime-contracts.md).
