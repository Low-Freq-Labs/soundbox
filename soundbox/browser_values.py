"""Qt-free browser matching and display-order values."""
import re

_SEARCH_FIELDS = ("title", "artist", "genre", "key", "bpm", "format")
_ART_RANK = {"cover": 0, "avatar": 1, "default": 2, "miss": 3, "blocked": 4, "": 5}
_CAMELOT = re.compile(r"^\s*(\d{1,2})\s*([ABab])\s*$")
_DURATION = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")

def row_matches(r: dict, terms: list[str]) -> bool:
    """True when every search term hits some searchable field of the row.
    Shared by the table filter and the Artists-tree filter so both browsers
    search identically."""
    hay = _haystack(r)
    if len(terms) == 1:
        return terms[0] in hay
    return all(t in hay for t in terms)


def _haystack(r: dict) -> str:
    """One lowercase blob of a row's searchable fields, cached on the row so a
    fast typist doesn't rebuild it per keystroke (rebuilt whenever rows are set).
    BPM is also stored bare ('140' as well as '140.00') so a plain-number search
    hits."""
    hay = r.get("_hay")
    if hay is None:
        parts = [str(r.get(f) or "") for f in _SEARCH_FIELDS]
        bpm = str(r.get("bpm") or "")
        if "." in bpm:
            parts.append(bpm.split(".", 1)[0])  # "140.00" also searchable as "140"
        hay = " ".join(parts).lower()
        r["_hay"] = hay
    return hay


def _sort_value(key: str, row: dict):
    """Type-aware sort key: numbers as numbers, M:SS/H:MM:SS as seconds,
    Camelot keys on the wheel (2A < 10A), art by usefulness; empties group."""
    v = row.get(key) or ""
    if key == "art":
        return (0, _ART_RANK.get(v, 4))
    s = str(v).strip()
    if not s:
        return (1, 0)  # empties group at the end of ascending
    if key in ("bpm", "bitrate"):
        try:
            return (0, float(s))
        except ValueError:
            return (1, 0)
    if key == "time":
        m = _DURATION.match(s)
        if m:
            hours = int(m.group(1) or 0)
            return (0, hours * 3600 + int(m.group(2)) * 60 + int(m.group(3)))
        return (1, 0)
    if key == "key":
        m = _CAMELOT.match(s)
        if m:
            return (0, (int(m.group(1)), m.group(2).upper()))
        return (0, (99, s.lower()))  # non-Camelot keys after the wheel
    return (0, s.lower())

