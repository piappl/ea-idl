"""Test oracle for the edit-support members of ``Details`` (``refs``, ``used_by``, ``related``, ``literal_rows``):
the same answers by
whole-table scans and the index-free ``query`` functions, so tests can check the indexed reads against them."""

from __future__ import annotations

from eacore.records import Record, Ref
from eaedit.ops import query
from eaedit.resolve import guid_of, is_package_twin
from eaedit.ui.read import _package_of, icon_of
from eaedit.ui.schemas import ItemRef


def _guid(session, ref) -> str | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return guid_of(record) if record is not None else None


def _element(session, ref) -> Record | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    if record is None or record.table != "t_object" or is_package_twin(record):
        return None
    return record


def _item(session, record: Record, connectors: int = 0) -> ItemRef:
    return ItemRef(
        guid=guid_of(record),
        name=record.values.get("attr_name"),
        icon=icon_of(session, record),
        package=_package_of(session, record),
        connectors=connectors,
    )


def _package_guid(session, record: Record) -> str | None:
    rs = session.working
    if record.table == "t_package":
        return _guid(session, record.values.get("attr_parent_id"))
    if record.table == "t_attribute":
        record = rs.resolve(record.values.get("attr_object_id"))
        if record is None:
            return None
    package = rs.owner_package(Ref(record.table, record.key))
    return _guid(session, Ref(package.table, package.key)) if package is not None else None


def edit_refs(session, guid: str) -> dict:
    """``{"refs": ..., "used_by": [...], "related": [...]}`` as ``read.details`` should give them."""
    rs = session.working
    record = rs.resolve(session.find(guid, kinds=("package", "element", "attribute", "connector", "diagram")))
    refs: dict[str, str | None] = {"package": _package_guid(session, record)}
    used_by: list[ItemRef] = []
    related: list[ItemRef] = []
    if record.table == "t_attribute":
        refs["owner"] = _guid(session, record.values.get("attr_object_id"))
        refs["classifier"] = _guid(session, record.values.get("attr_classifier"))
        target, _ = query.type_target(session, record)
        refs["type"] = guid_of(target) if target is not None else None
        association = query.linked_association(session, record)
        refs["association"] = guid_of(association) if association is not None else None
    elif record.table == "t_connector":
        values = record.values
        refs["source"] = _guid(session, values.get("attr_start_object_id"))
        refs["target"] = _guid(session, values.get("attr_end_object_id"))
        refs["attribute"] = None
        if values.get("attr_connector_type") == "Association":
            for attribute in rs.records("t_attribute"):
                if attribute.values.get("attr_object_id") == values.get(
                    "attr_start_object_id"
                ) and attribute.values.get("attr_name") == values.get("attr_destrole"):
                    linked = query.linked_association(session, attribute)
                    if linked is not None and linked.key == record.key:
                        refs["attribute"] = guid_of(attribute)
                        break
    elif record.table == "t_object" and not is_package_twin(record):
        ref = Ref("t_object", record.key)
        owners: dict = {}
        for attribute in rs.records("t_attribute"):
            target, _ = query.type_target(session, attribute)
            owner = _element(session, attribute.values.get("attr_object_id"))
            if target is not None and target.key == record.key and owner is not None:
                owners.setdefault(owner.key, owner)
        counts: dict = {}
        others: dict = {}
        for conn in rs.records("t_connector"):
            values = conn.values
            start, end = values.get("attr_start_object_id"), values.get("attr_end_object_id")
            if values.get("attr_connector_type") == "Generalization" and end == ref:
                source = _element(session, start)
                if source is not None:
                    owners.setdefault(source.key, source)
            if ref not in (start, end):
                continue
            other = _element(session, end if start == ref else start)
            if other is None or other.key == record.key:
                continue
            others[other.key] = other
            counts[other.key] = counts.get(other.key, 0) + 1
        used_by = sorted((_item(session, r) for r in owners.values()), key=lambda r: (r.name or "", r.guid))
        related = sorted((_item(session, others[k], counts[k]) for k in others), key=lambda r: (r.name or "", r.guid))
    return {
        "refs": {k: v for k, v in refs.items() if v},
        "used_by": [r.model_dump() for r in used_by],
        "related": [r.model_dump() for r in related],
    }


def literal_rows(session, guid: str) -> list[dict]:
    """``literal_rows`` as ``read.details`` should give them: an Enumeration's attributes by position, by a scan."""
    rs = session.working
    record = rs.resolve(session.find(guid, kinds=("package", "element", "attribute", "connector", "diagram")))
    if record.table != "t_object" or record.values.get("attr_object_type") != "Enumeration":
        return []
    rows = [a for a in rs.records("t_attribute") if a.values.get("attr_object_id") == Ref("t_object", record.key)]
    rows.sort(key=lambda a: (a.values.get("attr_pos") or 0, str(a.key)))
    return [
        {
            "guid": guid_of(a),
            "name": a.values.get("attr_name"),
            "notes": a.values.get("attr_notes"),
            "position": a.values.get("attr_pos") or 0,
        }
        for a in rows
    ]
