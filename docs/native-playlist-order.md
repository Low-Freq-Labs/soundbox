# Native playlist organization

Native playlist edits use the shared source worker, exact per-library permission,
DB/XML journal, independent readback and durable canonical ACK. The source must
remain the selected supported rekordbox 6.x library throughout the operation.

## Browser order and selection

Regular playlists preserve authored occurrence order, including duplicate songs.
Collection and intelligent playlists default newest first. Header sorting changes
the view, not native membership order. Artists is a virtual SoundBox view and
creates no native folders or per-artist playlists.

In local playlists, selection follows individual copies through sorting and
filtering. Removing displayed copies preserves other occurrences. A changed
duplicate count invalidates ambiguous selection, and pending changes that
displace a removal target prevent removal at the stale position.
The table remembers the focused entry and column separately for each view.
Clearing a search restores a hidden entry if its local or XML copy or native
membership is still identifiable. If the filter hides the cursor but leaves other selected
entries visible, focus moves to the first of those entries.

If membership changes while a duplicate prompt is open, both Finder imports
and internal drops preserve the newer edit and ask for a fresh drop.
Renaming or deleting a local playlist invalidates its open track menus,
duplicate prompts and deletion confirmations, even if another playlist
has the same name and songs.
While membership edits are queued, retry Finder imports, renames and deletions
of the affected playlist after its saves finish. This also protects playlists
inside a folder being deleted. An add followed by a removal can restore the
original list while both saves still need the same playlist.

Dragging regular-playlist tracks captures exact occurrence identities and composes
the supported removal/append operations. Hidden members, duplicate occurrences
and retained rows survive. This is not a separate TrackNo-only writer.

Folders and playlists support native sibling placement. Center drops append into
a folder; edge drops place before/after an exact anchor. Selection, expanded
folders and drafts survive sparse acknowledgements. A pending projection is an
intention, not native/export success.

## Capabilities

| Operation | Boundary |
| --- | --- |
| Ordinary CRUD/membership | Local regular playlist/folder create, rename, delete and registered-track append/remove |
| Ordinary sibling ordering | Compose bounded adjacent swaps; no cross-parent authority |
| My Tag intelligent creation | ANY/OR rule over exact selected tag IDs/UUIDs |
| Intelligent append creation | Separate nonempty-folder constructor; existing siblings stay intact |
| Normalized smart creation | Separate gapped/empty/mixed destination profile and smart constructor windows |
| Local smart delete | Exact target/rule/history and supported following-sibling states |
| Smart inline rename | Name/local-clock/window only; opaque rule and identity retained |
| Mixed sibling reorder | Dragged row first, then displaced peers in source order |
| Smart cross-parent move | Exact source/destination parents and append placement |
| Generic node placement | Local regular/smart/folder targets, exact anchors and nested subtrees |
| Normalized ordinary/folder creation | Independent constructor/placement/naming protocols |

A capability does not enable another row history, operation or profile. Existing
narrower permissions remain narrow. Unsupported remote/sync states, ambiguous
ordering, duplicate positions, changed identities and cycles fail closed.

## Constructor and ordering laws

Ordinary adjacent ordering changes the dragged row before its displaced neighbor,
using separate local counter/SQL-clock steps. Long moves compose that primitive
inside one transaction. Only the required selected XML tokens change.

Intelligent mixed ordering has its own dragged-first multi-row law, with one
counter step per changed row and independent SQL clocks. It does not borrow
ordinary adjacent arithmetic. Displaced peers retain their XML tokens; the target
and applicable parent have independent clocks.

Smart constructors separate construction/placement from the combined name/rule
save. Folder append leaves existing peers unchanged. Normalized constructors
freeze affected peers and their clocks across sequence gaps. The smart maximum-Seq
constructor is not an ordinary-folder rule. An opcode/profile is never silently
upgraded during Retry.

Moves pin target kind/UUID/rule, old/new parent UUIDs, anchors and descendant
identities. They preserve subtree memberships, descendant rows and source gaps.
Only supported numerically changed destination rows and exact XML tokens mutate.

## Admission and acknowledgement

The UI captures the complete request and any placement/dependency sidecar before
source work. Canonical sparse admission is durable before SQL. New requests cannot
race pending tag creation/rename, source departure or an earlier unacknowledged
catalog transition.

For a missing qualified domain, the default worker binds permission to the actual
source using the exact durable queue head. A scoped grant retains fresh intent
proof on later operations. Existing original grants and supplied factories keep
their own limits; factories do not silently enroll another source.

A verified committed transition can renew only its exact causal tail. Independent
native edits, an equal-looking catalog or an old receipt cannot rebase a new
intention. Failed ACK retains the source receipt and the same operation identity.
Canonical conflict is attention, never a save of stale GUI state over newer data.

Folder deletion freezes the reviewed subtree and active membership occurrences.
Checking every child separately does not authorize deleting its parent. Mixed
smart trees additionally bind their semantic rule/history digest. Actual row-state
and deletion-profile guards remain independent of that confirmation.

## Local presentation

Star, Music note and Vinyl icons are local preferences keyed by exact source,
library, playlist ID and UUID. They neither rename native entries nor grant writes.
Deleting/renaming a native item updates only its matching preference. Source folder
selection retains explicit ancestry without importing unselected parents.

See [native prep](rekordbox-prep.md), [developer map](developer-map.md) and
[runtime contracts](runtime-contracts.md) for source ownership and recovery.
