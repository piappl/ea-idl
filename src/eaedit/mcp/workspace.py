"""Workspace: one model file, a reloadable read-only snapshot, and at most one editing session.

The snapshot serves exploration. It is keyed by the file's SHA-256 (database plus ``-wal``, as eacore hashes it),
so it reloads whenever EA, git or a commit changes the file. The editing session saves its whole operation log to
``<out_dir>/working.yaml`` after every operation, with its focus (package GUIDs) and policy, so a restart can resume
it with ``open_session(resume=True)``. A resume that stops at a failing operation keeps the full log beside it in
``working.rejected.yaml`` (``working.rejected-<n>.yaml`` when that exists: no rejected log is overwritten).

A review-only workspace (``open_review``) holds a change package replayed into a session that is never saved,
committed, discarded or run on: every write is refused (``REVIEW_ONLY``), so neither the model file nor the working
file is ever written.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from eacore.backends.sql import file_hash
from eacore.changes import ChangeSet
from eaedit import changefile
from eaedit.errors import EaeditError, InvalidOperationError
from eaedit.resolve import guid_of
from eaedit.session import LoggedOp, OpResult, Session

WORKING_FILE = "working.yaml"
#: A change package's change file (``export_changes`` writes it; a package directory is named by it).
CHANGES_FILE = "changes.yaml"
#: The full log of a resume that stopped at a failing operation (working.yaml then holds the replayed prefix).
REJECTED_FILE = "working.rejected.yaml"
#: The rejected log of a later partial resume, when ``REJECTED_FILE`` (and lower n) already exist.
REJECTED_N = "working.rejected-{n}.yaml"
#: Longest shown call of a failing operation.
_CALL_LIMIT = 300
#: Why a stale session cannot commit, and the two ways on.
STALE = "the model changed on disk: open_session(resume=True) replays your edits onto it, or discard()"
#: Why a read-only model refuses to edit.
READ_ONLY = "the model is opened read-only; open it again without read_only to edit"
#: Why a review-only session (a change package under review) refuses to edit.
REVIEW_ONLY = "this is a review-only session of a change package: it is never edited, saved, committed or discarded"


#: A file modified this recently (nanoseconds) when its stat was recorded may change again without moving its mtime
#: (timestamp granularity): its stat proves nothing, so it is hashed (the racy-git rule).
_RACY_NS = 2_000_000_000


def _stat(path: Path) -> tuple[tuple, int]:
    """Cheap fingerprint of a model file and its ``-wal``: ``(mtime_ns, size)`` of each (None for a missing one),
    with the clock time it was taken at."""
    parts: list = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append(None)
    return tuple(parts), time.time_ns()


def _unchanged(recorded: tuple[tuple, int] | None, current: tuple[tuple, int]) -> bool:
    """Whether the stat is the recorded one and old enough to be believed without hashing the file."""
    if recorded is None or recorded[0] != current[0]:
        return False
    return all(part is None or part[0] < recorded[1] - _RACY_NS for part in recorded[0])


@dataclass
class Config:
    model: Path
    catalogues: list[Path] = field(default_factory=list)
    idl_configs: list[Path] = field(default_factory=list)
    author: str | None = None
    timezone: str | None = None
    focus: list[str] = field(default_factory=list)
    policy: str = "connected"
    out_dir: Path | None = None  # default: <model dir>/eaedit-out
    read_only: bool = False
    #: Edit an XMI from an exporter eacore has not verified (EA's own export is verified).
    allow_unverified: bool = False

    def __post_init__(self) -> None:
        self.model = Path(self.model)
        if self.out_dir is None:
            self.out_dir = self.model.parent / "eaedit-out"
        self.out_dir = Path(self.out_dir)


@dataclass
class OpenResult:
    """What ``open_session`` reports: a message for the agent, and how many logged operations were replayed.

    ``resumed`` is the number of operations now in the session, ``total`` the number found in the working file
    (both 0 for a fresh session); for a partial resume, ``rejected`` is the file it kept the full log in and
    ``failing`` says which operation failed and why.
    """

    message: str
    resumed: int = 0
    total: int = 0
    rejected: Path | None = None
    failing: str | None = None


@dataclass
class ResumePreview:
    """What a resume (or the replay of a stale session) would do: keep ``kept`` of the ``total`` saved operations;
    ``failing`` is ``"op <i> <call>: <reason>"`` of the first that would fail, and ``rejected`` the file the full log
    would be kept in (both None when every operation would replay)."""

    kept: int
    total: int
    failing: str | None
    rejected: Path | None


@dataclass
class ReviewPackage:
    """The change package a review-only workspace replayed: its change file, how many of its ``total`` operations
    went in (``kept``), and ``failing``, ``"op <i> <call> failed: <reason>; ..."`` of the first that did not."""

    changes: Path
    kept: int
    total: int
    failing: str | None = None


class Workspace:
    def __init__(self, config: Config) -> None:
        self.config = config
        #: Set by ``open_review``: the workspace is review-only.
        self.review: ReviewPackage | None = None
        self._snapshot: Session | None = None
        self._snapshot_hash: str | None = None
        self._snapshot_stat: tuple[tuple, int] | None = None
        self._session: Session | None = None
        self._session_hash: str | None = None
        self._session_stat: tuple[tuple, int] | None = None

    @property
    def working_file(self) -> Path:
        return self.config.out_dir / WORKING_FILE

    @property
    def rejected_file(self) -> Path:
        """Where the next partial resume would keep its full log: the first of the rejected file names not taken."""
        return next(path for path in self._rejected_names() if not path.exists())

    def _rejected_names(self):
        yield self.config.out_dir / REJECTED_FILE
        n = 0
        while True:
            n += 1
            yield self.config.out_dir / REJECTED_N.format(n=n)

    def _keep_rejected(self) -> Path:
        """Copy the working file to the first free rejected file name, created exclusively: never over another."""
        data = self.working_file.read_bytes()
        for path in self._rejected_names():
            try:
                with path.open("xb") as out:
                    out.write(data)
            except FileExistsError:
                continue
            return path
        raise AssertionError("unreachable")  # the names never run out

    @property
    def session(self) -> Session | None:
        return self._session

    def _open(self, focus: list[str], policy: str) -> Session:
        c = self.config
        return Session.open(
            c.model,
            focus=focus,
            policy=policy,
            catalogues=c.catalogues,
            author=c.author,
            timezone=c.timezone,
            allow_unverified=c.allow_unverified,
        )

    def snapshot(self) -> Session:
        """A read-only session (policy "off", never run on) over the file as it is now."""
        stat = _stat(self.config.model)
        if self._snapshot is not None and _unchanged(self._snapshot_stat, stat):
            return self._snapshot  # same size and (old) mtime: not worth hashing the file again
        current = file_hash(self.config.model)
        if self._snapshot is None or current != self._snapshot_hash:
            if self._snapshot is not None:
                self._snapshot.backend.close()
            self._snapshot = self._open([], "off")
            self._snapshot_hash = current
        self._snapshot_stat = stat
        return self._snapshot

    def open_session(
        self, focus: list[str] | None = None, policy: str | None = None, resume: bool = False
    ) -> OpenResult:
        self.require_writable()
        if self._session is not None:
            if not (resume and self.stale()):
                raise EaeditError("a session is already open; discard or commit first")
            # rebase: the working file already holds every operation, so close and replay it onto the new file
            self._close(keep_working_file=True)
        saved = self.working_file.is_file()
        if saved and not resume and self.saved_ops():
            raise EaeditError("a saved session exists: open_session(resume=True) or discard() first")
        focus, policy = self._scope(focus, policy, resume and saved)
        stat = _stat(self.config.model)
        digest = file_hash(self.config.model)
        session = self._open(focus, policy)
        result = OpenResult("session opened")
        if resume and saved:
            try:
                result = self._resume(session)
            except BaseException:
                session.backend.close()
                raise
        self._session, self._session_hash, self._session_stat = session, digest, stat
        if resume and saved:
            self.save()
        return result

    def _scope(self, focus: list[str] | None, policy: str | None, resume: bool) -> tuple[list[str], str]:
        """The focus and policy to open with: the given ones, else (``resume``: a resumed session keeps what it was
        saved with) the saved ones, else the config's."""
        stored = self._saved_header() if resume else {}
        if focus is None:
            focus = stored["focus"] if isinstance(stored.get("focus"), list) else self.config.focus
        return focus, policy or stored.get("policy") or self.config.policy

    def resume_preview(self) -> ResumePreview:
        """What ``open_session(resume=True)`` would keep of the working file, replayed into a throwaway session
        (the saved focus and policy, the file as it is now); nothing is written and the open session is untouched.
        """
        self.require_writable()
        if not self.working_file.is_file():
            return ResumePreview(0, 0, None, None)
        ops = self.saved_ops()
        focus, policy = self._scope(None, None, True)
        trial = self._open(focus, policy)
        try:
            trial.follow_ons = changefile.follow_on_level(self.working_file)
            kept, failure = _replay(trial, ops)
        finally:
            trial.backend.close()
        if failure is None:
            return ResumePreview(kept, len(ops), None, None)
        failing = f"op {kept + 1} {failure[0]}: {failure[1]}"
        return ResumePreview(kept, len(ops), failing, self.rejected_file)

    def refocus(self, focus: list[str], policy: str | None = None) -> OpenResult:
        """Give the open session a new focus (and ``policy``; None keeps the current one), keeping its operations.

        A scope is fixed when a session opens, so the session is saved, closed and resumed with the new scope, which
        replays every operation. Widening never refuses an operation the old scope allowed; a scope that refuses
        one, or that cannot open, leaves the session as it was and raises. A stale session is refused (``STALE``):
        its replay onto the changed file is a step of its own, so that it can be previewed and confirmed."""
        session = self.require_session()
        if self.stale():
            raise EaeditError(STALE)
        old_focus, old_policy = self.focus_guids(session), session.scope.policy
        policy = policy or old_policy
        self.save()
        self._close(keep_working_file=True)
        try:
            result = self.open_session(focus, policy, resume=True)
        except BaseException:
            self.open_session(old_focus, old_policy, resume=True)
            raise
        if result.resumed < result.total:
            # the new scope refused an operation: put the full log back and reopen with the old scope
            self._close(keep_working_file=True)
            os.replace(result.rejected, self.working_file)  # the log was never rejected: no file is left behind
            self.open_session(old_focus, old_policy, resume=True)
            raise EaeditError(f"the session keeps its focus: the new one refuses a pending change ({result.failing})")
        return result

    def saved_ops(self) -> list:
        """The operations in the working file; an unreadable file is an error that says to discard it."""
        try:
            return changefile.load(self.working_file)
        except (yaml.YAMLError, InvalidOperationError) as exc:
            raise _unreadable(self.working_file, exc) from None

    def _saved_header(self) -> dict:
        try:
            return changefile.header(self.working_file)
        except (yaml.YAMLError, InvalidOperationError) as exc:
            raise _unreadable(self.working_file, exc) from None

    def _resume(self, session: Session) -> OpenResult:
        ops = self.saved_ops()
        # A working file written at an older follow-on level keeps its old behaviour.
        session.follow_ons = changefile.follow_on_level(self.working_file)
        # the saved session's id stays its own (a file written before ids gets the fresh one, saved right after)
        session.session_id = changefile.session_id(self.working_file) or session.session_id
        kept, failure = _replay(session, ops)
        # past every serial the saved session handed out (an undone operation's too): none is ever given again
        session.next_serial = max(session.next_serial, changefile.next_serial(self.working_file))
        if failure is None:
            return OpenResult(f"resumed {kept} of {len(ops)}", kept, len(ops))
        # run() rolled the failing operation back; the session keeps the prefix, the full log is kept aside
        rejected = self._keep_rejected()
        later = len(ops) - kept - 1
        failing = f"op {kept + 1} {failure[0]} failed: {failure[1]}"
        msg = (
            f"resumed {kept} of {len(ops)}; {failing}; "
            f"{later} later operation(s) not replayed; the full log is kept in {rejected}"
        )
        return OpenResult(msg, kept, len(ops), rejected, failing)

    def open_review(self, path: str | Path) -> OpenResult:
        """Replay a change package (its directory, or a change file) into a session for review only, up to the
        first operation that fails; the operations before it stay, to be reviewed. The operations keep their
        serials and the session the package's id, so a change is named the same way every time the package is
        opened. From here on the workspace refuses every write (``REVIEW_ONLY``): nothing is saved, so neither the
        model file nor the working file is ever touched."""
        if self._session is not None or self.review is not None:
            raise EaeditError("a session is already open; a review-only session needs a workspace of its own")
        path = Path(path)
        source = path / CHANGES_FILE if path.is_dir() else path
        if not source.is_file():
            raise EaeditError(f"no change file at {source}")
        try:
            ops = changefile.load(source)
            header = changefile.header(source)
        except (yaml.YAMLError, InvalidOperationError) as exc:
            reason = " ".join(str(exc).split())
            raise EaeditError(f"{source} is not a change file ({reason})") from None
        focus, policy = self._scope(None, None, False)
        stat = _stat(self.config.model)
        digest = file_hash(self.config.model)
        session = self._open(focus, policy)
        try:
            session.follow_ons = changefile.follow_on_level(source)
            # the package's own id, else one of its content: the same on every open (comments name changes by it)
            session.session_id = changefile.session_id(source) or "package-" + file_hash(source)[:16]
            kept, failure = _replay(session, ops, author=header.get("author"))
            session.next_serial = max(session.next_serial, changefile.next_serial(source))
        except BaseException:
            session.backend.close()
            raise
        failing = None
        if failure is not None:
            failing = (
                f"op {kept + 1} {failure[0]} failed: {failure[1]}; "
                f"{len(ops) - kept - 1} later operation(s) not replayed"
            )
        self._session, self._session_hash, self._session_stat = session, digest, stat
        self.review = ReviewPackage(source, kept, len(ops), failing)
        message = f"replayed {kept} of {len(ops)}" + (f"; {failing}" if failing else "")
        return OpenResult(message, kept, len(ops), None, failing)

    def require_writable(self) -> None:
        if self.review is not None:
            raise EaeditError(REVIEW_ONLY)
        if self.config.read_only:
            raise EaeditError(READ_ONLY)

    def require_session(self) -> Session:
        self.require_writable()
        if self._session is None:
            raise EaeditError("no session is open; call open_session first")
        return self._session

    def save(self) -> None:
        session = self.require_session()
        self.config.out_dir.mkdir(parents=True, exist_ok=True)
        extra = {"focus": self.focus_guids(session), "policy": session.scope.policy}
        changefile.save(session, self.working_file, extra=extra)

    @staticmethod
    def focus_guids(session: Session) -> list[str]:
        """GUIDs of the session's focus packages."""
        focus = []
        for ref in session.scope.focus:
            record = session.original.resolve(ref) or session.working.resolve(ref)
            if record is not None and guid_of(record):
                focus.append(guid_of(record))
        return focus

    def run(self, op: str, args: dict, actor: str | None = None) -> OpResult:
        """A person's or agent's own edit: it may fold into the last change by the same actor (``Session.run``)."""
        result = self.require_session().run(op, actor=actor, join=True, **args)
        self.save()
        return result

    def preview(
        self, op: str, args: dict, actor: str | None = None, observe: Callable[[Session, OpResult], Any] | None = None
    ) -> tuple[OpResult, Any]:
        """Run ``op`` and undo it: its result (warnings included), and what ``observe`` returns, called between the
        two. Nothing is saved. If the undo fails, the session is closed and the error raised: the working file still
        holds the log as it was before, so it is a saved session to resume (with its dry run) or discard; nothing
        is replayed behind the caller's back."""
        session = self.require_session()
        result = session.run(op, actor=actor, **args)
        try:
            observed = observe(session, result) if observe is not None else None
        finally:
            try:
                session.undo()
            except BaseException:
                self._close(keep_working_file=True)
                raise
        return result, observed

    def undo(self) -> str:
        undone = self.require_session().undo()
        self.save()
        return undone.name

    def revert(self, index: int) -> LoggedOp:
        """Take back logged operation ``index`` whoever ran it (``Session.revert``) and save the working file; a
        refusal leaves both as they were."""
        reverted = self.require_session().revert(index)
        self.save()
        return reverted

    def stale(self) -> bool:
        """The model file differs from what it was when the session opened."""
        if self._session is None:
            return False
        stat = _stat(self.config.model)
        if _unchanged(self._session_stat, stat):
            return False  # same size and (old) mtime: not worth hashing the file again
        if file_hash(self.config.model) != self._session_hash:
            return True
        self._session_stat = stat  # touched but identical: remember, so the next check is cheap too
        return False

    def _close(self, keep_working_file: bool = False) -> None:
        if self._session is not None:
            self._session.backend.close()
        self._session = self._session_hash = self._session_stat = None
        if not keep_working_file:
            self.working_file.unlink(missing_ok=True)

    def discard(self) -> None:
        self.require_writable()
        self._close()

    def close(self) -> None:
        """Let go of the model file; the working file stays, so open_session(resume=True) brings the edits back."""
        self._close(keep_working_file=True)
        if self._snapshot is not None:
            self._snapshot.backend.close()
        self._snapshot = self._snapshot_hash = self._snapshot_stat = None

    def commit(self) -> ChangeSet:
        session = self.require_session()
        if self.stale():
            raise EaeditError(STALE)
        changes = session.commit()
        self._close()
        return changes


def _replay(session: Session, ops: list, author: str | None = None) -> tuple[int, tuple[str, Exception] | None]:
    """Replay ``ops`` onto ``session`` up to the first that fails: how many went in, and the failing one's call and
    error (None when all did). ``author``: who an operation without its own author is recorded as."""
    for index, op in enumerate(ops):
        try:
            changefile.replay(session, [op], author=author, keep_serials=True)
        except Exception as exc:
            return index, (_call(op), exc)
    return len(ops), None


def _call(op: LoggedOp) -> str:
    """``name(arg=value, ...)`` of a logged operation, cut to a readable length."""
    text = f"{op.name}({', '.join(f'{k}={v!r}' for k, v in op.args.items())})"
    return text if len(text) <= _CALL_LIMIT else text[: _CALL_LIMIT - 2] + "…)"


def _unreadable(path: Path, exc: Exception) -> EaeditError:
    reason = " ".join(str(exc).split())  # one line: YAML errors span several
    return EaeditError(f"{path} is unreadable ({reason}); discard() it")
