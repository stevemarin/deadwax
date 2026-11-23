"""Dead wax straightened (deadwax.py) and checked against Discogs runouts
(runout_check.py, POST /api/items/{id}/runout-check): synthetic photos of a record with
text around its label, and a scripted Claude."""

import io

import cv2
import numpy as np
import pytest
from fakes import ScriptedClaude
from fastapi.testclient import TestClient

from deadwax.identify import deadwax

W, R_LABEL = 2400, 520  # photo size; label radius (the record fills most of the frame)


def deadwax_photo(text: str = "ST-A-712285 PR", tilt: float = 0.0) -> bytes:
    """Black vinyl, a light label, stamped text just outside the label, a hot spot
    from a ceiling light, a little noise."""
    rng = np.random.default_rng(5)
    img = np.full((W, W), 25, np.uint8)
    c = (W // 2, W // 2)
    cv2.circle(img, c, R_LABEL, 200, -1)
    cv2.circle(img, c, 14, 10, -1)  # spindle hole
    # text on a strip, wrapped around the label like a stamp in the dead wax
    band = int(0.3 * R_LABEL)
    circ = int(2 * np.pi * R_LABEL)
    strip = np.zeros((band, circ), np.uint8)
    cv2.putText(
        strip, text, (circ // 8, int(band * 0.6)), cv2.FONT_HERSHEY_SIMPLEX, band / 60, 255, 3
    )
    outer = int(1.32 * R_LABEL)
    polar = np.zeros((circ, outer), np.uint8)
    rows = cv2.rotate(strip, cv2.ROTATE_90_COUNTERCLOCKWISE)  # rows = angle, cols = radius
    rows = cv2.flip(rows, 1)  # the label's edge first (inside), outward to the right
    polar[:, int(1.02 * R_LABEL) : int(1.02 * R_LABEL) + band] = cv2.resize(rows, (band, circ))
    wrapped = cv2.warpPolar(polar, (W, W), c, outer, cv2.WARP_POLAR_LINEAR | cv2.WARP_INVERSE_MAP)
    ink = (wrapped * 0.5).astype(np.int16) + 25 * (wrapped > 0)
    img = np.maximum(img, ink).clip(0, 255).astype(np.uint8)
    cv2.circle(img, (c[0] + 600, c[1] - 200), 40, 255, -1)  # glare
    img = np.clip(img + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    if tilt:
        img = cv2.resize(img, (W, int(W * (1 - tilt))))
    ok, buf = cv2.imencode(".jpg", img)
    return buf.tobytes()


def test_straighten_finds_the_label_and_unwraps_the_ring(tmp_path):
    p = tmp_path / "dw.jpg"
    p.write_bytes(deadwax_photo(tilt=0.04))
    strip = deadwax.straighten(p)
    assert strip is not None
    assert abs(strip.label_radius - R_LABEL) < 0.06 * R_LABEL
    # four rows of a quarter turn each, the ring's height
    h, w = strip.raw.shape
    assert w == pytest.approx(2 * np.pi * strip.label_radius / 4, rel=0.05)
    assert strip.clean.shape == strip.raw.shape
    # the text survives in the cleaned copy: bright strokes in some row
    assert (strip.clean > 200).mean() > 0.002


def test_no_label_no_strip(tmp_path):
    p = tmp_path / "floor.jpg"
    cv2.imwrite(str(p), np.full((800, 1200), 120, np.uint8))
    assert deadwax.straighten(p) is None


@pytest.fixture
def record(tmp_path, db):
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])

    def make(*responses, consent=True):
        claude = ScriptedClaude(*responses)
        app = create_app(
            data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope", claude_client=claude
        )
        c = TestClient(app)
        if consent:
            c.put("/api/me/consent", json={"ai": True})
        item = c.post("/api/items").json()
        photo = c.post(
            f"/api/items/{item['id']}/photos",
            data={"role": "runout_a"},
            files={"file": ("dw.jpg", io.BytesIO(deadwax_photo()), "image/jpeg")},
        ).json()
        # matched to an edition of releases 2, 3 and 5 (each has a runout in the fixtures)
        app.state.store.save_identify(
            item["id"],
            {
                "warnings": [],
                "candidates": [],
                "level": {"level": "edition", "release_ids": [2, 3, 5]},
            },
        )
        return c, claude, item["id"], photo

    return make


def test_strip_route(record):
    c, _, item_id, photo = record()
    assert photo["strip"] == f"/api/photos/{photo['id']}/strip"
    for clean in ("true", "false"):
        res = c.get(f"{photo['strip']}?clean={clean}")
        assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    # cached next to the photo, served through the owner-checked file route too
    assert c.get(f"/photos/{item_id}/{photo['id']}_stripc.jpg").status_code == 200
    front = c.post(
        f"/api/items/{item_id}/photos",
        data={"role": "front"},
        files={"file": ("f.jpg", io.BytesIO(deadwax_photo()), "image/jpeg")},
    ).json()
    assert front["strip"] is None
    assert c.get(f"/api/photos/{front['id']}/strip").status_code == 404


def test_check_runouts(record):
    said = {
        "photos": [
            {
                "photo": 1,
                "transcription": "ST-A-712285 PR",
                "legibility": "clear",
                "matches": [
                    {"candidate": 1, "fit": "exact", "evidence": "all of it"},
                    {"candidate": 99, "fit": "likely", "evidence": "made up"},  # dropped
                ],
            }
        ]
    }
    c, claude, item_id, photo = record(said)
    res = c.post(f"/api/items/{item_id}/runout-check")
    assert res.status_code == 200, res.text
    got = res.json()
    side = got["photos"][0]
    assert side["photo_id"] == photo["id"] and side["side"] == "A"
    assert side["transcription"] == "ST-A-712285 PR"
    assert [m["release_id"] for m in side["matches"]] == [2]  # candidate 1: release 2's runout
    assert side["matches"][0]["value"]
    # what was sent: the strip as-is and turned over, then the numbered candidates
    content = claude.requests[0]["messages"][0]["content"]
    assert sum(b["type"] == "image" for b in content) == 2
    assert "1. release 2" in content[-1]["text"]
    # kept on the record, and through a later local match
    item = c.get(f"/api/items/{item_id}").json()
    assert item["identify"]["runout_check"]["photos"][0]["transcription"] == "ST-A-712285 PR"
    report = c.get("/api/stats/costs").json()
    assert report["by_stage"]["runout"]["calls"] == 1


def test_check_runouts_needs_consent(record):
    c, claude, item_id, _ = record(consent=False)
    res = c.post(f"/api/items/{item_id}/runout-check")
    assert res.status_code == 403 and res.json()["detail"]["code"] == "ai_consent_required"
    assert claude.requests == []
