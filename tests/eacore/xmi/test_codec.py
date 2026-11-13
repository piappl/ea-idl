from pathlib import Path

from eacore.xmi.codec import decode_attr, encode_attr, note_from_xmi, note_to_xmi
from eacore.xmi.document import open_xmi

FIXTURE = Path(__file__).parents[2] / "data" / "nafv4-core.xmi"


def test_codec_roundtrips_every_fixture_attribute():
    doc = open_xmi(FIXTURE)
    checked = 0
    for tag in doc.tags:
        for span in tag.attrs.values():
            raw = doc.text[span.start : span.end]
            assert encode_attr(decode_attr(raw), doc.encoding) == raw
            checked += 1
    assert checked > 100


def test_non_encodable_char_becomes_char_ref():
    assert encode_attr("zażółć", "windows-1252") == "za&#x17C;ó&#x142;&#x107;"


def test_decode_and_escapes():
    assert decode_attr("a&lt;b&gt;&amp;&quot;&#xA;&#x9;&#380;") == 'a<b>&"\n\tż'
    assert encode_attr('<>&"\n\t', "utf-8") == "&lt;&gt;&amp;&quot;&#xA;&#x9;"


def test_note_newlines():
    assert note_from_xmi("a\nb") == "a\r\nb"
    assert note_to_xmi("a\r\nb") == "a\nb"
