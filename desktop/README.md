# Desktop

PySide6 presentation and application orchestration; the engine stays Qt-free.

- `application.py` dispatches launch/diagnostics; `startup.py` owns the centered splash and joined runtime preparation; `startup_preparation.py` transfers state/cache/helper ownership to `app.py`. `onboarding.py` checks recovery before preview and saves first-launch choices before library interaction.
- `model.py` / `trees.py`: browser rows/drag/drop; `rekordbox_playlists.py` owns native membership; `playlist_folders.py` binds local menus/dialogs and import-destination lineage through source/adoption/restore changes.
- `artists_browser.py`: prepared artist groups; `browser_columns.py`: keyed shared defaults and source/playlist-bound header layouts.
- `player.py` / `native_deck.py`: transport, read-only grids and shared Collection/USB load tokens; `playback_loading.py` binds accepted load callbacks; `browser_playback.py` owns per-call browser/occurrence/autoplay policy and scalar arrow refresh; `playback_navigation.py` pins source/song cursors.
- `audio_decode.py` / `waveform_preparation.py`: worker-only analysis decoding and complete selected waveform preparation; `waveform_view.py` / `cue_panel.py`: waveform interaction and Hot/Memory controls.
- `tag_creation.py` / `tag_creation_controller.py`: tag forms; `source_intent_admission.py` stages small source queues until durable ACK.
- Controllers own prep/imports/playlists/devices; `prep_controller.py` / `prep_state.py` own ordered prep admission and native ACKs. `usb_setup.py` offers empty CDJ setup, `usb_settings.py` admits quiet preference changes, `stock_catalog_sync.py` owns catalog Sync, and `device_progress.py` maps phases.
- `metadata_controller.py` / `metadata_batch.py` / `metadata_queue.py`: ordered queue admission, typed turn handoff, paired edits, policy/merge generations, import recovery/Quit proof and sparse refresh; empty overlays need no per-row queue validation; `metadata_admission.py` owns bounded RAM gestures, immediate cells and ordered durable admission; `metadata_presentation.py` prepares artist derivations on workers; `metadata_save_controller.py` owns complete Saves, typed readback and draft-token ACKs on that FIFO/source lane. `metadata_source_permissions.py` chooses field protocols; `native_permissions.py` prepares domain support and captures canonical ownership for worker-only first-use binding. `metadata_permission_controller.py` / its window host own joined Settings revocation; startup recovery grants nothing.
- `native_publication.py`: metadata snapshot compatibility and prepared import reuse; structural changes retain full loading.
- `prepared_browser.py`: detached visibility, organization and registry inputs for sparse Collection/Artists acknowledgements.
- `removal.py` / `removal_checkpoint.py`: selection-approved pending deletion and joined sparse confirmation/ACK/cache publication. `state_commit.py` / `quit_saves.py`: ordered ACK/checkpoint pairs and saved queue custody; composition injects Quit's two typed admission callbacks. `source_jobs.py` binds selected-library scheduling/departure/retention, and `graveyard_presentation.py` pairs verified refresh snapshots with display proof. Admission is not durability.
- `inline_drafts.py` owns exact song/field-bound drafts; `inline_metadata.py` binds existing table fields to Track Info saves with captured raw IDs and source ownership; `import_locations.py` binds missing-file selection/confirmation to observed audio and durable local publication.
- `task_owner.py` owns workers through finished/join; `artwork_requests.py` prepares selected images before guarded GUI publication; `image_decode.py` keeps Qt decoder I/O native.
- `keyboard.py` / `keyboard_page.py`: shared actions and recorder hold handoff; `settings_page.py` binds Graveyard menus to source/state/song ownership, and `theme.py` owns appearance roles.
- Export workers consume immutable captures; `device_playlists.py` shares the stock/USB frame; `usb_device_view.py` hydrates preference tabs on demand, and `stock_device_view.py` reuses complete unchanged captures. My Tags dismisses before outside browser input proceeds.
- `ipod_export_capture.py` / `ipod_export_fences.py`: saved selected generations and physical transitions, independent of bulk metadata progress.

Prepare ordinary pages/services before interaction; device pages/backends stay on demand. Keep selected artwork ready before Track Info; preserve selection, scroll and drafts on refresh.

Use affected `./check.sh --suite AREA... --level LEVEL` checks locally; full `--render` before publication.
Read [gotchas](../docs/GOTCHAS.md), [player](../docs/PLAYER.md) and [keyboard](../docs/KEYBOARD.md) before changes.
