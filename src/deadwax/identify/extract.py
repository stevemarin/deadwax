"""Read everything useful off a record's photos with Claude, in one request.

All photos of one record go in together, each tagged with its role, so the
model can cross-check (catalog number on the back vs. the label, side letters
on labels -> disc count). Output is constrained to EXTRACTION_SCHEMA.

Env:
    ANTHROPIC_API_KEY       required to enable extraction
    DEADWAX_EXTRACT_MODEL     default claude-haiku-5-5 (cheapest; try claude-opus-5-5 if it struggles)
    DEADWAX_EXTRACT_EFFORT    default medium
    DEADWAX_RUNOUT_ENHANCE    1 = also send a contrast-enhanced copy of each runout photo
                            (experiment: compare match results and cost with it off/on)
"""

from __future__ import annotations

import base64
import io
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageOps

from .costs import usage_dict

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_SIDE = 1568  # roughly what the model sees anyway; keeps requests small
RUNOUT_SIDE = 2400  # runouts are tiny text; send these larger

_STR = {"type": ["string", "null"]}
_CONF = {"type": "string", "enum": ["high", "medium", "low"]}

EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "artist",
        "title",
        "labels",
        "catalog_numbers",
        "barcode_digits",
        "matrix",
        "tracks",
        "year",
        "country",
        "disc_count",
        "format_notes",
        "mono_stereo",
        "label_design",
        "printed_addresses",
        "rights_society",
        "other_text",
        "notes",
        "cover_guess",
        "crops",
    ],
    "properties": {
        "artist": _STR,
        "title": _STR,
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "catno"],
                "properties": {"name": {"type": "string"}, "catno": _STR},
            },
        },
        "catalog_numbers": {"type": "array", "items": {"type": "string"}},
        "barcode_digits": _STR,
        "matrix": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["side", "text", "photo", "confidence"],
                "properties": {
                    "side": _STR,
                    "text": {"type": "string"},
                    "photo": {"type": "integer"},
                    "confidence": _CONF,
                },
            },
        },
        "tracks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["position", "title"],
                "properties": {"position": _STR, "title": {"type": "string"}},
            },
        },
        "year": {"type": ["integer", "null"]},
        "country": _STR,
        "disc_count": {"type": ["integer", "null"]},
        "format_notes": _STR,
        "mono_stereo": {"type": "string", "enum": ["mono", "stereo", "unknown"]},
        "label_design": _STR,
        "printed_addresses": {"type": "array", "items": {"type": "string"}},
        "rights_society": _STR,
        "other_text": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
        "cover_guess": {
            "anyOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["artist", "title"],
                    "properties": {"artist": _STR, "title": _STR},
                },
            ]
        },
        "crops": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["photo", "kind", "x0", "y0", "x1", "y1"],
                "properties": {
                    "photo": {"type": "integer"},
                    "kind": {"type": "string", "enum": ["cover", "label"]},
                    **{k: {"type": "number"} for k in ("x0", "y0", "x1", "y1")},
                },
            },
        },
    },
}

SYSTEM = """You read vinyl record photos so the record can be matched to its exact \
Discogs release. Transcribe what is printed or etched; don't guess from memory of \
the album. Many records predate barcodes; for those, catalog numbers, label design, \
addresses and runouts are what separate one pressing from another, so be thorough \
with them.

- artist / title: as printed on the cover or label.
- labels / catalog_numbers: every label name and catalog number you can see (back \
cover, spine, labels). Keep the original spacing and punctuation.
- barcode_digits: the digits printed under a barcode, if legible.
- matrix: runout / dead-wax text, one entry per side, exactly as etched or stamped, \
including symbols (e.g. △, ℗) and mastering marks (STERLING, MASTERDISK, initials). \
`photo` is the photo number it came from. Use low confidence for partial reads and \
mark unreadable characters with ?.
- tracks: a few track titles with their positions (A1, B2...), enough to tell \
releases apart.
- year: the release or ℗/© year printed, if any. country: from "Made in ..." etc.
- disc_count: number of discs, judging from side letters on labels or the cover.
- format_notes: things like Gatefold, 180g, Promo, Club Edition, Reissue, Remastered.
- mono_stereo: as printed on cover or label (catalog prefixes often encode it too).
- label_design: the label's look in collector terms, e.g. "black label, silver print, \
'Parlophone' logo at top, 'Sold in U.K.' rim text", "red/green 'boxed' logo", \
"two-eye 360 Sound", "deep groove". Note colors, logos, rim text, layout.
- printed_addresses: record-company addresses on labels or back cover (they date \
pressings), e.g. "47 West 63rd St. New York 23".
- rights_society: e.g. BIEM, GEMA, NCB, ASCAP, if printed.
- other_text: other short identifying text (pressing plant marks, rights society, \
price codes, hype stickers).
- notes: anything ambiguous, e.g. labels that seem to come from a different pressing \
than the cover.
- cover_guess: only when the photos show no printed artist or title (a cover with \
no text) but you recognise the artwork: your guess as {artist, title}. It's shown to \
the collector as a guess to confirm and is never used as a reading. Otherwise null.
- crops: for each cover photo, the box around the sleeve; for each label photo, the \
box around the round paper label (the whole label, edge to edge). Fractions of the \
photo's width and height, x0,y0 top-left to x1,y1 bottom-right, slightly generous \
rather than tight. Skip runout photos and photos where the subject already fills the \
frame.
Use null / empty lists for what you can't see."""


class ExtractionUnavailable(RuntimeError):
    pass


@dataclass
class Extraction:
    data: dict
    model: str
    usage: dict = field(default_factory=dict)


def fallback_params(model: str) -> dict:
    """Server-side refusal fallbacks re-run a declined request on another model in the
    same call. Haiku has none (and a fallback list on Haiku is a 400), so only send
    them for the Opus / Sonnet / Fable families."""
    if model.startswith("claude-haiku"):
        return {}
    return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _encode(path: Path, max_side: int) -> str:
    with Image.open(path) as src:
        img = src.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
    return base64.standard_b64encode(buf.getvalue()).decode()


def _encode_enhanced(path: Path, max_side: int) -> str:
    """Grayscale, contrast-stretched and sharpened: etched dead-wax text is a faint
    brightness ripple on black vinyl; this makes it stand out."""
    with Image.open(path) as img:
        g = ImageOps.grayscale(img)
        g.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        g = ImageOps.autocontrast(g, cutoff=1)
        g = g.filter(ImageFilter.UnsharpMask(radius=4, percent=220, threshold=2))
        buf = io.BytesIO()
        g.save(buf, "JPEG", quality=88)
    return base64.standard_b64encode(buf.getvalue()).decode()


def enhance_runouts() -> bool:
    return os.environ.get("DEADWAX_RUNOUT_ENHANCE", "") not in ("", "0", "false")


def _image(data: str) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def build_content(photos: list[tuple[str, Path]], role_labels: dict[str, str]) -> list[dict]:
    """photos: (role, path) in order. Each image is preceded by its number and role.
    An enhanced runout copy (DEADWAX_RUNOUT_ENHANCE) shares its original's number, so
    `photo` references in the output still point at the user's photos."""
    content: list[dict] = []
    for n, (role, path) in enumerate(photos, start=1):
        content.append({"type": "text", "text": f"Photo {n}: {role_labels.get(role, role)}"})
        runout = role.startswith("runout")
        content.append(_image(_encode(path, RUNOUT_SIDE if runout else MAX_SIDE)))
        if runout and enhance_runouts():
            content.append(
                {"type": "text", "text": f"Photo {n}, contrast-enhanced copy (same photo)"}
            )
            content.append(_image(_encode_enhanced(path, RUNOUT_SIDE)))
    content.append({"type": "text", "text": "Extract the identifying details from these photos."})
    return content


def _client(client):
    if client is not None:
        return client
    if not available():
        raise ExtractionUnavailable("set ANTHROPIC_API_KEY to enable photo extraction")
    import anthropic

    return anthropic.Anthropic()


def ask(client, **params):
    """One request, streamed: the SDK refuses a non-streaming request whose max_tokens
    could run past its 10-minute limit (a batch of 6 records with labels did), and
    that failure happened before anything was sent. Returns the final message."""
    with client.beta.messages.stream(**params) as stream:
        return stream.get_final_message()


def extract(photos: list[tuple[str, Path]], role_labels: dict[str, str], client=None) -> Extraction:
    client = _client(client)
    model = os.environ.get("DEADWAX_EXTRACT_MODEL", DEFAULT_MODEL)
    response = ask(
        client,
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_content(photos, role_labels)}],
        output_config={
            "format": {"type": "json_schema", "schema": EXTRACTION_SCHEMA},
            "effort": os.environ.get("DEADWAX_EXTRACT_EFFORT", "medium"),
        },
        **fallback_params(model),
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the model declined to read these photos")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("extraction was cut off (max_tokens)")
    text = next(b.text for b in response.content if b.type == "text")
    return Extraction(data=json.loads(text), model=response.model, usage=usage_dict(response.usage))


# -- several records in one request ---------------------------------------------------

BATCH_RECORDS = 10  # records per request; a batch of covers is usually 1-6

BATCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["records"],
    "properties": {
        "records": {
            "type": "array",
            "items": {
                **EXTRACTION_SCHEMA,
                "required": ["record", *EXTRACTION_SCHEMA["required"]],
                "properties": {"record": {"type": "integer"}, **EXTRACTION_SCHEMA["properties"]},
            },
        }
    },
}

BATCH_NOTE = """

These photos show several different records, photographed together and cut out one \
by one. Each photo is captioned "Record k, photo n: role". Read each record only \
from its own photos (never mix details between records) and return one entry per \
record in `records`, in order, with `record` = k. In `matrix` and `crops`, `photo` is \
the photo number n within that record."""


def extract_many(
    records: list[list[tuple[str, Path]]], role_labels: dict[str, str], client=None
) -> tuple[list[dict | None], list[Extraction]]:
    """Read several records' photos (typically each one's front and back cut-outs) in
    as few requests as possible: one per BATCH_RECORDS records. Returns each record's
    reading (None if the model skipped it) and the requests made, for cost logging."""
    client = _client(client)
    model = os.environ.get("DEADWAX_EXTRACT_MODEL", DEFAULT_MODEL)
    out: list[dict | None] = []
    calls: list[Extraction] = []
    for start in range(0, len(records), BATCH_RECORDS):
        chunk = records[start : start + BATCH_RECORDS]
        content: list[dict] = []
        for k, photos in enumerate(chunk, start=1):
            for n, (role, path) in enumerate(photos, start=1):
                label = role_labels.get(role, role)
                content.append({"type": "text", "text": f"Record {k}, photo {n}: {label}"})
                content.append(_image(_encode(path, MAX_SIDE)))
        content.append(
            {
                "type": "text",
                "text": f"Extract the identifying details of each of these {len(chunk)} records.",
            }
        )
        response = ask(
            client,
            model=model,
            max_tokens=min(64000, 4000 + 3000 * len(chunk)),
            system=SYSTEM + BATCH_NOTE,
            messages=[{"role": "user", "content": content}],
            output_config={
                "format": {"type": "json_schema", "schema": BATCH_SCHEMA},
                "effort": os.environ.get("DEADWAX_EXTRACT_EFFORT", "medium"),
            },
            **fallback_params(model),
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("the model declined to read these photos")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("reading the covers was cut off (max_tokens)")
        text = next(b.text for b in response.content if b.type == "text")
        calls.append(Extraction(data={}, model=response.model, usage=usage_dict(response.usage)))
        by_record = {}
        for r in json.loads(text).get("records") or []:
            k = r.pop("record", None)
            if isinstance(k, int) and 1 <= k <= len(chunk) and k not in by_record:
                by_record[k] = r
        out += [by_record.get(k) for k in range(1, len(chunk) + 1)]
    return out, calls
