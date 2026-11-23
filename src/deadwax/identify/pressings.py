"""Pressing groups and questions, from the Discogs data alone (no model call).

Discogs often holds many entries that look the same to the matcher. On real data,
Abbey Road PCS 7088 has 108 vinyl entries; 35 of them share their runouts with
another entry — 14 list only 'YEX 749' / 'YEX 750' and differ by country (India,
Korea, Israel, Peru...). They aren't duplicates to delete; their runouts were just
entered without the lacquer suffix. So:

- `groups` clusters candidates that carry the same catalog number and runouts and
  says what still differs between them (country, year, label, label colour), or that
  nothing does (the same pressing entered more than once);
- `next_question` picks the one thing you can see on the record in hand — label
  colour, label name, "Made in…", a word on the sleeve, a runout mark, whose plant /
  studio / engineer mark it carries (from the entries' credits) — that splits the
  remaining candidates most evenly. Answers narrow the list locally.

Questions used to be written by the model from each candidate's Discogs entry. They
were often about differences that were just missing data, or about details nobody
could check; computing them from the data means every option maps to real entries.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from deadwax.discogs import normalize as N

from . import runouts as R

# -- label colour from release notes --------------------------------------------------

_COLOURS = (
    "black|white|red|orange|yellow|gold|silver|green|blue|purple|pink|brown|grey|gray|"
    "maroon|cream|tan|beige|magenta|turquoise|multicolou?r(?:ed)?"
)
_LABEL_COLOUR = re.compile(
    rf"\b((?:(?:light|dark|pale|deep|bright)\s+)?(?:{_COLOURS})"
    rf"(?:\s*(?:/|-|and|&|on)\s*(?:(?:light|dark|pale|deep|bright)\s+)?(?:{_COLOURS}))*)"
    r"\s+(?:\w+\s+){0,2}labels?\b",
    re.I,
)


def label_colour(notes: str | None) -> str | None:
    """'First pressing: black/yellow label, Parlophone logo…' -> 'black/yellow'.
    Only the first colour phrase that's about a label; None when notes don't say."""
    m = _LABEL_COLOUR.search(notes or "")
    if not m:
        return None
    return re.sub(r"\s*(/|-|&|\band\b|\bon\b)\s*", "/", m.group(1).lower()).replace("gray", "grey")


# -- groups --------------------------------------------------------------------------

_DIFFER_FIELDS = (
    ("country", "country"),
    ("year", "year"),
    ("label", "label"),
    ("label_colour", "label colour"),
    ("format_summary", "format"),
)


def _group_key(c: dict) -> tuple:
    runout_keys = frozenset(
        filter(None, (N.runout_key(r["value"]) for r in c.get("runouts") or []))
    )
    return (N.catno_key(c.get("catno")), runout_keys)


def groups(cands: list[dict]) -> list[dict]:
    """Candidates (in rank order) clustered by catalog number + runouts. Each group:
    ids (rank order), what differs between its entries, and whether it records any
    runouts. Only groups of 2+ are returned; everything else stands alone."""
    by: dict[tuple, list[dict]] = defaultdict(list)
    for c in cands:
        by[_group_key(c)].append(c)
    out: list[dict] = []
    for (_, runout_keys), members in by.items():
        if len(members) < 2:
            continue
        differ = [
            name for f, name in _DIFFER_FIELDS if len({m.get(f) for m in members if m.get(f)}) > 1
        ]
        out.append(
            {
                "ids": [m["id"] for m in members],
                "differ_by": differ,
                "runouts": bool(runout_keys),
            }
        )
    rank = {c["id"]: i for i, c in enumerate(cands)}
    out.sort(key=lambda g: min(rank[x] for x in g["ids"]))
    return out


# -- questions ---------------------------------------------------------------------

# Format words you can check on the record in hand: how to ask, and whether an entry
# that doesn't list the word counts as "no". Discogs reliably marks promos, club
# editions and the like, but often leaves out "Stereo" or "Gatefold".
_VISIBLE_FORMATS: dict[str, tuple[str, bool]] = {
    "MONO": ("Does the label or cover say “Mono”?", False),
    "STEREO": ("Does the label or cover say “Stereo”?", False),
    "GATEFOLD": ("Does the sleeve open out like a book (gatefold)?", False),
    "PROMO": ("Is it marked as a promo (“Promotion”, “Not for sale”, a promo label)?", True),
    "CLUB EDITION": ("Is it a record club edition (“Record Club” printed on it)?", True),
    "QUADRAPHONIC": ("Does it say “Quadraphonic” (or “Quad”, “SQ”, “CD-4”)?", True),
    "TEST PRESSING": ("Is it a test pressing (plain white label, often handwritten)?", True),
    "PICTURE DISC": ("Is it a picture disc?", True),
}
_OPPOSITE = {"MONO": "STEREO", "STEREO": "MONO"}
MAX_OPTIONS = 8
OTHER = "Something else"
MAX_STAMPS = 20  # runout stamps considered, most common first

Values = dict[int, "set[str] | None"]  # candidate id -> its values (None: doesn't say)


def _formats(c: dict) -> set[str]:
    words = {w.strip().upper() for w in re.split(r"[(),]", c.get("format_summary") or "")}
    return {w for w in words if w in _VISIBLE_FORMATS}


_TOKEN = re.compile(r"[0-9A-Z]+|[^\s0-9A-Z\-/.,_]")


def matrix_with_suffix(value: str) -> str | None:
    """The matrix number and the part right after it, as written: 'YEX 749-2 PTD 9 12'
    -> 'YEX 749-2'; 'XLP 47324-1D' -> 'XLP 47324-1D'. None if there's no suffix (only
    the base number was entered) or no matrix number at all."""
    folded = N.fold(value)
    toks = list(_TOKEN.finditer(folded))
    for i, m in enumerate(toks):
        if sum(c.isdigit() for c in m.group()) >= 3:
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if nxt and nxt.group().isalnum() and len(nxt.group()) <= 3:
                return folded[: nxt.end()].strip()
            if re.search(r"\d[A-Z]{1,2}$", m.group()):  # suffix run on: '47324-1D' / '7088A'
                return folded[: m.end()].strip()
            return None
    return None


def _matrix_part(value: str) -> list[str]:
    """Tokens up to and including the matrix number (the first with 3+ digits)."""
    toks = R.tokens(value)
    for i, t in enumerate(toks):
        if sum(ch.isdigit() for ch in t) >= 3:
            return toks[: i + 1]
    return []


def _stamp(tok: str) -> bool:
    """A mark worth asking about: a word of 2+ letters (STERLING, RL, PORKY) or a real
    symbol (△ ℗ ☆ ~), not punctuation, numbers or tally marks."""
    if tok.isalpha():
        return len(tok) >= 2 and len(set(tok)) > 1
    return not tok.isalnum() and (not tok.isascii() or tok == "~")


_MARK_QUESTIONS = {
    "plant": "Which of these pressing-plant marks is in the runout?",
    "studio": "Which of these mastering-studio marks is in the runout?",
    "engineer": "Which of these cutting engineers' marks is in the runout?",
}


def _mark_label(m: dict) -> str:
    """'“T1” or “T” (Columbia Records Pressing Plant, Terre Haute)'."""
    return " or ".join(f"“{t}”" for t in m["tokens"]) + f" ({m['name']})"


def _sided(c: dict) -> dict[str | None, list[str]]:
    out: dict[str | None, list[str]] = defaultdict(list)
    for r in c.get("runouts") or []:
        out[R.side_of(r.get("side"))].append(r["value"])
    return out


def _attrs(cands: list[dict], skip: set[str], readings: list) -> list[tuple[str, str, Values]]:
    """(key, prompt, values) for every question that could be asked, in tie-break order."""
    attrs: list[tuple[str, str, Values]] = []

    def one(f: str) -> Values:
        return {c["id"]: {c[f]} if c.get(f) else None for c in cands}

    attrs.append(("label_colour", "What colour is the center label?", one("label_colour")))
    attrs.append(("label", "Which record label's name is on the center label?", one("label")))
    attrs.append(
        (
            "country",
            "Where was it made? Look for “Made in …” on the label or the back.",
            one("country"),
        )
    )

    # the matrix number with its suffix, per side: what the runout starts with
    typed_sides = {side for side, text in readings if text.strip()}
    sided = {c["id"]: _sided(c) for c in cands}
    for side in R.SIDES[:2]:
        if side in typed_sides:
            continue  # you typed it: it's already been scored
        # one option per matrix, however it was spelled ('YEX 749-2' / 'YEX-749-2'),
        # shown the way most entries write it
        forms = {
            c["id"]: [m for v in sided[c["id"]].get(side, []) if (m := matrix_with_suffix(v))]
            for c in cands
        }
        spelled: dict[str, Counter] = defaultdict(Counter)
        for ms in forms.values():
            for m in ms:
                spelled[N.runout_key(m) or m][m] += 1
        shown = {k: cnt.most_common(1)[0][0] for k, cnt in spelled.items()}
        vals: Values = {
            cid: {shown[N.runout_key(m) or m] for m in ms} or None for cid, ms in forms.items()
        }
        attrs.append(
            (
                f"matrix:{side}",
                f"What does the side {side} runout start with? (the writing in the smooth band "
                "near the center)",
                vals,
            )
        )

    # whose mark is in the runout: the plant / studio / engineer each entry credits, shown
    # by the marks they're known to leave ('T1', 'P', 'RL'), even where the entry's own
    # runouts don't list them
    typed = {t for _, text in readings for t in R.tokens(text)}
    for role, prompt in _MARK_QUESTIONS.items():
        marked: Values = {
            c["id"]: {_mark_label(m) for m in c.get("marks") or [] if m["role"] == role} or None
            for c in cands
        }
        mark_tokens = {
            t for c in cands for m in c.get("marks") or [] if m["role"] == role for t in m["tokens"]
        }
        if any(R.tok_sim(t, x) >= 0.85 for t in mark_tokens for x in typed):
            continue  # you typed one of them: it's been scored
        attrs.append((f"mark:{role}", prompt, marked))

    # stamps and symbols: words / marks some entries list and other detailed ones don't
    per = {
        c["id"]: {t for v in sum(sided[c["id"]].values(), []) for t in R.tokens(v)} for c in cands
    }
    common = R.common_tokens([[(None, v) for v in sum(sided[c["id"]].values(), [])] for c in cands])
    # the matrix number's own parts ('YEX', '749') aren't stamps
    base = {t for c in cands for v in sum(sided[c["id"]].values(), []) for t in _matrix_part(v)}
    stamps = Counter(t for ts in per.values() for t in ts if t not in common | base and _stamp(t))
    for tok, _ in stamps.most_common(MAX_STAMPS):
        if any(R.tok_sim(tok, t) >= 0.85 for t in typed):
            continue  # what you typed already counted
        mark = "symbol" if not tok.isalnum() else "word"
        vals = {}
        for c in cands:
            mine = per[c["id"]]
            detailed = any(t not in common for t in mine)
            vals[c["id"]] = {"yes"} if tok in mine else {"no"} if detailed else None
        attrs.append(
            (
                f"stamp:{tok}",
                f"Is the {mark} “{tok}” stamped or etched in the runout?",
                vals,
            )
        )

    fmts = {c["id"]: _formats(c) for c in cands}
    for word, (prompt, absent_means_no) in _VISIBLE_FORMATS.items():
        vals = {}
        for cid, f in fmts.items():
            if word in f:
                vals[cid] = {"yes"}
            elif absent_means_no or _OPPOSITE.get(word) in f:
                vals[cid] = {"no"}
            else:
                vals[cid] = None
        attrs.append((f"format:{word}", prompt, vals))
    return [a for a in attrs if a[0] not in skip]


def _options(values: Values, order: list[int]) -> list[dict] | None:
    """Options for one question: each known value with the ids it keeps. Entries that
    don't record this stay in every option (they can't be ruled out by it)."""
    unknown = {i for i in order if not values.get(i)}
    known: dict[str, set[int]] = defaultdict(set)
    for i in order:
        for v in values.get(i) or ():
            known[v].add(i)
    if len(known) < 2:
        return None
    ranked = sorted(known.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    rest: set[int] = set()
    if len(ranked) > MAX_OPTIONS:  # the long tail goes into one "something else"
        for _, ids in ranked[MAX_OPTIONS - 1 :]:
            rest |= ids
        ranked = ranked[: MAX_OPTIONS - 1]
    opts = [
        {"label": v, "release_ids": [i for i in order if i in ids or i in unknown]}
        for v, ids in ranked
    ]
    if rest:
        opts.append(
            {"label": OTHER, "release_ids": [i for i in order if i in rest or i in unknown]}
        )
    return opts


# Runout questions come first: with the labels photographed, they're what's left to tell
# pressings apart, and picking a runout from a few known ones is easier than typing it.
RUNOUT_KEYS = ("matrix:", "mark:", "stamp:")
NONE_OF_THESE = "None of these"
RUNOUT_HINT = (
    "The runout is the smooth band between the last track and the label: tilt the record "
    "under a light to read it."
)
MAX_QUESTIONS = 3  # then pick from what's left


_DIFFERENCE_NAMES = {
    "label_colour": "label colour",
    "label": "label",
    "country": "country",
    "mark:plant": "pressing plant",
    "mark:studio": "mastering studio",
    "mark:engineer": "cutting engineer",
}
MAX_SHOWN = 3  # values named per difference: "pressing plant (Pitman, Terre Haute, …)"


def differences(cands: list[dict], ids: list[int], readings: list | None = None) -> list[str]:
    """What tells these candidates apart, in plain words and question order, for the
    note on a record that isn't down to one pressing: ['side A matrix', 'pressing
    plant (Pitman, Terre Haute)', 'runout stamps']. Only attributes that at least two
    of them record differently."""
    keep = set(ids)
    pool = [c for c in cands if c["id"] in keep]
    out: list[str] = []
    for key, _, values in _attrs(pool, set(), readings or []):
        seen = sorted({v for vs in values.values() if vs for v in vs})
        if len(seen) < 2:
            continue
        if key.startswith("matrix:"):
            name = f"side {key.split(':')[1]} matrix"
        elif key.startswith("stamp:"):
            name = "runout stamps"
        elif key.startswith("format:"):
            name = key.split(":")[1].lower()
        else:
            name = _DIFFERENCE_NAMES.get(key, key)
            if key.startswith("mark:"):  # '“T1” or “T” (Columbia ..., Terre Haute)' -> name
                seen = [re.sub(r"^.*\((.*)\)$", r"\1", s) for s in seen]
            more = ", …" if len(seen) > MAX_SHOWN else ""
            name += f" ({', '.join(seen[:MAX_SHOWN])}{more})"
        if name not in out:
            out.append(name)
    return out


def _cost(opts: list[dict]) -> float:
    """Expected candidates left after answering (options weighted by their size)."""
    sizes = [len(o["release_ids"]) for o in opts]
    return sum(s * s for s in sizes) / max(1, sum(sizes))


def next_question(
    cands: list[dict],
    ids: list[int],
    *,
    skip: set[str] | frozenset[str] = frozenset(),
    readings: list[tuple[str | None, str]] | None = None,
) -> dict | None:
    """The question that best splits `ids` (rank order), or None if nothing visible
    tells them apart. {key, text, options: [{label, release_ids}]}."""
    keep = set(ids)
    pool = [c for c in cands if c["id"] in keep]
    if len(pool) < 2:
        return None
    best: dict[bool, tuple[float, int, dict]] = {}  # runout question or not -> best one
    for rank, (key, text, values) in enumerate(_attrs(pool, set(skip), readings or [])):
        opts = _options(values, ids)
        if not opts:
            continue
        cost = _cost(opts)
        if cost >= len(ids) - 0.5:
            continue  # answering wouldn't rule anything out
        if key.startswith(("format:", "stamp:")):
            opts.sort(key=lambda o: o["label"] != "yes")
            for o in opts:
                o["label"] = o["label"].capitalize()
        q: dict = {"key": key, "text": text, "options": opts}
        runout = key.startswith(RUNOUT_KEYS)
        if runout:
            q["hint"] = RUNOUT_HINT
            if not key.startswith("stamp:"):
                # the record may be an entry that doesn't record this, or not in Discogs
                unknown = [i for i in ids if not values.get(i)]
                opts.append({"label": NONE_OF_THESE, "release_ids": unknown or list(ids)})
        if runout not in best or (cost, rank) < best[runout][:2]:
            best[runout] = (cost, rank, q)
    pick = best.get(True) or best.get(False)
    return pick[2] if pick else None


def known_from(evidence) -> set[str]:
    """Questions the photos/typing already answered (so they aren't asked)."""
    skip = set()
    if evidence.country:
        skip.add("country")
    if evidence.mono_stereo:
        skip |= {"format:MONO", "format:STEREO"}
    return skip


def start(
    cands: list[dict], contender_ids: list[int], *, skip: set[str], readings: list
) -> dict | None:
    """The narrowing state for a result whose close candidates need telling apart."""
    if len(contender_ids) < 2:
        return None
    state = {"candidate_ids": contender_ids, "answers": [], "asked": sorted(skip), "choice": None}
    return advance(cands, state, readings)


def advance(cands: list[dict], state: dict, readings: list) -> dict:
    """Set the next question, or the choice when what's left can't (or needn't) be split."""
    ids = state["candidate_ids"]
    q = (
        next_question(cands, ids, skip=set(state["asked"]), readings=readings)
        if len(state["answers"]) < MAX_QUESTIONS
        else None
    )
    state = {**state, "question": q}
    if len(ids) == 1:
        state["choice"], state["question"] = ids[0], None
    return state


def answer(cands: list[dict], state: dict, option: int | None, readings: list) -> dict:
    """Apply an answer (None = can't tell) and move on."""
    q = state.get("question")
    if not q:
        return state
    if option is None:
        label, ids = "can't tell", state["candidate_ids"]
    else:
        label, ids = q["options"][option]["label"], q["options"][option]["release_ids"]
    said: dict = {"question": q["text"], "answer": label}
    if (
        q["key"].startswith("matrix:")
        and option is not None
        and label not in (OTHER, NONE_OF_THESE)
    ):
        # the runout you picked is a reading like a typed one: the caller saves it
        said["runout"] = {"side": q["key"].split(":", 1)[1], "text": label}
    state = {
        **state,
        "candidate_ids": ids,
        "asked": [*state["asked"], q["key"]],
        "answers": [*state["answers"], said],
        "history": [*state.get("history", []), state["candidate_ids"]],
    }
    return advance(cands, state, readings)


def undo(cands: list[dict], state: dict, readings: list) -> dict:
    """Take back the last answer: people misread etchings, and an answer rules
    candidates out."""
    history = state.get("history") or []
    if not state.get("answers") or not history:
        return state
    state = {
        **state,
        "candidate_ids": history[-1],
        "asked": state["asked"][:-1],
        "answers": state["answers"][:-1],
        "history": history[:-1],
        "choice": None,
    }
    return advance(cands, state, readings)
