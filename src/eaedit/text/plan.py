"""Text -> plan: the eaedit operations that make the model read as an edited package or diagram text.

The planner compares the parsed text (``TextModel``) with the text items the model renders as now (the renderer's
own items, built from one read index), item by item, and plans only what differs; so a text read back unchanged
plans nothing, and the data the notation leaves out stays as it is ("Planner invariants" in
``eaedit.text.notation``). It changes nothing itself: ``batch_ops`` puts the items' operations in the order one
``batch`` operation runs them.

Matching: a text class or typedef is the model's item of the same name in the same package (the section's). Of the
rest, a model item the text leaves out and a new text item at the same position (else the only one of each) are
proposed as a rename (``flip``: its id; flipped, the text item is created and the model item left alone). A model
item the text leaves out is left alone; only ``del X`` deletes. Attributes and literals pair the same way within
their class, by position (flipped: delete + add); one the text leaves out is deleted; the moves into text order come
last, in one item per class. A class rename also offers to retype the attributes typed by its old name as text alone
(item flip id ``retype:<guid>``, on unless flipped); eaedit itself follows the ones typed by classifier.

Types and bases resolve as the notation says, against the model as the plan leaves it (a class the text renames or
creates is found by its new name), and only to classifiers (``CLASSIFIERS``). Only a changed type text is resolved
again; one that names no element and no attribute's type text is kept as text with a warning, quoted in summaries.

Conflicts: ``base_version`` (``fingerprints`` of the items the text was rendered from) tells what the text changed.
A text item equal to its loaded version is not planned at all, whatever the model did since; one changed in the text
whose model item changed since (or appeared, disappeared or was renamed) is a conflict, planned as nothing; so is a
rename in the text of a class changed in the model since.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Literal

from eacore.backends import XmiBackend
from eacore.catalogue import AmbiguousStereotype
from eacore.records import Key, Record, Ref
from eaedit.defaults import new_guid
from eaedit.ops.common import stereotype_tags
from eaedit.ops.elements import in_xmi_file
from eaedit.ops.query import tags_of
from eaedit.resolve import guid_of
from eaedit.text.notation import (
    AttrItem,
    ClassItem,
    DelItem,
    Item,
    LiteralItem,
    Section,
    StubItem,
    TextModel,
    TypedefItem,
    TypeRef,
    multiplicity_source,
    one_line,
    py_str,
    type_source,
    value_source,
)
from eaedit.text.parse import TextError, stub_error
from eaedit.text.render import TYPEDEF_BASE, _Builder, item_text

#: A typedef base typed in the text for a typedef the XMI export has (its ``genlinks`` is not writable there).
XMI_TYPEDEF_BASE = "a typedef's base is not writable in this XMI export: edit it in the repository (.qea) or in EA"
#: The warning when a rename's follow-on leaves a typedef base of the XMI export: old name, typedef.
XMI_TYPEDEF_KEPT = "typedef base {!r} of {} is not writable in this XMI export; it keeps the old name"

#: ``base_version`` key of the package's or diagram's notes.
NOTES_KEY = "#notes"
NONE = "∅"

UNKNOWN_SECTION = 'unknown package section "{}"'
NO_CLASSIFIER = "type '{}' is not a class in the model; kept as plain text"
UNKNOWN_BASE = "unknown-base: '{}' is not a type in the model; kept as text"
OUTSIDE_FOCUS = "{} in {}, outside the session focus – widen the focus to include {} before applying"
NOT_ON_DIAGRAM = "{} exists in {} but is not on this diagram – drag it on, or rename"
CONFLICT = "! {} changed in the model since the text was loaded"

#: What flipping an item does, for the button offering it.
FLIP_SPLIT = "as delete + add"
FLIP_NEW_CLASS = "as new class (old stays)"
FLIP_RENAME = "as rename"
FLIP_OFF = "turn off"
FLIP_ON = "turn on"


@dataclass
class PlanItem:
    kind: Literal["create", "update", "delete", "rename", "place", "conflict"]
    #: GUID of what the item changes (for a create, the GUID it will have); None for the package or diagram itself.
    target: str | None
    summary: str
    #: ``{op, args}`` operations, in the order they run.
    ops: list[dict]
    line: int | None
    #: Id of a rename pairing; passed back in ``flips``, the pair is planned as delete + add.
    flip: str | None = None
    #: How many of ``ops`` must run before any other item's (creating or renaming what others refer to).
    early: int = field(default=0, repr=False, compare=False)
    #: What passing ``flip`` back does (``FLIP_SPLIT`` …), for the button offering it; None without a flip.
    flip_label: str | None = None
    #: For a conflict: the ``base_version`` key of the item refused (a new base keeps its old fingerprint, so
    #: the same edit is refused again); None otherwise.
    base_key: str | None = field(default=None, compare=False)
    #: For a conflict: the text's item that was refused (a ``del`` too), kept in the text shown after the apply;
    #: None for the notes or a conflict found without one.
    text_item: Item | None = field(default=None, repr=False, compare=False)


@dataclass
class PlanResult:
    items: list[PlanItem] = field(default_factory=list)
    #: Apply only when there are none: an item is planned without what an error stopped.
    errors: list[TextError] = field(default_factory=list)
    conflicts: list[PlanItem] = field(default_factory=list)
    #: Not stopping the plan, but worth a look (a type that names no element, e.g. a typo, is kept as text).
    warnings: list[TextError] = field(default_factory=list)


def keep_refused(model: TextModel, text: TextModel, conflicts: list[PlanItem]) -> TextModel:
    """``model`` (the model's text items after an apply) with the refused items as ``text`` has them: what the
    user wrote for those stays, everything else reads as the model does (another actor's changes, applied
    ``del`` lines gone). ``model`` is changed in place and returned."""
    for conflict in conflicts:
        if conflict.base_key == NOTES_KEY:
            model.notes = text.notes
            continue
        if conflict.base_key is None or conflict.text_item is None:
            continue
        section_text, _, name = conflict.base_key.rpartition("/")
        section = next((s for s in model.sections if section_key(s.package) == section_text), None)
        if section is None:
            source = next((s for s in text.sections if section_key(s.package) == section_text), None)
            section = Section(source.package if source is not None else None)
            model.sections.append(section)
        _put(section, name, conflict.text_item, text)
    return model


def _named(item: Item) -> str | None:
    return item.name if isinstance(item, (ClassItem, TypedefItem, DelItem)) else None


def _put(section: Section, name: str, item: Item, text: TextModel) -> None:
    """``item`` in ``section`` in place of the item named ``name``; when there is none, after the item that
    precedes it in ``text`` (else first)."""
    for i, current in enumerate(section.items):
        if _named(current) == name:
            section.items[i] = item
            return
    before: list[str] = []
    for source in text.sections:
        at = next((i for i, x in enumerate(source.items) if x is item), None)
        if at is not None:
            before = [n for n in map(_named, source.items[:at]) if n]
    names = [_named(x) for x in section.items]
    for previous in reversed(before):
        if previous in names:
            section.items.insert(names.index(previous) + 1, item)
            return
    section.items.insert(0, item)


def _rename_pairs(text: list, model: list, model_named: dict, text_names: set) -> dict[int, int]:
    """Members of one class proposed as renames, text position -> model position: of the text members the model
    has no member of that name for and the model members the text leaves out, a pair at the same position; then,
    between the same two members both keep, the only one of each; then the only one of each in the class."""
    free_text = [i for i, member in enumerate(text) if member.name not in model_named]
    free_model = [k for k, member in enumerate(model) if member.name not in text_names]
    pairs: dict[int, int] = {}

    def take(i: int, k: int) -> None:
        pairs[i] = k
        free_text.remove(i)
        free_model.remove(k)

    for i in list(free_text):
        if i in free_model:
            take(i, i)

    def gaps(members: list, kept) -> dict[int, int]:
        """Position -> how many kept members come before it."""
        found, count = {}, 0
        for position, member in enumerate(members):
            if kept(member):
                count += 1
            else:
                found[position] = count
        return found

    text_gap = gaps(text, lambda m: m.name in model_named)
    model_gap = gaps(model, lambda m: m.name in text_names)
    for gap in sorted({text_gap[i] for i in free_text}):
        ts = [i for i in free_text if text_gap[i] == gap]
        ks = [k for k in free_model if model_gap[k] == gap]
        if len(ts) == 1 and len(ks) == 1:
            take(ts[0], ks[0])
    if len(free_text) == 1 and len(free_model) == 1:
        take(free_text[0], free_model[0])
    return pairs


def batch_ops(items: list[PlanItem]) -> list[dict]:
    """The operations of ``items`` as one ``batch`` runs them: every item's early ones first, then the rest."""
    return [op for i in items for op in i.ops[: i.early]] + [op for i in items for op in i.ops[i.early :]]


# --- fingerprints ---


def section_key(section: str | None) -> str:
    return one_line(section or "").strip()


def item_key(section: str | None, name: str) -> str:
    """``base_version`` key of a class or typedef: its section and its name."""
    return f"{section_key(section)}/{name}"


def fingerprint(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8"), digest_size=12).hexdigest()


def fingerprints(model: TextModel) -> dict[str, str]:
    """``base_version`` for a text rendered from ``model``: a fingerprint of each class, typedef and the notes."""
    found = {NOTES_KEY: fingerprint(model.notes or "")}
    for section in model.sections:
        for item in section.items:
            if isinstance(item, (ClassItem, TypedefItem)):
                found[item_key(section.package, item.name)] = fingerprint(item_text(item))
    return found


# --- helpers ---


def _op(op: str, /, **args) -> dict:
    return {"op": op, "args": args}


def _model_notes(notes: str | None) -> str | None:
    """Notes as EA stores them (CRLF line ends); no notes: None."""
    return notes.replace("\n", "\r\n") if notes else None


def _card(lower: str, upper: str) -> str:
    return lower if lower == upper else f"{lower}..{upper}"


def _type_text(ref: TypeRef | None) -> str:
    return NONE if ref is None else type_source(ref)


def _value(value: str | None) -> str:
    return value_source(value)


def _line_error(line: int | None, message: str) -> TextError:
    """An error marking the whole of ``line``."""
    line = line or 1
    return TextError(line, 1, line + 1, 1, message)


def _ref_error(ref: TypeRef | None, line: int | None, message: str) -> TextError:
    """An error marking where the parser read ``ref``, else the whole of ``line``."""
    if ref is not None and ref.line:
        return TextError(ref.line, ref.col, ref.end_line, ref.end_col, message)
    return _line_error(line, message)


def _unset(count: int) -> str:
    return f" ({count} stereotype tags left unset)" if count else ""


#: Element types a type or base may name (an attribute's classifier, a generalization's target).
CLASSIFIERS = frozenset({"Class", "Enumeration", "DataType", "Interface", "PrimitiveType"})


@dataclass
class _Target:
    """An element a type or base may name, as the plan leaves the model."""

    guid: str
    package: Key | None
    name: str
    record: Record | None = None
    #: The text item of an element the plan creates.
    item: Item | None = None


@dataclass
class _Group:
    """The text and model items of one package."""

    package: Key
    section: str  # the key's section text ("" in package text)
    label: str  # the package's dotted path, for summaries
    text: list[Item] = field(default_factory=list)
    model: list[Item] = field(default_factory=list)


@dataclass
class _Pair:
    text: ClassItem | TypedefItem
    model: ClassItem | TypedefItem
    group: _Group
    renamed: bool = False


@dataclass
class _New:
    text: ClassItem | TypedefItem
    group: _Group
    guid: str
    #: A flipped rename: the model class left alone, by name, and the flip id.
    kept: str | None = None
    flip: str | None = None


class _Planner:
    def __init__(
        self, session, scope: str, target: str, base: dict[str, str] | None, flips: set[str], focus: set[Key] | None
    ) -> None:
        if scope not in ("package", "diagram"):
            raise ValueError(f"scope must be package or diagram, not {scope!r}")
        self.session = session
        self.scope = scope
        self.base = base
        self.flips = set(flips)
        self.focus = focus
        self.b = _Builder(session)
        self.names = self.b.names
        self.index = self.b.index
        self.profile = self.b.profile
        kind = "package" if scope == "package" else "diagram"
        self.record = session.working.resolve(session.find(target, kinds=(kind,)))
        self.current = self.b.package(target) if scope == "package" else self.b.diagram(target)
        self.result = PlanResult()
        self.items = self.result.items
        #: Elements the plan renames or deletes: not found by their model name any more.
        self.gone: set[str] = set()
        #: Elements the plan creates or renames, by their new name.
        self.pending: dict[str, list[_Target]] = {}
        #: Rename items awaiting their follow-on note, which needs the rest of the plan (see ``note_followed``).
        self.renames: list[tuple[PlanItem, _Pair]] = []
        self._sections: dict[str, list[Key]] | None = None
        self._shown: set[Key] | None = None
        self._type_texts: set[str] | None = None

    # --- errors and conflicts ---

    def error(self, line: int | None, message: str) -> None:
        self.result.errors.append(_line_error(line, message))

    def conflict(self, group: _Group, name: str, guid: str | None, line: int | None, text_item: Item) -> None:
        """Refuse ``text_item``, the text's version of the model's ``name`` (changed in the model since)."""
        item = PlanItem(
            "conflict",
            guid,
            CONFLICT.format(name),
            [],
            line,
            base_key=item_key(group.section, name),
            text_item=text_item,
        )
        self.result.conflicts.append(item)

    def add(self, kind, target, summary, ops, line, flip=None, early=0, flip_label=None) -> None:
        self.items.append(PlanItem(kind, target, summary, ops, line, flip, early, flip_label))

    def changed_in_model(self, group: _Group, item: Item) -> bool:
        """Whether the model's ``item`` differs from the version the text was loaded from (only with a base)."""
        if self.base is None:
            return False
        return self.base.get(item_key(group.section, item.name)) != fingerprint(item_text(item))

    def unchanged_in_text(self, group: _Group, item: Item) -> bool:
        if self.base is None:
            return False
        return self.base.get(item_key(group.section, item.name)) == fingerprint(item_text(item))

    # --- packages and sections ---

    def package_guid(self, key: Key) -> str:
        return guid_of(self.session.working.get("t_package", key))

    def sections(self) -> dict[str, list[Key]]:
        """Packages by their section text, normalised as a marker is read."""
        if self._sections is None:
            by_section: dict[str, list[Key]] = {}
            by_path: dict[str, list[Key]] = {}
            for children in self.index.children_packages.values():
                for p in children:
                    by_section.setdefault(section_key(self.names.section(p.key)), []).append(p.key)
                    by_path.setdefault(section_key(".".join(self.names.path(p.key))), []).append(p.key)
            self._sections = {**by_path, **by_section}
        return self._sections

    def groups(self, model: TextModel) -> list[_Group]:
        groups: dict[Key, _Group] = {}
        own = self.record.key if self.scope == "package" else self.package_of_diagram()

        def group(key: Key) -> _Group:
            if key not in groups:
                section = "" if self.scope == "package" else section_key(self.names.section(key))
                groups[key] = _Group(key, section, self.names.section(key))
            return groups[key]

        if self.scope == "package":
            group(own).model = list(self.current.sections[0].items)
        else:
            for section in self.current.sections:
                keys = self.sections().get(section_key(section.package), [])
                if len(keys) == 1:
                    group(keys[0]).model = list(section.items)
        for section in model.sections:
            if section.package is None:
                key = own
            elif self.scope == "package":
                self.error(section.line, "section markers belong in diagram text")
                continue
            else:
                keys = self.sections().get(section_key(section.package), [])
                if len(keys) != 1:
                    message = UNKNOWN_SECTION.format(section.package)
                    if keys:
                        message = f'package section "{section.package}" is ambiguous – write the full path'
                    self.error(section.line, message)
                    continue
                key = keys[0]
            group(key).text.extend(section.items)
        return list(groups.values())

    def package_of_diagram(self) -> Key | None:
        package = self.record.values.get("attr_package_id")
        return package.key if isinstance(package, Ref) else None

    def shown(self) -> set[Key]:
        if self._shown is None:
            self._shown = set()
            for obj in self.index.objects_by_diagram.get(Ref("t_diagram", self.record.key), []):
                ref = obj.values.get("attr_object_id")
                if isinstance(ref, Ref):
                    self._shown.add(ref.key)
        return self._shown

    # --- the whole plan ---

    def run(self, model: TextModel) -> PlanResult:
        self.notes(model)
        groups = self.groups(model)
        pairs: list[_Pair] = []
        news: list[_New] = []
        deletes: list[tuple[DelItem, Item, _Group]] = []
        for group in groups:
            self.match(group, pairs, news, deletes)
        for pair in pairs:
            if pair.renamed:
                self.gone.add(pair.model.guid)
                self.pending.setdefault(pair.text.name, []).append(
                    _Target(pair.model.guid, pair.group.package, pair.text.name, item=pair.text)
                )
        for new in news:
            self.pending.setdefault(new.text.name, []).append(
                _Target(new.guid, new.group.package, new.text.name, item=new.text)
            )
        for _, item, _ in deletes:
            self.gone.add(item.guid)
        # Items in text order, a group at a time; deletions last.
        order = {id(item): n for group in groups for n, item in enumerate(group.text)}
        work = sorted(
            [(order[id(p.text)], p) for p in pairs] + [(order[id(n.text)], n) for n in news], key=lambda w: w[0]
        )
        for _, what in work:
            if isinstance(what, _Pair):
                self.update(what)
            else:
                self.create(what)
        for pair in pairs:
            if pair.renamed:
                self.retype_by_name(pair)
        for d, item, group in deletes:
            self.add(
                "delete",
                item.guid,
                f"− delete class {item.name} from the model",
                [_op("delete_element", el=item.guid)],
                d.line,
            )
        # last: what the rename follows into depends on everything else the plan deletes or retypes
        for item, pair in self.renames:
            self.note_followed(item, pair)
        return self.result

    def notes(self, model: TextModel) -> None:
        if (model.notes or None) == (self.current.notes or None):
            return
        if self.base is not None and self.base.get(NOTES_KEY) == fingerprint(model.notes or ""):
            return  # unchanged in the text
        guid = guid_of(self.record)
        if self.base is not None and self.base.get(NOTES_KEY) != fingerprint(self.current.notes or ""):
            self.result.conflicts.append(
                PlanItem("conflict", guid, CONFLICT.format("notes"), [], 1, base_key=NOTES_KEY)
            )
            return
        if self.scope == "package":
            summary = f"~ package {self.names.section(self.record.key)} notes"
            op = _op("update_package", pkg=guid, notes=_model_notes(model.notes))
        else:
            summary = f"~ diagram {one_line(self.record.values.get('attr_name') or '')} notes"
            op = _op("update_diagram", diagram=guid, notes=_model_notes(model.notes))
        self.add("update", guid, summary, [op], 1)

    # --- matching ---

    def match(self, group: _Group, pairs: list[_Pair], news: list[_New], deletes: list) -> None:
        model_named: dict[str, Item] = {}
        model_stubs: set[str] = set()
        for item in group.model:
            if isinstance(item, StubItem):
                model_stubs.add(item.text)
            elif isinstance(item, (ClassItem, TypedefItem)):
                model_named.setdefault(item.name, item)
        text_named: dict[str, Item] = {}
        dels: list[DelItem] = []
        for item in group.text:
            if isinstance(item, StubItem):
                if item.text not in model_stubs:
                    self.result.errors.append(stub_error(item))
            elif isinstance(item, DelItem):
                dels.append(item)
            elif item.name in text_named:
                self.error(item.line, f"class {item.name} declared twice")
            else:
                text_named[item.name] = item
        deleted: set[str] = set()
        for d in dels:
            target = model_named.get(d.name)
            if d.name in text_named:
                self.error(d.line, f"{d.name} is both declared and deleted")
            elif target is None:
                self.error(d.line, f"del {d.name}: no such class here")
            elif self.changed_in_model(group, target):
                self.conflict(group, d.name, target.guid, d.line, d)
            else:
                deleted.add(d.name)
                deletes.append((d, target, group))

        unmatched: list[tuple[int, Item]] = []
        for position, item in enumerate(group.text):
            if not isinstance(item, (ClassItem, TypedefItem)) or text_named.get(item.name) is not item:
                continue
            if self.unchanged_in_text(group, item):
                continue
            current = model_named.get(item.name)
            if current is None:
                if self.base is not None and item_key(group.section, item.name) in self.base:
                    self.conflict(group, item.name, None, item.line, item)  # gone or renamed in the model since
                elif self.clash(group, item):
                    pass
                else:
                    unmatched.append((position, item))
                continue
            if type(current) is not type(item):
                what = "typedef" if isinstance(current, TypedefItem) else "class"
                self.error(item.line, f"{item.name} is a {what} in the model: delete it and declare it again")
            elif self.changed_in_model(group, current) and item_text(item) != item_text(current):
                # (a text that already reads as the model now does is no conflict: there is nothing to overwrite)
                self.conflict(group, item.name, current.guid, item.line, item)
            else:
                pairs.append(_Pair(item, current, group))

        # Rename pairing: model items the text leaves out (and the text knew), by position, else one of each.
        missing = {
            position: item
            for position, item in enumerate(group.model)
            if isinstance(item, (ClassItem, TypedefItem))
            and item.name not in text_named
            and item.name not in deleted
            and (self.base is None or item_key(group.section, item.name) in self.base)
        }
        paired: list[tuple[Item, Item]] = []
        for position, item in list(unmatched):
            other = missing.get(position)
            if other is not None and type(other) is type(item):
                paired.append((item, other))
                unmatched.remove((position, item))
                del missing[position]
        if len(unmatched) == 1 and len(missing) == 1:
            (position, item), other = unmatched[0], next(iter(missing.values()))
            if type(other) is type(item):
                paired.append((item, other))
                unmatched.clear()
        for item, other in paired:
            if other.guid in self.flips:
                news.append(_New(item, group, new_guid(), kept=other.name, flip=other.guid))
            elif self.changed_in_model(group, other):
                self.conflict(
                    group, other.name, other.guid, item.line, item
                )  # renamed in the text, changed in the model
            else:
                pairs.append(_Pair(item, other, group, renamed=True))
        for _, item in unmatched:
            news.append(_New(item, group, new_guid()))

    def clash(self, group: _Group, item: Item) -> bool:
        """Whether ``item`` (not matched) names an element of its package that the text cannot declare."""
        for element in self.index.elements_by_name.get(item.name, []):
            parent = element.values.get("attr_parentid")
            if self.names.package_of(element) != group.package or (
                isinstance(parent, Ref) and parent.table == "t_object"
            ):
                continue  # in another package, or nested in an element
            if self.scope == "diagram" and element.key not in self.shown():
                self.error(item.line, NOT_ON_DIAGRAM.format(item.name, group.label))
            else:
                kind = element.values.get("attr_object_type") or "element"
                self.error(item.line, f"{item.name} exists in {group.label} as a {kind} the text can't edit – rename")
            return True
        return False

    # --- resolution ---

    def candidates(self, name: str) -> list[_Target]:
        found = [
            _Target(guid_of(r), self.names.package_of(r), name, record=r)
            for r in self.index.elements_by_name.get(name, [])
            if r.values.get("attr_object_type") in CLASSIFIERS and guid_of(r) not in self.gone
        ]
        return found + self.pending.get(name, [])

    def reference(self, target: _Target, package: Key | None) -> str:
        if target.record is not None:
            return self.names.reference(target.record, package)
        return f"{self.names.section(target.package)}.{target.name}"

    def resolve(self, ref: TypeRef, package: Key | None, what: str) -> tuple[_Target | None, str | None]:
        """The element ``ref`` names (None: type text), or an error message."""
        if ref.raw:
            return None, None
        if ref.qualified:
            *path, name = ref.text.split("::")
            found = [c for c in self.candidates(name) if self.names.path(c.package) == tuple(path)]
        else:
            *prefix, name = ref.text.split(".")
            found = self.candidates(name)
            if prefix:
                suffix = tuple(prefix)
                found = [c for c in found if self.names.path(c.package)[-len(suffix) :] == suffix]
                if not found:
                    return None, f'{what}: unknown type "{ref.text}"'
            else:
                found = [c for c in found if c.package == package] or found
        if len(found) > 1:
            refs = [self.reference(c, package) for c in found]
            refs.sort()
            written = " or ".join([", ".join(refs[:-1]), refs[-1]])
            return None, f'{what}: "{ref.text}" is ambiguous – write {written}'
        return (found[0] if found else None), None

    def typing(self, ref: TypeRef, package: Key | None, what: str, line: int) -> tuple[_Target | None, bool]:
        """The element ``ref`` names (None: type text, with a warning where it may be a typo); False after an error."""
        target, problem = self.resolve(ref, package, what)
        if problem:
            self.result.errors.append(_ref_error(ref, line, problem))
            return None, False
        if target is None:
            self.warn_unknown(ref, line)
        return target, True

    def type_texts(self) -> set[str]:
        """Type text the model already uses without naming a classifier: attributes' and typedef bases'."""
        if self._type_texts is None:
            self._type_texts = set(self.index.attributes_by_type_name)
            for elements in self.index.elements_by_name.values():
                for element in elements:
                    found = TYPEDEF_BASE.search(element.values.get("attr_genlinks") or "")
                    if found:
                        self._type_texts.add(found.group(1))
        return self._type_texts

    def known_text(self, ref: TypeRef) -> bool:
        """Whether ``ref``, linked to no classifier, is still worth no warning: quoted, or type text in use."""
        return ref.quoted or ref.text in self.type_texts()

    def warn_unknown(self, ref: TypeRef, line: int, message: str = NO_CLASSIFIER) -> None:
        """A warning for a bare type that names no classifier and no type text the model uses: a typo, likely."""
        if not self.known_text(ref):
            self.result.warnings.append(_ref_error(ref, line, message.format(ref.text)))

    def warn_typedef_base(self, ref: TypeRef | None, package: Key | None, line: int) -> None:
        """The typo warning for a typedef's base (raw text in ``genlinks``, never linked) that names no classifier."""
        if ref is None or self.known_text(ref):
            return
        target, problem = self.resolve(ref, package, "")
        if target is None and problem is None:
            self.warn_unknown(ref, line, UNKNOWN_BASE)

    def outside_focus(self, packages, line: int | None, what: str) -> None:
        """A warning when ``packages`` (keys) reach outside the session's focus: apply would be refused there."""
        if self.focus is None:
            return
        outside = sorted({self.names.section(p) for p in packages if p is not None and p not in self.focus})
        if outside:
            listed = ", ".join(outside)
            self.result.warnings.append(_line_error(line, OUTSIDE_FOCUS.format(what, listed, listed)))

    # --- stereotypes and kinds ---

    def fq(self, name: str) -> str:
        """A stereotype as written, by the name the catalogues know it by (to compare short and full names)."""
        try:
            found = self.session.catalogues.lookup(name)
        except AmbiguousStereotype:
            return name
        return found or name

    def record_of(self, guid: str, kinds=("element",)) -> Record:
        return self.session.working.resolve(self.session.find(guid, kinds=kinds))

    def kind_of(self, target: _Target) -> str | None:
        if target.record is not None:
            found = self.b.kind(self.b.entries(target.record))
            return found[1] if found else None
        if isinstance(target.item, ClassItem) and target.item.kind_word:
            return self.profile.kind_words.get(target.item.kind_word)
        if isinstance(target.item, TypedefItem):
            return self.typedef_stereotype()
        return None

    def typedef_stereotype(self) -> str | None:
        return self.profile.typedef_stereotypes[0] if self.profile.typedef_stereotypes else None

    def word(self, fqname: str | None) -> str:
        if fqname is None:
            return NONE
        return self.b.word_of.get(fqname, fqname.rpartition("::")[2])

    def bases(self, item: ClassItem, package: Key) -> list[_Target] | None:
        """The elements ``item``'s bases name; None after an error."""
        found = []
        for base in item.bases:
            target, problem = self.resolve(base, package, item.name)
            if problem or target is None:
                message = problem or f'{item.name}: unknown base "{base.text}"'
                self.result.errors.append(_ref_error(base, item.line, message))
                return None
            found.append(target)
        return found

    def text_kind(self, item: ClassItem, bases: list[_Target], current: str | None) -> str | None:
        """The kind stereotype a text class has: its kind word's, else one inherited from a base (the current one
        where a base has it)."""
        if item.kind_word:
            return self.profile.kind_words.get(item.kind_word)
        inherited = [k for k in (self.kind_of(b) for b in bases) if k is not None]
        if current in inherited:
            return current
        return inherited[0] if inherited else None

    def is_enum(self, item: ClassItem, kind: str | None) -> bool:
        return item.element_type == "Enumeration" or (kind is not None and kind in self.profile.enum_stereotypes)

    # --- updates ---

    def update(self, pair: _Pair) -> None:
        t, m, group = pair.text, pair.model, pair.group
        g = m.guid
        if pair.renamed:
            summary = f"~ rename {m.name} → {t.name}"
            self.add(
                "rename",
                g,
                summary,
                [_op("update_element", el=g, name=t.name)],
                t.line,
                flip=g,
                early=1,
                flip_label=FLIP_NEW_CLASS,
            )
            self.renames.append((self.items[-1], pair))
        elif item_text(t) == item_text(m):
            return
        name = t.name
        record = self.record_of(g)
        if isinstance(t, TypedefItem):
            self.typedef_base(t, m, record)
        else:
            if t.element_type != m.element_type:
                self.error(t.line, f"{name}: the element type ({m.element_type}) can't be changed in text")
                return
            for stub in t.stubs:
                if stub.text not in {s.text for s in m.stubs}:
                    self.result.errors.append(stub_error(stub))
            entries = self.b.entries(record)
            have = self.b.kind(entries)
            have_fq = have[1] if have else None
            kind = have_fq
            if t.kind_word != m.kind_word or t.bases != m.bases:
                bases = self.bases(t, group.package)
                if bases is None:
                    return
                kind = self.text_kind(t, bases, have_fq)
                if kind != have_fq:
                    self.kind(t, g, record, have and entries[have[0]], kind)
                if t.bases != m.bases:
                    self.generalizations(t, m, g, record, bases)
            enum = self.is_enum(t, kind)
            if not self.members_valid(t, enum):
                return
        self.stereotypes(name, g, t.line, m.stereotypes, t.stereotypes, t.tags, record)
        self.tags(name, g, t.line, record, m.tags, t.tags)
        if t.notes != m.notes:
            self.add("update", g, f"~ {name} notes", [_op("update_element", el=g, notes=_model_notes(t.notes))], t.line)
        if isinstance(t, ClassItem):
            self.members(t, m, g, group.package)

    def note_followed(self, item: PlanItem, pair: _Pair) -> None:
        """Say on rename ``item`` which attributes (and operations) the rename follows into, and warn where that
        leaves the focus. Done after the whole plan is made: the attributes the plan itself deletes or retypes do not
        count."""
        followed = self.rename_followed(pair.model.guid, pair.text.name)
        operations = self.operations_followed(pair.model.guid, pair.text.name)
        if not followed and not any(operations.values()):
            return
        owners = [*followed, *(owner for found in operations.values() for owner in found)]
        packages = {self.names.package_of(owner) for owner in owners}
        listed = ", ".join(sorted(self.names.section(p) for p in packages))
        counts = [("attribute(s)", followed), *((f"{w}(s)", found) for w, found in operations.items())]
        typed = ", ".join(f"{len(found)} {word}" for word, found in counts if found)
        item.summary += f" — also sets type text of {typed} in {listed}"
        kinds = " and ".join(
            word for word, found in (("attributes", followed), ("operations", any(operations.values()))) if found
        )
        what = f"rename {pair.model.name} → {pair.text.name} also sets type text of {kinds}"
        self.outside_focus(packages, pair.text.line, what)

    def operations_followed(self, guid: str, name: str) -> dict[str, list[Record]]:
        """The owners of the operations (``"operation"``) and parameters (``"parameter"``) eaedit's rename
        follow-on retypes when element ``guid`` is renamed to ``name``, one per row: those typed by it
        (classifier) whose type text is not ``name`` already and whose owner the plan does not delete. None below
        follow-on level 3, where a rename does not follow into them, and none in an XMI export, whose operations it
        leaves (``type-not-followed``)."""
        found: dict[str, list[Record]] = {"operation": [], "parameter": []}
        if self.session.follow_ons < 3 or isinstance(self.session.backend, XmiBackend):
            return found  # an XMI export's operations are not writable: the rename leaves them (type-not-followed)
        me = Ref("t_object", self.record_of(guid).key)
        deleted = {op["args"]["el"] for item in self.items for op in item.ops if op["op"] == "delete_element"}
        working = self.session.working

        def add(word: str, operation: Record | None) -> None:
            owner = self.b.element(operation.values.get("attr_object_id")) if operation is not None else None
            if owner is not None and guid_of(owner) not in deleted:
                found[word].append(owner)

        for operation in working.records("t_operation"):
            if operation.values.get("attr_classifier") == me and operation.values.get("attr_type") != name:
                add("operation", operation)
        for parameter in working.records("t_operationparams"):
            values = parameter.values
            if values.get("attr_classifier") == me and values.get("attr_type") != name:
                ref = values.get("attr_operationid")
                add("parameter", working.get("t_operation", ref.key) if isinstance(ref, Ref) else None)
        return found

    def handled(self) -> tuple[set[str], set[str]]:
        """``(attributes, elements)`` the plan so far deletes or retypes (``update_attribute`` with a type), and
        the elements it deletes or gives new ``genlinks``."""
        attributes = {
            op["args"]["attr"]
            for item in self.items
            for op in item.ops
            if op["op"] == "delete_attribute" or (op["op"] == "update_attribute" and "type" in op["args"])
        }
        elements = {
            op["args"]["el"]
            for item in self.items
            for op in item.ops
            if op["op"] == "delete_element" or (op["op"] == "update_element" and "genlinks" in op["args"])
        }
        return attributes, elements

    def rename_followed(self, guid: str, name: str) -> list[Record]:
        """The owners of the attributes eaedit's rename follow-on retypes when element ``guid`` is renamed to
        ``name``, one per attribute: those typed by it (classifier) whose type text is not ``name`` already and
        that the plan does not delete (with their class) or retype itself. None below follow-on level 2, where a
        rename does not follow."""
        if self.session.follow_ons < 2:
            return []
        me = Ref("t_object", self.record_of(guid).key)
        attributes, elements = self.handled()
        owners = []
        for attribute in self.session.working.records("t_attribute"):
            values = attribute.values
            if values.get("attr_classifier") == me and values.get("attr_type") != name:
                owner = self.b.element(values.get("attr_object_id"))
                if owner is not None and guid_of(attribute) not in attributes and guid_of(owner) not in elements:
                    owners.append(owner)
        return owners

    def kind(self, t: ClassItem, g: str, record: Record, entry, new: str | None) -> None:
        old = (entry[1] or entry[0]) if entry else None
        if old and new:
            ops = [_op("replace_stereotype", target=g, old=old, new=new)]
        elif new:
            ops = [_op("add_stereotype", target=g, name=new)]
        else:
            ops = [_op("remove_stereotype", target=g, name=old)]
        unset = self.cleared(g, [new] if new else [], t.tags, record)
        summary = f"~ {t.name} kind {self.word(old)} → {self.word(new)}{_unset(len(unset))}"
        self.add("update", g, summary, ops + unset, t.line)

    def cleared(self, g: str, stereotypes: list[str], text_tags: dict, record: Record | None) -> list[dict]:
        """Unset the tags that applying ``stereotypes`` adds with a default (see ``apply_stereotype``) where the text
        does not give them: the text names every tag that has a value."""
        existing = set(tags_of(self.session, record, self.index)) if record is not None else set()
        names: list[str] = []
        for stereotype in stereotypes:
            try:
                resolved = self.session.catalogues.resolved(stereotype)
            except AmbiguousStereotype:
                continue
            for tag in resolved.tags if resolved is not None else []:
                if tag.default and tag.name not in text_tags and tag.name not in existing and tag.name not in names:
                    names.append(tag.name)
        return [_op("set_tag", target=g, name=n, value=None) for n in names]

    def generalization_links(self, record: Record) -> list[tuple[str, str]]:
        """``(target guid, connector guid)`` of each generalization from ``record``."""
        me = Ref("t_object", record.key)
        found = []
        for c in self.index.connectors_by_end.get(me, []):
            values = c.values
            if values.get("attr_connector_type") == "Generalization" and values.get("attr_start_object_id") == me:
                end = values.get("attr_end_object_id")
                target = self.b.element(end)
                if target is not None:
                    found.append((guid_of(target), guid_of(c)))
        return found

    def generalizations(self, t: ClassItem, m: ClassItem, g: str, record: Record, bases: list[_Target]) -> None:
        current = self.generalization_links(record)
        wanted = [b.guid for b in bases]
        ops = [_op("delete_connector", conn=conn) for target, conn in current if target not in wanted]
        have = {target for target, _ in current}
        seen = set()
        for guid in wanted:
            if guid not in have and guid not in seen:
                ops.append(_op("connect", source=g, target=guid, type="Generalization"))
            seen.add(guid)
        if ops:
            old = ", ".join(type_source(b) for b in m.bases) or NONE
            new = ", ".join(type_source(b) for b in t.bases) or NONE
            self.add("update", g, f"~ {t.name} base {old} → {new}", ops, t.line)

    def typedef_base(self, t: TypedefItem, m: TypedefItem, record: Record) -> None:
        old = m.base.text if m.base is not None else None
        new = t.base.text if t.base is not None else None
        if old == new:
            return
        if new is not None and ";" in new:
            self.error(t.line, f"{t.name}: a typedef's type can't hold ;")
            return
        if in_xmi_file(self.session, record):
            self.error(t.line, f"{t.name}: {XMI_TYPEDEF_BASE}")
            return
        self.warn_typedef_base(t.base, self.names.package_of(record), t.line)
        genlinks = record.values.get("attr_genlinks") or ""
        found = TYPEDEF_BASE.search(genlinks)
        if new is None:
            value = (genlinks[: found.start()] + genlinks[found.end() :]) if found else genlinks
        elif found:
            value = genlinks[: found.start(1)] + new + genlinks[found.end(1) :]
        else:
            value = genlinks + f"Parent={new};"
        summary = f"~ {t.name} base {_type_text(m.base)} → {_type_text(t.base)}"
        self.add("update", m.guid, summary, [_op("update_element", el=m.guid, genlinks=value or None)], t.line)

    def stereotypes(
        self, name: str, g: str, line: int, old: list[str], new: list[str], tags: dict, record: Record
    ) -> None:
        old_fq = {self.fq(s): s for s in old}
        new_fq = {self.fq(s): s for s in new}
        if set(old_fq) == set(new_fq):
            return
        ops = [_op("remove_stereotype", target=g, name=s) for fq, s in old_fq.items() if fq not in new_fq]
        added = [s for fq, s in new_fq.items() if fq not in old_fq]
        ops += [_op("add_stereotype", target=g, name=s) for s in added]
        unset = self.cleared(g, added, tags, record)
        summary = f"~ {name} stereotypes → {', '.join(new) or NONE}{_unset(len(unset))}"
        self.add("update", g, summary, ops + unset, line)

    def tags(self, name: str, g: str, line: int, record: Record | None, old: dict, new: dict) -> None:
        for key, value in new.items():
            if key not in old or old[key] != value:
                op = _op("set_tag", target=g, name=key, value=value)
                self.add("update", g, f"~ {name} tag {key} = {value_source(value, bare_names=False)}", [op], line)
        removed = [key for key in old if key not in new]
        if not removed:
            return
        # A tag the element's stereotypes define stays, unset (EA keeps it); any other is deleted.
        defined = stereotype_tags(self.session, self.b.entries(record)) if record is not None else set()
        for key in removed:
            if key in defined:
                op = _op("set_tag", target=g, name=key, value=None)
            else:
                op = _op("delete_tag", target=g, name=key)
            self.add("update", g, f"~ {name} tag {key} = (removed)", [op], line)

    # --- members ---

    def members_valid(self, t: ClassItem, enum: bool) -> bool:
        ok = True
        if not enum:
            for lit in t.literals:
                self.error(lit.line, f"{t.name}.{lit.name}: enum literal in a class that is not an enum")
                ok = False
        else:
            for a in t.attributes:
                self.error(a.line, f"{t.name}.{a.name}: attribute in enum {t.name} – write the literal bare")
                ok = False
        seen: set[str] = set()
        for member in [*t.attributes, *t.literals]:
            if member.name in seen:
                self.error(member.line, f"{t.name}.{member.name} declared twice")
                ok = False
            seen.add(member.name)
        return ok

    def members(self, t: ClassItem, m: ClassItem | None, g: str, package: Key) -> None:
        text = list(t.literals or t.attributes)
        model = list(m.literals or m.attributes) if m is not None else []
        if text and model and type(text[0]) is not type(model[0]):
            self.error(t.line, f"{t.name}: change its kind between enum and class with no members, then add them")
            return
        model_named = {member.name: member for member in model}
        text_names = {member.name for member in text}
        unmatched_model = {i: member for i, member in enumerate(model) if member.name not in text_names}
        currents: list[AttrItem | LiteralItem | None] = [model_named.get(member.name) for member in text]
        renames: set[int] = set()
        #: Flipped renames: text position -> flip id, on both the deletion and the addition.
        flipped: dict[int, str] = {}
        flip_of: dict[str, str] = {}
        for i, k in _rename_pairs(text, model, model_named, text_names).items():
            other = unmatched_model[k]
            if other.guid in self.flips:
                flipped[i] = flip_of[other.guid] = other.guid
            else:
                renames.add(i)
                del unmatched_model[k]
                currents[i] = other
        matched = list(zip(text, currents))

        # Renames, changes, deletions, additions; then the moves into text order, against the final membership.
        for i, (member, current) in enumerate(matched):
            if i in renames:
                summary = f"~ {t.name}.{current.name} → {t.name}.{member.name}"
                ops = [_op("update_attribute", attr=current.guid, name=member.name)]
                self.add("rename", current.guid, summary, ops, member.line, flip=current.guid, flip_label=FLIP_SPLIT)
        for member, current in matched:
            if current is not None:
                self.member(t.name, member, current, package)
        for current in unmatched_model.values():
            ops = [_op("delete_attribute", attr=current.guid)]
            flip = flip_of.get(current.guid)
            label = FLIP_RENAME if flip else None
            self.add("delete", current.guid, f"− {t.name}.{current.name}", ops, t.line, flip=flip, flip_label=label)
        deleted = {c.guid for c in unmatched_model.values()}
        order = [current.guid for current in model if current.guid not in deleted]
        wanted: list[str] = []
        for i, (member, current) in enumerate(matched):
            if current is not None:
                wanted.append(current.guid)
                continue
            added = self.new_member(t.name, g, member, package)
            if added is None:
                continue
            ops, guid, summary = added
            wanted.append(guid)
            order.append(guid)
            flip = flipped.get(i)
            self.add("create", guid, summary, ops, member.line, flip=flip, flip_label=FLIP_RENAME if flip else None)
        moves = []
        for position, guid in enumerate(wanted):
            if order[position] != guid:
                order.remove(guid)
                order.insert(position, guid)
                moves.append(_op("move_attribute", attr=guid, position=position))
        if moves:
            self.add("update", g, f"~ {t.name} attribute order", moves, t.line)

    def new_member(self, owner: str, g: str, member: AttrItem | LiteralItem, package: Key):
        """``(ops, guid, summary)`` adding ``member`` to element ``g``; None after an error."""
        guid = new_guid()
        args: dict = {"el": g, "name": member.name}
        if isinstance(member, LiteralItem):
            if member.value is not None:
                args["default"] = member.value
            if member.notes:
                args["notes"] = _model_notes(member.notes)
            value = f" = {value_source(member.value)}" if member.value is not None else ""
            return [_op("add_attribute", **args, guid=guid)], guid, f"+ {owner}.{member.name}{value}"
        shown = type_source(member.type)
        if member.type is not None:
            target, usable = self.typing(member.type, package, f"{owner}.{member.name}", member.line)
            if not usable:
                return None
            args["type"] = target.guid if target is not None else member.type.text
            shown = self.type_shown(member.type, target)
        if (member.lower, member.upper) != ("1", "1"):
            args["lower"], args["upper"] = member.lower, member.upper
        if member.default is not None:
            args["default"] = member.default
        if member.stereotypes:
            args["stereotype"] = member.stereotypes[0]
        if member.notes:
            args["notes"] = _model_notes(member.notes)
        ops = [_op("add_attribute", **args, guid=guid)]
        ops += [_op("add_stereotype", target=guid, name=s) for s in member.stereotypes[1:]]
        unset = self.cleared(guid, member.stereotypes, member.tags, None)
        ops += unset + [_op("set_tag", target=guid, name=k, value=v) for k, v in member.tags.items()]
        annotation = multiplicity_source(shown, member.lower, member.upper)
        summary = f"+ {owner}.{member.name}: {annotation}" + (" ¶" if member.notes else "") + _unset(len(unset))
        return ops, guid, summary

    def type_shown(self, ref: TypeRef | None, target: _Target | None) -> str:
        """A type for a summary: quoted where it names no element and no attribute of the model has that type text
        (a typo shows; ``string`` stays bare)."""
        if ref is None:
            return NONE
        if target is None and not self.known_text(ref):
            return py_str(ref.text)
        return type_source(ref)

    def member(self, owner: str, t: AttrItem | LiteralItem, m: AttrItem | LiteralItem, package: Key) -> None:
        g, label, line = m.guid, f"{owner}.{t.name}", t.line
        if isinstance(t, LiteralItem):
            if t.value != m.value:
                ops = [_op("update_attribute", attr=g, default=t.value)]
                self.add("update", g, f"~ {label} value {_value(m.value)} → {_value(t.value)}", ops, line)
            if t.notes != m.notes:
                ops = [_op("update_attribute", attr=g, notes=_model_notes(t.notes))]
                self.add("update", g, f"~ {label} notes", ops, line)
            return
        if t.type != m.type:
            self.retype(label, t, m, package)
        if (t.lower, t.upper) != (m.lower, m.upper):
            summary = f"~ {label} mult {_card(m.lower, m.upper)} → {_card(t.lower, t.upper)}"
            self.add("update", g, summary, [_op("update_attribute", attr=g, lower=t.lower, upper=t.upper)], line)
        if t.default != m.default:
            summary = f"~ {label} default {_value(m.default)} → {_value(t.default)}"
            self.add("update", g, summary, [_op("update_attribute", attr=g, default=t.default)], line)
        if t.notes != m.notes:
            ops = [_op("update_attribute", attr=g, notes=_model_notes(t.notes))]
            self.add("update", g, f"~ {label} notes", ops, line)
        if t.tags != m.tags or set(t.stereotypes) != set(m.stereotypes):
            record = self.record_of(g, kinds=("attribute",))
            self.stereotypes(label, g, line, m.stereotypes, t.stereotypes, t.tags, record)
            self.tags(label, g, line, record, m.tags, t.tags)

    def retype(self, label: str, t: AttrItem, m: AttrItem, package: Key) -> None:
        """A changed type text, resolved again; planned unless the attribute already reads so."""
        record = self.record_of(m.guid, kinds=("attribute",))
        classifier = self.b.element(record.values.get("attr_classifier"))
        type_text = record.values.get("attr_type")
        target = None
        if t.type is None:
            value, same = None, not type_text and classifier is None
        else:
            target, usable = self.typing(t.type, package, label, t.line)
            if not usable:
                return
            if target is not None:
                value = target.guid
                same = classifier is not None and guid_of(classifier) == value and type_text == target.name
            else:
                value = t.type.text
                same = classifier is None and type_text == value
        if not same:
            summary = f"~ {label} type {_type_text(m.type)} → {self.type_shown(t.type, target)}"
            self.add("update", m.guid, summary, [_op("update_attribute", attr=m.guid, type=value)], t.line)

    def retype_by_name(self, pair: _Pair) -> None:
        """For a class rename: the attributes typed by its old name as text alone (no classifier) whose text names
        it by eaedit's link rule, set to the new name; one flippable item (``retype:<guid>``), on unless flipped.
        Attributes the same plan already retypes or deletes are left to that."""
        old, new, guid = pair.model.name, pair.text.name, pair.model.guid
        element = self.record_of(guid)
        handled = set().union(*self.handled())
        named = [r for r in self.index.elements_by_name.get(old, []) if r.values.get("attr_object_type") in CLASSIFIERS]

        def names_it(package: Key | None) -> bool:
            """Whether ``old`` written in ``package`` names the renamed element, by eaedit's link rule."""
            found = [r for r in named if self.names.package_of(r) == package] or named
            return [r.key for r in found] == [element.key]

        attributes, packages = [], set()
        for attribute in self.index.attributes_by_type_name.get(old, []):
            if self.b.element(attribute.values.get("attr_classifier")) is not None or guid_of(attribute) in handled:
                continue
            owner = self.b.element(attribute.values.get("attr_object_id"))
            package = self.names.package_of(owner) if owner is not None else None
            if names_it(package):
                attributes.append(guid_of(attribute))
                packages.add(package)
        typedefs: list[tuple[str, str]] = []
        for elements in self.index.elements_by_name.values():
            for typedef in elements:
                genlinks = typedef.values.get("attr_genlinks") or ""
                found = TYPEDEF_BASE.search(genlinks)
                if found is None or found.group(1) != old or typedef.key == element.key or guid_of(typedef) in handled:
                    continue
                package = self.names.package_of(typedef)
                if not names_it(package):
                    continue
                if in_xmi_file(self.session, typedef):
                    # as the operations (operations_followed): the export's genlinks is not writable
                    self.result.warnings.append(
                        _line_error(pair.text.line, XMI_TYPEDEF_KEPT.format(old, typedef.values.get("attr_name")))
                    )
                else:
                    typedefs.append((guid_of(typedef), genlinks[: found.start(1)] + new + genlinks[found.end(1) :]))
                    packages.add(package)
        if not attributes and not typedefs:
            return
        flip = f"retype:{guid}"
        parts = [f"{len(attributes)} attribute(s) typed '{old}' by name"] if attributes else []
        parts += [f"{len(typedefs)} typedef base(s) naming '{old}'"] if typedefs else []
        summary = f"~ also update {' and '.join(parts)}"
        ops = [_op("update_attribute", attr=a, type=new) for a in attributes]
        ops += [_op("update_element", el=t, genlinks=value) for t, value in sorted(typedefs)]
        label = FLIP_OFF
        if flip in self.flips:
            summary, ops, label = summary + " (off)", [], FLIP_ON
        else:
            self.outside_focus(packages, pair.text.line, f"also updating what names '{old}' by name")
        self.add("update", guid, summary, ops, pair.text.line, flip=flip, flip_label=label)

    # --- creation ---

    def create(self, new: _New) -> None:
        t, group, g = new.text, new.group, new.guid
        package = group.package
        if isinstance(t, ClassItem):
            for stub in t.stubs:
                self.result.errors.append(stub_error(stub))
            bases = self.bases(t, package)
            if bases is None:
                return
            kind = self.text_kind(t, bases, None)
            if not self.members_valid(t, self.is_enum(t, kind)):
                return
            word = (self.word(kind).lower() if kind else None) or (
                t.element_type.lower() if t.element_type != "Class" else "class"
            )
            element_type = t.element_type
            count = len(t.attributes) + len(t.literals)
        else:
            kind = self.typedef_stereotype()
            if kind is None:
                self.error(t.line, f"{t.name}: the text profile has no typedef stereotype")
                return
            if t.base is not None and ";" in t.base.text:
                self.error(t.line, f"{t.name}: a typedef's type can't hold ;")
                return
            self.warn_typedef_base(t.base, package, t.line)
            word, element_type, count, bases = "typedef", "Class", 0, []
        stereotypes: list[str] = []
        seen: set[str] = set()
        for name in [*map(self.fq, self.b.implied(package)), *([self.fq(kind)] if kind else []), *t.stereotypes]:
            if self.fq(name) not in seen:
                seen.add(self.fq(name))
                stereotypes.append(name)
        package_guid = self.package_guid(package)
        if self.scope == "diagram":
            first = _op(
                "create_and_place",
                diagram=guid_of(self.record),
                package=package_guid,
                name=t.name,
                type=element_type,
                stereotypes=stereotypes,
                guid=g,
            )
            ops = [first] + ([_op("update_element", el=g, notes=_model_notes(t.notes))] if t.notes else [])
        else:
            args = {"package": package_guid, "name": t.name, "type": element_type}
            if stereotypes:
                args["stereotype"] = stereotypes[0]
            if t.notes:
                args["notes"] = _model_notes(t.notes)
            ops = [_op("create_element", **args, guid=g)]
            ops += [_op("add_stereotype", target=g, name=s) for s in stereotypes[1:]]
        unset = self.cleared(g, stereotypes, t.tags, None)
        ops += unset
        if isinstance(t, TypedefItem) and t.base is not None:
            ops.append(_op("update_element", el=g, genlinks=f"Parent={t.base.text};"))
        ops += [_op("set_tag", target=g, name=k, value=v) for k, v in t.tags.items()]
        ops += [_op("connect", source=g, target=b.guid, type="Generalization") for b in bases]
        summary = f"+ {word} {t.name} in {group.label} ({count} attr)"
        if self.scope == "diagram":
            summary += " · placed on diagram"
        summary += _unset(len(unset))
        if new.kept:
            summary += f" — old class {new.kept} stays — write `del {new.kept}` to delete it"
        label = FLIP_RENAME if new.flip else None
        item = PlanItem("create", g, summary, ops, t.line, new.flip, early=1, flip_label=label)
        self.items.append(item)
        if isinstance(t, ClassItem):
            for member in [*t.attributes, *t.literals]:
                added = self.new_member(t.name, g, member, package)
                if added is not None:
                    item.ops.extend(added[0])


def plan(
    session,
    scope: Literal["package", "diagram"],
    target: str,
    model: TextModel,
    base_version: dict[str, str] | None = None,
    flips: set[str] = frozenset(),
    focus: set[Key] | None = None,
) -> PlanResult:
    """What applying ``model`` (a parsed text of package or diagram ``target``) changes; changes nothing itself.

    ``focus``: the packages (keys) the session may edit; a plan item that reaches outside them (a class rename's
    follow-ons) gets a warning, since apply would be refused there. None: the whole model."""
    planner = _Planner(session, scope, target, base_version, flips, focus)
    return planner.run(model)
