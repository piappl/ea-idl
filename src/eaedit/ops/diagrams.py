"""Diagram operations: create, update and delete a diagram with its objects and links."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from eacore.backends import XmiBackend
from eacore.embedded import duid, is_guid, link_ends
from eacore.records import Record, Ref
from eaedit.defaults import (
    DIAGRAM_PROPERTIES,
    OBJECT_STYLES,
    apply_fields,
    link_geometry,
    link_style,
    new_record,
    new_row,
    timestamp,
    unset_value,
)
from eaedit.diagrams.geometry import Rect, check_rect, from_ea, to_ea
from eaedit.diagrams.views import resolve_view
from eaedit.errors import InvalidOperationError
from eaedit.ops import operation
from eaedit.ops.common import primary_guid
from eaedit.ops.elements import add_stereotype, cascade_delete, create_element
from eaedit.resolve import guid_of


def _diagram(session, identifier: str) -> Record:
    return session.working.resolve(session.find(identifier, kinds=("diagram",)))


def _unique_name(session, package: Ref, name: str, key=None) -> None:
    """Refuse ``name`` when another diagram of ``package`` has it: diagrams are found by ``package::name``."""
    for other in session.working.records("t_diagram"):
        if (
            other.key != key
            and other.values.get("attr_package_id") == package
            and other.values.get("attr_name") == name
        ):
            raise InvalidOperationError(f"diagram name {name!r} is taken in its package by {guid_of(other)}")


@operation("create_diagram")
def create_diagram(session, owner: str, name: str, type: str = "Class", guid: str | None = None) -> str:
    if not name:
        raise InvalidOperationError("a diagram needs a name")
    view = resolve_view(session.catalogues, type)
    ref = session.find(owner, kinds=("package", "element"))
    parent = None
    if ref.table == "t_object":
        # A diagram of an element sits in the element's package (ParentID names the element), as EA stores it.
        parent = ref
        ref = session.working.resolve(ref).values.get("attr_package_id")
        if not isinstance(ref, Ref):
            raise InvalidOperationError(f"element {owner!r} belongs to no existing package; its diagrams need one")
    _unique_name(session, ref, name)
    guid = primary_guid(session, guid)
    now = timestamp(session.now())
    values = {
        "attr_ea_guid": guid,
        "attr_name": name,
        "attr_diagram_type": view.diagram_type,
        "attr_package_id": ref,
        "attr_author": session.author,
        "attr_createddate": now,
        "attr_modifieddate": now,
    }
    if parent is not None:
        values["attr_parentid"] = parent
    record = new_record(session, "t_diagram", values, view.diagram_type)
    if view.mdg_name:
        # Hand-made view rows carry MDGDgm just before STBLDgm (the P2 row in nafv4.qea).
        styleex = record.values["attr_styleex"]
        record.values["attr_styleex"] = styleex.replace("STBLDgm=", f"MDGDgm={view.mdg_name};STBLDgm=", 1)
        if not view.verified:
            session.warn("unverified-default", f"view {type!r} has no EA-made sample; written from the MDG alone", guid)
    session.put(record)
    # Every hand-made diagram in nafv4.qea has this row (type 'diagram properties', supplier NULL).
    properties = {
        "attr_name": "CustomProperties",
        "attr_type": "diagram properties",
        "attr_description": DIAGRAM_PROPERTIES,
        "attr_client": guid,
    }
    session.put(new_record(session, "t_xref", properties, "CustomProperties"))
    return guid


@operation("update_diagram")
def update_diagram(session, diagram: str, **fields) -> str:
    record = _diagram(session, diagram)
    if fields.get("orientation", "P") not in ("P", "L"):
        raise InvalidOperationError(
            f"orientation must be 'P' (portrait) or 'L' (landscape), not {fields['orientation']!r}"
        )
    if "name" in fields:
        _unique_name(session, record.values.get("attr_package_id"), fields["name"], record.key)
    values = apply_fields("t_diagram", record.values, fields)
    values["attr_modifieddate"] = timestamp(session.now())
    session.put(Record("t_diagram", record.key, values, record.rid))
    return guid_of(record)


@operation("delete_diagram")
def delete_diagram(session, diagram: str) -> str:
    record = _diagram(session, diagram)
    this = Ref("t_diagram", record.key)
    placed: dict[str, set] = {}
    for row in session.working.records("t_diagramobjects"):
        element = shown_element(session, row)
        if element is not None and element.values.get("attr_object_type") == "Note":
            placed.setdefault(element.key, set()).add(row.values.get("attr_diagram_id"))
    # A Note placed only on this diagram has no other home; EA deletes it with the diagram's content.
    notes = [key for key, diagrams in placed.items() if diagrams == {this}]
    cascade_delete(session, notes, [record.key])
    return guid_of(record)


#: Default size of a new object, from the hand-made rows in nafv4.qea (Parts on p2, Notes on L7, Classes on L7).
_SIZES = {"Part": (70, 54), "Note": (115, 55)}
_SIZE = (90, 70)
_GAP = 30


def diagram_objects(session, diagram: Ref) -> list[Record]:
    return [r for r in session.working.records("t_diagramobjects") if r.values.get("attr_diagram_id") == diagram]


def shown_element(session, obj: Record) -> Record | None:
    """The element a diagram object shows; None for a dangling object (Object_ID unset or naming no element, which
    the loader keeps as the raw value). Diagram operations carry a dangling object through untouched."""
    ref = obj.values.get("attr_object_id")
    if not isinstance(ref, Ref) or ref.table != "t_object":
        return None
    return session.working.resolve(ref)


def _element(session, identifier: str) -> Record:
    return session.working.resolve(session.find(identifier, kinds=("element",)))


def _object(session, diagram: Ref, identifier: str) -> Record:
    """The diagram object named by a DUID, or the only object showing the element."""
    objects = diagram_objects(session, diagram)
    if re.fullmatch(r"[0-9A-Fa-f]{8}", identifier):
        for obj in objects:
            if duid(obj.values.get("attr_objectstyle")) == identifier.upper():
                return obj
    element = _element(session, identifier)
    shown = [o for o in objects if o.values.get("attr_object_id") == Ref("t_object", element.key)]
    name = element.values.get("attr_name")
    if not shown:
        raise InvalidOperationError(f"{name!r} is not on the diagram")
    if len(shown) > 1:
        duids = ", ".join(str(duid(o.values.get("attr_objectstyle"))) for o in shown)
        raise InvalidOperationError(f"{name!r} is on the diagram {len(shown)} times: name one by DUID ({duids})")
    return shown[0]


def _new_duid(session, taken: set[str | None]) -> str:
    while True:
        value = session.new_duid()
        if value not in taken:
            return value


def _style_kind(element: Record, diagram_type: str | None) -> str:
    kind = element.values.get("attr_object_type")
    if kind in ("Note", "InteractionFragment", "Sequence"):
        return kind
    if diagram_type == "Sequence":
        return "Lifeline"
    return kind if kind in OBJECT_STYLES else "*"


def _free_rect(session, diagram: Ref, kind: str | None) -> Rect:
    """The first free spot to the right of the diagram's objects, at the top of the topmost."""
    width, height = _SIZES.get(kind, _SIZE)
    rects = [from_ea(o.values) for o in diagram_objects(session, diagram)]
    left = max((r[2] for r in rects), default=0) + _GAP
    top = min((r[1] for r in rects), default=_GAP)
    return left, top, left + width, top + height


#: A new lifeline's width, and its height when the diagram has no other lifeline (EA's GUI and API rows).
_LIFELINE_WIDTH = 90
_LIFELINE_HEIGHT = 60
#: EA's default ``SeqTopMargin``: where a sequence diagram's lifelines start.
_SEQ_TOP = 50


def _lifeline_rect(session, record: Record, at: Sequence[int] | None) -> Rect:
    """Where EA puts a new lifeline on sequence diagram ``record``: 90 wide, at the diagram's ``SeqTopMargin`` (its
    ``StyleEx``; default 50), down to the lowest bottom of its other lifelines (none: 60 tall); at ``at``'s left,
    else right of the rightmost lifeline or note. ``at``'s top is not used: every lifeline starts at the margin."""
    margin = re.search(r"(?:^|;)SeqTopMargin=(\d+);", record.values.get("attr_styleex") or "")
    top = int(margin.group(1)) if margin else _SEQ_TOP
    lifelines, notes = [], []
    for obj in diagram_objects(session, Ref("t_diagram", record.key)):
        element = shown_element(session, obj)
        kind = element.values.get("attr_object_type") if element is not None else None
        if kind in ("Note", "Text"):
            notes.append(from_ea(obj.values))
        elif kind is not None and kind not in _NOT_LIFELINES:
            lifelines.append(from_ea(obj.values))
    bottom = max((r[3] for r in lifelines), default=0)
    if bottom <= top:
        bottom = top + _LIFELINE_HEIGHT
    if at is not None:
        try:
            left = int(at[0])
        except (TypeError, ValueError, IndexError):
            raise InvalidOperationError(f"a point is (left, top), not {at!r}") from None
    else:
        # clear of the notes too; a fragment spans lifelines, so it does not count
        left = max((r[2] for r in [*lifelines, *notes]), default=0) + _GAP
    return check_rect((left, top, left + _LIFELINE_WIDTH, bottom))


def _rect_at(at: Sequence[int], kind: str | None) -> Rect:
    """A rectangle of the default size for ``kind`` with its top left at point ``at``."""
    try:
        left, top = (int(v) for v in at)
    except (TypeError, ValueError):
        raise InvalidOperationError(f"a point is (left, top), not {at!r}") from None
    width, height = _SIZES.get(kind, _SIZE)
    return check_rect((left, top, left + width, top + height))


def _free_slot(session, diagram: Ref, outer: Rect) -> Rect | None:
    """A Part-sized spot inside ``outer`` clear of every object, left to right then wrapping; None if full."""
    width, height = _SIZES["Part"]
    taken = [from_ea(o.values) for o in diagram_objects(session, diagram)]
    top = outer[1] + 30  # below the owner's name compartment
    while top + height <= outer[3] - _GAP // 3:
        left = outer[0] + 20
        while left + width <= outer[2] - 20:
            spot = (left, top, left + width, top + height)
            clash = any(
                spot[0] < t[2] and t[0] < spot[2] and spot[1] < t[3] and t[1] < spot[3] for t in taken if t != outer
            )
            if not clash:
                return spot
            left += width + 10
        top += height + 10
    return None


def _inside(rect: Rect, outer: Rect) -> bool:
    return rect[0] >= outer[0] and rect[1] >= outer[1] and rect[2] <= outer[2] and rect[3] <= outer[3]


def _clamp(rect: Rect, outer: Rect) -> Rect:
    """``rect`` moved (not resized) into ``outer``; a rectangle wider than ``outer`` is pinned to its top left."""
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    left = max(outer[0], min(rect[0], outer[2] - width))
    top = max(outer[1], min(rect[1], outer[3] - height))
    return left, top, left + width, top + height


def _owner_object(session, diagram: Ref, element: Record, rect: Rect | None = None) -> Record | None:
    """The diagram object of a Part's owner, if the owner is on the diagram: of several, the first whose rectangle
    holds ``rect`` (the Part's), else the first. None on a sequence diagram: EA does not embed lifelines."""
    if element.values.get("attr_object_type") != "Part":
        return None
    parent = element.values.get("attr_parentid")
    if not isinstance(parent, Ref):
        return None
    record = session.working.get("t_diagram", diagram.key)
    if record is not None and record.values.get("attr_diagram_type") == "Sequence":
        return None
    shown = [obj for obj in diagram_objects(session, diagram) if obj.values.get("attr_object_id") == parent]
    if rect is not None:
        for obj in shown:
            if _inside(rect, from_ea(obj.values)):
                return obj
    return shown[0] if shown else None


def _keep_in_owner(session, diagram: Ref, element: Record, rect: Rect) -> Rect:
    """A Part stays inside its owner's rectangle when the owner is shown (Review Focus 1)."""
    owner = _owner_object(session, diagram, element, rect)
    if owner is None:
        return rect
    outer = from_ea(owner.values)
    if _inside(rect, outer):
        return rect
    session.warn(
        "moved-inside-owner",
        f"Part {element.values.get('attr_name')!r} moved inside its owner's rectangle",
        guid_of(element),
    )
    return _clamp(rect, outer)


def _stack_owner(session, owner: Record, part_sequence: int) -> None:
    """Put the owner behind its Part (higher Sequence = further back, as on the hand-made p2 rows)."""
    if (owner.values.get("attr_sequence") or 0) > part_sequence:
        return
    session.put(Record("t_diagramobjects", owner.key, {**owner.values, "attr_sequence": part_sequence + 1}, owner.rid))


def _edge(source: Rect, target: Rect) -> int:
    """Side of ``source`` facing ``target``: 1 top, 2 right, 3 bottom, 4 left (L7 rows: EDGE follows the direction)."""
    dx = (target[0] + target[2]) - (source[0] + source[2])
    dy = (target[1] + target[3]) - (source[1] + source[3])
    if abs(dx) >= abs(dy):
        return 2 if dx >= 0 else 4
    return 3 if dy > 0 else 1


def _link_key(diagram: Ref, connector: Record) -> tuple[Ref, Ref]:
    return diagram, Ref("t_connector", connector.key)


def _link_row(session, diagram: Ref, connector: Record) -> Record | None:
    """The link row for ``connector`` on ``diagram``, written from the objects now showing both ends."""
    values = connector.values
    ends = []
    for column in ("attr_start_object_id", "attr_end_object_id"):
        shown = [o for o in diagram_objects(session, diagram) if o.values.get("attr_object_id") == values.get(column)]
        if not shown or not duid(shown[0].values.get("attr_objectstyle")):
            return None
        ends.append(shown[0])
    source, target = ends
    style = link_style(duid(source.values["attr_objectstyle"]), duid(target.values["attr_objectstyle"]))
    edge = _edge(from_ea(source.values), from_ea(target.values))
    return new_row(
        session,
        "t_diagramlinks",
        {
            "attr_diagramid": diagram,
            "attr_connectorid": Ref("t_connector", connector.key),
            "attr_geometry": link_geometry(edge),
            "attr_style": style,
        },
    )


def _show_links(session, diagram: Ref, element: Ref) -> None:
    """Write a link row for each connector of ``element`` whose ends are both shown and which has none."""
    for connector in list(session.working.records("t_connector")):
        values = connector.values
        if element not in (values.get("attr_start_object_id"), values.get("attr_end_object_id")):
            continue
        # A sequence message is shown through the sequence diagram's own columns, not a link row.
        if values.get("attr_connector_type") == "Sequence":
            continue
        if session.working.get("t_diagramlinks", _link_key(diagram, connector)) is not None:
            continue
        row = _link_row(session, diagram, connector)
        if row is not None:
            session.put(row)


@operation("place")
def place(
    session, diagram: str, element: str, rect: Sequence[int] | None = None, at: Sequence[int] | None = None
) -> str:
    """Show ``element`` on ``diagram`` at ``rect``; ``at`` (left, top) instead takes the default size for its kind;
    neither: eaedit's free spot (a free slot inside its owner's shape, else right of the diagram's objects), logged
    as ``rect`` so a replay puts it there on any base."""
    if rect is not None and at is not None:
        raise InvalidOperationError("pass rect or at, not both")
    record = _diagram(session, diagram)
    this = Ref("t_diagram", record.key)
    target = _element(session, element)
    ref = Ref("t_object", target.key)
    objects = diagram_objects(session, this)
    kind = _style_kind(target, record.values.get("attr_diagram_type"))
    owner = _owner_object(session, this, target)
    free = rect is None and at is None
    if rect is None and kind == "Sequence" and record.values.get("attr_diagram_type") == "Sequence":
        rect = _lifeline_rect(session, record, at)
    elif at is not None:
        rect = _rect_at(at, target.values.get("attr_object_type"))
    slot = _free_slot(session, this, from_ea(owner.values)) if rect is None and owner is not None else None
    if slot is not None:
        wanted = slot
    elif rect is None:
        wanted = _free_rect(session, this, target.values.get("attr_object_type"))
    else:
        wanted = check_rect(rect)
    if any(o.values.get("attr_object_id") == ref for o in objects):
        session.warn(
            "already-on-diagram", f"{target.values.get('attr_name')!r} is already on the diagram", guid_of(target)
        )
    wanted = _keep_in_owner(session, this, target, wanted)
    owner = _owner_object(session, this, target, wanted)
    if free:
        session.resolved("rect", list(wanted))
    # Lower Sequence is in front: a new object gets 1, one that contains others goes behind them all.
    sequence = 1
    if any(_inside(from_ea(o.values), wanted) for o in objects):
        sequence = max(o.values.get("attr_sequence") or 0 for o in objects) + 1
    new_duid = _new_duid(session, {duid(o.values.get("attr_objectstyle")) for o in objects})
    row = new_row(
        session,
        "t_diagramobjects",
        {
            "attr_diagram_id": this,
            "attr_object_id": ref,
            **to_ea(wanted),
            "attr_sequence": sequence,
            "attr_objectstyle": f"DUID={new_duid};{OBJECT_STYLES[kind]}",
        },
    )
    session.put(row)
    if owner is not None:
        _stack_owner(session, session.working.get("t_diagramobjects", owner.key), sequence)
    _show_links(session, this, ref)
    return new_duid


def _default_name(session, package: str, label: str) -> str:
    """``New<label><n>``: ``n`` the first number no element in ``package`` has with that name (its elements only: a
    sub-package's object row and the package's diagrams do not count)."""
    ref = session.find(package, kinds=("package",))
    taken = {
        r.values.get("attr_name")
        for r in session.working.records("t_object")
        if r.values.get("attr_package_id") == ref and r.values.get("attr_object_type") != "Package"
    }
    base = "New" + re.sub(r"[^\w]|_", "", label)
    n = 1
    while f"{base}{n}" in taken:
        n += 1
    return f"{base}{n}"


@operation("create_and_place")
def create_and_place(
    session,
    diagram: str,
    package: str,
    name: str | None = None,
    type: str | None = None,
    stereotypes: Sequence[str] = (),
    rect: Sequence[int] | None = None,
    guid: str | None = None,
    at: Sequence[int] | None = None,
    label: str | None = None,
) -> str:
    """An element created in ``package`` and placed on ``diagram`` as one operation: one log entry, one undo.

    ``stereotypes`` are applied in order (the first one as ``create_element`` takes it, so it can decide the type);
    ``rect`` and ``at`` as for ``place`` (neither: eaedit's free spot, logged as ``rect``). ``name`` None:
    ``New<label><n>``, ``label`` (else ``type``) with its letters and digits only, ``n`` the first number no element
    of the package uses (logged as ``name``). Returns the element's GUID."""
    if rect is not None and at is not None:
        raise InvalidOperationError("pass rect or at, not both")
    _diagram(session, diagram)  # refused before anything is created
    if not name:
        name = _default_name(session, package, label or type or "Element")
        session.resolved("name", name)  # logged: replay names it the same on any base
    first = stereotypes[0] if stereotypes else None
    element = create_element(session, package=package, name=name, stereotype=first, type=type, guid=guid)
    for extra in stereotypes[1:]:
        add_stereotype(session, element, extra)
    place(session, diagram, element, rect=rect, at=at)
    return element


@operation("set_bounds")
def set_bounds(session, diagram: str, element: str, rect: Sequence[int]) -> str:
    this = Ref("t_diagram", _diagram(session, diagram).key)
    obj = _object(session, this, element)
    wanted = check_rect(rect)
    target = shown_element(session, obj)
    if target is not None:
        wanted = _keep_in_owner(session, this, target, wanted)
    old = from_ea(obj.values)
    dx, dy = wanted[0] - old[0], wanted[1] - old[1]
    same_size = (wanted[2] - wanted[0], wanted[3] - wanted[1]) == (old[2] - old[0], old[3] - old[1])
    parts = _parts_of(session, this, obj) if same_size and (dx or dy) else []
    # Link rows are left alone: EA routes them from the stored geometry, which a move does not rewrite.
    session.put(Record("t_diagramobjects", obj.key, {**obj.values, **to_ea(wanted)}, obj.rid))
    for part in parts:
        left, top, right, bottom = from_ea(part.values)
        moved = to_ea((left + dx, top + dy, right + dx, bottom + dy))
        session.put(Record("t_diagramobjects", part.key, {**part.values, **moved}, part.rid))
    return duid(obj.values.get("attr_objectstyle")) or ""


def _parts_of(session, diagram: Ref, owner: Record) -> list[Record]:
    """The Parts embedded in ``owner`` on ``diagram`` (by ``_owner_object``, as ``_keep_in_owner`` sees them), and
    theirs in turn, taken before the owner moves: EA moves embedded elements with their owner. A resize leaves
    them. None on a sequence diagram (``_owner_object``)."""
    owners, seen, parts = [owner.key], {owner.key}, []
    while owners:
        current = owners.pop()
        for obj in diagram_objects(session, diagram):
            if obj.key in seen:
                continue
            element = shown_element(session, obj)
            holder = _owner_object(session, diagram, element, from_ea(obj.values)) if element is not None else None
            if holder is None or holder.key != current:
                continue
            seen.add(obj.key)
            owners.append(obj.key)
            parts.append(obj)
    return parts


def _shift_path(path: str, dx: int, dy: int) -> str:
    """A link's ``Path`` (bend points ``x:y;`` in EA's stored coordinates, y negated) moved by (dx, dy)."""
    points = []
    for point in path.split(";"):
        if not point:
            continue
        x, _, y = point.partition(":")
        points.append(f"{int(x) + dx}:{int(y) - dy};")
    return "".join(points)


_SCTR = re.compile(r"(?:(?<=;)|^)SCTR\.(LEFT|RIGHT|TOP|BOTTOM)=(-?\d+)")


def can_shift(record: Record) -> bool:
    """Whether ``shift_diagram`` can make room on diagram ``record``: not on a sequence diagram (its messages'
    positions are stored on the messages)."""
    return record.values.get("attr_diagram_type") != "Sequence"


@operation("shift_diagram")
def shift_diagram(session, diagram: str, dx: int = 0, dy: int = 0) -> str:
    """Move everything on ``diagram`` right by ``dx`` and down by ``dy`` (px, not negative): every shape and note,
    every connector's bend points (``Path``) and self-connector box (``SCTR.*``); the offsets EA keeps relative to
    the shapes stay. What selecting all and moving does in EA: it makes room above or left of the drawing, which
    starts at the diagram's top-left corner. A sequence diagram is refused (its messages' positions live on the
    connectors)."""
    for name, value in (("dx", dx), ("dy", dy)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidOperationError(f"{name} must be whole numbers of px, not {value!r}")
        if value < 0:
            raise InvalidOperationError(f"{name} must not be negative: a diagram starts at its top-left corner")
    record = _diagram(session, diagram)
    if not can_shift(record):
        # said for whoever dropped a shape past the corner (the browser's "make room"), not for a shift alone
        raise InvalidOperationError(
            "no room can be made above or left of a sequence diagram (its messages' positions are stored on the "
            "messages): drop the shape inside the diagram"
        )
    this = Ref("t_diagram", record.key)
    for obj in diagram_objects(session, this):
        left, top, right, bottom = from_ea(obj.values)
        moved = to_ea((left + dx, top + dy, right + dx, bottom + dy))
        session.put(Record("t_diagramobjects", obj.key, {**obj.values, **moved}, obj.rid))
    for link in list(session.working.records("t_diagramlinks")):
        if link.values.get("attr_diagramid") != this:
            continue
        values = dict(link.values)
        if values.get("attr_path"):
            values["attr_path"] = _shift_path(values["attr_path"], dx, dy)
        if values.get("attr_geometry"):
            delta = {"LEFT": dx, "RIGHT": dx, "TOP": -dy, "BOTTOM": -dy}
            values["attr_geometry"] = _SCTR.sub(
                lambda m: f"SCTR.{m.group(1)}={int(m.group(2)) + delta[m.group(1)]}", values["attr_geometry"]
            )
        if values != link.values:
            session.put(Record("t_diagramlinks", link.key, values, link.rid))
    return guid_of(record)


@operation("set_stacking")
def set_stacking(session, diagram: str, element: str, sequence: int) -> str:
    """Set an object's ``Sequence``: lower is in front, as on the hand-made rows (an owner behind its Parts on p2)."""
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise InvalidOperationError(f"sequence must be an integer >= 1, not {sequence!r}")
    this = Ref("t_diagram", _diagram(session, diagram).key)
    obj = _object(session, this, element)
    session.put(Record("t_diagramobjects", obj.key, {**obj.values, "attr_sequence": sequence}, obj.rid))
    return duid(obj.values.get("attr_objectstyle")) or ""


@operation("remove_from_diagram")
def remove_from_diagram(session, diagram: str, element: str) -> str:
    this = Ref("t_diagram", _diagram(session, diagram).key)
    obj = _object(session, this, element)
    gone = duid(obj.values.get("attr_objectstyle"))
    note = shown_element(session, obj)
    if note is not None and note.values.get("attr_object_type") == "Note":
        ref = Ref("t_object", note.key)
        rows = session.working.records("t_diagramobjects")
        if not any(o.key != obj.key and o.values.get("attr_object_id") == ref for o in rows):
            # A Note shown nowhere else has no other home: it goes with its last object, as delete_diagram treats it.
            cascade_delete(session, [note.key])
            return gone or ""
    session.drop("t_diagramobjects", obj.key)
    shown = obj.values.get("attr_object_id")
    still = any(o.values.get("attr_object_id") == shown for o in diagram_objects(session, this))
    for link in list(session.working.records("t_diagramlinks")):
        if link.values.get("attr_diagramid") != this:
            continue
        if gone:
            lost = gone in link_ends(link.values.get("attr_style"))
        else:
            ref = link.values.get("attr_connectorid")
            connector = session.working.resolve(ref) if isinstance(ref, Ref) else None
            if connector is None:
                continue  # a dangling link row (its connector is gone) is carried through untouched
            ends = (connector.values.get("attr_start_object_id"), connector.values.get("attr_end_object_id"))
            lost = shown in ends and not still
        if lost:
            session.drop("t_diagramlinks", link.key)
    return gone or ""


def _connector_row(session, diagram: Ref, connector: str) -> tuple[Record, Record | None]:
    record = session.working.resolve(session.find(connector, kinds=("connector",)))
    return record, session.working.get("t_diagramlinks", _link_key(diagram, record))


@operation("hide_connector")
def hide_connector(session, diagram: str, connector: str) -> str:
    this = Ref("t_diagram", _diagram(session, diagram).key)
    record, link = _connector_row(session, this, connector)
    if link is None:
        raise InvalidOperationError("the connector is not shown on the diagram")
    session.put(Record("t_diagramlinks", link.key, {**link.values, "attr_hidden": 1}, link.rid))
    return guid_of(record)


@operation("show_connector")
def show_connector(session, diagram: str, connector: str) -> str:
    this = Ref("t_diagram", _diagram(session, diagram).key)
    record, link = _connector_row(session, this, connector)
    if link is not None:
        session.put(Record("t_diagramlinks", link.key, {**link.values, "attr_hidden": 0}, link.rid))
        return guid_of(record)
    if record.values.get("attr_connector_type") == "Sequence":
        raise InvalidOperationError("a sequence message is not shown through a link row")
    row = _link_row(session, this, record)
    if row is None:
        raise InvalidOperationError("both ends of the connector must be on the diagram")
    session.put(row)
    return guid_of(record)


def _message(session, diagram: Ref, connector: str) -> Record:
    record = session.working.resolve(session.find(connector, kinds=("connector",)))
    if record.values.get("attr_connector_type") != "Sequence":
        raise InvalidOperationError(f"{connector!r} is not a Sequence message")
    return record


def _messages(session, diagram: Ref) -> list[Record]:
    return [
        r
        for r in session.working.records("t_connector")
        if r.values.get("attr_connector_type") == "Sequence" and r.values.get("attr_diagramid") == diagram
    ]


def _with_offset(pdata5: str | None, offset: int) -> str:
    """``PDATA5`` with ``SY=`` set; every other key is kept (hand-made: ``SX=0;SY=-39;EX=0;EY=0;$LLB=;...``)."""
    if pdata5 and re.search(r"(?<![A-Za-z$])SY=-?\d+", pdata5):
        return re.sub(r"(?<![A-Za-z$])SY=-?\d+", f"SY={offset}", pdata5, count=1)
    if pdata5:
        return f"SY={offset};{pdata5}"
    return f"SX=0;SY={offset};EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;"


#: Object types drawn on a sequence diagram that are not lifelines: a message cannot start or end at one.
_NOT_LIFELINES = frozenset({"Note", "Text", "Boundary", "InteractionFragment"})


def close_message_gap(session, message: Record) -> None:
    """After ``message`` left its diagram's numbering: the messages after it move up one, so they stay 1..n."""
    home, number = message.values.get("attr_diagramid"), message.values.get("attr_seqno")
    if message.values.get("attr_connector_type") != "Sequence" or not isinstance(home, Ref) or not number:
        return
    for other in _messages(session, home):
        if other.key != message.key and (other.values.get("attr_seqno") or 0) > number:
            values = {**other.values, "attr_seqno": other.values["attr_seqno"] - 1}
            session.put(Record("t_connector", other.key, values, other.rid))


@operation("show_message")
def show_message(session, diagram: str, connector: str, order: int | None = None, offset: int | None = None) -> str:
    record = _diagram(session, diagram)
    this = Ref("t_diagram", record.key)
    if record.values.get("attr_diagram_type") != "Sequence":
        raise InvalidOperationError("messages are shown on Sequence diagrams only")
    message = _message(session, this, connector)
    shown = {o.values.get("attr_object_id") for o in diagram_objects(session, this)}
    for column in ("attr_start_object_id", "attr_end_object_id"):
        end = message.values.get(column)
        element = session.working.resolve(end) if end in shown else None
        if element is None or element.values.get("attr_object_type") in _NOT_LIFELINES:
            raise InvalidOperationError("both ends of the message must be lifelines on the diagram")
    home = message.values.get("attr_diagramid")
    if isinstance(home, Ref) and home != this:
        current = session.working.resolve(home)
        name = guid_of(current) if current is not None else home.key
        raise InvalidOperationError(f"the message is shown on diagram {name}: a message is shown on one diagram only")
    others = [m for m in _messages(session, this) if m.key != message.key]
    current_number = message.values.get("attr_seqno") if home == this else None
    if order is not None and not 1 <= order <= len(others) + 1:
        raise InvalidOperationError(f"order must be 1..{len(others) + 1}, not {order}")
    if order is not None and order != current_number:
        # EA keeps a diagram's message numbers 1..n: the message leaves its place, then the number it takes and
        # those after it move down one.
        numbers = {m.key: m.values.get("attr_seqno") or 0 for m in others}
        if current_number:
            numbers = {k: n - 1 if n > current_number else n for k, n in numbers.items()}
        if order in numbers.values():
            numbers = {k: n + 1 if n >= order else n for k, n in numbers.items()}
        for other in others:
            if numbers[other.key] != (other.values.get("attr_seqno") or 0):
                values = {**other.values, "attr_seqno": numbers[other.key]}
                session.put(Record("t_connector", other.key, values, other.rid))
    values = dict(message.values)
    values["attr_diagramid"] = this
    if order is not None:
        values["attr_seqno"] = order
    elif not current_number:
        # Shown again without an order, it keeps its number; newly shown, it comes last.
        values["attr_seqno"] = max((m.values.get("attr_seqno") or 0 for m in others), default=0) + 1
    pdata5 = values.get("attr_pdata5")
    if offset is None and not (pdata5 and "SY=" in pdata5):
        # No hand-made rule for a message EA has not laid out: step down from the previous message.
        offset = -39 - 38 * len(others)
        session.warn("unverified-default", "message offset chosen by spacing, not read from EA", guid_of(message))
    if offset is not None:
        values["attr_pdata5"] = _with_offset(pdata5, offset)
    session.put(Record("t_connector", message.key, values, message.rid))
    return guid_of(message)


#: PDATA1 (call kind) and PDATA4 (1: a return) of a message EA's GUI draws, by kind.
_MESSAGE_KINDS = {"sync": ("Synchronous", "0"), "async": ("Asynchronous", "0"), "reply": ("Synchronous", "1")}

#: The columns EA's GUI writes for a new unnamed message beyond the Sequence connector defaults; PDATA5's SY is the
#: offset EA's layout keeps, 0 here. The geometry cache stays 0, as in API-made messages: EA rewrites it on save.
_NEW_MESSAGE = {
    "attr_pdata2": "retval=void;",
    "attr_pdata5": "SX=0;SY=0;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
    "attr_stateflags": "Activation=0;",
    "attr_start_edge": 0,
    "attr_end_edge": 0,
    "attr_ptstartx": 0,
    "attr_ptstarty": 0,
    "attr_ptendx": 0,
    "attr_ptendy": 0,
    "attr_seqno": 0,
    "attr_diagramid": 0,
}


@operation("create_message")
def create_message(
    session,
    diagram: str,
    source: str,
    target: str,
    kind: Literal["sync", "async", "reply"] = "sync",
    name: str = "",
    order: int | None = None,
    guid: str | None = None,
    operation: str | None = None,
) -> str:
    """A ``kind`` message (``sync``, ``async`` or ``reply``) from lifeline ``source`` to lifeline ``target`` (the
    same one: a self message) on Sequence diagram ``diagram``, written as EA's GUI writes it. ``order``: its number,
    the later messages moving down one (as ``show_message``); default last. ``operation`` (a GUID, or a name among
    the target classifier's operations and its parents'): the message is bound to it, as by
    ``set_message_operation``, and named after it (``name`` must then be empty)."""
    if kind not in _MESSAGE_KINDS:
        raise InvalidOperationError(f"kind must be one of {', '.join(_MESSAGE_KINDS)}, not {kind!r}")
    if operation is not None and name:
        raise InvalidOperationError("pass name or operation, not both: a bound message is named after its operation")
    call, returns = _MESSAGE_KINDS[kind]
    start, end = (session.working.resolve(session.find(e, kinds=("element",))) for e in (source, target))
    bound = _operation_for(session, end, operation) if operation is not None else None
    values = {
        "attr_connector_type": "Sequence",
        **_NEW_MESSAGE,
        "attr_ea_guid": primary_guid(session, guid),
        "attr_name": name or None,
        "attr_start_object_id": Ref("t_object", start.key),
        "attr_end_object_id": Ref("t_object", end.key),
        "attr_pdata1": call,
        "attr_pdata4": returns,
    }
    # only the columns the model has: an XMI export has no edge columns (its review then refuses the message)
    if bound is not None:
        values["attr_stateflags"] = _BOUND_STATEFLAGS
    columns = set(session.columns("t_connector"))
    record = new_record(session, "t_connector", {k: v for k, v in values.items() if k in columns}, "Sequence")
    session.put(record)
    if bound is not None:
        _bind(session, record, bound)
    # show_message checks the diagram and the ends and numbers it; a refusal rolls the row back with the operation.
    return show_message(session, diagram, guid_of(record), order=order)


#: StateFlags of a message EA's GUI made bound to an operation (its unbound ones: ``Activation=0;``).
_BOUND_STATEFLAGS = "Activation=0;ExtendActivationUp=0;"
#: The connector tag binding a message to an operation, and the operation tag EA adds when first binding one.
_OPERATION_TAG = "operation_guid"
_OPERATION_SELF_TAG = "ea_guid"


def refuse_in_xmi(session, what: str) -> None:
    """``what`` cannot be written to an XMI export (its reader does not read the rows): refused before anything
    is staged."""
    if isinstance(session.backend, XmiBackend):
        raise InvalidOperationError(
            f"{what} is not offered in an XMI export: edit it in the repository (.qea) or in EA"
        )


def lifeline_classifier(session, element: Record) -> Record | None:
    """The classifier a lifeline stands for: the element itself when it is a class (a class placed as a lifeline),
    else its ``Classifier``, else (a Part) the GUID in ``PDATA1``, as the renderer reads it; None for none."""
    if element.values.get("attr_object_type") == "Class":
        return element
    ref = element.values.get("attr_classifier")
    found = session.working.resolve(ref) if isinstance(ref, Ref) and ref.table == "t_object" else None
    pdata1 = element.values.get("attr_pdata1")
    if found is None and element.values.get("attr_object_type") == "Part" and isinstance(pdata1, str):
        found = session.working.get("t_object", pdata1) if pdata1.startswith("{") else None
    return found


def _lineage(session, classifier: Record) -> list[Record]:
    """``classifier`` and the classes it generalizes, nearest first (each once)."""
    parents: dict[Ref, list[Ref]] = {}
    for c in session.working.records("t_connector"):
        if c.values.get("attr_connector_type") == "Generalization":
            start, end = c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id")
            if isinstance(start, Ref) and isinstance(end, Ref):
                parents.setdefault(start, []).append(end)
    order, seen, queue = [], set(), [Ref("t_object", classifier.key)]
    while queue:
        ref = queue.pop(0)
        record = session.working.resolve(ref) if ref not in seen else None
        seen.add(ref)
        if record is None:
            continue
        order.append(record)
        queue.extend(parents.get(ref, []))
    return order


def _operations_of(session, classifier: Record) -> list[tuple[Record, Record]]:
    """(operation, owner) of ``classifier`` and its parents, the nearest first, each owner's by position."""
    by_owner: dict[Ref, list[Record]] = {}
    for op in session.working.records("t_operation"):
        by_owner.setdefault(op.values.get("attr_object_id"), []).append(op)
    found = []
    for owner in _lineage(session, classifier):
        ops = by_owner.get(Ref("t_object", owner.key), [])
        found += [(op, owner) for op in sorted(ops, key=lambda o: (o.values.get("attr_pos") or 0, str(o.key)))]
    return found


def message_operations(session, message: str) -> list[tuple[str, str, str | None]]:
    """What message ``message`` can be bound to: (GUID, ``name()``, owner's name) of each operation of its target
    lifeline's classifier and of the classes it generalizes; empty when the target has no classifier."""
    record = session.working.resolve(session.find(message, kinds=("connector",)))
    end = record.values.get("attr_end_object_id")
    target = session.working.resolve(end) if isinstance(end, Ref) else None
    classifier = lifeline_classifier(session, target) if target is not None else None
    if classifier is None:
        return []
    return [
        (guid_of(op), f"{op.values.get('attr_name')}()", owner.values.get("attr_name"))
        for op, owner in _operations_of(session, classifier)
    ]


def _operation_for(session, target: Record, operation: str) -> Record:
    """The operation ``operation`` (GUID or name) of lifeline ``target``'s classifier or its parents."""
    refuse_in_xmi(session, "binding a message to an operation")
    who = target.values.get("attr_name") or guid_of(target)
    classifier = lifeline_classifier(session, target)
    if classifier is None:
        raise InvalidOperationError(
            f"the target lifeline {who!r} has no classifier: set one (set_classifier) to bind an operation"
        )
    offered = _operations_of(session, classifier)
    cls = classifier.values.get("attr_name")
    if is_guid(operation):
        matches = [op for op, _ in offered if (guid_of(op) or "").upper() == operation.upper()]
        if not matches:
            raise InvalidOperationError(
                f"{operation} is not an operation of {cls!r} (the target lifeline's classifier) or of its parents"
            )
    else:
        matches = [op for op, _ in offered if op.values.get("attr_name") == operation]
        if not matches:
            raise InvalidOperationError(f"{cls!r} (the target lifeline's classifier) has no operation {operation!r}")
        if len(matches) > 1:
            guids = ", ".join(guid_of(op) for op in matches)
            raise InvalidOperationError(f"{operation!r} names {len(matches)} operations: name one by GUID ({guids})")
    return matches[0]


def _bind(session, message: Record, op: Record) -> None:
    """Bind ``message`` to ``op`` as EA's GUI does: named ``op()``, the connector tag ``operation_guid`` naming it
    (updated when there), and the operation's own ``ea_guid`` tag when it has none."""
    op_guid = guid_of(op)
    current = session.working.get("t_connector", message.key) or message
    session.put(
        Record(
            "t_connector", message.key, {**current.values, "attr_name": f"{op.values.get('attr_name')}()"}, current.rid
        )
    )
    me = Ref("t_connector", message.key)
    tag = next(
        (
            t
            for t in session.working.records("t_connectortag")
            if t.values.get("attr_elementid") == me and t.values.get("attr_property") == _OPERATION_TAG
        ),
        None,
    )
    if tag is None:
        values = {"attr_elementid": me, "attr_property": _OPERATION_TAG, "attr_value": op_guid}
        session.put(new_record(session, "t_connectortag", values))
    elif tag.values.get("attr_value") != op_guid:
        session.put(Record("t_connectortag", tag.key, {**tag.values, "attr_value": op_guid}, tag.rid))
    owner = Ref("t_operation", op.key)
    if not any(
        t.values.get("attr_elementid") == owner and t.values.get("attr_property") == _OPERATION_SELF_TAG
        for t in session.working.records("t_operationtag")
    ):
        values = {"attr_elementid": owner, "attr_property": _OPERATION_SELF_TAG, "attr_value": op_guid}
        session.put(new_record(session, "t_operationtag", values))


def _sequence_message(session, message: str) -> Record:
    record = session.working.resolve(session.find(message, kinds=("connector",)))
    if record.values.get("attr_connector_type") != "Sequence":
        raise InvalidOperationError(f"{message!r} is not a Sequence message")
    return record


@operation("set_message_operation")
def set_message_operation(session, message: str, operation: str) -> str:
    """Bind sequence message ``message`` to ``operation`` (a GUID, or a name among its target lifeline's
    classifier's operations and its parents'), as EA's GUI binds one: named ``operation()``, a connector tag
    ``operation_guid``, and the operation's ``ea_guid`` tag when it has none. Binding again rebinds; unbinding is
    not offered (not observed in EA)."""
    record = _sequence_message(session, message)
    end = record.values.get("attr_end_object_id")
    target = session.working.resolve(end) if isinstance(end, Ref) else None
    if target is None:
        raise InvalidOperationError("the message has no target lifeline")
    _bind(session, record, _operation_for(session, target, operation))
    return guid_of(record)


def _set_key(text: str | None, key: str, value: str | None, after: str | None = None) -> str | None:
    """``text`` (``k=v;`` pairs) with ``key`` set to ``value`` in place, or appended (after ``after``'s pair when
    given); ``value`` empty removes it. None when nothing is left."""
    pairs = [p for p in (text or "").split(";") if p]
    keys = [p.partition("=")[0] for p in pairs]
    if key in keys:
        index = keys.index(key)
        if value:
            pairs[index] = f"{key}={value}"
        else:
            del pairs[index]
    elif value:
        index = keys.index(after) + 1 if after in keys else len(pairs)
        pairs.insert(index, f"{key}={value}")
    return "".join(f"{p};" for p in pairs) or None


@operation("set_message_arguments")
def set_message_arguments(session, message: str, arguments: str | None = None, assign_to: str | None = None) -> str:
    """The arguments (``StyleEx`` ``paramvalues=``) and the assign-to (``PDATA2`` ``retatt=``) of a message bound to
    an operation, as EA's GUI writes them; None leaves one as it is, "" clears it."""
    record = _sequence_message(session, message)
    me = Ref("t_connector", record.key)
    if not any(
        t.values.get("attr_elementid") == me and t.values.get("attr_property") == _OPERATION_TAG
        for t in session.working.records("t_connectortag")
    ):
        raise InvalidOperationError(
            "the message is not bound to an operation: arguments and assign-to are offered on a bound message only"
        )
    refuse_in_xmi(session, "a message's arguments")
    values = dict(record.values)
    if arguments is not None:
        values["attr_styleex"] = _set_key(values.get("attr_styleex"), "paramvalues", arguments)
    if assign_to is not None:
        values["attr_pdata2"] = _set_key(values.get("attr_pdata2"), "retatt", assign_to, after="retval")
    session.put(Record("t_connector", record.key, values, record.rid))
    return guid_of(record)


@operation("set_message_order")
def set_message_order(session, diagram: str, connectors: list[str]) -> str:
    record = _diagram(session, diagram)
    this = Ref("t_diagram", record.key)
    messages = [_message(session, this, c) for c in connectors]
    if len({m.key for m in messages}) != len(messages):
        raise InvalidOperationError("a message is listed twice")
    for message in messages:
        if message.values.get("attr_diagramid") != this:
            raise InvalidOperationError("every message must be shown on the diagram: use show_message")
    # The others on the diagram follow in their stored order, so the numbers stay 1..n with none taken twice.
    listed = {m.key for m in messages}
    rest = sorted(
        (m for m in _messages(session, this) if m.key not in listed),
        key=lambda m: (m.values.get("attr_seqno") or 0, str(m.key)),
    )
    for number, message in enumerate([*messages, *rest], 1):
        if message.values.get("attr_seqno") != number:
            session.put(Record("t_connector", message.key, {**message.values, "attr_seqno": number}, message.rid))
    return guid_of(record)


# --- classes as lifelines: EA's "paste as instance / as link" when a class is dropped on a sequence diagram ---

#: A class placed on a sequence diagram as a lifeline (EA's "as link"): its ObjectStyle after the DUID (EA's GUI row).
_LINK_LIFELINE_STYLE = "NSL=0;BCol=-1;BFol=-1;LCol=-1;LWth=-1;fontsz=0;bold=0;black=0;italic=0;ul=0;charset=0;pitch=0;"
#: What EA's GUI was seen to drop on a sequence diagram as an instance or a link.
_LIFELINE_SOURCES = ("Class",)


def _sequence_diagram(session, diagram: str) -> Record:
    # an XMI export's elements have no classifier columns, and a sequence diagram's rows are not observed there
    refuse_in_xmi(session, "a lifeline from a class")
    record = _diagram(session, diagram)
    if record.values.get("attr_diagram_type") != "Sequence":
        raise InvalidOperationError("lifelines from a class are placed on Sequence diagrams only")
    return record


def _lifeline_source(session, identifier: str) -> Record:
    element = _element(session, identifier)
    if element.values.get("attr_object_type") not in _LIFELINE_SOURCES:
        kind = element.values.get("attr_object_type")
        raise InvalidOperationError(
            f"{element.values.get('attr_name')!r} is a {kind}: only a class is placed as a lifeline or an instance"
            " (as EA was observed doing)"
        )
    return element


def _put_lifeline(session, record: Record, element: Record, style: str, at: Sequence[int] | None) -> str:
    """Show ``element`` on sequence diagram ``record`` as a lifeline (90 wide, the top margin to the lifelines'
    bottom; ``at`` its left, else right of the rightmost, logged as ``at``), in front of every other object as EA
    puts a dropped one (Sequence 1, the others back one). Returns the DUID."""
    this = Ref("t_diagram", record.key)
    rect = _lifeline_rect(session, record, at)
    if at is None:
        session.resolved("at", [rect[0], rect[1]])
    objects = diagram_objects(session, this)
    ref = Ref("t_object", element.key)
    if any(o.values.get("attr_object_id") == ref for o in objects):
        session.warn(
            "already-on-diagram", f"{element.values.get('attr_name')!r} is already on the diagram", guid_of(element)
        )
    for obj in objects:
        values = {**obj.values, "attr_sequence": (obj.values.get("attr_sequence") or 0) + 1}
        session.put(Record("t_diagramobjects", obj.key, values, obj.rid))
    new_duid = _new_duid(session, {duid(o.values.get("attr_objectstyle")) for o in objects})
    row = new_row(
        session,
        "t_diagramobjects",
        {
            "attr_diagram_id": this,
            "attr_object_id": ref,
            **to_ea(rect),
            "attr_sequence": 1,
            "attr_objectstyle": f"DUID={new_duid};{style}",
        },
    )
    session.put(row)
    return new_duid


@operation("place_lifeline")
def place_lifeline(session, diagram: str, element: str, at: Sequence[int] | None = None) -> str:
    """Class ``element`` itself shown as a lifeline on Sequence diagram ``diagram`` (EA's "paste as link"), as EA's
    GUI writes it: 90 wide, from the diagram's top margin down to the other lifelines' bottom, ``at`` its left (its
    top is not used; default right of the rightmost lifeline), in front of the other objects. Returns the DUID."""
    record = _sequence_diagram(session, diagram)
    return _put_lifeline(session, record, _lifeline_source(session, element), _LINK_LIFELINE_STYLE, at)


@operation("create_instance_lifeline")
def create_instance_lifeline(
    session,
    diagram: str,
    classifier: str,
    package: str | None = None,
    name: str | None = None,
    at: Sequence[int] | None = None,
    guid: str | None = None,
) -> str:
    """A new instance of class ``classifier`` (an ``Object`` element, unnamed unless ``name`` is given, in
    ``package``: default the diagram's) shown as a lifeline on Sequence diagram ``diagram`` (EA's "paste as
    instance"), as EA's GUI writes both rows; placed as ``place_lifeline`` places one. Returns its GUID."""
    record = _sequence_diagram(session, diagram)
    cls = _lifeline_source(session, classifier)
    package_ref = (
        session.find(package, kinds=("package",)) if package is not None else record.values.get("attr_package_id")
    )
    if not isinstance(package_ref, Ref):
        raise InvalidOperationError("the diagram has no package: pass package=")
    guid = primary_guid(session, guid)
    now = timestamp(session.now())
    values = {
        "attr_object_type": "Object",
        "attr_ea_guid": guid,
        "attr_name": name or None,
        "attr_package_id": package_ref,
        "attr_author": session.author,
        "attr_createddate": now,
        "attr_modifieddate": now,
        "attr_parentid": unset_value("t_object", "attr_parentid", {})[0],
        "attr_classifier": Ref("t_object", cls.key),
        "attr_classifier_guid": guid_of(cls),
    }
    element = new_record(session, "t_object", values, "Object")
    session.put(element)
    _put_lifeline(session, record, element, OBJECT_STYLES["Sequence"], at)
    return guid


# --- combined fragment operands ---

#: The ``t_xref`` row holding a fragment's operands, bottom first: ``@PAR;Name=<guard>;Size=<px>;GUID=<guid>;@ENDPAR;``.
_PARTITIONS = "Partitions"
_OPERAND = re.compile(r"@PAR;(.*?)@ENDPAR;", re.DOTALL)
#: The height of an operand EA's GUI adds (the fragment grows by it).
_NEW_OPERAND = 40


def _fragment(session, identifier: str) -> Record:
    refuse_in_xmi(session, "editing a combined fragment's operands")
    element = _element(session, identifier)
    if element.values.get("attr_object_type") != "InteractionFragment":
        raise InvalidOperationError(f"{element.values.get('attr_name')!r} is not a combined fragment")
    return element


def _partitions(session, fragment: Record) -> Record | None:
    guid = (guid_of(fragment) or "").upper()
    for xref in session.working.records("t_xref"):
        if xref.values.get("attr_name") == _PARTITIONS and str(xref.values.get("attr_client") or "").upper() == guid:
            return xref
    return None


def _operands(xref: Record | None) -> list[list[tuple[str, str]]]:
    """The operands as stored (bottom first), each its ``(key, value)`` pairs in their order."""
    if xref is None:
        return []
    return [
        [(k, v) for k, _, v in (pair.partition("=") for pair in body.split(";") if pair)]
        for body in _OPERAND.findall(xref.values.get("attr_description") or "")
    ]


def _encode(operands: list[list[tuple[str, str]]]) -> str:
    return "".join("@PAR;" + "".join(f"{k}={v};" for k, v in pairs) + "@ENDPAR;" for pairs in operands)


def _value(pairs: list[tuple[str, str]], key: str) -> str:
    return next((v for k, v in pairs if k == key), "")


def _with(pairs: list[tuple[str, str]], key: str, value: str) -> list[tuple[str, str]]:
    return [(k, value if k == key else v) for k, v in pairs]


def _size(pairs: list[tuple[str, str]]) -> int:
    text = _value(pairs, "Size")
    return int(text) if text.lstrip("-").isdigit() else 0


def fragment_operands(session, fragment: str) -> list[tuple[str, str, int]]:
    """Fragment ``fragment``'s operands top to bottom: (GUID, guard, height)."""
    element = session.working.resolve(session.find(fragment, kinds=("element",)))
    stored = _operands(_partitions(session, element))
    return [(_value(p, "GUID"), _value(p, "Name"), _size(p)) for p in reversed(stored)]


def _guard(guard: str) -> str:
    if ";" in guard:
        raise InvalidOperationError("a guard cannot hold ';' (EA separates an operand's fields with it)")
    return guard


def _save_operands(session, fragment: Record, xref: Record | None, operands: list[list[tuple[str, str]]]) -> None:
    if not operands:
        if xref is not None:
            session.drop("t_xref", xref.key)
        return
    if xref is None:
        values = {
            "attr_name": _PARTITIONS,
            "attr_type": "element property",
            "attr_description": _encode(operands),
            "attr_client": guid_of(fragment),
        }
        session.put(new_record(session, "t_xref", values, _PARTITIONS))
    else:
        session.put(Record("t_xref", xref.key, {**xref.values, "attr_description": _encode(operands)}, xref.rid))


def _index(operands: list[list[tuple[str, str]]], operand: str) -> int:
    for i, pairs in enumerate(operands):
        if _value(pairs, "GUID").upper() == operand.upper():
            return i
    raise InvalidOperationError(f"the fragment has no operand {operand}")


@operation("add_operand")
def add_operand(session, fragment: str, guard: str = "", guid: str | None = None) -> str:
    """A new operand at the bottom of combined fragment ``fragment``, guarded by ``guard`` as typed (no brackets
    added), as EA's GUI adds one: 40 px high, and the fragment grows 40 px on every diagram showing it. Returns the
    operand's GUID."""
    element = _fragment(session, fragment)
    _guard(guard)
    if guid is not None and not is_guid(guid):
        raise InvalidOperationError(f"{guid!r} is not a GUID")
    xref = _partitions(session, element)
    operands = _operands(xref)
    if not operands:
        session.warn(
            "unverified-default", "the first operand of a fragment without any is not observed in EA", guid_of(element)
        )
    new = guid or session.new_guid()
    if guid is not None:
        session.created(guid)
    operands.insert(0, [("Name", guard), ("Size", str(_NEW_OPERAND)), ("GUID", new)])
    _save_operands(session, element, xref, operands)
    ref = Ref("t_object", element.key)
    for obj in session.working.records("t_diagramobjects"):
        if obj.values.get("attr_object_id") == ref:
            left, top, right, bottom = from_ea(obj.values)
            values = {**obj.values, **to_ea((left, top, right, bottom + _NEW_OPERAND))}
            session.put(Record("t_diagramobjects", obj.key, values, obj.rid))
    return new


@operation("update_operand")
def update_operand(session, fragment: str, operand: str, guard: str) -> str:
    """Operand ``operand`` (its GUID) of combined fragment ``fragment`` guarded by ``guard`` as typed; nothing else
    changes (EA's GUI). Returns the operand's GUID."""
    element = _fragment(session, fragment)
    xref = _partitions(session, element)
    operands = _operands(xref)
    i = _index(operands, operand)
    operands[i] = _with(operands[i], "Name", _guard(guard))
    _save_operands(session, element, xref, operands)
    return _value(operands[i], "GUID")


@operation("delete_operand")
def delete_operand(session, fragment: str, operand: str) -> str:
    """Operand ``operand`` (its GUID) taken off combined fragment ``fragment`` as EA's GUI takes one off: its height
    goes to the operand above it, so the fragment keeps its height. Returns the fragment's GUID."""
    element = _fragment(session, fragment)
    xref = _partitions(session, element)
    operands = _operands(xref)
    i = _index(operands, operand)
    gone = operands.pop(i)
    if i < len(operands):  # stored bottom first: the next one is drawn above it
        operands[i] = _with(operands[i], "Size", str(_size(operands[i]) + _size(gone)))
    elif operands:
        session.warn(
            "unverified-default",
            "deleting the topmost operand is not observed in EA: its height goes to the one below",
            guid_of(element),
        )
        operands[i - 1] = _with(operands[i - 1], "Size", str(_size(operands[i - 1]) + _size(gone)))
    else:
        session.warn(
            "unverified-default",
            "deleting a fragment's only operand is not observed in EA: its Partitions row is deleted",
            guid_of(element),
        )
    _save_operands(session, element, xref, operands)
    return guid_of(element)
