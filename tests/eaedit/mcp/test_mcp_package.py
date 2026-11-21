import pytest
import yaml

from eacore.backends.sql import file_hash, load_file
from eacore.diff import diff
from eacore.tablemap import EA_TABLEMAP
from eaedit.errors import EaeditError
from eaedit.mcp.package import apply_changes, commit_with_report, export_changes, export_started
from eaedit.mcp.workspace import Config, Workspace

CORE = "Model::core"
MSG = "Model::core::message"


def _workspace(qea_copy, nafv4_path, tmp_path, name="copy.qea", **kw):
    path = qea_copy(nafv4_path, name)
    return path, Workspace(Config(path, focus=[CORE], out_dir=tmp_path / f"out-{name}", **kw))


def _edit(ws):
    ws.open_session()
    ws.run("create_element", {"package": MSG, "name": "PkgThing"})
    ws.run("create_diagram", {"owner": MSG, "name": "Pkg/Diagram"})


def _same(a, b):
    changes = diff(load_file(a), load_file(b)).without_columns(EA_TABLEMAP.volatile)
    assert changes.is_empty()


def test_export_writes_package_without_touching_model(qea_copy, nafv4_path, tmp_path):
    path, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    before = file_hash(path)
    target = export_changes(ws, "my change/1")
    assert target.name == "my_change_1"
    assert file_hash(path) == before
    for name in ("changes.yaml", "report.md", "check.txt"):
        assert (target / name).is_file()
    assert (target / "diagrams" / "Pkg_Diagram.svg").read_text().lstrip().startswith(("<svg", "<?xml"))
    assert "diagrams/Pkg_Diagram.svg" in (target / "report.md").read_text()
    assert "![Pkg/Diagram](<diagrams/Pkg_Diagram.svg>)" in (target / "report.md").read_text()
    assert "PkgThing" in (target / "report.md").read_text()
    assert ws.session is not None
    with pytest.raises(EaeditError):
        export_changes(ws, "my change/1")
    export_changes(ws, "my change/1", overwrite=True)


def test_export_name_taken_while_generating(qea_copy, nafv4_path, tmp_path):
    """Two exports staged under one name: the one finishing second is refused (unless it overwrites) and leaves
    no staging directory."""
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    first, second = export_started(ws, "pkg"), export_started(ws, "pkg")
    first.finish(first.idl_diffs())
    with pytest.raises(EaeditError, match="already exists"):
        second.finish(second.idl_diffs())
    assert not [p.name for p in ws.config.out_dir.iterdir() if p.name.startswith(".")]
    third = export_started(ws, "pkg", overwrite=True)
    assert third.finish(third.idl_diffs()) == ws.config.out_dir / "pkg"
    assert not [p.name for p in ws.config.out_dir.iterdir() if p.name.startswith(".")]


def test_export_without_changes_and_check_text(qea_copy, nafv4_path, tmp_path):
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    ws.open_session()
    target = export_changes(ws, "empty")
    assert (target / "check.txt").read_text() == "no new issues\n"
    assert not (target / "diagrams").exists()
    assert not list(target.glob("idl*.diff"))


def test_export_replays_to_same_rows_as_direct_commit(qea_copy, nafv4_path, tmp_path):
    direct, ws1 = _workspace(qea_copy, nafv4_path, tmp_path, "direct.qea")
    _edit(ws1)
    package = export_changes(ws1, "pkg")
    ws1.commit()

    via, ws2 = _workspace(qea_copy, nafv4_path, tmp_path, "via.qea")
    result = apply_changes(ws2, package)
    assert (result.resumed, result.total) == (2, 2)
    assert ws2.working_file.is_file()
    ws2.commit()
    _same(direct, via)

    # a plain .yaml path works too
    again, ws3 = _workspace(qea_copy, nafv4_path, tmp_path, "again.qea")
    apply_changes(ws3, package / "changes.yaml")
    ws3.commit()
    _same(direct, again)


def test_apply_refuses_open_session_and_bad_path(qea_copy, nafv4_path, tmp_path):
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    ws.open_session()
    with pytest.raises(EaeditError):
        apply_changes(ws, tmp_path / "nowhere")
    with pytest.raises(EaeditError):
        apply_changes(ws, tmp_path)
    ws.discard()
    with pytest.raises(EaeditError):
        apply_changes(ws, tmp_path / "nowhere")
    assert ws.session is None


def test_commit_with_report_writes_report(qea_copy, nafv4_path, tmp_path):
    path, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    report = commit_with_report(ws)
    assert "PkgThing" in report
    files = list((ws.config.out_dir / "reports").glob("*.md"))
    assert len(files) == 1 and files[0].read_text() == report
    assert ":" not in files[0].name
    assert ws.session is None


def _idl_config(path):
    path.write_text(
        'database_url: "sqlite:///unused.qea"\n'
        'root_packages: ["{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"]\n'
        'template: "idl_just_defs.jinja2"\n'
        'filter_stereotypes: ["lobw"]\n',
        encoding="utf-8",
    )
    return path


def test_export_idl_diff_files(qea_copy, nafv4_path, tmp_path):
    one = _idl_config(tmp_path / "one.yaml")
    two = _idl_config(tmp_path / "two.yaml")
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "a.qea", idl_configs=[one])
    ws.open_session()
    ws.run("add_attribute", {"el": f"{MSG}::Message", "name": "zazolcMember", "type": "int"})
    target = export_changes(ws, "p")
    assert "zazolcMember" in (target / "idl.diff").read_text()
    assert "zazolcMember" in (target / "report.md").read_text()

    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "b.qea", idl_configs=[one, two])
    ws.open_session()
    target = export_changes(ws, "p")
    assert (target / "idl-one.diff").is_file() and (target / "idl-two.diff").is_file()
    assert "see idl-one.diff" in (target / "report.md").read_text()


def test_apply_refuses_when_session_open_and_keeps_it(qea_copy, nafv4_path, tmp_path):
    _, ws1 = _workspace(qea_copy, nafv4_path, tmp_path, "src.qea")
    _edit(ws1)
    package = export_changes(ws1, "pkg")
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "open.qea")
    ws.open_session()
    ws.run("create_element", {"package": MSG, "name": "Keep"})
    session, saved = ws.session, ws.working_file.read_text()
    with pytest.raises(EaeditError, match="already open"):
        apply_changes(ws, package)
    assert ws.session is session and ws.working_file.read_text() == saved


def test_apply_failing_op_is_all_or_nothing(qea_copy, nafv4_path, tmp_path):
    _, ws1 = _workspace(qea_copy, nafv4_path, tmp_path, "src.qea")
    _edit(ws1)
    package = export_changes(ws1, "pkg")
    (package / "changes.yaml").write_text(_break_second((package / "changes.yaml").read_text()))
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "fail.qea")
    with pytest.raises(EaeditError, match="op 2"):
        apply_changes(ws, package)
    assert ws.session is None and not ws.working_file.exists()


def _break_second(text):
    data = yaml.safe_load(text)
    data["ops"][1]["args"]["owner"] = "Model::nowhere"
    return yaml.safe_dump(data)


def test_apply_refuses_with_saved_working_file(qea_copy, nafv4_path, tmp_path):
    _, ws1 = _workspace(qea_copy, nafv4_path, tmp_path, "src.qea")
    _edit(ws1)
    package = export_changes(ws1, "pkg")
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "saved.qea")
    ws.open_session()
    ws.run("create_element", {"package": MSG, "name": "Keep"})
    saved = ws.working_file.read_text()
    ws.session.backend.close()
    ws._session = None
    with pytest.raises(EaeditError, match="saved session"):
        apply_changes(ws, package)
    assert ws.session is None and ws.working_file.read_text() == saved


def test_export_keeps_old_package_when_it_fails(qea_copy, nafv4_path, tmp_path, monkeypatch):
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    ws.open_session()
    target = export_changes(ws, "p")
    (target / "marker").write_text("old")
    import eaedit.mcp.package as package

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(package, "change_report", boom)
    with pytest.raises(RuntimeError):
        export_changes(ws, "p", overwrite=True)
    assert (target / "marker").read_text() == "old"


def test_commit_reports_even_when_report_file_cannot_be_written(qea_copy, nafv4_path, tmp_path):
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    ws.config.out_dir.mkdir(parents=True, exist_ok=True)
    (ws.config.out_dir / "reports").write_text("in the way")
    report = commit_with_report(ws)
    assert "PkgThing" in report and "could not be written" in report
    assert ws.session is None


@pytest.mark.parametrize(
    "name", ["working.yaml", "working.rejected.yaml", "working.rejected-3.yaml", "reports", "REPORTS", ".hidden", "..x"]
)
def test_export_refuses_reserved_names(qea_copy, nafv4_path, tmp_path, name):
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    saved = ws.working_file.read_text()
    with pytest.raises(EaeditError, match="reserved"):
        export_changes(ws, name)
    assert ws.working_file.read_text() == saved and not (ws.config.out_dir / "reports").exists()


def test_apply_keeps_the_change_files_author(qea_copy, nafv4_path, tmp_path):
    _, ws1 = _workspace(qea_copy, nafv4_path, tmp_path, "src.qea", author="alice")
    _edit(ws1)
    package = export_changes(ws1, "pkg")
    _, ws = _workspace(qea_copy, nafv4_path, tmp_path, "dst.qea", author="bob")
    apply_changes(ws, package)
    assert ws.session.get(f"{MSG}::PkgThing")["author"] == "alice"


def test_check_text_is_in_agent_words(qea_copy, nafv4_path, tmp_path, monkeypatch):
    from eacore.integrity import Issue
    from eaedit import Session

    _, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    _edit(ws)
    guid = ws.session.get(f"{MSG}::PkgThing")["guid"]
    key = ws.session.find(guid).key
    message = f"t_object {key} has a bad attr_note"
    monkeypatch.setattr(Session, "_new_issues", lambda self: [Issue("error", "rule-x", None, message)])
    text = (export_changes(ws, "cp") / "check.txt").read_text()
    assert "rule-x" in text and "t_object" not in text and "attr_" not in text


def test_same_second_commits_keep_both_reports(qea_copy, nafv4_path, tmp_path, monkeypatch):
    """Two commits stamped the same second: the second report is ``<stamp>-2.md``, the first is not overwritten."""
    from datetime import datetime

    import eaedit.session

    monkeypatch.setattr(eaedit.session, "_local_clock", lambda timezone: lambda: datetime(2026, 11, 17, 9, 0, 0))
    path, ws = _workspace(qea_copy, nafv4_path, tmp_path)
    reports = []
    for name in ("OneThing", "TwoThing", "ThreeThing"):
        ws.open_session()
        ws.run("create_element", {"package": MSG, "name": name})
        reports.append(commit_with_report(ws))
    out = ws.config.out_dir / "reports"
    names = ["2026-11-17T09-00-00.md", "2026-11-17T09-00-00-2.md", "2026-11-17T09-00-00-3.md"]
    assert sorted(p.name for p in out.glob("*.md")) == sorted(names)
    assert [(out / n).read_text() for n in names] == reports
