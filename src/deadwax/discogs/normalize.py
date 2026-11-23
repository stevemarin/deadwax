"""Normalization of identifiers so photo-extracted text can be matched against Discogs.

Discogs data is hand-entered, so the same catalog number shows up as "SHVL 804",
"SHVL-804" and "shvl804". These functions produce lookup keys; the original
strings are always kept alongside them.
"""

from __future__ import annotations

import calendar
import re
import unicodedata

_NON_ALNUM = re.compile(r"[^0-9A-Z]+")
_NON_DIGIT = re.compile(r"[^0-9]+")
_WS = re.compile(r"\s+")
_YEAR = re.compile(r"^(\d{4})")

# Catalog numbers Discogs uses to mean "there isn't one".
_EMPTY_CATNOS = {"", "NONE", "NA", "N/A", "UNKNOWN"}


def fold(text: str) -> str:
    """Uppercase and strip accents: 'Öster' -> 'OSTER'."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).upper()


def catno_key(catno: str | None) -> str | None:
    """'SHVL-804' / 'shvl 804' -> 'SHVL804'. None for empty / 'none'."""
    if catno is None:
        return None
    folded = fold(catno).strip()
    if folded in _EMPTY_CATNOS:
        return None
    key = _NON_ALNUM.sub("", folded)
    return key or None


def barcode_key(value: str | None) -> str | None:
    """Digits only, leading zeros dropped so UPC-A (12) and EAN-13 ('0' + UPC) agree.

    '0 7464-35453-1 2' -> '7464354531 2' digits -> '74643545312'.
    Returns None if there are too few digits to be a real barcode.
    """
    if value is None:
        return None
    digits = _NON_DIGIT.sub("", value).lstrip("0")
    return digits if len(digits) >= 6 else None


def runout_key(value: str | None) -> str | None:
    """Compact form for exact-ish lookup: uppercase alphanumerics only.

    Fuzzy / token-level runout comparison happens at match time against a small
    candidate set; see runout_tokens().
    """
    if value is None:
        return None
    key = _NON_ALNUM.sub("", fold(value))
    return key or None


def runout_tokens(value: str) -> list[str]:
    """Split a runout string into comparable tokens: 'YEX 749-1 △ STERLING' ->
    ['YEX', '749', '1', '△', 'STERLING']. Symbols are kept as their own tokens
    because they're often the distinguishing feature (EMI triangle, plant marks)."""
    folded = fold(value)
    return re.findall(r"[0-9A-Z]+|[^\s0-9A-Z\-/.,_]", folded)


# Characters that etched / stamped runouts (and people reading them) confuse. Only for
# fuzzy comparison: stored keys stay exact.
_CONFUSABLE = str.maketrans(
    {"O": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"}
)
# Short tokens are codes (lacquer suffix, side letter, plant mark), where S/5, B/8, Z/2 and
# G/6 are different marks, not misreadings: Santa Maria 'S' vs Southern Plastics '5',
# '1B' vs '18'. Only O/0 and I/L/1 are common misreadings there (T1/TI, AI for AL):
# measured on the dump, docs/research-runouts-2026-11-21.md.
_CONFUSABLE_SHORT = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1"})


def runout_fuzzy(token: str, *, short_codes: bool = True) -> str:
    """A runout token (from runout_tokens) with look-alike characters folded together:
    'Y3X 749' readings like 'YEX 7A9' still differ, but 'O'/'0', 'I'/'1', 'S'/'5'... don't.
    Tokens of 1–2 characters fold only O/0 and I/L/1, unless `short_codes` is off (for
    text that isn't a code, like a matrix prefix compared with a longer one)."""
    short = short_codes and len(token) <= 2
    return token.translate(_CONFUSABLE_SHORT if short else _CONFUSABLE)


def identifier_key(id_type: str | None, value: str | None) -> str | None:
    if id_type == "Barcode":
        return barcode_key(value)
    return runout_key(value)


def text_key(value: str | None) -> str | None:
    """Collapse whitespace, strip; for display-ish comparisons."""
    if value is None:
        return None
    s = _WS.sub(" ", value).strip()
    return s or None


def parse_year(released: str | None) -> int | None:
    """'1999-03-00' -> 1999, '1999' -> 1999, '' / '?' -> None."""
    if not released:
        return None
    m = _YEAR.match(released.strip())
    if not m:
        return None
    year = int(m.group(1))
    return year if 1860 <= year <= 2100 else None


_DATE = re.compile(r"\s*(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s*$")


def release_date(released: str | None, year: int | None = None) -> str | None:
    """Discogs 'released' -> the most precise valid ISO date it holds:
    '1969-09-26' -> '1969-09-26', '1969-09-00' -> '1969-09', '1969-00-00' -> '1969',
    '1969-02-30' -> '1969-02' (impossible day dropped). Unparseable or missing ->
    `year` (the release's parsed year) as 'YYYY', else None. Partial ISO strings
    sort correctly as text."""
    m = _DATE.match(released or "")
    y = int(m.group(1)) if m else None
    if y is None or not 1860 <= y <= 2100:
        y = year if year and 1860 <= year <= 2100 else parse_year(released)
        return f"{y:04d}" if y else None
    month = int(m.group(2) or 0) if m else 0
    if not 1 <= month <= 12:
        return f"{y:04d}"
    day = int(m.group(3) or 0) if m else 0
    if not 1 <= day <= calendar.monthrange(y, month)[1]:
        return f"{y:04d}-{month:02d}"
    return f"{y:04d}-{month:02d}-{day:02d}"


def strip_discogs_suffix(name: str | None) -> str | None:
    """Discogs disambiguates duplicate names with ' (2)': 'Antidote (4)' -> 'Antidote'."""
    if name is None:
        return None
    return re.sub(r"\s+\(\d+\)$", "", name)
