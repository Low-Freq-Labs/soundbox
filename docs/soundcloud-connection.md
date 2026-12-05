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

Confident artist-upload matches rank ahead of general results, with likes helping
within the eligible tier. Likes are an optional ranking aid, not the entire search
universe. Ambiguous or unusable matches fall back to general search. Cached
accountable likes remain useful when online search fails.

Artist, song, Unicode credit and named remix/VIP boundaries still apply. A like
does not justify substituting a different edition, and uploader-name matching
does not certify an official account. Review can offer labeled alternatives;
unattended fetching keeps the stronger threshold. This connection reads metadata
only: it never likes/unlikes, reposts or edits tracks.

Connecting does not clear misses, blocks or manual artwork and does not force a
library-wide fetch. Automatic artwork is an independent option, initially off.
Per-track Fetch and Choose stay explicit. Source-policy exclusions apply across
likes, search, suggestions, previews and cache publication. Seller/dealer/shop/
trader handles are excluded; a song title containing “dubplate” alone is not.
Custom exclusions live in `art/source-policy.json` and follow ordinary backup.
Preserved images remain recoverable without making an excluded source eligible.

Offline tests cover request, matching, persistence and worker boundaries. They do
not certify live Keychain consent, a user's application-token exchange or service
access. See [release boundaries](release-boundaries.md),
[first launch](first-launch.md) and [HANDOFF](HANDOFF.md).
