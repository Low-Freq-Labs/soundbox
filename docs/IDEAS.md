# SoundBox exploratory ideas

Reviewed November28,2026; October25 ranking findings remain dated evidence.
These are concepts requiring a UX workshop with Sonny,
not active tasks or approved changes. Committed sequencing belongs in
[ROADMAP](ROADMAP.md); current player behavior belongs in [PLAYER](PLAYER.md).
The original July 22 proposal is preserved in Git history.

Keep the existing interface focused. Choose small, useful additions rather than
implementing this list wholesale. Preserve source audio and the independently
accepted rekordbox read/write boundaries; an idea never grants source authority.

## USB write isolation — unaccepted architecture option

The November28 defect pass has an [enforced-write-lease proposal](usb-write-isolation-design.md)
for the remaining mounted-volume ownership races. An administrator-installed
helper would change the current app-only installation boundary; its actual
exclusion and recovery behavior must first be proved on private filesystem images.
This is a review option, not an approved feature, privilege or compatibility change.

## Artwork decisions as ranking evidence — October 25 findings

Sonny asked whether Keeps and replacements can improve future selection. A local
read-only audit of saved decisions and prepared candidates found useful patterns:
existing artist/label art often beats a repost; matching artist prefixes can
inflate the score for a different song; nested or informal edit credits can be
lost; stripping years can equate distinct live-event recordings; genuine
profile-to-track-cover upgrades are useful. Some replacements
intentionally use another song's artwork, as Sonny explicitly confirmed. Keep
means the current image is preferred in this context, not that every alternate
is bad or the uploader should be excluded.
The reported SPASS candidate came from the explicitly named Plate Selling
account; the seller-role rules now include bare plate plus selling/trading forms.

Shipped per-track decisions protect approved covers. Duplicate tracking links
and equivalent resized/recompressed images are separately filtered from review.
Cross-track learning is not implemented. Possible future work: retain a small
local decision record with the exact displayed candidate and action, distinguish
artwork preference from recording identity, compare candidate evidence against
the existing source before suggesting a downgrade, and evaluate ranking changes
against both accepted and rejected examples. Never infer blanket publisher trust,
new artist aliases or song equivalence from an artwork choice. Keep broad manual
choices available and preserve explicit decisions across matcher changes.

These are evidence-led design findings, not authorization for automatic cover
replacement or an implemented training system.

| Idea | Existing foundation | Possible future addition |
| --- | --- | --- |
| Sync report | Backend reports, nonmodal summaries and attention dialogs expose transaction outcomes | A more detailed summary of additions, removals, bytes, durations and warnings |
| iPod dry-run preview | Stock/composite iPods retain guarded planning; ordinary Export/Sync is authorized by its gesture | An optional itemized iPod preview, without adding a USB approval step |
| Device health | Stock-iPod tabs show identity, storage, music, playlists and playback facts | Reliable battery/filesystem facts or equivalent Rockbox diagnostics where available |
| Export/sync result detail | Explicit operations already avoid unchanged transfers | A concise unchanged/modified/new breakdown after a requested operation, without idle USB comparisons |
| Sync history | Transaction/recovery evidence exists | A user-facing history of device, date, changes, bytes and duration |
| Duplicate inspector | Existing identity/source checks protect sync correctness | Review alternate files or masters and select a preferred version explicitly |
| Artwork dashboard | ART column, artist catalog, missing-art workflow and sticky blocks exist | One consolidated coverage view with explicit repair actions |
| Smart collections | Curated playlists exist | Small automatic views such as Recently Added, Never Played or Needs Cue Points |
| Library health | Missing-link repair, artwork status and playlist checks exist | A consolidated factual view of unresolved issues; no unexplained quality score |
| iPod verification summary | Stock/Rockbox Verify and composite Repair remain explicit tools | A clearer report of requested checks; generic USBs retain no verification menu or eject check |
| DJ readiness | Individual metadata and source checks exist | An explicit checklist for a chosen destination, without implying unaccepted player, firmware or media-profile support |

Recovery counts and database digests remain backend diagnostics, not stock-device
dashboard rows. Embedded-art extraction is not shipped; its precedence needs a
separate design protecting manual choices and sticky removals. Stock, Rockbox,
generic USB and the implemented dedicated CDJ capabilities remain distinct.

## SoundBox playlists in rekordbox — delivered ordinary workflow

The September26 concept is implemented for ordinary playlist/folder CRUD,
registered-track membership and independently accepted direct imports. The
requested existing Collection/custom-playlist upgrade is complete. Artists stays
virtual-only. See [the workflow](shared-library-workflow-plan.md) and
[current scope](ROADMAP.md); this is no longer an unimplemented transfer idea.

My Tag smart-playlist creation passed separate exact-library acceptance November12,
including multiple ANY/OR conditions. That part of the October26 proposal is delivered;
existing intelligent-rule/cloud mutations and new write domains still require
their own proof and authorization.
No entry in this ideas page expands any accepted source API.
