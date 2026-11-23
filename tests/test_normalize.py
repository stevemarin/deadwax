from deadwax.discogs import normalize as N


def test_catno_key_variants_agree():
    assert N.catno_key("SHVL 804") == N.catno_key("shvl-804") == N.catno_key("SHVL804") == "SHVL804"


def test_catno_key_empty_values():
    for v in (None, "", "none", "None", " N/A "):
        assert N.catno_key(v) is None


def test_barcode_upc_and_ean_agree():
    upc = N.barcode_key("0 7464-31350-1 6")  # 12-digit UPC as printed
    ean = N.barcode_key("0074643135016")  # same as EAN-13
    assert upc == ean == "74643135016"


def test_barcode_rejects_junk():
    assert N.barcode_key("n/a") is None
    assert N.barcode_key("123") is None


def test_runout_key_and_tokens():
    assert N.runout_key("YEX 749-1  △ Sterling") == "YEX7491STERLING"
    assert N.runout_tokens("YEX 749-1 △ STERLING") == ["YEX", "749", "1", "△", "STERLING"]


def test_release_date():
    assert N.release_date("1969-09-26") == "1969-09-26"
    assert N.release_date("1969-09-00") == "1969-09"
    assert N.release_date("1969-00-00") == "1969"
    assert N.release_date("1969") == "1969"
    assert N.release_date("1969-9-5") == "1969-09-05"
    assert N.release_date("1969-02-30") == "1969-02"  # impossible day dropped
    assert N.release_date("1968-02-29") == "1968-02-29"  # leap year
    assert N.release_date("1969-13-01") == "1969"
    # unparseable or missing -> the release's year, if any
    assert N.release_date("?", 1972) == "1972"
    assert N.release_date(None, 1972) == "1972"
    assert N.release_date("Sept 1969") is None
    assert N.release_date(None) is None
    assert N.release_date("0000-00-00", 1971) == "1971"


def test_parse_year():
    assert N.parse_year("1999-03-00") == 1999
    assert N.parse_year("1972") == 1972
    assert N.parse_year("?") is None
    assert N.parse_year("0000") is None
    assert N.parse_year(None) is None


def test_fold_and_suffix():
    assert N.fold("Östermalm") == "OSTERMALM"
    assert N.strip_discogs_suffix("Antidote (4)") == "Antidote"


def test_runout_fuzzy_short_codes():
    assert N.runout_fuzzy("STERLING") == "5TER11N6"
    assert N.runout_fuzzy("S") == "S" and N.runout_fuzzy("1B") == "1B"  # codes: S≠5, B≠8
    assert N.runout_fuzzy("TI") == "T1" and N.runout_fuzzy("O") == "0"
    assert N.runout_fuzzy("SM", short_codes=False) == "5M"
