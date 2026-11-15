"""``eacore`` commands on an EA XMI 2.1 export."""

import re
from pathlib import Path

from click.testing import CliRunner

from eacore.cli import cli

DATA = Path(__file__).parents[1] / "data"
CORE = DATA / "nafv4-core.xmi"
REIMPORTED = DATA / "nafv4-core-reimported.xmi"


def test_eacore_check_on_xmi_reports_only_references_out_of_the_export():
    result = CliRunner().invoke(cli, ["check", str(CORE)])
    # core's parent is Model, and two connectors end at class Message in package L7: neither is exported
    assert result.output.splitlines() == [
        "error   dangling-reference   attr_end_object_id -> missing t_object:{B2CA2761-3F36-4cf0-BACA-64B20F260AA0}",
        "error   dangling-reference   attr_end_object_id -> missing t_object:{B2CA2761-3F36-4cf0-BACA-64B20F260AA0}",
        "error   dangling-reference   attr_package_id -> missing t_package:{02BAEABD-6A12-4489-BCA3-8D33C05B81DB}",
        "error   dangling-reference   attr_parent_id -> missing t_package:{02BAEABD-6A12-4489-BCA3-8D33C05B81DB}",
        "4 error(s), 0 warning(s)",
    ]
    assert result.exit_code == 1


def test_eacore_textconv_on_xmi():
    result = CliRunner().invoke(cli, ["textconv", str(CORE)])
    assert result.exit_code == 0, result.output
    assert "t_object" in result.output and "ISO timestamp" in result.output


def test_eacore_diff_on_xmi_shows_no_note_changes():
    result = CliRunner().invoke(cli, ["diff", str(CORE), str(REIMPORTED)])
    assert result.exit_code == 0, result.output
    changed = set(re.findall(r"^\s+(attr_\w+):", result.output, re.M))
    # EA's import stamps dates (load and save dates too), fills NULL package columns and stores a
    # connector's display label and VirtualInheritance (as in its own .qea baseline); notes round-trip. It also fills an attribute's
    # NULL Derived/Length/Precision/Scale with 0 (baseline: derived None -> '0'), which its export then writes.
    # Diagrams are read since stage 5: EA's import prepends a SaveTag to each diagram's StyleEx
    assert changed == {
        "attr_styleex",  # t_diagram only, below
        "attr_derived",
        "attr_length",
        "attr_precision",
        "attr_scale",
        "attr_modifieddate",
        "attr_lastloaddate",
        "attr_lastsavedate",
        "attr_batchload",
        "attr_batchsave",
        "attr_tpos",
        "attr_btm_mid_label",
        "attr_virtualinheritance",
    }
    table, seen = None, 0
    for line in result.output.splitlines():
        header = re.match(r"^\s+[~+-] (t_\w+) ", line)
        if header:
            table = header.group(1)
        elif re.match(r"^\s+attr_styleex:", line):
            assert table == "t_diagram", line
            assert "-> 'SaveTag=" in line, line
            seen += 1
    assert seen > 0


def test_eacore_diff_xmi_against_itself_after_note_edit(tmp_path):
    edited = tmp_path / "edited.xmi"
    edited.write_bytes(CORE.read_bytes().replace(b'documentation="ISO timestamp"', b'documentation="ISO 8601"', 1))
    result = CliRunner().invoke(cli, ["diff", str(CORE), str(edited)])
    assert result.exit_code == 0, result.output
    assert "'ISO timestamp'" in result.output and "'ISO 8601'" in result.output


def test_eacore_on_unsupported_xmi_is_a_clean_error(tmp_path):
    bad = tmp_path / "bad.xmi"
    bad.write_text('<?xml version="1.0"?>\n<xmi:XMI xmlns:xmi="http://schema.omg.org/spec/XMI/2.1" xmi:version="2.0"/>')
    result = CliRunner().invoke(cli, ["textconv", str(bad)])
    assert result.exit_code == 1
    assert result.output.startswith("Error: ") and str(bad) in result.output
    assert "Traceback" not in result.output
