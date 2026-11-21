"""Pick between close candidates by having Claude compare the photos against each
candidate's full Discogs entry — the step that makes pre-barcode pressings work.

The matcher is good at "which album, roughly which pressings"; it can't read a
note like "first pressing has the 'Sold in U.K.' rim text in a single line" and
check it against a label photo. This step can. It either picks a release (with
the deciding detail), or asks ONE question the user can answer by looking at the
record, with each answer mapped to candidate release ids so answering narrows
the field without another API call.

Env: VINYL_COMPARE_MODEL (default claude-haiku-5-5), VINYL_COMPARE_EFFORT (default high)
"""

from __future__ import annotations

import json
import os
import sqlite3

from .extract import DEFAULT_MODEL, build_content, fallback_params

MAX_CANDIDATES = 20  # real albums can have dozens of same-catno pressings
NOTES_CHARS = 1500

COMPARE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["choice", "confidence", "reasoning", "ruled_out", "question"],
    "properties": {
        "choice": {"type": ["integer", "null"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reasoning": {"type": "string"},
        "ruled_out": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["release_id", "why"],
                "properties": {"release_id": {"type": "integer"}, "why": {"type": "string"}},
            },
        },
        "question": {
            "anyOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["text", "photo_hint", "options"],
                    "properties": {
                        "text": {"type": "string"},
                        "photo_hint": {"type": ["string", "null"]},
                        "options": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["label", "release_ids"],
                                "properties": {
                                    "label": {"type": "string"},
                                    "release_ids": {"type": "array", "items": {"type": "integer"}},
                                },
                            },
                        },
                    },
                },
            ]
        },
    },
}

SYSTEM = """You are an experienced record collector identifying the exact pressing of a \
vinyl record. You get photos of the record and several candidate Discogs releases \
that the automatic matcher couldn't separate. Decide which candidate the record in \
the photos is.

How to judge:
- Base the decision on what is visible in the photos compared against each \
candidate's data: label design and rim text, catalog number and prefix, mono/stereo, \
addresses, rights society, price codes, sleeve printer, runout etchings and stamps, \
pressing plant marks, country, tracklist.
- Discogs entries are often incomplete. A detail *missing* from a candidate's data \
is weak evidence; a detail that *contradicts* it is strong evidence.
- Name the specific deciding detail in `reasoning` (2-4 sentences, plain language, \
written for the collector). Don't restate everything that matches.
- Set `choice` only when the photos actually support one candidate over the rest; \
otherwise null. `confidence` is how sure you are of the choice (or of the narrowing).
- List candidates you can rule out in `ruled_out` with the contradicting detail.
- If you can't decide, ask exactly ONE `question` about something the collector can \
check on the record in hand (e.g. "On the side A runout, after 'YEX 749-', is it \
'1' or '2'?", "Is the rim text one line or two?"). Give 2-4 options, each mapped to \
the candidate release_ids it is consistent with; together they should cover the \
remaining candidates. Use `photo_hint` to say what to photograph if a photo would \
answer it better (e.g. "close-up of side B runout with light from a low angle").
- Previous questions and the collector's answers are included; build on them and \
never repeat a question that was answered "can't tell".
- Use only release ids from the candidate list."""


def candidate_dossiers(con: sqlite3.Connection, release_ids: list[int]) -> str:
    """Full Discogs entry per candidate, as compact text for the prompt."""
    blocks = []
    for n, rid in enumerate(release_ids, start=1):
        r = con.execute(
            "SELECT title, artists_display, country, released, notes, "
            "format_summary FROM releases WHERE id=?",
            (rid,),
        ).fetchone()
        if r is None:
            continue
        title, artist, country, released, notes, fmt = r
        labels = con.execute(
            "SELECT name, catno FROM release_labels WHERE release_id=? ORDER BY position", (rid,)
        ).fetchall()
        idents = con.execute(
            "SELECT type, description, value FROM release_identifiers "
            "WHERE release_id=? ORDER BY rowid",
            (rid,),
        ).fetchall()
        companies = con.execute(
            "SELECT entity_type_name, name FROM release_companies WHERE release_id=?", (rid,)
        ).fetchall()
        tracks = con.execute(
            "SELECT position, title FROM release_tracks WHERE release_id=? ORDER BY idx LIMIT 30",
            (rid,),
        ).fetchall()
        lines = [
            f"## Candidate {n} — release_id {rid}",
            f"{artist} — {title}",
            "Label / cat#: " + "; ".join(f"{name} – {catno or 'none'}" for name, catno in labels),
            f"Format: {fmt}",
            f"Country: {country or '?'} · Released: {released or '?'}",
        ]
        if idents:
            lines.append("Identifiers:")
            lines += [f"  {t}{f' ({d})' if d else ''}: {v}" for t, d, v in idents]
        if companies:
            lines.append("Companies: " + "; ".join(f"{role} – {name}" for role, name in companies))
        if tracks:
            lines.append("Tracks: " + "; ".join(f"{p or '-'} {t}" for p, t in tracks))
        if notes:
            text = notes if len(notes) <= NOTES_CHARS else notes[:NOTES_CHARS] + " […]"
            lines.append(f"Notes: {text}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _answers_text(answers: list[dict]) -> str:
    if not answers:
        return ""
    return "\n\nPrevious questions and the collector's answers:\n" + "\n".join(
        f"- Q: {a['question']}\n  A: {a['answer']}" for a in answers
    )


def compare(
    photos,
    role_labels: dict[str, str],
    dossiers: str,
    extraction: dict | None,
    candidate_ids: list[int],
    answers: list[dict] | None = None,
    client=None,
) -> dict:
    """photos: (role, path). Returns the parsed COMPARE_SCHEMA object, with
    choice/release ids filtered to the candidate list."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()

    content = build_content(photos, role_labels)[:-1]  # drop the extraction instruction
    read = json.dumps(extraction, ensure_ascii=False) if extraction else "(no extraction)"
    content.append(
        {
            "type": "text",
            "text": (
                f"What was already read from the photos:\n{read}\n\n"
                f"# Candidates\n\n{dossiers}{_answers_text(answers or [])}\n\n"
                "Which candidate is the record in the photos?"
            ),
        }
    )

    model = os.environ.get("VINYL_COMPARE_MODEL", DEFAULT_MODEL)
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": content}],
        output_config={
            "format": {"type": "json_schema", "schema": COMPARE_SCHEMA},
            "effort": os.environ.get("VINYL_COMPARE_EFFORT", "high"),
        },
        **fallback_params(model),
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the model declined to compare these photos")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("comparison was cut off (max_tokens)")
    data = json.loads(next(b.text for b in response.content if b.type == "text"))
    return _sanitize(data, candidate_ids) | {
        "model": response.model,
        "usage": {
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
        },
    }


def _sanitize(data: dict, candidate_ids: list[int]) -> dict:
    """Never trust ids the model made up."""
    ok = set(candidate_ids)
    if data.get("choice") not in ok:
        data["choice"] = None
    data["ruled_out"] = [r for r in data.get("ruled_out") or [] if r.get("release_id") in ok]
    q = data.get("question")
    if q:
        q["options"] = [
            {**o, "release_ids": [i for i in o["release_ids"] if i in ok]}
            for o in q.get("options") or []
        ]
        q["options"] = [o for o in q["options"] if o["release_ids"]]
        if len(q["options"]) < 2:
            data["question"] = None
    return data


def needs_compare(assessment: dict, candidates: list[dict]) -> list[int]:
    """Candidate ids worth comparing, or [] if the matcher's answer is clear enough."""
    verdict = assessment.get("verdict")
    if verdict in ("pressing", "ambiguous"):
        return assessment.get("release_ids", [])[:MAX_CANDIDATES]
    if verdict == "weak" and len(candidates) > 1:
        return [c["id"] for c in candidates[:MAX_CANDIDATES]]
    return []


def apply_answer(state: dict, option_index: int | None) -> dict:
    """Narrow the comparison with the collector's answer to the current question.
    option_index None = "can't tell". Returns the updated state; the caller
    re-runs compare() when `needs_rerun` is set."""
    q = state.get("question")
    if not q:
        raise ValueError("no open question")
    if option_index is None:
        answer = {"question": q["text"], "answer": "can't tell"}
        remaining = state["candidate_ids"]
    else:
        opt = q["options"][option_index]
        answer = {"question": q["text"], "answer": opt["label"]}
        remaining = [i for i in state["candidate_ids"] if i in opt["release_ids"]]
    new = {
        **state,
        "answers": [*state.get("answers", []), answer],
        "candidate_ids": remaining,
        "question": None,
    }
    if len(remaining) == 1:
        new.update(
            choice=remaining[0],
            confidence="high",
            needs_rerun=False,
            reasoning=f"Your answer — “{answer['answer']}” — leaves one candidate.",
        )
    else:
        new.update(choice=None, needs_rerun=True)
    return new
