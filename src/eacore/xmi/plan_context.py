"""The structural planner's state: one document, its index and change set, and the text edits planned so far.

``Context`` is shared by the handlers of ``eacore.xmi.structure`` and ``eacore.xmi.structure_elements``. Besides
reading the document and planning edits it keeps the copies that are no records consistent (profile applications
and the thecustomprofile PROFILE pairs), batches the inserts into one parent, and holds what other handlers build into
the fragments of an element or package inserted in the same change set (``NewElement``): those fragments do not
exist in the file yet, so a new class's attributes, a new end's ``links`` entries or a new package's contents are
built inside them.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

from eacore.changes import ChangeSet, Update
from eacore.records import Key, Record, RecordSet, Ref, key_str
from eacore.xmi.codec import decode_attr, encode_attr
from eacore.xmi.document import XmiDocument
from eacore.xmi.edits import TextEdit, XmiPatchError, element_span, insert_child, remove_element
from eacore.xmi.fragments import app, profile_stereotype
from eacore.xmi.index import XmiIndex, xmi_id

Field = tuple[str, Key, str]

CUSTOM = "thecustomprofile"


@dataclass
class StructurePlan:
    edits: list[TextEdit] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)
    #: update columns the planner wrote itself: the value path skips them
    handled: set[Field] = field(default_factory=set)
    #: columns of inserted records the export cannot hold, with a value the planner accepted unwritten (EA's
    #: default): the re-read is not expected to give them back
    unheld: set[Field] = field(default_factory=set)
    #: moved elements: the placeholder their copy was inserted as -> (start, end, depth) of the element's lines in
    #: the original text (``edits.resolve_moves`` builds the copy once every edit inside it is known)
    moves: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    #: columns whose value in the export EA derives, with the value the re-read must give: of inserted records (a
    #: new association's target role label, read back as attr_top_end_label) and of existing records a change
    #: rewrites (a restack's dense ``seqno``, read back as attr_sequence)
    derived: dict[Field, Any] = field(default_factory=dict)
    #: attribute slots (tag index, attribute) the planner writes as this change set leaves them (a moved element's
    #: ``model/@package`` and ``package_name``): the value path writes no copy there (a renamed package's name)
    owned: set[tuple[int, str]] = field(default_factory=set)


class Refused(Exception):
    """A record's change cannot be written: the message is the reason."""


class Updater(Protocol):
    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """Plan the update if EA writes it structurally (adding its columns to ``ctx.handled``); otherwise do
        nothing and leave it to the value path."""


class Handler(Updater, Protocol):
    def insert(self, ctx: Context, record: Record) -> None: ...
    def delete(self, ctx: Context, record: Record) -> None: ...


@dataclass
class NewElement:
    """A ``t_object`` (an element, or a package's own row) inserted in this change set, and what the other handlers
    build into its fragments: they are built whole once every change is seen (``structure_elements``)."""

    record: Record
    #: its ``ea_localid``: an element's Object_ID, a package's Package_ID (R2)
    localid: int
    #: UML children: attributes, generalizations, navigable association ends; for a package its elements',
    #: subpackages' and associations' ``packagedElement``s
    uml: list[str] = field(default_factory=list)
    #: EXT ``attributes/attribute`` and ``links`` entries
    attributes: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    #: a new package's: the EXT elements of its elements, then of its subpackages (F2: a package, its elements, its
    #: subpackages)
    contents: list[str] = field(default_factory=list)
    subpackages: list[str] = field(default_factory=list)

    @property
    def is_package(self) -> bool:
        return self.record.values.get("attr_object_type") == "Package"


#: a place for a UML fragment: an existing element (tag index) or one inserted in this change set
Place = int | NewElement


class Context:
    """The document, its index and the change set, and the edits planned so far."""

    def __init__(
        self, doc: XmiDocument, index: XmiIndex, records: RecordSet, changes: ChangeSet, encoding: str
    ) -> None:
        self.doc = doc
        self.index = index
        self.records = records
        self.changes = changes
        self.encoding = encoding
        self.edits: list[TextEdit] = []
        self.handled: set[Field] = set()
        #: the records this change set inserts, by (table, key)
        self.inserted = {(i.record.table, i.record.key): i.record for i in changes.inserts}
        self.deleted = {(d.table, d.key) for d in changes.deletes}
        self._changes_by: dict[tuple[str, Key], dict[str, tuple[Any, Any]]] = {}
        for update in changes.updates:
            self._changes_by.setdefault((update.table, update.key), {}).update(update.changes)
        self._children: dict[int, list[int]] = {}
        for tag in doc.tags:
            if tag.parent is not None:
                self._children.setdefault(tag.parent, []).append(tag.index)
        #: fragments to insert, by (parent tag index, sibling to insert after, element to wrap them in), in
        #: planning order
        self._inserts: dict[tuple[int, int | None, str | None], list[tuple[str, str]]] = {}
        self._removed: set[int] = set()
        #: APPs of thecustomprofile added and removed, by (NAME, metaclass), and the PROFILE stereotype's kind
        self._apps_added: Counter[tuple[str, str]] = Counter()
        self._apps_removed: Counter[tuple[str, str]] = Counter()
        self._profile_tag: dict[tuple[str, str], bool] = {}
        #: owners (by GUID) whose stereotypes or t_xref rows change, with the changes that touch them
        self.stereotype_owners: dict[str, list[str]] = {}
        #: the APP prefix the file writes each qualified profile's stereotypes under (``_Stereotypes.prefixes``)
        self.stereotype_prefixes: dict[str, str | None] | None = None
        #: the last ``EAID_LI`` literal number and ``ea_localid`` (by kind) used, the file's or ours (R2)
        self._literal = index.max_literal
        self._localids = dict(index.max_localid)
        #: primitive type names this plan adds an ``EAJava_<name>`` for (F17)
        self.new_primitives: set[str] = set()
        #: EXT ``attributes`` lists an attribute is removed from (``_Attributes.finish``)
        self.attribute_lists: set[int] = set()
        #: EXT ``links`` lists an entry is removed from (``_Connectors.finish``)
        self.link_lists: set[int] = set()
        #: connectors whose reconnect is planned (``_Connectors.update``, once per connector)
        self.reconnected: set[Key] = set()
        #: columns of inserted records the export cannot hold (``StructurePlan.unheld``)
        self.unheld: set[Field] = set()
        #: columns the export holds as EA derives them (``StructurePlan.derived``)
        self.derived: dict[Field, Any] = {}
        #: elements and packages inserted in this change set, by key (``new_element``)
        self.new_elements: dict[Key, NewElement] = {}
        #: the t_object keys whose insert was planned, in change set order (``structure_elements``)
        self.created: list[Key] = []
        #: t_object keys whose move is planned (``structure_elements``, once per record)
        self.moved: set[Key] = set()
        #: packages moved, by key, with their new parent's t_package Ref: their diagrams move with them (D13,
        #: ``structure_diagrams``)
        self.package_moves: dict[Key, Any] = {}
        #: diagram ``elements`` lists an object is removed from with its subject, no row holding it (R5): their
        #: ``seqno`` are renumbered in document order (F3)
        self.diagram_lists: set[int] = set()
        #: diagrams (t_diagram keys) whose objects or links are inserted, deleted or restacked, or which are
        #: inserted, with what changes them: each is planned once (``structure_diagrams``)
        self.diagram_changes: dict[Key, list[str]] = {}
        #: diagrams inserted in this change set, with their new Diagram_ID (``localID``, R2)
        self.new_diagrams: dict[Key, int] = {}
        #: the last diagram object Instance_ID used, the records' or ours (R2)
        self._instance = max((r.rid or 0 for r in records.records("t_diagramobjects")), default=0)
        #: moved elements' placeholders (``StructurePlan.moves``)
        self.moves: dict[str, tuple[int, int, int]] = {}
        #: slots written as the change set leaves them (``StructurePlan.owned``, ``own_attr``)
        self.owned: set[tuple[int, str]] = set()

    # reading the document

    def get(self, index: int, name: str) -> str | None:
        span = self.doc.tags[index].attrs.get(name)
        return None if span is None else decode_attr(self.doc.text[span.start : span.end])

    def kids(self, index: int, name: str | None = None) -> list[int]:
        return [i for i in self._children.get(index, []) if name is None or self.doc.tags[i].name == name]

    def child(self, index: int, name: str) -> int | None:
        found = self.kids(index, name)
        return found[0] if len(found) == 1 else None

    def apps(self, owner_id: str, prefix: str | None = None, name: str | None = None) -> list[int]:
        """The APPs on ``owner_id`` (optionally of ``prefix`` and NAME ``name``) not removed by this plan."""
        found = []
        for i in self.index.apps.get(owner_id, []):
            got_prefix, _, got_name = self.doc.tags[i].name.partition(":")
            if i in self._removed or (prefix is not None and got_prefix != prefix):
                continue
            if name is None or got_name == name:
                found.append(i)
        return found

    def profile_name(self, app_index: int) -> str:
        """The PROFILE stereotype an APP applies: its ``__EAStereoName`` (``IDL::idlTypedef`` for
        ``thecustomprofile:IDL__idlTypedef``), else its own name."""
        name = self.get(app_index, "__EAStereoName")
        return name if name else self.doc.tags[app_index].name.partition(":")[2]

    def changes_of(self, table: str, key: Key) -> dict[str, tuple[Any, Any]]:
        """Every column change of one record in the change set, however many updates carry them."""
        return dict(self._changes_by.get((table, key), {}))

    def after(self, record: Record, column: str) -> Any:
        """A record's column as this change set leaves it."""
        change = self._changes_by.get((record.table, record.key), {}).get(column)
        return change[1] if change else record.values.get(column)

    def meta(self, app_index: int) -> str:
        bases = [n for n in self.doc.tags[app_index].attrs if n.startswith("base_")]
        if len(bases) != 1:
            raise Refused(f"<{self.doc.tags[app_index].name}> has {len(bases)} base_ attributes")
        return bases[0][len("base_") :]

    # elements and packages, existing or new

    def new_element(self, key: Key) -> NewElement | None:
        """The element or package ``key`` if this change set inserts it (its ``t_object`` row), else None. Its
        ``ea_localid`` is taken on first use (R2)."""
        record = self.inserted.get(("t_object", key))
        if record is None:
            return None
        if key not in self.new_elements:
            kind = "package" if record.values.get("attr_object_type") == "Package" else "element"
            self.new_elements[key] = NewElement(record, self.next_localid(kind))
        return self.new_elements[key]

    def element_package(self, record: Record) -> Any:
        """The package Ref of an element as this change set leaves it."""
        return self.after(record, "attr_package_id")

    def package_key(self, ref: Any, what: str) -> Key:
        if not isinstance(ref, Ref) or ref.table != "t_package":
            raise Refused(f"{what} {ref!r} is no t_package Ref")
        return ref.key

    def package_uml(self, ref: Any, what: str = "its package") -> Place:
        """Where a UML ``packagedElement`` goes in package ``ref``: its UML package, or the new package."""
        key = self.package_key(ref, what)
        if ("t_package", key) in self.inserted:
            new = self.new_element(key)
            if new is None or not new.is_package:
                raise Refused(f"{what} t_package {key_str(key)} is inserted without its t_object Package row")
            return new
        uml = self.index.uml.get(xmi_id(key, package=True))
        if uml is None or self.doc.tags[uml].name != "packagedElement":
            raise Refused(f"{what} t_package {key_str(key)} has no UML packagedElement in this export")
        return uml

    def package_ext(self, ref: Any, what: str = "its package") -> Place:
        """The EXT element of package ``ref`` (the new one's builder, for a package inserted in this change set)."""
        key = self.package_key(ref, what)
        if ("t_package", key) in self.inserted:
            return self.package_uml(ref, what)
        ext = self.index.ext_elements.get(xmi_id(key, package=True))
        if ext is None or self.index.elements < 0:
            raise Refused(f"{what} t_package {key_str(key)} has no EXT element in this export")
        return ext

    def package_name(self, ref: Any, what: str = "its package") -> str | None:
        """Package ``ref``'s name as this change set leaves it (an element's ``package_name``)."""
        key = self.package_key(ref, what)
        record = self.inserted.get(("t_package", key)) or self.records.get("t_package", key)
        if record is None:
            raise Refused(f"{what} t_package {key_str(key)} is not in this export")
        change = self.changes_of("t_package", key).get("attr_name")
        return change[1] if change else record.values.get("attr_name")

    # planning

    def add_child(
        self, parent: int, fragment: str, what: str, *, after: int | None = None, wrap: str | None = None
    ) -> None:
        """Insert ``fragment`` as the last child of ``parent`` (or right after its child ``after``); fragments
        given with ``wrap`` go together into one new ``<wrap>`` element there."""
        self._inserts.setdefault((parent, after, wrap), []).append((fragment, what))

    def insert_before(self, anchor: int, lines: list[str], what: str) -> None:
        """Insert ``lines`` right before element ``anchor``, each at its indentation."""
        start = element_span(self.doc, anchor)[0]
        pad = "\t" * self.doc.tags[anchor].depth
        self.edits.append(TextEdit(start, start, "".join(f"{pad}{line}\n" for line in lines), what))

    def add_uml(self, place: Place, fragment: str, what: str) -> None:
        """A UML fragment as the last child of an existing element, or into a new element's fragment."""
        if isinstance(place, NewElement):
            place.uml.append(fragment)
        else:
            self.add_child(place, fragment, what)

    def inserts_into(self, parent: int) -> bool:
        return any(key[0] == parent for key in self._inserts)

    def is_removed(self, index: int) -> bool:
        return index in self._removed

    def next_literals(self, count: int) -> list[int]:
        """``count`` new ``EAID_LI`` numbers, after the file's largest (R2)."""
        numbers = list(range(self._literal + 1, self._literal + 1 + count))
        self._literal += count
        return numbers

    def next_localid(self, kind: str) -> int:
        """A new ``ea_localid`` of ``kind`` (``attribute``, ``element`` …), after the file's largest (R2)."""
        self._localids[kind] = self._localids.get(kind, 0) + 1
        return self._localids[kind]

    def next_instance(self) -> int:
        """A new diagram object's Instance_ID, after the records' largest (R2): it breaks Sequence ties (R3)."""
        self._instance += 1
        return self._instance

    def instance_of(self, record: Record) -> int:
        """A new diagram object's Instance_ID: its row id where the change set gives one (the order the objects were
        made), else ``next_instance`` (R2); it breaks Sequence ties (R3)."""
        if record.rid is None:
            return self.next_instance()
        self._instance = max(self._instance, record.rid)
        return record.rid

    def remove(self, index: int, what: str) -> None:
        if index in self._removed:
            return
        self._removed.add(index)
        self.edits.append(remove_element(self.doc, index, what))

    def set_attr(self, index: int, name: str, value: str | None, what: str, *, after: tuple[str, ...] = ()) -> None:
        """Set attribute ``name`` of an element to ``value`` in place, or take it out (``value`` empty). A new one
        goes right after the last of ``after`` (the attributes EA writes before it) that is present, else first."""
        tag, text = self.doc.tags[index], self.doc.text
        span = tag.attrs.get(name)
        if span is None:
            if value:
                present = [tag.attrs[a].end + 1 for a in after if a in tag.attrs]
                at = max(present) if present else tag.start + 1 + len(tag.name)
                self.edits.append(TextEdit(at, at, f' {name}="{encode_attr(value, self.encoding)}"', what))
            return
        if value:
            escaped = encode_attr(value, self.encoding)
            if text[span.start - 1] == "'":
                escaped = escaped.replace("'", "&apos;")
            self.edits.append(TextEdit(span.start, span.end, escaped, what))
            return
        head = re.search(rf"\s+{re.escape(name)}\s*=\s*[\"']\Z", text[tag.start : span.start])
        if head is None:
            raise Refused(f"<{tag.name} {name}> cannot be taken out")
        self.edits.append(TextEdit(tag.start + head.start(), span.end + 1, "", what))

    def own_attr(self, index: int, name: str, value: str, what: str) -> None:
        """Set an attribute to the value this change set leaves it at, which the value path then leaves alone
        (``StructurePlan.owned``): a moved element's ``package_name`` is its new package's name, renamed or not."""
        if name not in self.doc.tags[index].attrs:
            raise Refused(f"<{self.doc.tags[index].name}> has no {name} to change")
        self.owned.add((index, name))
        self.set_attr(index, name, value, what)

    def cut(self, index: int, values: dict[tuple[int, str], str], what: str) -> str:
        """Take the element out to re-insert it elsewhere (R3), with the attribute values ``values`` ((element in it,
        attribute) -> value) changed; return the placeholder to insert it as. Its copy is built once every edit is
        known, so the value patches and edits planned inside it go with it (``edits.resolve_moves``)."""
        for (inner, name), value in values.items():
            self.own_attr(inner, name, value, what)
        try:
            start, end = element_span(self.doc, index)
        except XmiPatchError as exc:
            raise Refused(str(exc)) from exc
        token = f"\x00move{len(self.moves)}\x00"
        self.moves[token] = (start, end, self.doc.tags[index].depth)
        self.remove(index, what)
        return token

    def move(self, index: int, place: Place, values: dict[tuple[int, str], str], what: str) -> None:
        """Cut the element and insert it as the last child of ``place`` (R3), its lines re-indented, with the
        attribute values ``values`` ((element in it, attribute) -> value) changed in the moved text."""
        self.add_uml(place, self.cut(index, values, what), what)

    def replace(self, index: int, fragment: str, what: str) -> None:
        """Replace a one-line, self-closing element with ``fragment`` (one line)."""
        tag = self.doc.tags[index]
        if not tag.self_closing or "\n" in fragment:
            raise Refused(f"<{tag.name}> is not one self-closing element to rewrite")
        self.edits.append(TextEdit(tag.start, tag.close_end, fragment, what))

    def touch_stereotypes(self, guid: Any, what: str) -> None:
        """The owner ``guid``'s stereotypes are planned once every change is seen (``_Stereotypes.finish``)."""
        if not isinstance(guid, str) or not guid:
            raise Refused(f"attr_client {guid!r} names no owner")
        self.stereotype_owners.setdefault(guid, []).append(what)

    def add_app(
        self,
        name: str,
        meta: str,
        owner_id: str,
        attrs: dict[str, str],
        *,
        tag: bool,
        what: str,
        stereotype: str | None = None,
    ) -> None:
        """A thecustomprofile APP ``<thecustomprofile:name …/>``, with the PROFILE stereotype it applies
        (``stereotype``, by default ``name``) if none is in use for that stereotype and ``meta``."""
        self.add_child(self.index.uml_model, app(CUSTOM, name, meta, owner_id, attrs, encoding=self.encoding), what)
        key = (stereotype or name, meta)
        self._apps_added[key] += 1
        self._profile_tag.setdefault(key, tag)

    def remove_app(self, index: int, what: str) -> None:
        if index in self._removed:
            return  # already removed (and counted), e.g. with its owner and again for its tag
        prefix = self.doc.tags[index].name.partition(":")[0]
        meta = self.meta(index)
        self.remove(index, what)
        if prefix == CUSTOM:
            self._apps_removed[self.profile_name(index), meta] += 1

    def remove_apps(self, owner_id: str, what: str) -> None:
        """Every APP on a removed owner (thecustomprofile's counted for PROFILE upkeep)."""
        for i in self.apps(owner_id):
            if self.doc.tags[i].name.startswith(CUSTOM + ":"):
                self.remove_app(i, what)
            else:
                self.remove(i, what)

    def finish(self) -> list[str]:
        """PROFILE upkeep and the batched inserts; the reasons they cannot be placed."""
        reasons: list[str] = []
        in_use = Counter()
        for indexes in self.index.apps.values():
            for i in indexes:
                if self.doc.tags[i].name.partition(":")[0] == CUSTOM:
                    try:
                        in_use[self.profile_name(i), self.meta(i)] += 1
                    except Refused:
                        continue
        for key in sorted(set(self._apps_added) | set(self._apps_removed)):
            name, meta = key
            left = in_use[key] - self._apps_removed[key] + self._apps_added[key]
            pair = self.index.profile_stereotypes.get(name)
            what = f"thecustomprofile stereotype {name} on {meta}"
            if pair is not None:
                extension = self.get(pair[1], "xmi:id")
                if extension != f"{meta}_{name}":
                    if self._apps_added[key]:
                        reasons.append(
                            f"{what}: the profile has {name} as {extension}; a second one for {meta} is not evidenced"
                        )
                    continue
            if left > 0 and pair is None and self._apps_added[key]:
                if self.index.custom_profile < 0:
                    reasons.append(f"{what}: this export embeds no thecustomprofile profile to hold it")
                    continue
                fragment = profile_stereotype(name, meta, tag=self._profile_tag[key], encoding=self.encoding)
                self.add_child(self.index.custom_profile, fragment, what)
            elif left <= 0 and pair is not None:
                self.remove(pair[0], what)
                self.remove(pair[1], what)
        for (parent, after, wrap), entries in self._inserts.items():
            what = "; ".join(w for _, w in entries)
            fragment = "\n".join(f for f, _ in entries)
            if wrap is not None:
                body = "\n".join("\t" + line for line in fragment.split("\n"))
                fragment = f"<{wrap}>\n{body}\n</{wrap}>"
            try:
                self.edits.append(insert_child(self.doc, parent, fragment, what, after=after))
            except XmiPatchError as exc:
                reasons.append(str(exc))
        return reasons
