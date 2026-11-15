"""Diagram rows in the structural planner (probe 5, D1-D3, D6, D8-D10, D12; R3, R5, R7).

- ``t_diagram``: a new diagram is an EXT ``diagram`` (``fragments.ext_diagram``) appended after the last diagram of
  its package's group, the groups in package-tree order (D6, R3); its objects and links inserted in the same change
  set are built into it. Its ``localID`` continues the file's (R2). A deleted diagram's EXT ``diagram`` goes (D12);
  its objects and links must be deleted with it, as eaedit's ``delete_diagram`` does.
- ``t_diagramobjects`` and ``t_diagramlinks``: an object or link inserted, deleted or restacked (an update of
  ``attr_sequence``) changes its diagram, which is planned once when every change is seen (``finish``). EA writes a
  diagram's objects in Sequence order, ties by Instance_ID descending, and numbers their ``seqno`` densely from 1
  (D2, R3). The reader numbers Instance_IDs in document order and a new object gets the next one (R2), so an object
  given the Sequence of another one lands before it. If the objects that stay keep their order, each new one goes
  in place before the next one that stays and the others get their new ``seqno``; otherwise every object is cut and
  re-inserted in the new order where the first one was, each with its new ``seqno`` and any value patch planned
  inside it. Every object's Sequence reads back as its place (``StructurePlan.derived``): a value beyond the order,
  such as the 999999 of an object made through EA's API, is not kept (R2). New links go after the existing ones
  (D10). A diagram left with neither objects nor links has no ``elements`` (D1).
- D13: a moved package's diagrams, and its subpackages', are cut and re-inserted where package-tree order puts them
  once the moves are made (``move_with_packages``); their ``model`` is unchanged (it names the package itself).
- A deleted diagram must not stay named by a record the change set keeps (a message's ``attr_diagramid``, an
  InteractionFragment's ``attr_pdata1``): eaedit clears those references, and the clear is judged as any update.
  A diagram object is not removed while a link the change set keeps still has that element as an end (F4: EA leaves
  such a link out).
- R5: these rows are the only writer of a diagram's objects and links. An element or connector delete leaves them to
  its rows' deletes (``kept`` names a row the change set keeps); only a diagram element the records hold no row for
  is removed with its subject (``structure_elements``), and those diagrams are renumbered in document order (F3).
"""

from __future__ import annotations

from typing import Any

from eacore.changes import Update
from eacore.embedded import duid
from eacore.records import Key, Record, Ref, key_str
from eacore.xmi.edits import TextEdit, XmiPatchError, element_span
from eacore.xmi.fragments import diagram_link, diagram_object, ext_diagram
from eacore.xmi.diagrams import pdata_style1
from eacore.xmi.document import UnsupportedXmiError
from eacore.xmi.index import xmi_id
from eacore.xmi.plan_context import Context, Refused
from eacore.xmi.reader import ea_guid

_DIAGRAMS = "t_diagram"
_OBJECTS = "t_diagramobjects"
_LINKS = "t_diagramlinks"
#: the column naming each row's diagram
_DIAGRAM_OF = {_OBJECTS: "attr_diagram_id", _LINKS: "attr_diagramid"}
#: a Diagram_Type a new diagram may have besides those the export holds (R7: probe 5's)
_NEW_TYPES = frozenset({"Logical"})


def _diagram_key(record: Record) -> Key:
    ref = record.values.get(_DIAGRAM_OF[record.table])
    if not isinstance(ref, Ref) or ref.table != _DIAGRAMS:
        raise Refused(f"{_DIAGRAM_OF[record.table]} {ref!r} names no diagram")
    return ref.key


def rows_of(ctx: Context, table: str, column: str, ref: Ref) -> list[Record]:
    """The export's ``table`` rows whose ``column`` is ``ref``."""
    return [r for r in ctx.records.records(table) if r.values.get(column) == ref]


def kept_rows(ctx: Context, table: str, column: str, ref: Ref) -> list[str]:
    """The export's ``table`` rows naming ``ref`` in ``column`` that the change set keeps (R5)."""
    return [f"{table} {key_str(r.key)}" for r in rows_of(ctx, table, column, ref) if (table, r.key) not in ctx.deleted]


def unheld_elements(ctx: Context, subject: str) -> list[int]:
    """The diagram ``element``s naming ``subject`` that no ``t_diagramobjects`` or ``t_diagramlinks`` row holds: only
    these go with their subject (R5)."""
    found = []
    for i in ctx.index.diagram_objects.get(subject, []):
        elements = ctx.doc.tags[i].parent
        diagram = ctx.doc.tags[elements].parent if elements is not None else None
        own = ctx.get(diagram, "xmi:id") if diagram is not None else None
        try:
            ref = Ref(_DIAGRAMS, ea_guid(own or ""))
        except UnsupportedXmiError:
            found.append(i)
            continue
        if "seqno" in ctx.doc.tags[i].attrs:
            rows = [
                r
                for r in rows_of(ctx, _OBJECTS, "attr_diagram_id", ref)
                if _names(r.values.get("attr_object_id"), subject)
                and duid(r.values.get("attr_objectstyle")) == duid(ctx.get(i, "style"))
            ]
        else:
            rows = [
                r
                for r in rows_of(ctx, _LINKS, "attr_diagramid", ref)
                if _names(r.values.get("attr_connectorid"), subject)
            ]
        if not rows:
            found.append(i)
    return found


def _names(ref: Any, subject: str | None) -> bool:
    """Whether a row's element or connector Ref is a diagram element's ``subject``."""
    return isinstance(ref, Ref) and subject in (xmi_id(ref.key), xmi_id(ref.key, package=True))


def diagram_tag(ctx: Context, key: Key) -> int:
    """The EXT ``diagram`` element of t_diagram ``key``."""
    tag = ctx.index.diagrams.get(xmi_id(key))
    if tag is None:
        raise Refused(f"t_diagram {key_str(key)} has no EXT diagram in this export")
    return tag


def shown(ctx: Context, diagram: Key) -> set[Ref]:
    """The elements diagram ``diagram`` shows as this change set leaves it."""
    ref = Ref(_DIAGRAMS, diagram)
    objects = [r for r in rows_of(ctx, _OBJECTS, "attr_diagram_id", ref) if (_OBJECTS, r.key) not in ctx.deleted]
    objects += [r for r in ctx.inserted.values() if r.table == _OBJECTS and r.values.get("attr_diagram_id") == ref]
    return {r.values.get("attr_object_id") for r in objects}


class _Diagrams:
    """``t_diagram``: new and deleted diagrams; and, once every change is seen, each changed diagram's objects and
    links (``finish``)."""

    def insert(self, ctx: Context, record: Record) -> None:
        key, values = record.key, record.values
        if values.get("attr_ea_guid") != key:
            raise Refused(f"attr_ea_guid {values.get('attr_ea_guid')!r} is not its key")
        kind = values.get("attr_diagram_type")
        types = {r.values.get("attr_diagram_type") for r in ctx.records.records(_DIAGRAMS)} | _NEW_TYPES
        if kind not in types:
            raise Refused(
                f"a diagram of type {kind} is not observed in EA (this export holds {sorted(map(str, types))})"
            )
        package = ctx.package_key(values.get("attr_package_id"), "its attr_package_id")
        if ("t_package", package) in ctx.inserted:
            raise Refused("a diagram of a package inserted in the same change set is not evidenced")
        if ctx.index.uml.get(xmi_id(package, package=True)) is None:
            raise Refused(f"its package t_package {key_str(package)} is not in this export")
        parent = values.get("attr_parentid")
        if parent not in (None, 0):
            if not isinstance(parent, Ref) or parent.table != "t_object":
                raise Refused(f"attr_parentid {parent!r} is no t_object Ref")
            owner = ctx.inserted.get(("t_object", parent.key)) or ctx.records.get("t_object", parent.key)
            if owner is None or ("t_object", parent.key) in ctx.deleted:
                raise Refused(f"its owner t_object {key_str(parent.key)} is not in this export")
            if ctx.element_package(owner) != values.get("attr_package_id"):
                raise Refused("an element's diagram is in its element's package (its owner, D6)")
        if values.get("attr_swimlanes") is None:
            ctx.unheld.add((_DIAGRAMS, key, "attr_swimlanes"))  # EA writes its default for a NULL one
        if values.get("attr_pdata") is not None:
            # its keys that style1 holds are written there (``diagrams.pdata_style1``); the column is not read back
            try:
                pdata_style1(values["attr_pdata"])
            except ValueError as exc:
                raise Refused(str(exc)) from exc
            ctx.unheld.add((_DIAGRAMS, key, "attr_pdata"))
        ctx.new_diagrams[key] = ctx.next_localid("diagram")
        ctx.diagram_changes.setdefault(key, []).append(f"insert t_diagram {key_str(key)}")

    def delete(self, ctx: Context, record: Record) -> None:
        me = Ref(_DIAGRAMS, record.key)
        kept = kept_rows(ctx, _OBJECTS, "attr_diagram_id", me) + kept_rows(ctx, _LINKS, "attr_diagramid", me)
        if kept:
            raise Refused(f"its {', '.join(kept)} must be deleted with it")
        naming = [
            f"{table} {key_str(r.key)} {column}"
            for table in ("t_object", "t_connector")
            for r in ctx.records.records(table)
            if (table, r.key) not in ctx.deleted
            for column in r.values
            if ctx.after(r, column) == me
        ]
        if naming:
            raise Refused(f"{', '.join(naming)} still names it: clear it or delete the record with it")
        ctx.remove(diagram_tag(ctx, record.key), f"delete t_diagram {key_str(record.key)}")

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """A diagram's values are the value path's."""

    def finish(self, ctx: Context) -> list[str]:
        reasons = []
        for key, whats in ctx.diagram_changes.items():
            if (_DIAGRAMS, key) in ctx.deleted:
                continue
            what = "; ".join(whats)
            try:
                if key in ctx.new_diagrams:
                    self.build(ctx, key, what)
                else:
                    self.plan(ctx, key, what)
            except (Refused, XmiPatchError, ValueError) as exc:
                verb = "insert" if key in ctx.new_diagrams else "change the objects and links of"
                reasons.append(f"cannot {verb} t_diagram {key_str(key)} in XMI: {exc}")
        try:
            self.move_with_packages(ctx)
        except (Refused, XmiPatchError) as exc:
            reasons.append(f"cannot move the diagrams of the moved packages in XMI: {exc}")
        return reasons + self.renumber(ctx)

    @staticmethod
    def package_tree(ctx: Context, moves: dict[Key, Any]) -> tuple[list[str], dict[str, str | None]]:
        """The UML packages' ids in package-tree order as package ``moves`` (key -> new parent Ref) leave them (a
        moved package last among its new parent's children, as ``Context.move`` puts it), and each one's parent."""
        tags = [
            t.index
            for t in ctx.doc.tags
            if t.name == "packagedElement" and ctx.get(t.index, "xmi:type") == "uml:Package"
        ]
        ids = {i: ctx.get(i, "xmi:id") or "" for i in tags}
        parent: dict[str, str | None] = {}
        children: dict[str | None, list[str]] = {}
        for i in tags:
            node = ctx.doc.tags[i].parent
            while node is not None and node not in ids:
                node = ctx.doc.tags[node].parent
            parent[ids[i]] = ids[node] if node is not None else None
            children.setdefault(parent[ids[i]], []).append(ids[i])
        for key, ref in moves.items():
            own, new = xmi_id(key, package=True), xmi_id(ctx.package_key(ref, "its new parent"), package=True)
            if own not in parent or new not in parent:
                raise Refused(f"package {own} or its new parent {new} is not a UML package of this export")
            children[parent[own]].remove(own)
            children.setdefault(new, []).append(own)
            parent[own] = new
        order: list[str] = []

        def visit(own: str) -> None:
            order.append(own)
            for child in children.get(own, []):
                visit(child)

        for root in children.get(None, []):
            visit(root)
        return order, parent

    def move_with_packages(self, ctx: Context) -> None:
        """D13: the diagrams of moved packages (and their subpackages') go where package-tree order puts them, after
        the last diagram that stays before them; their text is unchanged."""
        if not ctx.package_moves or ctx.index.diagram_list < 0:
            return
        what = "; ".join(f"move t_package {key_str(k)}" for k in ctx.package_moves)
        diagrams = self.listed(ctx)
        packages = [self.package_of(ctx, t) for t in diagrams]
        moved = self.moved_tree(ctx, diagrams, packages)
        if moved is None:
            return
        rank, movers = moved
        new_order = [t for _, t in sorted(zip((rank[p] for p in packages), diagrams), key=lambda e: e[0])]
        if new_order == diagrams:
            return
        for after, tags in self.mover_groups(new_order, movers).items():
            texts = [ctx.cut(t, {}, what) for t in tags]
            if after is not None:
                ctx.add_child(ctx.index.diagram_list, "\n".join(texts), what, after=after)
            else:
                first = next(t for t in diagrams if t not in movers)
                ctx.insert_before(first, texts, what)

    def moved_tree(
        self, ctx: Context, diagrams: list[int], packages: list[str | None]
    ) -> tuple[dict[str, int], set[int]] | None:
        """The change set's package moves applied: each package's rank in the new package-tree order and the
        ``diagrams`` (owned by ``packages``) that move with a package; None when no diagram moves."""
        # a package moved into a package inserted in this change set: no diagram of its subtree has a place yet
        moves = {}
        _, before = self.package_tree(ctx, {})
        for key, ref in ctx.package_moves.items():
            if ("t_package", ctx.package_key(ref, "its new parent")) not in ctx.inserted:
                moves[key] = ref
            elif any(self.within(p, {xmi_id(key, package=True)}, before) for p in packages):
                raise Refused(f"a package with diagrams moved into a new package ({key_str(key)}) is not evidenced")
        if not moves:
            return None
        order, parent = self.package_tree(ctx, moves)
        rank = {own: i for i, own in enumerate(order)}
        moved = {xmi_id(k, package=True) for k in moves}
        if any(p not in rank for p in packages):
            raise Refused("a diagram of this export is in no UML package of it")
        movers = {t for t, p in zip(diagrams, packages) if self.within(p, moved, parent)}
        if not movers:
            return None
        stays = [rank[p] for t, p in zip(diagrams, packages) if t not in movers]
        if stays != sorted(stays):
            raise Refused("this export's diagrams are not in package-tree order")
        return rank, movers

    @staticmethod
    def mover_groups(new_order: list[int], movers: set[int]) -> dict[int | None, list[int]]:
        """The moved diagrams by the diagram that stays right before them in ``new_order`` (None: before all)."""
        groups: dict[int | None, list[int]] = {}
        anchor = None
        for tag in new_order:
            if tag in movers:
                groups.setdefault(anchor, []).append(tag)
            else:
                anchor = tag
        return groups

    @staticmethod
    def within(own: str | None, packages: set[str], parent: dict[str, str | None]) -> bool:
        """Whether package ``own`` is one of ``packages`` or inside one (``parent``: each package's parent)."""
        while own is not None:
            if own in packages:
                return True
            own = parent.get(own)
        return False

    @staticmethod
    def listed(ctx: Context) -> list[int]:
        """The EXT ``diagram``s this change set keeps, in document order."""
        return [t for t in ctx.kids(ctx.index.diagram_list, "diagram") if not ctx.is_removed(t)]

    @staticmethod
    def package_of(ctx: Context, tag: int) -> str | None:
        model = ctx.child(tag, "model")
        return ctx.get(model, "package") if model is not None else None

    # the objects and links of a diagram

    @staticmethod
    def inserted(ctx: Context, table: str, key: Key) -> list[Record]:
        """``table`` rows inserted on diagram ``key``, in change set order."""
        ref = Ref(_DIAGRAMS, key)
        return [r for r in ctx.inserted.values() if r.table == table and r.values.get(_DIAGRAM_OF[table]) == ref]

    @staticmethod
    def sequence(ctx: Context, record: Record) -> int:
        value = ctx.after(record, "attr_sequence")
        if isinstance(value, bool) or not isinstance(value, int):
            raise Refused(f"{record.table} {key_str(record.key)} attr_sequence {value!r} is not a whole number")
        return value

    def order(self, ctx: Context, entries: list[tuple[Any, Record, int]]) -> list[tuple[Any, Record, int]]:
        """R3: Sequence ascending, ties by Instance_ID descending; each object's Sequence reads back as its place."""
        order = sorted(entries, key=lambda e: (self.sequence(ctx, e[1]), -e[2]))
        for place, (_, record, _) in enumerate(order, 1):
            ctx.derived[(_OBJECTS, record.key, "attr_sequence")] = place
        return order

    @staticmethod
    def new_entries(ctx: Context, key: Key) -> list[tuple[Any, Record, int]]:
        """The objects inserted on diagram ``key``, each with its new Instance_ID (R2)."""
        return [(None, r, ctx.instance_of(r)) for r in _Diagrams.inserted(ctx, _OBJECTS, key)]

    @staticmethod
    def object_text(ctx: Context, record: Record, seqno: int) -> str:
        return diagram_object(record.values, _subject(ctx, record.values.get("attr_object_id")), seqno, ctx.encoding)

    def link_texts(self, ctx: Context, key: Key) -> list[str]:
        texts = []
        for record in self.inserted(ctx, _LINKS, key):
            texts.append(
                diagram_link(record.values, _subject(ctx, record.values.get("attr_connectorid")), ctx.encoding)
            )
        return texts

    def build(self, ctx: Context, key: Key, what: str) -> None:
        """A new diagram with its new objects and links, after the last diagram of its package's group (D6)."""
        record = ctx.inserted[_DIAGRAMS, key]
        values = record.values
        order = self.order(ctx, self.new_entries(ctx, key))
        objects = [self.object_text(ctx, r, place) for place, (_, r, _) in enumerate(order, 1)]
        parent = values.get("attr_parentid")
        package = ctx.package_key(values.get("attr_package_id"), "its attr_package_id")
        text = ext_diagram(
            values,
            owner_id=xmi_id(package, package=True),
            parent_id=xmi_id(parent.key) if isinstance(parent, Ref) else None,
            localid=ctx.new_diagrams[key],
            elements=[*objects, *self.link_texts(ctx, key)],
            encoding=ctx.encoding,
        )
        self.place(ctx, package, text, what)

    def place(self, ctx: Context, package: Key, text: str, what: str) -> None:
        """R3 (D6): after the last diagram of the package's group; the groups are in package-tree order (the UML
        packages' document order), so a package without diagrams starts its group after the last diagram of the
        packages before it."""
        diagrams = ctx.kids(ctx.index.diagram_list, "diagram") if ctx.index.diagram_list >= 0 else []
        if not diagrams:
            raise Refused("this export has no EXT diagrams to place it among (not evidenced)")
        if ctx.package_moves and self.place_among_moves(ctx, package, text, what):
            return
        packages = [
            ctx.get(t.index, "xmi:id")
            for t in ctx.doc.tags
            if t.name == "packagedElement" and ctx.get(t.index, "xmi:type") == "uml:Package"
        ]
        rank = {own: i for i, own in enumerate(packages)}
        groups = []
        for tag in diagrams:
            model = ctx.child(tag, "model")
            owner = ctx.get(model, "package") if model is not None else None
            if owner not in rank:
                raise Refused(f"diagram {ctx.get(tag, 'xmi:id')} is in no UML package of this export")
            groups.append(rank[owner])
        if groups != sorted(groups):
            raise Refused("this export's diagrams are not in package-tree order")
        mine = rank[xmi_id(package, package=True)]
        before = [tag for tag, group in zip(diagrams, groups) if group <= mine]
        if before:
            ctx.add_child(ctx.index.diagram_list, text, what, after=before[-1])
            return
        ctx.insert_before(diagrams[0], text.split("\n"), what)

    def place_among_moves(self, ctx: Context, package: Key, text: str, what: str) -> bool:
        """R3 with the change set's package moves applied (probe 5 made diagrams and moved a package in one pass):
        after the last diagram that stays (is not moved) and comes before the new one in the new package-tree order.
        False when no diagram moves (the order is the file's)."""
        own = xmi_id(package, package=True)
        _, before = self.package_tree(ctx, {})
        if any(self.within(own, {xmi_id(k, package=True)}, before) for k in ctx.package_moves):
            raise Refused("a new diagram of a package moved in the same change set is not evidenced")
        diagrams = self.listed(ctx)
        packages = [self.package_of(ctx, t) for t in diagrams]
        moved = self.moved_tree(ctx, diagrams, packages)
        if moved is None:
            return False
        rank, movers = moved
        if own not in rank:
            raise Refused(f"package {own} is not a UML package of this export")
        stays = [t for t, p in zip(diagrams, packages) if t not in movers and rank[p] <= rank[own]]
        anchor = stays[-1] if stays else None
        new_order = [t for _, t in sorted(zip((rank[p] for p in packages), diagrams), key=lambda e: e[0])]
        if anchor in self.mover_groups(new_order, movers):
            # the moved diagrams and the new one would go to one place: their order there is not evidenced
            raise Refused("a new diagram placed where a moved package's diagrams go is not evidenced")
        if anchor is not None:
            ctx.add_child(ctx.index.diagram_list, text, what, after=anchor)
            return True
        first = next((t for t in diagrams if t not in movers), None)
        if first is None:
            raise Refused("every diagram of this export moves: the new one has no place among them (not evidenced)")
        ctx.insert_before(first, text.split("\n"), what)
        return True

    def plan(self, ctx: Context, key: Key, what: str) -> None:
        """An existing diagram's objects in R3 order with dense ``seqno``s, its new links after the others."""
        tag = diagram_tag(ctx, key)
        elements = ctx.child(tag, "elements")
        kids = ctx.kids(elements, "element") if elements is not None else []
        tags = [i for i in kids if "seqno" in ctx.doc.tags[i].attrs]
        links = [i for i in kids if "seqno" not in ctx.doc.tags[i].attrs]
        records = sorted(
            rows_of(ctx, _OBJECTS, "attr_diagram_id", Ref(_DIAGRAMS, key)),
            key=lambda r: r.rid if r.rid is not None else 0,
        )
        subjects = [ctx.get(i, "subject") for i in tags]
        if len(records) != len(tags) or any(
            not _names(r.values.get("attr_object_id"), subject) for r, subject in zip(records, subjects)
        ):
            raise Refused("its object elements in the file do not match its t_diagramobjects records")
        survivors = [(t, r, r.rid or 0) for t, r in zip(tags, records) if (_OBJECTS, r.key) not in ctx.deleted]
        order = self.order(ctx, survivors + self.new_entries(ctx, key))
        new_links = self.link_texts(ctx, key)
        if elements is None:
            texts = [self.object_text(ctx, r, place) for place, (_, r, _) in enumerate(order, 1)]
            if texts or new_links:
                ctx.add_child(tag, "\n".join([*texts, *new_links]), what, wrap="elements")
            return
        if [t for t, _, _ in order if t is not None] == [t for t, _, _ in survivors]:
            self.in_place(ctx, order, tags, links, what)
        else:
            # the objects that stay change order: all are cut and re-inserted where the first one was
            pieces = [
                ctx.cut(t, {(t, "seqno"): str(place)}, what) if t is not None else self.object_text(ctx, r, place)
                for place, (t, r, _) in enumerate(order, 1)
            ]
            ctx.insert_before(tags[0], pieces, what)
        for text in new_links:
            ctx.add_child(elements, text, what)
        if not order and not new_links and all(ctx.is_removed(i) for i in kids):
            ctx.remove(elements, f"<elements> left empty at offset {ctx.doc.tags[elements].start}")

    def in_place(self, ctx: Context, order: list, tags: list[int], links: list[int], what: str) -> None:
        """The objects that stay keep their place and get their new ``seqno``; a new one goes before the next one that
        stays, or after the last."""
        pending: list[str] = []
        last = None
        for place, (t, record, _) in enumerate(order, 1):
            if t is None:
                pending.append(self.object_text(ctx, record, place))
                continue
            if pending:
                ctx.insert_before(t, pending, what)
                pending = []
            if ctx.get(t, "seqno") != str(place):
                ctx.set_attr(t, "seqno", str(place), what)
            last = t
        if not pending:
            return
        if last is not None:
            end = element_span(ctx.doc, last)[1]
            pad = "\t" * ctx.doc.tags[last].depth
            ctx.edits.append(TextEdit(end, end, "".join(f"{pad}{p}\n" for p in pending), what))
        else:
            # no object stays: before the first link, or where the first object was
            ctx.insert_before((links or tags)[0], pending, what)

    @staticmethod
    def renumber(ctx: Context) -> list[str]:
        """F3: a diagram that lost an object with its subject (no row held it) numbers the rest densely from 1, in
        document order."""
        planned = {ctx.index.diagrams.get(xmi_id(k)) for k in ctx.diagram_changes}
        reasons = []
        for parent in sorted(ctx.diagram_lists):
            diagram = ctx.doc.tags[parent].parent
            if diagram in planned:
                name = ctx.get(diagram, "xmi:id") if diagram is not None else None
                reasons.append(f"diagram {name}: changed by its rows, it also loses an object no row holds")
                continue
            number = 0
            for i in ctx.kids(parent, "element"):
                if ctx.is_removed(i) or "seqno" not in ctx.doc.tags[i].attrs:
                    continue
                number += 1
                if ctx.get(i, "seqno") != str(number):
                    ctx.set_attr(
                        i, "seqno", str(number), f"diagram objects renumbered at offset {ctx.doc.tags[i].start}"
                    )
        return reasons


def _subject(ctx: Context, ref: Any) -> str:
    """The ``subject`` id of a diagram object's element or a link's connector."""
    if not isinstance(ref, Ref):
        raise Refused(f"{ref!r} names no element or connector")
    return xmi_id(ref.key)


def _diagram_of(ctx: Context, record: Record) -> Key:
    """The diagram a row inserted or deleted is on: one in this export or inserted with it, not deleted."""
    key = _diagram_key(record)
    if (_DIAGRAMS, key) not in ctx.inserted:
        diagram_tag(ctx, key)
    return key


class _DiagramObjects:
    """``t_diagramobjects``: an object placed, removed or restacked (its diagram is planned by ``_Diagrams``)."""

    def insert(self, ctx: Context, record: Record) -> None:
        values = record.values
        diagram = _diagram_of(ctx, record)
        if (_DIAGRAMS, diagram) in ctx.deleted:
            raise Refused(f"its diagram t_diagram {key_str(diagram)} is deleted in this change set")
        element = values.get("attr_object_id")
        if not isinstance(element, Ref) or element.table != "t_object":
            raise Refused(f"attr_object_id {element!r} is no t_object Ref")
        target = ctx.inserted.get(("t_object", element.key)) or ctx.records.get("t_object", element.key)
        if target is None or ("t_object", element.key) in ctx.deleted:
            raise Refused(f"its element t_object {key_str(element.key)} is not in this export")
        if target.values.get("attr_object_type") == "Package":
            raise Refused("a package on a diagram is not observed in EA")
        style = values.get("attr_objectstyle")
        if not duid(style):
            # EA invents one on export for an object without (R2): the re-read could not find the record
            raise Refused(f"attr_objectstyle {style!r} has no DUID=")
        if record.key != (Ref(_DIAGRAMS, diagram), duid(style)):
            raise Refused("its key is not its diagram and DUID")
        self.sequence(record)
        ctx.diagram_changes.setdefault(diagram, []).append(f"insert {_OBJECTS} {key_str(record.key)}")

    @staticmethod
    def sequence(record: Record) -> None:
        value = record.values.get("attr_sequence")
        if isinstance(value, bool) or not isinstance(value, int):
            raise Refused(f"attr_sequence {value!r} is not a whole number")

    def delete(self, ctx: Context, record: Record) -> None:
        diagram = _diagram_of(ctx, record)
        if (_DIAGRAMS, diagram) in ctx.deleted:
            return  # goes with its diagram
        element = record.values.get("attr_object_id")
        if element not in shown(ctx, diagram):
            # F4, D9: EA leaves out a link whose end is no longer shown, so such a link must go with the object
            links = [
                r
                for r in rows_of(ctx, _LINKS, "attr_diagramid", Ref(_DIAGRAMS, diagram))
                if (_LINKS, r.key) not in ctx.deleted and _ends_at(ctx, r, element)
            ]
            messages = [f"{_LINKS} {key_str(r.key)}" for r in links if _is_message(ctx, r)]
            if messages:
                # a lifeline: its messages' links go only with the messages, which are not edited
                raise Refused(
                    f"its element is an end of the sequence message links {', '.join(messages)}: editing a sequence "
                    "message is not observed in EA (R6)"
                )
            ends = [f"{_LINKS} {key_str(r.key)}" for r in links]
            if ends:
                raise Refused(
                    f"its element is an end of {', '.join(ends)}, which stays on the diagram: EA leaves a link out "
                    "when an end is not shown (F4)"
                )
        what = f"delete {record.table} {key_str(record.key)}"
        ctx.remove(_row_tag(ctx, record, diagram), what)
        ctx.diagram_changes.setdefault(diagram, []).append(what)

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """A restack (an update of Sequence)."""
        if "attr_sequence" not in update.changes or (record.table, record.key) in ctx.deleted:
            return
        new = update.changes["attr_sequence"][1]
        if isinstance(new, bool) or not isinstance(new, int):
            raise Refused(f"attr_sequence {new!r} is not a whole number")
        diagram = _diagram_key(record)
        if (_DIAGRAMS, diagram) in ctx.deleted:
            return
        ctx.handled.add((record.table, record.key, "attr_sequence"))
        ctx.diagram_changes.setdefault(diagram, []).append(f"restack {_OBJECTS} {key_str(record.key)}")


class _DiagramLinks:
    """``t_diagramlinks``: a link shown (after the others, D10) or taken off. Its values are the value path's."""

    def insert(self, ctx: Context, record: Record) -> None:
        values = record.values
        diagram = _diagram_of(ctx, record)
        if (_DIAGRAMS, diagram) in ctx.deleted:
            raise Refused(f"its diagram t_diagram {key_str(diagram)} is deleted in this change set")
        ref = values.get("attr_connectorid")
        if not isinstance(ref, Ref) or ref.table != "t_connector":
            raise Refused(f"attr_connectorid {ref!r} is no t_connector Ref")
        connector = ctx.inserted.get(("t_connector", ref.key)) or ctx.records.get("t_connector", ref.key)
        if connector is None or ("t_connector", ref.key) in ctx.deleted:
            raise Refused(f"its connector t_connector {key_str(ref.key)} is not in this export")
        check_ends(ctx, connector, diagram)
        if values.get("attr_geometry") is None:
            ctx.derived[(record.table, record.key, "attr_geometry")] = "SX=0;SY=0;EX=0;EY=0;"  # D3
        if values.get("attr_hidden") is None:
            ctx.derived[(record.table, record.key, "attr_hidden")] = 0
        ctx.diagram_changes.setdefault(diagram, []).append(f"insert {_LINKS} {key_str(record.key)}")

    def delete(self, ctx: Context, record: Record) -> None:
        diagram = _diagram_of(ctx, record)
        if (_DIAGRAMS, diagram) in ctx.deleted:
            return
        what = f"delete {record.table} {key_str(record.key)}"
        ctx.remove(_row_tag(ctx, record, diagram), what)
        ctx.diagram_changes.setdefault(diagram, []).append(what)

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """A link's values are the value path's."""


def _is_message(ctx: Context, link: Record) -> bool:
    """Whether diagram link ``link`` shows a sequence message."""
    ref = link.values.get("attr_connectorid")
    connector = ctx.records.get("t_connector", ref.key) if isinstance(ref, Ref) else None
    return connector is not None and connector.values.get("attr_connector_type") == "Sequence"


def _ends_at(ctx: Context, link: Record, element: Any) -> bool:
    """Whether diagram link ``link``'s connector, as this change set leaves it, has ``element`` as an end."""
    ref = link.values.get("attr_connectorid")
    if not isinstance(ref, Ref):
        return False
    connector = ctx.inserted.get(("t_connector", ref.key)) or ctx.records.get("t_connector", ref.key)
    if connector is None or ("t_connector", ref.key) in ctx.deleted:
        return False
    return element in (ctx.after(connector, "attr_start_object_id"), ctx.after(connector, "attr_end_object_id"))


def check_ends(ctx: Context, connector: Record, diagram: Key) -> None:
    """F4: EA's export leaves out a link whose end is not on its diagram, so a link shown must have both ends there
    (as this change set leaves the connector and the diagram)."""
    objects = shown(ctx, diagram)
    for column in ("attr_start_object_id", "attr_end_object_id"):
        end = ctx.after(connector, column)
        if end not in objects:
            name = key_str(end.key) if isinstance(end, Ref) else repr(end)
            raise Refused(f"its end t_object {name} is not on the diagram t_diagram {key_str(diagram)} (F4)")


def _row_tag(ctx: Context, record: Record, diagram: Key) -> int:
    """The ``elements/element`` of an object or link row: an object's subject and DUID, a link's subject."""
    tag = diagram_tag(ctx, diagram)
    elements = ctx.child(tag, "elements")
    kids = ctx.kids(elements, "element") if elements is not None else []
    if record.table == _OBJECTS:
        ref = record.values.get("attr_object_id")
        style = record.values.get("attr_objectstyle")
        found = [
            i
            for i in kids
            if "seqno" in ctx.doc.tags[i].attrs
            and _names(ref, ctx.get(i, "subject"))
            and duid(ctx.get(i, "style")) == duid(style)
        ]
    else:
        ref = record.values.get("attr_connectorid")
        found = [i for i in kids if "seqno" not in ctx.doc.tags[i].attrs and _names(ref, ctx.get(i, "subject"))]
    if len(found) != 1:
        raise Refused(f"{len(found)} elements of diagram t_diagram {key_str(diagram)} are this row")
    return found[0]


DIAGRAMS = _Diagrams()
DIAGRAM_OBJECTS = _DiagramObjects()
DIAGRAM_LINKS = _DiagramLinks()
