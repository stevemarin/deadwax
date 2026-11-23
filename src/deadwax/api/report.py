"""Collection documentation report (PDF): every record with its pressing, how sure
the match is and why, condition, your own values, and the photos that back it up.

It's documentation, not an appraisal: values are the owner's own numbers and the
report says so. Wording matters here (docs/ROADMAP.md): never "certified".

Text needs a Unicode TTF font (artists with accents, Japanese releases). The first
of FONT_CANDIDATES that exists is used; set DEADWAX_REPORT_FONT to point at another.
Without one, the report falls back to a core font and replaces unsupported
characters.
"""

from __future__ import annotations

import datetime as dt
import io
import os
import sqlite3
from pathlib import Path

from fpdf import FPDF
from PIL import Image

from deadwax.discogs import normalize as N

from .discogs_db import DiscogsDB, NotBuilt

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
]
# Photos shown per record, in this order (as many as fit on one row).
# Records identified short of a pressing (identify/levels.py), in the report's words.
LEVEL_LINES = {
    "album": "Identified to the album; the edition and pressing aren't determined.",
    "edition": "Identified to the edition (label, catalog number, country); the exact "
    "pressing isn't determined.",
}
REPORT_ROLES = ("front", "label_a", "label_b", "runout_a", "runout_b")
THUMB_PX = 360  # small JPEGs keep a 500-record report to a sensible size
DISCLAIMER = (
    "Values are entered by the owner and are not an appraisal. Pressing identification "
    "is based on the owner's photos matched against Discogs release data; the match "
    "certainty and its basis are shown for each record."
)
GRADE_NAMES = {
    "M": "Mint",
    "NM": "Near Mint",
    "VG+": "Very Good Plus",
    "VG": "Very Good",
    "G+": "Good Plus",
    "G": "Good",
    "F": "Fair",
    "P": "Poor",
}
CERTAINTY = {"high": "Certain", "medium": "Likely", "low": "Unsure"}


def _font_path() -> Path | None:
    env = os.environ.get("DEADWAX_REPORT_FONT")
    for p in ([env] if env else []) + FONT_CANDIDATES:
        if p and Path(p).is_file():
            return Path(p)
    return None


class _PDF(FPDF):
    def __init__(self, title: str):
        super().__init__(format="A4")
        self.report_title = title
        font = _font_path()
        if font:
            self.add_font("body", "", str(font))
            self.add_font("body", "B", str(font))  # one weight is enough; B keeps calls simple
            self.body_font = "body"
            self.has_unicode = True
        else:
            self.body_font = "helvetica"
            self.has_unicode = False
        self.set_auto_page_break(True, margin=18)
        self.set_margins(16, 16, 16)

    def text_ok(self, s: str) -> str:
        if self.has_unicode:
            return s
        return s.encode("latin-1", "replace").decode("latin-1")

    def footer(self):
        self.set_y(-12)
        self.set_font(self.body_font, "", 8)
        self.set_text_color(120)
        self.cell(0, 6, self.text_ok(f"{self.report_title} · page {self.page_no()}"), align="C")
        self.set_text_color(0)


def _para(pdf: FPDF, h: float, text: str) -> None:
    """A wrapped paragraph that leaves the cursor at the start of the next line."""
    pdf.multi_cell(0, h, text, new_x="LMARGIN", new_y="NEXT")


def _money(v: float | None, currency: str) -> str:
    return "—" if v is None else f"{currency} {v:,.2f}"


def _thumb(path: Path) -> tuple[io.BytesIO, float] | None:
    """Small JPEG and its aspect ratio (w/h)."""
    try:
        with Image.open(path) as src:
            img = src.convert("RGB")
            img.thumbnail((THUMB_PX, THUMB_PX), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=72)
    except OSError:
        return None
    buf.seek(0)
    return buf, img.width / img.height


def _photos(item: dict) -> list[dict]:
    out, seen = [], set()
    for role in REPORT_ROLES:
        p = next((p for p in item["photos"] if p["role"] == role), None)
        if p and role not in seen:
            out.append(p)
            seen.add(role)
    return out


def _release_bits(discogs: DiscogsDB, release_id: int | None) -> dict:
    """Country / format / runouts from the Discogs DB when it's there; the report
    still works without it (items carry their own artist/title/label/catno)."""
    if release_id is None or not discogs.available():
        return {}
    try:
        rel = discogs.release(release_id)
    except (NotBuilt, sqlite3.Error):  # missing or mid-rebuild: leave the extras out
        return {}
    if not rel:
        return {}
    return {
        "country": rel.get("country"),
        "format": rel.get("format_summary"),
        "runouts": [
            f"{i['description'] or 'Runout'}: {i['value']}"
            for i in rel.get("identifiers", [])
            if i["type"] == "Matrix / Runout"
        ][:6],
    }


def _sort_key(item: dict):
    artist = (item.get("artist") or "~").lower().removeprefix("the ")
    return (item["status"] != "confirmed", artist, item.get("released") or "", item.get("title"))


def build(items: list[dict], currency: str, photo_path, discogs: DiscogsDB) -> bytes:
    """items: full store items (with photos). photo_path(item_id, photo_id) -> Path."""
    today = dt.date.today()
    title = f"Collection documentation report — {today.isoformat()}"
    pdf = _PDF(title)
    f = pdf.body_font
    items = sorted(items, key=_sort_key)
    confirmed = [i for i in items if i["status"] == "confirmed"]

    # -- summary page --------------------------------------------------------
    pdf.add_page()
    pdf.set_font(f, "B", 18)
    _para(pdf, 9, pdf.text_ok("Collection documentation report"))
    pdf.set_font(f, "", 10)
    pdf.cell(
        0, 6, pdf.text_ok(f"Generated {today.strftime('%d %B %Y')}"), new_x="LMARGIN", new_y="NEXT"
    )
    pdf.ln(4)
    values = [i["value"] for i in items if i.get("value") is not None]
    paid = [i["purchase_price"] for i in items if i.get("purchase_price") is not None]
    rows = [
        ("Records", str(len(items))),
        ("Identified to a Discogs release", str(len(confirmed))),
        ("Total value (owner's figures)", _money(sum(values), currency) if values else "—"),
        ("Records with a value", f"{len(values)} of {len(items)}"),
        ("Total paid", _money(sum(paid), currency) if paid else "—"),
    ]
    for k, v in rows:
        pdf.set_font(f, "", 10)
        pdf.cell(80, 7, pdf.text_ok(k))
        pdf.set_font(f, "B", 10)
        pdf.cell(0, 7, pdf.text_ok(v), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font(f, "", 9)
    pdf.set_text_color(90)
    _para(pdf, 5, pdf.text_ok(DISCLAIMER))
    _para(pdf, 5, pdf.text_ok("Release data from the Discogs data dumps (CC0, discogs.com)."))
    pdf.set_text_color(0)

    # -- one block per record --------------------------------------------------
    pdf.add_page()
    for item in items:
        bits = _release_bits(discogs, item.get("release_id"))
        photos = _photos(item)
        lines: list[str] = []
        label = " ".join(filter(None, [item.get("label"), item.get("catno")]))
        place = " · ".join(
            str(x)
            for x in [
                bits.get("country") or (item.get("edition") or {}).get("country"),
                N.release_date(item.get("released"), item.get("year")) or item.get("year"),
            ]
            if x
        )
        for s in (label, place, bits.get("format")):
            if s:
                lines.append(s)
        if item.get("release_id"):
            lines.append(
                f"Discogs release {item['release_id']} — discogs.com/release/{item['release_id']}"
            )
            cert = CERTAINTY.get(item.get("match_confidence") or "", "Not measured")
            lines.append(f"Match: {cert}. {item.get('match_basis') or ''}".strip())
        elif item.get("level") in LEVEL_LINES:
            lines.append(LEVEL_LINES[item["level"]])
            if item.get("level_note"):
                lines.append(item["level_note"])
        else:
            lines.append("Not yet identified to a Discogs release.")
        lines += [
            f"Runout {r['side']} (as read by the owner): {r['text']}"
            for r in item.get("runouts") or []
        ]
        lines += bits.get("runouts", [])
        cond = [
            f"Media {GRADE_NAMES.get(item['media_grade'], item['media_grade'])}"
            if item.get("media_grade")
            else None,
            f"Sleeve {GRADE_NAMES.get(item['sleeve_grade'], item['sleeve_grade'])}"
            if item.get("sleeve_grade")
            else None,
        ]
        if any(cond):
            lines.append("Condition: " + ", ".join(c for c in cond if c))
        money = []
        if item.get("purchase_price") is not None:
            when = f" on {item['purchase_date']}" if item.get("purchase_date") else ""
            money.append(f"Paid {_money(item['purchase_price'], currency)}{when}")
        if item.get("value") is not None:
            money.append(f"Value {_money(item['value'], currency)}")
        if money:
            lines.append(" · ".join(money))
        if item.get("notes"):
            lines.append(f"Notes: {item['notes']}")

        # keep a record's block on one page
        needed = 10 + 5 * len(lines) + (42 if photos else 0)
        if pdf.get_y() + needed > pdf.h - 20:
            pdf.add_page()
        pdf.set_font(f, "B", 12)
        head = " — ".join(filter(None, [item.get("artist"), item.get("title")]))
        _para(pdf, 6, pdf.text_ok(head or "Unidentified record"))
        pdf.set_font(f, "", 9)
        for line in lines:
            _para(pdf, 5, pdf.text_ok(line))
        if photos:
            y = pdf.get_y() + 2
            x = pdf.l_margin
            for p in photos:
                path = photo_path(item["id"], p["id"])
                if p.get("crop"):  # the crop reads better at this size
                    crop = path.with_name(f"{p['id']}_crop.jpg")
                    path = crop if crop.exists() else path
                thumb = _thumb(path)
                if thumb is None:
                    continue
                img, aspect = thumb
                w = 36 * aspect
                if x + w > pdf.w - pdf.r_margin:
                    break  # the row is full; the first photos matter most
                pdf.image(img, x=x, y=y, h=36)
                x += w + 4
            pdf.set_y(y + 38)
        pdf.set_draw_color(200)
        pdf.line(pdf.l_margin, pdf.get_y() + 2, pdf.w - pdf.r_margin, pdf.get_y() + 2)
        pdf.ln(6)
    return bytes(pdf.output())
