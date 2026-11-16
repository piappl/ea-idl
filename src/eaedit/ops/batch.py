"""Several operations as one: one log entry, one undo, one revert."""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from typing import Any

from eaedit.errors import InvalidOperationError
from eaedit.ops import OPERATIONS, operation


def _steps(ops: Sequence[Any]) -> list[tuple[str, dict]]:
    """``ops`` as ``(name, args)`` pairs, each checked against its operation's signature before any of them runs."""
    if isinstance(ops, (str, bytes)) or not isinstance(ops, Sequence) or not ops:
        raise InvalidOperationError("batch: ops must be a non-empty list of {op, args}")
    steps = []
    for number, step in enumerate(ops, 1):
        if not isinstance(step, dict) or not isinstance(step.get("op"), str) or set(step) - {"op", "args"}:
            raise InvalidOperationError(f"batch: operation {number} must be {{op: <name>, args: {{...}}}}")
        name, args = step["op"], step.get("args") or {}
        if not isinstance(args, dict):
            raise InvalidOperationError(f"batch: operation {number} ({name}): args must be a mapping")
        if name == "batch":
            raise InvalidOperationError(f"batch: operation {number}: a batch cannot hold another batch")
        fn = OPERATIONS.get(name)
        if fn is None:
            raise InvalidOperationError(f"batch: operation {number}: unknown operation {name!r}")
        try:
            inspect.signature(fn).bind(None, **args)
        except TypeError as exc:
            raise InvalidOperationError(f"batch: operation {number} ({name}): {exc}") from None
        steps.append((name, dict(args)))
    return steps


@operation("batch")
def batch(session, ops: Sequence[dict]) -> list[str | None]:
    """Run ``ops`` (each ``{op: <name>, args: {...}}``, as a change file logs an operation) in order as ONE
    operation: one log entry, one undo, one revert; if any fails, none of them stays. Each runs as it would on its
    own (its GUIDs minted in order, so a replay mints the same; its follow-ons; its warnings); what one decides
    itself (a default name, a free spot) is logged in its own arguments. A batch cannot hold another batch.

    Returns what each operation returned (its primary GUID, a DUID for ``place``), in order."""
    steps = _steps(ops)
    results: list[str | None] = []
    logged: list[dict] = []
    for name, args in steps:
        fn = OPERATIONS[name]
        with session.inner() as resolved:
            results.append(fn(session, **args))
        params = inspect.signature(fn).parameters
        logged.append({"op": name, "args": {**args, **{k: v for k, v in resolved.items() if k in params}}})
    if logged != [{"op": name, "args": args} for name, args in steps]:
        session.resolved("ops", logged)
    return results
