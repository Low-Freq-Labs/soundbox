# Developer tooling

Maintained build checks, fixture validation, isolated probes and explicit research entry points.

- `validation.py` / `validation_inputs.py` / `validation_sensitivity.py`: shared local/CI gate, exact input receipts and deliberate fault detection.
- `check_tests.py` / `verify_test_reports.py`: isolated execution and inventory reconciliation.
- `test_suites.py` / `test-suites.json`: static named areas, cumulative levels and platform plans.
- `update_test_costs.py`: scheduling hints from complete passing timing reports.
- `check_fixtures.py` / `check_cdj_vendor.py`: immutable private fixtures and pinned vendor integrity.
- `check_layout.py`: short folder guides, local Markdown links, instruction parity and static imports.
- `build_assets.py` / `build_notices.py`: default white icon and installed runtime dependency notices.
- `build_composition.py` / `app_provenance.py`: package membership, source fingerprint and signed identity.
- `package_macos.py` / `installer_preflight.c`: app-only native beta installer; [build and upgrade](../docs/macos-installer.md).
- `benchmark_startup.py` / `benchmark_cdj_*.py` / `benchmark_graveyard_disposals.py`: disposable startup/transaction/catalog/history timing, including pure Python reconciliation; not live-library or device acceptance.
- `benchmark_finishing.py`: isolated source/package startup, complete 10k browser/search, uncached/long native loads, switching RSS and stock/dual/CDJ planning with retained CPU profiles; see [measurement scope](../docs/player-performance.md).
- `benchmark_responsiveness.py`: isolated 10k/100k native/local/smart browsing, duplicate occurrences, search/sort/selection, settings, menus, complete Track Info and generated USB/stock tabs; retains first use plus30 repeats, GUI gaps, CPU/RSS and explicit unmeasured scopes.
- `benchmark_player_readiness.py` / `benchmark_track_load.py` / `profile_player.py`: [distinct-codec/first-use/cached readiness, memory and traces](../docs/player-performance.md), using generated or verified offline sources, muted native audio and disposable cache.
- `benchmark_edit_pipeline.py`: retained-history mixed-edit/SQL/readback/ACK stress; `benchmark_prep_responsiveness.py`: bounded full-value evidence for paced long-grid edits and rapid bursts, with independent replay; see [browser responsiveness](../docs/browser-responsiveness.md).
- `prove_*`: scoped research tools; historical receipts do not authorize source publication.

Use `./check.sh --list-suites`, then `--suite AREA... --level LEVEL`; `--plan` previews without Qt.
Exact `--focus SELECTOR... [--cocoa]` remains available; run relevant static checks too.
Before publication run `./check.sh --render`; `--verify` checks complete evidence for identical inputs.
Tools must isolate AppData, disable discovery and avoid live Keychain/source/device access by default.
See [release gate](../docs/test-release-gate.md) and [layout/retention](../docs/PROJECT_LAYOUT.md).
