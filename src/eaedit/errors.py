"""Exceptions and warnings raised by eaedit."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


class EaeditError(Exception):
    """Base class for every eaedit failure."""


class NotFoundError(EaeditError, LookupError):
    pass


class AmbiguousNameError(EaeditError, LookupError):
    def __init__(self, name: str, candidates: list[str]) -> None:
        self.name = name
        self.candidates = sorted(candidates)
        super().__init__(f"{name!r} is ambiguous: {', '.join(self.candidates)}")


class ScopeError(EaeditError):
    """A change falls outside the session's focus.

    ``outside``: GUIDs of the packages owning what the change reached outside the focus (sorted), the packages a
    wider focus would need; empty when they cannot be told (an owner that does not resolve)."""

    def __init__(self, message: str, outside: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.outside = sorted(set(outside))


class InvalidOperationError(EaeditError, ValueError):
    pass


class DependsOnError(InvalidOperationError):
    """A revert refused because a later logged operation no longer applies without the reverted one.

    ``depends_on``: that operation's index in the log (0-based, as ``Session.log`` and the UI's change list number
    them); the message counts from 1 (``change <depends_on + 1> (<op>) depends on it: <reason>``)."""

    def __init__(self, message: str, depends_on: int) -> None:
        super().__init__(message)
        self.depends_on = depends_on


class CommitRefusedError(EaeditError):
    def __init__(self, issues: list) -> None:
        self.issues = issues
        super().__init__(f"commit refused: {len(issues)} integrity error(s)")


@dataclass(frozen=True)
class EditWarning:
    code: str
    message: str
    target: str | None = None
    rule_source: str | None = None

    def __str__(self) -> str:
        text = f"{self.code}: {self.message}"
        if self.target:
            text += f" [{self.target}]"
        if self.rule_source:
            text += f" ({self.rule_source})"
        return text
