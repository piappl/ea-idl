"""Diagram rows in the structural planner (probe 5).

A diagram object's Sequence is not a value in the file: EA writes a diagram's objects in Sequence order and numbers
their ``seqno`` densely from 1 (D2). A restack, an update of ``t_diagramobjects.attr_sequence``, therefore rewrites
the order of its diagram's objects and their ``seqno``s (D8, R3): objects in Sequence ascending (each as the change
set leaves it), ties by Instance_ID descending. The reader numbers Instance_IDs in document order, so an object
given the Sequence of another one lands in that one's place, before it when moving up and after it when moving down.
Each diagram is planned once, when every change is seen (``finish``): its objects are cut and re-inserted in the new
order where the first one was, each with its new ``seqno`` and any value patch planned inside it. Every object's
Sequence reads back as its place (``StructurePlan.derived``): a value beyond the order, such as the 999999 of an
object made through EA's API, is not kept (R2).
"""

from __future__ import annotations

from eacore.changes import Update
from eacore.records import Key, Record, Ref, key_str
from eacore.xmi.edits import TextEdit, XmiPatchError, element_span
from eacore.xmi.index import xmi_id
from eacore.xmi.plan_context import Context, Refused

_OBJECTS = "t_diagramobjects"


class _DiagramObjects:
    """``t_diagramobjects``: the restack (Sequence) of an existing object."""

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        if "attr_sequence" not in update.changes or (record.table, record.key) in ctx.deleted:
            return
        new = update.changes["attr_sequence"][1]
        if isinstance(new, bool) or not isinstance(new, int):
            raise Refused(f"attr_sequence {new!r} is not a whole number")
        diagram = record.values.get("attr_diagram_id")
        if not isinstance(diagram, Ref) or diagram.table != "t_diagram":
            raise Refused(f"attr_diagram_id {diagram!r} names no diagram")
        ctx.handled.add((record.table, record.key, "attr_sequence"))
        ctx.restacked.setdefault(diagram.key, []).append(f"restack {_OBJECTS} {key_str(record.key)}")

    def finish(self, ctx: Context) -> list[str]:
        reasons = []
        for diagram, whats in ctx.restacked.items():
            what = "; ".join(whats)
            try:
                self.restack(ctx, diagram, what)
            except (Refused, XmiPatchError) as exc:
                reasons.append(f"cannot restack the objects of t_diagram {key_str(diagram)} in XMI: {exc}")
        return reasons

    @staticmethod
    def diagram(ctx: Context, key: Key) -> int:
        """The EXT ``diagram`` element of t_diagram ``key``."""
        found = [
            i for i, tag in enumerate(ctx.doc.tags) if tag.name == "diagram" and ctx.get(i, "xmi:id") == xmi_id(key)
        ]
        if len(found) != 1:
            raise Refused(f"{len(found)} diagram elements in this export are this diagram")
        return found[0]

    def restack(self, ctx: Context, key: Key, what: str) -> None:
        ref = Ref("t_diagram", key)
        elements = ctx.child(self.diagram(ctx, key), "elements")
        if elements is None:
            raise Refused("the diagram has no elements")
        if elements in ctx.diagram_lists or any(
            r.table == _OBJECTS and r.values.get("attr_diagram_id") == ref for r in ctx.inserted.values()
        ):
            raise Refused("its objects are also inserted or removed in this change set (not supported yet)")
        tags = [i for i in ctx.kids(elements, "element") if "seqno" in ctx.doc.tags[i].attrs]
        records = sorted(
            (r for r in ctx.records.records(_OBJECTS) if r.values.get("attr_diagram_id") == ref),
            key=lambda r: r.rid if r.rid is not None else 0,
        )
        if any((_OBJECTS, r.key) in ctx.deleted for r in records):
            raise Refused("its objects are also inserted or removed in this change set (not supported yet)")
        if any(isinstance(s, bool) or not isinstance(s, int) for s in (ctx.after(r, "attr_sequence") for r in records)):
            raise Refused("an object's attr_sequence is not a whole number")
        subjects = [ctx.get(i, "subject") for i in tags]
        if len(records) != len(tags) or any(
            not isinstance(object_id := r.values.get("attr_object_id"), Ref)
            or subject not in (xmi_id(object_id.key), xmi_id(object_id.key, package=True))
            for r, subject in zip(records, subjects)
        ):
            raise Refused("its object elements in the file do not match its t_diagramobjects records")
        # R3: Sequence ascending, ties by Instance_ID descending
        order = sorted(zip(tags, records), key=lambda pair: (ctx.after(pair[1], "attr_sequence"), -(pair[1].rid or 0)))
        for place, (_, record) in enumerate(order, 1):
            ctx.derived[(_OBJECTS, record.key, "attr_sequence")] = place
        if [tag for tag, _ in order] == tags:
            for place, tag in enumerate(tags, 1):
                if ctx.get(tag, "seqno") != str(place):
                    ctx.set_attr(tag, "seqno", str(place), what)
            return
        tokens = [ctx.cut(tag, {(tag, "seqno"): str(place)}, what) for place, (tag, _) in enumerate(order, 1)]
        try:
            start = element_span(ctx.doc, tags[0])[0]
        except XmiPatchError as exc:
            raise Refused(str(exc)) from exc
        pad = "\t" * ctx.doc.tags[tags[0]].depth
        ctx.edits.append(TextEdit(start, start, "".join(f"{pad}{token}\n" for token in tokens), what))


DIAGRAM_OBJECTS = _DiagramObjects()
