import io
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vinyl.identify import compare as C


class ScriptedClaude:
    """Returns queued JSON responses in order; records every request."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.requests.append(kw)
        data = self.responses.pop(0)
        return SimpleNamespace(
            stop_reason="end_turn",
            model=kw["model"],
            content=[SimpleNamespace(type="text", text=json.dumps(data))],
            usage=SimpleNamespace(input_tokens=7000, output_tokens=900),
        )


EXTRACTION = {
    "artist": "The Larks",
    "title": "Sea Songs",
    "labels": [{"name": "Parlophone", "catno": "PMC 1300"}],
    "catalog_numbers": ["PMC 1300"],
    "barcode_digits": None,
    "matrix": [],
    "tracks": [],
    "year": None,
    "country": None,
    "disc_count": 1,
    "format_notes": None,
    "mono_stereo": "mono",
    "label_design": None,
    "printed_addresses": [],
    "rights_society": None,
    "other_text": [],
    "notes": "",
}
QUESTION = {
    "choice": None,
    "confidence": "low",
    "reasoning": "Both mono pressings share the catalog number.",
    "ruled_out": [{"release_id": 8, "why": "stereo"}, {"release_id": 999, "why": "made up"}],
    "question": {
        "text": "Is the label print yellow or silver?",
        "photo_hint": None,
        "options": [
            {"label": "Yellow", "release_ids": [6]},
            {"label": "Silver", "release_ids": [7, 12345]},
        ],
    },
}


def test_dossiers_carry_the_details(db):
    text = C.candidate_dossiers(db, [6, 7])
    assert "release_id 6" in text and "release_id 7" in text
    assert "black/yellow label" in text and "Ernest J. Day" in text
    assert "Rights Society: NCB" in text and "Parlophone – PMC 1300" in text


def test_sanitize_drops_invented_ids():
    out = C._sanitize(json.loads(json.dumps(QUESTION)) | {"choice": 42}, [6, 7, 8])
    assert out["choice"] is None
    assert [r["release_id"] for r in out["ruled_out"]] == [8]
    assert [o["release_ids"] for o in out["question"]["options"]] == [[6], [7]]
    one_option = C._sanitize(
        {
            "choice": None,
            "ruled_out": [],
            "question": {
                "text": "?",
                "photo_hint": None,
                "options": [
                    {"label": "x", "release_ids": [99]},
                    {"label": "y", "release_ids": [6]},
                ],
            },
        },
        [6, 7],
    )
    assert one_option["question"] is None  # a question with one real answer isn't a question


def test_apply_answer():
    state = {"candidate_ids": [6, 7], "answers": [], **json.loads(json.dumps(QUESTION))}
    state = C._sanitize(state, [6, 7])
    picked = C.apply_answer(state, 1)
    assert picked["choice"] == 7 and not picked["needs_rerun"]
    assert picked["answers"] == [
        {"question": "Is the label print yellow or silver?", "answer": "Silver"}
    ]
    unsure = C.apply_answer(state, None)
    assert unsure["needs_rerun"] and unsure["candidate_ids"] == [6, 7]
    assert unsure["answers"][0]["answer"] == "can't tell"


def test_needs_compare():
    assert C.needs_compare({"verdict": "pressing", "release_ids": [1, 2]}, []) == [1, 2]
    assert C.needs_compare({"verdict": "confident", "release_id": 1}, [{"id": 1}]) == []
    assert C.needs_compare({"verdict": "weak", "release_id": 1}, [{"id": 1}, {"id": 2}]) == [1, 2]


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 900), (20, 20, 20)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def scripted(tmp_path, db):
    from vinyl.api.app import create_app

    path = db.execute("PRAGMA database_list").fetchone()[2]

    def make(*responses):
        claude = ScriptedClaude(*responses)
        app = create_app(
            data_dir=tmp_path,
            discogs_path=type(tmp_path)(path),
            web_dist=tmp_path / "nope",
            claude_client=claude,
        )
        client = TestClient(app)
        item = client.post("/api/items").json()
        client.post(
            f"/api/items/{item['id']}/photos",
            data={"role": "label_a"},
            files={"file": ("l.jpg", _photo(), "image/jpeg")},
        )
        return client, claude, item["id"]

    return make


def test_identify_asks_then_answer_narrows_without_another_call(scripted):
    client, claude, item_id = scripted(EXTRACTION, QUESTION)
    ident = client.post(f"/api/items/{item_id}/identify").json()["identify"]
    assert ident["assessment"]["verdict"] == "pressing"
    assert len(claude.requests) == 2  # extract + compare
    compare_req = claude.requests[1]
    assert compare_req["output_config"]["effort"] == "high"
    prompt = compare_req["messages"][0]["content"][-1]["text"]
    assert "release_id 6" in prompt and "black/silver label" in prompt
    assert ident["compare"]["question"]["text"].startswith("Is the label print")

    done = client.post(f"/api/items/{item_id}/answer", json={"option": 1}).json()["identify"][
        "compare"
    ]
    assert done["choice"] == 7 and done["question"] is None
    assert len(claude.requests) == 2  # answered locally


def test_cant_tell_asks_claude_again(scripted):
    follow_up = {
        "choice": 6,
        "confidence": "medium",
        "ruled_out": [],
        "question": None,
        "reasoning": "The rim text layout in photo 1 matches the first pressing.",
    }
    client, claude, item_id = scripted(EXTRACTION, QUESTION, follow_up)
    client.post(f"/api/items/{item_id}/identify")
    out = client.post(f"/api/items/{item_id}/answer", json={"option": None}).json()["identify"][
        "compare"
    ]
    assert len(claude.requests) == 3
    assert "can't tell" in claude.requests[2]["messages"][0]["content"][-1]["text"]
    assert out["choice"] == 6 and out["answers"][0]["answer"] == "can't tell"
    assert client.post(f"/api/items/{item_id}/answer", json={"option": 0}).status_code == 409
