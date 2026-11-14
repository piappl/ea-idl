"""Structural planning: the whole-element text edits that insert and delete records in an XMI export.

``plan_structure`` turns a change set's inserts and deletes (and the updates EA writes structurally, such as a
tag value set from empty) into ``TextEdit``s against one document, placing every copy EA writes for that
edit (probe 4), or refuses the record with a reason naming it. Each table has a ``Handler`` in ``HANDLERS``;
a table without one is refused. The planner keeps the copies that are no records consistent:

- profile applications (APPs) ``<prefix:NAME base_Meta="owner" …/>`` after the packages in ``uml:Model``;
- thecustomprofile's ``uml:Stereotype`` + ``uml:Extension`` pair (PROFILE) for each NAME and metaclass in use:
  added with the first APP of that NAME and metaclass, removed with the last (F6, F7).

New children of one parent are inserted together (EA order is not kept: ruling R1, appended).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

from eacore.changes import ChangeSet, Update
from eacore.records import Key, Record, RecordSet, Ref, key_str
from eacore.xmi.codec import decode_attr, note_to_xmi
from eacore.xmi.document import XmiDocument
from eacore.xmi.edits import TextEdit, XmiPatchError, insert_child, remove_element
from eacore.xmi.fragments import app, ext_tag, profile_stereotype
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


class Refused(Exception):
    """A record's change cannot be written: the message is the reason."""


class Handler(Protocol):
    def insert(self, ctx: Context, record: Record) -> None: ...
    def delete(self, ctx: Context, record: Record) -> None: ...
    def update(self, ctx: Context, update: Update, record: Record) -> None:
        """Plan the update if EA writes it structurally (adding its columns to ``ctx.handled``); otherwise do
        nothing and leave it to the value path."""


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
        self.inserted = {(i.record.table, i.record.key) for i in changes.inserts}
        self.deleted = {(d.table, d.key) for d in changes.deletes}
        self._children: dict[int, list[int]] = {}
        for tag in doc.tags:
            if tag.parent is not None:
                self._children.setdefault(tag.parent, []).append(tag.index)
        #: fragments to insert, by parent tag index, in planning order
        self._inserts: dict[int, list[tuple[str, str]]] = {}
        self._removed: set[int] = set()
        #: APPs of thecustomprofile added and removed, by (NAME, metaclass), and the PROFILE stereotype's kind
        self._apps_added: Counter[tuple[str, str]] = Counter()
        self._apps_removed: Counter[tuple[str, str]] = Counter()
        self._profile_tag: dict[tuple[str, str], bool] = {}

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

    def meta(self, app_index: int) -> str:
        bases = [n for n in self.doc.tags[app_index].attrs if n.startswith("base_")]
        if len(bases) != 1:
            raise Refused(f"<{self.doc.tags[app_index].name}> has {len(bases)} base_ attributes")
        return bases[0][len("base_") :]

    # planning

    def add_child(self, parent: int, fragment: str, what: str) -> None:
        self._inserts.setdefault(parent, []).append((fragment, what))

    def remove(self, index: int, what: str) -> None:
        if index in self._removed:
            return
        self._removed.add(index)
        self.edits.append(remove_element(self.doc, index, what))

    def replace(self, index: int, fragment: str, what: str) -> None:
        """Replace a one-line, self-closing element with ``fragment`` (one line)."""
        tag = self.doc.tags[index]
        if not tag.self_closing or "\n" in fragment:
            raise Refused(f"<{tag.name}> is not one self-closing element to rewrite")
        self.edits.append(TextEdit(tag.start, tag.close_end, fragment, what))

    def add_app(self, name: str, meta: str, owner_id: str, attrs: dict[str, str], *, tag: bool, what: str) -> None:
        """A thecustomprofile APP, with its PROFILE stereotype if none is in use for ``name`` and ``meta``."""
        self.add_child(self.index.uml_model, app(CUSTOM, name, meta, owner_id, attrs, encoding=self.encoding), what)
        self._apps_added[name, meta] += 1
        self._profile_tag.setdefault((name, meta), tag)

    def remove_app(self, index: int, what: str) -> None:
        prefix, _, name = self.doc.tags[index].name.partition(":")
        meta = self.meta(index)
        self.remove(index, what)
        if prefix == CUSTOM:
            self._apps_removed[name, meta] += 1

    def finish(self) -> list[str]:
        """PROFILE upkeep and the batched inserts; the reasons they cannot be placed."""
        reasons: list[str] = []
        in_use = Counter()
        for indexes in self.index.apps.values():
            for i in indexes:
                prefix, _, name = self.doc.tags[i].name.partition(":")
                if prefix == CUSTOM:
                    try:
                        in_use[name, self.meta(i)] += 1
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
        for parent, entries in self._inserts.items():
            what = "; ".join(w for _, w in entries)
            try:
                self.edits.append(insert_child(self.doc, parent, "\n".join(f for f, _ in entries), what))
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
    ext: int  # the EXT element, attribute or connector
    tags: int  # its ``tags`` child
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


_TAGS = _Tags()
HANDLERS: dict[str, Handler] = {"t_objectproperties": _TAGS, "t_attributetag": _TAGS, "t_connectortag": _TAGS}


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
        handler = HANDLERS.get(update.table)
        old = records.get(update.table, update.key)
        if handler is None or old is None:
            continue
        attempt(f"{update.table} {key_str(update.key)}", lambda: handler.update(ctx, update, old))
    refusals += ctx.finish()
    return StructurePlan(ctx.edits, refusals, ctx.handled)
