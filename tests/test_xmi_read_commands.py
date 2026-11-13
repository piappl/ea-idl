"""Every read-only eaidl command on an EA XMI 2.1 export gives what it gives on the ``.qea``.

The XMI is materialised into a temporary ``.qea`` (``eaidl.xmi_source.materialised``) by one shared
hook in ``setup_command``. Diagrams are not read from XMI until stage 5, so outputs that carry EA
diagrams are compared with the diagram content removed; each such test says what it removes.
"""

import gc
import os
import re
import shutil
import sqlite3
import tempfile
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from click.testing import CliRunner

import eaidl.load
from eaidl.cli import cli
from eaidl.utils import load_config

DATA = Path(__file__).parent / "data"
QEA = "sqlite:///" + (DATA / "nafv4.qea").as_posix()
FIXTURES = ["nafv4-core.xmi", "nafv4-model.xmi"]
WRITE_REFUSAL = "Error: {command} cannot write to an XMI file yet; import-notes is the only XMI write in this version"


@pytest.fixture(autouse=True)
def _quiet_dropped_connectors():
    # the two Abstractions into L7 (outside the core export) are dropped on every read (stage 1 R5)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*dropped .* connector")
        yield


@pytest.fixture(autouse=True)
def _fixed_ext_guid(monkeypatch):
    # eaidl adds a synthetic "ext" package with a random uuid4 GUID on every load (.qea too)
    monkeypatch.setattr(eaidl.load, "uuid", SimpleNamespace(uuid4=lambda: "00000000-0000-0000-0000-00000000e470"))


def _config(tmp_path: Path, database_url: str, name: str, **extra) -> Path:
    """tests/data/config.yaml's settings (root: core, by GUID) with another ``database_url``."""
    settings = yaml.safe_load((DATA / "config.yaml").read_text())
    settings.update(database_url=database_url, **extra)
    path = tmp_path / f"{name}.config.yaml"
    path.write_text(yaml.safe_dump(settings))
    return path


def _xmi(fixture: str) -> str:
    return "xmi://" + (DATA / fixture).as_posix()


def _invoke(*args: str):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output + repr(result.exception)
    return result


def _both(tmp_path: Path, fixture: str, *args: str, **extra) -> tuple:
    """Run one command on the ``.qea`` and on ``fixture``; ``{out}`` in ``args`` becomes a per-run path."""
    results = []
    for name, url in (("qea", QEA), ("xmi", _xmi(fixture))):
        config = _config(tmp_path, url, name, **extra)
        run_args = [a.replace("{out}", str(tmp_path / name)) for a in args]
        results.append(_invoke(run_args[0], "--config", str(config), *run_args[1:]))
    return tuple(results)


#: Annotation lines from class tags whose order differs: eaidl lists a class's t_objectproperties
#: rows without ORDER BY, so annotations follow the .qea's PropertyID order (TemperatureMeasurement:
#: minimum 42, exclusive_maximum 43). The XMI carries no PropertyID (no ea_localid on <tag>) and
#: lists tags by name (exclusive_maximum, isEncapsulated, minimum, URI), so that order is not in the
#: file; the materialised .qea allocates the ids in key (GUID) order.
#: Each entry: the declaration the two swapped lines annotate, then (.qea line, XMI line) per line.
TAG_ORDER_SWAPS = [
    (
        "typedef float TemperatureMeasurement;",
        [("@min(-40)", "@ext::exclusive_maximum(100)"), ("@ext::exclusive_maximum(100)", "@min(-40)")],
    ),
    (
        "typedef octet GUIDBytes;",
        [("@ext::max_items(16)", "@ext::min_items(16)"), ("@ext::min_items(16)", "@ext::max_items(16)")],
    ),
]


@pytest.mark.xfail(
    strict=True,
    reason="tag (annotation) order: the .qea's t_objectproperties row order is not in the XMI (see TAG_ORDER_SWAPS)",
)
@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_idl_parity(tmp_path, fixture):
    qea, xmi = _both(tmp_path, fixture, "run")
    assert "module core" in qea.stdout
    assert xmi.stdout == qea.stdout


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_idl_differs_only_in_tag_order(tmp_path, fixture):
    """Until test_idl_parity passes: exactly the swaps in TAG_ORDER_SWAPS, nothing else."""
    qea, xmi = _both(tmp_path, fixture, "run")
    q, x = qea.stdout.splitlines(), xmi.stdout.splitlines()
    assert len(x) == len(q)
    differing = [i for i, (a, b) in enumerate(zip(q, x)) if a != b]
    swaps = []
    for first, second in zip(differing[::2], differing[1::2]):
        assert second == first + 1  # two adjacent lines swapped
        assert q[second + 1] == x[second + 1]  # the declaration they annotate
        swaps.append((q[second + 1].strip(), [(q[i].strip(), x[i].strip()) for i in (first, second)]))
    assert swaps == TAG_ORDER_SWAPS


def _alpha_rename(text: str, pattern: str) -> str:
    """Rename every ``pattern`` match (an integer-id alias) by order of first appearance."""
    names: dict[str, str] = {}
    return re.sub(pattern, lambda m: names.setdefault(m.group(0), f"<id{len(names)}>"), text)


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_packages_diagram_spellcheck_catalogue_match_qea(tmp_path, fixture):
    for fmt in ("text", "json", "csv"):
        qea, xmi = _both(tmp_path, fixture, "packages", "--format", fmt)
        assert xmi.stdout == qea.stdout
    # PlantUML of package dependencies, built from the loaded model (not an EA diagram). Its aliases
    # are integer Package_IDs (pkg_3), which the materialised .qea reallocates; they are compared
    # up to a consistent renaming.
    qea, xmi = _both(tmp_path, fixture, "diagram")
    assert "pkg_" in qea.stdout
    assert _alpha_rename(xmi.stdout, r"pkg_\d+") == _alpha_rename(qea.stdout, r"pkg_\d+")
    spell = {"spellcheck": {"enabled": True, "check_notes": True, "check_identifiers": True}}
    qea, xmi = _both(tmp_path, fixture, "spellcheck", **spell)
    assert "spelling issue" in qea.stdout
    assert xmi.stdout == qea.stdout
    _both(tmp_path, fixture, "catalogue", "--output", "{out}.catalogue.yaml")
    assert (tmp_path / "xmi.catalogue.yaml").read_text() == (tmp_path / "qea.catalogue.yaml").read_text()


@pytest.fixture
def no_ea_diagrams(monkeypatch):
    """Load no EA diagrams, from either source.

    EA diagrams (t_diagram, t_diagramobjects, t_diagramlinks) are read from XMI only in stage 5, so
    docs and export-model are compared without them: package ``diagrams`` in export-model, and in
    docs the EA diagram tabs and pages of each package (the auto-generated class diagram stays).
    """
    with sqlite3.connect(DATA / "nafv4.qea") as db:
        assert db.execute("SELECT COUNT(*) FROM t_diagram").fetchone()[0] > 0  # not a vacuous exclusion
    monkeypatch.setattr(eaidl.load.ModelParser, "load_package_diagrams", lambda self, package_id: [])


#: Classes of the core export with a generalization or abstraction to a class outside it (L7). The
#: materialised .qea drops those connectors with a warning (stage 1 ruling R5), so export-model on
#: nafv4-core.xmi has no such relation; nafv4-model.xmi has them all.
OUTSIDE_CORE = "b2ca2761-3f36-4cf0-baca-64b20f260aa0"  # L7::Message


def _without_outside(exported: dict) -> dict:
    for package in exported["packages"]:
        for cls in package.get("classes", []):
            if "relations" in cls:
                cls["relations"] = [r for r in cls["relations"] if r.get("target_guid") != OUTSIDE_CORE]
    return exported


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_export_model_matches_qea_without_diagrams(tmp_path, fixture, no_ea_diagrams):
    _both(tmp_path, fixture, "export-model", "--output", "{out}.model.yaml")
    qea = yaml.safe_load((tmp_path / "qea.model.yaml").read_text(encoding="utf-8"))
    xmi = yaml.safe_load((tmp_path / "xmi.model.yaml").read_text(encoding="utf-8"))
    # metadata: the export_date differs by construction; the database_url is the source the user named
    xmi_meta, qea_meta = xmi.pop("metadata"), qea.pop("metadata")
    assert xmi_meta["database_url"] == _xmi(fixture)
    assert qea_meta["database_url"] == QEA
    assert xmi_meta["root_packages"] == qea_meta["root_packages"]
    if fixture == "nafv4-core.xmi":
        assert OUTSIDE_CORE in str(qea)
        qea = _without_outside(qea)
    assert xmi == qea


#: Pages of classes whose annotations come from tags: they list them in tag row order (see
#: TAG_ORDER_LINES), so they are compared line for line up to order.
DOCS_TAG_ORDER_PAGES = {
    "classes/core/common/types/TemperatureMeasurement.html",
    "classes/core/message/GUIDBytes.html",
}
#: "Generated by EA-IDL on <time>" (page footers) and "// Auto-generated on <time>" (search.js)
GENERATED_AT = re.compile(r"(Generated by EA-IDL on|Auto-generated on) \d{4}-\d\d-\d\d \d\d:\d\d:\d\d")


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_docs_match_qea_without_diagrams(tmp_path, fixture, no_ea_diagrams):
    _both(tmp_path, fixture, "docs", "--output", "{out}.docs")
    qea, xmi = tmp_path / "qea.docs", tmp_path / "xmi.docs"
    files = sorted(p.relative_to(qea).as_posix() for p in qea.rglob("*") if p.is_file())
    assert files == sorted(p.relative_to(xmi).as_posix() for p in xmi.rglob("*") if p.is_file())
    differing = set()
    for name in files:
        q = GENERATED_AT.sub(r"\1 <time>", (qea / name).read_text(encoding="utf-8", errors="replace"))
        x = GENERATED_AT.sub(r"\1 <time>", (xmi / name).read_text(encoding="utf-8", errors="replace"))
        if q != x:
            differing.add(name)
            assert sorted(x.splitlines()) == sorted(q.splitlines()), name
    assert differing == DOCS_TAG_ORDER_PAGES


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_export_diagrams_runs_on_xmi(tmp_path, fixture):
    config = _config(tmp_path, _xmi(fixture), "xmi")
    result = _invoke("export-diagrams", "--config", str(config), "--output", str(tmp_path / "diagrams"))
    # no t_diagram rows are read from XMI before stage 5
    assert "No diagrams found." in result.output


class _ProbeTemporaryDirectory(tempfile.TemporaryDirectory):
    """Records, at cleanup, every file this process still has open inside the directory."""

    open_at_exit: list[list[str]] = []

    def __exit__(self, *exc):
        opened = []
        for fd in Path("/proc/self/fd").iterdir():
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith(self.name):
                opened.append(target)
        type(self).open_at_exit.append(opened)
        return super().__exit__(*exc)


@pytest.mark.parametrize(
    "args",
    [
        ["run"],
        ["diagram"],
        ["packages"],
        ["docs", "--output", "{out}.docs"],
        ["export-model", "--output", "{out}.model.yaml"],
        ["export-model", "--output", "{out}.model.md", "--format", "markdown"],
        ["export-diagrams", "--output", "{out}.diagrams"],
        ["spellcheck"],
    ],
    ids=lambda args: "-".join(a for a in args if not a.startswith("{")),
)
def test_temp_qea_is_released_and_removed(tmp_path, monkeypatch, args):
    """Nothing the command opened holds the temporary .qea when it is removed (Windows could not)."""
    import eaidl.xmi_source

    if not Path("/proc/self/fd").is_dir():
        pytest.skip("needs /proc/self/fd")
    _ProbeTemporaryDirectory.open_at_exit = []
    monkeypatch.setattr(eaidl.xmi_source.tempfile, "TemporaryDirectory", _ProbeTemporaryDirectory)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    config = _config(tmp_path, _xmi("nafv4-core.xmi"), "xmi", spellcheck={"enabled": True})
    gc.disable()  # a handle left open must not be closed by a collection before the probe looks
    try:
        _invoke(args[0], "--config", str(config), *[a.replace("{out}", str(tmp_path / "xmi")) for a in args[1:]])
    finally:
        gc.enable()
    assert _ProbeTemporaryDirectory.open_at_exit == [[]]
    assert list((tmp_path / "tmp").iterdir()) == []


def test_export_html_releases_the_database(tmp_path):
    """export_html's own engine is disposed (its session queries EA diagrams).

    On XMI there are no EA diagrams before stage 5, so the session never connects and the probe
    above cannot see this; a .qea copy shows it.
    """
    from eaidl.html_export import export_html
    from eaidl.tree_utils import collect_packages

    if not Path("/proc/self/fd").is_dir():
        pytest.skip("needs /proc/self/fd")
    qea = tmp_path / "model.qea"
    shutil.copyfile(DATA / "nafv4.qea", qea)
    config = load_config(str(DATA / "config.yaml")).model_copy(update={"database_url": f"sqlite:///{qea.as_posix()}"})
    parser = eaidl.load.ModelParser(config)
    try:
        model = parser.load()
    finally:
        parser.close()
    assert any(p.diagrams for p in collect_packages(model))  # the session is used
    gc.disable()  # an unreleased connection otherwise closes whenever a collection happens to run
    try:
        export_html(config, model, tmp_path / "docs")
        held = _open_files()
    finally:
        gc.enable()
    assert os.path.realpath(qea) not in held, held  # other tests may hold other .qea files


def test_model_parser_releases_the_database_when_validation_fails(tmp_path, monkeypatch):
    if not Path("/proc/self/fd").is_dir():
        pytest.skip("needs /proc/self/fd")
    qea = tmp_path / "model.qea"
    shutil.copyfile(DATA / "nafv4.qea", qea)
    config = load_config(str(DATA / "config.yaml")).model_copy(update={"database_url": f"sqlite:///{qea.as_posix()}"})

    def fail(self):
        raise ValueError("schema check failed")

    monkeypatch.setattr(eaidl.load.ModelParser, "_validate_database_schema", fail)
    gc.disable()  # see test_export_html_releases_the_database
    try:
        with pytest.raises(ValueError, match="schema check failed"):
            eaidl.load.ModelParser(config)
        held = _open_files()
    finally:
        gc.enable()
    assert os.path.realpath(qea) not in held, held  # other tests may hold other .qea files


def _open_files() -> list[str]:
    held = []
    for fd in Path("/proc/self/fd").iterdir():
        try:
            held.append(os.readlink(fd))
        except OSError:
            continue
    return held


def test_docs_and_export_model_smoke_on_whole_model(tmp_path):
    """Unpatched (EA diagram loading included) docs and export-model runs on nafv4-model.xmi."""
    url = _xmi("nafv4-model.xmi")
    config = _config(tmp_path, url, "xmi")
    _invoke("docs", "--config", str(config), "--output", str(tmp_path / "docs"))
    assert (tmp_path / "docs" / "index.html").is_file()
    _invoke("export-model", "--config", str(config), "--output", str(tmp_path / "model.yaml"))
    exported = yaml.safe_load((tmp_path / "model.yaml").read_text(encoding="utf-8"))
    assert exported["metadata"]["database_url"] == url
    assert exported["packages"]
    _invoke("export-model", "--config", str(config), "--output", str(tmp_path / "model.md"), "--format", "markdown")
    assert f"> Exported from `{url}` on " in (tmp_path / "model.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "args",
    [
        ["change", "--check-enum-prefixes"],
        ["change", "--fix-enum-prefixes", "--no-dry-run"],
        ["import-schema", "--schema", str(DATA / "cql2.json")],
    ],
    ids=["change-check", "change-fix", "import-schema"],
)
def test_write_commands_refuse_xmi(tmp_path, args):
    xmi = tmp_path / "core.xmi"
    shutil.copyfile(DATA / "nafv4-core.xmi", xmi)
    config = _config(tmp_path, f"xmi://{xmi.as_posix()}", "xmi")
    result = CliRunner().invoke(cli, [args[0], "--config", str(config), *args[1:]])
    assert result.exit_code == 1, result.output
    assert WRITE_REFUSAL.format(command=args[0]) in result.output
    assert xmi.read_bytes() == (DATA / "nafv4-core.xmi").read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["core.xmi", "xmi.config.yaml"]


def _fail_materialise(error: Exception):
    def fail(*args, **kwargs):
        raise error

    return fail


@pytest.mark.parametrize("command", ["packages", "export-notes"])
@pytest.mark.parametrize(
    "error",
    ["unsupported", "dangling", "unresolved"],
)
def test_eacore_errors_reach_the_user_as_a_message(tmp_path, monkeypatch, command, error):
    """An XMI eacore cannot read (or write into the temporary .qea) is a one-line error naming the
    file, not a traceback, for read commands (setup_command) and the notes commands alike."""
    import eaidl.xmi_source
    from eacore.translate import UnresolvedReferenceError
    from eacore.xmi.materialise import DanglingReferenceError

    xmi = tmp_path / "odd.xmi"
    if error == "unsupported":
        xmi.write_bytes(b"<?xml version='1.0' encoding='windows-1252' ?>\n<notxmi/>")
    else:
        shutil.copyfile(DATA / "nafv4-core.xmi", xmi)
        raised = {
            "dangling": DanglingReferenceError("t_attribute {A}.attr_object_id refers to t_object {B}"),
            "unresolved": UnresolvedReferenceError("no row for t_connector {C}"),
        }[error]
        monkeypatch.setattr(eaidl.xmi_source, "materialise", _fail_materialise(raised))
    config = _config(tmp_path, f"xmi://{xmi.as_posix()}", "xmi")
    extra = ["--output", str(tmp_path / "notes.yaml")] if command == "export-notes" else []
    result = CliRunner().invoke(cli, [command, "--config", str(config), *extra])
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.output.startswith("Error: ") and str(xmi) in result.output
    assert "Traceback" not in result.output


#: t_object / t_attribute / t_connector columns eaidl's ModelParser reads, built by grepping
#: src/eaidl/load.py for ``<row>.attr_*`` (rows of those tables under any variable name: t_object,
#: note_obj, enum_obj, destination, …). Keep it in step with load.py; the test below greps load.py
#: for directly qualified uses (``t_connector.attr_x``, ``TObject.attr_x``) to catch additions.
EAIDL_READS = {
    "t_object": {
        "attr_abstract",
        "attr_ea_guid",
        "attr_genlinks",
        "attr_name",
        "attr_note",
        "attr_object_id",
        "attr_object_type",
        "attr_package_id",
        "attr_stereotype",
    },
    "t_attribute": {
        "attr_default",
        "attr_ea_guid",
        "attr_iscollection",
        "attr_isordered",
        "attr_isstatic",
        "attr_lowerbound",
        "attr_name",
        "attr_notes",
        "attr_object_id",
        "attr_pos",
        "attr_type",
        "attr_upperbound",
    },
    "t_connector": {
        "attr_connector_id",
        "attr_connector_type",
        "attr_destaccess",
        "attr_destcard",
        "attr_destcontainment",
        "attr_destelement",
        "attr_destisordered",
        "attr_destqualifier",
        "attr_destrole",
        "attr_destrolenote",
        "attr_destroletype",
        "attr_direction",
        "attr_end_object_id",
        "attr_sourceaccess",
        "attr_sourcecard",
        "attr_sourcecontainment",
        "attr_sourceelement",
        "attr_sourceisaggregate",
        "attr_sourceisordered",
        "attr_sourcequalifier",
        "attr_sourcerole",
        "attr_sourcerolenote",
        "attr_sourceroletype",
        "attr_start_object_id",
        "attr_stereotype",
        "attr_subtype",
    },
}
#: Integer row ids: not read from the XMI; materialise allocates them (records are keyed by GUID).
ROW_IDS = {("t_object", "attr_object_id"), ("t_connector", "attr_connector_id")}
#: Columns eaidl reads that the XMI reader does not, each with why that is not yet a parity gap.
#: Listed in XMI.md as not yet verified against an EA export: the parity harness cannot see them.
_NO_SAMPLE = "NULL in every nafv4.qea connector and nothing in either fixture: not yet verified against an EA export"
UNVERIFIED: dict[tuple[str, str], str] = {
    ("t_connector", "attr_sourcecard"): _NO_SAMPLE,
    ("t_connector", "attr_destcard"): _NO_SAMPLE,
    ("t_connector", "attr_sourceelement"): _NO_SAMPLE,
    ("t_connector", "attr_destelement"): _NO_SAMPLE,
    ("t_connector", "attr_sourcequalifier"): _NO_SAMPLE,
    ("t_connector", "attr_destqualifier"): _NO_SAMPLE,
    ("t_connector", "attr_sourcerolenote"): _NO_SAMPLE,
    ("t_connector", "attr_destrolenote"): _NO_SAMPLE,
    ("t_connector", "attr_sourceroletype"): _NO_SAMPLE,
    ("t_connector", "attr_destroletype"): _NO_SAMPLE,
}


def test_columns_eaidl_reads_are_read_from_xmi_or_listed():
    """Every column eaidl's ModelParser reads is read by the XMI reader (it occurs in some record of
    either fixture), is a row id, or is listed in UNVERIFIED with a reason (see XMI.md)."""
    from eacore.backends import XmiBackend

    read: dict[str, set[str]] = {table: set() for table in EAIDL_READS}
    for fixture in FIXTURES:
        records = XmiBackend.for_file(DATA / fixture).load()
        for table in EAIDL_READS:
            for record in records.records(table):
                read[table].update(record.values)
    missing = sorted(
        (table, column)
        for table, columns in EAIDL_READS.items()
        for column in columns
        if column not in read[table] and (table, column) not in ROW_IDS and (table, column) not in UNVERIFIED
    )
    assert missing == []
    stale = sorted(key for key in UNVERIFIED if key[1] in read[key[0]])
    assert stale == [], "now read from the XMI: remove from UNVERIFIED and the XMI.md caveat"
    assert all(reason for reason in UNVERIFIED.values())


def test_eaidl_reads_list_is_complete():
    """Directly qualified column uses in load.py are all in EAIDL_READS (the list is a grep of it)."""
    source = (Path(eaidl.load.__file__)).read_text(encoding="utf-8")
    tables = {"t_object": "TObject", "t_attribute": "TAttribute", "t_connector": "TConnector"}
    for table, cls in tables.items():
        used = set(re.findall(rf"\b(?:{table}|{cls})\.(attr_\w+)", source))
        assert used and used <= EAIDL_READS[table], sorted(used - EAIDL_READS[table])
