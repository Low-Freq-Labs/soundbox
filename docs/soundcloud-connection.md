# SoundCloud connection

The personal build can use a user's public liked tracks to help choose artwork.
Settings → Connections includes the SoundCloud card alongside rekordbox. The
public build excludes the provider and does not import or display its code.

## Connect a public profile

Open **Connect**, enter your registered application's Client ID and Client Secret
and your public SoundCloud profile URL, then choose **Save**. SoundBox obtains an
application token using HTTP Basic authentication and `client_credentials`,
resolves the profile and reads `/users/{user_urn}/likes/tracks`. It does not use
`/me`, request private account access, open browser authorization or wait for a
callback. It changes no application registration or website settings.

Each user supplies their own credentials and profile. The app and installer carry
no personal connection state. Existing legacy OAuth tokens retain their backend
refresh/revocation compatibility; the new-connection UI uses public likes only.

**Edit…** preserves the connection on Cancel. Save can reuse a valid token when
credentials match, including an application token without a refresh token.
Changing credentials or profile clears the previous account's index before
scanning. **Refresh likes** performs an explicit refresh. A connected profile also
gets one launch refresh; opening Settings does not trigger a second attempt.
**Disconnect** removes local credentials, tokens and index without sending a
public-flow revocation or website sign-out request.

All Settings sections and admitted provider code are prepared before the main
window appears. Preparation performs no credential or network reads. The ready
Connections section attaches before its window-owned refresh worker starts;
Cancel remains available until retirement. Same-account cached likes stay usable
during refresh. Credential/token operations are serialized and retained through
actual worker completion.

## Private storage and requests

Client credentials and access/refresh tokens live in a macOS Keychain
generic-password item scoped to the AppData root. They never enter canonical
curation, library backups, logs, source or package output. The secret input is
masked. Credential and network work runs outside the UI thread.

Keychain **Always Allow** remembers access for SoundBox's signing identity;
**Allow** can prompt again on the next read. Repeated prompts require checking the
actual app identity rather than exposing secrets or allowing every application.

`connections/soundcloud/connection.json` stores nonsecret connection facts.
`likes.json` stores a disposable versioned index of metadata, artwork URLs and
source links, without audio or tokens. Both are outside canonical library
backup/Restore. Deleting the index does not delete curated artwork.

Likes requests use HTTPS on `api.soundcloud.com` and reject redirects. Profile
resolution permits one exact HTTPS API user redirect without forwarding
credentials across hosts. A complete scan atomically replaces the index; failed
or cancelled scans preserve the previous complete same-account index. Rotated
refresh tokens are persisted before subsequent requests or cancellation, because
abandoning a token response could lose the usable token. Metadata requests check
cancellation between receives; connect/header waits retain their bounded timeout.

## Artwork matching

Automatic discovery tries an unambiguous liked upload with matching artist or
complete credits first. When no strong match exists, a unique liked upload with
the same plain title and full artist prefix can qualify despite reordered
collaborators or promotional suffixes. Search still prefers an artist or editor
over a repost with only a matching title. Conflicting volume numbers and event
years rule out a match. Named versions, VIPs and excerpts retain separate checks.

**Review covers** indexes synced Likes once per check and combines matches with
saved comparisons. Previews load as needed. A local miss leaves online checks
available. Without synced Likes the normal online scan continues. **More**
can refresh a single comparison, check remaining covers online or recheck the
whole library. Existing Keep decisions remain tied to their cover and metadata.

When a current cover comes from a synced Like, Review filters out public
alternatives even if the local title has changed. It compares upload URLs
without sharing parameters. Only uploads present in the connected index
receive this protection. A heart on the website can be absent from that index.

An identical plain title and a partial uploader name alone cannot qualify a
match. Review can suggest a named edit for a plain local title when the song
name matches and the uploader and editor both match the local artist. This
works when either side omits the original artist prefix and with stylized Ø/O
credits. If both name different originals, the inferred edit does not qualify.
The matching editor’s upload ranks ahead of a repost with only song credits.
Review also checks for an original artist after the edit credit, long group
credits and omitted featured artists when the uploader matches the editor.
When an exact match is missing, Review compares the named editor, original
artist, featured credits and song wording against synced Likes. A change from
Flip to Remix can qualify when the uploader, local artist and named editor
agree. Different recording tags such as live, instrumental and extended mix
are checked before cleaning the search query. These suggestions require review
and never authorize an automatic replacement.

**Choose cover art** shows synced matches first, then public search results.
It loads up to four previews together and folds duplicate upload links and
thumbnail URLs into one choice. The grid wraps to fit narrower windows.

Tracks without an assigned artist have a blank artist cell. Background
discovery skips them. If an existing cover and a managed Default photo are
available, Suggested offers a local comparison. Keep preserves the current
cover. Replace returns the track to the balanced pool and blocks automatic
refetching. Under All, select that track and use Undo review change to restore
the original. Pool changes can reassign the displayed photo.

When the current track source looks like a credited artist account, suggestions
need evidence of a credited uploader or a fully credited Like. The comparison
is specific to that recording. The same uploader can be a good match elsewhere.
Review recognizes common handle decorations such as `musicby`, `dubs`,
`bass`, `dnb` and `official`, including one prefix and suffix together.
They are hints for comparing uploads. For profile lookup, a decorated display
name can raise confidence only when the underlying handle matches the plain
artist name. Handle matching does not verify ownership or change artist tags.
**Choose another cover** still supports manual searches. Every replacement
requires approval and keeps the original available for undo. SoundCloud access
reads metadata and images only. It never changes the connected account.

If two rekordbox entries point to the same audio file through a folder symlink
and a direct path, Collection and export can [share one cover](DEVICES.md#shared-recordings-and-cover-art).
A manual choice takes priority over automatic artwork. The original images
remain attached to their individual entries.

Connecting does not clear misses, blocks or manual artwork and does not force a
library-wide fetch. Automatic artwork is an independent option, initially off.
Per-track Fetch and Choose stay explicit. Source-policy exclusions apply across
likes, search, suggestions, previews and cache publication. Automatic exclusions
look for seller terms in account names or handles, including combinations such
as “pl8 trader” and “dubplate seller”. A plate reference alone, a song title or
an account describing itself as an archive does not trigger that rule.
Custom exclusions live in `art/source-policy.json` and follow ordinary backup.
Preserved images remain recoverable without making an excluded source eligible.

Online artwork uses HTTP or HTTPS links. Direct page and image requests check
redirects too. Local files still use the file chooser.

Offline tests cover request, matching, persistence and worker boundaries. They do
not certify live Keychain consent, a user's application-token exchange or service
access. See [release boundaries](release-boundaries.md),
[first launch](first-launch.md) and [HANDOFF](HANDOFF.md).
