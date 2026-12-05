# Keyboard

Settings → Keyboard is prepared before the main window appears. It shows a
searchable two-column action list with keycaps, Add shortcut, per-action Reset and
removal controls together. These are SoundBox mappings, not global OS hotkeys.

## Editing a binding

Click a keycap to replace it or Add shortcut to record another combination.
Unbind removes only that existing shortcut. Removing the last binding saves an
explicit unassigned override; adding a binding does not expose Unbind.

A conflict names the current action and offers an explicit Move shortcut.
Reset all asks before replacing configured mappings. Failed storage preserves the
previous live mapping and editor values. Multiple bindings can belong to one action.

`settings.keyboard` is a versioned action-to-bindings overlay in portable state.
Missing actions inherit defaults; empty lists mean deliberately unassigned.
Unknown extension fields survive edits. Unsupported schemas stay preserved and
read-only; corrupt or ambiguous bindings do not execute. Restore reloads the
editor and router together.

## Default controls

| Key | Action |
| --- | --- |
| Space | Play/pause the loaded deck |
| C | Held session CUE |
| 1–8 | Trigger populated active-page cue, or capture an empty cue |
| Command-1–8 | Delete corresponding active-page cue |
| 9 / 0 | Select Hot / Memory page |
| = / - | Zoom in / out |
| Command-R | Rename the selected item |
| Command-A | Select all songs in the active browser |

Existing explicit custom assignments take precedence over added defaults. Text
editors retain native Select All. Graveyard keeps its ordinary multi-selection.

Track navigation, beat jumps, waveform display, autoplay, loading, search,
library actions, Settings and beatgrid controls are available through the action
catalog. Actions without a default can be assigned in Settings. The shared catalog
is `desktop/keyboard.py`; an action must have a real dispatcher.

## Cue ownership

Cue commands follow the active page. A captured hold remembers its original page
and slot until release, even after page/modifier changes. Repeated key events do
not retrigger. Multiple physical bindings keep a shared control held until its
last release. Focus loss, shutdown and successful remapping release held controls.

An empty cue capture does not start preview, including when its save finishes
before release. Populated cues recall exact native positions. Quantize snaps only
a new capture to the nearest current beat; existing cues remain exact.

Memory recall also moves the temporary CUE anchor to that saved position. Hot
cues retain normal running playback; paused hold-preview and Play latch keep
ordinary deck behavior. Page switching does not strand a hold.

Starting shortcut recording releases existing holds before installing its capture
filter. Cancel or a refused save leaves those holds released while preserving the
previous mapping. Stored inactive extension bindings cannot trigger hidden actions.

## Focus boundaries

Search, inline editors, dialogs and settings lists retain normal text/navigation.
A shortcut cannot steal typing from an editor. Settings toggle works from nontext
settings controls. Sidebar Rename edits only the plain name; Enter saves and
Escape cancels without editing icons/counts.

Load selected track uses the visible active browser selection, including Artists;
a filtered/hidden track cannot supply it. Play/Pause operates the loaded deck
independently. Graveyard permits playback and existing-cue recall for its own
selection, but no new cue creation/deletion or captured playback queue.

Beatgrid shortcuts share mouse guards, zoom-scaled nudges and Shift step behavior.
BPM Value is an editor rather than a shortcut action. Mapping supports key/modifier
combinations and multiple bindings, not macros or multi-stroke sequences.

See [PLAYER](PLAYER.md), [native prep](rekordbox-prep.md) and
[test-release-gate](test-release-gate.md) for transport and validation boundaries.
