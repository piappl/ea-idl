"""The review screen's routes: the session's changes grouped by item with the diagrams each affects, integrity issues
and warnings, and a diagram as the model file has it (before) and as the session has it (after) with change marks.

The review is built once per session version, from each operation's own journal (the rows it changed) and lookup
tables over the placements: no per-change scan of the model."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from fastapi import APIRouter, HTTPException, Request

from eacore.records import Key, Record, Ref
from eacore.tablemap import EA_TABLEMAP
from eaedit.errors import EaeditError
from eaedit.mcp.workspace import Workspace
from eaedit.resolve import guid_of
from eaedit.ui import changes, read
from eaedit.ui.edit import with_workspace
from eaedit.ui.index import index_for
from eaedit.ui.schemas import (
    DiagramView,
    IssueOut,
    Review,
    ReviewChange,
    ReviewDiagram,
    ReviewGroup,
    ReviewMarks,
)

router = APIRouter(prefix="/api/models/{model}")

#: Item tables, in the order a GUID shared by several rows (a package and its ``t_object`` twin) picks them.
_ITEM_ORDER = ("t_package", "t_object", "t_attribute", "t_connector", "t_diagram")
_KIND = {
    "t_package": "package",
    "t_object": "element",
    "t_attribute": "attribute",
    "t_connector": "connector",
    "t_diagram": "diagram",
}
#: The key under which the built review sits in the read index's ``derived``.
_DERIVED = "review"


class _Rows:
    """Rows as the working copy has them, else the model file, else the last journal that saw them (a row the
    session inserted and later deleted)."""

    def __init__(self, session) -> None:
        self.session = session
        self.seen: dict[tuple[str, Key], Record] = {}
        for index in range(len(session.log)):
            for table, key, before in session.changed_rows(index):
                if before is not None:
                    self.seen[(table, key)] = before
        self._seen_guids: dict[str, list[Ref]] | None = None

    def get(self, table: str, key: Key) -> Record | None:
        s = self.session
        return s.working.get(table, key) or s.original.get(table, key) or self.seen.get((table, key))

    def resolve(self, value) -> Record | None:
        return self.get(value.table, value.key) if isinstance(value, Ref) else None

    def by_guid(self, guid: str) -> Record | None:
        if self._seen_guids is None:
            self._seen_guids = {}
            for (table, key), record in self.seen.items():
                found = guid_of(record)
                if found:
                    self._seen_guids.setdefault(found, []).append(Ref(table, key))
        for refs in (
            self.session.working.by_guid(guid),
            self.session.original.by_guid(guid),
            self._seen_guids.get(guid, []),
        ):
            record = _preferred(refs, self.resolve)
            if record is not None:
                return record
        return None

    def owner(self, record: Record) -> Record | None:
        spec = EA_TABLEMAP.spec(record.table)
        if spec.owner is None:
            return None
        value = record.values.get(spec.owner)
        if isinstance(value, Ref):
            return self.resolve(value)
        if spec.owner_is_guid and isinstance(value, str):
            return self.by_guid(value)
        return None

    def item_of(self, record: Record | None) -> Record | None:
        """The nearest item row at or above ``record``."""
        seen: set = set()
        while record is not None and record.table not in _KIND and (record.table, record.key) not in seen:
            seen.add((record.table, record.key))
            record = self.owner(record)
        return record if record is not None and record.table in _KIND else None


def _preferred(refs: Iterable[Ref], resolve) -> Record | None:
    items = sorted((r for r in refs if r.table in _KIND), key=lambda r: _ITEM_ORDER.index(r.table))
    for ref in items:
        record = resolve(ref)
        if record is not None:
            return record
    return None


def _placements(records: Iterable[Record]) -> dict[Key, list[Key]]:
    """Diagram keys by the key of the element each diagram shows."""
    shown: dict[Key, list[Key]] = {}
    for row in records:
        diagram, element = row.values.get("attr_diagram_id"), row.values.get("attr_object_id")
        if isinstance(diagram, Ref) and isinstance(element, Ref):
            shown.setdefault(element.key, []).append(diagram.key)
    return shown


@dataclass
class _Built:
    review: Review
    #: The GUIDs of the elements and connectors each change (by serial) touched: what its diagram marks cover.
    touched: dict[int, set[str]] = field(default_factory=dict)


class _Builder:
    def __init__(self, session) -> None:
        self.session = session
        self.rows = _Rows(session)
        index = index_for(session)
        working: dict[Key, list[Key]] = {}
        for diagram, rows in index.objects_by_diagram.items():
            for row in rows:
                element = row.values.get("attr_object_id")
                if isinstance(element, Ref):
                    working.setdefault(element.key, []).append(diagram.key)
        #: Diagram keys showing an element (by key): as the session has them, and as the model file has them.
        self.shown = (working, _placements(session.original.records("t_diagramobjects")))

    def _showing(self, element: Key) -> list[Key]:
        return [d for side in self.shown for d in side.get(element, [])]

    def _connector_diagrams(self, conn: Record) -> list[Key]:
        start, end = (conn.values.get(c) for c in ("attr_start_object_id", "attr_end_object_id"))
        if not isinstance(start, Ref) or not isinstance(end, Ref):
            return []
        found: list[Key] = []
        for side in self.shown:
            ends = set(side.get(end.key, []))
            found += [d for d in side.get(start.key, []) if d in ends]
        return found

    def change(self, index: int) -> tuple[list[str], set[str]]:
        """The diagrams change ``index`` affects (GUIDs, in the order found) and the elements and connectors it
        touched (GUIDs)."""
        rows = self.rows
        diagrams: dict[Key, None] = {}
        touched: set[str] = set()

        def item(record: Record | None) -> None:
            if record is None:
                return
            if record.table == "t_attribute":
                record = rows.owner(record)  # its element's compartment shows it
                if record is None or record.table != "t_object":
                    return
            if record.table == "t_object":
                diagrams.update(dict.fromkeys(self._showing(record.key)))
            elif record.table == "t_connector":
                diagrams.update(dict.fromkeys(self._connector_diagrams(record)))
            elif record.table == "t_diagram":
                diagrams[record.key] = None
                return
            else:
                return
            guid = guid_of(record)
            if guid:
                touched.add(guid)

        for table, key, _ in self.session.changed_rows(index):
            record = rows.get(table, key)
            if record is None:
                continue
            if table in ("t_diagramobjects", "t_diagramlinks"):
                column = "attr_diagram_id" if table == "t_diagramobjects" else "attr_diagramid"
                diagram = record.values.get(column)
                if isinstance(diagram, Ref):
                    diagrams[diagram.key] = None
                shown = record.values.get("attr_object_id" if table == "t_diagramobjects" else "attr_connectorid")
                found = rows.resolve(shown)
                if found is not None and guid_of(found):
                    touched.add(guid_of(found))
                continue
            item(rows.item_of(record))
        guids = []
        for key in diagrams:
            record = rows.get("t_diagram", key)
            guid = guid_of(record) if record is not None else None
            if guid and guid not in guids:
                guids.append(guid)
        return guids, touched

    def subject(self, index: int, op) -> Record | None:
        """The item the change is grouped under: its subject (an attribute: its element), else the first item it
        changed."""
        guid = changes.subject_guid(self.session, op)
        record = self.rows.by_guid(guid) if guid else None
        if record is None:
            for table, key, _ in self.session.changed_rows(index):
                record = self.rows.item_of(self.rows.get(table, key))
                if record is not None:
                    break
        if record is not None and record.table == "t_attribute":
            owner = self.rows.owner(record)
            if owner is not None and owner.table == "t_object":
                return owner
        return record

    def group(self, record: Record | None, name_of_op: str) -> ReviewGroup:
        if record is None:
            return ReviewGroup(guid="", kind="element", name=name_of_op, change="modified", changes=[])
        s = self.session
        guid = guid_of(record) or ""
        ref = Ref(record.table, record.key)
        now, was = s.working.resolve(ref), s.original.resolve(ref)
        change = "modified" if now is not None and was is not None else "new" if now is not None else "deleted"
        shown = now if change != "deleted" else was or record
        if record.table == "t_package":
            icon = "package"
        elif record.table == "t_diagram":
            icon = "diagram"
        elif record.table == "t_object" and now is not None:
            icon = read.icon_of(s, shown)
        elif record.table == "t_object":  # gone from the working copy: its icon from the row as it was
            stereotype = shown.values.get("attr_stereotype") or ""
            icon = read.IDL_ICONS.get(stereotype) or read.TYPE_ICONS.get(shown.values.get("attr_object_type"), "other")
        else:
            icon = "other"
        return ReviewGroup(guid=guid, kind=_KIND[record.table], name=_name(shown), icon=icon, change=change, changes=[])


def _name(record: Record) -> str | None:
    name = record.values.get("attr_name")
    if record.table == "t_connector" and not name:
        return record.values.get("attr_connector_type") or "connector"
    return name


def _build(session) -> _Built:
    builder = _Builder(session)
    groups: dict[str, ReviewGroup] = {}
    built = _Built(review=Review(groups=[], issues=[], warnings=[], outside_focus=[], pending=len(session.log)))
    for index, op in enumerate(session.log):
        subject = builder.subject(index, op)
        guid = (guid_of(subject) if subject is not None else None) or ""
        group = groups.get(guid)
        if group is None:
            group = groups[guid] = builder.group(subject, op.name)
        diagrams, touched = builder.change(index)
        built.touched[op.serial] = touched
        group.changes.append(
            ReviewChange(
                index=index,
                serial=op.serial,
                actor=op.actor,
                at=op.at,
                summary=changes.summary(session, op),
                op=op.name,
                diagrams=diagrams,
            )
        )
    preview = session.preview(render=False)
    issues = []
    for issue in preview.new_issues:
        item = builder.rows.item_of(builder.rows.resolve(issue.ref)) if issue.ref is not None else None
        issues.append(
            IssueOut(
                severity=issue.severity,
                rule=issue.rule,
                message=issue.message,
                item=guid_of(item) if item is not None else None,
            )
        )
    built.review = Review(
        groups=list(groups.values()),
        issues=issues,
        warnings=[str(w) for w in preview.warnings],
        outside_focus=list(preview.outside_focus),
        pending=len(session.log),
        session_id=session.session_id,
    )
    return built


def built_for(session) -> _Built:
    """The review of ``session`` as of its version, built on first use (kept in its read index)."""
    derived = index_for(session).derived
    built = derived.get(_DERIVED)
    if built is None:
        built = derived[_DERIVED] = _build(session)
    return built


@router.get("/review", response_model=Review)
def review(request: Request, model: str) -> Review:
    def run(workspace: Workspace) -> Review:
        session = workspace.session
        if session is None:
            return Review(groups=[], issues=[], warnings=[], outside_focus=[], pending=0)
        return built_for(session).review

    return with_workspace(request, model, run, write=False)


def _view(session, guid: str) -> DiagramView | None:
    try:
        return read.diagram(session, guid)
    except EaeditError:
        return None  # not on this side


def _element_state(session, guid: str) -> tuple | None:
    """What a diagram draws of an element besides its placement: its row, attributes, tags and stereotypes."""
    record = _preferred(session.working.by_guid(guid), session.working.resolve)
    if record is None:
        return None
    index = index_for(session)
    ref = Ref(record.table, record.key)
    attributes = [
        (a.values, [t.values for t in index.tags_by_owner.get(Ref("t_attribute", a.key), [])])
        for a in index.attributes_by_owner.get(ref, [])
    ]
    tags = [t.values for t in index.tags_by_owner.get(ref, [])]
    xref = index.stereotype_xref(guid)
    return record.values, attributes, tags, xref.values if xref is not None else None


def _connector_state(session, guid: str) -> tuple | None:
    record = _preferred(session.working.by_guid(guid), session.working.resolve)
    if record is None:
        return None
    tags = index_for(session).tags_by_owner.get(Ref(record.table, record.key), [])
    return record.values, [t.values for t in tags]


def marks(before, after, old: DiagramView | None, new: DiagramView | None, only: set[str] | None = None) -> ReviewMarks:
    """How diagram ``old`` (in ``before``) and ``new`` (in ``after``) differ, by element and connector GUID; ``only``:
    just these GUIDs."""

    def placed(view: DiagramView | None) -> dict[str, list]:
        found: dict[str, list] = {}
        for o in view.objects if view is not None else []:
            if o.element:
                found.setdefault(o.element, []).append(o.rect)
        return found

    def lines(view: DiagramView | None) -> list[str]:
        return [line.connector for line in view.lines] if view is not None else []

    result = ReviewMarks()
    was, now = placed(old), placed(new)
    for guid, rects in now.items():
        if guid not in was:
            result.added.append(guid)
        elif sorted(rects) != sorted(was[guid]) or _element_state(before, guid) != _element_state(after, guid):
            result.changed.append(guid)
    result.removed += [guid for guid in was if guid not in now]
    old_lines, new_lines = lines(old), lines(new)
    for guid in new_lines:
        if guid not in old_lines:
            result.added.append(guid)
        elif _connector_state(before, guid) != _connector_state(after, guid):
            result.changed.append(guid)
    result.removed += [guid for guid in old_lines if guid not in new_lines]
    if only is not None:
        for kind in (result.added, result.changed, result.removed):
            kind[:] = [guid for guid in kind if guid in only]
    return result


@router.get(
    "/review/diagrams/{guid}",
    response_model=ReviewDiagram,
    responses={404: {"description": "no such diagram on either side, or no change with that serial"}},
)
def review_diagram(
    request: Request, model: str, guid: str, side: Literal["before", "after"], change: int | None = None
) -> ReviewDiagram:
    """Diagram ``guid`` as the model file has it (``before``) or as the session has it (``after``), with the marks
    of what differs between the two; ``change`` (a serial): only the marks of the items that change touched."""

    def run(workspace: Workspace) -> ReviewDiagram:
        session = workspace.session
        before = workspace.snapshot()
        after = session or before
        only = None
        if change is not None:
            only = built_for(session).touched.get(change) if session is not None else None
            if only is None:
                raise HTTPException(404, detail=f"no change with serial {change}")
        old, new = _view(before, guid), _view(after, guid)
        if old is None and new is None:
            raise HTTPException(404, detail=f"no diagram {guid}")
        return ReviewDiagram(view=old if side == "before" else new, marks=marks(before, after, old, new, only))

    return with_workspace(request, model, run, write=False)
