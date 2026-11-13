from pathlib import Path
from xml.etree import ElementTree

from eacore.xmi.scan import scan_tags

FIXTURE = Path(__file__).parents[2] / "data" / "nafv4-core.xmi"


def test_spans_point_at_values():
    text = '<a x="1" y=\'two\'><b z="&amp;"/></a>'
    tags = scan_tags(text)
    assert [t.name for t in tags] == ["a", "b"]
    y = tags[0].attrs["y"]
    assert text[y.start : y.end] == "two"
    z = tags[1].attrs["z"]
    assert text[z.start : z.end] == "&amp;"
    assert tags[1].self_closing and not tags[0].self_closing
    assert text[tags[0].start : tags[0].end] == "<a x=\"1\" y='two'>"
    assert [t.index for t in tags] == [0, 1]


def test_skips_comments_and_cdata():
    text = '<?xml version="1.0"?><!DOCTYPE r><r><!-- <x a="1"/> --><![CDATA[<y/>]]><z q="1 > 2"/></r>'
    assert [t.name for t in scan_tags(text)] == ["r", "z"]
    assert text[scan_tags(text)[1].attrs["q"].start :][:5] == "1 > 2"


def test_matches_elementtree_order():
    raw = FIXTURE.read_bytes()
    text = raw.decode("windows-1252")
    root = ElementTree.fromstring(raw)
    expected = [e.tag.rsplit("}", 1)[-1] for e in root.iter() if isinstance(e.tag, str)]
    tags = scan_tags(text)
    assert [t.name.rsplit(":", 1)[-1] for t in tags] == expected
    xmi_version = next(t for t in tags if t.name == "xmi:XMI").attrs["xmi:version"]
    assert text[xmi_version.start : xmi_version.end] == "2.1"
