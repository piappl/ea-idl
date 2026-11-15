"""Elements and packages (F20-F22, F27-F29): their inserts, deletes and moves, planned for ``eacore.xmi.structure``.

- **Insert** (R7: a ``t_object`` Class, Enumeration, Requirement, Note or Package; a package with its ``t_package``
  row, which together build one EXT element, F27). The UML ``packagedElement`` goes last in its package and the EXT
  ``element`` right after its package's (R1); a Note's UML ``ownedComment`` goes after its package's last one, or
  first in it (D11, F20), and holds an ``annotatedElement`` per NoteLink. What other handlers build for it in the
  same change set (attributes, generalizations, navigable ends and ``links`` entries; for a package its elements,
  subpackages and associations) is held in its ``NewElement`` and built into its fragments here, once every change
  is seen; its tags and ``t_xref`` rows are taken from the change set (their APPs are the tag and stereotype
  handlers').
- **Delete** (also a lone Note's, S4, or a Part's with its owner, R7): the UML fragment and EXT element and the APPs
  on it. Its attributes, tags, ``t_xref`` rows, connectors, diagram objects (R5: ``structure_diagrams`` removes
  them), the diagrams it owns (R4, D12: an element's by ``attr_parentid``, a package's by ``attr_package_id``) and
  nested elements (a package's contents) must be deleted in the same change set, as eaedit's cascade does. A diagram
  object no row holds goes with it, and its diagram is renumbered densely from 1 in document order (F3).
- **Move** (a changed ``attr_package_id``; a package's with its ``t_package.attr_parent_id``): the UML fragment and
  EXT element are cut and re-inserted at their R1 place (R3), with ``model/@package`` and
  ``extendedProperties/@package_name`` changed (F22, F28); edits inside them go with them. A moved package's
  diagrams (and its subpackages') move to their new place in package-tree order (D13, ``structure_diagrams``); an
  element that owns diagrams is not moved (R4: not observed). An association whose
  target moves, and a dependency whose source moves, move with it to keep EA's placement (F23, F24). A nested
  element (a Part) moving with its owner keeps its UML place and has its EXT ``model/@package`` and
  ``package_name`` rewritten.
- A Part's ``attr_pdata1`` cleared (eaedit's reference-cleared) removes its ``propertyType`` and UML ``type`` (R6;
  EA keeps them, F21).
"""

from __future__ import annotations

from typing import Any

from eacore.changes import Update
from eacore.records import Key, Record, Ref, key_str
from eacore.xmi.edits import TextEdit, element_span
from eacore.xmi.fragments import ext_element, ext_tag, uml_class, uml_comment, uml_package
from eacore.xmi.index import xmi_id
from eacore.xmi.plan_context import Context, NewElement, Refused
from eacore.xmi.structure_diagrams import kept_rows, unheld_elements

#: the UML ``packagedElement`` type of each element kind EA was observed creating (R7, F20)
_UML_KINDS = {"Class": "uml:Class", "Enumeration": "uml:Enumeration", "Requirement": "uml:Class"}
#: the kind whose UML fragment is an ``ownedComment`` of its package (F20, D11)
_NOTE = "Note"
#: kinds whose delete is observed: their fragments go with them (R7)
_DELETABLE = frozenset({*_UML_KINDS, "Package", "Note", "Part"})
_STEREOTYPES = "Stereotypes"
#: R8 relaxation: ``t_object`` columns EA's XMI has no place for, with the one value a new row may hold there: the
#: value EA itself stored for its own new elements (probe4-after.qea: Fresh and InFresh (Class), FreshEnum
#: (Enumeration), fresh_pkg (Package); REQ-1 (Requirement), made by EA through its API for probe 3 -- a deviation
#: from deciding on probe 4's new rows only, as probe 4 created no Requirement) where its export
#: of them (nafv4-probe4-after.xmi) gives nothing back. The planner accepts them unwritten (``StructurePlan.unheld``)
#: and the re-read is not expected to give them; any other value is refused naming the column.
_UNHELD_OBJECT: dict[str | None, dict[str, Any]] = {
    None: {"attr_diagram_id": 0, "attr_effort": 0, "attr_classifier": 0},  # every kind
    "Class": {"attr_pdata4": "0"},
    "Enumeration": {"attr_isactive": 0},
    "Requirement": {"attr_abstract": "0", "attr_isroot": 0, "attr_isleaf": 0, "attr_isactive": 0},
    "Package": {"attr_abstract": "0", "attr_isroot": 0, "attr_isleaf": 0, "attr_isactive": 0},
    # EA's Note on fresh (probe5-after.qea; its export nafv4-probe5-after.xmi gives them nothing back)
    "Note": {"attr_abstract": "0", "attr_isroot": 0, "attr_isleaf": 0, "attr_isactive": 0},
}
#: the same for ``t_package`` (fresh_pkg: EA's zero date of a package made through its API, not exported)
_UNHELD_PACKAGE = {"attr_lastloaddate": "1899-12-30 00:00:00", "attr_lastsavedate": "1899-12-30 00:00:00"}
#: records an element holds inside its fragments, by the column naming it
_OWNED = (
    ("t_attribute", "attr_object_id"),
    ("t_objectproperties", "attr_object_id"),
    ("t_operation", "attr_object_id"),
    ("t_objectconstraint", "attr_object_id"),
    ("t_objectrequires", "attr_object_id"),
    ("t_object", "attr_parentid"),
)


def _kind(record: Record) -> str:
    return record.values.get("attr_object_type") or "element"


class _Elements:
    """The ``t_object`` and ``t_package`` handler (see the module docstring)."""

    # inserts

    def insert(self, ctx: Context, record: Record) -> None:
        if record.table == "t_package":
            self.insert_package_row(ctx, record)
            return
        key, values, kind = record.key, record.values, _kind(record)
        if kind not in _UML_KINDS and kind not in ("Package", _NOTE):
            raise Refused(f"a t_object of type {kind} is not observed in EA")
        if values.get("attr_ea_guid") != key:
            raise Refused(f"attr_ea_guid {values.get('attr_ea_guid')!r} is not its key")
        self.unheld(ctx, record, {**_UNHELD_OBJECT[None], **_UNHELD_OBJECT.get(kind, {})}, kind)
        if values.get("attr_parentid") not in (None, 0):
            raise Refused("a new element nested under another (attr_parentid) is not evidenced")
        if kind == "Requirement" and values.get("attr_pdata1") != values.get("attr_status"):
            raise Refused(
                f"a Requirement's attr_pdata1 is its status in the file (EA mirrors them): "
                f"{values.get('attr_pdata1')!r} would read back as {values.get('attr_status')!r}"
            )
        if kind == "Package":
            if values.get("attr_pdata1") != Ref("t_package", key):
                raise Refused(f"a package's attr_pdata1 {values.get('attr_pdata1')!r} is not its t_package Ref")
            if ("t_package", key) not in ctx.inserted:
                raise Refused("its t_package row must be inserted with it: they are one EXT element (F27)")
        ref = values.get("attr_package_id")
        if kind == _NOTE and ("t_package", ctx.package_key(ref, "its package")) in ctx.inserted:
            raise Refused("a Note in a package inserted in the same change set is not evidenced")
        if kind == _NOTE and values.get("attr_pdata4") not in (None, ""):
            raise Refused("a Note on a connector (attr_pdata4 idref…) is not observed in EA's export")
        ctx.package_uml(ref)
        ctx.package_ext(ref)
        ctx.new_element(key)
        # its Stereotype column must agree with its Stereotypes row, and that row gets its APP (``_Stereotypes``)
        ctx.touch_stereotypes(key, f"insert t_object {key_str(key)}")
        ctx.created.append(key)

    def insert_package_row(self, ctx: Context, record: Record) -> None:
        twin = ctx.inserted.get(("t_object", record.key))
        if twin is None or _kind(twin) != "Package":
            raise Refused("its t_object Package row must be inserted with it: they are one EXT element (F27)")
        if record.values.get("attr_parent_id") != twin.values.get("attr_package_id"):
            raise Refused("its attr_parent_id and its t_object row's attr_package_id must name one parent")
        self.unheld(ctx, record, _UNHELD_PACKAGE, "package")

    @staticmethod
    def unheld(ctx: Context, record: Record, columns: dict[str, Any], kind: str) -> None:
        for column, value in columns.items():
            got = record.values.get(column)
            if got is None:
                continue
            if got != value:
                raise Refused(
                    f"EA's XMI holds no {column} of a {kind}: only EA's own {value!r} can be written, not {got!r}"
                )
            ctx.unheld.add((record.table, record.key, column))

    # building the new fragments, once every change is seen

    def finish(self, ctx: Context) -> list[str]:
        reasons = []
        created = [ctx.new_elements[k] for k in ctx.created]
        elements = [n for n in created if not n.is_package]
        packages = sorted((n for n in created if n.is_package), key=lambda n: -self.depth(ctx, n.record.key))
        for new in [*elements, *packages]:
            try:
                self.build(ctx, new)
            except Refused as exc:
                reasons.append(f"cannot insert t_object {key_str(new.record.key)} into XMI: {exc}")
        return reasons

    @staticmethod
    def depth(ctx: Context, key: Key) -> int:
        """How many new packages a new package is in."""
        depth = 0
        parent = ctx.inserted["t_package", key].values.get("attr_parent_id")
        while isinstance(parent, Ref) and ("t_package", parent.key) in ctx.inserted:
            depth += 1
            parent = ctx.inserted["t_package", parent.key].values.get("attr_parent_id")
        return depth

    def build(self, ctx: Context, new: NewElement) -> None:
        record, key = new.record, new.record.key
        what = f"insert t_object {key_str(key)}"
        me = Ref("t_object", key)
        tags = [i.record.values for i in ctx.changes.inserts if i.record.table == "t_objectproperties"]
        tags = [t for t in tags if t.get("attr_object_id") == me]
        xrefs = [i.record.values for i in ctx.changes.inserts if i.record.table == "t_xref"]
        xrefs = [x for x in xrefs if x.get("attr_client") == key]
        xrefs.sort(key=lambda x: x.get("attr_name") != _STEREOTYPES)  # a Stereotypes row first (F13)
        ref = record.values.get("attr_package_id")
        package = ctx.inserted["t_package", key].values if new.is_package else None
        try:
            ext = ext_element(
                record.values,
                package,
                localid=new.localid,
                package_name=ctx.package_name(ref),
                tags=[ext_tag("t_objectproperties", t, encoding=ctx.encoding) for t in tags],
                xrefs=xrefs,
                attributes=new.attributes,
                links=new.links,
                encoding=ctx.encoding,
            )
            if _kind(record) == _NOTE:
                uml = uml_comment(record.values, children=new.uml, encoding=ctx.encoding)
            elif package is None:
                uml = uml_class(record.values, _UML_KINDS[_kind(record)], children=new.uml, encoding=ctx.encoding)
            else:
                uml = uml_package(package, children=new.uml, encoding=ctx.encoding)
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        if package is not None:
            ext = "\n".join([ext, *new.contents, *new.subpackages])
        if _kind(record) == _NOTE:
            self.place_comment(ctx, ctx.package_uml(ref), uml, what)
        else:
            ctx.add_uml(ctx.package_uml(ref), uml, what)
        self.place_ext(ctx, ref, ext, what, package=package is not None)

    @staticmethod
    def place_comment(ctx: Context, package: Any, text: str, what: str) -> None:
        """A Note's ``ownedComment`` after its package's last one, or first in its package (D11: EA writes a
        package's comments before its other children)."""
        if not isinstance(package, int):
            raise Refused("a Note in a package inserted in the same change set is not evidenced")
        comments = ctx.kids(package, "ownedComment")
        if comments:
            ctx.add_child(package, text, what, after=comments[-1])
            return
        kids = ctx.kids(package)
        if not kids:
            ctx.add_child(package, text, what)
            return
        start = element_span(ctx.doc, kids[0])[0]
        pad = "\t" * ctx.doc.tags[kids[0]].depth
        ctx.edits.append(TextEdit(start, start, "".join(f"{pad}{line}\n" for line in text.split("\n")), what))

    @staticmethod
    def place_ext(ctx: Context, ref: Any, text: str, what: str, *, package: bool = False) -> None:
        """EXT elements right after their package's (R1), or into a new package's group (F2: a package, its
        elements, its subpackages)."""
        target = ctx.package_ext(ref)
        if isinstance(target, NewElement):
            (target.subpackages if package else target.contents).append(text)
        else:
            ctx.add_child(ctx.index.elements, text, what, after=target)

    # deletes

    def delete(self, ctx: Context, record: Record) -> None:
        key = record.key
        what = f"delete {record.table} {key_str(key)}"
        if record.table == "t_package":
            twin = ctx.records.get("t_object", key)
            if twin is None:
                raise Refused("the export's root package cannot be deleted")
            if ("t_object", key) not in ctx.deleted:
                raise Refused("its t_object Package row must be deleted with it: they are one EXT element")
            me = Ref("t_package", key)
            # its contents as this change set leaves them: an element moved out is no longer in it
            kept = [
                f"t_object {key_str(r.key)}"
                for r in ctx.records.records("t_object")
                if ctx.after(r, "attr_package_id") == me and ("t_object", r.key) not in ctx.deleted
            ]
            kept += [
                f"t_package {key_str(r.key)}"
                for r in ctx.records.records("t_package")
                if ctx.after(r, "attr_parent_id") == me and ("t_package", r.key) not in ctx.deleted
            ]
            # R4, D12: its diagrams (its elements' too, which are in it) go with it
            kept += [
                f"t_diagram {key_str(r.key)}"
                for r in ctx.records.records("t_diagram")
                if ctx.after(r, "attr_package_id") == me and ("t_diagram", r.key) not in ctx.deleted
            ]
            if kept:
                raise Refused(f"its contents {', '.join(kept)} must be deleted with it")
            return
        kind = _kind(record)
        if kind not in _DELETABLE:
            raise Refused(f"deleting a t_object of type {kind} is not observed in EA")
        self.check_with_owner(ctx, record)
        package = kind == "Package"
        if package and ("t_package", key) not in ctx.deleted:
            raise Refused("its t_package row must be deleted with it: they are one EXT element")
        kept = self.kept(ctx, record)
        if kept:
            raise Refused(
                f"its {', '.join(kept)} must be deleted with it (EA writes its rows inside it or links them, and "
                "the element owns its diagrams: they go with it)"
            )
        own = xmi_id(key, package=package)
        uml, ext = ctx.index.uml.get(own), ctx.index.ext_elements.get(own)
        if uml is None or ext is None:
            raise Refused("it has no UML fragment and EXT element in this export")
        ctx.remove(uml, what)
        ctx.remove(ext, what)
        ctx.remove_apps(own, what)
        # R5: its diagram objects are its rows' deletes (``kept``); only one no row holds goes with it
        for subject in dict.fromkeys((own, xmi_id(key))):
            for i in unheld_elements(ctx, subject):
                ctx.remove(i, what)
                parent = ctx.doc.tags[i].parent
                if parent is not None:
                    ctx.diagram_lists.add(parent)

    @staticmethod
    def check_with_owner(ctx: Context, record: Record) -> None:
        """R7: a Part is deleted only with its owning element; EA was not seen removing one alone (a Part's
        ``ownedAttribute`` from a kept class). A lone Note goes (S4)."""
        if _kind(record) == "Part":
            owner = record.values.get("attr_parentid")
            if not isinstance(owner, Ref) or ("t_object", owner.key) not in ctx.deleted:
                raise Refused(
                    f"deleting a Part without its owner t_object {key_str(owner.key) if isinstance(owner, Ref) else owner}"
                    " is not observed in EA"
                )

    @staticmethod
    def kept(ctx: Context, record: Record) -> list[str]:
        """The records held by or linked to the element that the change set keeps, as it leaves them (a connector
        reconnected away from it is not linked to it any more)."""
        me = Ref("t_object", record.key)
        found = []
        for table, column in _OWNED:
            found += [
                f"{table} {key_str(r.key)}"
                for r in ctx.records.records(table)
                if ctx.after(r, column) == me and (table, r.key) not in ctx.deleted
            ]
        found += [
            f"t_xref {key_str(r.key)}"
            for r in ctx.records.records("t_xref")
            if ctx.after(r, "attr_client") == record.key and ("t_xref", r.key) not in ctx.deleted
        ]
        found += kept_rows(ctx, "t_diagramobjects", "attr_object_id", me)
        # R4, D12: the diagrams it owns go with it
        found += [
            f"t_diagram {key_str(r.key)}"
            for r in ctx.records.records("t_diagram")
            if ctx.after(r, "attr_parentid") == me and ("t_diagram", r.key) not in ctx.deleted
        ]
        found += [
            f"t_connector {key_str(r.key)}"
            for r in ctx.records.records("t_connector")
            if me in (ctx.after(r, "attr_start_object_id"), ctx.after(r, "attr_end_object_id"))
            and ("t_connector", r.key) not in ctx.deleted
        ]
        return found

    # updates: moves and a Part's cleared type

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        key = record.key
        if record.table == "t_package":
            if "attr_parent_id" not in update.changes or ("t_package", key) in ctx.deleted:
                return
            twin = ctx.changes_of("t_object", key).get("attr_package_id")
            if twin is None or twin[1] != update.changes["attr_parent_id"][1]:
                raise Refused(
                    "attr_parent_id and its t_object row's attr_package_id are one place in the file: they move "
                    "together"
                )
            ctx.handled.add(("t_package", key, "attr_parent_id"))  # the t_object row's move writes it
            return
        if ("t_object", key) in ctx.deleted:
            return
        if "attr_pdata1" in update.changes:
            self.clear_part(ctx, record, update.changes["attr_pdata1"])
        if "attr_package_id" in update.changes and key not in ctx.moved:
            ctx.moved.add(key)
            self.move(ctx, record)

    def clear_part(self, ctx: Context, record: Record, change: tuple[Any, Any]) -> None:
        """R6: eaedit clears a Part's type (PDATA1) when it deletes the type: its ``propertyType`` and UML ``type``
        go."""
        kind, (old, new) = _kind(record), change
        what = f"update t_object {key_str(record.key)} attr_pdata1"
        if kind != "Part" or new not in (None, "") or not old:
            raise Refused(f"attr_pdata1 of a {kind}: only clearing a Part's type is evidenced (R6)")
        own = xmi_id(record.key)
        ext, uml = ctx.index.ext_elements.get(own), ctx.index.uml.get(own)
        extended = ctx.child(ext, "extendedProperties") if ext is not None else None
        if extended is None or uml is None:
            raise Refused("it has no EXT extendedProperties and UML fragment in this export")
        if ctx.get(extended, "propertyType") != old:
            raise Refused(
                f"the file has propertyType {ctx.get(extended, 'propertyType')!r}, the change expects {old!r}"
            )
        types = [i for i in ctx.kids(uml, "type") if ctx.get(i, "xmi:idref") == xmi_id(old)]
        if len(types) != 1:
            raise Refused(f"{len(types)} UML <type> of {old} in it, expected 1")
        ctx.set_attr(extended, "propertyType", None, what)
        ctx.remove(types[0], what)
        ctx.handled.add(("t_object", record.key, "attr_pdata1"))

    def move(self, ctx: Context, record: Record) -> None:
        key, kind = record.key, _kind(record)
        what = f"move t_object {key_str(key)}"
        changes = ctx.changes_of("t_object", key)
        ref = changes["attr_package_id"][1]
        package = kind == "Package"
        own = xmi_id(key, package=package)
        ext = ctx.index.ext_elements.get(own)
        model = ctx.child(ext, "model") if ext is not None else None
        extended = ctx.child(ext, "extendedProperties") if ext is not None else None
        if model is None or extended is None:
            raise Refused("it has no EXT element with a model and extendedProperties in this export")
        values = {(model, "package"): xmi_id(ctx.package_key(ref, "its new package"), package=True)}
        name = ctx.package_name(ref, "its new package")
        if not name:
            # EA writes package_name for every element; no export shows an empty one
            raise Refused("its new package has no name to write as its package_name (an empty one is not evidenced)")
        values[extended, "package_name"] = name
        ctx.handled.add(("t_object", key, "attr_package_id"))
        if package:
            parent = ctx.changes_of("t_package", key).get("attr_parent_id")
            if parent is None or parent[1] != ref:
                raise Refused("its t_package row's attr_parent_id must move with it: they are one place in the file")
            self.check_cycle(ctx, ref, own)
            ctx.package_moves[key] = ref
        elif isinstance(record.values.get("attr_parentid"), Ref):
            self.move_nested(ctx, record, ref, values, what)
            return
        elif kind not in _UML_KINDS:
            raise Refused(f"moving a {kind} is not evidenced")
        if not package and ctx.index.diagrams_of.get(own):
            raise Refused("it owns diagrams: moving an element that owns diagrams is not observed in EA (R4)")
        uml = ctx.index.uml.get(own)
        if uml is None or ctx.doc.tags[uml].name != "packagedElement":
            raise Refused("it has no UML packagedElement in this export")
        place = ctx.package_uml(ref, "its new package")
        ctx.move(uml, place, {}, what)
        self.place_ext(ctx, ref, ctx.cut(ext, values, what), what, package=package)
        if not package:
            self.move_connectors(ctx, record, place, what)

    @staticmethod
    def check_cycle(ctx: Context, ref: Any, own: str) -> None:
        key = ctx.package_key(ref, "its new parent")
        node = ctx.index.uml.get(xmi_id(key, package=True))
        moved = ctx.index.uml.get(own)
        while node is not None:
            if node == moved:
                raise Refused("its new parent is inside it")
            node = ctx.doc.tags[node].parent

    @staticmethod
    def move_nested(ctx: Context, record: Record, ref: Any, values: dict[tuple[int, str], str], what: str) -> None:
        """A nested element (a Part) moving with its owner: its UML fragment is inside its owner's and moves with
        it; its EXT element gets the new package in place."""
        owner = record.values["attr_parentid"]
        if "attr_parentid" in ctx.changes_of("t_object", record.key):
            raise Refused("moving a nested element away from its owner is not evidenced")
        moved = ctx.changes_of("t_object", owner.key).get("attr_package_id")
        own, holder = xmi_id(record.key), ctx.index.uml.get(xmi_id(owner.key))
        node = ctx.index.uml.get(own)
        while node is not None and node != holder:
            node = ctx.doc.tags[node].parent
        if moved is None or moved[1] != ref or holder is None or node is None:
            raise Refused("a nested element moves only with its owner, inside whose UML element it is")
        for (index, name), value in values.items():
            ctx.own_attr(index, name, value, what)

    @staticmethod
    def move_connectors(ctx: Context, record: Record, place: Any, what: str) -> None:
        """An association sits in its target's package and a dependency in its source's (F23, F24): they move with
        that end (R3). A connector reconnected or deleted in the same change set is left to the connector handler (a
        reconnect places its fragment by that end, moved or not)."""
        me = Ref("t_object", record.key)
        for connector in ctx.records.records("t_connector"):
            values, key = connector.values, connector.key
            if ("t_connector", key) in ctx.deleted or key in ctx.reconnected:
                continue
            changes = ctx.changes_of("t_connector", key)
            if "attr_start_object_id" in changes or "attr_end_object_id" in changes:
                continue
            kind = values.get("attr_connector_type")
            end = {"Association": "attr_end_object_id", "Dependency": "attr_start_object_id"}.get(kind)
            if end is None or values.get(end) != me:
                continue
            uml = ctx.index.uml.get(xmi_id(key))
            if uml is None or ctx.doc.tags[uml].name != "packagedElement":
                raise Refused(f"its {kind} t_connector {key_str(key)} has no UML packagedElement to move with it")
            if ctx.doc.tags[uml].parent != place:
                ctx.move(uml, place, {}, what)


ELEMENTS = _Elements()
