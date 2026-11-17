"""The review screen's routes: the session's changes grouped by item with the diagrams each affects, integrity issues
and warnings, and a diagram as it was before the session (the session's own starting point, not the file on disk,
which may have moved on) and as the session has it (after), with change marks.

The review is built once per session version, from each operation's own journal (the rows it changed) and lookup
tables over the placements: no per-change scan of the model."""

from __future__ import annotations

import weakref
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from fastapi import APIRouter, HTTPException, Request

from eacore.records import Key, Record, RecordSet, Ref
from eacore.tablemap import EA_TABLEMAP
from eaedit.errors import NotFoundError
from eaedit.mcp.workspace import Workspace
from eaedit.ops.diagrams import shown_element
from eaedit.resolve import guid_of
from eaedit.scope import Scope
from eaedit.session import Session
from eaedit.ui import changes, read
from eaedit.ui.edit import with_workspace
from eaedit.ui.index import index_for
from eaedit.ui.schemas import (
    ChangeEffect,
    DiagramView,
    FieldChange,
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
#: The key under which the built review sits in the read index's ``derived``; a diagram's marks sit under
#: ``(_MARKS, guid)``.
_DERIVED = "review"
_MARKS = "review-marks"

#: ``session -> before session``: a read-only session (policy "off", never run on) over ``session.original``.
_BEFORE: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def before_of(session) -> Session:
    """The session as it was before its first change: a read-only session over its ``original`` (sharing its backend
    and catalogues), kept until ``original`` changes (a commit).

    Its working copy *is* ``session.original``, not a copy of it: nothing writes to ``original`` (a session edits
    its working copy; a commit puts a new record set in its place), and nothing runs on the before session."""
    cached = _BEFORE.get(session)
    if cached is not None and cached.original is session.original:
        return cached
    before = Session(
        session.path,
        session.backend,
        RecordSet(session.original.tablemap),  # an empty stand-in: the copy ``Session`` makes of it costs nothing
        session.catalogues,
        Scope([], "off"),
        session.author,
        session.clock,
    )
    before.original = before.working = session.original
    _BEFORE[session] = before
    return before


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
        self.before = before_of(session)
        self.rows = _Rows(session)
        #: Diagram keys showing an element (by key): as the session has them, and as they were before it.
        self.shown = tuple(
            _placements(row for rows in index_for(s).objects_by_diagram.values() for row in rows)
            for s in (session, self.before)
        )

    def _showing(self, element: Key) -> list[Key]:
        return [d for side in self.shown for d in side.get(element, [])]

    def _connector_diagrams(self, conn: Record) -> list[Key]:
        if conn.values.get("attr_connector_type") == "Sequence":  # a message: drawn on its own diagram only
            diagram = conn.values.get("attr_diagramid")
            return [diagram.key] if isinstance(diagram, Ref) and diagram.table == "t_diagram" else []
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

    def layout_of(self, index: int) -> Record | None:
        """The diagram whose layout change ``index`` is, when it changed only rows placing things on that one diagram
        (diagram objects and links); None for any other change."""
        diagrams: set = set()
        rows = self.session.changed_rows(index)
        for table, key, before in rows:
            if table not in _LAYOUT_COLUMNS:
                return None
            row = self.session.working.get(table, key) or before
            diagram = row.values.get(_LAYOUT_COLUMNS[table]) if row is not None else None
            if not isinstance(diagram, Ref):
                return None
            diagrams.add(diagram)
        if len(diagrams) != 1:
            return None
        return self.rows.resolve(diagrams.pop())

    def group(self, record: Record | None) -> ReviewGroup | None:
        """The group of item ``record`` (None: the "Model" group of the changes about no item); None for an item the
        session created and deleted again (it never was in the model, and is not now)."""
        if record is None:
            return ReviewGroup(guid="", kind="model", name=MODEL_GROUP, icon="other", change="modified", changes=[])
        guid = guid_of(record) or ""
        ref = Ref(record.table, record.key)
        now, was = self.session.working.resolve(ref), self.session.original.resolve(ref)
        if now is None and was is None:
            return None
        change = "modified" if now is not None and was is not None else "new" if now is not None else "deleted"
        # a deleted item as it was before the session, in the session that still has it
        shown, where = (now, self.session) if now is not None else (was, self.before)
        if record.table == "t_package":
            icon = "package"
        elif record.table == "t_diagram":
            icon = "diagram"
        elif record.table == "t_object":
            icon = read.icon_of(where, shown)
        else:
            icon = "other"
        return ReviewGroup(guid=guid, kind=_KIND[record.table], name=_name(shown), icon=icon, change=change, changes=[])


#: The rows that place things on a diagram, by table, with the column naming the diagram.
_LAYOUT_COLUMNS = {"t_diagramobjects": "attr_diagram_id", "t_diagramlinks": "attr_diagramid"}


def _name(record: Record) -> str | None:
    name = record.values.get("attr_name")
    if record.table == "t_connector" and not name:
        return record.values.get("attr_connector_type") or "connector"
    return name


#: Tag tables, with the column naming the tag's owner.
_TAG_OWNER = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}
_WHAT = {"t_object": "element", "t_attribute": "attribute", "t_connector": "connector", "t_package": "package",
         "t_diagram": "diagram"}  # fmt: skip
#: Columns EA keeps up to date on its own: not listed as what a change changed.
_NOISE = {"attr_modifieddate", "attr_createddate"}
_LONG = 200


def _afters(session) -> list[dict[tuple[str, Key], Record | None]]:
    """Per logged change, each row it touched as that change left it: as the next change of the row found it,
    else as the working copy has it now."""
    later: dict[tuple[str, Key], Record | None] = {}
    afters: list[dict[tuple[str, Key], Record | None]] = [{} for _ in session.log]
    for index in reversed(range(len(session.log))):
        first: dict[tuple[str, Key], Record | None] = {}
        for table, key, before in session.changed_rows(index):
            first.setdefault((table, key), before)
        afters[index] = {row: later[row] if row in later else session.working.get(*row) for row in first}
        later.update(first)
    return afters


class _Effects:
    """The rows each change wrote, described for the review (``ReviewChange.effects``)."""

    def __init__(self, session, rows: _Rows) -> None:
        self.session, self.rows = session, rows
        self.afters = _afters(session)

    def _show(self, value) -> str | None:
        if value is None:
            return None
        if isinstance(value, Ref):
            record = self.rows.resolve(value)
            return (record.values.get("attr_name") if record is not None else None) or f"{value.table} {value.key}"
        text = str(value)
        return text if len(text) <= _LONG else text[: _LONG - 1] + "…"

    def _named(self, record: Record | None) -> tuple[str | None, str | None]:
        """(GUID, name) of an item row."""
        return ((guid_of(record) or None), _name(record)) if record is not None else (None, None)

    def _describe(self, record: Record) -> tuple[str, str | None, str | None]:
        """(what, item GUID, name) of a row."""
        table, values = record.table, record.values
        if table in _WHAT:
            item, name = self._named(record)
            return _WHAT[table], item, name
        if table in _TAG_OWNER:
            item, _ = self._named(self.rows.item_of(self.rows.resolve(values.get(_TAG_OWNER[table]))))
            return "tag", item, values.get("attr_property")
        if table == "t_diagramobjects":
            item, name = self._named(self.rows.resolve(values.get("attr_object_id")))
            return "placement", item, name
        if table == "t_diagramlinks":
            item, name = self._named(self.rows.resolve(values.get("attr_connectorid")))
            return "line", item, name
        if table == "t_xref" and values.get("attr_name") == "Stereotypes":
            item, name = self._named(self.rows.by_guid(values.get("attr_client") or ""))
            return "stereotypes", item, name
        item, name = self._named(self.rows.item_of(record))
        return table.removeprefix("t_"), item, name

    def of(self, index: int, subject: str | None) -> list[ChangeEffect]:
        effects: list[ChangeEffect] = []
        seen: set = set()
        for table, key, before in self.session.changed_rows(index):
            if (table, key) in seen:
                continue
            seen.add((table, key))
            after = self.afters[index].get((table, key))
            if before is None and after is None:
                continue  # made and dropped again within the change
            old, new = (before.values if before is not None else {}), (after.values if after is not None else {})
            if before is None:
                action = "add"
            elif after is None:
                action = "delete"
            else:
                action = "change"
            what, item, name = self._describe(after or before)
            if action == "change" or what == "tag":
                columns = sorted(c for c in old.keys() | new.keys() if c not in _NOISE and old.get(c) != new.get(c))
                if what == "tag" and action != "change":
                    columns = ["attr_value"]
                fields = [
                    FieldChange(
                        field=c.removeprefix("attr_"), before=self._show(old.get(c)), after=self._show(new.get(c))
                    )
                    for c in columns
                ]
                if action == "change" and not fields:
                    continue
            else:
                fields = []
            effects.append(
                ChangeEffect(
                    what=what,
                    action=action,
                    item=item,
                    name=name,
                    own=item is not None and item == subject,
                    fields=fields,
                )
            )
        return sorted(effects, key=lambda e: not e.own)


#: The name of the group of the changes about no item.
MODEL_GROUP = "Model"


def _change_kind(item: str | None, effects: list[ChangeEffect]) -> Literal["add", "delete", "change", "model"]:
    """What a change did to its item, from the rows it wrote (its own item's, else all of them):

    - added or deleted the item's own row: that;
    - hid a shape or line on a diagram (its Hidden flag set): deleted, as taken off it; shown again: added;
    - added only, or deleted only, item rows, shapes and lines (placed on a diagram, an attribute added to its
      element; taken off a diagram): that;
    - else changed (a tag or stereotype row added to an item that already was changes it).

    ``model``: about no item."""
    if item is None:
        return "model"
    own = [e for e in effects if e.own]
    for e in own:
        if e.what in _WHAT.values() and e.action in ("add", "delete"):
            return e.action
    rows = [e for e in own or effects if e.what in _WHAT.values() or e.what in _DRAWN]
    for e in rows:
        hidden = next((f for f in e.fields if f.field == "hidden"), None)
        if e.action == "change" and hidden is not None and len(e.fields) == 1:
            return "delete" if hidden.after == "1" else "add"
    actions = {e.action for e in rows}
    for action in ("add", "delete"):
        if actions == {action}:
            return action
    return "change"


#: Rows drawing an item on a diagram (``ChangeEffect.what``): a shape, a line.
_DRAWN = ("placement", "line")


def _build(session) -> _Built:
    builder = _Builder(session)
    described = _Effects(session, builder.rows)
    groups: dict[str, ReviewGroup | None] = {}
    built = _Built(review=Review(groups=[], issues=[], warnings=[], outside_focus=[], pending=len(session.log)))
    for index, op in enumerate(session.log):
        layout = builder.layout_of(index)
        subject = builder.subject(index, op)
        if layout is not None:
            guid = f"layout:{guid_of(layout)}"
            if guid not in groups:
                groups[guid] = builder.group(layout)
                if groups[guid] is not None:
                    groups[guid].layout = True
        else:
            guid = (guid_of(subject) if subject is not None else None) or ""
            if guid not in groups:
                groups[guid] = builder.group(subject)
        group = groups[guid]
        diagrams, touched = builder.change(index)
        built.touched[op.serial] = touched
        if group is None:  # created and deleted again: nothing to review
            continue
        item = (guid_of(subject) if subject is not None else None) or None
        effects = described.of(index, item)
        group.changes.append(
            ReviewChange(
                index=index,
                serial=op.serial,
                actor=op.actor,
                at=op.at,
                summary=changes.summary(session, op),
                op=op.name,
                diagrams=diagrams,
                item=item,
                kind=_change_kind(item, effects),
                effects=effects,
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
        groups=[group for group in groups.values() if group is not None],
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
        package = workspace.review
        if package is None:
            return built_for(session).review
        shown = f"{package.changes.parent.name}/{package.changes.name}"  # not the server's own path
        return built_for(session).review.model_copy(update={"package": shown, "failing": package.failing})

    return with_workspace(request, model, run, write=False)


@dataclass
class _Side:
    """A diagram on one side of the review: its view, and per element and connector shown what its marks compare."""

    view: DiagramView | None = None
    #: Element GUID -> its placement rows on the diagram and the element's own state, in drawing order.
    objects: dict[str, tuple] = field(default_factory=dict)
    #: Connector GUID -> its row, tags and link row on the diagram: lines drawn, then sequence messages.
    connectors: dict[str, tuple] = field(default_factory=dict)


def _side(session, guid: str) -> _Side:
    try:
        record = session.working.resolve(session.find(guid, kinds=("diagram",)))
    except NotFoundError:
        return _Side()  # not on this side
    side = _Side(view=read.diagram(session, guid))
    index = index_for(session)
    this = Ref("t_diagram", record.key)
    placements: dict[str, list[Record]] = {}
    elements: dict[str, Record] = {}
    for row in read.sorted_rows(index, record):
        element = shown_element(session, row)
        found = guid_of(element) if element is not None else None
        if found:
            placements.setdefault(found, []).append(row)
            elements[found] = element
    for found, rows in placements.items():
        rows_state = [(str(r.key), r.values) for r in sorted(rows, key=lambda r: str(r.key))]
        side.objects[found] = (rows_state, _element_state(session, found))
    links = {link.values.get("attr_connectorid"): link for link in index.links_by_diagram.get(this, [])}
    shown = [line.connector for line in side.view.lines]
    messages = {
        c.key: c
        for element in elements.values()
        for c in index.connectors_by_end.get(Ref(element.table, element.key), [])
        if c.values.get("attr_connector_type") == "Sequence" and c.values.get("attr_diagramid") == this
    }
    shown += [guid_of(c) for c in sorted(messages.values(), key=lambda c: index.connector_order[c.key])]
    for found in dict.fromkeys(g for g in shown if g):
        conn = _preferred(session.working.by_guid(found), session.working.resolve)
        if conn is None:
            continue
        link = links.get(Ref(conn.table, conn.key))
        side.connectors[found] = (_connector_state(session, found), link.values if link is not None else None)
    return side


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


def _marks(old: _Side, new: _Side) -> ReviewMarks:
    """How a diagram differs between its two sides, objects (by element GUID) first, then connectors."""
    result = ReviewMarks()
    for was, now in ((old.objects, new.objects), (old.connectors, new.connectors)):
        for guid, state in now.items():
            if guid not in was:
                result.added.append(guid)
            elif state != was[guid]:
                result.changed.append(guid)
        result.removed += [guid for guid in was if guid not in now]
    return result


def _compared(before, after, guid: str) -> tuple[_Side, _Side, ReviewMarks]:
    """Both sides of diagram ``guid`` and their marks, computed once per version of ``after``."""
    derived = index_for(after).derived
    key = f"{_MARKS}:{guid}"
    found = derived.get(key)
    if found is None:
        old, new = _side(before, guid), _side(after, guid)
        found = derived[key] = (old, new, _marks(old, new))
    return found


@router.get(
    "/review/diagrams/{guid}",
    response_model=ReviewDiagram,
    responses={404: {"description": "no such diagram on either side, or no change with that serial"}},
)
def review_diagram(
    request: Request, model: str, guid: str, side: Literal["before", "after"], change: int | None = None
) -> ReviewDiagram:
    """Diagram ``guid`` as it was before the session (``before``) or as the session has it (``after``), with the
    marks of what differs between the two; ``change`` (a serial): only the marks of the items that change touched.
    With no session open both sides are the model file, without marks."""

    def run(workspace: Workspace) -> ReviewDiagram:
        session = workspace.session
        after = session or workspace.snapshot()
        before = before_of(session) if session is not None else after
        only = None
        if change is not None:
            only = built_for(session).touched.get(change) if session is not None else None
            if only is None:
                raise HTTPException(404, detail=f"no change with serial {change}")
        old, new, marks = _compared(before, after, guid)
        if old.view is None and new.view is None:
            raise HTTPException(404, detail=f"no diagram {guid}")
        if only is not None:
            marks = ReviewMarks(**{k: [g for g in v if g in only] for k, v in marks.model_dump().items()})
        return ReviewDiagram(view=old.view if side == "before" else new.view, marks=marks)

    return with_workspace(request, model, run, write=False)
