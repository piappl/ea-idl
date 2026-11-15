"""open_xmi recognises every format EA16 exports: XMI/UML versions, type-11 options, refused formats."""

import re
from pathlib import Path

import pytest

from eacore.xmi.document import UnsupportedXmiError, open_xmi

TYPE_11 = Path(__file__).parents[2] / "data" / "nafv4-probe5-after.xmi"


@pytest.mark.parametrize(
    "name, xmi, uml",
    [
        ("t10-uml20", "2.1", "2.0"),
        ("t12-uml211", "2.1", "2.1.1"),
        ("t15-uml23", "2.1", "2.3"),
        ("t16-xmi24", "2.4", "2.4"),
        ("t17-xmi241", "2.4.1", "2.4.1"),
        ("t22-xmi25", "2.5", "2.5"),
        ("t25-xmi251", "2.5", "2.5.1"),
    ],
)
def test_versions(xmi_format, name, xmi, uml):
    info = open_xmi(xmi_format(name)).info
    assert (info.xmi_version, info.uml_version, info.options) == (xmi, uml, frozenset())


def test_type_11():
    info = open_xmi(TYPE_11).info
    assert (info.xmi_version, info.uml_version, info.options) == ("2.1", "2.1", frozenset())


@pytest.mark.parametrize(
    "name, options",
    [
        ("t11-nodiagrams", {"no-diagrams"}),
        ("t11-stubs", {"stubs"}),
        ("t11-noext", {"no-extensions"}),
        ("t11-unformatted", set()),
        ("t11-png", set()),
    ],
)
def test_options(xmi_format, name, options):
    assert open_xmi(xmi_format(name)).info.options == frozenset(options)


@pytest.mark.parametrize(
    "name, named",
    [
        ("t00-xmi11", "XMI 1.1"),
        ("t01-rose", "XMI 1.1 for Rose"),
        ("t02-xmi10", "XMI 1.0"),
        ("t04-xmi12", "XMI 1.2"),
        ("t09-mof", "XMI 1.2"),
        ("t20-bpmn", "BPMN 2.0"),
        ("t21-xpdl", "XPDL"),
        ("t24-native", "EA native XML"),
    ],
)
def test_refused_formats(xmi_format, name, named):
    with pytest.raises(UnsupportedXmiError, match=re.escape(f"{named} is not supported")) as exc:
        open_xmi(xmi_format(name))
    assert "export the package as XMI 2.1" in str(exc.value)


def test_plain_xmi_11_is_not_named_for_rose(xmi_format):
    with pytest.raises(UnsupportedXmiError) as exc:
        open_xmi(xmi_format("t00-xmi11"))
    assert "Rose" not in str(exc.value)


def test_unknown_uml_namespace_refused(tmp_path):
    # the type-11 fixture with its UML namespace replaced by one EA has not been seen to write
    path = tmp_path / "future.xmi"
    path.write_bytes(
        TYPE_11.read_bytes().replace(
            b'xmlns:uml="http://schema.omg.org/spec/UML/2.1"',
            b'xmlns:uml="http://www.omg.org/spec/UML/20991231"',
            1,
        )
    )
    with pytest.raises(UnsupportedXmiError, match="http://www.omg.org/spec/UML/20991231"):
        open_xmi(path)
