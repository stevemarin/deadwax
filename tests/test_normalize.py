from vinyl.discogs import normalize as N


def test_catno_key_variants_agree():
    assert N.catno_key("SHVL 804") == N.catno_key("shvl-804") == N.catno_key("SHVL804") == "SHVL804"


def test_catno_key_empty_values():
    for v in (None, "", "none", "None", " N/A "):
        assert N.catno_key(v) is None


def test_barcode_upc_and_ean_agree():
    upc = N.barcode_key("0 7464-31350-1 6")   # 12-digit UPC as printed
    ean = N.barcode_key("0074643135016")      # same as EAN-13
    assert upc == ean == "74643135016"


def test_barcode_rejects_junk():
    assert N.barcode_key("n/a") is None
    assert N.barcode_key("123") is None


def test_runout_key_and_tokens():
    assert N.runout_key("YEX 749-1  △ Sterling") == "YEX7491STERLING"
    assert N.runout_tokens("YEX 749-1 △ STERLING") == ["YEX", "749", "1", "△", "STERLING"]


def test_parse_year():
    assert N.parse_year("1999-03-00") == 1999
    assert N.parse_year("1972") == 1972
    assert N.parse_year("?") is None
    assert N.parse_year("0000") is None
    assert N.parse_year(None) is None


def test_fold_and_suffix():
    assert N.fold("Östermalm") == "OSTERMALM"
    assert N.strip_discogs_suffix("Antidote (4)") == "Antidote"
