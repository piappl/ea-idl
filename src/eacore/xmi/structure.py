"""Structural planning: the whole-element text edits that insert and delete records in an XMI export.

``plan_structure`` turns a change set's inserts and deletes (and the updates EA writes structurally, such as a
tag value set from empty) into ``TextEdit``s against one document, placing every copy EA writes for that
edit (probe 4), or refuses the record with a reason naming it. Each table has a ``Handler`` in ``HANDLERS``;
a table without one is refused. The planner keeps the copies that are no records consistent:

- profile applications (APPs) ``<prefix:NAME base_Meta="owner" …/>`` after the packages in ``uml:Model``;
- thecustomprofile's ``uml:Stereotype`` + ``uml:Extension`` pair (PROFILE) for each NAME and metaclass in use:
  added with the first APP of that NAME and metaclass, removed with the last (F6, F7). A qualified stereotype's
  APP ``thecustomprofile:P__N`` applies the PROFILE stereotype ``P::N`` (its ``__EAStereoName``).

Tags (F5-F10), stereotypes (F11-F15), attributes with their new primitive types (F16-F19) and connectors with
their reconnects (F23-F26) are planned here; a stereotype's ``t_xref`` rows and Stereotype column are planned
per owner once every change is seen (a handler's ``finish``). ``UPDATERS`` plan the updates of a table besides its
handler (the Stereotype column of elements, attributes and connectors).

New children of one parent are inserted together (EA order is not kept: ruling R1, appended). New ids continue
the file's counters (ruling R2): ``EAID_LI`` literal numbers and each kind's ``ea_localid``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

from eacore.changes import ChangeSet, Update
from eacore.embedded import Stereotype, StereoFormatError, parse_stereotypes
from eacore.records import Key, Record, RecordSet, Ref, key_str
from eacore.xmi.codec import decode_attr, encode_attr, note_to_xmi
from eacore.xmi.document import XmiDocument
from eacore.xmi.edits import TextEdit, XmiPatchError, insert_child, remove_element
from eacore.xmi.fragments import (
    annotated_element,
    app,
    ext_attribute,
    ext_connector,
    ext_tag,
    links_entry,
    primitive,
    profile_stereotype,
    uml_association,
    uml_attribute,
    uml_dependency,
    uml_generalization,
    uml_navigable_end,
    xrefs_value,
)
from eacore.xmi.index import XmiIndex, xmi_id

Field = tuple[str, Key, str]

CUSTOM = "thecustomprofile"
_MEMO = "<memo>"

#: tables whose inserts and deletes EA was observed writing (ruling R7); those without a handler yet are
#: refused as not yet written, any other as not observed
OBSERVED_INSERTS = frozenset(
    {
        "t_object",
        "t_package",
        "t_attribute",
        "t_objectproperties",
        "t_attributetag",
        "t_connectortag",
        "t_xref",
        "t_connector",
    }
)
OBSERVED_DELETES = OBSERVED_INSERTS


@dataclass
class StructurePlan:
    edits: list[TextEdit] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)
    #: update columns the planner wrote itself: the value path skips them
    handled: set[Field] = field(default_factory=set)
    #: columns of inserted records the export cannot hold, with a value the planner accepted unwritten (EA's
    #: default): the re-read is not expected to give them back
    unheld: set[Field] = field(default_factory=set)


class Refused(Exception):
    """A record's change cannot be written: the message is the reason."""


class Updater(Protocol):
    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """Plan the update if EA writes it structurally (adding its columns to ``ctx.handled``); otherwise do
        nothing and leave it to the value path."""


class Handler(Updater, Protocol):
    def insert(self, ctx: Context, record: Record) -> None: ...
    def delete(self, ctx: Context, record: Record) -> None: ...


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
        found: dict[str, tuple[Any, Any]] = {}
        for update in self.changes.updates:
            if update.table == table and update.key == key:
                found.update(update.changes)
        return found

    def meta(self, app_index: int) -> str:
        bases = [n for n in self.doc.tags[app_index].attrs if n.startswith("base_")]
        if len(bases) != 1:
            raise Refused(f"<{self.doc.tags[app_index].name}> has {len(bases)} base_ attributes")
        return bases[0][len("base_") :]

    # planning

    def add_child(
        self, parent: int, fragment: str, what: str, *, after: int | None = None, wrap: str | None = None
    ) -> None:
        """Insert ``fragment`` as the last child of ``parent`` (or right after its child ``after``); fragments
        given with ``wrap`` go together into one new ``<wrap>`` element there."""
        self._inserts.setdefault((parent, after, wrap), []).append((fragment, what))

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

    def move(self, index: int, parent: int, values: dict[tuple[int, str], str], what: str) -> None:
        """Cut the element and insert it as the last child of ``parent`` (R3), its lines re-indented, with the
        attribute values ``values`` ((element in it, attribute) -> value) changed in the moved text."""
        tag, text = self.doc.tags[index], self.doc.text
        changes = []
        for (inner, name), value in values.items():
            span = self.doc.tags[inner].attrs.get(name)
            if span is None:
                raise Refused(f"<{self.doc.tags[inner].name}> has no {name} to change")
            changes.append((span.start, span.end, encode_attr(value, self.encoding)))
        body, cursor = [], tag.start
        for start, end, value in sorted(changes):
            body += [text[cursor:start], value]
            cursor = end
        body.append(text[cursor : tag.close_end])
        drop = "\t" * tag.depth
        fragment = "\n".join(line.removeprefix(drop) for line in "".join(body).split("\n"))
        self.remove(index, what)
        self.add_child(parent, fragment, what)

    def replace(self, index: int, fragment: str, what: str) -> None:
        """Replace a one-line, self-closing element with ``fragment`` (one line)."""
        tag = self.doc.tags[index]
        if not tag.self_closing or "\n" in fragment:
            raise Refused(f"<{tag.name}> is not one self-closing element to rewrite")
        self.edits.append(TextEdit(tag.start, tag.close_end, fragment, what))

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


# Tags


def _effective(values: dict[str, Any]) -> str | None:
    """The text of a tag's APP copy: Value, or the notes when Value is ``<memo>``; None when empty."""
    if values.get("attr_value") == _MEMO:
        notes = values.get("attr_notes")
        return note_to_xmi(notes) if notes else None
    return values.get("attr_value") or None


@dataclass(frozen=True)
class _Owner:
    ext: int  # the EXT element, attribute or connector (-1: a new attribute, built whole)
    tags: int  # its ``tags`` child (-1: a new attribute's)
    app_id: str  # the id APPs name it by
    meta: str | None  # the APP base; None where EA's is not evidenced
    kind: str  # for reasons: the owner's type


class _Tags:
    """Element, attribute and connector tags: EXT ``tag``, APP (non-empty effective value) and PROFILE (F5–F10)."""

    _OWNERS = {
        "t_objectproperties": ("attr_object_id", "t_object"),
        "t_attributetag": ("attr_elementid", "t_attribute"),
        "t_connectortag": ("attr_elementid", "t_connector"),
    }

    def owner(self, ctx: Context, table: str, values: dict[str, Any]) -> _Owner:
        column, owner_table = self._OWNERS[table]
        ref = values.get(column)
        if not isinstance(ref, Ref) or ref.table != owner_table:
            raise Refused(f"{column} {ref!r} is no {owner_table} Ref")
        if (owner_table, ref.key) in ctx.inserted:
            # its EXT tag is built inside the new attribute or connector (``_Attributes``, ``_Connectors``); only
            # its APP is planned here
            if owner_table == "t_attribute":
                return _Owner(-1, -1, xmi_id(ref.key), "Property", "attribute")
            if owner_table == "t_connector":
                kind = ctx.inserted[owner_table, ref.key].values.get("attr_connector_type") or "connector"
                return _Owner(-1, -1, xmi_id(ref.key), "Association" if kind == "Association" else None, kind)
            raise Refused(f"its owner {owner_table} {key_str(ref.key)} is inserted in the same change set")
        record = ctx.records.get(owner_table, ref.key)
        if record is None:
            raise Refused(f"its owner {owner_table} {key_str(ref.key)} is not in this export")
        if owner_table == "t_object":
            package = record.values.get("attr_object_type") == "Package"
            own = xmi_id(ref.key, package=package)
            ext, meta, kind = ctx.index.ext_elements.get(own), ("Package" if package else "Class"), "element"
        elif owner_table == "t_attribute":
            own = xmi_id(ref.key)
            ext, meta, kind = ctx.index.ext_attributes.get(own), "Property", "attribute"
        else:
            own = xmi_id(ref.key)
            kind = record.values.get("attr_connector_type") or "connector"
            ext, meta = ctx.index.ext_connectors.get(own), ("Association" if kind == "Association" else None)
        if ext is None:
            raise Refused(f"its owner {owner_table} {key_str(ref.key)} has no EXT copy in this export")
        tags = ctx.child(ext, "tags")
        if tags is None:
            raise Refused(f"its owner {owner_table} {key_str(ref.key)} has no single <tags> to hold it")
        return _Owner(ext, tags, own, meta, kind)

    def siblings(self, ctx: Context, table: str, values: dict[str, Any], key: Key) -> list[Record]:
        """The other tags of the same name on the same owner that this change set leaves."""
        column = self._OWNERS[table][0]
        found = [
            r
            for r in ctx.records.records(table)
            if r.key != key
            and (table, r.key) not in ctx.deleted
            and r.values.get(column) == values.get(column)
            and r.values.get("attr_property") == values.get("attr_property")
        ]
        found += [
            i.record
            for i in ctx.changes.inserts
            if i.record.table == table
            and i.record.key != key
            and i.record.values.get(column) == values.get(column)
            and i.record.values.get("attr_property") == values.get("attr_property")
        ]
        return found

    def copy(self, ctx: Context, owner: _Owner, name: str) -> int | None:
        """The tag's thecustomprofile APP: ``<thecustomprofile:NAME base_X="owner" NAME="…"/>``."""
        found = [i for i in ctx.apps(owner.app_id, CUSTOM, name) if name in ctx.doc.tags[i].attrs]
        if len(found) > 1:
            raise Refused(f"{len(found)} profile applications <{CUSTOM}:{name}> on its owner: ambiguous")
        return found[0] if found else None

    def foreign(self, ctx: Context, owner: _Owner, name: str) -> list[str]:
        """Other profiles' APPs on the owner that carry a property NAME (limit's ``SysML:ValueType unit``)."""
        return [
            ctx.doc.tags[i].name
            for i in ctx.apps(owner.app_id)
            if not ctx.doc.tags[i].name.startswith(CUSTOM + ":") and name in ctx.doc.tags[i].attrs
        ]

    def add_copy(self, ctx: Context, owner: _Owner, name: str, effective: str, what: str) -> None:
        if owner.meta is None:
            raise Refused(f"EA's profile application of a tag on a {owner.kind} is not evidenced")
        foreign = self.foreign(ctx, owner, name)
        if foreign:
            raise Refused(f"{name} is a property of {foreign[0]} on its owner: EA's copy is not evidenced")
        ctx.add_app(name, owner.meta, owner.app_id, {name: effective}, tag=True, what=what)

    def fragment(self, ctx: Context, table: str, values: dict[str, Any]) -> str:
        try:
            return ext_tag(table, values, encoding=ctx.encoding)
        except ValueError as exc:
            raise Refused(str(exc)) from exc

    def insert(self, ctx: Context, record: Record) -> None:
        what = f"insert {record.table} {key_str(record.key)}"
        owner = self.owner(ctx, record.table, record.values)
        name = record.values.get("attr_property")
        if not name:
            raise Refused("a tag needs a name")
        if owner.tags >= 0:
            ctx.add_child(owner.tags, self.fragment(ctx, record.table, record.values), what)
        effective = _effective(record.values)
        if effective is None:
            return
        if self.siblings(ctx, record.table, record.values, record.key) or self.copy(ctx, owner, name) is not None:
            raise Refused(f"its owner has another tag {name}: their profile application copy is ambiguous")
        self.add_copy(ctx, owner, name, effective, what)

    def delete(self, ctx: Context, record: Record) -> None:
        what = f"delete {record.table} {key_str(record.key)}"
        owner = self.owner(ctx, record.table, record.values)
        own = xmi_id(record.key)
        found = [i for i in ctx.kids(owner.tags, "tag") if ctx.get(i, "xmi:id") == own]
        if len(found) != 1:
            raise Refused(f"{len(found)} EXT <tag xmi:id={own}> in its owner's <tags>")
        ctx.remove(found[0], what)
        name = record.values.get("attr_property") or ""
        copy = self.copy(ctx, owner, name)
        if copy is None:
            return
        if self.siblings(ctx, record.table, record.values, record.key):
            raise Refused(f"its owner keeps another tag {name}: their profile application copy is ambiguous")
        ctx.remove_app(copy, what)

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """Setting or clearing the effective value adds or removes the APP, and switching Value to or from
        ``<memo>`` moves the APP's text between Value and Notes: EA rewrites the tag (F7). Other value edits
        are the value path's."""
        columns = [c for c in ("attr_value", "attr_notes") if c in update.changes]
        if not columns:
            return
        new = {**record.values, **{c: update.changes[c][1] for c in columns}}
        old_effective, new_effective = _effective(record.values), _effective(new)
        switched = (record.values.get("attr_value") == _MEMO) != (new.get("attr_value") == _MEMO)
        if bool(old_effective) == bool(new_effective) and not (switched and new_effective):
            return
        what = f"update {record.table} {key_str(record.key)}"
        owner = self.owner(ctx, record.table, record.values)
        name = record.values.get("attr_property") or ""
        if record.table == "t_attributetag" and self.foreign(ctx, owner, name):
            return  # another profile's property (SysML's unit): no copy of ours, the value path writes it
        own = xmi_id(record.key)
        found = [i for i in ctx.kids(owner.tags, "tag") if ctx.get(i, "xmi:id") == own]
        if len(found) != 1:
            raise Refused(f"{len(found)} EXT <tag xmi:id={own}> in its owner's <tags>")
        allowed = {"xmi:id", "name", "value", "notes", "modelElement"}
        extra = set(ctx.doc.tags[found[0]].attrs) - allowed
        if extra:
            raise Refused(f"its EXT <tag> has attributes EA's tag does not: {sorted(extra)}")
        if self.siblings(ctx, record.table, record.values, record.key):
            raise Refused(f"its owner has another tag {name}: their profile application copy is ambiguous")
        copy = self.copy(ctx, owner, name)
        ctx.replace(found[0], self.fragment(ctx, record.table, new), what)
        if new_effective is None:
            if copy is not None:
                ctx.remove_app(copy, what)
        elif copy is None:
            self.add_copy(ctx, owner, name, new_effective, what)
        else:
            extra = set(ctx.doc.tags[copy].attrs) - {f"base_{ctx.meta(copy)}", name}
            if extra:
                raise Refused(f"its profile application has attributes EA's does not: {sorted(extra)}")
            fragment = app(CUSTOM, name, ctx.meta(copy), owner.app_id, {name: new_effective}, encoding=ctx.encoding)
            ctx.replace(copy, fragment, what)
        ctx.handled.update((record.table, record.key, c) for c in columns)


# Stereotypes

#: an APP's element name: ``thecustomprofile:<this>`` must be an XML name
_XML_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*\Z")
#: EXT ``properties`` attributes EA writes before ``stereotype``: an element's (and package's), a connector's
_ELEMENT_BEFORE = ("documentation", "isSpecification", "sType", "nType", "genlinks", "alias", "scope")
_CONNECTOR_BEFORE = ("ea_type",)
#: EXT ``labels`` attributes before ``mb`` (EA writes them in name order)
_LABELS_BEFORE = ("lb", "lt")
#: an element's APP base by object type, and a connector's by connector type (others are not evidenced)
_ELEMENT_META = {"Class": "Class", "Package": "Package"}
_CONNECTOR_META = {"Association": "Association", "Abstraction": "Abstraction"}
_STEREOTYPES = "Stereotypes"


@dataclass(frozen=True)
class _StereoOwner:
    table: str
    key: Key
    ext: int  # its EXT element, attribute or connector (-1: a new attribute, built whole with its xrefs)
    app_id: str  # the id its APPs name it by
    meta: str | None  # its APP base; None where EA's is not evidenced
    kind: str  # for reasons: the owner's type


@dataclass(frozen=True)
class _Spec:
    """Which APP applies a stereotype: ``<prefix:name …/>``, with ``__EAStereoName=stereotype`` for a qualified
    stereotype whose profile EA did not load (R5)."""

    prefix: str
    name: str
    stereotype: str | None = None


def _label(stereotype: str | None) -> str | None:
    return f"\u00ab{stereotype}\u00bb" if stereotype else None


class _Stereotypes:
    """Stereotypes (F11-F15): the owner's Stereotype column, its ``t_xref`` rows and the APPs (R5).

    A ``t_xref`` row's insert, update or delete rewrites its owner's whole ``xrefs/@value`` (``xrefs_value``; no
    row left is ``<xrefs/>``). A new ``Stereotypes`` row goes before the others (F13). The APPs follow the
    owner's ``Stereotypes`` list: one per stereotype, added and removed with it. A change of the Stereotype column
    rewrites the EXT ``properties/@stereotype`` (an attribute's ``stereotype/@stereotype``); an association's
    also its display label ``labels/@mb`` and, when the change set stores it (eaedit's Btm_Mid_Label), its
    ``extendedProperties/@conditional``. EA keeps the column equal to the list's first stereotype; a change set
    that leaves them apart is refused. Owners are planned once all changes are seen (``finish``)."""

    # collecting

    def touch(self, ctx: Context, guid: Any, what: str) -> None:
        if not isinstance(guid, str) or not guid:
            raise Refused(f"attr_client {guid!r} names no owner")
        ctx.stereotype_owners.setdefault(guid, []).append(what)

    def insert(self, ctx: Context, record: Record) -> None:
        self.touch(ctx, record.values.get("attr_client"), f"insert t_xref {key_str(record.key)}")

    def delete(self, ctx: Context, record: Record) -> None:
        self.touch(ctx, record.values.get("attr_client"), f"delete t_xref {key_str(record.key)}")

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        if update.table != "t_xref":
            self.update_owner(ctx, update, record)
            return
        what = f"update t_xref {key_str(record.key)}"
        if "attr_xrefid" in update.changes:
            raise Refused("attr_xrefid is its key")
        self.touch(ctx, record.values.get("attr_client"), what)
        if "attr_client" in update.changes:
            self.touch(ctx, update.changes["attr_client"][1], what)
        ctx.handled.update((record.table, record.key, c) for c in update.changes)

    def update_owner(self, ctx: Context, update: Update, record: Record) -> None:
        """The EXT copies of a changed Stereotype column."""
        if "attr_stereotype" not in update.changes:
            return
        table, key = record.table, record.key
        what = f"update {table} {key_str(key)} attr_stereotype"
        changes = ctx.changes_of(table, key)
        old, new = record.values.get("attr_stereotype") or None, changes["attr_stereotype"][1] or None
        owner = self.owner(ctx, key)
        if table == "t_attribute":
            holder = ctx.child(owner.ext, "stereotype")
        else:
            holder = ctx.child(owner.ext, "properties")
        if holder is None:
            raise Refused(f"its EXT copy has no single <{'stereotype' if table == 't_attribute' else 'properties'}>")
        if (ctx.get(holder, "stereotype") or None) != old:
            raise Refused(f"the file has stereotype {ctx.get(holder, 'stereotype')!r}, the change expects {old!r}")
        after = _CONNECTOR_BEFORE if table == "t_connector" else _ELEMENT_BEFORE
        if table == "t_connector":
            if owner.kind != "Association":
                raise Refused(f"EA's copies of a stereotype on a {owner.kind} connector are not evidenced")
            labels = ctx.child(owner.ext, "labels")
            if labels is None:
                raise Refused("its EXT connector has no single <labels>")
            if ctx.get(labels, "mb") != _label(old):
                raise Refused(f"its label mb {ctx.get(labels, 'mb')!r} is not its stereotype's {_label(old)!r}")
            ctx.set_attr(labels, "mb", _label(new), what, after=_LABELS_BEFORE)
            if "attr_btm_mid_label" in changes:
                self.stored_label(ctx, owner, record, changes["attr_btm_mid_label"][1], new)
        ctx.set_attr(holder, "stereotype", new, what, after=() if table == "t_attribute" else after)
        ctx.handled.add((table, key, "attr_stereotype"))
        self.touch(ctx, key, what)

    def stored_label(self, ctx: Context, owner: _StereoOwner, record: Record, value: Any, stereotype: Any) -> None:
        """eaedit's Btm_Mid_Label for the new stereotype, as ``extendedProperties/@conditional`` (the fixture's
        other union association); any other label is the value path's to refuse."""
        if (value or None) != _label(stereotype):
            return
        extended = ctx.child(owner.ext, "extendedProperties")
        if extended is None:
            raise Refused("its EXT connector has no single <extendedProperties>")
        current = ctx.get(extended, "conditional")
        if (current or None) != (record.values.get("attr_btm_mid_label") or None):
            raise Refused(f"the file has conditional {current!r}, the change expects its old Btm_Mid_Label")
        what = f"update t_connector {key_str(record.key)} attr_btm_mid_label"
        ctx.set_attr(extended, "conditional", value or None, what)
        ctx.handled.add(("t_connector", record.key, "attr_btm_mid_label"))

    # planning, once every change is seen

    def owner(self, ctx: Context, guid: str) -> _StereoOwner:
        for table in ("t_object", "t_attribute", "t_connector"):
            if (table, guid) in ctx.inserted:
                # a new attribute's or connector's xrefs are built with it (``ext=-1``)
                if table == "t_attribute":
                    return _StereoOwner(table, guid, -1, xmi_id(guid), "Property", "attribute")
                if table == "t_connector":
                    kind = ctx.inserted[table, guid].values.get("attr_connector_type") or "connector"
                    return _StereoOwner(table, guid, -1, xmi_id(guid), _CONNECTOR_META.get(kind), kind)
                raise Refused(f"its owner {table} {guid} is inserted in the same change set")
        for table in ("t_object", "t_attribute", "t_connector"):
            record = ctx.records.get(table, guid)
            if record is None:
                continue
            if table == "t_object":
                kind = record.values.get("attr_object_type") or "element"
                app_id = xmi_id(guid, package=kind == "Package")
                ext, meta = ctx.index.ext_elements.get(app_id), _ELEMENT_META.get(kind)
            elif table == "t_attribute":
                kind, app_id = "attribute", xmi_id(guid)
                ext, meta = ctx.index.ext_attributes.get(app_id), "Property"
            else:
                kind, app_id = record.values.get("attr_connector_type") or "connector", xmi_id(guid)
                ext, meta = ctx.index.ext_connectors.get(app_id), _CONNECTOR_META.get(kind)
            if ext is None:
                raise Refused(f"its owner {table} {guid} has no EXT copy in this export")
            return _StereoOwner(table, guid, ext, app_id, meta, kind)
        raise Refused(f"its owner {guid} is not in this export")

    def finish(self, ctx: Context) -> list[str]:
        if not ctx.stereotype_owners:
            return []
        old_rows: dict[str, list[dict[str, Any]]] = {}
        new_rows: dict[str, list[dict[str, Any]]] = {}
        first: dict[str, list[dict[str, Any]]] = {}  # new Stereotypes rows go first (F13)
        updates: dict[Key, dict[str, Any]] = {}
        for update in ctx.changes.updates:
            if update.table == "t_xref":
                updates.setdefault(update.key, {}).update({c: new for c, (_, new) in update.changes.items()})
        for record in ctx.records.records("t_xref"):
            values = record.values
            old_rows.setdefault(values.get("attr_client"), []).append(values)
            if ("t_xref", record.key) in ctx.deleted:
                continue
            values = {**values, **updates.get(record.key, {})}
            new_rows.setdefault(values.get("attr_client"), []).append(values)
        for insert in ctx.changes.inserts:
            values = insert.record.values
            if insert.record.table == "t_xref":
                rows = first if values.get("attr_name") == _STEREOTYPES else new_rows
                rows.setdefault(values.get("attr_client"), []).append(values)
        reasons = []
        for guid, whats in ctx.stereotype_owners.items():
            rows = first.get(guid, []) + new_rows.get(guid, [])
            try:
                self.plan_owner(ctx, guid, old_rows.get(guid, []), rows)
            except Refused as exc:
                reasons.append(f"{'; '.join(dict.fromkeys(whats))}: {exc}")
        return reasons

    def plan_owner(self, ctx: Context, guid: str, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> None:
        if any((table, guid) in ctx.deleted for table in ("t_object", "t_attribute", "t_connector")):
            return  # its whole fragment goes, with its xrefs and APPs
        owner = self.owner(ctx, guid)
        what = f"stereotypes of {owner.table} {key_str(guid)}"
        if owner.ext >= 0:  # a new attribute's or connector's xrefs are built with it
            xrefs = ctx.child(owner.ext, "xrefs")
            if xrefs is None or set(ctx.doc.tags[xrefs].attrs) - {"value"}:
                raise Refused("its EXT copy has no single <xrefs> with only a value")
            if new != old:
                if (ctx.get(xrefs, "value") or "") != xrefs_value(old):
                    raise Refused("its xrefs value does not rebuild from its t_xref records")
                text = xrefs_value(new)
                fragment = f'<xrefs value="{encode_attr(text, ctx.encoding)}"/>' if text else "<xrefs/>"
                ctx.replace(xrefs, fragment, what)
        record = ctx.records.get(owner.table, guid) or ctx.inserted[owner.table, guid]
        column = ctx.changes_of(owner.table, guid).get("attr_stereotype")
        stereotype = (column[1] if column else record.values.get("attr_stereotype")) or None
        before, after = self.entries(old), self.entries(new)
        primary = after[0].name if after else None
        if stereotype != primary:
            raise Refused(
                f"attr_stereotype {stereotype!r} and the first entry of its Stereotypes list {primary!r} must agree "
                "(EA keeps them equal)"
            )
        removed = [e for e in before if (e.name, e.fqname) not in {(a.name, a.fqname) for a in after}]
        added = [e for e in after if (e.name, e.fqname) not in {(b.name, b.fqname) for b in before}]
        if not (removed or added):
            return
        if owner.meta is None:
            raise Refused(f"EA's profile application of a stereotype on a {owner.kind} is not evidenced")
        for spec in dict.fromkeys(self.spec(ctx, e, add=False) for e in removed):
            found = self.find(ctx, owner, spec)
            if len(found) != 1:
                raise Refused(f"{len(found)} profile applications <{spec.prefix}:{spec.name}> on it, expected 1")
            if spec.prefix == CUSTOM:
                ctx.remove_app(found[0], what)
            else:
                ctx.remove(found[0], what)
        for spec in dict.fromkeys(self.spec(ctx, e, add=True) for e in added):
            if self.find(ctx, owner, spec):
                raise Refused(f"it already has a profile application <{spec.prefix}:{spec.name}>")
            if spec.prefix == CUSTOM:
                attrs = {"__EAStereoName": spec.stereotype} if spec.stereotype else {}
                ctx.add_app(
                    spec.name, owner.meta, owner.app_id, attrs, tag=False, what=what, stereotype=spec.stereotype
                )
            else:
                fragment = app(spec.prefix, spec.name, owner.meta, owner.app_id, {}, encoding=ctx.encoding)
                ctx.add_child(ctx.index.uml_model, fragment, what)

    @staticmethod
    def entries(rows: list[dict[str, Any]]) -> list[Stereotype]:
        lists = [r for r in rows if r.get("attr_name") == _STEREOTYPES]
        if len(lists) > 1:
            raise Refused(f"{len(lists)} Stereotypes t_xref rows: EA keeps one")
        try:
            return parse_stereotypes(lists[0].get("attr_description")) if lists else []
        except StereoFormatError as exc:
            raise Refused(str(exc)) from exc

    def find(self, ctx: Context, owner: _StereoOwner, spec: _Spec) -> list[int]:
        """The owner's APPs of ``spec`` that apply a stereotype (no tag value on them)."""
        found = []
        for i in ctx.apps(owner.app_id, spec.prefix, spec.name):
            attrs = set(ctx.doc.tags[i].attrs) - {f"base_{owner.meta}", "__EAStereoName"}
            if not attrs and ctx.get(i, "__EAStereoName") == spec.stereotype:
                found.append(i)
        return found

    def spec(self, ctx: Context, entry: Stereotype, *, add: bool) -> _Spec:
        """R5. A qualified stereotype's prefix is the one the file already writes that profile's stereotypes
        under (``SysML1.4::optional`` is ``SysML:optional``), else ``P`` when ``xmlns:P`` is declared, else none:
        then thecustomprofile's ``P__N`` with ``__EAStereoName``. A new one of a declared prefix needs that
        profile embedded with that stereotype."""
        if not entry.fqname or "::" not in entry.fqname:
            if not _XML_NAME.match(entry.name):
                raise Refused(f"stereotype {entry.name!r} is no XML name for its profile application")
            return _Spec(CUSTOM, entry.name)
        profile, _, name = entry.fqname.rpartition("::")
        known = self.prefixes(ctx)
        if profile in known:
            prefix = known[profile]
            if prefix is None:
                raise Refused(f"the file writes profile {profile}'s stereotypes under more than one prefix")
        else:
            prefix = profile if profile in ctx.index.declared_prefixes else CUSTOM
        if prefix == CUSTOM:
            local = f"{profile}__{name}"
            if not _XML_NAME.match(local):
                raise Refused(f"stereotype {entry.fqname!r} is no XML name for its profile application")
            return _Spec(CUSTOM, local, entry.fqname)
        if add:
            if prefix not in ctx.index.declared_prefixes:
                raise Refused(f"prefix {prefix} is not declared in this export")
            if prefix not in ctx.index.embedded_profiles:
                raise Refused(f"profile {prefix} is not embedded in this export: {entry.fqname} cannot be applied")
            if name not in ctx.index.embedded_profiles[prefix]:
                raise Refused(f"profile {prefix} in this export has no stereotype {name}")
        return _Spec(prefix, name)

    def prefixes(self, ctx: Context) -> dict[str, str | None]:
        """The APP prefix the file writes each qualified profile's stereotypes under (None: more than one)."""
        if ctx.stereotype_prefixes is not None:
            return ctx.stereotype_prefixes
        found: dict[str, str | None] = {}
        for record in ctx.records.records("t_xref"):
            if record.values.get("attr_name") != _STEREOTYPES:
                continue
            try:
                entries = parse_stereotypes(record.values.get("attr_description"))
            except StereoFormatError:
                continue
            guid = record.values.get("attr_client") or ""
            names = {
                ctx.doc.tags[i].name
                for own in (xmi_id(guid), xmi_id(guid, package=True))
                for i in ctx.index.apps.get(own, [])
            }
            for entry in entries:
                if not entry.fqname or "::" not in entry.fqname:
                    continue
                profile, _, name = entry.fqname.rpartition("::")
                if f"{CUSTOM}:{profile}__{name}" in names:
                    prefix = CUSTOM
                else:
                    others = {n.partition(":")[0] for n in names if n.partition(":")[2] == name} - {CUSTOM}
                    if len(others) != 1:
                        continue
                    prefix = others.pop()
                found[profile] = prefix if found.get(profile, prefix) == prefix else None
        ctx.stereotype_prefixes = found
        return found


# Attributes

_PRIMITIVE = "EAJava_"
_ATTRIBUTE_LIST = "attributes"


class _Attributes:
    """Attributes (F16-F19): the UML ``ownedAttribute`` in the class and the EXT ``attribute`` in its
    ``attributes``, with the attribute's new tags and ``t_xref`` rows built inside it (their APPs are the tag and
    stereotype handlers'). EA writes no empty ``<attributes/>``: a class without attributes has none, so the first
    new one inserts it right after ``extendedProperties``, and removing every attribute removes it. A primitive
    type name with no ``EAJava_<name>`` gets one, once (F17); none is ever removed. A deleted attribute takes its
    APPs with it; its tags and ``t_xref`` rows must be deleted in the same change set. Type and classifier
    agreement is ``reader.refusal``'s (the backend applies it to new attributes)."""

    def class_of(self, ctx: Context, values: dict[str, Any]) -> tuple[int, int]:
        """The UML and EXT element of the attribute's class."""
        ref = values.get("attr_object_id")
        if not isinstance(ref, Ref) or ref.table != "t_object":
            raise Refused(f"attr_object_id {ref!r} is no t_object Ref")
        if ("t_object", ref.key) in ctx.inserted:
            raise Refused(f"its class t_object {key_str(ref.key)} is inserted in the same change set")
        if ctx.records.get("t_object", ref.key) is None:
            raise Refused(f"its class t_object {key_str(ref.key)} is not in this export")
        own = xmi_id(ref.key)
        uml, ext = ctx.index.uml.get(own), ctx.index.ext_elements.get(own)
        if uml is None or ctx.doc.tags[uml].name != "packagedElement" or ext is None:
            raise Refused(f"its class t_object {key_str(ref.key)} has no UML packagedElement and EXT element")
        return uml, ext

    def type_ref(self, ctx: Context, values: dict[str, Any], what: str) -> str | None:
        """The UML ``type/@xmi:idref``: the classifier's element id, or ``EAJava_<type>`` for a primitive
        (classifier ``'0'``), added if the file has none; None for an untyped attribute (an enumeration
        literal, F18)."""
        type_, classifier = values.get("attr_type") or None, values.get("attr_classifier")
        if isinstance(classifier, Ref):
            own = xmi_id(classifier.key)
            if classifier.table != "t_object" or own not in ctx.index.uml:
                raise Refused(f"attr_classifier {classifier!r} has no UML element in this export to type it with")
            return own
        if classifier is None and type_ is None:
            return None
        if classifier != "0" or type_ is None:
            raise Refused(
                f"attr_type {type_!r} with attr_classifier {classifier!r}: EA types an attribute by an element Ref, "
                "or by a primitive name with classifier '0'"
            )
        if type_ not in ctx.index.primitives and type_ not in ctx.new_primitives:
            if not _XML_NAME.match(_PRIMITIVE + type_):
                raise Refused(f"primitive type {type_!r} is no XML name for its EAJava_ PrimitiveType")
            if ctx.index.primitive_package < 0:
                raise Refused(f"no EA_Java_Types_Package in this export to hold the new primitive type {type_!r}")
            ctx.add_child(
                ctx.index.primitive_package,
                primitive(type_, encoding=ctx.encoding),
                f"{what}: primitive type {type_}",
            )
            ctx.new_primitives.add(type_)
        return _PRIMITIVE + type_

    def insert(self, ctx: Context, record: Record) -> None:
        what = f"insert t_attribute {key_str(record.key)}"
        values = record.values
        if values.get("attr_ea_guid") != record.key:
            raise Refused(f"attr_ea_guid {values.get('attr_ea_guid')!r} is not its key")
        uml, ext = self.class_of(ctx, values)
        if values.get("attr_lowerbound") is None or values.get("attr_upperbound") is None:
            raise Refused("EA writes both bounds of an attribute: attr_lowerbound and attr_upperbound are needed")
        type_ref = self.type_ref(ctx, values, what)
        # its Stereotype column must agree with its Stereotypes row, and that row gets its APP (``_Stereotypes``)
        _STEREO.touch(ctx, record.key, what)
        me = Ref("t_attribute", record.key)
        tags = [i.record for i in ctx.changes.inserts if i.record.table == "t_attributetag"]
        tags = [t for t in tags if t.values.get("attr_elementid") == me]
        xrefs = [i.record.values for i in ctx.changes.inserts if i.record.table == "t_xref"]
        xrefs = [x for x in xrefs if x.get("attr_client") == record.key]
        xrefs.sort(key=lambda x: x.get("attr_name") != _STEREOTYPES)  # a Stereotypes row first (F13)
        literals = 3 if values.get("attr_default") is not None else 2
        try:
            uml_fragment = uml_attribute(values, type_ref, ctx.next_literals(literals), encoding=ctx.encoding)
            ext_fragment = ext_attribute(
                values,
                ctx.next_localid("attribute"),
                tags=[ext_tag("t_attributetag", t.values, encoding=ctx.encoding) for t in tags],
                xrefs=xrefs,
                encoding=ctx.encoding,
            )
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        ctx.add_child(uml, uml_fragment, what)
        attributes = ctx.kids(ext, _ATTRIBUTE_LIST)
        if len(attributes) > 1:
            raise Refused(f"its class's EXT element has {len(attributes)} <attributes>")
        if attributes:
            ctx.add_child(attributes[0], ext_fragment, what)
            return
        extended = ctx.child(ext, "extendedProperties")
        if extended is None:
            raise Refused("its class's EXT element has no single <extendedProperties> to put <attributes> after")
        ctx.add_child(ext, ext_fragment, what, after=extended, wrap=_ATTRIBUTE_LIST)

    def delete(self, ctx: Context, record: Record) -> None:
        what = f"delete t_attribute {key_str(record.key)}"
        own = xmi_id(record.key)
        uml, ext = ctx.index.uml.get(own), ctx.index.ext_attributes.get(own)
        if uml is None or ctx.doc.tags[uml].name != "ownedAttribute" or ext is None:
            raise Refused("it has no UML ownedAttribute and EXT attribute in this export")
        me = Ref("t_attribute", record.key)
        kept = [
            f"t_attributetag {key_str(t.key)}"
            for t in ctx.records.records("t_attributetag")
            if t.values.get("attr_elementid") == me and ("t_attributetag", t.key) not in ctx.deleted
        ]
        kept += [
            f"t_xref {key_str(x.key)}"
            for x in ctx.records.records("t_xref")
            if x.values.get("attr_client") == record.key and ("t_xref", x.key) not in ctx.deleted
        ]
        if kept:
            raise Refused(f"its {', '.join(kept)} must be deleted with it (EA writes them inside it)")
        ctx.remove(uml, what)
        ctx.remove(ext, what)
        for i in ctx.apps(own):
            if ctx.doc.tags[i].name.startswith(CUSTOM + ":"):
                ctx.remove_app(i, what)
            else:
                ctx.remove(i, what)
        if ctx.doc.tags[ext].parent is not None:
            ctx.attribute_lists.add(ctx.doc.tags[ext].parent)

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """Column updates are the value path's (and the Stereotype column the stereotype updater's)."""

    def finish(self, ctx: Context) -> list[str]:
        """An ``attributes`` list left with no attribute is removed: EA writes none for a class without them."""
        for parent in sorted(ctx.attribute_lists):
            if ctx.inserts_into(parent):
                continue
            if all(ctx.is_removed(i) for i in ctx.kids(parent)):
                ctx.remove(parent, f"<attributes> left empty at offset {ctx.doc.tags[parent].start}")
        return []


# Connectors

#: connector kinds EA was observed writing (ruling R7)
_CONNECTOR_KINDS = frozenset({"Association", "Generalization", "Dependency", "NoteLink"})
#: connector kinds a reconnect is planned for (a NoteLink's is not)
_RECONNECT_KINDS = frozenset({"Association", "Generalization", "Dependency"})
#: t_connector columns EA's XMI holds nowhere for a connector of those kinds (EA's own export of its own new
#: connectors leaves them out; the sequence points are a message's only): a new connector may hold nothing or EA's
#: default 0 there, which the re-read cannot give back
_UNHELD = frozenset(
    {
        "attr_diagramid",
        "attr_isbold",
        "attr_target2",
        "attr_start_edge",
        "attr_end_edge",
        "attr_ptstartx",
        "attr_ptstarty",
        "attr_ptendx",
        "attr_ptendy",
    }
)
#: t_connector columns located in its UML fragment (the value path's patches there go if the fragment moves)
_UML_COLUMNS = ("attr_name", "attr_sourcerole", "attr_destrole", "attr_sourcecard", "attr_destcard")
_ENDS = (("attr_start_object_id", "source", "src", "SOID"), ("attr_end_object_id", "target", "dst", "EOID"))
_DUID = re.compile(r"(?:^|;)DUID=([^;]*)")


@dataclass(frozen=True)
class _End:
    record: Record  # its t_object
    own: str  # its xmi id
    ext: int  # its EXT element
    uml: int  # its UML element (-1: none)
    localid: int


class _Connectors:
    """Connectors (F23-F26): an Association's UML ``packagedElement`` in its target's package (a navigable target
    end is an ``ownedAttribute`` of the source class), a Generalization's ``generalization`` in the source, a
    Dependency's ``packagedElement`` in the source's package, a NoteLink's ``annotatedElement`` in the note's
    ``ownedComment``; the EXT ``connector`` (with its new tags and ``t_xref`` rows built inside) and a ``links`` entry
    in each end's EXT element (two in one element for a self-connector). EA writes no empty ``<links/>``: the first
    entry of an element without one opens it, and an element's last entry going takes it out.

    A delete removes all of these, the APPs on the connector and its diagram links (R4; a link has no ``seqno``, F3);
    its tags and ``t_xref`` rows must be deleted with it, as eaedit's ``delete_connector`` does. A reconnect (a
    changed ``attr_start_object_id``/``attr_end_object_id``) retypes the end's UML Property (or a generalization's
    ``general``, a dependency's ``supplier``/``client``), rewrites the EXT end and its ``model``, moves the ``links``
    entry to the new end's element, moves the UML fragment where the new end puts it (R3: the association with its
    target's package, a navigable end with its class, a generalization with its source, a dependency with its
    source's package) and removes its diagram links from diagrams that do not show both new ends (F4); a link that
    stays names the new end's diagram object (its DUID) as its SOID/EOID. Ends created in the same change set are
    refused (elements are not yet written)."""

    # the ends

    def end(self, ctx: Context, values: dict[str, Any], column: str, side: str) -> _End:
        ref = values.get(column)
        if not isinstance(ref, Ref) or ref.table != "t_object":
            raise Refused(f"its {side} {column} {ref!r} is no t_object Ref")
        if ("t_object", ref.key) in ctx.inserted:
            raise Refused(f"its {side} t_object {key_str(ref.key)} is inserted in the same change set")
        record = ctx.records.get("t_object", ref.key)
        if record is None:
            raise Refused(f"its {side} t_object {key_str(ref.key)} is not in this export")
        if record.values.get("attr_object_type") == "Package":
            raise Refused(f"a connector end on a package ({key_str(ref.key)}) is not evidenced")
        own = xmi_id(ref.key)
        ext = ctx.index.ext_elements.get(own)
        model = ctx.child(ext, "model") if ext is not None else None
        localid = ctx.get(model, "ea_localid") if model is not None else None
        if ext is None or localid is None or not localid.isdigit():
            raise Refused(f"its {side} t_object {key_str(ref.key)} has no EXT element with an ea_localid")
        return _End(record, own, ext, ctx.index.uml.get(own, -1), int(localid))

    def holder(self, ctx: Context, end: _End, what: str) -> int:
        """The end's UML class, to hold a generalization or a navigable association end."""
        if end.uml < 0 or ctx.doc.tags[end.uml].name != "packagedElement":
            raise Refused(f"{what}: {end.own} has no UML packagedElement to hold it")
        return end.uml

    def package(self, ctx: Context, end: _End, what: str) -> int:
        """The UML package of the end's element, to hold an association or a dependency."""
        package = ctx.index.uml.get(ctx.index.uml_package_of.get(end.own, ""), -1)
        if package < 0:
            raise Refused(f"{what}: {end.own} is in no UML package to hold it")
        return package

    def note(self, ctx: Context, source: _End, target: _End) -> tuple[_End, _End]:
        """A NoteLink's note end and its other end."""
        notes = [e for e in (source, target) if e.record.values.get("attr_object_type") == "Note"]
        if len(notes) != 1:
            raise Refused(f"a NoteLink with {len(notes)} Note ends is not evidenced")
        note = notes[0]
        if note.uml < 0 or ctx.doc.tags[note.uml].name != "ownedComment":
            raise Refused(f"its note {note.own} has no UML ownedComment")
        return note, (target if note is source else source)

    def add_link(self, ctx: Context, end: _End, entry: str, what: str) -> None:
        lists = ctx.kids(end.ext, "links")
        if len(lists) > 1:
            raise Refused(f"{end.own}'s EXT element has {len(lists)} <links>")
        if lists:
            ctx.add_child(lists[0], entry, what)
        else:
            ctx.add_child(end.ext, entry, what, wrap="links")

    def remove_link(self, ctx: Context, entry: int, what: str) -> None:
        ctx.remove(entry, what)
        parent = ctx.doc.tags[entry].parent
        if parent is not None:
            ctx.link_lists.add(parent)

    # inserts

    def insert(self, ctx: Context, record: Record) -> None:
        what = f"insert t_connector {key_str(record.key)}"
        values = record.values
        if values.get("attr_ea_guid") != record.key:
            raise Refused(f"attr_ea_guid {values.get('attr_ea_guid')!r} is not its key")
        kind = values.get("attr_connector_type")
        if kind not in _CONNECTOR_KINDS:
            raise Refused(f"a connector of type {kind} is not observed in EA")
        unheld = sorted(c for c in _UNHELD if values.get(c) not in (None, 0))
        if unheld:
            raise Refused(f"EA's XMI holds no {', '.join(unheld)} of a {kind}: only 0 can be written")
        ctx.unheld.update(("t_connector", record.key, c) for c in _UNHELD if c in values)
        source = self.end(ctx, values, "attr_start_object_id", "source")
        target = self.end(ctx, values, "attr_end_object_id", "target")
        if ctx.index.connectors < 0:
            raise Refused("this export has no EXT <connectors> to hold it")
        # its Stereotype column must agree with its Stereotypes row, and that row gets its APP (``_Stereotypes``)
        _STEREO.touch(ctx, record.key, what)
        me = Ref("t_connector", record.key)
        tags = [i.record for i in ctx.changes.inserts if i.record.table == "t_connectortag"]
        tags = [t for t in tags if t.values.get("attr_elementid") == me]
        xrefs = [i.record.values for i in ctx.changes.inserts if i.record.table == "t_xref"]
        xrefs = [x for x in xrefs if x.get("attr_client") == record.key]
        xrefs.sort(key=lambda x: x.get("attr_name") != _STEREOTYPES)  # a Stereotypes row first (F13)
        try:
            self.insert_uml(ctx, values, kind, source, target, what)
            fragment = ext_connector(
                values,
                source.record.values,
                target.record.values,
                ctx.next_localid("connector"),
                end_localids=(source.localid, target.localid),
                tags=[ext_tag("t_connectortag", t.values, encoding=ctx.encoding) for t in tags],
                xrefs=xrefs,
                encoding=ctx.encoding,
            )
            entry = links_entry(values, encoding=ctx.encoding)
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        ctx.add_child(ctx.index.connectors, fragment, what)
        self.add_link(ctx, source, entry, what)
        self.add_link(ctx, target, entry, what)

    def insert_uml(
        self, ctx: Context, values: dict[str, Any], kind: str, source: _End, target: _End, what: str
    ) -> None:
        if kind == "Association":
            package = self.package(ctx, target, what)
            # literal ids continue the file's counter in document order, target end first (R2)
            ends = {
                side: ctx.next_literals(2) if values.get(prefix + "card") is not None else []
                for side, prefix in (("dst", "attr_dest"), ("src", "attr_source"))
            }
            association = uml_association(values, ends, encoding=ctx.encoding)
            if values.get("attr_destisnavigable"):
                end = uml_navigable_end(values, ends["dst"], encoding=ctx.encoding)
                ctx.add_child(self.holder(ctx, source, what), end, what)
            ctx.add_child(package, association, what)
        elif kind == "Generalization":
            ctx.add_child(self.holder(ctx, source, what), uml_generalization(values, encoding=ctx.encoding), what)
        elif kind == "Dependency":
            ctx.add_child(self.package(ctx, source, what), uml_dependency(values, encoding=ctx.encoding), what)
        else:
            note, _ = self.note(ctx, source, target)
            note_ref = Ref("t_object", note.record.key)
            ctx.add_child(note.uml, annotated_element(values, note=note_ref, encoding=ctx.encoding), what)

    # deletes

    def delete(self, ctx: Context, record: Record) -> None:
        what = f"delete t_connector {key_str(record.key)}"
        kind = record.values.get("attr_connector_type")
        if kind not in _CONNECTOR_KINDS:
            raise Refused(f"deleting a connector of type {kind} is not observed in EA")
        me = Ref("t_connector", record.key)
        kept = [
            f"t_connectortag {key_str(t.key)}"
            for t in ctx.records.records("t_connectortag")
            if t.values.get("attr_elementid") == me and ("t_connectortag", t.key) not in ctx.deleted
        ]
        kept += [
            f"t_xref {key_str(x.key)}"
            for x in ctx.records.records("t_xref")
            if x.values.get("attr_client") == record.key and ("t_xref", x.key) not in ctx.deleted
        ]
        if kept:
            raise Refused(f"its {', '.join(kept)} must be deleted with it (EA writes them inside it)")
        own = xmi_id(record.key)
        ext = ctx.index.ext_connectors.get(own)
        if ext is None:
            raise Refused("it has no EXT connector in this export")
        for index in self.uml_fragments(ctx, record, kind, own):
            ctx.remove(index, what)
        ctx.remove(ext, what)
        for entry in ctx.index.links.get(own, []):
            self.remove_link(ctx, entry, what)
        for i in ctx.apps(own):
            if ctx.doc.tags[i].name.startswith(CUSTOM + ":"):
                ctx.remove_app(i, what)
            else:
                ctx.remove(i, what)
        for link in ctx.index.diagram_objects.get(own, []):
            ctx.remove(link, what)

    def uml_fragments(self, ctx: Context, record: Record, kind: str, own: str) -> list[int]:
        """The connector's UML elements: an association and its ends held by a class, a generalization, a
        dependency, or a NoteLink's ``annotatedElement``."""
        expected = {
            "Association": "packagedElement",
            "Generalization": "generalization",
            "Dependency": "packagedElement",
        }
        if kind in expected:
            uml = ctx.index.uml.get(own)
            if uml is None or ctx.doc.tags[uml].name != expected[kind]:
                raise Refused(f"it has no UML {expected[kind]} in this export")
            found = [uml]
            if kind == "Association":
                for side in ("src", "dst"):
                    end = ctx.index.uml.get(f"EAID_{side}{own[7:]}")
                    if end is not None and ctx.doc.tags[end].parent != uml:
                        found.append(end)  # a navigable end, held by a class
            return found
        source = self.end_record(ctx, record.values, "attr_start_object_id")
        target = self.end_record(ctx, record.values, "attr_end_object_id")
        note, other = self.note(ctx, source, target)
        found = [i for i in ctx.kids(note.uml, "annotatedElement") if ctx.get(i, "xmi:idref") == other.own]
        if len(found) != 1:
            raise Refused(f"{len(found)} <annotatedElement> of {other.own} in its note's ownedComment, expected 1")
        return found

    def end_record(self, ctx: Context, values: dict[str, Any], column: str) -> _End:
        """An existing end as the file has it, whatever this change set does to it."""
        ref = values.get(column)
        if not isinstance(ref, Ref) or ctx.records.get("t_object", ref.key) is None:
            raise Refused(f"its {column} {ref!r} is no t_object of this export")
        own = xmi_id(ref.key)
        return _End(ctx.records.get("t_object", ref.key), own, -1, ctx.index.uml.get(own, -1), 0)

    # reconnects

    def update(self, ctx: Context, update: Update, record: Record) -> None:
        if not any(end[0] in update.changes for end in _ENDS):
            return
        if record.key in ctx.reconnected or ("t_connector", record.key) in ctx.deleted:
            return  # planned once, from all its updates; a deleted connector goes whole
        ctx.reconnected.add(record.key)
        moved = [end for end in _ENDS if end[0] in ctx.changes_of("t_connector", record.key)]
        what = f"reconnect t_connector {key_str(record.key)}"
        kind = record.values.get("attr_connector_type")
        if kind not in _RECONNECT_KINDS:
            raise Refused(f"reconnecting a connector of type {kind} is not evidenced")
        old = record.values
        new = {**old, **{column: change[1] for column, change in ctx.changes_of("t_connector", record.key).items()}}
        own = xmi_id(record.key)
        ext = ctx.index.ext_connectors.get(own)
        if ext is None:
            raise Refused("it has no EXT connector in this export")
        ends = {column: self.end(ctx, new, column, side) for column, side, _, _ in _ENDS}
        olds = {column: self.end_record(ctx, old, column) for column, _, _, _ in _ENDS}
        changed = {column for column, *_ in moved if ends[column].own != olds[column].own}
        for column, side, _, _ in moved:
            self.reconnect_ext(ctx, ext, side, ends[column], what)
        self.reconnect_uml(ctx, record, kind, own, ends, changed, what)
        self.reconnect_links(ctx, own, ends, new, what)
        self.reconnect_diagrams(ctx, own, ends, changed, what)
        ctx.handled.update(("t_connector", record.key, column) for column, *_ in moved)

    def reconnect_ext(self, ctx: Context, ext: int, side: str, end: _End, what: str) -> None:
        """F26: the EXT end's ``xmi:idref`` and its ``model`` (``ea_localid``, ``type``, ``name``)."""
        holder = ctx.child(ext, side)
        model = ctx.child(holder, "model") if holder is not None else None
        if holder is None or model is None:
            raise Refused(f"its EXT connector has no single <{side}> with a <model>")
        ctx.set_attr(holder, "xmi:idref", end.own, what)
        ctx.set_attr(model, "ea_localid", str(end.localid), what)
        ctx.set_attr(model, "type", end.record.values.get("attr_object_type"), what, after=("ea_localid",))
        ctx.set_attr(model, "name", end.record.values.get("attr_name"), what, after=("ea_localid", "type"))

    def reconnect_uml(
        self,
        ctx: Context,
        record: Record,
        kind: str,
        own: str,
        ends: dict[str, _End],
        changed: set[str],
        what: str,
    ) -> None:
        source, target = ends["attr_start_object_id"], ends["attr_end_object_id"]
        uml = self.uml_fragments(ctx, record, kind, own)[0]
        # (element, attribute) -> new value, and element -> its new parent
        values: dict[tuple[int, str], str] = {}
        moves: dict[int, int] = {}
        if kind == "Association":
            for column, _, side, _ in _ENDS:
                end = ctx.index.uml.get(f"EAID_{side}{own[7:]}")
                type_ = ctx.child(end, "type") if end is not None else None
                if type_ is None:
                    raise Refused(f"its UML {side} end has no single <type>")
                if column in changed:
                    values[type_, "xmi:idref"] = ends[column].own
                if ctx.doc.tags[end].parent != uml:
                    # a navigable end, held by the class at the other end: it moves with that end
                    other = "attr_end_object_id" if column == "attr_start_object_id" else "attr_start_object_id"
                    if other in changed:
                        moves[end] = self.holder(ctx, ends[other], what)
            if "attr_end_object_id" in changed:
                package = self.package(ctx, target, what)
                if package != ctx.doc.tags[uml].parent:
                    moves[uml] = package
        elif kind == "Generalization":
            if "attr_end_object_id" in changed:
                values[uml, "general"] = target.own
            if "attr_start_object_id" in changed:
                moves[uml] = self.holder(ctx, source, what)
        else:
            if "attr_end_object_id" in changed:
                values[uml, "supplier"] = target.own
            if "attr_start_object_id" in changed:
                values[uml, "client"] = source.own
                package = self.package(ctx, source, what)
                if package != ctx.doc.tags[uml].parent:
                    moves[uml] = package
        if moves:
            located = [c for c in _UML_COLUMNS if c in ctx.changes_of("t_connector", record.key)]
            if located:
                raise Refused(f"the reconnect moves its UML fragment: change its {', '.join(located)} separately")
        for index, parent in moves.items():
            inside = {k: v for k, v in values.items() if self.within(ctx, k[0], index)}
            ctx.move(index, parent, inside, what)
            for k in inside:
                del values[k]
        for (index, name), value in values.items():
            ctx.set_attr(index, name, value, what)

    @staticmethod
    def within(ctx: Context, index: int, ancestor: int) -> bool:
        tags = ctx.doc.tags
        return tags[ancestor].start <= tags[index].start and tags[index].close_end <= tags[ancestor].close_end

    def reconnect_links(self, ctx: Context, own: str, ends: dict[str, _End], new: dict[str, Any], what: str) -> None:
        """The ``links`` entries: each end element keeps (rewritten) or gains one, an old end's goes."""
        source, target = ends["attr_start_object_id"], ends["attr_end_object_id"]
        wanted = Counter([source.own, target.own])
        by_own = {source.own: source, target.own: target}
        for entry in ctx.index.links.get(own, []):
            links = ctx.doc.tags[entry].parent
            element = ctx.doc.tags[links].parent if links is not None else None
            holder = ctx.get(element, "xmi:idref") if element is not None else None
            if holder is not None and wanted[holder] > 0:
                wanted[holder] -= 1
                ctx.set_attr(entry, "start", source.own, what)
                ctx.set_attr(entry, "end", target.own, what)
            else:
                self.remove_link(ctx, entry, what)
        entry_text = links_entry(new, encoding=ctx.encoding)
        for holder, count in wanted.items():
            for _ in range(count):
                self.add_link(ctx, by_own[holder], entry_text, what)

    def reconnect_diagrams(self, ctx: Context, own: str, ends: dict[str, _End], changed: set[str], what: str) -> None:
        """R4 (F4): a diagram link stays only where both new ends are shown, naming a moved end's diagram object."""
        for link in ctx.index.diagram_objects.get(own, []):
            elements = ctx.doc.tags[link].parent
            shown = {}
            for column, end in ends.items():
                objects = [i for i in ctx.index.diagram_objects.get(end.own, []) if ctx.doc.tags[i].parent == elements]
                shown[column] = objects[0] if objects else None
            if None in shown.values():
                ctx.remove(link, what)
                continue
            style = ctx.get(link, "style") or ""
            for column, _, _, key in _ENDS:
                if column not in changed:
                    continue
                duid = _DUID.search(ctx.get(shown[column], "style") or "")
                if duid is None or not duid.group(1):
                    style = None
                    break
                style = re.sub(rf"(?<![A-Za-z]){key}=[^;]*", f"{key}={duid.group(1)}", style)
            if style is None:
                ctx.remove(link, what)  # without its end's DUID the link cannot name it (as eaedit's reconnect)
            elif style != (ctx.get(link, "style") or ""):
                ctx.set_attr(link, "style", style, what)

    def finish(self, ctx: Context) -> list[str]:
        """A ``links`` list left with no entry is removed: EA writes none for an element without connectors."""
        for parent in sorted(ctx.link_lists):
            if ctx.inserts_into(parent):
                continue
            if all(ctx.is_removed(i) for i in ctx.kids(parent)):
                ctx.remove(parent, f"<links> left empty at offset {ctx.doc.tags[parent].start}")
        return []


_TAGS = _Tags()
_STEREO = _Stereotypes()
HANDLERS: dict[str, Handler] = {
    "t_objectproperties": _TAGS,
    "t_attributetag": _TAGS,
    "t_connectortag": _TAGS,
    "t_xref": _STEREO,
    "t_attribute": _Attributes(),
    "t_connector": _Connectors(),
}
#: updaters of a table besides its handler: the owners' Stereotype column
UPDATERS: dict[str, tuple[Updater, ...]] = {
    "t_object": (_STEREO,),
    "t_attribute": (_STEREO,),
    "t_connector": (_STEREO,),
}


def _unsupported(verb: str, table: str, key: Key, observed: frozenset[str]) -> str:
    into = "into" if verb == "insert" else "from"
    if table in observed:
        return f"cannot {verb} {table} {key_str(key)} {into} XMI (structural: stage 4, not yet written)"
    return f"cannot {verb} {table} {key_str(key)} {into} XMI: not observed in EA"


def plan_structure(
    doc: XmiDocument, index: XmiIndex, records: RecordSet, changes: ChangeSet, encoding: str
) -> StructurePlan:
    """The text edits for ``changes``' inserts, deletes and structural updates, or the reasons they are refused
    (one per record). Updates the planner does not take are left to the value path."""
    ctx = Context(doc, index, records, changes, encoding)
    refusals: list[str] = []

    def attempt(what: str, step) -> None:
        try:
            step()
        except (Refused, XmiPatchError) as exc:
            refusals.append(f"{what}: {exc}")

    for insert in changes.inserts:
        record = insert.record
        handler = HANDLERS.get(record.table)
        if handler is None:
            refusals.append(_unsupported("insert", record.table, record.key, OBSERVED_INSERTS))
            continue
        attempt(f"cannot insert {record.table} {key_str(record.key)} into XMI", lambda: handler.insert(ctx, record))
    for delete in changes.deletes:
        handler = HANDLERS.get(delete.table)
        if handler is None:
            refusals.append(_unsupported("delete", delete.table, delete.key, OBSERVED_DELETES))
            continue
        old = records.get(delete.table, delete.key)
        what = f"cannot delete {delete.table} {key_str(delete.key)} from XMI"
        if old is None:
            refusals.append(f"{what}: no such record in this export")
            continue
        attempt(what, lambda: handler.delete(ctx, old))
    for update in changes.updates:
        old = records.get(update.table, update.key)
        if old is None:
            continue
        handler = HANDLERS.get(update.table)
        updaters = ([handler] if handler is not None else []) + list(UPDATERS.get(update.table, ()))
        for updater in updaters:
            attempt(f"{update.table} {key_str(update.key)}", lambda: updater.update(ctx, update, old))
    finishers = {id(h): h for h in [*HANDLERS.values(), *(u for us in UPDATERS.values() for u in us)]}
    for finisher in finishers.values():
        finish = getattr(finisher, "finish", None)
        if finish is not None:
            refusals += finish(ctx)
    refusals += ctx.finish()
    return StructurePlan(ctx.edits, refusals, ctx.handled, ctx.unheld)
