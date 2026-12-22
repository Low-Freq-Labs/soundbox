# Current scope

Keep [installed build 249](HANDOFF.md) in place until Sonny requests a new build.
Next session, investigate the remaining bugs. Start with intermittent waveform
hitches at 120 Hz. Recheck BLUE at 256, 32 and 576 pt/s and compare RGB and
3BAND. Use the timing trace and the original thresholds. The full gate passed
while a separate real-track run still caught a 25 ms presentation gap.

Also revisit navigation stalls during sustained saves, long-grid preview delays,
paused RGB brightness, cold USB settings and large selections. Keep the missing
import and pending conversion warning distinct from the playback findings.
Local reproduction details are in `build/check/stress-notes.txt`.

Preserve partial-cancel journals and any unretired rollback payloads.
Their original disposal evidence was never persisted. Never reconstruct disposal
authority from a new capture or restore an earlier installation snapshot over
live curation.
