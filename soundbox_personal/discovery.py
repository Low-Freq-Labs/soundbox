"""Existing SoundCloud discovery for the optional personal module.

Not cleared for public distribution. Packaging does not waive service terms.
Returns candidates/results only; core owns persistence and worker lifetimes.
"""

from __future__ import annotations

import difflib
import importlib
import io
import logging
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from typing import cast

from soundbox.art_sources import account_name, excluded_source, profile_source
from soundbox.metadata import editor_credits
from . import operations
from .operations import ScopedResponse, bounded_operation, checkpoint, read_response, request_timeout

operation_scope = operations.operation_scope


# Compatibility re-exports; local storage has no discovery dependency.
from soundbox import artwork

ArtCache = artwork.ArtCache
ArtResult = artwork.ArtResult

LOG = logging.getLogger("soundbox.artfetch")

MIN_CONFIDENCE = 0.80      # title-match floor; wrong art is worse than no art
_UPLOADER_MATCH = 0.7      # uploader name ~ artist => it really is them (avatar path)
_UPLOADER_SAME = 0.90      # uploader IS the artist's own account => trust their upload
# Collab separators — "DENNETT x MACKAI", "A & B", "FLY VS HORSE". Split so we can try
# each artist alone (one of them posted it) for both the cover and the avatar floor.
_ARTIST_SPLIT = re.compile(
    r"\s+(?:x|&|vs\.?|\+|feat\.?|ft\.?|w/)\s+|\s*,\s*", re.I)
_MAX_IMG = 6 * 1024 * 1024  # 6 MB safety cap
# A browser-like UA — SoundCloud's HTML pages (used for the avatar og:image) and
# the image CDN both serve fine with this; a bare bot UA can get 403'd.
_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Soundbox/1.0"}
_EXCLUDED_ACCOUNTS: frozenset[str] = frozenset()


def prepare_runtime() -> None:
    """Prepare admitted search code at startup without requests or credentials."""
    for name in ('yt_dlp', 'yt_dlp.networking.common', 'yt_dlp.extractor.soundcloud'):
        importlib.import_module(name)


def configure_source_exclusions(accounts) -> None:
    """Core supplies immutable local preferences; discovery never writes them."""
    global _EXCLUDED_ACCOUNTS
    _EXCLUDED_ACCOUNTS = frozenset(accounts)


def _excluded(entry: dict) -> bool:
    return excluded_source(entry.get("uploader") or "",
                           entry.get("webpage_url") or entry.get("url") or "",
                           uploader_url=entry.get("uploader_url") or "",
                           excluded_accounts=_EXCLUDED_ACCOUNTS)


def _version_artists(title: str) -> list[str]:
    return list(dict.fromkeys(name for names, _ in editor_credits(title)
                              for name in _split_artists(names)))


def _publisher_rank(artist: str, title: str, uploader: str, score: float) -> int:
    if score < MIN_CONFIDENCE:
        return 0
    if any(_ratio(name, uploader) >= _UPLOADER_SAME for name in _version_artists(title)):
        return 2
    return int(any(_ratio(name, uploader) >= _UPLOADER_SAME
                   for name in dict.fromkeys([artist, *_split_artists(artist)])))


def _review_publisher_rank(artist, title, entry, score):
    """An inferred editor can be the best publisher without authorizing automatic use."""
    uploader = entry.get("uploader") or ""
    if 0 < score < MIN_CONFIDENCE:
        candidate = _clean_search_title(entry.get("title") or "")
        if (_implicit_edit(title, artist, candidate, uploader)
                or _same_editor_song(title, candidate, uploader)):
            return 2
    return _publisher_rank(artist, title, uploader, score)


# Version / format / annotation junk DJs add to working files (v7, FINAL, [140 BPM],
# "(1)", wav…). Stripped from the SEARCH QUERY ONLY — never from the displayed or
# exported title. Makes the fuzzy title match land the real cover instead of falling
# back to the artist avatar.
_JUNK_BPMKEY = re.compile(r"[\[(][^\[\]()]*\bbpm\b[^\[\]()]*[\])]", re.I)  # [140 BPM _ D# MINOR]
# A whole bracket group whose ENTIRE content is a version/promo marker (never part of a
# real title — anchoring on the full content protects "(FREE BIRD)", "(DENNETT REMIX)",
# "(SAKURO VIP)", etc.). Optional leading "<n>k" catches download-count promos like
# "(4K FREE DL)". Also swallows a bare bracketed number: "(1)", "(140)".
_JUNK_BRACKET = re.compile(
    r"[\[(]\s*(?:\d+k?\s+)?(?:"
    r"final(?:\s*v?\d+)?|master(?:ed)?|remaster(?:ed)?|full|"
    r"free\s*(?:d\s*/?\s*l|download)?|d\s*/?\s*l|download|out\s*now|buy\s*now|"
    r"original\s*mix|extended\s*mix|radio\s*(?:edit|mix)|"
    r"playable|snippet|preview|teaser|plate|dub\s*plate|wip|draft|rough|\d+)"
    r"\s*[\])]", re.I)
# Promo phrases safe to strip ANYWHERE (also appear un-bracketed: "TRACK -FREE DOWNLOAD-").
_JUNK_PHRASES = re.compile(
    r"\b(?:free\s*(?:download|dl)|out\s*now|buy\s*now|original\s*mix|extended\s*mix|"
    r"radio\s*(?:edit|mix))\b", re.I)
_JUNK_VER = re.compile(r"\bv\.?\d+(?:\.\d+)?\b", re.I)                     # v1, v.7, v2.3
# Single words safe to strip ANYWHERE (bare, not just bracketed). master\d* catches
# "MASTER694"-style mixdown stamps (measured from real-library curation edits).
_JUNK_TERMS = re.compile(
    r"\b(?:final|master(?:ed)?\d*|remaster(?:ed)?|wip|draft|rough|playable|"
    r"wav|flac|mp3|aiff?|alac|lossless|320|256|192|128|24 ?bit|16 ?bit)\b", re.I)
_JUNK_EMPTY_BRACK = re.compile(r"[\[(]\s*[\])]")    # leftover empty () []
# Measured from real-library manual title fixes:
_JUNK_DUR = re.compile(r"^\s*\(\d+\.\d+\)")         # leading "(3.40)" duration stamp
_JUNK_DATE = re.compile(r"\(?\b\d{1,2}-\d{1,2}-\d{2,4}\b\)?")  # "(03-25-25)" WIP stamps
# NOTE: the library owner's OWN edit tags (e.g. "(myname edit)") are deliberately
# NOT stripped for search — a coverless own-edit is the owner's visual cue that a
# track is collection-cleanup bait. A user decision; don't "fix" it.
_JUNK_KEYTOK = re.compile(r"\b\d{1,2}[AB]\b", re.I)  # bare Camelot tokens: 4A, 10a
_JUNK_BPMTOK = re.compile(r"\b1\d{2}\b")            # bare 3-digit BPM: 140, 174
_JUNK_YEAR = re.compile(r"\b(?:19|20)\d{2}\s*$")    # trailing year: "... 2021"


def _clean_search_title(title: str) -> str:
    # Cache immutable text only; retain the original fallback/error behavior
    # for non-string inputs, including falsy unhashable values.
    return _clean_search_text(title) if type(title) is str else _clean_search_text.__wrapped__(title)


@lru_cache(maxsize=8192)
def _clean_search_text(title: str) -> str:
    """Strip DJ version/format/promo junk so the fuzzy match sees the real track name,
    landing the real cover instead of an artist-avatar fallback.

    Whole-bracket junk is anchored on the FULL bracket content, so real tags like
    "(DENNETT REMIX)" / "(SAKURO VIP)" survive; only bare version/format words are
    stripped anywhere. Conservative: leaves bare trailing numbers ('Area 51') alone.
    Falls back to the original if it empties out."""
    s = title or ""
    s = s.replace("_", " ")     # "ABYSS_-_FEINT" / "beanie_god" search terribly raw
    s = _JUNK_DUR.sub(" ", s)
    s = _JUNK_DATE.sub(" ", s)
    s = _JUNK_BPMKEY.sub(" ", s)
    s = _JUNK_BRACKET.sub(" ", s)
    s = _JUNK_PHRASES.sub(" ", s)
    s = _JUNK_VER.sub(" ", s)
    s = _JUNK_TERMS.sub(" ", s)
    s = _JUNK_KEYTOK.sub(" ", s)
    s = _JUNK_BPMTOK.sub(" ", s)
    s = _JUNK_YEAR.sub(" ", s)
    s = _JUNK_EMPTY_BRACK.sub(" ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -_([")
    return s or (title or "").strip()


def _norm(s: str) -> str:
    return _normalized_text(s) if type(s) is str else _normalized_text.__wrapped__(s)


@lru_cache(maxsize=8192)
def _normalized_text(s: str) -> str:
    # SoundCloud can return decomposed accents (Ade\u0301la) while local tags
    # use precomposed ADÉLA. Normalize identities before accountability checks.
    return "".join(ch for ch in unicodedata.normalize("NFKD", s or "").casefold()
                   if ch.isalnum())


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _core_title(clean: str) -> str:
    """The bare song name: drop bracket groups (VIP/remix/flip) and a leading
    'ARTIST - ' prefix. 'SAKURO - CORROSION' -> 'CORROSION'; 'GNARLY (DENNETT REMIX)'
    -> 'GNARLY'. Used to match an artist's own upload that omits the prefix."""
    s = _unbracketed_title(clean)
    s = re.sub(r"^\s*[^-]{1,30}\s+-\s+", "", s)
    return re.sub(r"\s{2,}", " ", s).strip() or (clean or "")


def _unbracketed_title(clean: str) -> str:
    return re.sub(r"\s+", " ", re.sub(
        r"[\[(][^\[\]()]*[\])]", " ", clean or "")).strip(" -")


def _core_title_for_artist(clean: str, artist: str) -> str:
    """Return the song side of ``ARTIST - TITLE`` *or* ``TITLE - ARTIST``.

    Working-file names use both orientations.  The older unconditional
    left-side drop turned ``CRASH TEST - WODD`` into the bogus core ``WODD``;
    because WODD was also the uploader, any WODD upload could then receive the
    own-account 0.90 rescue.  Use the effective artist to orient the split and
    retain the conservative legacy fallback when neither edge is identifiable.
    """
    # A remixer inside brackets is not the artist edge of a hyphenated title.
    # Otherwise "Huey - Song (SAINT MILLER REMIX)" yields the bogus core "Huey".
    parts = re.split(r"\s+-\s*|(?<=\w)-\s+", _unbracketed_title(clean), maxsplit=1)
    if len(parts) == 2:
        left, right = (part.strip() for part in parts)
        na = _norm(artist)
        if na:
            left_norm, right_norm = _norm(left), _norm(right)
            if na in left_norm and na not in right_norm:
                return right or _core_title(clean)
            if na in right_norm and na not in left_norm:
                return left or _core_title(clean)
        # Loose "Huey- Song (EDITOR REMIX)" spelling is common in remix
        # filenames. Without explicit edit credits, preserve a potentially
        # meaningful hyphenated song name rather than stripping it blindly.
        if len(left) <= 30 and _edit_signature(clean):
            return right or _core_title(clean)
    return _core_title(clean)


def _split_artists(artist: str) -> list[str]:
    """Individual artists in a collab string ('DENNETT x MACKAI' -> [DENNETT, MACKAI]).
    A single artist yields just itself. De-dupes; drops stopword fragments."""
    if not artist:
        return []
    out, seen = [], set()
    for p in _ARTIST_SPLIT.split(artist):
        p = p.strip(" -_")
        k = _norm(p)
        if len(p) >= 2 and k not in seen and k not in ("the", "feat", "ft"):
            seen.add(k); out.append(p)
    return out


def _edit_signature(title: str) -> tuple:
    """Keep named versions distinct while allowing reordered collab credits."""
    return tuple(sorted((tuple(sorted(_norm(p) for p in _split_artists(names))),
                         {"edition": "edit", "rmx": "remix"}.get(kind.casefold(), kind.casefold()))
                        for names, kind in editor_credits(title)))


def _credited_title_score(clean: str, cand: str, artist: str) -> float:
    """Compare reordered working names only with identical explicit edit credits.

    Both full and prefix-free forms are needed for "EDITOR - SONG Original Artist
    (EDITOR Remix)" versus "Original Artist - SONG (EDITOR Remix)". A separate
    song-name check stops long matching credits from hiding a different song.
    """
    signature = _edit_signature(clean)
    if not signature or signature != _edit_signature(cand):
        return 0.0
    core = _core_title_for_artist(clean, artist)
    other = _core_title_for_artist(cand, artist)
    nc, no = _norm(core), _norm(other)
    if _ratio(core, other) < 0.90:
        # Only tolerate an extra song suffix when the other title explicitly
        # identifies that suffix as its original artist (including minor typos).
        def has_original_suffix(song: str, shorter: str, title: str) -> bool:
            parts = re.split(r"\s+-\s*|(?<=\w)-\s+", _unbracketed_title(title), maxsplit=1)
            return (len(parts) == 2 and len(shorter) >= 6 and song.startswith(shorter)
                    and _ratio(song[len(shorter):], parts[0]) >= 0.90)

        if not (has_original_suffix(nc, no, cand) or has_original_suffix(no, nc, clean)):
            return 0.0

    def forms(title: str, song: str) -> list[str]:
        brackets = " ".join(re.findall(r"[\[(][^\[\]()]*[\])]", title))
        return [" ".join(sorted(re.findall(r"[^\W_]+", s.casefold())))
                for s in (title, f"{song} {brackets}")]

    return max(_ratio(a, b) for a in forms(clean, core) for b in forms(cand, other))


# Whole decorations only. Never strip a tag from stored artist metadata or
# recursively reduce one account name until it resembles a different artist.
_ACCOUNT_PREFIXES = (
    "dj", "iam", "its", "musicby", "official", "officialdj", "prod", "prodby",
    "producedby", "real", "soundsby", "theofficial", "thereal", "thisis", "weare", "whois",
)
_ACCOUNT_SUFFIXES = (
    "aif", "audio", "bass", "bassmusic", "beats", "beatz", "dbz", "dj", "dnb", "dotwav",
    "drumandbass", "dub", "dubs", "dubstep", "dubstepper", "dubz", "edm", "flp", "mp3",
    "music", "musicc", "musicofficial", "musik", "musix", "muzic", "muzik", "mvsic",
    "official", "officialmusic", "productions", "riddim", "scmusic", "sound", "soundproject",
    "sounds", "soundz", "thedj", "tunes", "tunez", "ukg", "wav", "wubs", "wubz",
)
_SHORT_NAME_SUFFIXES = ("official", "music", "sounds", "audio", "beats", "dj", "dubz", "dubstep")


@lru_cache(maxsize=8192)
def _tagged_names(value: str) -> frozenset[str]:
    """Return possible normalized credits for a decorated account, never proof."""
    key = _norm(value)
    names = set()
    for prefix in _ACCOUNT_PREFIXES:
        if key.startswith(prefix) and len(key) >= len(prefix) + 4:
            base = key[len(prefix):]
            names.add(base)
            # Allow one tag at each end, as in its<artist>music.
            for suffix in _ACCOUNT_SUFFIXES:
                if base.endswith(suffix) and len(base) >= len(suffix) + 4:
                    names.add(base[:-len(suffix)])
    for suffix in _ACCOUNT_SUFFIXES:
        minimum = 2 if suffix in _SHORT_NAME_SUFFIXES else 3
        if key.endswith(suffix) and len(key) >= len(suffix) + minimum:
            names.add(key[:-len(suffix)])
    for region in ("uk", "aus", "nz"):
        if key.endswith(region) and len(key) >= len(region) + 4:
            names.add(key[:-len(region)])
    if re.match(r"im[-_.\s]", value, re.I):
        names.add(key[2:])
    return frozenset(name for name in names if len(name) >= 2)


def _credit_handle(url, credits):
    """A ranking hint only. Compare whole names, never arbitrary short prefixes."""
    raw = account_name(url)
    if not raw:
        return False
    if _norm(raw) in credits or not credits.isdisjoint(_tagged_names(raw)):
        return True
    return any(_norm(raw[:m.start()]) in credits for m in re.finditer(r"[-_]", raw))


def _artist_hint(name: str, uploader: str) -> bool:
    """Human-review evidence for branded/alternate accounts, not verification."""
    if _ratio(name, uploader) >= _UPLOADER_SAME:
        return True
    key = _norm(name)
    words = [_norm(word) for word in re.findall(r"[^\W_]+", uploader)]
    # Word boundaries matter: Mport's Xports contains Mport, Randomport does not.
    return len(key) >= 4 and (key in words or key in _tagged_names(uploader))


def _song_words(title: str) -> tuple[str, ...]:
    words = []
    for word in re.findall(r"[^\W_]+", unicodedata.normalize("NFKD", title).casefold()):
        word = _norm(word)
        if word in {"n", "and", "the", "a", "s"}:
            continue
        if len(word) >= 6 and word.endswith("ing"):
            word = word[:-3]
        elif len(word) >= 5 and word.endswith("in"):
            word = word[:-2]
        words.append(word)
    return tuple(words)


@lru_cache(maxsize=8192)
def _editor_song(title: str):
    """Extract a named edit's song and optional original credits for review.

    In 'Song (Editor Remix) - Original' the edit is attached to the left
    side. Keep hyphens inside names intact and leave multi-part titles alone.
    """
    if not _edit_signature(title):
        return None
    parts = re.split(r"\s+[-–—]\s+", title)
    original = ""
    if len(parts) == 1:
        song = title
    elif len(parts) == 2:
        if _edit_signature(parts[0]):
            song, original = parts
        else:
            original, song = parts
    else:
        return None
    core = _unbracketed_title(song)
    core, *feature = re.split(r"\s+(?:feat|ft)\.?\s+", core, maxsplit=1, flags=re.I)
    return _norm(core), _norm(original), _norm(feature[0]) if feature else ""


def _same_editor_song(clean, candidate, uploader):
    signature = _edit_signature(clean)
    if len(signature) != 1 or signature != _edit_signature(candidate):
        return False
    if _norm(uploader) not in signature[0][0]:
        return False
    a, b = _editor_song(clean), _editor_song(candidate)
    if not a or not b or len(a[0]) < 4 or a[0] != b[0]:
        return False
    if any(x and y and x != y for x, y in zip(a[1:], b[1:])):
        return False
    # An exact editor and title do not make a VIP, live recording or mashup
    # interchangeable with a regular upload.
    versions = r"\b(?:vip|live|mashup|instrumental|extended|radio)\b"
    return re.findall(versions, clean.casefold()) == re.findall(versions, candidate.casefold())


def _implicit_edit(clean, artist, candidate, uploader):
    """A plain local title may store the editor only in the artist field."""
    if not _plain_song(artist, clean, clean):
        return False
    song = _norm(_core_title(candidate))
    if len(song) < 4 or song != _norm(_core_title(clean)):
        return False
    # A missing original artist on either side is fine. Do not discard two
    # different originals or a local parenthetical identifying another version.
    local = _norm(clean)
    remote = _norm(_unbracketed_title(candidate))
    if local != _norm(_unbracketed_title(clean)) or (song not in (local, remote) and local != remote):
        return False
    signature = _edit_signature(candidate)
    if len(signature) != 1 or len(signature[0][0]) != 1 or re.search(r"\bvip\b", candidate, re.I):
        return False
    # Stylized artist names can differ from their spelling inside the credit.
    editor = signature[0][0][0].replace("ø", "o")
    return len(editor) >= 3 and editor == _norm(artist).replace("ø", "o") == _norm(uploader).replace("ø", "o")


def _bare_title_match(clean, artist, candidate):
    return bool(_norm(clean) == _norm(candidate) and _plain_song(artist, clean, clean)
                and _norm(clean) == _norm(_core_title(clean)))


def _review_score(clean: str, core: str, artist: str, entry: dict, *, whole_artist=True) -> tuple[float, str]:
    """Broader visible possibilities require a publisher/credit anchor and song evidence.

    These never enter unattended fetching. Explicit different version credits
    remain a hard boundary even when title/uploader similarity is otherwise high.
    """
    title, uploader = entry.get("title") or "", entry.get("uploader") or ""
    score = _match_score(clean, core, artist, title, uploader, entry.get("artists"), allow_excerpt=True)
    if score >= MIN_CONFIDENCE:
        return score, ""
    ours, theirs = _edit_signature(clean), _edit_signature(_clean_search_title(title))
    if whole_artist and theirs and not ours and _implicit_edit(clean, artist, _clean_search_title(title), uploader):
        return .75, "Possible match • uploader and edit credit match the local artist"
    if (theirs and ours != theirs or
            bool(re.search(r"\bvip\b", clean, re.I)) != bool(re.search(r"\bvip\b", title, re.I))):
        return 0.0, ""
    if ours and _same_editor_song(clean, _clean_search_title(title), uploader):
        return .77, "Possible match • same song and editor with different credit placement"
    if _bare_title_match(clean, artist, _clean_search_title(title)):
        if _norm(artist) in _tagged_names(uploader):
            return .72, "Possible match • artist name with an account tag"
        return 0.0, ""
    anchors = _version_artists(clean) if ours else list(dict.fromkeys([artist, *_split_artists(artist)]))
    if not any(_artist_hint(name, uploader) for name in anchors):
        return score, ""
    candidate_core = _core_title_for_artist(_clean_search_title(title), artist)
    a, b = _song_words(core), _song_words(candidate_core)
    similarity = _ratio(" ".join(a), " ".join(b))
    if a and b and similarity >= .90 and len(_norm(" ".join(a))) >= 3:
        return max(score, .72), "Possible match: artist name appears in uploader; title wording or account differs"
    return score, ""


def _search_queries(artist: str, title: str) -> tuple[str, str, list[str]]:
    clean = _clean_search_title(title)
    core = _core_title_for_artist(clean, artist)
    q1 = clean if _norm(artist) and _norm(artist) in _norm(clean) else f"{artist} {clean}"
    queries = [q1.strip()]
    for name in [*reversed(_version_artists(clean)), artist]:
        query = f"{name} {core}".strip()
        if query and all(_norm(query) != _norm(q) for q in queries):
            queries.append(query)
    if "ø" in artist.casefold():
        queries.append(f"{artist.casefold().replace('ø', 'o')} {core}".strip())
    # Colloquial two-word titles often interchange Wind/Grind and Windin/Grindin.
    # Expand only that shape, and only issue the extra query if earlier results
    # do not already contain a strong artist-owned match.
    words = re.findall(r"[^\W_]+", core)
    main = [word for word in words if word.casefold() not in {"n", "and", "s"}]
    if len(main) == 2 and any(word.casefold() in {"n", "and"} for word in words):
        def variant(word):
            if word.casefold().endswith("ing"):
                return word[:-1]
            if word.casefold().endswith("in"):
                return word[:-2]
            return word + "in"
        query = f"{artist} {variant(main[0])} n {variant(main[1])}"
        if all(_norm(query) != _norm(q) for q in queries):
            queries.append(query)
    return clean, core, queries[:4]


_VOLUME = re.compile(r"\bvol(?:ume)?[.:\s#-]*(\d+|[ivx]+)\b", re.I)
_EVENT = re.compile(r"\b(?:set|live|festival|mix|radio)\b", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_SPECIAL = re.compile(
    r"\b(?:vip|edit|bootleg|mix|remix|teaser|snippet|clip|preview|flip|live|set|cover|"
    r"version|mashup|extended|instrumental|radio|19\d\d|20\d\d)\b", re.I)
_PROMOTION = re.compile(
    r"\s*[\[(]\s*(?:premiere|direct download|[0-9.,]+k? followers free download)\s*[\])]\s*$", re.I)


def _volume(text):
    match = _VOLUME.search(text)
    if not match:
        return None
    number = match[1].upper()
    if number.isdecimal():
        return number.lstrip('0') or '0'
    values = [{'I': 1, 'V': 5, 'X': 10}[digit] for digit in number]
    return str(sum(-a if a < b else a for a, b in zip(values, values[1:] + [0])))


def _different_recording(title, candidate):
    if _VOLUME.search(title) and _VOLUME.search(candidate) and _volume(title) != _volume(candidate):
        return True
    if _EVENT.search(title) or _EVENT.search(candidate):
        years = set(_YEAR.findall(title))
        other = set(_YEAR.findall(candidate))
        return bool(years and other and years.isdisjoint(other))
    return False


def _identity(text):
    return _norm(text.replace("™", "")).replace("ø", "o")


def _names(text):
    return frozenset(_identity(part) for part in _split_artists(text) if len(_identity(part)) >= 2)


@lru_cache(maxsize=16384)
def _qualifiers(raw):
    # Read these before query cleanup discards tags like Extended Mix.
    text = re.sub(r"\b(?:[0-9.]+k special|special [0-9.]+k)\b", "", raw.casefold())
    tags = set(re.findall(
        r"\b(?:instrumental|acapella|a cappella|extended|radio edit|sped up|slowed|"
        r"nightcore|karaoke|demo|rework|mashup|remake|vip|spesh|special)\b", text))
    if re.search(r"[(\[]\s*live(?:\s+(?:mix|version|recording))?\s*[)\]]", text):
        tags.add("live")
    by = re.findall(r"\b(?:reimagined|edited|reworked|remixed|flipped|bootlegged) by\s+([^)\]]+)", text)
    core = _unbracketed_title(_clean_search_title(text))
    without_volume = _VOLUME.sub("", core)
    part = re.search(r"(?:^|\s)(?:part|pt\.?)?\s*(ii|iii|iv|vi|vii|viii|ix|\d{1,2})\s*$", without_volume, re.I)
    return frozenset(tags), tuple(map(_identity, by)), _volume(core), part[1].casefold() if part else ""


@lru_cache(maxsize=16384)
def _song_details(raw):
    text = _clean_search_title(raw)
    text = re.sub(r"(?i)\s+(?:\d+/\d+/\d+\s+freebie\s+)?(?:ig|instagram|ig/twitter)\s*:\s*@\S+$", "", text)
    text = re.sub(r"(?i)\bvol(?:ume)?[. ]+(\d+)", r"vol \1", text)
    parts = re.split(r"\s+[-–—]\s*|(?<=\w)-\s+", text, maxsplit=1)
    owner, song = "", text
    if len(parts) == 2:
        owner, song = reversed(parts) if _edit_signature(parts[0]) else parts
    features = frozenset(name for value in re.findall(r"(?i)\b(?:feat|ft)\.?\s+([^()\[\]]+)", text)
                         for name in _names(value))
    core = re.split(r"(?i)\b(?:feat|ft)\.?\s+", _unbracketed_title(song))[0]
    core = re.sub(r"(?i)\bu\b", "you", core)
    core = re.sub(r"(?i)\bn\b", "and", core)
    core = re.sub(r"(?i)\b(\w{3,})ing\b", r"\1in", core)
    versions = tuple(sorted(re.findall(
        r"\b(?:vip|live|radio|extended|mashup|instrumental|demo|flip|remix|edit|bootleg|"
        r"reboot|cover|rework|special|spesh|dubplate|set)\b", text.casefold())))
    return _identity(core), _names(owner), features, versions


def _special_credit(title, entry):
    from urllib.parse import unquote, urlsplit
    credit = re.search(r"(?i)[(\[]([^()\[\]]+?)\s+(?:spesh|special)[)\]]", title)
    if not credit:
        return False
    name = _identity(credit[1])
    up = _identity(entry.get("uploader") or "")
    if len(name) < 4 or up not in {name, name+"collective", name+"official", name+"music"}:
        return False
    try:
        slug = unquote(urlsplit(entry.get("webpage_url") or entry.get("url") or "").path).rstrip("/").split("/")[-1]
    except ValueError:
        return False
    bare = title.replace(credit[0], "").strip()
    other = entry.get("title") or ""
    return (any(name + tag in _identity(slug) for tag in ("spesh", "special"))
            and _qualifiers(bare) == _qualifiers(other)
            and _song_details(bare)[0] == _song_details(other)[0])


def _recording_conflict(artist, title, entry, *, review=False):
    other = entry.get("title") or ""
    if _different_recording(title, other):
        return True

    def details(text):
        prefix = re.split(r"\s+[-–—]\s+", text, maxsplit=1)
        return _qualifiers(prefix[1] if len(prefix) == 2 and _identity(prefix[0]) == _identity(artist) else text)

    local, remote = details(title), details(other)
    if local != remote:
        mashup = (remote[0] == local[0] | {"mashup"} and local[1:] == remote[1:]
                  and title.lower().count(" x ") >= 2 and _norm(title) == _norm(_unbracketed_title(other)))
        if not mashup and not (review and _special_credit(title, entry)):
            return True
    uploader = entry.get("uploader") or ""
    up = _identity(uploader)
    names = _names(artist) | {_identity(artist)}
    verified = up in names or bool(names.intersection(_tagged_names(uploader)))
    edit = r"\b(?:flip|remix|bootleg|edit)\b"
    if re.search(edit, other, re.I) and not re.search(edit, title, re.I):
        editors = [{_identity(n) for n in ns} for ns, _ in _edit_signature(other)]
        if not any(up in group and group <= names for group in editors):
            return True
    if not verified and not _edit_signature(title):
        if _norm(title) == _norm(other):
            if (_YEAR.search(title) and _EVENT.search(title) and uploader
                    and not any(_identity(n) in names for n in entry.get("artists") or ())):
                return True
            if any(uploader.casefold().startswith(n.casefold()+" ") for n in (artist, *_split_artists(artist))):
                return True
        song = _norm(_core_title_for_artist(_clean_search_title(title), artist))
        if len(song) <= 5 and (len(song) < 4 or song != _norm(_core_title(_clean_search_title(other)))):
            return True
    return False


def _liked_evidence(artist, title, entry):
    """Secondary review evidence only. A similar song never authorizes a write."""
    other = entry["title"]
    song, original, features, versions = _song_details(title)
    match, owner, guests, tags = _song_details(other)
    if len(song) < 4 or not match or re.findall(r"\d+", song) != re.findall(r"\d+", match):
        return ""
    credits = _names(artist)
    up = _identity(entry["uploader"])
    ours, theirs = _edit_signature(title), _edit_signature(other)
    editors = {_identity(n) for ns, kind in ours for n in ns}
    if original and owner and original.isdisjoint(owner):
        return ""
    if features and guests and features.isdisjoint(guests) and credits | features != owner | guests:
        return ""
    if versions != tags or ours != theirs:
        if song == match and _special_credit(title, entry):
            return "Special credited by uploader and track link"
        family = {"flip", "remix", "edit", "bootleg", "version"}
        if (song == match and not versions and not ours and len(theirs) == 1
                and theirs[0][1] in family and {_identity(n) for n in theirs[0][0]} == credits
                and up in credits and len(up) >= 3):
            # Some exports put only the editor names in the final brackets.
            labels = re.findall(r"[(\[]([^()\[\]]+)[)\]]", _clean_search_title(title))
            if (not labels or (len(labels) == 1 and _names(labels[0]) == credits)
                    or _identity(title) == _identity(_clean_search_title(other))):
                return "Uploader and edit credits match the local artists"
        # Do not infer two changes at once (new features or reversed credits
        # alongside different edit wording).
        if features != guests or (owner and _edit_signature(re.split(r"\s+[-–—]\s+", other)[0])):
            return ""
        if (song != match or len(up) < 3 or _identity(artist) != up or len(theirs) != 1
                or tuple(map(_identity, theirs[0][0])) != (up,) or theirs[0][1] not in family):
            return ""
        if len(ours) == 1 and tuple(map(_identity, ours[0][0])) == (up,) and ours[0][1] in family:
            return "Same song and editor with different edit wording"
        if not ours and re.search(r"(?i)[(\[]\s*" + theirs[0][1] + r"\s*[)\]]", title):
            return "Uploader matches the named editor"
        return ""
    if song == match:
        if up in credits | editors:
            return "Same song and credited uploader"
        if ours and up in original and editors & credits:
            return "Original artist posted the named edit"
        if features and credits | features == owner | guests and up in owner:
            return "Lead and featured credits reordered"
        if up in features and credits and credits <= guests:
            return "Featured artist posted the track"
        if owner == credits and credits and len(song) >= 7 and not ours and not re.search(r"(?i)\bby\s+", other):
            return "Complete artist prefix on label upload"
    elif up in (editors or credits) and min(len(song), len(match)) >= 7 and _ratio(song, match) >= .91:
        return "Near title, same uploader and version"
    return ""


def _credit_key(artist):
    return tuple(sorted(_norm(name) for name in _split_artists(artist)))


@lru_cache(maxsize=8192)
def _credited_song(title):
    """Only a full artist prefix and a plain song title can rescue a weak Like."""
    if _SPECIAL.search(title):
        return None
    clean = _clean_search_title(_PROMOTION.sub('', title))
    pair = re.split(r"\s+-\s*|(?<=\w)-\s+", clean, maxsplit=1)
    if len(pair) != 2 or _edit_signature(clean):
        return None
    return _credit_key(pair[0]), _norm(pair[1])


def _plain_song(artist, title, clean):
    core = _norm(clean)
    if len(core) < 4 or _SPECIAL.search(title) or _edit_signature(clean):
        return None
    credits = _credit_key(artist)
    return (credits, core) if credits else None


def _match_score(clean: str, core: str, artist: str, cand_title: str, uploader: str,
                 credited_artists: list[str] | None = None, *, allow_excerpt: bool = False) -> float:
    """Confidence that a search result IS our track — accuracy-first (wrong art is worse
    than none). Two ways to earn it:
      1. Uploader IS the artist's own account AND the core song name is in the candidate
         → trust it even at a low full ratio (our title carried an 'ARTIST -' prefix the
         upload lacks). This is the 'CORROSION [6K FREEBIE] by Sakuro' case.
      2. Otherwise a strong full (cleaned-both) title match, but ONLY if the artist is
         accounted for (uploader ~ artist, or the artist name is genuinely in the title).
         The accountability gate stops a different artist's same-named track ('Gas Leak')
         from being grabbed. A low-ratio megamix that merely lists the artist in a
         tracklist is rejected by the ratio floor, not accepted."""
    if excluded_source(uploader):
        return 0.0
    excerpt = r"\b(?:clip|snippet|preview|teaser)\b"
    if not allow_excerpt and re.search(excerpt, cand_title, re.I) and not re.search(excerpt, clean, re.I):
        return 0.0  # an excerpt is not a complete recording
    if allow_excerpt:
        cand_title = re.sub(r"[\[(]\s*(?:clip|snippet|preview|teaser)\s*[\])]", "", cand_title, flags=re.I)
    cand = _clean_search_title(cand_title)
    ours, theirs = _edit_signature(clean), _edit_signature(cand)
    version_owner = max((_ratio(name, uploader) for name in _version_artists(clean)), default=0.0)
    if ((ours != theirs and not (len(ours) == 1 and not theirs and version_owner >= _UPLOADER_SAME))
            or bool(re.search(r"\bvip\b", clean, re.I))
            != bool(re.search(r"\bvip\b", cand, re.I))):
        return 0.0
    t = _ratio(clean, cand)
    u = max([_ratio(artist, uploader), version_owner,
             *(_ratio(name, uploader) for name in _split_artists(artist))])
    nc = _norm(core)
    other_core = _core_title_for_artist(cand, artist)
    # Label uploads often have only the song name in the title. SoundCloud's
    # structured artist credit supplies accountability; arbitrary descriptions
    # and tracklists never do. Require the complete song core, not containment.
    expected = {_norm(p) for p in _split_artists(artist)}
    credited = {_norm(p) for name in (credited_artists or []) for p in _split_artists(name)}
    if expected and expected <= credited and len(nc) >= 4 and nc == _norm(other_core):
        return max(t, 0.95)
    if u >= _UPLOADER_SAME and ours and theirs:
        credit_score = _credited_title_score(clean, cand, artist)
        if credit_score >= 0.95:
            return max(t, 0.9)
        if not credit_score:
            return 0.0
    if u >= _UPLOADER_SAME and len(nc) >= 3 and nc == _norm(other_core):
        return max(t, 0.9)
    # A perfect title ratio alone must not turn a partial uploader name
    # into a perfect recording match. Stronger credits were checked above.
    if _bare_title_match(clean, artist, cand):
        return 0.0
    na = _norm(artist)
    accountable = u >= 0.6 or (len(na) >= 3 and na in _norm(cand_title))
    return t if accountable else 0.0


def _best_thumb(info: dict) -> str | None:
    thumbs = info.get("thumbnails") or []
    if thumbs:
        best = max(thumbs, key=lambda t: (t.get("width") or t.get("preference") or 0))
        if best.get("url"):
            return str(best["url"])
    t = info.get("thumbnail")
    return str(t).replace("-large", "-t500x500") if t else None


def _web_url(url: str) -> bool:
    """Only absolute HTTP(S) links belong in the online artwork path."""
    if not isinstance(url, str) or not url or any(c in url for c in "\r\n\t"):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.scheme in ("http", "https") and bool(parsed.hostname)
                and parsed.username is None and parsed.port != 0
                and not any(c.isspace() for c in parsed.netloc))
    except ValueError:
        return False


class _ArtworkRedirect(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # urllib otherwise buffers the entire redirect body before the next
        # request. Discard it even if parsing Location fails. Keep urllib's
        # relative URL resolution, method handling and redirect loop checks.
        fp.close()
        req.timeout = request_timeout(req.timeout)
        with io.BytesIO() as empty:
            try:
                return super().http_error_302(req, empty, code, msg, headers)
            except ValueError as exc:
                raise OSError("Invalid artwork redirect") from exc

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _web_url(newurl):
            raise urllib.error.HTTPError(req.full_url, code, "Invalid artwork redirect", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_artwork(url: str, timeout: int):
    request = urllib.request.Request(url, headers=_HEADERS)
    opener = urllib.request.build_opener(_ArtworkRedirect)
    try:
        return opener.open(request, timeout=request_timeout(timeout))
    except urllib.error.HTTPError as exc:
        # An error raised before the caller enters its with block owns a body too.
        exc.close()
        raise


def _download(url: str) -> tuple[bytes, str] | None:
    if not _web_url(url):
        return None
    with _open_artwork(url, 20) as r:
        data = read_response(r,_MAX_IMG + 1,timeout=20)
        if len(data) > _MAX_IMG:
            return None
        mime = r.headers.get_content_type() or "image/jpeg"
    return data, mime


def _page_og_image(url: str) -> str | None:
    """The <meta og:image> of a public SoundCloud page. For an artist page this
    is the profile picture (avatar); for a track page it's the cover art. Plain
    HTML — avoids yt-dlp's deeper API calls, which SoundCloud often 403s."""
    if not _web_url(url) or _excluded({"url": url}):
        return None
    try:
        with _open_artwork(url, 15) as r:
            if _excluded({"url": getattr(r, "geturl", lambda: url)()}):
                return None
            html = read_response(r,400_000,timeout=15).decode("utf-8", "replace")
    except OSError as exc:
        LOG.warning("art: page fetch failed (%s)", type(exc).__name__)
        return None
    m = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    if not m:
        LOG.warning("art: page has no og:image")
    return m.group(1) if m else None


@bounded_operation
def _extract(url, *, flat=False) -> dict:
    import yt_dlp
    from yt_dlp.networking.common import Request

    class ScopedYoutubeDL(yt_dlp.YoutubeDL):
        def urlopen(self, request):
            checkpoint()
            if isinstance(request,str):
                request = Request(request)
            if isinstance(request,Request):
                request = request.copy()
                original_timeout = request.extensions.get('timeout')
                request.extensions['timeout'] = min(request_timeout(15),original_timeout) if isinstance(original_timeout,(int,float)) else request_timeout(15)
            result = super().urlopen(request)
            try:
                checkpoint()
            except BaseException:
                result.close()
                raise
            return ScopedResponse(result)

    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "socket_timeout": request_timeout(15), "retries": 1, "extractor_retries": 1}
    if flat:
        opts['extract_flat'] = True
    with ScopedYoutubeDL(opts) as ydl:
        result = ydl.extract_info(url,download=False) or {}
    checkpoint()
    return cast(dict,result)


def _flat_search(query: str, n: int = 5) -> list[dict]:
    info = _extract(f"scsearch{n}:{query}",flat=True)
    return [entry for entry in (info.get("entries") or []) if not _excluded(entry)]


def _full(url: str) -> dict:
    return _extract(url)


@bounded_operation
def fetch_by_search(artist: str, title: str, min_conf: float = MIN_CONFIDENCE,
                    *, identity_artist: str | None = None) -> ArtResult | None:
    """Search SoundCloud for the track; return its cover only on a CONFIDENT, artist-
    accountable match (see _match_score). Artwork comes straight from the flat search
    result (no deep extract, which SoundCloud 403s). Runs up to two queries — the full
    cleaned title, and 'artist + core song' — because an artist's own upload often omits
    the 'ARTIST -' prefix / bracket tags, so the plainer query surfaces it.

    Contributor retries keep the full identity_artist for accountability while
    using the contributor to orient a reversed working title's song core.
    """
    clean = _clean_search_title(title)
    core = _core_title_for_artist(clean, artist)
    # Individual contributors can broaden the queries, but an unrelated label
    # still needs credits for the complete requested recording.
    match_artist = artist if identity_artist is None else identity_artist
    na = _norm(artist)
    q1 = clean if (na and na in _norm(clean)) else " ".join(x for x in (artist, clean) if x)
    queries = [q1.strip()]
    if "ø" in artist.casefold():
        queries.append(f"{artist.casefold().replace('ø', 'o')} {core}".strip())
    q2 = " ".join(x for x in (artist, core) if x).strip()
    if q2 and _norm(q2) != _norm(q1):
        queries.append(q2)

    seen, cands = set(), []
    for q in queries:
        if not q:
            continue
        for e in _flat_search(q, 8):
            if _excluded(e) or _recording_conflict(match_artist, title, e):
                continue
            key = e.get("url") or e.get("webpage_url") or e.get("title")
            if key and key not in seen:
                seen.add(key); cands.append(e)

    best, conf, rank = None, 0.0, (0, 0.0)
    ambiguous = False
    for e in cands:
        s = _match_score(clean, core, match_artist, e.get("title") or "", e.get("uploader") or "",
                         e.get("artists"))
        candidate_rank = (_publisher_rank(match_artist, clean, e.get("uploader") or "", s), s)
        if candidate_rank > rank:
            conf, best, rank = s, e, candidate_rank
            ambiguous = False
        elif best is not None and candidate_rank == rank:
            # Repeated source URLs were already deduplicated across queries.
            # Equal evidence for distinct uploads cannot choose by input order.
            ambiguous = True
    if not best or conf < min_conf or ambiguous:
        return None  # fall through to the artist avatar — never grab wrong art
    thumb = _best_thumb(best)
    if not thumb:
        return None
    got = _download(thumb)
    if not got:
        return None
    return ArtResult(data=got[0], mime=got[1], confidence=round(min(conf, 1.0), 2),
                     source_url=best.get("webpage_url") or best.get("url") or "",
                     matched_title=best.get("title") or "")


@bounded_operation
def fetch_artist_avatar(artist: str, min_conf: float = _UPLOADER_MATCH) -> ArtResult | None:
    """Fallback when the exact track cover isn't found: the artist's SoundCloud
    profile picture. Finds the artist's page via a track search (whose flat result
    carries a reliable uploader + uploader_url), then reads the page's og:image
    (the avatar). Powered by curated artist names — returns None if no confident
    artist match. Uses the HTML page, not yt-dlp's user API (which SoundCloud 403s)."""
    a = (artist or "").strip()
    if not a:
        return None
    for e in _flat_search(a, 6):
        if _excluded(e):
            continue
        up = e.get("uploader") or ""
        uurl = e.get("uploader_url")
        if not uurl:
            continue
        confidence = _ratio(a, up)
        # A decorated display name alone cannot qualify a new profile.
        # Require the exact undecorated artist as the actual account handle.
        key = _norm(a)
        if (len(key) >= 4 and key == _norm(account_name(uurl))
                and key in _tagged_names(up)):
            confidence = max(confidence, _UPLOADER_SAME)
        if confidence < min_conf:
            continue
        img = _page_og_image(uurl)
        if not img or "avatar" not in img:  # a track's og:image is cover art, skip
            continue
        got = _download(img)
        if got:
            return ArtResult(data=got[0], mime=got[1], confidence=confidence,
                             source_url=uurl, matched_title=f"{up} (avatar)")
    return None


@bounded_operation
def fetch_profile_art(artist: str) -> ArtResult | None:
    """Strict artist-profile fallback for excluded sources, never another track."""
    from soundbox.metadata import UNKNOWN_ARTIST
    if not _norm(artist) or _norm(artist) == _norm(UNKNOWN_ARTIST):
        return None
    for name in dict.fromkeys([artist, *_split_artists(artist)]):
        result = fetch_artist_avatar(name, min_conf=_UPLOADER_SAME)
        if result:
            return result
    return None


@bounded_operation
def fetch_best(artist: str, title: str) -> ArtResult | None:
    """Prefer a unique artist or fully credited Like, then check SoundCloud:
      1. confident track cover for the artist,
      2. for a collab, a confident cover under EACH individual artist (one of them
         posted it — the combined 'A x B' string often matches nothing),
      3. the artist's avatar as a floor (covers exclusives not on SoundCloud), trying
         each individual artist if the combined one doesn't resolve.
    Never returns a low-confidence cover — a wrong cover is worse than an avatar."""
    # A title without a real artist is not accountable enough for unattended
    # discovery.  In particular, searching for the literal placeholder used to
    # select unrelated same-title uploads and even random "Unknown Artist"
    # profile avatars.  The manual picker/file/URL paths remain available.
    from soundbox.metadata import UNKNOWN_ARTIST
    if not _norm(artist) or _norm(artist) == _norm(UNKNOWN_ARTIST):
        return None
    liked = _liked_candidates(artist, title)
    clear_liked = bool(liked and liked[0]["score"] >= MIN_CONFIDENCE and
        (len(liked) == 1 or
         liked[0].get("publisher_rank", int(bool(liked[0].get("artist_upload")))) >
         liked[1].get("publisher_rank", int(bool(liked[1].get("artist_upload")))) or
         liked[0]["score"] - liked[1]["score"] >= .04))
    # A title copied by a repost account is weaker than the artist's own upload.
    # For credited edits, look for the actual editor before using another account.
    def liked_cover() -> ArtResult | None:
        best = liked[0]
        result = fetch_thumb(best["thumb"], best["url"], best["title"])
        if result:
            result.confidence = round(best["score"], 2)
        return result

    prefer_liked = clear_liked and (liked[0].get("artist_upload") or
                                     liked[0].get("full_credit") and not _edit_signature(title))
    if prefer_liked:
        result = liked_cover()
        if result:
            return result

    def search(name: str) -> ArtResult | None:
        try:
            if name == artist:
                return fetch_by_search(name, title)
            return fetch_by_search(name, title, identity_artist=artist)
        except Exception:
            if clear_liked and not prefer_liked:
                return None  # cached accountable likes survive online-search failure
            raise

    r = search(artist)
    if r:
        return r
    parts = _split_artists(artist)
    for p in parts:
        if p != artist:
            r = search(p)
            if r:
                return r
    if clear_liked and not prefer_liked:
        result = liked_cover()
        if result:
            return result
    r = fetch_artist_avatar(artist)
    if r:
        return r
    for p in parts:
        if p != artist:
            r = fetch_artist_avatar(p)
            if r:
                return r
    return None


@bounded_operation
def search_candidates(artist: str, title: str, n: int = 12) -> list[dict]:
    """Ranked SoundCloud results for the MANUAL picker — a human judges, so no
    confidence gate (the auto-matcher's floor is exactly what makes vague-title
    exclusives unhittable; here the user clicks the right one). Best-guess first.
    Each: {title, uploader, thumb (t500), url, score}."""
    lookup = prepare_liked_review(lambda: False)
    liked = lookup(artist, title) if lookup else []
    return _search_with_likes(artist, title, n, liked)


@bounded_operation
def picker_candidates(artist, title, show_batch, cancelled):
    lookup = prepare_liked_review(cancelled)
    liked = lookup(artist, title) if lookup else []
    if liked:
        show_batch(liked)
    if not cancelled():
        _search_with_likes(artist, title, 12, liked, show_batch, cancelled)


def _search_with_likes(artist, title, n, liked, show_batch=None, cancelled=lambda: False) -> list[dict]:
    clean, core, queries = _search_queries(artist, title)

    seen = {candidate["url"] for candidate in liked}
    out = list(liked)
    for q in queries:
        if cancelled():
            break
        start = len(out)
        if not q:
            continue
        try:
            candidates = _flat_search(q, n)
        except Exception:
            if liked:
                break  # cached liked candidates remain useful when online search fails
            raise
        for e in candidates:
            if _excluded(e) or _recording_conflict(artist, title, e, review=True):
                continue
            key = e.get("url") or e.get("webpage_url") or e.get("title")
            if not key or key in seen:
                continue
            seen.add(key)
            thumb = _best_thumb(e)
            if not thumb:
                continue
            score, reason = _review_score(clean, core, artist, e)
            if score == 0:
                continue
            rank = _review_publisher_rank(artist, clean, e, score)
            out.append({
                "title": e.get("title") or "",
                "uploader": e.get("uploader") or "",
                "thumb": thumb,
                "url": e.get("webpage_url") or e.get("url") or "",
                "score": score,
                "full_credit": bool(_credit_key(artist) and set(_credit_key(artist)) <=
                                    {_norm(p) for name in e.get("artists") or () for p in _split_artists(name)}),
                "possible": bool(reason),
                "reason": reason,
                "artist_upload": rank > 0, "version_upload": rank == 2, "publisher_rank": rank,
                "excerpt": bool(re.search(r"\b(?:clip|snippet|preview|teaser)\b", e.get("title") or "", re.I)),
            })
        if show_batch and len(out) > start:
            show_batch(sorted(out[start:], key=lambda c: (c["publisher_rank"], c["score"]), reverse=True))
        if any(c.get("publisher_rank", 0) > 0 and c["score"] >= .9 for c in out):
            break
    out.sort(key=lambda c: (c.get("publisher_rank", 0), bool(c.get("liked")), c["score"]), reverse=True)
    return out[:n]


def review_alternative(artist, title, current_url, candidate):
    """Compare two sources for this recording without changing uploader eligibility."""
    if _recording_conflict(artist, title, candidate, review=True):
        return False
    from .connection import liked_source, liked_upload
    if not candidate.get("liked") and liked_source(current_url):
        return False
    if candidate.get("liked") and (signature := _edit_signature(title)):
        current = liked_upload(current_url)
        if not current and _song_details(title)[1]:
            # A liked label upload can be worth comparing with a public
            # source when it explicitly names the original and the editor.
            remote = _clean_search_title(candidate.get("title", ""))
            if (_edit_signature(remote) == signature and _identity(remote) == _identity(_clean_search_title(title))
                    and _identity(artist) in {_identity(n) for n in _version_artists(title)}):
                return True
        if current and _edit_signature(current["title"]) == signature:
            participants = _names(artist) | _song_details(title)[1] | _names(" & ".join(_version_artists(title)))
            if (_identity(current["uploader"]) in participants
                    and _identity(candidate.get("uploader") or "") not in participants
                    and participants.isdisjoint(_tagged_names(candidate.get("uploader") or ""))):
                return False
    # Old saved searches can carry perfect title scores for unrelated uploaders.
    credits = {_norm(name) for name in (*_split_artists(artist), *_version_artists(title))}
    credits.discard("")
    if (not candidate.get("artist_upload") and not candidate.get("full_credit")
            and credits.isdisjoint(_tagged_names(candidate.get("uploader") or ""))
            and _bare_title_match(_clean_search_title(title), artist,
                                  _clean_search_title(candidate.get("title", "")))):
        return False
    if profile_source(current_url):
        return True  # A release can improve on a fallback artist picture.
    if not _credit_handle(current_url, credits):
        return True
    return bool(candidate.get("artist_upload") or candidate.get("version_upload")
                or _credit_handle(candidate.get("url", ""), credits)
                or not credits.isdisjoint(_tagged_names(candidate.get("uploader") or ""))
                or (candidate.get("liked") and candidate.get("full_credit")))


def prepare_liked_review(cancelled):
    """Index one connected Likes snapshot for a fast pass over existing covers."""
    from collections import defaultdict
    from .connection import liked_entries
    entries = liked_entries()
    if not entries:
        return None
    songs = defaultdict(list)
    titles = defaultdict(list)
    publishers = defaultdict(list)
    for entry in entries:
        if cancelled():
            return None
        raw = entry['title']
        titles[_song_details(raw)[0]].append(entry)
        publishers[_identity(entry["uploader"])].append(entry)
        clean = _clean_search_title(raw)
        keys = {_norm(clean), _norm(_core_title(clean))}
        if edit := _editor_song(clean):
            keys.add(edit[0])
        if credited := _credited_song(raw):
            keys.add(credited[1])
        for key in keys:
            if key:
                songs[key].append(entry)

    def find(artist, title):
        from soundbox.metadata import UNKNOWN_ARTIST
        if not _norm(artist) or _norm(artist) == _norm(UNKNOWN_ARTIST):
            return []
        clean = _clean_search_title(title)
        keys = dict.fromkeys((_norm(clean), _norm(_core_title_for_artist(clean, artist))))
        if edit := _editor_song(clean):
            keys[edit[0]] = None
        pool = {entry['webpage_url']: entry for key in keys for entry in songs.get(key, ())}
        results = [row for row in _liked_candidates(artist, title, allow_excerpt=True, entries=pool.values())
                   if row['score'] >= MIN_CONFIDENCE or row['possible']]
        if results or cancelled():
            return results[:12]
        song = _song_details(title)[0]
        if len(song) < 4:
            return []
        options = {e["webpage_url"]: e for e in titles.get(song, ())}
        for name in sorted(_names(artist) | {_identity(n) for n in _version_artists(title)}):
            options.update((e["webpage_url"], e) for e in publishers.get(name, ()))
        return _liked_candidates(artist, title, allow_excerpt=True, entries=options.values(),
                                 secondary=True)[:12]

    return find


def _liked_candidates(artist: str, title: str, *, allow_excerpt: bool = False, entries=None, secondary=False) -> list[dict]:
    from .connection import liked_entries
    clean = _clean_search_title(title)
    artists = list(dict.fromkeys([artist, *_split_artists(artist)]))
    cores = [(name, _core_title_for_artist(clean, name)) for name in artists]
    out = []
    plain = _plain_song(artist, title, clean)
    rescues = []
    if entries is None:
        entries = liked_entries()
    for entry in entries:
        if _excluded(entry) or _different_recording(title, entry["title"]):
            continue
        reason = ""
        if secondary:
            reason = _liked_evidence(artist, title, entry)
            if not reason:
                continue
            score = .76 if _song_details(title)[0] == _song_details(entry["title"])[0] else .70
        elif allow_excerpt:
            score, reason = max((_review_score(clean, core, name, entry, whole_artist=name == artist)
                                 for name, core in cores),
                                default=(0.0, ""), key=lambda row: row[0])
        else:
            # A like is useful evidence, but cannot remove requested
            # collaborators from an unrelated label's structured credits.
            score = max((_match_score(clean, core, artist, entry.get("title") or "",
                                      entry.get("uploader") or "", entry.get("artists"))
                         for _name, core in cores), default=0.0)
        thumb = _best_thumb(entry)
        if not thumb:
            continue
        fallback = not secondary and score < MIN_CONFIDENCE and plain is not None and _credited_song(entry["title"]) == plain
        if score < .60 and not fallback:
            continue
        if _recording_conflict(artist, title, entry, review=allow_excerpt):
            continue
        credits = {_norm(part) for name in entry.get("artists") or () for part in _split_artists(name)}
        rank = (_review_publisher_rank(artist, clean, entry, score) if allow_excerpt else
                _publisher_rank(artist, clean, entry["uploader"], score))
        if (allow_excerpt and rank == 0 and _edit_signature(title)
                and _edit_signature(title) == _edit_signature(entry["title"])
                and _identity(entry["uploader"]) in _song_details(title)[1]):
            rank = 1
        if secondary and _identity(entry["uploader"]) == _identity(artist):
            rank = 2 if _edit_signature(entry["title"]) else 1
        candidate = {
            "title": entry["title"], "uploader": entry["uploader"],
            "thumb": thumb, "url": entry["webpage_url"], "score": score, "liked": True,
            "full_credit": bool(credits and set(_credit_key(artist)) == credits),
            "possible": bool(reason), "reason": reason,
            "excerpt": bool(re.search(r"\b(?:clip|snippet|preview|teaser)\b", entry["title"], re.I)),
            "artist_upload": rank > 0, "version_upload": rank == 2, "publisher_rank": rank,
        }
        if fallback:
            rescues.append(candidate)
        if score >= .60:
            out.append(candidate)
    if len(rescues) == 1 and not any(c["score"] >= MIN_CONFIDENCE for c in out):
        exact = rescues[0]
        if exact["score"] < .60:
            out.append(exact)
        rank = _publisher_rank(artist, clean, exact["uploader"], .95)
        exact.update(score=.95, full_credit=True, possible=False, publisher_rank=rank,
                     artist_upload=rank > 0, version_upload=rank == 2,
                     reason="Matching title and complete artist credits")
    out.sort(key=lambda c: (c["publisher_rank"], c["score"]), reverse=True)
    return out


@bounded_operation
def suggest_artist(title: str, min_ratio: float = 0.62,
                   min_hits: int = 2) -> tuple[str, float] | None:
    """Uploader-consensus artist suggestion for an Unknown-Artist track: search
    the cleaned title; if the top results AGREE on one uploader with a strong
    title match, that uploader is very likely the artist. NEVER auto-applied —
    the human accepts each one (accuracy-first). Returns (name, confidence)."""
    clean = _clean_search_title(title)
    if len(_norm(clean)) < 4:
        return None  # too vague to trust any consensus
    by_up: dict[str, dict] = {}
    for e in _flat_search(clean, 6):
        if _excluded(e):
            continue
        up = (e.get("uploader") or "").strip()
        if not up:
            continue
        r = _ratio(clean, _clean_search_title(e.get("title") or ""))
        if r < min_ratio:
            continue
        d = by_up.setdefault(up.casefold(), {"n": 0, "best": 0.0, "name": up})
        d["n"] += 1
        d["best"] = max(d["best"], r)
    if not by_up:
        return None
    ranked = sorted(by_up.values(), key=lambda d: (d["n"], d["best"]), reverse=True)
    best = ranked[0]
    # Consensus = repeat hits AND no rival with the same count (a tie means the
    # scene disagrees — stay silent rather than guess).
    if best["n"] >= min_hits and (len(ranked) == 1 or ranked[1]["n"] < best["n"]):
        return best["name"], round(best["best"], 2)
    # DOMINANT single match: one near-perfect hit with no real competition is
    # stronger than two mediocre agreements ("Dimension Expander" → GRiZ @ 1.0
    # vs a 0.27 mix). Rival edits of the same song (many uploaders ~0.7) never
    # pass the dominance margin — those stay silent, correctly.
    top = max(by_up.values(), key=lambda d: d["best"])
    rivals = [d["best"] for d in by_up.values() if d is not top]
    if top["best"] >= 0.88 and (not rivals or max(rivals) <= top["best"] - 0.15):
        return top["name"], round(top["best"], 2)
    return None


@bounded_operation
def fetch_thumb(thumb_url: str, source_url: str = "", matched_title: str = "") -> ArtResult | None:
    """Download a specific thumbnail (a picker selection) as an ArtResult."""
    if _excluded({"url": source_url or thumb_url}):
        return None
    got = _download(thumb_url)
    if not got:
        return None
    return ArtResult(data=got[0], mime=got[1], confidence=1.0,
                     source_url=source_url or thumb_url, matched_title=matched_title)


@bounded_operation
def fetch_by_url(url: str) -> ArtResult | None:
    """Grab art from a pasted SoundCloud URL. A TRACK page's og:image is its
    cover; an ARTIST PROFILE page's og:image is the avatar — so pasting a
    profile URL deliberately assigns the artist's face (the clean escape hatch
    when an uploader's exclusive carries junk cover art). Falls back to the
    full yt-dlp extract if the page image is missing or unavailable."""
    if not _web_url(url) or _excluded({"url": url}):
        return None
    img = _page_og_image(url)
    if img:
        try:
            got = _download(img)
        except OSError as exc:
            LOG.warning("art: page image download failed (%s)", type(exc).__name__)
        else:
            if got:
                return ArtResult(data=got[0], mime=got[1], confidence=1.0,
                                 source_url=url, matched_title="")
            LOG.warning("art: page image unavailable")
    LOG.info("art: falling back to full extract")
    return _fetch_from_entry(url, 1.0)


def _fetch_from_entry(url: str | None, conf: float) -> ArtResult | None:
    if not url or not _web_url(url) or _excluded({"url": url}):
        return None
    info = _full(url)
    if _excluded(info) or _excluded({"url": url}):
        return None
    thumb = _best_thumb(info)
    if not thumb:
        return None
    got = _download(thumb)
    if not got:
        return None
    data, mime = got
    return ArtResult(data=data, mime=mime, confidence=conf,
                     source_url=info.get("webpage_url") or url,
                     matched_title=info.get("title") or "")


@bounded_operation
def preview_image(candidate: dict) -> bytes | None:
    """Small preview bytes; provider-specific CDN sizing stays outside core."""
    if _excluded(candidate):
        return None
    got = _download(candidate["thumb"].replace("t500x500", "t200x200"))
    return got[0] if got and len(got[0]) <= 512 * 1024 else None
