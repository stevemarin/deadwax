"""Noisy runout matching, pressing groups and data-driven questions (no Claude)."""

from vinyl.identify import pressings as P
from vinyl.identify import runouts as R
from vinyl.identify.match import Evidence, assess, match


def test_side_of():
    assert R.side_of("Side A runout etching") == "A"
    assert R.side_of("Runout side B (stamped)") == "B"
    assert R.side_of("Side 2") == "B" and R.side_of("C-side runout") == "C"
    assert R.side_of("Variant 1, Side A runout, etched") == "A"
    assert R.side_of("Stamped") is None and R.side_of(None) is None


def test_token_similarity():
    assert R.tok_sim("STERLING", "5TERL1NG") == 0.95  # look-alikes
    assert R.tok_sim("STERLING", "STRELING") > 0.8  # transposed
    assert R.tok_sim("PIT", "PITMAN") == 0.85  # partial read
    assert R.tok_sim("1", "2") == 0.0  # a different lacquer, not a typo
    assert R.tok_sim("749", "750") == 0.0
    assert R.tok_sim("△", "▽") == 0.0


def test_reading_ignores_order_and_spacing():
    assert R.reading_sim("STERLING △ AL 31350-1A", "AL 31350-1A △ STERLING") == 1.0
    assert R.reading_sim("AL313501A", "AL 31350-1A △ STERLING") >= 0.9
    assert R.reading_sim("YEX 749-2", "XEX 123-9") < 0.6


def test_sparse_entries_keep_some_credit():
    """An entry with only the base matrix neither confirms nor contradicts a suffix."""
    common = {"YEX", "749"}
    full, _, _ = R.candidate_points([("A", "YEX 749-2")], [("Side A", "YEX 749-2")], common)
    sparse, _, _ = R.candidate_points([("A", "YEX 749-2")], [("Side A", "YEX 749")], common)
    wrong, _, differs = R.candidate_points([("A", "YEX 749-2")], [("Side A", "YEX 749-1")], common)
    assert full > sparse > wrong and differs == "2"


def test_typed_runout_with_typos_still_picks_the_pressing(db):
    base = dict(catnos=["JC 31350"], artist="Simon & Garfunkel", title="Greatest Hits")
    for typed in ("AL 3135O-1A △ STERL1NG", "STERLING △ AL 31350-1A", "AL 31350-1A STRELING"):
        cands = match(db, Evidence(**base, runouts=[("A", typed)]))
        assert cands[0].release_id == 3, typed
    assert match(db, Evidence(**base, runouts=[("A", "AL 31350-2C PITMAN")]))[0].release_id == 5


def test_runouts_alone_survive_a_mistyped_prefix(db):
    cands = match(db, Evidence(runouts=[("A", "AI 3l350-2C PITMAN")]))
    assert cands and cands[0].release_id == 5


def test_prefix_variants():
    v = R.prefix_variants("AL31350")
    assert "A131350" in v and "LA31350" in v and "AL31350" not in v


def test_suggest_while_typing():
    known = [
        (1, "Side A", "YEX 749-2"),
        (2, "Side A", "YEX 749-2"),
        (3, "Side B", "YEX 750-1"),
        (4, "Side A", "MPO ABBEY ROAD A3"),
    ]
    out = R.suggest(known, "A", "yex 794-2")  # transposed digits
    assert out[0] == {"value": "YEX 749-2", "side": "A", "pressings": 2, "score": out[0]["score"]}
    # mid-typing: what carries on from the typing comes first; the base alone isn't offered
    known.append((5, "Side A", "YEX 749"))
    mid = [s["value"] for s in R.suggest(known, "A", "YEX 749-")]
    assert mid[0] == "YEX 749-2" and "YEX 749" not in mid
    assert all(s["value"] != "MPO ABBEY ROAD A3" for s in out)
    assert R.suggest(known, "A", "y") == []


def test_label_colour_and_matrix_suffix():
    assert P.label_colour("First pressing: black/yellow label, Parlophone logo") == "black/yellow"
    assert P.label_colour("Dark green Apple label") == "dark green"
    assert P.label_colour("No colour mentioned") is None
    assert P.matrix_with_suffix("YEX 749-2 PTD 9 12") == "YEX 749-2"
    assert P.matrix_with_suffix("XLP 47324-1D") == "XLP 47324-1D"
    assert P.matrix_with_suffix("YEX 749") is None


def test_groups_say_what_differs():
    cands = [
        {"id": 1, "catno": "PCS 7088", "country": "India", "runouts": [{"value": "YEX 749"}]},
        {"id": 2, "catno": "PCS 7088", "country": "Peru", "runouts": [{"value": "YEX 749"}]},
        {"id": 3, "catno": "PCS 7088", "country": "UK", "runouts": [{"value": "YEX 749-2"}]},
    ]
    assert P.groups(cands) == [{"ids": [1, 2], "differ_by": ["country"], "runouts": True}]


def test_question_from_the_data_narrows_locally(db):
    """Releases 6 and 7 (PMC 1300, mono) differ only by label colour in their notes."""
    ev = Evidence(catnos=["PMC 1300"], artist="The Larks", title="Sea Songs", mono_stereo="mono")
    cands = [{**c.summary, "score": c.score} for c in match(db, ev)]
    a = assess(match(db, ev))
    assert a["verdict"] == "pressing" and set(a["release_ids"]) == {6, 7}
    state = P.start(cands, a["release_ids"], skip=P.known_from(ev), readings=[])
    q = state["question"]
    assert q["key"] == "label_colour"
    assert {o["label"]: o["release_ids"] for o in q["options"]} == {
        "black/yellow": [6],
        "black/silver": [7],
    }
    silver = next(i for i, o in enumerate(q["options"]) if o["label"] == "black/silver")
    done = P.answer(cands, state, silver, [])
    assert done["choice"] == 7 and done["question"] is None
    unsure = P.answer(cands, state, None, [])
    assert unsure["choice"] is None and unsure["answers"][0]["answer"] == "can't tell"
    assert unsure["question"] is None  # nothing else tells them apart


def test_unknowns_stay_in_every_option():
    cands = [
        {"id": 1, "country": "UK"},
        {"id": 2, "country": "US"},
        {"id": 3, "country": None},
    ]
    q = P.next_question(cands, [1, 2, 3])
    assert {o["label"]: o["release_ids"] for o in q["options"]} == {"UK": [1, 3], "US": [2, 3]}
