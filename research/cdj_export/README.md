# CDJ export research

Offline prototype/reference tools; production uses `native/cdj` and `soundbox.cdj_*`.

- `devicesql.py` / `rows.py` / `tracks.py`: explicit copied-catalog decoding and row inspection.
- `fixture_export.py` / `export_compare.py`: generated export inputs and structural comparisons.
- `playlist_*`: captured playlist requests, transactions and replay validation.
- `mysettings_codec.py` / `mysettings_fields.json`: preserved player-settings bytes and field mapping.
- [rbxport_adapter](rbxport_adapter/README.md): local fixture adapter to the production library.
- `late_arrival_probe.py` / `recovery_arrival_probe.py`: opt-in generated filesystem diagnostics.

Research cannot provision native authority or write a device through production permissions.
Publication and replay require current explicit scope. Private captures remain ignored.

Run the synthetic bridge/codec suites through the root `./check.sh`.
See the [current CDJ contract](../../docs/cdj-usb-export.md) and [production renderer](../../native/cdj/RENDERER.md).
