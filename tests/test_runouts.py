"""Noisy runout matching, pressing groups and data-driven questions (no Claude)."""

from deadwax.identify import pressings as P
from deadwax.identify import runouts as R
from deadwax.identify.match import Evidence, assess, match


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


def test_code_letters_are_not_typos():
    """One letter of a 1–2 letter code inside a token is a different side / plant, not a
    typo: measured on the dump, these are almost all real differences."""
    assert R.tok_sim("5129A", "5129B") == 0.0  # side
    assert R.tok_sim("01A1", "01B1") == 0.0
    assert R.tok_sim("681459CP", "681459CT") == 0.0  # Pitman vs Terre Haute
    assert R.tok_sim("31350", "31530") > 0.75  # transposed digits are still a typo
    assert R.tok_sim("5129A", "5129") == 0.85  # a partial read, not a contradiction
    assert R.tok_sim("STERLING", "STERLINC") > 0.8  # words keep their tolerance


def test_short_codes_fold_only_common_misreadings():
    assert R.tok_sim("T1", "TI") == 0.95  # the same Terre Haute mark, written both ways
    assert R.tok_sim("AL", "AI") == 0.95
    assert R.tok_sim("S", "5") == 0.0  # Santa Maria vs Southern Plastics
    assert R.tok_sim("1B", "18") == 0.0
    assert R.tok_sim("STERL1NG", "5TERLING") == 0.95  # longer tokens fold everything


def test_matrix_prefixes_mono_stereo_and_sides():
    assert R.matrix_prefix("YEX 749-2") == "YEX"
    assert R.matrix_prefix("AL31350-1A") == "AL"
    assert R.matrix_prefix("ST-A-701234 PR") == "A"
    assert R.matrix_prefix("Side A 31350") == "" and R.matrix_prefix("STERLING") == ""
    assert R.prefixes_conflict("YEX", "XEX") and R.prefixes_conflict("AL", "BL")
    assert not R.prefixes_conflict("AL", "AI") and not R.prefixes_conflict("YEX", "EX")
    # typos in a longer prefix are typos (measured: treating them as conflicts lost pressings)
    assert not R.prefixes_conflict("AMLH", "AMH") and not R.prefixes_conflict("SHAKA", "HSAKA")
    assert not R.prefixes_conflict("XSM", "SM") and not R.prefixes_conflict("DOC", "D")
    assert R.matrix_prefix("F S5297 45") == "F"  # S5297 is a misread 55297
    assert R.matrix_prefix("DMV-O42207") == "DMV"
    stereo = R.reading_sim("YEX 749-2", "YEX 749-2")
    mono = R.reading_sim("YEX 749-2", "XEX 749-2")
    assert stereo == 1.0 and mono < 0.75
    assert R.reading_sim("AL 31350-1A", "BL 31350-1A") < 0.75  # side 2's runout
    assert R.reading_sim("31350-1A", "AL 31350-1A") > 0.85  # prefix not typed: fine


def test_roles():
    from deadwax.identify.marks import Mark

    def mark(tok, role):
        return [Mark(tok, "company", 0, "x", role, "", 0.5, 100, None, None)]

    marks = {"T1": mark("T1", "plant"), "RL": mark("RL", "engineer")}
    marks["STERLING"] = mark("STERLING", "studio")
    assert R.roles("AL 31350-1A T1 STERLING △", marks) == [
        ("AL", "matrix"),
        ("31350", "matrix"),
        ("1A", "suffix"),
        ("T1", "plant"),
        ("STERLING", "studio"),
        ("△", "symbol"),
    ]
    assert R.roles("RL YEX 749-2 A", marks) == [
        ("RL", "engineer"),
        ("YEX", "matrix"),
        ("749", "matrix"),
        ("2", "suffix"),
        ("A", "suffix"),
    ]
    # right after the number: a suffix-shaped code is the suffix even if a plant uses it;
    # a known mark that isn't suffix-shaped is the mark; unknown, it's the suffix
    marks["1A"] = mark("1A", "plant")
    assert R.roles("XSM 12345 1A T1", marks)[2:] == [("1A", "suffix"), ("T1", "plant")]
    assert R.roles("XSM 12345 T1 PORKY", marks)[2] == ("T1", "plant")
    assert R.roles("XSM 12345 T1 PORKY")[2:] == [("T1", "suffix"), ("PORKY", "word")]


def test_marks_lookup():
    import sqlite3

    from deadwax.discogs import signatures
    from deadwax.identify import marks as M

    con = sqlite3.connect(":memory:")
    assert M.lookup(con, ["RL"]) == {}  # a DB built before signatures
    con.executescript(signatures.DDL)
    con.executemany(
        "INSERT INTO runout_marks(id, kind, ref_id, name, role, releases, with_runouts, "
        "year_lo, year_hi) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (1, "engineer", 10, "Bob Ludwig", "Mastered By", 19000, 15000, 1974, 2018),
            (2, "engineer", 11, "RL (8)", "Lacquer Cut By", 40, 30, 1990, 1995),
            (3, "company", 12, "Columbia, Terre Haute", "Pressed By", 31000, 30000, 1965, 1980),
            (4, "company", 13, "Optimal Media", "Pressed By", 28000, 27000, 2010, 2024),
        ],
    )
    con.executemany(
        "INSERT INTO runout_mark_tokens VALUES (?,?,?,?,?,?)",
        [
            (1, "RL", "runout", 0.31, 125.0, 4700),
            (1, "RL", "anv", 0.23, None, 2000),
            (2, "RL", "runout", 0.9, 300.0, 27),
            (3, "T1", "runout", 0.31, 40.0, 9300),
            (4, "A1", "runout", 0.89, 18.5, 24000),  # everywhere: not a mark
        ],
    )
    out = M.lookup(con, ["RL", "T1", "A1", "YEX"])
    assert set(out) == {"RL", "T1"}
    assert [m.name for m in out["RL"]] == ["Bob Ludwig", "RL (8)"]
    assert out["RL"][0].role == "engineer" and out["RL"][0].year_lo == 1974
    assert out["T1"][0].role == "plant"


def test_split_and_joined_prefixes_agree():
    """'STA 743267' (how small label print reads, and how some entries are written) is
    'ST-A-743267': neither should count as differing from the other."""
    common = {"743267"}
    for read, known in (("STA 743267", "ST-A-743267"), ("ST-A-743267", "STA 743267")):
        pts, matched, differs = R.candidate_points([("A", read)], [("Side A", known)], common)
        same, _, _ = R.candidate_points([("A", known)], [("Side A", known)], common)
        assert differs == "" and matched == 1 and pts >= same - 3, (read, known)


def test_at_most_a_few_questions():
    """After MAX_QUESTIONS answers, pick from what's left instead of more questions."""
    cands = [
        {"id": i, "country": f"C{i % 4}", "label": f"L{i % 3}", "year": 1970} for i in range(12)
    ]
    for i, c in enumerate(cands):
        c["label_colour"] = ["red", "blue", "green", "black", "white", "pink"][i % 6]
    state = P.start(cands, [c["id"] for c in cands], skip=set(), readings=[])
    for _ in range(P.MAX_QUESTIONS):
        assert state["question"] is not None
        state = P.answer(cands, state, None, [])  # can't tell
    assert state["question"] is None and len(state["answers"]) == P.MAX_QUESTIONS
    back = P.undo(cands, state, [])
    assert back["question"] is not None and len(back["answers"]) == P.MAX_QUESTIONS - 1
