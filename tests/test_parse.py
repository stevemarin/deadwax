import gzip

import pytest

from deadwax.discogs.parse import PARSERS, iter_chunks, open_dump, parse_chunk


@pytest.mark.parametrize("kind", list(PARSERS))
@pytest.mark.parametrize("per_chunk", [1, 7, 10_000])
def test_chunking_finds_every_record(dump_dir, kind, per_chunk):
    """Chunk size must not change what gets parsed (record boundaries are robust),
    including label records that contain nested <label> sublabels."""
    path = dump_dir / f"discogs_20261101_{kind}.xml.gz"
    tag, _ = PARSERS[kind]
    raw = gzip.open(path).read()
    expected = raw.count(f"</{tag}>\n".encode()) or raw.count(f"</{tag}>".encode())
    with open_dump(path) as s:
        total = sum(parse_chunk(kind, c)[0] for c in iter_chunks(s, tag, per_chunk, read_size=4096))
    assert total == expected > 0


def test_small_read_size_splits_across_buffers(dump_dir):
    path = dump_dir / "discogs_20261101_labels.xml.gz"
    with open_dump(path) as s:
        ids = []
        for c in iter_chunks(s, "label", 50, read_size=97):
            ids += [r[0] for r in parse_chunk("labels", c)[1]["labels"]]
    assert len(ids) == len(set(ids)) == 300


def test_out_of_range_ints_are_dropped_not_fatal():
    from lxml import etree

    from deadwax.discogs.parse import parse_release

    el = etree.fromstring(
        '<release id="9"><title>T</title><formats><format name="Vinyl" qty="99999999999999999999999"/>'
        '</formats><videos><video src="x" duration="123456789012345678901234567890"><title>v</title>'
        "</video></videos><companies><company><id>99999999999999999999999</id><name>C</name>"
        "</company></companies></release>"
    )
    rows = parse_release(el)
    assert rows["release_formats"][0][3] is None
    assert rows["videos"][0][4] is None
    assert rows["release_companies"][0][1] is None
    assert rows["releases"][0][13] == 1  # vinyl_discs: unknown qty counts as one disc
