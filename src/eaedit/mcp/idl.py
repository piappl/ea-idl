"""eaidl's IDL of a session's working state, and the diff its staged changes make: IDL generated from the model as it
is and with the changes applied."""

from __future__ import annotations

import difflib
import logging
import re
import shutil
import tempfile
import textwrap
import warnings
from importlib.resources import as_file, files
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from eacore.backends import XmiBackend, is_xmi
from eacore.backends.sql import SqlBackend
from eacore.backends.xmi import format_warnings
from eacore.changes import Delete, Insert, Update
from eacore.records import RecordSet, Ref
from eacore.xmi.materialise import materialise
from eaedit import resolve
from eaidl.config import Configuration
from eaidl.generate import generate
from eaidl.load import ModelParser
from eaidl.utils import load_config


@dataclass
class IdlDiff:
    name: str
    diff: str = ""
    error: str | None = None
    outside_roots: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = []
        if self.error:
            parts.append(f"IDL diff unavailable: {self.error}")
        elif self.diff:
            parts.append(self.diff.rstrip("\n"))
        else:
            parts.append("No IDL differences.")
        if self.outside_roots:
            parts.append("changes outside the IDL roots: " + ", ".join(self.outside_roots))
        return "\n".join(parts)


def load(config_path: Path, overrides: dict[str, Any] | None = None) -> Configuration:
    """The eaidl config at ``config_path`` with ``overrides`` set over its top-level options.

    Raises ``ValueError`` naming what is wrong (an unreadable file, an unknown option, a value of the wrong type).
    """
    try:
        config = load_config(config_path)
    except ValueError as error:
        raise ValueError(error_text(error)) from None
    if not overrides:
        return config
    try:
        return Configuration.model_validate({**config.model_dump(), **overrides})
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'overrides'}: {e['msg']}" for e in error.errors())
        raise ValueError(f"bad overrides: {problems}") from None


def error_text(error: BaseException) -> str:
    message = " ".join(str(error).split()) or type(error).__name__
    cause = error.__cause__
    if cause is not None:
        message += f" ({type(cause).__name__}: {' '.join(str(cause).split())})"
    return message


def _generate(config: Configuration, path: Path) -> str:
    config = config.model_copy(update={"database_url": f"sqlite:///{path.as_posix()}"})
    # eaidl logs progress and warnings, and SQLAlchemy warns about the EA schema; keep them out of the caller's output.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return generate(config, ModelParser(config).load())
    finally:
        logging.disable(previous)


def _root_keys(rs: RecordSet, roots: list[str]) -> set[str]:
    """Keys of the packages eaidl takes as roots: matched by GUID when written ``{...}``, else by name."""
    found = set()
    for package in rs.records("t_package"):
        guid, name = package.key, package.values.get("attr_name")
        if any(root == guid if root.startswith("{") else root == name for root in roots):
            found.add(package.key)
    return found


def _under(rs: RecordSet, package: Ref, roots: set[str]) -> bool:
    seen = set()
    record = rs.resolve(package)
    while record is not None and record.key not in seen:
        if record.key in roots:
            return True
        seen.add(record.key)
        parent = record.values.get("attr_parent_id")
        record = rs.resolve(parent) if isinstance(parent, Ref) else None
    return False


REPOSITORY_WIDE = "(repository-wide)"


def _outside_roots(session, changes, roots: list[str]) -> list[str]:
    keys = _root_keys(session.working, roots) | _root_keys(session.original, roots)
    outside: dict[str, None] = {}
    repository_wide = False
    for change in [*changes.inserts, *changes.updates, *changes.deletes]:
        if isinstance(change, Insert):
            rs, table, key = session.working, change.record.table, change.record.key
        elif isinstance(change, Delete):
            rs, table, key = session.original, change.table, change.key
        else:
            rs, table, key = session.working, change.table, change.key
        row = rs.get(table, key)
        twin = resolve.twin_package(row) if row is not None else None
        if twin is not None and not isinstance(change, Update):
            continue  # a child package added or removed touches its twin row, which sits in the parent
        package = Ref("t_package", twin) if twin is not None else rs.owner_package(Ref(table, key))
        if package is None:
            repository_wide = True
        elif not _under(rs, package, keys):
            outside[resolve.qualified_name(rs, package)] = None
    return [*sorted(outside), *([REPOSITORY_WIDE] if repository_wide else [])]


def format_lines(session) -> list[str]:
    """``warning xmi-format: ...`` lines for an XMI export in a lossy format or made with a lossy option
    (``format_warnings``); empty for a repository or a full XMI 2.1 export. The copy eaidl reads does not carry them."""
    if not isinstance(session.backend, XmiBackend):
        return []
    return [f"warning xmi-format: {w.removeprefix('WARNING: ')}" for w in format_warnings(session.backend.info)]


def _copy_model(path: Path, directory: str) -> Path:
    """A ``.qea`` copy of the model in ``directory``: a byte copy of a repository, a materialised one of an XMI."""
    if is_xmi(path):
        copy = Path(directory) / f"{path.stem}.qea"
        with as_file(files("eacore") / "data" / "empty.qea") as template:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # dropped connectors are reported by the reader, not by every copy
                materialise(XmiBackend(path).load(), template, copy)
        return copy
    copy = Path(directory) / path.name
    shutil.copyfile(path, copy)
    # A model EA has open may be in WAL mode: its latest pages are in the -wal file.
    for suffix in ("-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            shutil.copyfile(side, copy.with_name(copy.name + suffix))
    return copy


def _apply(copy: Path, changes) -> None:
    if changes.is_empty():
        return
    backend = SqlBackend.for_file(copy)
    try:
        backend.load()
        backend.apply(changes)
    finally:
        backend.close()


class Prepared:
    """What generating a session's IDL needs, taken from the session at one moment: a copy of its model file and its
    staged changes. Taking it costs a file copy (a fraction of a second for an XMI model, which is materialised), so
    a caller may hold a lock for it; generating from it takes seconds and needs nothing of the session, so another
    thread may change the session meanwhile. ``close`` removes the copy."""

    def __init__(self, session) -> None:
        self.name = Path(session.path).stem
        self._directory = tempfile.TemporaryDirectory(prefix="eaedit-idl-")
        try:
            self.model = _copy_model(Path(session.path), self._directory.name)
            self.changes = session.changes()
        except BaseException:
            self._directory.cleanup()
            raise

    def close(self) -> None:
        self._directory.cleanup()

    def __enter__(self) -> Prepared:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def prepared_text(prepared: Prepared, config: Configuration) -> str:
    """The IDL of the prepared working state (the model with the staged changes). Raises what eaidl raises."""
    with tempfile.TemporaryDirectory(prefix="eaedit-idl-") as directory:
        copy = _copy_model(prepared.model, directory)
        _apply(copy, prepared.changes)
        return _generate(config, copy)


def roots_outside(session, config: Configuration | Path) -> tuple[Configuration | Path, list[str]]:
    """``config`` loaded, and the packages the session's changes touch outside its roots (``IdlDiff.outside_roots``),
    for ``prepared_diff``; needs the session, so call it where the session is safe to read. Never raises: a config
    that does not load comes back as given, for ``prepared_diff`` to report, and a failure leaves the list empty."""
    try:
        if isinstance(config, Path):
            config = load_config(config)
        return config, _outside_roots(session, session.changes(), list(config.root_packages))
    except Exception:  # prepared_diff reports a config that does not load
        return config, []


def prepared_diff(
    prepared: Prepared, config: Configuration | Path, after: str | None = None, outside_roots: list[str] | None = None
) -> IdlDiff:
    """The IDL diff of the prepared changes (``after``: the working state's IDL when already generated). Never raises:
    every failure comes back as ``error``; ``outside_roots`` (see ``roots_outside``) is passed through."""
    result = IdlDiff(prepared.name, outside_roots=list(outside_roots or []))
    try:
        if isinstance(config, Path):
            config = load_config(config)
        with tempfile.TemporaryDirectory(prefix="eaedit-idl-") as before_dir:
            before = _generate(config, _copy_model(prepared.model, before_dir))
        if after is None:
            after = prepared_text(prepared, config)
    except Exception as error:  # eaidl raises whatever it likes on a model it cannot generate from
        result.error = f"{type(error).__name__}: {error_text(error)}"
        return result
    result.diff = _unified(prepared.name, before, after)
    return result


class PreparedDiffs:
    """The IDL diffs of a session's changes for several configs, as ``idl_diff`` makes each: what they need is taken
    from the session when made (under a lock, see ``Prepared``), ``generate`` runs without the session. Never
    raises: a model that cannot be copied, like a config that does not load, is each diff's ``error``."""

    def __init__(self, session, configs: list[Configuration | Path]) -> None:
        self.name = Path(session.path).stem
        self._started = [roots_outside(session, config) for config in configs]
        self._prepared: Prepared | None = None
        self._error: str | None = None
        if not configs:
            return  # nothing to generate: no copy
        try:
            self._prepared = Prepared(session)
        except Exception as error:  # an XMI export that cannot be materialised, a file that cannot be copied
            self._error = f"{type(error).__name__}: {error_text(error)}"

    def generate(self) -> list[IdlDiff]:
        """One diff per config, in order; call it once (it removes the copy)."""
        prepared, self._prepared = self._prepared, None
        if prepared is None:
            error = self._error or "the IDL diffs were generated already"
            return [IdlDiff(self.name, error=error, outside_roots=outside) for _, outside in self._started]
        try:
            return [prepared_diff(prepared, config, outside_roots=outside) for config, outside in self._started]
        finally:
            prepared.close()

    def close(self) -> None:
        """Remove the copy without generating (``generate`` removes it too)."""
        prepared, self._prepared = self._prepared, None
        if prepared is not None:
            prepared.close()


def _unified(name: str, before: str, after: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            f"before/{name}.idl",
            f"after/{name}.idl",
        )
    )


def idl_text(session, config: Configuration) -> str:
    """The IDL eaidl generates for ``config`` from the session's working state (the model with its staged changes).

    Raises what eaidl raises. The model file is only copied, never opened by eaidl.
    """
    with Prepared(session) as prepared:
        return prepared_text(prepared, config)


def idl_diff(session, config: Configuration | Path, after: str | None = None) -> IdlDiff:
    """Unified diff of the IDL for ``config`` (or the config file at that path) before and after the session's
    staged changes. ``after``, when given, is the IDL already generated from the working state (as ``idl_text``
    returns it) and is not generated again.

    Never raises: every failure comes back as ``error``. The model file is only copied, never opened by eaidl.
    """
    name = Path(session.path).stem
    result = IdlDiff(name)
    try:
        if isinstance(config, Path):
            config = load_config(config)
        changes = session.changes()
        result.outside_roots = _outside_roots(session, changes, list(config.root_packages))
        with (
            tempfile.TemporaryDirectory(prefix="eaedit-idl-") as before_dir,
            tempfile.TemporaryDirectory(prefix="eaedit-idl-") as after_dir,
        ):
            before = _generate(config, _copy_model(session.path, before_dir))
            if after is None:
                copy = _copy_model(session.path, after_dir)
                _apply(copy, changes)
                after = _generate(config, copy)
    except Exception as error:  # eaidl raises whatever it likes on a model it cannot generate from
        result.error = f"{type(error).__name__}: {error_text(error)}"
        return result
    result.diff = _unified(name, before, after)
    return result


_DECLARATION = re.compile(
    r"^(?P<indent>\s*)(?:(?:struct|enum|union|interface|exception|bitmask|bitset)\s+(?P<name>\w+)|typedef\b.*?(?P<alias>\w+)\s*(?:\[[^\]]*\]\s*)*;)"
)
_MODULE = re.compile(r"^(\s*)module\s+(\w+)")
_MEMBER = re.compile(r"(\w+)\s*(?:\[[^\]]*\]\s*)*[;,]?\s*$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _with_notes(lines: list[str], at: int) -> int:
    """The first line of the annotations and comments directly above line ``at`` that sit at its indent; a block
    comment is taken whole, from its ``/*`` to its ``*/``."""
    start, depth = at, _indent(lines[at])
    while start > 0:
        above = lines[start - 1]
        text = above.strip()
        if _indent(above) != depth:
            break
        if text.endswith("*/"):
            opener = next((n for n in range(start - 1, -1, -1) if lines[n].lstrip().startswith("/*")), None)
            if opener is None or _indent(lines[opener]) != depth:
                break
            start = opener
        elif text.startswith(("@", "//")):
            start -= 1
        else:
            break
    return start


def element_idl(text: str, name: str, modules: list[str], attribute: str | None = None) -> str | None:
    """The part of generated IDL ``text`` that declares ``name`` (with its annotations) in the module chain
    ``modules`` (outermost first; a chain that agrees at its inner end is enough, as eaidl may leave out roots);
    with ``attribute``, only that member's line. None when ``text`` has no such declaration."""
    lines = text.splitlines()
    stack: list[tuple[int, str]] = []
    best: tuple[int, bool, int, int] | None = None  # (agreement, has body, line, end) of the best declaration
    for at, line in enumerate(lines):
        if not line.strip():
            continue
        while stack and stack[-1][0] >= _indent(line):
            stack.pop()
        module = _MODULE.match(line)
        if module:
            stack.append((len(module.group(1)), module.group(2)))
            continue
        found = _DECLARATION.match(line)
        if not found or (found.group("name") or found.group("alias")) != name:
            continue
        chain = [m for _, m in stack]
        agree = 0
        while agree < min(len(chain), len(modules)) and chain[-1 - agree] == modules[-1 - agree]:
            agree += 1
        if agree < min(len(chain), len(modules)):
            continue  # an inner module differs: another declaration of that name
        end = at
        if "{" in line and not line.rstrip().endswith(";"):
            end = next(
                (
                    n
                    for n in range(at + 1, len(lines))
                    if _indent(lines[n]) == _indent(line) and lines[n].lstrip().startswith("}")
                ),
                len(lines) - 1,
            )
        body = end > at or ("{" in line and line.rstrip().endswith("}"))
        if best is None or (agree, body) > best[:2]:
            best = (agree, body, at, end)
    if best is None:
        return None
    _, _, at, end = best
    if attribute is None:
        return textwrap.dedent("\n".join(lines[_with_notes(lines, at) : end + 1])) + "\n"
    for n in range(at + 1, end):
        if lines[n].lstrip().startswith(("@", "//", "/*", "*")):
            continue
        member = _MEMBER.search(lines[n])
        if member and member.group(1) in (attribute, f"{name}_{attribute}"):
            return textwrap.dedent("\n".join(lines[_with_notes(lines, n) : n + 1])) + "\n"
    return None
