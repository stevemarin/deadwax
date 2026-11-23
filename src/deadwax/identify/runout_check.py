"""Check dead-wax photos against the runouts Discogs records for a record's contenders:
"which of these is etched here?" instead of reading the dead wax cold.

One Claude request, only when you ask on the record page (consent required): each
runout photo's straightened, cleaned strip (deadwax.py), as-is and turned over, and the
numbered runout strings of the pressings still in the running. The model writes down
what it can see *before* matching (so an offered string can't put words in its mouth),
then names only the candidates its own reading supports; a candidate a legible
character contradicts is left out. You pick what to keep: a chosen runout is saved on
the record like a typed one, and matching does the rest locally.

Env: DEADWAX_RUNOUT_MODEL (default DEADWAX_EXTRACT_MODEL, else claude-haiku-5-5),
     DEADWAX_RUNOUT_EFFORT (default medium)
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field

import cv2
import numpy as np

from .costs import usage_dict
from .extract import DEFAULT_MODEL, MAX_SIDE, _image, _client, ask, fallback_params

MAX_CANDIDATES = 120  # runout strings offered; contenders are usually a handful of releases

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["photos"],
    "properties": {
        "photos": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["photo", "transcription", "legibility", "matches"],
                "properties": {
                    "photo": {"type": "integer"},
                    "transcription": {"type": "string"},
                    "legibility": {"type": "string", "enum": ["clear", "partial", "unreadable"]},
                    "matches": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["candidate", "fit", "evidence"],
                            "properties": {
                                "candidate": {"type": "integer"},
                                "fit": {"type": "string", "enum": ["exact", "likely"]},
                                "evidence": {"type": "string"},
                            },
                        },
                    },
                },
            },
        }
    },
}

SYSTEM = """You compare photos of a vinyl record's dead wax (the smooth band between the \
label and the grooves) with the runout inscriptions collectors recorded on Discogs.

Each photo is shown as a strip: the band cut open and laid flat, in 4 rows (each row a \
quarter turn), the label's edge along the top of each row. Lighting has been evened \
out, so etched and stamped strokes show as bright lines. Text runs both ways around a \
label, so each strip is shown twice: as-is, then turned upside down. Read whichever \
way the text is upright.

For each photo:
1. transcription: write exactly what is etched or stamped, in order around the ring, \
before looking at the candidates. Use ? for each character you can't make out. Include \
symbols in brackets ([triangle], [circle], [fish], ...). Do not fill gaps from the \
candidates.
2. legibility: clear, partial or unreadable.
3. matches: candidate runouts consistent with your transcription. "exact" only when the \
parts that tell pressings apart (the suffix after the matrix number, plant and \
engineer marks) are legible and agree. "likely" when what is legible agrees and nothing \
contradicts it. Leave out any candidate a legible character contradicts. Empty when \
nothing is legible or nothing fits. Spacing, dashes and the order of separate marks \
don't matter; collectors write them differently. evidence: the legible parts that \
agree, in a few words, without candidate numbers (people see the runout, not its number)."""


@dataclass
class Check:
    photos: list[dict]
    model: str
    usage: dict = field(default_factory=dict)


def _jpeg(img: np.ndarray) -> str:
    h, w = img.shape[:2]
    s = min(1.0, MAX_SIDE / max(h, w))
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("couldn't encode the strip")
    return base64.standard_b64encode(buf.tobytes()).decode()


def candidate_lines(
    runouts: list[tuple[int, str | None, str]],
) -> list[tuple[int, str | None, str]]:
    """Distinct (release, description, value), at most MAX_CANDIDATES, release order kept."""
    seen, out = set(), []
    for rid, desc, value in runouts:
        key = (rid, " ".join(value.split()))
        if key in seen or not value.strip():
            continue
        seen.add(key)
        out.append((rid, desc, value))
    return out[:MAX_CANDIDATES]


def check(
    strips: list[tuple[str, np.ndarray]],
    candidates: list[tuple[int, str | None, str]],
    client=None,
) -> Check:
    """strips: (side label, cleaned strip) per photo. candidates: (release, description,
    value). Returns per photo: transcription, legibility, matches (candidate = index
    into `candidates`, 0-based)."""
    client = _client(client)
    model = os.environ.get(
        "DEADWAX_RUNOUT_MODEL", os.environ.get("DEADWAX_EXTRACT_MODEL", DEFAULT_MODEL)
    )
    content: list[dict] = []
    for n, (side, strip) in enumerate(strips, start=1):
        content.append({"type": "text", "text": f"Photo {n}: dead wax, {side}"})
        content.append(_image(_jpeg(strip)))
        content.append({"type": "text", "text": f"Photo {n}, turned upside down"})
        content.append(_image(_jpeg(cv2.rotate(strip, cv2.ROTATE_180))))
    lines = "\n".join(
        f"{i}. release {rid}{f' ({desc})' if desc else ''}: {value}"
        for i, (rid, desc, value) in enumerate(candidates, start=1)
    )
    content.append(
        {
            "type": "text",
            "text": "Candidate runouts recorded on Discogs for the pressings this record "
            f"could be:\n{lines}\n\nTranscribe each photo, then match.",
        }
    )
    response = ask(
        client,
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": content}],
        output_config={
            "format": {"type": "json_schema", "schema": SCHEMA},
            "effort": os.environ.get("DEADWAX_RUNOUT_EFFORT", "medium"),
        },
        **fallback_params(model),
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the model declined to look at these photos")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("checking the runouts was cut off (max_tokens)")
    data = json.loads(next(b.text for b in response.content if b.type == "text"))
    photos = []
    for p in data.get("photos") or []:
        n = p.get("photo")
        if not isinstance(n, int) or not 1 <= n <= len(strips):
            continue
        matches = []
        for m in p.get("matches") or []:
            c = m.get("candidate")
            if isinstance(c, int) and 1 <= c <= len(candidates):
                matches.append({**m, "candidate": c - 1})
        photos.append({**p, "photo": n - 1, "matches": matches})
    return Check(photos=photos, model=response.model, usage=usage_dict(response.usage))
