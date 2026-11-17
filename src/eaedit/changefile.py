"""Change files: a session's operation log as YAML, and replaying one onto another session."""

from __future__ import annotations

import inspect
from datetime import datetime
from pathlib import Path
from typing import Iterable

import yaml

from eaedit.defaults import timestamp
from eaedit.errors import InvalidOperationError
from eaedit.ops import OPERATIONS, load_all
from eaedit.session import FOLLOW_ONS_LEVEL, LoggedOp, OpResult, Session

VERSION = 1
AT_FORMAT = "%Y-%m-%d %H:%M:%S"
#: Header key of the follow-on level a file was recorded at (``Session.follow_ons``; absent: 0). 1: attribute-link
#: follow-ons; 2: also the element-rename follow-on; 3: it also follows into operations and parameters. Each level
#: replays its file as recorded.
FOLLOW_ONS = "follow_ons"
#: Header key of the serial the session's next operation gets (``Session.next_serial``).
NEXT_SERIAL = "next_serial"
#: Header key of the session's id (``Session.session_id``).
SESSION_ID = "session_id"


def save(session: Session, path: str | Path, extra: dict | None = None) -> None:
    """Write the session's log; ``extra`` adds top-level keys of the caller's own (readers ignore them)."""
    data = {
        "eaedit": VERSION,
        "source": session.path.name,
        "author": session.author,
        # Absent from files recorded before linked associations followed their attribute: they replay without it.
        **({FOLLOW_ONS: session.follow_ons} if session.follow_ons else {}),
        NEXT_SERIAL: session.next_serial,
        SESSION_ID: session.session_id,
        **(extra or {}),
        "ops": [
            {
                "op": op.name,
                "serial": op.serial,
                "at": timestamp(op.at),
                "args": dict(op.args),
                "created": list(op.created),
                **({"actor": op.actor} if op.actor else {}),
                **({"author": op.author} if op.author else {}),
            }
            for op in session.log
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)


def load(path: str | Path) -> list[LoggedOp]:
    return _read(path)[1]


def header(path: str | Path) -> dict:
    """The change file's top-level keys other than its operations (``author``, ``source``, any ``extra``)."""
    data = _data(path)
    return {key: value for key, value in data.items() if key != "ops"}


def follow_on_level(path: str | Path) -> int:
    """The follow-on level the change file was recorded at (``Session.follow_ons``); 0 for a file without the flag,
    which predates them."""
    level = _data(path).get(FOLLOW_ONS) or 0
    if level is True:  # a flag, never written so, read as the first level
        return 1
    if not isinstance(level, int) or level < 0:
        raise InvalidOperationError(f"{path}: follow_ons must be a level 0..{FOLLOW_ONS_LEVEL} (found {level!r})")
    if level > FOLLOW_ONS_LEVEL:
        raise InvalidOperationError(
            f"{path}: recorded at follow-on level {level}, newer than this eaedit's {FOLLOW_ONS_LEVEL}"
        )
    return level


def _data(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or data.get("eaedit") != VERSION:
        found = data.get("eaedit") if isinstance(data, dict) else None
        raise InvalidOperationError(f"{path}: not an eaedit change file of version {VERSION} (found {found!r})")
    return data


def next_serial(path: str | Path) -> int:
    """The serial the session saved in the change file gives its next operation: past every serial in the file."""
    data = _data(path)
    ops = _ops(data, path)
    stored = data.get(NEXT_SERIAL)
    return max([stored if isinstance(stored, int) else 1, *(op.serial + 1 for op in ops)])


def session_id(path: str | Path) -> str | None:
    """The id the change file saved its session with; None for a file written before sessions had one."""
    stored = _data(path).get(SESSION_ID)
    return stored if isinstance(stored, str) and stored else None


def _read(path: str | Path) -> tuple[str | None, list[LoggedOp]]:
    """The file's author and operations; an operation without a serial (a file written before they existed) gets
    the next one after every serial the file holds (so a hand-inserted operation never collides with a later one)."""
    data = _data(path)
    return data.get("author"), _ops(data, path)


def _ops(data: dict, path: str | Path) -> list[LoggedOp]:
    ops: list[LoggedOp] = []
    entries = data.get("ops") or []
    last = max((e["serial"] for e in entries if isinstance(e, dict) and type(e.get("serial")) is int), default=0)
    seen: set[int] = set()
    for index, entry in enumerate(entries, 1):
        try:
            at = entry["at"]
            serial = entry.get("serial")
            if serial is None:
                serial = last = last + 1
            elif not isinstance(serial, int) or isinstance(serial, bool) or serial < 1:
                raise ValueError(f"serial {serial!r} is not a positive integer")
            if serial in seen:
                raise ValueError(f"serial {serial} is used twice")
            seen.add(serial)
            last = max(last, serial)
            ops.append(
                LoggedOp(
                    entry["op"],
                    dict(entry.get("args") or {}),
                    at if isinstance(at, datetime) else datetime.strptime(str(at), AT_FORMAT),
                    list(entry.get("created") or []),
                    entry.get("actor"),
                    entry.get("author"),
                    serial,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidOperationError(f"{path}: operation {index} is malformed: {exc}") from None
    return ops


def _call(op: LoggedOp) -> tuple[dict, list[str]]:
    """Arguments for ``Session.run`` and the GUIDs to queue so the operation mints what it minted before."""
    args, queue = dict(op.args), list(op.created)
    fn = OPERATIONS.get(op.name)
    if fn is None:
        return args, queue  # run() reports the unknown name
    # The primary GUID is passed explicitly, so it is not minted again: drop it from the queue.
    if queue and queue[0] == args.get("guid"):
        queue.pop(0)
    try:
        inspect.signature(fn).bind(None, **args)
    except TypeError as exc:
        raise InvalidOperationError(f"{op.name}: {exc}") from None
    return args, queue


def replay(
    session: Session,
    source: str | Path | Iterable[LoggedOp],
    author: str | None = None,
    *,
    author_wins: bool = False,
    keep_serials: bool = False,
    actor: str | None = None,
) -> list[OpResult]:
    """Run each logged operation on ``session`` with the clock fixed to its time and its GUIDs reproduced.

    Rows record who made the change, so an operation's own logged author, else ``author``, else the change file's
    author, stands in for the session's while it replays (``author_wins``: ``author``, when given, before the
    operation's own); an operation that ran as someone other than the session's author is logged with that author,
    so a later replay (a resume, a revert) keeps it. ``keep_serials``: the operations are the session's own log
    (a resume, a revert) and keep their serials; otherwise the session numbers them as new ones. An operation
    logged without an actor is recorded as ``actor``.

    A change file carries the follow-on level it was recorded at (``follow_ons``; a file without it predates the
    follow-on rules: level 0). The session runs at that level from here on (it saves with it too), so the file
    replays as recorded: a level-0 file without the attribute-link follow-ons, a level-1 file without the
    element-rename follow-on. Switching levels needs a session with no operations yet. Operation lists carry no
    level: set ``session.follow_ons`` first.
    """
    load_all()
    if isinstance(source, (str, Path)):
        level = follow_on_level(source)
        if level != session.follow_ons:
            if session.log:
                raise InvalidOperationError(
                    f"{source}: recorded at follow-on level {level}, so it cannot replay into a session that "
                    f"already has operations at level {session.follow_ons}"
                )
            session.follow_ons = level
    file_author, ops = _read(source) if isinstance(source, (str, Path)) else (None, list(source))
    author = author or file_author
    results = []
    for index, op in enumerate(ops, 1):
        clock, own_author = session.clock, session.author
        session.clock = lambda at=op.at: at
        if author_wins and author:
            session.author = author
        else:
            session.author = op.author or author or own_author
        try:
            args, queue = _call(op)
            session.queue_guids(queue)
            session.queue_serial(op.serial if keep_serials and op.serial else None)
            results.append(session.run(op.name, actor=op.actor or actor, **args))
            if session.author != own_author:
                session.log[-1].author = session.author
        except Exception as exc:  # any failure, so the CLI's one-line error names the operation
            exc.add_note(f"in operation {index} ({op.name}) of the change file")
            raise
        finally:
            session.clock, session.author = clock, own_author
            session.queue_guids([])
            session.queue_serial(None)
    if keep_serials and isinstance(source, (str, Path)):
        session.next_serial = max(session.next_serial, next_serial(source))
    return results
