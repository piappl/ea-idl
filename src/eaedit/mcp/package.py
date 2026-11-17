"""Change packages: a reviewable directory of what a session would change, and the way back in.

``export_changes`` writes the package without touching the model; ``apply_changes`` replays its change file into a
new session; ``commit_with_report`` commits and keeps the report.
"""

from __future__ import annotations

import itertools
import re
import shutil
import tempfile
from pathlib import Path

from eaedit import changefile
from eaedit.diagrams.svg import export_svg
from eaedit.errors import EaeditError
from eaedit.mcp.idl import PreparedDiffs, idl_diff
from eaedit.mcp.report import change_report, diagram_file_stems, with_idl
from eaedit.mcp.words import agent_words
from eaedit.mcp.workspace import CHANGES_FILE, REJECTED_FILE, REJECTED_N, WORKING_FILE, OpenResult, Workspace

REPORTS_DIR = "reports"
#: Comment files a review of the package left beside its change file (``<change file stem>.comments.yaml``).
COMMENTS_GLOB = "*.comments.yaml"
#: The server's own files in the output directory: no change package may take their place.
_RESERVED = {WORKING_FILE, REJECTED_FILE, REPORTS_DIR}
#: The rejected logs of later partial resumes (``REJECTED_N``).
_RESERVED_N = re.compile(re.escape(REJECTED_N).replace(r"\{n\}", r"\d+"))


def _reserved(name: str) -> bool:
    return name.lower() in _RESERVED or _RESERVED_N.fullmatch(name.lower()) is not None


def _safe_name(name: str) -> str:
    if name.strip().startswith(".") or _reserved(name.strip()):
        raise EaeditError(f"{name!r} is reserved for the server's own files; pick another name")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name).strip(".")
    if not safe:
        raise EaeditError("give the change package a name")
    if _reserved(safe):
        raise EaeditError(f"{name!r} is reserved for the server's own files; pick another name")
    return safe


def _check_text(session, preview) -> str:
    rs = (session.working, session.original)
    lines = [f"{i.severity} {i.rule}: {agent_words(i.message, *rs)}" for i in preview.new_issues]
    lines += [f"warning {agent_words(str(w), *rs)}" for w in preview.warnings]
    return "\n".join(lines) + "\n" if lines else "no new issues\n"


def _stems(configs: list[Path]) -> list[str]:
    """Each config's name in a report and its diff files: its stem, a stem used twice getting a number."""
    stems: list[str] = []
    for path in configs:
        stem, count = path.stem, 1
        while stem in stems:
            count += 1
            stem = f"{path.stem}-{count}"
        stems.append(stem)
    return stems


def _idl_diffs(session, configs: list[Path]) -> dict[str, str]:
    """Config stem (``_stems``) -> diff text."""
    return {stem: idl_diff(session, path).text() for stem, path in zip(_stems(configs), configs, strict=True)}


def _write_new(directory: Path, stem: str, text: str) -> Path:
    """Write ``text`` to a file of its own in ``directory``: ``<stem>.md``, else ``<stem>-2.md``, and so on. Each is
    created exclusively, so no other writer's file is taken between the check and the write."""
    count = 1
    while True:
        path = directory / (f"{stem}.md" if count == 1 else f"{stem}-{count}.md")
        try:
            with path.open("x", encoding="utf-8") as out:
                out.write(text)
            return path
        except FileExistsError:
            count += 1


def export_changes(workspace: Workspace, name: str, overwrite: bool = False) -> Path:
    session = workspace.require_session()
    out_dir = workspace.config.out_dir
    target = out_dir / _safe_name(name)
    if target.exists() and not overwrite:
        raise EaeditError(f"{target.name} already exists; pick another name or pass overwrite=True")
    # Everything is computed and written beside the target first, so a failure leaves an old package intact.
    preview = session.preview(render=False)
    stems = diagram_file_stems(session, preview.changes)
    diffs = _idl_diffs(session, workspace.config.idl_configs)
    separate = len(diffs) > 1  # one config: its diff is embedded in the report, and also written as idl.diff
    report = change_report(session, diagrams_dir="diagrams", idl_diffs=diffs or None, idl_files=separate)
    out_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=out_dir))
    try:
        changefile.save(session, staging / CHANGES_FILE)
        (staging / "report.md").write_text(report, encoding="utf-8")
        (staging / "check.txt").write_text(_check_text(session, preview), encoding="utf-8")
        if stems:
            (staging / "diagrams").mkdir()
            for guid, stem in stems.items():
                (staging / "diagrams" / f"{stem}.svg").write_text(export_svg(session, guid), encoding="utf-8")
        for stem, text in diffs.items():
            (staging / ("idl-" + stem + ".diff" if separate else "idl.diff")).write_text(text + "\n", encoding="utf-8")
        if target.is_dir():
            # reviewers' comments (``eaedit serve --review``) sit beside the change file: a re-export keeps them
            for comments in target.glob(COMMENTS_GLOB):
                if comments.is_file():
                    shutil.copy2(comments, staging / comments.name)
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target


def apply_changes(workspace: Workspace, path: Path, actor: str | None = None) -> OpenResult:
    """Replay a change package (or a change file) into a new session; the caller previews and commits. An
    operation the package logged without an actor is recorded as ``actor``.

    All or nothing: if any operation fails, the session is discarded and the error names that operation.
    """
    path = Path(path)
    source = path / CHANGES_FILE if path.is_dir() else path
    if not source.is_file():
        raise EaeditError(f"no change file at {source}")
    ops = changefile.load(source)
    # Rows record the change file's author, as ``eaedit apply`` replays it.
    author = changefile.header(source).get("author")
    workspace.open_session()  # refuses when a session is open or a saved one exists
    # A package replays at the follow-on level it was recorded at (an older one without the newer rules).
    workspace.require_session().follow_ons = changefile.follow_on_level(source)
    try:
        for index, op in enumerate(ops, 1):
            try:
                changefile.replay(workspace.require_session(), [op], author=author, actor=actor)
            except Exception as exc:
                raise EaeditError(f"op {index} ({op.name}) of {source.name} failed: {exc}") from None
        workspace.save()
    except BaseException:
        workspace.discard()
        raise
    return OpenResult(f"replayed {len(ops)} of {len(ops)}", len(ops), len(ops))


#: Numbers the commits of this process in the order they were made (``Committed.number``).
_COMMITS = itertools.count(1)


class Committed:
    """A commit made, its report not yet finished: ``idl_diffs`` generates the report's IDL diffs from a copy taken
    before the commit (it needs neither the session nor the workspace, so a caller may run it without its lock),
    ``finish`` completes the report and writes it to the output directory. Call ``idl_diffs`` once, then
    ``finish``. ``number`` orders the commits (taken with the commit): of two finishing out of order, the higher
    is the newer."""

    def __init__(
        self, report: str, stamp: str, out_dir: Path, configs: list[Path], diffs: PreparedDiffs, number: int = 0
    ) -> None:
        self.report, self.stamp, self.out_dir, self.number = report, stamp, out_dir, number
        self._configs, self._diffs = configs, diffs

    def idl_diffs(self) -> dict[str, str]:
        """Config stem -> diff text, as ``_idl_diffs`` names them (``_stems``)."""
        return {stem: diff.text() for stem, diff in zip(_stems(self._configs), self._diffs.generate(), strict=True)}

    def finish(self, idl_diffs: dict[str, str] | None = None, note: str | None = None) -> str:
        """The report with ``idl_diffs`` (and ``note``, a line after it), written to a file of its own in the output
        directory: ``<stamp>.md``, or ``<stamp>-2.md`` and so on when a commit the same second took that name. A
        failure to write is noted in it."""
        report = with_idl(self.report, idl_diffs)
        if note:
            report += f"\n{note}\n"
        try:
            reports = self.out_dir / REPORTS_DIR
            reports.mkdir(parents=True, exist_ok=True)
            _write_new(reports, self.stamp, report)
        except OSError as exc:  # the model is already committed: hand the report back anyway
            report += f"\n(The report could not be written to the output directory: {exc})\n"
        return report


def commit_started(workspace: Workspace) -> Committed:
    """Commit the session, keeping what its report needs: the report without IDL, and what its IDL diffs need
    (``Committed``), taken before the commit. Its ``number`` is taken here: call it under the lock that orders
    the commits."""
    session = workspace.require_session()
    report = change_report(session)
    stamp = session.clock().strftime("%Y-%m-%dT%H-%M-%S")
    configs = list(workspace.config.idl_configs)
    diffs = PreparedDiffs(session, list(configs))
    try:
        workspace.commit()
    except BaseException:
        diffs.close()
        raise
    return Committed(report, stamp, workspace.config.out_dir, configs, diffs, next(_COMMITS))


def commit_with_report(workspace: Workspace) -> str:
    committed = commit_started(workspace)
    return committed.finish(committed.idl_diffs())
