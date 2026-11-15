"""Storage backends for eacore records."""

from pathlib import Path

from eacore.backends.sql import (
    ConcurrentModificationError,
    NotAnEaRepositoryError,
    RepositoryLockedError,
    SqlBackend,
    load_file,
)
from eacore.backends.xmi import XmiBackend, XmiPatchError

#: how much of a file ``open_backend`` reads to tell an XMI export from a repository
_SNIFF = 4096


def is_xmi(path: str | Path) -> bool:
    """Whether ``path`` holds an XML document (an XMI export, or another XML format ``XmiBackend`` names when it
    refuses it): its first bytes, after an optional UTF-8 BOM and whitespace, are ``<``. A repository starts with
    ``SQLite format 3``."""
    with open(path, "rb") as fh:
        head = fh.read(_SNIFF)
    return head.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<")


def open_backend(path: str | Path, *, allow_unverified: bool = False) -> SqlBackend | XmiBackend:
    """The backend for the model at ``path``: ``XmiBackend`` for an XML file (by content, not extension),
    else ``SqlBackend``. ``allow_unverified`` lets an XMI backend write a file from an unverified exporter."""
    if Path(path).is_file() and is_xmi(path):
        return XmiBackend(path, allow_unverified=allow_unverified)
    return SqlBackend.for_file(path)


__all__ = [
    "ConcurrentModificationError",
    "NotAnEaRepositoryError",
    "RepositoryLockedError",
    "SqlBackend",
    "XmiBackend",
    "XmiPatchError",
    "is_xmi",
    "load_file",
    "open_backend",
]
