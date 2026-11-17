"""Editing session: a working copy of a repository, changed only through journalled operations."""

from __future__ import annotations

import contextlib
import enum
import functools
import getpass
import inspect
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from eacore.backends import XmiBackend, open_backend
from eacore.backends.xmi import format_warnings, provisional_warning
from eacore.backends.sql import SqlBackend
from eacore.catalogue import Catalogue, CatalogueSet
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.diff import diff
from eacore.integrity import Issue, check
from eacore.records import Key, Record, RecordSet, Ref
from eacore.report import render_text
from eaedit import defaults, resolve
from eaedit.catalogue import load_catalogues
from eaedit.errors import (
    CommitRefusedError,
    DependsOnError,
    EaeditError,
    EditWarning,
    InvalidOperationError,
    NotFoundError,
    ScopeError,
)
from eaedit.ops import OPERATIONS, load_all, query
from eaedit.scope import Scope

if TYPE_CHECKING:
    from eaedit.diagrams.render import RenderedDiagram

#: ``(table, key, record before the operation's first touch, or None if it did not exist)``
JournalEntry = tuple[str, Key, Record | None]

REPOSITORY = "(repository)"
#: The follow-on rules a new session runs (``Session.follow_ons``): 0 none (change files from before them),
#: 1 attribute-link follow-ons, 2 also the element-rename follow-on into attribute type text, 3 also into
#: operation return and parameter type text.
FOLLOW_ONS_LEVEL = 3


@dataclass
class OpResult:
    #: The operation's primary GUID (a DUID for ``place``); None when it returns nothing or is a ``batch``.
    guid: str | None
    warnings: list[EditWarning]
    #: For a ``batch``: what each of its operations returned, in order (None for one that returns nothing);
    #: None for any other operation.
    results: list[str | None] | None = None


@dataclass
class LoggedOp:
    name: str
    args: dict[str, Any]
    at: datetime
    #: Every GUID the operation minted with ``Session.new_guid``, in order; replay queues them again.
    created: list[str] = field(default_factory=list)
    #: Who ran it (``"ui"``, ``"mcp:<client>"``); ``None`` when not recorded.
    actor: str | None = None
    #: The author its rows record, when replay ran it as someone other than the session's author (a change package
    #: applied with its own author); ``None`` means the session's. Replay prefers it.
    author: str | None = None
    #: Names this operation in its session for good: never given to another one, not after an undo, a revert or a
    #: resume either (``Session.next_serial``), so a change list gone stale cannot name another change. 0: none yet.
    serial: int = 0


@dataclass
class Preview:
    changes: ChangeSet
    report: str
    new_issues: list[Issue]
    warnings: list[EditWarning]
    touched: dict[str, int]
    outside_focus: list[str]
    #: Rendered SVG per diagram (by GUID) the session created or changed, as it will look after commit.
    diagrams: dict[str, RenderedDiagram] = field(default_factory=dict)
    #: Packages of ``outside_focus`` whose changes ``judged_by`` would refuse (staged only because the policy is
    #: advisory or off); the others are outside the focus but allowed, e.g. a connector reaching out of it.
    refused_outside: list[str] = field(default_factory=list)
    #: The policy ``refused_outside`` is judged by: the session's when it refuses (package, connected), else connected.
    judged_by: str = "connected"
    #: Why ``commit`` would not write these changes to the model file (an XMI export: ``XmiBackend.check``);
    #: empty for a repository.
    unwritable: list[str] = field(default_factory=list)


@dataclass
class _Done:
    """What undo needs about one finished operation."""

    journal: list[JournalEntry]
    warnings: list[EditWarning]


@dataclass
class _Running:
    journal: list[JournalEntry]
    touched: set[tuple[str, Key]]
    warnings: list[EditWarning]
    at: datetime
    created: list[str]
    minted: list[str] = field(default_factory=list)
    #: Arguments the operation decided itself (a default name), logged in place of what the caller passed.
    resolved: dict[str, Any] = field(default_factory=dict)


def _clone(record: Record) -> Record:
    return Record(record.table, record.key, dict(record.values), record.rid)


@functools.cache
def _takes_guid(fn: Callable) -> bool:
    """Whether an operation has a ``guid`` parameter, so its logged arguments can carry the GUID it minted."""
    return "guid" in inspect.signature(fn).parameters


def _keywords(name: str, args: tuple, kwargs: dict) -> dict:
    """``kwargs`` with positional ``args`` bound to the operation's parameter names, as the log records them."""
    if not args:
        return kwargs
    signature = inspect.signature(OPERATIONS[name])
    try:
        bound = signature.bind(None, *args, **kwargs)
    except TypeError as exc:
        raise InvalidOperationError(f"{name}: {exc}") from None
    result: dict = {}
    for parameter, value in list(bound.arguments.items())[1:]:  # the first parameter is the session
        if signature.parameters[parameter].kind is inspect.Parameter.VAR_KEYWORD:
            result.update(value)
        else:
            result[parameter] = value
    return result


def _plain(value: Any, where: str) -> Any:
    """``value`` as a change file stores it (YAML-safe): tuples and sets as lists, paths as text, enums by value."""
    if value is None or isinstance(value, (bool, int, float, str, datetime)):
        return value
    if isinstance(value, enum.Enum):
        return _plain(value.value, where)
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_plain(item, where) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_plain(item, where) for item in value]
        try:
            return sorted(items)
        except TypeError:
            return items
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: _plain(v, where) for k, v in value.items()}
    raise InvalidOperationError(f"{where}: a change file cannot hold a value of type {type(value).__name__}")


def _issue_id(issue: Issue) -> tuple:
    return (issue.severity, issue.rule, issue.ref, issue.message)


def _own(values: dict[str, Any]) -> dict[str, Any]:
    """``values`` without the columns EA keeps up to date on its own."""
    return {column: value for column, value in values.items() if column not in defaults.AUTO_COLUMNS}


def _local_clock(timezone: str | None) -> Callable[[], datetime]:
    """Wall-clock time as EA stores it: naive local time, in ``timezone`` (IANA name) or the system's (``TZ``)."""
    if timezone is None:
        return datetime.now
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise InvalidOperationError(
            f"unknown timezone {timezone!r} (expected an IANA name like Europe/Warsaw)"
        ) from None
    return lambda: datetime.now(zone).replace(tzinfo=None)


def _one(change: Insert | Update | Delete) -> ChangeSet:
    """A change set of just ``change``, to judge it on its own."""
    if isinstance(change, Insert):
        return ChangeSet(inserts=[change])
    if isinstance(change, Update):
        return ChangeSet(updates=[change])
    return ChangeSet(deletes=[change])


class Session:
    # Instance attributes, declared so an operation named like one is refused (``eaedit.ops.operation``).
    path: Path
    backend: SqlBackend | XmiBackend
    original: RecordSet
    working: RecordSet
    catalogues: CatalogueSet
    scope: Scope
    author: str
    clock: Callable[[], datetime]
    log: list[LoggedOp]
    warnings: list[EditWarning]
    #: Counts every change to ``working`` (operations, undos, rollbacks, commits): caches of derived views key on it.
    version: int
    #: Which follow-on rules run (``FOLLOW_ONS_LEVEL``): 1 and up, linked associations follow their attribute
    #: (``link-followed``, ``link-deleted``); 2 and up, a renamed element's name follows into the type text of the
    #: attributes it types (``type-followed``); 3 and up, also of the operations and parameters it types. Below
    #: the current level only for a session that replays a change file recorded at a lower one, so that file keeps
    #: producing what it produced.
    follow_ons: int
    #: The serial (``LoggedOp.serial``) the next new operation gets; it only grows.
    next_serial: int
    #: Names this session among those of the same model file (new for each one a commit or discard ends, kept by
    #: a resume, a refocus and a revert): a serial means something only with it.
    session_id: str

    def __init__(
        self,
        path: Path,
        backend: SqlBackend | XmiBackend,
        original: RecordSet,
        catalogues: CatalogueSet,
        scope: Scope,
        author: str,
        clock: Callable[[], datetime],
    ) -> None:
        self.path = path
        self.backend = backend
        self.original = original
        self.working = original.copy()
        self.catalogues = catalogues
        self.scope = scope
        self.author = author
        self.clock = clock
        self.log: list[LoggedOp] = []
        self.warnings: list[EditWarning] = []
        self.version = 0
        self._done: list[_Done] = []
        self._running: _Running | None = None
        self._baseline_issues: set[tuple] | None = None
        #: GUIDs ``new_guid`` hands out before minting fresh ones (replay seeds it per operation).
        self._guid_queue: list[str] = []
        self.follow_ons = FOLLOW_ONS_LEVEL
        self.next_serial = 1
        self.session_id = secrets.token_hex(8)
        #: The serial the next operation keeps instead of a new one (replay of the session's own log seeds it).
        self._queued_serial: int | None = None
        #: the last row id ``new_rid`` handed out, per table (from the records' largest; cleared on commit)
        self._last_rid: dict[str, int] = {}

    @classmethod
    def open(
        cls,
        path: str | Path,
        focus: Iterable[str] = (),
        policy: str = "connected",
        catalogues: Iterable[str | Path | Catalogue] = (),
        infer: bool = True,
        author: str | None = None,
        clock: Callable[[], datetime] | None = None,
        timezone: str | None = None,
        allow_unverified: bool = False,
    ) -> Session:
        """Open the model at ``path``: a repository, or an EA XMI export (edited in place; ``allow_unverified``
        lets ``commit`` write one from an exporter that is not verified)."""
        load_all()
        if clock is not None and timezone is not None:
            raise InvalidOperationError("pass either clock or timezone, not both")
        if clock is None:
            clock = _local_clock(timezone)
        path = Path(path)
        backend = open_backend(path, allow_unverified=allow_unverified)
        try:
            original = backend.load()
            original.meta["path"] = str(path)
            scope = Scope([resolve.find(original, f, kinds=("package",)) for f in focus], policy)
            loaded = load_catalogues(catalogues, original, infer_from_model=infer)
        except BaseException:
            backend.close()  # a file that is not a model, or a bad catalogue or focus, leaves no open handle
            raise
        return cls(path, backend, original, loaded, scope, author or getpass.getuser(), clock)

    # --- primitives for ops (only way ops change state) ---

    def _current(self) -> _Running:
        if self._running is None:
            raise InvalidOperationError("the working copy changes only inside an operation (Session.run)")
        return self._running

    def _journal(self, table: str, key: Key) -> None:
        op = self._current()
        if (table, key) in op.touched:
            return
        op.touched.add((table, key))
        before = self.working.get(table, key)
        op.journal.append((table, key, _clone(before) if before is not None else None))

    def put(self, record: Record) -> None:
        self._journal(record.table, record.key)
        if self.working.get(record.table, record.key) is not None:
            self.working.remove(record.table, record.key)
        self.working.add(record)

    def drop(self, table: str, key: Key) -> Record:
        self._current()
        if self.working.get(table, key) is None:
            raise NotFoundError(f"no record {table} {key}")
        self._journal(table, key)
        return self.working.remove(table, key)

    def warn(self, code: str, message: str, target: str | None = None, rule_source: str | None = None) -> None:
        self._current().warnings.append(EditWarning(code, message, target, rule_source))

    def find(self, identifier: str, kinds: Iterable[str] = ("package", "element", "attribute", "connector")) -> Ref:
        return resolve.find(self.working, identifier, kinds=kinds)

    def now(self) -> datetime:
        return self._current().at

    def created(self, guid: str) -> None:
        self._current().created.append(guid)

    def resolved(self, key: str, value: Any) -> None:
        """Log argument ``key`` of the running operation as ``value``: what it decided itself (a default name), so
        replay reproduces it instead of deciding again against another model. Only an argument the top-level
        operation takes is recorded."""
        op = self._current()
        op.resolved.setdefault(key, value)

    @contextlib.contextmanager
    def inner(self) -> Iterator[dict[str, Any]]:
        """For an operation that runs others (``batch``): within it, ``resolved`` records into the dict it yields,
        the inner operation's own, not the running operation's."""
        op = self._current()
        outer, op.resolved = op.resolved, {}
        try:
            yield op.resolved
        finally:
            op.resolved = outer

    def new_guid(self) -> str:
        """The GUID for a new record: the next queued one, else a fresh one. Ops mint every GUID here."""
        op = self._current()
        guid = self._guid_queue.pop(0) if self._guid_queue else defaults.new_guid()
        op.created.append(guid)
        op.minted.append(guid)
        return guid

    def new_duid(self) -> str:
        """A diagram object id: characters 1-8 of a minted GUID, so replay reproduces it. Caller retries on a clash."""
        return self.new_guid().strip("{}").replace("-", "")[:8].upper()

    def new_rid(self, table: str) -> int:
        """A provisional row id for a new ``table`` row not keyed by GUID, after every row id the session has seen.

        It only orders the change set's inserts as the operations made them (``eacore.diff``): EA breaks a tie in
        Sequence between diagram objects by Instance_ID, so objects placed together stack in the order placed.
        Each backend allocates the real id on write."""
        last = self._last_rid.get(table)
        if last is None:
            rows = [*self.original.records(table), *self.working.records(table)]
            last = max((r.rid or 0 for r in rows), default=0)
        self._last_rid[table] = last + 1
        return last + 1

    def queue_guids(self, guids: Iterable[str]) -> None:
        """GUIDs for the next operation's ``new_guid`` calls, in order (replay reproduces an operation's GUIDs)."""
        self._guid_queue = list(guids)

    def queue_serial(self, serial: int | None) -> None:
        """The serial the next operation keeps (replay of the session's own log: a revert, a resume); the counter
        moves past it. ``None``: a new one."""
        self._queued_serial = serial

    def columns(self, table: str) -> list[str]:
        return self.backend.columns(table)

    # --- running ---

    def run(self, name: str, /, *, actor: str | None = None, join: bool = False, **kwargs) -> OpResult:
        """Run operation ``name`` and log it. ``join``: a person's or agent's own edit, which may fold into the last
        logged one by the same ``actor`` (see ``_repeats_last``, ``_back_to_before``); replays, previews and
        imports leave it off, so each of their operations is logged as it ran."""
        if self._running is not None:
            # The queue belongs to the running operation, whose own run clears it when it ends.
            raise InvalidOperationError(f"{name!r} called while another operation is running")
        fn = OPERATIONS.get(name)
        serial, self._queued_serial = self._queued_serial, None
        if fn is None:
            self._guid_queue = []
            raise InvalidOperationError(f"unknown operation {name!r}")
        # Logged as plain values, checked before the operation runs so an unloggable call changes nothing.
        try:
            args = {key: _plain(value, f"{name}: argument {key!r}") for key, value in kwargs.items()}
        except InvalidOperationError:
            self._guid_queue = []  # as for an unknown name: the queued GUIDs were meant for this call
            raise
        op = _Running([], set(), [], self.clock(), [])
        self._running = op
        try:
            returned = fn(self, **kwargs)
            self._check_scope(op)
        except BaseException:
            self._rollback(op.journal)
            raise
        finally:
            self._running = None
            self._guid_queue = []
        if op.created and "guid" not in args and _takes_guid(fn):
            args["guid"] = op.created[0]
        params = inspect.signature(fn).parameters
        for key, value in op.resolved.items():
            if key in params:
                args[key] = _plain(value, f"{name}: argument {key!r}")
        # only an edit that says who made it (the browser, an agent) folds: an unattributed run keeps every entry
        fresh = join and serial is None and actor is not None
        if fresh and self._repeats_last(name, actor, op.journal):
            # Another move or resize of the shape the last change moved: one change, as dragging it twice is one
            # layout edit. Its first serial and journal stay (undo goes back to before the first), its rect is the new.
            last = self.log[-1]
            self.log[-1] = LoggedOp(name, args, op.at, [], actor, last.author, serial=last.serial)
            self._done[-1].warnings.extend(op.warnings)
            self.warnings.extend(op.warnings)
            self.version += 1
            if self._back_to_before(self._done[-1].journal):  # moved back where it was: no change at all
                self._rollback(self._done[-1].journal + op.journal)
                self._drop_last()
            return OpResult(returned, list(op.warnings))
        if fresh and op.journal and self.log and self.log[-1].actor == actor:
            if self._back_to_before(self._done[-1].journal + op.journal):
                # This change takes the last one back (placed, then taken off; renamed, then renamed back): neither
                # stays, as if the last had been undone. Rolled back exactly, EA's automatic columns too: each row
                # gets its first "before".
                self._rollback(self._done[-1].journal + op.journal)
                self._drop_last()
                self.version += 1
                return OpResult(returned, list(op.warnings))
        if serial is None:
            serial = self.next_serial
        self.next_serial = max(self.next_serial, serial + 1)
        self.log.append(LoggedOp(name, args, op.at, list(op.minted), actor, serial=serial))
        self._done.append(_Done(op.journal, op.warnings))
        self.warnings.extend(op.warnings)
        self.version += 1
        if isinstance(returned, list):  # a batch: one result per operation
            return OpResult(None, list(op.warnings), list(returned))
        return OpResult(returned, list(op.warnings))

    def _back_to_before(self, journal: list[JournalEntry]) -> bool:
        """Whether every row ``journal`` touched is as it was before its first entry for that row, but for the columns
        EA keeps up to date on its own (``AUTO_COLUMNS``): a rename and back stamped a new ModifiedDate each."""
        first: dict[tuple[str, Any], Record | None] = {}
        for table, key, before in journal:
            first.setdefault((table, key), before)
        for (table, key), before in first.items():
            now = self.working.get(table, key)
            if (now is None) != (before is None) or (now is not None and _own(now.values) != _own(before.values)):
                return False
        return True

    def _drop_last(self) -> None:
        """Forget the last logged operation; the working copy already is as before it."""
        done = self._done.pop()
        self.log.pop()
        dropped = {id(w) for w in done.warnings}
        self.warnings = [w for w in self.warnings if id(w) not in dropped]

    #: Operations whose run right after one on the same rows by the same actor joins it (``run``): repositioning.
    _MERGED = frozenset({"set_bounds"})

    def _repeats_last(self, name: str, actor: str | None, journal: list[JournalEntry]) -> bool:
        """Whether this new (not replayed) ``name`` run changed only the rows the last logged one did, both being the
        same repositioning op by the same actor."""
        if name not in self._MERGED or not self.log or not journal:
            return False
        last = self.log[-1]
        if last.name != name or last.actor != actor:
            return False
        rows = {(table, key) for table, key, _ in journal}
        return rows == {(table, key) for table, key, _ in self._done[-1].journal}

    def __getattr__(self, name: str):
        # Only reached for missing attributes; touches no instance state, so copy/pickle probes are safe.
        if name in OPERATIONS:
            return lambda *args, **kwargs: self.run(name, **_keywords(name, args, kwargs))
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def _check_scope(self, op: _Running) -> None:
        changes = ChangeSet()
        extra_before = {}
        for table, key, before in op.journal:
            after = self.working.get(table, key)
            if before is not None:
                extra_before[(table, key)] = before
            if before is None and after is not None:
                changes.inserts.append(Insert(after))
            elif before is not None and after is None:
                changes.deletes.append(Delete(table, key, before))
            elif before is not None and after is not None:
                old, new = before.values, after.values
                changed = {
                    c: (old.get(c), new.get(c)) for c in sorted(old.keys() | new.keys()) if old.get(c) != new.get(c)
                }
                if changed:
                    changes.updates.append(Update(table, key, changed))
        outside: set = set()
        problems = self.scope.violations(
            changes, self.original, self.working, extra_before=extra_before, outside=outside
        )
        if not problems:
            return
        if self.scope.policy in ("package", "connected"):
            raise ScopeError("; ".join(problems), self._package_guids(outside, extra_before))
        for problem in problems:
            op.warnings.append(EditWarning("scope", problem))

    def _package_guids(self, keys: set, extra_before: dict | None = None) -> list[str]:
        """The GUIDs of the ``t_package`` rows ``keys``, wherever they still stand (a deleted one: as it was)."""
        found = []
        for key in keys:
            record = (
                self.working.get("t_package", key)
                or self.original.get("t_package", key)
                or (extra_before or {}).get(("t_package", key))
            )
            guid = record.values.get("attr_ea_guid") if record is not None else None
            if guid:
                found.append(guid)
        return found

    def _rollback(self, journal: list[JournalEntry]) -> None:
        self.version += 1
        for table, key, before in reversed(journal):
            if self.working.get(table, key) is not None:
                self.working.remove(table, key)
            if before is not None:
                self.working.add(_clone(before))

    def last_deleted(self) -> list[Record]:
        """The rows the last logged operation deleted (from its journal: there before it, gone after), as they
        were; empty when nothing is logged."""
        if not self._done:
            return []
        return [
            before
            for table, key, before in self._done[-1].journal
            if before is not None and self.working.get(table, key) is None
        ]

    def changed_rows(self, index: int) -> list[JournalEntry]:
        """The rows logged operation ``index`` (0-based) changed, each ``(table, key, row before it)`` (None: it
        inserted the row), in the order it first changed them."""
        return list(self._done[index].journal)

    def undo(self) -> LoggedOp:
        if not self._done:
            raise InvalidOperationError("nothing to undo")
        done = self._done.pop()
        self._rollback(done.journal)
        undone = {id(w) for w in done.warnings}
        self.warnings = [w for w in self.warnings if id(w) not in undone]
        return self.log.pop()

    def revert(self, index: int) -> LoggedOp:
        """Take back logged operation ``index`` (0-based, any actor) as if it had never run, and return it.

        The operations after it are taken back too (their journals) and replayed with their logged times, GUIDs,
        resolved arguments, actors and serials under the session's scope and follow-on rules; the operations before
        it stay as they ran. If a later operation no longer applies (it named what the reverted one created, say), this
        raises ``DependsOnError("change <n> (<op>) depends on it: ...")`` (an ``InvalidOperationError``) with ``n``
        counted from 1 and ``depends_on`` the failing operation's 0-based index, chained to its own error; the session
        is as before: the same working copy, log and warnings, and ``version`` bumped (it never goes back). Anything
        other than an eaedit error (a bug) restores the session the same way and propagates unchanged."""
        from eaedit.changefile import replay  # the change file layer builds on this module

        if self._running is not None:
            raise InvalidOperationError("revert called while an operation is running")
        if not 0 <= index < len(self.log):
            raise NotFoundError(f"no change {index} to revert (the session has {len(self.log)})")
        saved = (self.working, self.log, self._done, self.warnings, self.version, dict(self._last_rid))
        reverted, later = self.log[index], self.log[index + 1 :]
        number, op = None, None
        try:
            undone = {id(w) for done in self._done[index:] for w in done.warnings}
            self.working = self.working.copy()
            for done in reversed(self._done[index:]):
                self._rollback(done.journal)
            self.log, self._done = self.log[:index], self._done[:index]
            self.warnings = [w for w in self.warnings if id(w) not in undone]
            for number, op in enumerate(later, index + 2):
                replay(self, [op], keep_serials=True)
        except BaseException as exc:
            self.working, self.log, self._done, self.warnings, _, self._last_rid = saved
            self.version += 1
            if op is None or not isinstance(exc, EaeditError):
                raise
            raise DependsOnError(f"change {number} ({op.name}) depends on it: {exc}", number - 1) from exc
        self.version += 1  # already past the saved one (rollbacks and replays count); one more for the revert
        return reverted

    # --- queries (read the working copy; not operations, so not logged) ---

    def get(self, identifier: str) -> dict:
        return query.get(self, identifier)

    def list(self, package: str | None = None, recursive: bool = True) -> list[dict]:
        return query.list_(self, package, recursive)

    def tree(self, package: str | None = None) -> str:
        return query.tree(self, package)

    def search(self, text: str, stereotype: str | None = None, type: str | None = None) -> list[dict]:
        return query.search(self, text, stereotype, type)

    def find_connectors(
        self,
        source: str | None = None,
        target: str | None = None,
        type: str | None = None,
        stereotype: str | None = None,
    ) -> list[dict]:
        return query.find_connectors(self, source, target, type, stereotype)

    # --- results ---

    def changes(self) -> ChangeSet:
        return diff(self.original, self.working)

    def _new_issues(self) -> list[Issue]:
        if self._baseline_issues is None:
            self._baseline_issues = {_issue_id(i) for i in check(self.original)}
        return [i for i in check(self.working) if _issue_id(i) not in self._baseline_issues]

    def _package_name(self, rs: RecordSet, ref: Ref) -> str:
        package = rs.owner_package(ref)
        return resolve.qualified_name(rs, package) if package is not None else REPOSITORY

    #: Where each table that decides what a diagram shows keeps its diagram reference.
    _DIAGRAM_COLUMNS = {"t_diagramobjects": "attr_diagram_id", "t_diagramlinks": "attr_diagramid"}

    def changed_diagrams(self, changes: ChangeSet | None = None) -> list[str]:
        """GUIDs of the diagrams that exist in the working copy and changed: their own row, objects, links or
        messages (removals included), an element or note they show, or a new connector between two they show."""
        changes = changes or self.changes()
        found: dict[str, None] = {}
        index: dict[Key, list[Ref]] | None = None

        def shown(ref: object) -> list[Ref]:
            """Diagrams showing element ``ref``; the index is built only when an element or connector changed."""
            nonlocal index
            if index is None:
                index = {}
                for row in self.working.records("t_diagramobjects"):
                    diagram, shown_object = row.values.get("attr_diagram_id"), row.values.get("attr_object_id")
                    # A dangling reference is kept raw by the loader: nothing to show for it.
                    if isinstance(diagram, Ref) and isinstance(shown_object, Ref):
                        index.setdefault(shown_object.key, []).append(diagram)
            return index.get(ref.key, []) if isinstance(ref, Ref) else []

        for change in [*changes.inserts, *changes.updates, *changes.deletes]:
            if isinstance(change, Insert):
                table, key, rs = change.record.table, change.record.key, self.working
            elif isinstance(change, Delete):
                table, key, rs = change.table, change.key, self.original
            else:
                table, key, rs = change.table, change.key, self.working
            if table == "t_diagram":
                found[key] = None
            elif table == "t_object":
                for ref in shown(Ref("t_object", key)):
                    found[ref.key] = None
            elif table in self._DIAGRAM_COLUMNS or table == "t_connector":
                row = rs.get(table, key)
                ref = row.values.get(self._DIAGRAM_COLUMNS.get(table, "attr_diagramid")) if row else None
                if isinstance(ref, Ref) and ref.table == "t_diagram":
                    found[ref.key] = None
                if isinstance(change, Insert) and table == "t_connector":
                    # EA draws a new connector on every diagram showing both its ends, link row or not.
                    start, end = (shown(row.values.get(c)) for c in ("attr_start_object_id", "attr_end_object_id"))
                    for diagram in start:
                        if diagram in end:
                            found[diagram.key] = None
        return [guid for guid in found if self.working.get("t_diagram", guid) is not None]

    def preview(self, render: bool | None = None) -> Preview:
        """What would change. ``render`` (default: when diagram rows changed) adds ``Preview.diagrams``."""
        changes = self.changes()
        touched: dict[str, int] = {}
        outside: dict[str, None] = {}
        refused: dict[str, None] = {}
        inside = self.scope.focus_packages(self.original, self.working) if self.scope.focus else None
        judged_by = self.scope.policy if self.scope.policy in ("package", "connected") else "connected"
        judge = Scope(self.scope.focus, judged_by)
        for change in [*changes.inserts, *changes.updates, *changes.deletes]:
            if isinstance(change, Insert):
                rs, ref = self.working, Ref(change.record.table, change.record.key)
            else:
                rs = self.original if isinstance(change, Delete) else self.working
                ref = Ref(change.table, change.key)
            name = self._package_name(rs, ref)
            touched[name] = touched.get(name, 0) + 1
            package = rs.owner_package(ref)
            if inside is not None and (package is None or package.key not in inside):
                outside[name] = None
                if name not in refused and judge.violations(_one(change), self.original, self.working):
                    refused[name] = None
        changed = self.changed_diagrams(changes) if render is not False else []
        diagrams = {}
        if changed and render is not False:
            from eaedit.diagrams.render import render_working  # renders with eaidl; keep it off the import path

            diagrams = render_working(self, changed)
        return Preview(
            changes,
            render_text(changes, self.original, self.working),
            self._new_issues(),
            [*self.warnings, *self._backend_warnings(changes)],
            touched,
            list(outside),
            diagrams,
            list(refused),
            judged_by,
            self._unwritable(changes),
        )

    def _unwritable(self, changes: ChangeSet) -> list[str]:
        """Why ``commit`` would not write ``changes`` to the model file (an XMI export only)."""
        return self.backend.check(changes) if isinstance(self.backend, XmiBackend) else []

    def _backend_warnings(self, changes: ChangeSet) -> list[EditWarning]:
        """What the model file's backend warns about before a write: an EA15 (provisional) XMI exporter, a lossy
        export format or option (``format_warnings``), and the changes an XMI export accepts but does not write
        (a stereotype definition row)."""
        if not isinstance(self.backend, XmiBackend):
            return []
        info = self.backend.info
        found = []
        if info.status == "provisional":
            found.append(EditWarning("provisional-exporter", provisional_warning(info).removeprefix("WARNING: ")))
        found += [EditWarning("xmi-format", warning.removeprefix("WARNING: ")) for warning in format_warnings(info)]
        found += [EditWarning("xmi-not-written", reason) for reason in self.backend.not_written(changes)]
        return found

    def commit(self) -> ChangeSet:
        changes = self.changes()
        outside: set = set()
        problems = self.scope.violations(changes, self.original, self.working, outside=outside)
        if problems and self.scope.policy in ("package", "connected"):
            raise ScopeError("; ".join(problems), self._package_guids(outside))
        errors = [i for i in self._new_issues() if i.severity == "error"]
        if errors:
            raise CommitRefusedError(errors)
        self.backend.apply(changes)
        self.version += 1
        if isinstance(self.backend, XmiBackend):
            # The file as re-read: it holds the columns EA derives from the edited ones (a role's end label).
            self.original = self.backend.load()
            self.original.meta["path"] = str(self.path)
            self.working = self.original.copy()
        else:
            self.original = self.working.copy()
        self._baseline_issues = None
        self._last_rid.clear()
        self._done.clear()
        self.log.clear()
        self.warnings.clear()
        return changes
