"""Use an EA XMI 2.1 export as eaidl's model source.

eaidl reads models through SQLAlchemy, so an XMI file is first materialised into a temporary
``.qea`` (GUIDs kept, integer ids reallocated). Commands run unchanged against that file; for a
write, the difference between the temporary ``.qea`` before and after is patched back into the
XMI by ``XmiBackend``, which only changes the note values involved.
"""

from __future__ import annotations

import tempfile
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import as_file, files
from pathlib import Path

import click

from eacore.backends.sql import load_file
from eacore.backends.xmi import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet
from eacore.diff import diff
from eacore.records import RecordSet, key_str
from eacore.translate import UnresolvedReferenceError
from eacore.xmi.document import UnsupportedXmiError
from eacore.xmi.materialise import DanglingReferenceError, materialise
from eacore.xmi.reader import EDITABLE
from eaidl.config import Configuration

XMI_SCHEME = "xmi://"


def is_xmi(database_url: str) -> bool:
    """True for ``xmi://PATH`` or a plain path ending in ``.xmi``."""
    return database_url.startswith(XMI_SCHEME) or database_url.lower().endswith(".xmi")


def xmi_path(database_url: str) -> Path:
    """The file an XMI ``database_url`` names."""
    if database_url.startswith(XMI_SCHEME):
        return Path(database_url[len(XMI_SCHEME) :])
    return Path(database_url)


@dataclass
class MaterialisedXmi:
    backend: XmiBackend
    qea_path: Path
    #: Records of ``qea_path`` straight after materialising, before any command changed it.
    before: RecordSet


#: eacore errors that mean the XMI cannot be used as a model source; shown as a message, not a traceback
_UNREADABLE = (UnsupportedXmiError, DanglingReferenceError, UnresolvedReferenceError)


def _unreadable(path: Path, error: Exception) -> click.ClickException:
    """``error`` as a one-line CLI error naming ``path`` once."""
    # a KeyError's str() is its repr; its message is args[0]
    detail = str(error.args[0]) if isinstance(error, KeyError) and error.args else str(error)
    if str(path) not in detail:
        detail = f"{path}: {detail}"
    return click.ClickException(f"cannot read the XMI model: {detail}")


@contextmanager
def materialised(config: Configuration) -> Iterator[tuple[Configuration, MaterialisedXmi | None]]:
    """Yield ``config`` pointed at a temporary ``.qea`` built from its XMI, or ``(config, None)``.

    The temporary directory is removed on exit. An XMI eacore cannot read or materialise raises
    ``click.ClickException`` naming the file.
    """
    if not is_xmi(config.database_url):
        yield config, None
        return
    path = xmi_path(config.database_url)
    try:
        backend = XmiBackend.for_file(path)
        records = backend.load()
    except _UNREADABLE as error:
        raise _unreadable(path, error) from error
    if backend.info.status == "unknown":
        warnings.warn(
            f"{backend.path}: exporter {backend.info.exporter_id!r} is not verified; "
            "notes are read, writes need --allow-unverified",
            UserWarning,
            stacklevel=3,
        )
    # ignore_cleanup_errors: a file still held open (Windows) must not fail a finished command
    with tempfile.TemporaryDirectory(prefix="eaidl-xmi-", ignore_cleanup_errors=True) as tmp:
        qea = Path(tmp) / f"{backend.path.stem}.qea"
        with as_file(files("eacore") / "data" / "empty.qea") as template:
            try:
                materialise(records, template, qea)
            except _UNREADABLE as error:
                raise _unreadable(path, error) from error
        before = load_file(qea)
        url = f"sqlite+pysqlite:///{qea.resolve().as_posix()}"
        model_config = config.model_copy(update={"database_url": url, "source_url": config.model_source})
        yield model_config, MaterialisedXmi(backend, qea, before)


def write_back(m: MaterialisedXmi, dest: Path | None, *, allow_unverified: bool) -> ChangeSet:
    """Patch what changed in ``m.qea_path`` into the XMI (``dest=None``: in place); return the changes.

    Only note columns (``EDITABLE``) can be written; anything else raises ``XmiPatchError`` and
    nothing is written. An empty change set writes nothing.
    """
    changes = diff(m.before, load_file(m.qea_path))
    for insert in changes.inserts:
        raise XmiPatchError(f"cannot insert {insert.record.table} {key_str(insert.record.key)} into XMI")
    for delete in changes.deletes:
        raise XmiPatchError(f"cannot delete {delete.table} {key_str(delete.key)} from XMI")
    for update in changes.updates:
        for column in update.changes:
            if column not in EDITABLE.get(update.table, frozenset()):
                raise XmiPatchError(f"{update.table} {key_str(update.key)} {column}: column is not editable in XMI")
    if changes.is_empty():
        return changes
    m.backend.apply(changes, dest, allow_unverified=allow_unverified)
    return changes
