"""Album / edition / pressing from the matcher's candidates (identify/levels.py)."""

from __future__ import annotations

import pytest

from deadwax.identify import levels as L
from deadwax.identify.match import Evidence, match


def cand(
    rid: int,
    *,
    score: float = 80,
    master: int | None = 100,
    label: str = "Warner Bros. Records",
    catno: str = "BS 2567",
    country: str = "US",
    year: int = 1971,
    runouts: tuple[str, ...] = (),
    artist: str = "Alice Cooper",
    title: str = "Killer",
    **more,
) -> dict:
    return {
        "id": rid,
        "score": score,
        "master_id": master,
        "label": label,
        "catno": catno,
        "country": country,
        "year": year,
        "artist": artist,
        "title": title,
        "runouts": [{"side": "Side A runout", "value": v} for v in runouts],
        "marks": [],
        **more,
    }


@pytest.mark.parametrize(
    "printed, key",
    [
        ("Made in England", "UK"),
        ("Printed in U.S.A.", "US"),
        ("U.K.", "UK"),
        ("Made in W. Germany", "GERMANY"),
        ("Made in Holland", "NETHERLANDS"),
        ("Japan", "JAPAN"),
        ("", None),
    ],
)
def test_country_key(printed, key):
    assert L.country_key(printed) == key


def test_country_matches_compound_discogs_countries():
    assert L.country_matches("Made in England", "UK & Europe")
    assert L.country_matches("Made in U.S.A.", "US")
    assert not L.country_matches("Made in U.S.A.", "Canada")
    assert not L.country_matches(None, "US")


def test_nothing_to_go_on():
    assert L.assess([])["level"] is None


def test_several_albums():
    out = L.assess([cand(1, master=100), cand(2, master=200, title="School's Out")])
    assert out["level"] is None and out["release_ids"] == [1, 2]
    assert out["note"].startswith(
        "Could be 2 albums: Alice Cooper – Killer; Alice Cooper – School's Out"
    )


def test_far_behind_isnt_a_contender():
    """Only candidates within the margin count: a distant second album doesn't matter."""
    out = L.assess([cand(1, score=90), cand(2, score=60, master=200)])
    assert out["level"] == L.PRESSING and out["release_id"] == 1


def test_album_when_editions_differ_and_country_narrows():
    us = cand(1, country="US")
    uk = cand(2, country="UK", label="Warner Bros. Records", catno="K 56005")
    out = L.assess([us, uk])
    assert out["level"] == L.ALBUM and out["master_id"] == 100
    assert "2 possible editions" in out["note"] and "Made in" in out["note"]
    assert "country" in out["note"]

    printed = L.assess([us, uk], printed_country="Made in England")
    assert printed["level"] == L.PRESSING and printed["release_id"] == 2
    assert printed["country"] == {"printed": "Made in England", "applied": True}
    assert printed["edition"]["catno"] == "K 56005"


def test_printed_country_matching_none_is_ignored():
    out = L.assess([cand(1, country="US"), cand(2, country="UK")], printed_country="Japan")
    assert out["level"] == L.ALBUM and out["country"]["applied"] is False
    assert "None of them is from “Japan”" in out["note"]


def test_edition_when_pressings_differ_by_runout():
    a = cand(1, runouts=("BS 2567-1 W",))
    b = cand(2, runouts=("BS 2567-2 P",), year=1972)
    out = L.assess([a, b])
    assert out["level"] == L.EDITION
    assert out["edition"] == {
        "label": "Warner Bros. Records",
        "catno": "BS 2567",
        "country": "US",
        "release_ids": [1, 2],
    }
    assert out["release_id"] is None
    assert out["note"].startswith(
        "Edition: Warner Bros. Records BS 2567, US. 2 possible pressings (1971–1972)."
    )
    assert "side A matrix" in out["note"]


def test_same_pressing_entered_twice_is_the_pressing():
    a = cand(1, runouts=("BS 2567 A-1 W",))
    b = cand(2, runouts=("BS-2567-A-1 W",))
    out = L.assess([a, b])
    assert out["level"] == L.PRESSING and out["release_id"] == 1
    assert "Discogs lists this pressing 2 times." in out["note"]
    assert "runouts weren't checked" in out["note"]


def test_same_catno_without_runouts_stays_an_edition():
    """Entries that record no runouts could be different pressings: can't tell."""
    out = L.assess([cand(1), cand(2)])
    assert out["level"] == L.EDITION
    assert "nothing that tells them apart" in out["note"]


def test_typed_runout_drops_the_unchecked_warning():
    out = L.assess([cand(1)], readings=[("A", "BS 2567 A-1")])
    assert out["level"] == L.PRESSING and out["note"] is None


def test_release_without_master_is_its_own_album():
    out = L.assess([cand(7, master=None)])
    assert out["level"] == L.PRESSING and out["master_id"] is None and out["release_id"] == 7


def test_greatest_hits_from_covers_is_an_edition(db):
    """Fixture: two vinyl pressings of Greatest Hits share catno JC 31350 and differ by
    runout, so covers alone get the edition and say what to look at."""
    ev = Evidence(catnos=["JC 31350"], artist="Simon & Garfunkel", title="Greatest Hits")
    cands = [{**c.summary, "score": c.score} for c in match(db, ev)]
    out = L.assess(cands)
    assert out["level"] == L.EDITION
    assert set(out["edition"]["release_ids"]) == {3, 5}
    assert "matrix" in out["note"]


def test_edition_is_the_catalog_number_that_was_read():
    """Warner writes the same number as '9 60457-1-E' and '60457-1-E' (a release can list
    both): the edition is keyed on the one the reading matched, not on each release's
    first catalog number."""
    a = cand(1, catno="9 60457-1-E", edition_catno="60457-1-E", runouts=("ST-AS-860457-A",))
    b = cand(2, catno="60457-1-E", edition_catno="60457-1-E", runouts=("ST-AS-860457-B",))
    out = L.assess([a, b])
    assert out["level"] == L.EDITION
    assert out["edition"]["catno"] == "60457-1-E" and out["edition"]["release_ids"] == [1, 2]


def test_a_secondary_catalog_number_doesnt_make_a_new_edition():
    """The Dutch Late For The Sky lists AS 43 007 first and 7E-1017 too: read '7E-1017',
    it differs from the US one by country only, and a printed country settles it."""
    nl = cand(1, label="Asylum", catno="AS 43 007", edition_catno="7E-1017", country="Netherlands")
    us = cand(2, label="Asylum", catno="7E-1017", edition_catno="7E-1017", country="US")
    out = L.assess([nl, us])
    assert out["level"] == L.ALBUM
    assert "They differ by country." in out["note"]
    assert "Asylum 7E-1017, Netherlands" in out["note"] and "AS 43 007" not in out["note"]
    made = L.assess([nl, us], printed_country="Made in U.S.A.")
    assert made["level"] == L.PRESSING and made["release_id"] == 2


def test_preferred_country_is_assumed_when_nothing_printed_says():
    us = cand(1, country="US")
    ca = cand(2, country="Canada")
    out = L.assess([ca, us], preferred=["US"])
    assert out["level"] == L.PRESSING and out["release_id"] == 1
    assert out["country"] == {"printed": None, "applied": False, "preferred": "US"}
    assert out["note"].startswith("Assumed US, your preferred country")
    # in order: the first preferred country that has an edition
    assert L.assess([ca, us], preferred=["Japan", "Canada", "US"])["release_id"] == 2
    # a printed country wins
    printed = L.assess([ca, us], printed_country="Made in Canada", preferred=["US"])
    assert printed["release_id"] == 2 and "Assumed" not in (printed["note"] or "")
    # nothing to assume when they're all from it, or none is
    assert "Assumed" not in (
        L.assess([us, cand(3, country="US", catno="X 1")], preferred=["US"])["note"] or ""
    )
    assert L.assess([ca, us], preferred=["Japan"])["level"] == L.ALBUM


def test_preference_never_picks_between_albums():
    out = L.assess([cand(1, country="Canada"), cand(2, master=200, country="US")], preferred=["US"])
    assert out["level"] is None and out["release_ids"] == [1, 2]


def test_an_entry_without_a_master_joins_the_album_of_the_same_name():
    """Glass Houses: 13 entries under its master and one Discogs never grouped. That one
    isn't another album; with the same label and catalog number it's the same edition."""
    out = L.assess([cand(1, master=None), cand(2, master=100), cand(3, master=100, catno="X 2")])
    assert out["level"] == L.ALBUM and out["master_id"] == 100
    same = L.assess([cand(1, master=None), cand(2, master=100)])
    assert same["level"] in (L.EDITION, L.PRESSING) and same["master_id"] == 100
    # a different title is still a different album
    other = L.assess([cand(1, master=None, title="Billion Dollar Babies"), cand(2, master=100)])
    assert other["level"] is None and other["note"].startswith("Could be 2 albums")
