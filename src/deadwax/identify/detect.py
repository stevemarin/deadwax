"""Find each record in a photo of several (covers laid out on a table, records out
of their sleeves), so one photo can start several collection items.

One Claude call per group photo. It returns a box per record, as fractions of the
photo, plus whatever artist/title it can read so the review screen can label the
boxes. Boxes are approximate: the user checks and adjusts them before anything is
created.

Env: DEADWAX_DETECT_MODEL (default: DEADWAX_EXTRACT_MODEL, else claude-haiku-5-5),
     DEADWAX_DETECT_EFFORT (default medium)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .costs import usage_dict
from .extract import DEFAULT_MODEL, MAX_SIDE, _encode, _image, ask, available, fallback_params

DETECT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["records"],
    "properties": {
        "records": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "x0", "y0", "x1", "y1", "artist", "title"],
                "properties": {
                    "kind": {"type": "string", "enum": ["cover", "label"]},
                    **{k: {"type": "number"} for k in ("x0", "y0", "x1", "y1")},
                    "artist": {"type": ["string", "null"]},
                    "title": {"type": ["string", "null"]},
                },
            },
        }
    },
}

SYSTEM = """You find vinyl records in a photo that shows several of them, so each can \
be catalogued separately. Records may be in their sleeves (find each sleeve: kind \
"cover") or out of them (find each record's round paper label: kind "label").

- One entry per record, left to right, top to bottom.
- The box is the whole sleeve, or the whole round label edge to edge, as fractions \
of the photo's width and height (x0,y0 top-left, x1,y1 bottom-right). Make it \
slightly generous rather than cutting anything off.
- Skip records that are mostly hidden or cut off by the photo's edge.
- artist / title: only if you can read them in the photo; otherwise null. Don't \
guess from memory."""


@dataclass
class Detection:
    records: list[dict]
    model: str
    usage: dict = field(default_factory=dict)


def _clean(records: list[dict]) -> list[dict]:
    """Clamp boxes to the photo and drop slivers and duplicates."""
    out: list[dict] = []
    for r in records:
        try:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(r[k]))) for k in ("x0", "y0", "x1", "y1"))
        except (KeyError, TypeError, ValueError):
            continue
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x1 - x0 < 0.03 or y1 - y0 < 0.03:
            continue
        box = {"x0": x0, "y0": y0, "x1": x1, "y1": y1}
        if any(_iou(box, o) > 0.7 for o in out):
            continue
        kind = r.get("kind") if r.get("kind") in ("cover", "label") else "cover"
        out.append({**box, "kind": kind, "artist": r.get("artist"), "title": r.get("title")})
    return out


def _iou(a: dict, b: dict) -> float:
    ix = max(0.0, min(a["x1"], b["x1"]) - max(a["x0"], b["x0"]))
    iy = max(0.0, min(a["y1"], b["y1"]) - max(a["y0"], b["y0"]))
    inter = ix * iy
    area = (a["x1"] - a["x0"]) * (a["y1"] - a["y0"]) + (b["x1"] - b["x0"]) * (b["y1"] - b["y0"])
    return inter / (area - inter) if area > inter else 0.0


def detect(path: Path, client=None) -> Detection:
    if client is None:
        if not available():
            raise RuntimeError("set ANTHROPIC_API_KEY to find records automatically")
        import anthropic

        client = anthropic.Anthropic()

    model = os.environ.get(
        "DEADWAX_DETECT_MODEL", os.environ.get("DEADWAX_EXTRACT_MODEL", DEFAULT_MODEL)
    )
    response = ask(
        client,
        model=model,
        max_tokens=8000,
        system=SYSTEM,
        messages=[
            {
                "role": "user",
                "content": [
                    _image(_encode(path, MAX_SIDE)),
                    {"type": "text", "text": "Find each record in this photo."},
                ],
            }
        ],
        output_config={
            "format": {"type": "json_schema", "schema": DETECT_SCHEMA},
            "effort": os.environ.get("DEADWAX_DETECT_EFFORT", "medium"),
        },
        **fallback_params(model),
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the model declined to look at this photo")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("finding records was cut off (max_tokens)")
    data = json.loads(next(b.text for b in response.content if b.type == "text"))
    return Detection(
        records=_clean(data.get("records") or []),
        model=response.model,
        usage=usage_dict(response.usage),
    )
