"""Record parity: how records read from an XMI export differ from the ``.qea`` it was exported from.

The ``.qea`` side is scoped to what the export can hold: the packages present in the XMI records,
every ``.qea`` record whose ``RecordSet.owner_package`` is one of them, and each of those packages'
own ``t_object`` row (``attr_pdata1`` refers to the package). The package row is needed because an
exported root package's object row is owned by its parent package, which is outside the export,
yet EA exports it with the package.

Rows are matched by key. Columns are compared exactly: a column a record does not hold reads as
``None`` (as in ``eacore.diff``), and ``None``, ``""`` and ``0`` are all different values.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from eacore.records import Key, Record, RecordSet, Ref

GapKind = Literal["missing_row", "extra_row", "column"]


@dataclass(frozen=True)
class Gap:
    """``count`` rows of ``table`` missing from the XMI, extra in it, or differing in ``column``.

    ``column`` is None for row gaps.
    """

    table: str
    column: str | None
    kind: GapKind
    count: int


def _is_package_object(record: Record, packages: set[Key]) -> bool:
    pdata1 = record.values.get("attr_pdata1")
    return isinstance(pdata1, Ref) and pdata1.table == "t_package" and pdata1.key in packages


def _scope(xmi: RecordSet, qea: RecordSet) -> dict[str, dict[Key, Record]]:
    """``.qea`` records an export of ``xmi``'s packages can hold, by table and key."""
    packages = xmi.keys("t_package")
    scoped: dict[str, dict[Key, Record]] = {}
    for table in qea.tables():
        for record in qea.records(table):
            if table == "t_package":
                inside = record.key in packages
            elif table == "t_object" and _is_package_object(record, packages):
                inside = True
            else:
                owner = qea.owner_package(Ref(table, record.key))
                inside = owner is not None and owner.key in packages
            if inside:
                scoped.setdefault(table, {})[record.key] = record
    return scoped


def compare_to_qea(xmi: RecordSet, qea: RecordSet) -> list[Gap]:
    """Gaps between ``xmi`` and the scoped ``qea``, sorted by table, kind and column."""
    scoped = _scope(xmi, qea)
    rows: Counter[tuple[str, GapKind]] = Counter()
    columns: Counter[tuple[str, str]] = Counter()
    for table in sorted(set(scoped) | set(xmi.tables())):
        theirs = scoped.get(table, {})
        mine = xmi.keys(table)
        rows[(table, "missing_row")] += len(theirs.keys() - mine)
        rows[(table, "extra_row")] += len(mine - theirs.keys())
        for key in mine & theirs.keys():
            a, b = xmi.get(table, key).values, theirs[key].values
            for column in a.keys() | b.keys():
                x, y = a.get(column), b.get(column)
                # type() too: in Python 0 == False and 1 == 1.0, which a .qea column never confuses
                if x != y or type(x) is not type(y):
                    columns[(table, column)] += 1
    gaps = [Gap(table, None, kind, n) for (table, kind), n in rows.items() if n]
    gaps += [Gap(table, column, "column", n) for (table, column), n in columns.items()]
    return sorted(gaps, key=lambda g: (g.table, g.kind, g.column or ""))


def apply_known_gaps(gaps: list[Gap], known: dict[tuple[str, str | None, str], str]) -> list[Gap]:
    """``gaps`` without those whose ``(table, column, kind)`` is a key of ``known`` (whose value is the reason)."""
    return [g for g in gaps if (g.table, g.column, g.kind) not in known]
