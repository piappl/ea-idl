from pathlib import Path

import pytest

from eacore.xmi.document import UnsupportedXmiError, open_xmi

FIXTURE = Path(__file__).parents[2] / "data" / "nafv4-core.xmi"


def test_open_fixture():
    doc = open_xmi(FIXTURE)
    assert doc.info.xmi_version == "2.1"
    assert doc.info.status == "verified"
    assert doc.encoding == "windows-1252"
    assert len(doc.tags) == len(doc.elements)
    assert doc.elements[0].tag.endswith("XMI")


def test_rejects_xmi_11(tmp_path):
    p = tmp_path / "old.xmi"
    p.write_text('<XMI xmi.version="1.1"><XMI.header/></XMI>', encoding="utf-8")
    with pytest.raises(UnsupportedXmiError):
        open_xmi(p)


def _with_id(tmp_path, exporter_id):
    text = FIXTURE.read_bytes().replace(b'exporterID="1628"', f'exporterID="{exporter_id}"'.encode())
    p = tmp_path / "x.xmi"
    p.write_bytes(text)
    return open_xmi(p)


def test_ea15_is_provisional(tmp_path):
    assert _with_id(tmp_path, "1560").info.status == "provisional"


def test_unknown_exporter(tmp_path):
    assert _with_id(tmp_path, "9999").info.status == "unknown"


def test_bom_and_missing_declaration(tmp_path):
    p = tmp_path / "u.xmi"
    p.write_bytes(
        b'\xef\xbb\xbf<xmi:XMI xmlns:xmi="http://schema.omg.org/spec/XMI/2.1" xmi:version="2.1"'
        b' xmlns:uml="http://schema.omg.org/spec/UML/2.1">'
        b'<xmi:Documentation exporter="Enterprise Architect" exporterVersion="6.5" exporterID="1628"/></xmi:XMI>'
    )
    doc = open_xmi(p)
    assert doc.encoding == "utf-8"
    assert doc.raw.startswith(b"\xef\xbb\xbf")
    assert doc.text.startswith("<xmi:XMI")
    assert doc.info.status == "verified"
