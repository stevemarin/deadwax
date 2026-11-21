"""Read everything useful off a record's photos with Claude, in one request.

All photos of one record go in together, each tagged with its role, so the
model can cross-check (catalog number on the back vs. the label, side letters
on labels -> disc count). Output is constrained to EXTRACTION_SCHEMA.

Env:
    ANTHROPIC_API_KEY       required to enable extraction
    VINYL_EXTRACT_MODEL     default claude-haiku-5-5 (cheapest; try claude-opus-5-5 if it struggles)
    VINYL_EXTRACT_EFFORT    default medium
"""

from __future__ import annotations

import base64
import io
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_SIDE = 1568  # roughly what the model sees anyway; keeps requests small
RUNOUT_SIDE = 2400  # runouts are tiny text; send these larger

_STR = {"type": ["string", "null"]}
_CONF = {"type": "string", "enum": ["high", "medium", "low"]}

EXTRACTION_SCHEMA = {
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
    with Image.open(path) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
    return base64.standard_b64encode(buf.getvalue()).decode()


def build_content(photos: list[tuple[str, Path]], role_labels: dict[str, str]) -> list[dict]:
    """photos: (role, path) in order. Each image is preceded by its number and role."""
    content: list[dict] = []
    for n, (role, path) in enumerate(photos, start=1):
        content.append({"type": "text", "text": f"Photo {n}: {role_labels.get(role, role)}"})
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": _encode(path, RUNOUT_SIDE if role == "runout" else MAX_SIDE),
                },
            }
        )
    content.append({"type": "text", "text": "Extract the identifying details from these photos."})
    return content


def extract(photos: list[tuple[str, Path]], role_labels: dict[str, str], client=None) -> Extraction:
    if client is None:
        if not available():
            raise ExtractionUnavailable("set ANTHROPIC_API_KEY to enable photo extraction")
        import anthropic

        client = anthropic.Anthropic()

    model = os.environ.get("VINYL_EXTRACT_MODEL", DEFAULT_MODEL)
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_content(photos, role_labels)}],
        output_config={
            "format": {"type": "json_schema", "schema": EXTRACTION_SCHEMA},
            "effort": os.environ.get("VINYL_EXTRACT_EFFORT", "medium"),
        },
        **fallback_params(model),
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the model declined to read these photos")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("extraction was cut off (max_tokens)")
    text = next(b.text for b in response.content if b.type == "text")
    usage = response.usage
    return Extraction(
        data=json.loads(text),
        model=response.model,
        usage={"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
    )
