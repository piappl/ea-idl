"""eaedit-mcp on an EA XMI 2.1 export: sessions, commits, IDL diffs and the preview's unwritable changes."""

import shutil
from datetime import datetime
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eaedit import Session
from eaedit.mcp.idl import idl_diff
from eaedit.mcp.report import change_report
from eaedit.mcp.server import parse_config
from eaedit.mcp.workspace import Config, Workspace

XMI = Path(__file__).resolve().parents[2] / "data" / "nafv4-probe-core.xmi"
FIXED = datetime(2026, 11, 14, 9, 30, 0)
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"  # package probe
MESSAGE = "{308FD88F-3514-4a20-942B-5CF2F35B042F}"  # struct core::message::Message (no attribute is typed by it)


@pytest.fixture
def xmi(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(XMI, path)
    return path


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        'database_url: "sqlite:///unused.qea"\n'
        'root_packages: ["{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"]\n'
        'template: "idl_just_defs.jinja2"\n',
        encoding="utf-8",
    )
    return path


def test_open_session_and_commit_on_xmi(xmi, tmp_path):
    ws = Workspace(Config(xmi, out_dir=tmp_path / "out"))
    assert ws.snapshot().get(ALPHA)["name"] == "Alpha"
    ws.open_session(policy="off")
    ws.run("update_element", {"el": ALPHA, "name": "Alpha2"})
    ws.commit()
    ws.close()
    assert XmiBackend(xmi).load().get("t_object", ALPHA).values["attr_name"] == "Alpha2"


def test_idl_diff_on_xmi(xmi, config):
    session = Session.open(xmi, policy="off", clock=lambda: FIXED)
    session.update_element(MESSAGE, name="Envelope")
    result = idl_diff(session, config)
    assert result.error is None, result.error
    lines = result.diff.splitlines()
    assert any(line.startswith("-") and "Message" in line for line in lines)
    assert any(line.startswith("+") and "Envelope" in line for line in lines)
    session.backend.close()


def test_preview_reports_unwritable(xmi):
    session = Session.open(xmi, policy="off", clock=lambda: FIXED)
    session.create_element(PROBE, "Act", type="Activity")
    text = change_report(session, title="Preview")
    assert "## Unwritable" in text
    assert "into XMI: a element of type Activity is not observed in EA" in text
    session.backend.close()


def test_preview_carries_provisional_warning(xmi):
    xmi.write_bytes(xmi.read_bytes().replace(b'exporterID="1628"', b'exporterID="1555"', 1))
    session = Session.open(xmi, policy="off", clock=lambda: FIXED)
    session.update_element(ALPHA, name="Alpha2")
    text = change_report(session, title="Preview")
    assert "provisional-exporter: EA15 exporter (build 1555) is provisional" in text
    assert "## Unwritable" not in text
    session.backend.close()


def test_allow_unverified_reaches_the_session(xmi, tmp_path):
    xmi.write_bytes(xmi.read_bytes().replace(b'exporterID="1628"', b'exporterID="9999"', 1))
    for allowed in (False, True):
        ws = Workspace(Config(xmi, out_dir=tmp_path / f"out{allowed}", allow_unverified=allowed))
        ws.open_session(policy="off")
        ws.run("update_element", {"el": ALPHA, "name": f"Alpha{allowed}"})
        if allowed:
            ws.commit()
            assert (
                XmiBackend(xmi, allow_unverified=True).load().get("t_object", ALPHA).values["attr_name"] == "AlphaTrue"
            )
        else:
            with pytest.raises(XmiPatchError, match="not verified"):
                ws.commit()
            ws.discard()
        ws.close()


def test_allow_unverified_option_and_environment(xmi):
    assert not parse_config([str(xmi)], {}).config.allow_unverified
    assert parse_config([str(xmi), "--allow-unverified"], {}).config.allow_unverified
    assert parse_config([str(xmi)], {"EAEDIT_MCP_ALLOW_UNVERIFIED": "yes"}).config.allow_unverified


def test_mcp_commit_of_unwritable_change_is_a_plain_error(xmi, tmp_path):
    """A refused XMI commit replies like the other expected refusals: `error: …`, no exception class name."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.client import Client

    from eaedit.mcp.server import build_server

    before = xmi.read_bytes()
    workspace = Workspace(Config(xmi, out_dir=tmp_path / "out"))

    async def go():
        out = []
        async with Client(build_server(workspace)) as client:
            for name, args in [
                ("open_session", {"policy": "off"}),
                ("edit", {"op": "create_element", "args": {"package": PROBE, "name": "Act", "type": "Activity"}}),
                ("commit", {}),
            ]:
                result = await client.call_tool(name, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
        return out

    (_, opened), (_, edited), (is_error, text) = asyncio.run(go())
    assert edited.startswith("ok"), edited
    assert is_error, text
    assert text.startswith("error: "), text
    assert "XmiPatchError" not in text
    assert "not observed in EA" in text
    assert xmi.read_bytes() == before


def test_mcp_structural_edit_on_xmi(tmp_path):
    """One create plus commit through the tool layer writes a new class into the XMI."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.client import Client

    from eaedit.mcp.server import build_server

    path = tmp_path / "model.xmi"
    shutil.copyfile(Path(XMI).parent / "nafv4-probe4-before.xmi", path)
    workspace = Workspace(Config(path, out_dir=tmp_path / "out"))
    guid = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"

    async def go():
        out = []
        async with Client(build_server(workspace)) as client:
            for name, args in [
                ("open_session", {"policy": "off"}),
                ("edit", {"op": "create_element", "args": {"package": PROBE, "name": "Fresh", "guid": guid}}),
                ("commit", {}),
            ]:
                result = await client.call_tool(name, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
        return out

    results = asyncio.run(go())
    assert not any(error for error, _ in results), results
    assert XmiBackend(path).load().get("t_object", guid).values["attr_name"] == "Fresh"


def test_mcp_diagram_edit_on_xmi(tmp_path):
    """A diagram op through the tool layer (Alpha moved on probe 5's canvas) commits into the XMI."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.client import Client

    from eacore.records import Ref
    from eaedit.mcp.server import build_server

    path = tmp_path / "model.xmi"
    shutil.copyfile(Path(XMI).parent / "nafv4-probe5-before.xmi", path)
    workspace = Workspace(Config(path, out_dir=tmp_path / "out"))
    canvas = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"

    async def go():
        out = []
        async with Client(build_server(workspace)) as client:
            for name, args in [
                ("open_session", {"policy": "off"}),
                (
                    "edit",
                    {"op": "set_bounds", "args": {"diagram": canvas, "element": ALPHA, "rect": [80, 50, 230, 120]}},
                ),
                ("commit", {}),
            ]:
                result = await client.call_tool(name, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
        return out

    results = asyncio.run(go())
    assert not any(error for error, _ in results), results
    (alpha,) = [
        r.values
        for r in XmiBackend(path).load().records("t_diagramobjects")
        if r.values["attr_diagram_id"] == Ref("t_diagram", canvas)
        and r.values["attr_object_id"] == Ref("t_object", ALPHA)
    ]
    assert (alpha["attr_rectleft"], alpha["attr_rectright"]) == (80, 230)


def test_preview_carries_format_warning(xmi_format):
    path = xmi_format("t11-nodiagrams")
    session = Session.open(path, policy="off", clock=lambda: FIXED)
    session.update_element("{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}", notes="ISO 8601 timestamp")  # class Time
    text = change_report(session, title="Preview")
    assert "xmi-format: this export has no diagrams" in text
    assert "## Unwritable" not in text
    session.backend.close()


NOEXT = "this export was made without EA's extensions"


def test_mcp_names_a_lossy_export_before_preview(xmi_format, xmi, config, tmp_path):
    """open_model, session_status and idl carry an export's format warning, before any preview."""
    pytest.importorskip("mcp")
    import asyncio

    from mcp.client import Client

    from eaedit.mcp.models import Models
    from eaedit.mcp.server import build_server

    noext = xmi_format("t11-noext")
    models = Models.of(Workspace(Config(xmi, out_dir=tmp_path / "out")))

    async def go():
        async with Client(build_server(models)) as client:
            out = []
            for name, args in [
                ("open_model", {"path": str(noext), "name": "noext", "idl_configs": [str(config)]}),
                ("session_status", {"model": "noext"}),
                ("idl", {"model": "noext"}),
                ("open_session", {"model": "noext", "policy": "off"}),
                ("session_status", {"model": "noext"}),
                ("session_status", {}),
            ]:
                result = await client.call_tool(name, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
            return out

    results = asyncio.run(go())
    (_, opened), (_, status), (idl_failed, idl), _, (_, open_status), (_, default_status) = results
    assert not any(err for err, _ in results[:2] + results[3:]), results
    for text in (opened, status, idl, open_status):
        assert f"warning xmi-format: {NOEXT}" in text, text
    # eaidl cannot generate from this export (a diagram's package is missing); the error still names the format
    assert idl_failed and idl.startswith("error: config.yaml: eaidl failed: DanglingReferenceError")
    assert "xmi-format" not in default_status  # the full 2.1 export warns of nothing


def test_mcp_idl_prepends_the_format_warning(xmi_format, config, tmp_path):
    """IDL eaidl does generate from a lossy export comes after the export's format warnings."""
    pytest.importorskip("mcp")
    import asyncio

    from mcp.client import Client

    from eaedit.mcp.models import Models
    from eaedit.mcp.server import build_server

    nodiagrams = xmi_format("t11-nodiagrams")
    models = Models.of(Workspace(Config(nodiagrams, out_dir=tmp_path / "out", idl_configs=[config])))

    async def go():
        async with Client(build_server(models)) as client:
            result = await client.call_tool("idl", {})
            return result.is_error, "\n".join(c.text for c in result.content)

    failed, text = asyncio.run(go())
    assert not failed, text
    first, second = text.split("\n")[:2]
    assert first.startswith("warning xmi-format: this export has no diagrams")
    assert second == "" and "IDL (config.yaml):" in text
