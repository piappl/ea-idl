"""Model -> text: a package or a diagram in the pydantic-style notation (``eaedit.text.notation``).

One read index per call; output depends only on the model and the session's catalogues (deterministic).
"""

from __future__ import annotations

import re

from eacore.catalogue import AmbiguousStereotype
from eacore.records import Key, Record, Ref
from eaedit.ops.common import stereotype_names, stereotype_tags
from eaedit.ops.query import tags_of
from eaedit.resolve import guid_of
from eaedit.text.names import Names
from eaedit.text.notation import (
    ELEMENT_WORDS,
    STUB_PREFIX,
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
    bare_allowed,
    docstring_lines,
    is_name,
    multiplicity_source,
    normal_bounds,
    notes_text,
    one_line,
    py_str,
    type_source,
    value_source,
)
from eaedit.text.profile import matches, profile_for
from eaedit.index import index_for

#: How eaidl reads a typedef's aliased type (``load.py``, ``_parse_class_basic_metadata``).
TYPEDEF_BASE = re.compile(r"(?:Parent|Implements)=(.*?);")
#: Longest note text a stub line quotes.
STUB_NOTE_CHARS = 60

Entry = tuple[str, str | None]


def visible_tags(session, record: Record, entries: list[Entry], index) -> dict[str, str | None]:
    """Tags the text writes: all but the empty ones a stereotype of ``record`` defines (EA adds those itself)."""
    defined = stereotype_tags(session, entries)
    return {k: v for k, v in tags_of(session, record, index).items() if v not in (None, "") or k not in defined}


def _age(element: Record) -> tuple[str, str]:
    """Sorts elements oldest first: by creation time, then key."""
    return str(element.values.get("attr_createddate") or ""), str(element.key)


class _Builder:
    def __init__(self, session) -> None:
        self.session = session
        self.index = index_for(session)
        self.profile = profile_for(session)
        self.names = Names(session, self.index, reserved=self.profile.kind_words)
        #: kind stereotype -> its word; the first word for a stereotype wins.
        self.word_of: dict[str, str] = {}
        for word, fqname in self.profile.kind_words.items():
            self.word_of.setdefault(fqname, word)
        self._package_entries: dict[Key, list[Entry]] = {}
        self._duplicates: set[Key] | None = None

    # --- stereotypes ---

    def entries(self, record: Record) -> list[Entry]:
        return stereotype_names(self.session, record, self.index)

    def package_entries(self, package: Key | None) -> list[Entry]:
        if package not in self._package_entries:
            twin = self.index.twin_of_package.get(package)
            self._package_entries[package] = self.entries(twin) if twin is not None else []
        return self._package_entries[package]

    def kind(self, entries: list[Entry]) -> tuple[int, str] | None:
        """Position and stereotype of the first entry the profile has a kind word for."""
        for position, entry in enumerate(entries):
            for fqname in self.word_of:
                if matches(entry, fqname):
                    return position, fqname
        return None

    def implied(self, package: Key | None) -> list[str]:
        """Element stereotypes a package's own stereotypes imply."""
        own = self.package_entries(package)
        return [
            rule.element_stereotype
            for rule in self.profile.implied
            if any(matches(entry, rule.package_stereotype) for entry in own)
        ]

    def written(self, entry: Entry) -> str:
        """A stereotype as text names it: the short name where the catalogues read it back as this one."""
        name, fqname = entry
        if not fqname:
            return name
        try:
            found = self.session.catalogues.lookup(name)
        except AmbiguousStereotype:
            found = None
        return name if found == fqname else fqname

    # --- elements ---

    def element(self, ref) -> Record | None:
        return (
            self.session.working.get("t_object", ref.key) if isinstance(ref, Ref) and ref.table == "t_object" else None
        )

    def stub(self, element: Record, reason: str | None = None) -> StubItem:
        """``element``'s stub line, ending in ``(reason)`` when it says why the text can't declare it."""
        values = element.values
        kind = values.get("attr_object_type") or "Element"
        name = values.get("attr_name")
        if name:
            text = f"{kind} {name}"
            stereotypes = [n for n, _ in self.entries(element)]
            if stereotypes:
                text += f" «{', '.join(stereotypes)}»"
        else:
            note = (notes_text(values.get("attr_note")) or "").strip().split("\n")[0].strip()
            if len(note) > STUB_NOTE_CHARS:
                note = note[:STUB_NOTE_CHARS].rstrip() + "…"
            text = f'{kind} "{note}"' if note else kind
        if reason:
            text += f" ({reason})"
        return StubItem(one_line(STUB_PREFIX + text), guid_of(element))

    def stub_reason(self, element: Record) -> str | None:
        """Why the text lists ``element`` as a stub: None when it declares it, "" for a kind it does not cover (the
        stub line names the kind), else what keeps it from declaring it."""
        values = element.values
        if values.get("attr_object_type") not in ("Class", *ELEMENT_WORDS):
            return ""
        reason = self.name_problem(element)
        if reason is None and element.key in self.duplicates():
            return "duplicate name"
        return reason

    def name_problem(self, element: Record) -> str | None:
        """What in ``element``'s names the notation can't write: its own name or an attribute's; None when none."""
        name = element.values.get("attr_name")
        if not name:
            return "no name"
        if not is_name(name):
            return "name is not a Python name"
        for a in self.index.attributes_by_owner.get(Ref("t_object", element.key), []):
            if not is_name(a.values.get("attr_name")):
                return f"attribute '{a.values.get('attr_name') or ''}' has no Python name"
        return None

    def duplicates(self) -> set[Key]:
        """Elements the text could declare but for an older element of the same name in their package (EA allows
        that): the text declares only the oldest one of a name, so that the rest of the package stays editable."""
        if self._duplicates is None:
            self._duplicates = set()
            for elements in self.index.elements_by_package.values():
                seen: set[str] = set()
                for element in sorted(elements, key=_age):
                    values = element.values
                    if values.get("attr_object_type") not in ("Class", *ELEMENT_WORDS):
                        continue
                    if self.name_problem(element) is not None:
                        continue
                    if values["attr_name"] in seen:
                        self._duplicates.add(element.key)
                    seen.add(values["attr_name"])
        return self._duplicates

    def ref(self, element: Record, package: Key | None) -> TypeRef:
        """``element`` as a type or base written in ``package``: bare, dotted, or by qualified name."""
        text = self.names.reference(element, package)
        if bare_allowed(text, self.names.reserved):
            return TypeRef(text)
        return TypeRef(text if "::" in text else self.names.qualified(element), True)

    def raw(self, text: str, package: Key | None) -> TypeRef:
        """Type text linked to nothing: quoted where written bare it would be read as a reference to an element."""
        bare = bare_allowed(text, self.names.reserved) and not self.names.resolve(text, package)
        return TypeRef(text, not bare)

    def generalizations(self, element: Record) -> list[Record]:
        me = Ref("t_object", element.key)
        found = []
        for c in self.index.connectors_by_end.get(me, []):
            if c.values.get("attr_connector_type") == "Generalization" and c.values.get("attr_start_object_id") == me:
                target = self.element(c.values.get("attr_end_object_id"))
                if target is not None:
                    found.append(target)
        return found

    def item(self, element: Record, package: Key | None) -> Item:
        """The text item for ``element``, written as seen from ``package``."""
        reason = self.stub_reason(element)
        if reason is not None:
            return self.stub(element, reason)
        values = element.values
        name = values["attr_name"]
        entries = self.entries(element)
        kind = self.kind(entries)
        implied = self.implied(self.names.package_of(element))
        extras = [
            self.written(entry)
            for position, entry in enumerate(entries)
            if (kind is None or position != kind[0]) and not any(matches(entry, fq) for fq in implied)
        ]
        tags = visible_tags(self.session, element, entries, self.index)
        notes = notes_text(values.get("attr_note"))
        attributes = self.index.attributes_by_owner.get(Ref("t_object", element.key), [])
        nested = self.index.nested_by_parent.get(element.key, [])
        bases = self.generalizations(element)
        kind_fq = kind[1] if kind else None

        if kind_fq in self.profile.typedef_stereotypes and values.get("attr_object_type") == "Class":
            if not attributes and not nested and not bases:
                found = TYPEDEF_BASE.search(values.get("attr_genlinks") or "")
                base = self.raw(found.group(1), package) if found else None
                return TypedefItem(name, base, tags, extras, notes, guid=guid_of(element))

        inherited = kind_fq is not None and any(
            (k := self.kind(self.entries(base))) is not None and k[1] == kind_fq for base in bases
        )
        item = ClassItem(
            name,
            kind_word=self.word_of[kind_fq] if kind_fq and not inherited else None,
            bases=[self.ref(base, package) for base in bases],
            stereotypes=extras,
            tags=tags,
            notes=notes,
            element_type=values.get("attr_object_type"),
            stubs=[self.stub(n) for n in nested],
            guid=guid_of(element),
        )
        if item.element_type == "Enumeration" or kind_fq in self.profile.enum_stereotypes:
            item.literals = [
                LiteralItem(
                    a.values["attr_name"],
                    a.values.get("attr_default") or None,
                    notes_text(a.values.get("attr_notes")),
                    guid=guid_of(a),
                )
                for a in attributes
            ]
        else:
            item.attributes = [self.attribute(a, package) for a in attributes]
        return item

    def attribute(self, attribute: Record, package: Key | None) -> AttrItem:
        values = attribute.values
        entries = self.entries(attribute)
        type_text = values.get("attr_type")
        classifier = self.element(values.get("attr_classifier"))
        if classifier is not None and type_text and classifier.values.get("attr_name") == type_text:
            type_ref = self.ref(classifier, package)
        else:
            type_ref = self.raw(type_text, package) if type_text else None
        lower, upper = normal_bounds(values.get("attr_lowerbound"), values.get("attr_upperbound"))
        return AttrItem(
            values["attr_name"],
            type_ref,
            lower,
            upper,
            values.get("attr_default") or None,
            visible_tags(self.session, attribute, entries, self.index),
            notes_text(values.get("attr_notes")),
            stereotypes=[self.written(e) for e in entries],
            guid=guid_of(attribute),
        )

    # --- views ---

    def package(self, identifier: str) -> TextModel:
        record = self.session.working.resolve(self.session.find(identifier, kinds=("package",)))
        twin = self.index.twin_of_package.get(record.key)
        notes = notes_text(twin.values.get("attr_note") if twin is not None else record.values.get("attr_notes"))
        header = f"# package {self.names.section(record.key)}"
        own = [n for n, _ in self.package_entries(record.key)]
        if own:
            header += f" «{', '.join(own)}»"
        implied = [fq.rpartition("::")[2] for fq in self.implied(record.key)]
        if implied:
            header += f" ({', '.join(implied)} implied)"
        items: list[Item] = [
            StubItem(one_line(f"{STUB_PREFIX}package {p.values.get('attr_name')}"), guid_of(p))
            for p in self.index.children_packages.get(record.key, [])
        ]
        items += [self.item(e, record.key) for e in self.index.elements_by_package.get(record.key, [])]
        return TextModel(notes, [Section(None, items)], one_line(header))

    def shown_item(self, element: Record, package: Key | None) -> Item:
        """A diagram's item: a nested element (its parent not shown) is a stub, as in the package text."""
        parent = element.values.get("attr_parentid")
        if isinstance(parent, Ref) and parent.table == "t_object":
            return self.stub(element)
        return self.item(element, package)

    def diagram(self, identifier: str) -> TextModel:
        record = self.session.working.resolve(self.session.find(identifier, kinds=("diagram",)))
        own = record.values.get("attr_package_id")
        own_key = own.key if isinstance(own, Ref) else None
        shown: dict[Key, Record] = {}
        for obj in self.index.objects_by_diagram.get(Ref("t_diagram", record.key), []):
            element = self.element(obj.values.get("attr_object_id"))
            if element is not None:
                shown.setdefault(element.key, element)
        by_package: dict[Key | None, list[Record]] = {own_key: []}
        for element in shown.values():
            parent = element.values.get("attr_parentid")
            if isinstance(parent, Ref) and parent.table == "t_object" and parent.key in shown:
                continue  # listed inside the element nesting it
            by_package.setdefault(self.names.package_of(element), []).append(element)
        order = [own_key] + sorted((k for k in by_package if k != own_key), key=lambda k: self.names.section(k))
        sections = []
        for key in order:
            elements = sorted(by_package[key], key=lambda e: (e.values.get("attr_name") or "", str(e.key)))
            sections.append(Section(self.names.section(key), [self.shown_item(e, key) for e in elements]))
        header = one_line(f"# diagram {record.values.get('attr_name')} in {self.names.section(own_key)}")
        return TextModel(notes_text(record.values.get("attr_notes")), sections, header)


# --- formatting ---


def _kwargs(values: dict[str, str | None], reserved: tuple[str, ...] = ()) -> list[str]:
    """``k=v`` for every name-like key, the rest in one trailing ``**{...}``."""
    plain = [f"{k}={value_source(v, bare_names=False)}" for k, v in values.items() if is_name(k) and k not in reserved]
    other = [
        f"{py_str(k)}: {value_source(v, bare_names=False)}"
        for k, v in values.items()
        if not is_name(k) or k in reserved
    ]
    return plain + ([f"**{{{', '.join(other)}}}"] if other else [])


def _stereotype_call(stereotypes: list[str]) -> str:
    return f"stereotype({', '.join(py_str(s) for s in stereotypes)})"


class _Writer:
    def __init__(self, mark: bool = True) -> None:
        self.lines: list[str] = []
        #: Whether to set each item's ``line`` to the line declaring it.
        self.mark = mark

    def at(self, item, line: int) -> None:
        if self.mark:
            item.line = line

    def add(self, line: str) -> int:
        self.lines.append(line)
        return len(self.lines)

    def doc(self, notes: str | None, indent: str) -> None:
        if notes is not None:
            self.lines.extend(docstring_lines(notes, indent))

    def item(self, item: Item) -> None:
        if isinstance(item, StubItem):
            self.at(item, self.add(item.text))
        elif isinstance(item, DelItem):
            self.at(item, self.add(f"del {item.name}"))
        elif isinstance(item, TypedefItem):
            self.typedef(item)
        else:
            self.klass(item)

    def typedef(self, item: TypedefItem) -> None:
        base = type_source(item.base) if item.base is not None else "..."
        parts = [base]
        if item.tags:
            parts.append(f"Field({', '.join(_kwargs(item.tags))})")
        if item.stereotypes:
            parts.append(_stereotype_call(item.stereotypes))
        rhs = f"Annotated[{', '.join(parts)}]" if len(parts) > 1 else base
        self.at(item, self.add(f"{item.name} = {rhs}"))
        self.doc(item.notes, "")

    def klass(self, item: ClassItem) -> None:
        if item.stereotypes:
            self.add(f"@{_stereotype_call(item.stereotypes)}")
        if item.tags:
            self.add(f"@tags({', '.join(_kwargs(item.tags))})")
        bases = [ELEMENT_WORDS[item.element_type]] if item.element_type in ELEMENT_WORDS else []
        bases += [item.kind_word] if item.kind_word else []
        bases += [type_source(base) for base in item.bases]
        self.at(item, self.add(f"class {item.name}({', '.join(bases)}):" if bases else f"class {item.name}:"))
        self.doc(item.notes, "    ")
        for a in item.attributes:
            annotation = multiplicity_source(type_source(a.type), a.lower, a.upper)
            if a.stereotypes:
                annotation = f"Annotated[{annotation}, {_stereotype_call(a.stereotypes)}]"
            line = f"    {a.name}: {annotation}"
            if a.tags:
                default = [f"default={value_source(a.default)}"] if a.default is not None else []
                line += f" = Field({', '.join(default + _kwargs(a.tags, reserved=('default',)))})"
            elif a.default is not None:
                line += f" = {value_source(a.default)}"
            self.at(a, self.add(line))
            self.doc(a.notes, "    ")
        for lit in item.literals:
            self.at(
                lit, self.add(f"    {lit.name}" + (f" = {value_source(lit.value)}" if lit.value is not None else ""))
            )
            self.doc(lit.notes, "    ")
        for stub in item.stubs:
            self.at(stub, self.add(f"    {stub.text}"))
        if item.notes is None and not item.attributes and not item.literals:
            self.add("    ...")


def format_text(model: TextModel) -> str:
    """The text of ``model``; sets every item's ``line`` (1-based) to the line that declares it."""
    w = _Writer()
    if model.header:
        w.add(model.header)
    w.doc(model.notes, "")
    for section in model.sections:
        if section.package is not None:
            w.add("")
            w.add(one_line(f"# %% {section.package}"))
        previous = None
        for item in section.items:
            if not (isinstance(item, StubItem) and isinstance(previous, StubItem)):
                w.add("")
            w.item(item)
            previous = item
    return "\n".join(w.lines) + "\n"


def item_text(item: Item) -> str:
    """The text of one item, as ``format_text`` writes it; the item's lines are left as they are."""
    w = _Writer(mark=False)
    w.item(item)
    return "\n".join(w.lines)


def build_package(session, package: str) -> TextModel:
    """Everything ``package`` (qualified name or GUID) owns, as text items; lines are set by ``format_text``."""
    return _Builder(session).package(package)


def build_diagram(session, diagram: str) -> TextModel:
    """The elements ``diagram`` shows, by owning package, the diagram's own package first."""
    return _Builder(session).diagram(diagram)


def render_package(session, package: str) -> str:
    return format_text(build_package(session, package))


def render_diagram(session, diagram: str) -> str:
    return format_text(build_diagram(session, diagram))
