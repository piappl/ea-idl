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


def test_close_end_and_parent():
    path = Path(__file__).parents[2] / "data" / "nafv4-probe4-after.xmi"
    text = path.read_bytes().decode("windows-1252")
    tags = scan_tags(text)
    zeta = next(
        t
        for t in tags
        if t.name == "element" and t.attrs.get("name") and text[t.attrs["name"].start :].startswith('Zeta"')
    )
    tags_tag = next(t for t in tags if t.parent == zeta.index and t.name == "tags")
    assert text[tags_tag.close_end - len("</tags>") : tags_tag.close_end] == "</tags>"
    assert text[tags_tag.start : tags_tag.end] == "<tags>"
    assert tags_tag.depth == zeta.depth + 1
    assert tags[0].parent is None and tags[0].depth == 0


def test_close_end_of_empty_element_and_nesting():
    text = '<a><b x="1"/><c><d/></c></a>'
    a, b, c, d = scan_tags(text)
    assert text[b.start : b.close_end] == '<b x="1"/>'
    assert text[c.start : c.close_end] == "<c><d/></c>"
    assert text[a.start : a.close_end] == text
    assert (b.parent, d.parent, d.depth) == (0, 2, 2)
