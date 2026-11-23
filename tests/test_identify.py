import json
from types import SimpleNamespace

import zxingcpp
from PIL import Image, ImageOps

from deadwax.identify import barcodes
from deadwax.identify.extract import EXTRACTION_SCHEMA, build_content, extract
from deadwax.identify.match import Evidence, assess, match


def barcode_photo(path, digits="07464313501"):
    """A 'back cover' photo with a UPC printed on it, slightly rotated."""
    bc = zxingcpp.write_barcode_to_image(
        zxingcpp.create_barcode(digits, zxingcpp.BarcodeFormat.UPCA), scale=4
    )
    h, w = bc.shape[:2]
    code = ImageOps.expand(Image.frombytes("L", (w, h), bytes(memoryview(bc))), 30, fill=255)
    cover = Image.new("RGB", (2000, 2000), (230, 220, 200))
    cover.paste(code.convert("RGB"), (1300, 1500))
    cover.rotate(4, expand=True, fillcolor=(230, 220, 200)).save(path, "JPEG", quality=90)


def test_reads_barcode_from_photo(tmp_path):
    barcode_photo(tmp_path / "back.jpg")
    Image.new("RGB", (800, 800), "red").save(tmp_path / "front.jpg")
    reads = barcodes.read_photos([("f", tmp_path / "front.jpg"), ("b", tmp_path / "back.jpg")])
    assert [(r.text, r.photo_id) for r in reads] == [("0074643135016", "b")]


def test_barcode_alone_finds_release(db):
    cands = match(db, Evidence(barcodes=["0074643135016"]))
    assert cands[0].release_id == 3 and "barcode matches" in cands[0].reasons


def test_runout_separates_pressings(db):
    """Same album + catno on two pressings: the runout reading decides."""
    base = dict(catnos=["JC 31350"], artist="Simon & Garfunkel", title="Greatest Hits")
    first = match(db, Evidence(**base, runouts=["AL 31350-1A △ STERLING"]))
    assert [c.release_id for c in first[:2]] == [3, 5]
    assert assess(first)["verdict"] in ("confident", "weak")

    partial = match(db, Evidence(**base, runouts=["AL 3135?-2C PIT"]))
    assert partial[0].release_id == 5

    no_runout = match(db, Evidence(**base))
    a = assess(no_runout)
    assert a["verdict"] == "pressing" and set(a["release_ids"]) == {3, 5}


def test_catno_spacing_and_disc_count(db):
    cands = match(db, Evidence(catnos=["SK-032"], disc_count=2, artist="Persuader"))
    assert cands[0].release_id == 1
    assert any("catalog number" in r for r in cands[0].reasons)
    wrong = match(db, Evidence(catnos=["SK-032"], disc_count=1))
    assert any("disc" in r for r in wrong[0].reasons)


def test_evidence_from_extraction():
    ev = Evidence.from_extraction(
        {
            "artist": "X",
            "title": "Y",
            "labels": [{"name": "Svek", "catno": "SK 026"}],
            "catalog_numbers": ["SK026"],
            "barcode_digits": None,
            "matrix": [{"side": "A", "text": "MPO SK026-A", "photo": 3, "confidence": "high"}],
            "tracks": [{"position": "A1", "title": "A Sea Apart"}],
            "year": None,
            "country": None,
            "disc_count": 1,
            "format_notes": None,
            "other_text": [],
            "notes": "",
        },
        ["123456789012"],
    )
    assert ev.catnos == ["SK026", "SK 026"] and ev.runouts == [("A", "MPO SK026-A")]
    assert ev.barcodes == ["123456789012"] and ev.label_names == ["Svek"]


class _Stream:
    def __init__(self, final):
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


class FakeClaude:
    """Stands in for anthropic.Anthropic(); records the request."""

    def __init__(self, data):
        self.data, self.request = data, None
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        """Like client.beta.messages.stream(): a context manager with get_final_message()."""
        return _Stream(self._create(**kw))

    def _create(self, **kw):
        self.request = kw
        return SimpleNamespace(
            stop_reason="end_turn",
            model=kw["model"],
            content=[SimpleNamespace(type="text", text=json.dumps(self.data))],
            usage=SimpleNamespace(input_tokens=6000, output_tokens=400),
        )


def test_extract_request_shape(tmp_path):
    Image.new("RGB", (4000, 3000), "blue").save(tmp_path / "f.jpg")
    Image.new("RGB", (4000, 3000), "gray").save(tmp_path / "r.jpg")
    fake = FakeClaude({"artist": "A"})
    ex = extract(
        [("front", tmp_path / "f.jpg"), ("runout", tmp_path / "r.jpg")],
        {"front": "front cover", "runout": "runout groove"},
        client=fake,
    )
    assert ex.data == {"artist": "A"} and ex.usage["input_tokens"] == 6000
    req = fake.request
    assert req["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in req and "betas" not in req  # Haiku has no server-side fallback
    assert req["output_config"]["format"]["schema"] is EXTRACTION_SCHEMA
    texts = [b["text"] for b in req["messages"][0]["content"] if b["type"] == "text"]
    assert texts[:2] == ["Photo 1: front cover", "Photo 2: runout groove"]


def test_build_content_downscales(tmp_path):
    import base64, io

    Image.new("RGB", (4000, 3000)).save(tmp_path / "f.jpg")
    content = build_content([("front", tmp_path / "f.jpg")], {})
    img = Image.open(io.BytesIO(base64.b64decode(content[1]["source"]["data"])))
    assert max(img.size) == 1568


def test_schema_is_strict():
    def walk(s):
        if s.get("type") == "object":
            assert s.get("additionalProperties") is False
            assert set(s["required"]) == set(s["properties"])
            for v in s["properties"].values():
                walk(v)
        if "items" in s:
            walk(s["items"])

    walk(EXTRACTION_SCHEMA)


# -- pre-barcode records: catno, mono/stereo and label design decide ---------

LARKS = dict(artist="The Larks", title="Sea Songs")


def test_label_design_separates_same_catno_pressings(db):
    first = match(
        db,
        Evidence(
            catnos=["PMC 1300"],
            mono_stereo="mono",
            **LARKS,
            descriptors=[
                "black/yellow label, Parlophone logo at top",
                "printed by Garrod & Lofthouse",
            ],
        ),
    )
    assert first[0].release_id == 6
    assert any(r.startswith("details match") and "yellow" in r for r in first[0].reasons)

    later = match(
        db,
        Evidence(
            catnos=["PMC 1300"],
            mono_stereo="mono",
            **LARKS,
            descriptors=["black and silver label", "Ernest J. Day"],
        ),
    )
    assert later[0].release_id == 7


def test_mono_stereo_without_catno(db):
    cands = match(db, Evidence(mono_stereo="stereo", **LARKS))
    assert cands[0].release_id == 8 and "stereo" in cands[0].reasons
    mono_ids = {c.release_id for c in cands if any("photos say stereo" in r for r in c.reasons)}
    assert mono_ids == {6, 7}


def test_evidence_collects_descriptors():
    ev = Evidence.from_extraction(
        {
            "mono_stereo": "unknown",
            "label_design": "red label",
            "printed_addresses": ["Hayes, Middx"],
            "rights_society": "NCB",
            "format_notes": None,
            "other_text": ["Made in England"],
        }
    )
    assert ev.mono_stereo is None
    assert ev.descriptors == ["red label", "NCB", "Hayes, Middx", "Made in England"]


def test_fallbacks_only_for_models_that_support_them(tmp_path, monkeypatch):
    Image.new("RGB", (100, 100)).save(tmp_path / "f.jpg")
    monkeypatch.setenv("DEADWAX_EXTRACT_MODEL", "claude-opus-5-5")
    fake = FakeClaude({})
    extract([("front", tmp_path / "f.jpg")], {}, client=fake)
    assert fake.request["fallbacks"] == "default"
    assert fake.request["betas"] == ["server-side-fallback-2026-07-01"]


def test_detail_shared_by_all_contenders_scores_nothing(db):
    """Regression (real data): a detail every close pressing shares must not count,
    even though unrelated retrieved releases lack it."""
    cands = match(
        db,
        Evidence(
            catnos=["PMC 1300"], mono_stereo="mono", **LARKS, descriptors=["Sold in U.K. rim text"]
        ),
    )
    top = [c for c in cands if c.release_id in (6, 7)]
    assert len(top) == 2 and top[0].score == top[1].score
    assert not any(r.startswith("details match") for c in top for r in c.reasons)
    assert top[0].release_id == 6  # tie -> earliest year, then id


def test_typed_runout_alone_finds_the_pressing(db):
    """No photos, no catalog number: the runout you typed finds and decides it."""
    from deadwax.identify.match import _runout_prefix, funnel

    assert _runout_prefix("AL 31350-1A △ STERLING") == "AL31350"
    assert _runout_prefix("BRK-1-6982 LW3") == "BRK16982"  # short first parts keep going
    assert _runout_prefix("YEX 749-1") == "YEX749"
    assert _runout_prefix("△ 12") is None  # too short to look up
    ev = Evidence(runouts=["AL 31350-2C PIT"])
    cands = match(db, ev)
    assert cands and cands[0].release_id == 5
    f = funnel(db, ev, cands, assess(cands))
    assert f["factors"] == ["runout"] and f["album"] >= 2


def test_funnel_counts_pressings(db):
    from deadwax.identify.match import funnel

    ev = Evidence(catnos=["JC 31350"], artist="Simon & Garfunkel", title="Greatest Hits")
    cands = match(db, ev)
    f = funnel(db, ev, cands, assess(cands))
    # two vinyl pressings of the album, both with this catalog number, both still close
    assert f["album"] == 2 and f["catno"] == 2 and f["contenders"] == 2
    assert f["catno_text"] == "JC 31350"
    assert f["factors"] == ["catalog number"]
