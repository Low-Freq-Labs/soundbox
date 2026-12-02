# Next SoundBox session — desktop metadata integration

Read [AGENTS](../AGENTS.md), [HANDOFF](HANDOFF.md), complete
[runtime contracts](runtime-contracts.md), relevant folder guides and
[GOTCHAS](GOTCHAS.md). Inspect Git status and preserve newer user edits.

## First work

All12 approved metadata expansion fields are accepted on the exact generated
6.8.8 pilot; Title/Artist were accepted earlier. The registered WAV stays protected.
Completed copied DB/XML/captures/helpers and next-field baselines are retired.
Do not resume or replay any pilot. Compact operation evidence is indexed in
`native-688-metadata-expanded-20261201/completion.json` under SoundBox's logs.

Continue META-014–020 in [the beta checklist](rc-beta-checklist.md), using local
code and generated-library tests. Pilot success did not connect new fields to
ordinary SoundBox editors, durable queues, verified readback or canonical ACK.

1. Audit `desktop/metadata_controller.py`, `metadata_batch.py`, `track_info.py`,
   `app.py` row overlays and engine field readers/request/ACK ownership. Existing
   dispatcher and non-Title verification still assume Title/Artist.
2. Define per-field raw native CAS and display codecs. Preserve NULL/zero/empty
   distinctions, raw Key/Color IDs, native star integers and empty-string Off.
   Reuse measured protocols without reinterpreting older journals or granting
   broader analysed/synced/Unicode/clear/catalog-creation profiles.
3. Validate and durably admit the entire mixed Save before any source write.
   Exact source/song/field identities and captured older override leaves bind
   ACK; newer same-field edits and unrelated drafts survive. Local overlays must
   not conceal verified native readback or imply native success.
4. Extend affected recovery/lifecycle/error tests and docs alongside each small
   coherent slice. Existing pilot stores intentionally refuse ordinary metadata
   ACK/retirement. Do not enable general6.8.8 authorities as an integration shortcut.

Keep one release queue in the beta checklist. Supporting audits own reproducible
findings and proof, not competing unchecked task lists. Dated detailed results
are in [the historical session record](archive/handoff-2026-12-01-before-source-wrap.md).

## User and runtime boundaries

Sonny chose this stopping point and will resume when ready. Work should stay out
of his foreground. The completed exact-pilot app-control delegation has ended;
get fresh explicit scope before any further real-app input/termination, live
source experiment, installation, helper deployment or device action.

Personal186 remains installed and accepted. Its original dirty build identity is
unchanged; later source fixes are uninstalled. Do not restamp/reinstall186, replay
its completed migration, recapture the whole library or restore old curation.
All15 ordinary historical authorities still name6.8.7.0303; the installed native
app is6.8.8.0308. Exact pilots do not constitute general per-domain activation.
Finish the remaining6 compatibility/enrollment before Sonny's later7 test.

- GAP-015 crash-prefix work is explicitly skipped. Do not rerun that prefix or
  inspect its crash report without Sonny reopening it. No weakened oracles,
  narrow crash loops or speculative lifetime fix.
- GAP-001/002 remains open. Helper-proposal exploration is accepted; deployment,
  privileged mount and physical-device experiments are not. Preserve exFAT and
  every existing file-preservation requirement.
- Recipient versions stay TBD; Sonny plans manual macOS26/27 tests. Friend uses
  USB/CDJ; full iPod/stock/Rockbox acceptance remains separate. Native artwork,
  broader metadata, source/version/device/recipient and final release gates remain.
- Preserve canonical state plus records, curation, original music/conversions,
  immutable fixtures, the registered pilot WAV and unfinished recovery. Keep the
  saved failed compressed-format conversion idle. Completed diagnostic payloads
  retire under standing cleanup; compact receipts remain.

Use Python3.14/.venv and affected named recovery/integration checks for each
slice. Complete bare `./check.sh --render` before publication/wrap-up. Current
source/install identity and exact final validation belong in HANDOFF.
