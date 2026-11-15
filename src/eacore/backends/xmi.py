"""XMI backend: read an EA XMI 2.1 export into records and patch ``EDITABLE`` values in place.

The file is never regenerated. A write replaces only the value spans of every copy EA keeps of the
values it changes (or inserts the attribute where EA left an empty value out), so every other byte
stays as EA wrote it (an unformatted export is planned against an indented copy and written back on its one
line: ``eacore.xmi.layout``). Inserts and deletes are planned by ``eacore.xmi.structure`` as whole-element
text edits, for the tables it has a handler for; the rest are refused.
Each write is checked before it lands: the output is re-read, its records must differ from the
original by exactly the intended changes (updates, inserts and deletes), its bytes outside the
patched spans must equal the original's, and it may leave no reference between copies dangling that resolved
before (``eacore.xmi.references``). Otherwise nothing is written and ``XmiPatchError`` is raised.
A t_stereotypes insert, and a new diagram's "diagram properties" t_xref row, are accepted and not written
(``not_written``): an export holds no stereotype definitions and writes a diagram's xrefs empty.
"""

from __future__ import annotations

import os
import stat
import tempfile
import warnings
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eacore.changes import ChangeSet
from eacore.diff import diff
from eacore.records import Key, Record, RecordSet, key_str
from eacore.xmi.codec import decode_attr, encode_attr
from eacore.xmi.edits import TextEdit, XmiPatchError, merge_edits, resolve_moves
from eacore.xmi.document import ExporterInfo, UnsupportedXmiError, XmiDocument, open_xmi
from eacore.xmi.forms import FORMS
from eacore.xmi.index import XmiIndex, index_document
from eacore.xmi.layout import compact, indent, is_unformatted
from eacore.xmi.references import check_references, scan_references
from eacore.xmi.scan import scan_tags
from eacore.xmi.reader import EDITABLE, READ_COLUMNS, Location, SourceMap, not_editable, read_records, refusal
from eacore.xmi.structure import StructurePlan, not_written, not_written_reason, plan_structure

_BOM = "﻿"

Field = tuple[str, Key, str]
#: an attribute of a tag in the document: (tag index, attribute name)
Slot = tuple[int, str]


def _indented(doc: XmiDocument) -> XmiDocument:
    """An unformatted export (``eacore.xmi.layout``) as an indented copy whose ``raw`` is its encoded text, for
    whole-element edits to plan against; any other document, or one ``compact`` would not give back, as it is."""
    if not is_unformatted(doc.text, doc.tags):
        return doc
    text = indent(doc.text, doc.tags)
    if compact(text, doc.tags[0].start) != doc.text:
        return doc
    prefix = _BOM.encode("utf-8") if doc.raw.startswith(_BOM.encode("utf-8")) else b""
    try:
        if doc.raw[len(prefix) :] != doc.text.encode(doc.encoding):
            return doc  # the text does not re-encode to the file's bytes: no copy to plan against
    except UnicodeEncodeError:
        return doc
    return dataclasses.replace(doc, text=text, tags=scan_tags(text), raw=prefix + text.encode(doc.encoding))


def _same_value(a: Any, b: Any) -> bool:
    """Equal up to None and "" being alike and the newline normalisation of notes (a bare ``\\n`` re-reads as ``\\r\\n``)."""
    a, b = ("" if a is None else a), ("" if b is None else b)
    if isinstance(a, str) and isinstance(b, str):
        return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")
    return a == b


#: columns sharing an attribute write in this order (see ``eacore.xmi.forms``)
_FORM_ORDER = {name: i for i, name in enumerate(FORMS)}


def _holds(form: str, read: Any, value: Any, *, exact: bool = False) -> bool:
    """Whether an attribute in ``form`` that reads ``read`` holds column value ``value``: the form's
    ``matches``, else equality (``exact``) or ``_same_value``. ``ValueError`` if ``value`` cannot be in it."""
    matches = FORMS[form].matches
    if matches is not None:
        return matches(read, value)
    return read == value if exact else _same_value(read, value)


@dataclass(frozen=True)
class _Plan:
    """What ``apply`` writes: the merged patches and edits, the update values they write (by field), and the
    records the change set inserts and the keys it deletes."""

    edits: list[_Patch | TextEdit]
    intended: dict[Field, Any]
    inserts: list[Record]
    deletes: set[tuple[str, Key]]
    #: columns of inserted records the export cannot hold, whose (default) values the planner accepted unwritten
    unheld: frozenset[Field] = frozenset()
    #: columns of inserted records EA derives in the export, with the value they must read back as
    derived: dict[Field, Any] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True)
class _Patch:
    """Replace ``text[start:end]`` with ``value`` (``start == end`` inserts)."""

    start: int
    end: int
    value: str
    location: Location
    #: the column it writes, for reasons
    what: str = ""


def _what(table: str, key: Key, column: str) -> str:
    return f"{table} {key_str(key)} {column}"


def provisional_warning(info: ExporterInfo) -> str:
    return (
        f"WARNING: EA15 exporter (build {info.exporter_id}) is provisional: "
        "patched files are verified only against EA16's XMI; check the import in EA."
    )


def _lossy(info: ExporterInfo) -> bool:
    """Whether EA's import of ``info``'s format loses data: anything but XMI 2.1 with UML 2.1 (EA's type 11)."""
    return (info.xmi_version, info.uml_version) != ("2.1", "2.1")


def format_warnings(info: ExporterInfo) -> list[str]:
    """Warnings for an export in a lossy format or made with a lossy option: lossy format, stubs, no extensions,
    no diagrams, in that order. Empty for a full XMI 2.1 (type 11) export."""
    found = []
    if _lossy(info):
        found.append(
            f"WARNING: XMI {info.xmi_version} with UML {info.uml_version}: EA's import of this format loses data "
            "(parameter directions, note links, constraints); edits are refused. "
            "Export the package as XMI 2.1 (type 11)."
        )
    if "stubs" in info.options:
        found.append(
            "WARNING: this export holds stubs of its sub-packages; importing it deletes their contents; "
            "edits are refused."
        )
    if "no-extensions" in info.options:
        found.append(
            "WARNING: this export was made without EA's extensions: tagged values, stereotypes and most element data "
            "are missing; edits are refused."
        )
    if "no-diagrams" in info.options:
        found.append(
            "WARNING: this export has no diagrams; if it was exported without them, EA's import deletes the "
            "package's diagrams."
        )
    return found


def write_refusal(info: ExporterInfo) -> str | None:
    """Why no edit is written to an export of ``info``'s format or options (the first of lossy format, stubs, no
    extensions), else ``None``. Not overridable: unlike the exporter gate, ``allow_unverified`` does not lift it."""
    if _lossy(info):
        reason = (
            f"XMI {info.xmi_version} with UML {info.uml_version} loses data on EA's import "
            "(export the package as XMI 2.1, type 11)"
        )
    elif "stubs" in info.options:
        reason = "the export holds stubs of its sub-packages (export the package as XMI 2.1 without stubs)"
    elif "no-extensions" in info.options:
        reason = "the export was made without EA's extensions (export the package as XMI 2.1, type 11)"
    else:
        return None
    return f"{reason}: edits are refused"


class XmiBackend:
    def __init__(self, path: str | Path, *, allow_unverified: bool = False) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        #: write files from an exporter that is not verified (``apply`` may also allow it per call)
        self.allow_unverified = allow_unverified
        self._doc: XmiDocument | None = None
        self._index: XmiIndex | None = None
        self._records: RecordSet | None = None
        self._source: SourceMap = SourceMap()
        #: the file's bytes as read; ``_doc`` holds an indented copy of an unformatted export (``_indented``)
        self._on_disk = b""
        self._unformatted = False

    @classmethod
    def for_file(cls, path: str | Path, *, allow_unverified: bool = False) -> XmiBackend:
        return cls(path, allow_unverified=allow_unverified)

    def close(self) -> None:
        """Nothing to release: the file is read whole and not held open (``SqlBackend.close``'s counterpart)."""

    def _open(self) -> XmiDocument:
        if self._doc is None:
            doc = open_xmi(self.path)
            self._on_disk = doc.raw
            indented = _indented(doc)
            self._unformatted = indented is not doc
            self._doc = indented
            self._records, self._source = read_records(self._doc)
        return self._doc

    def _document_index(self) -> XmiIndex:
        if self._index is None:
            self._index = index_document(self._open())
        return self._index

    def load(self) -> RecordSet:
        """Records of the file in ``.qea`` form (cached until an in-place write)."""
        self._open()
        assert self._records is not None
        return self._records

    def columns(self, table: str) -> list[str]:
        """Columns ``table``'s records can have (``SqlBackend.columns``' counterpart: an export has no schema): those
        its records carry, in first-seen order, then the others the reader can give the table
        (``reader.READ_COLUMNS``), so a new record may set a column no record of this export has. ``ValueError`` if
        the reader gives no such table and the export has no record of it."""
        found: dict[str, None] = {}
        for record in self.load().records(table):
            found.update(dict.fromkeys(record.values))
        found.update(dict.fromkeys(sorted(READ_COLUMNS.get(table, frozenset()) - found.keys())))
        if not found:
            raise ValueError(f"{self.path}: no {table} records in this export")
        return list(found)

    @property
    def info(self) -> ExporterInfo:
        return self._open().info

    def check(self, changes: ChangeSet, *, allow_unverified: bool = False) -> list[str]:
        """Why ``apply`` would refuse ``changes``: every structural or non-editable change, the exporter gate and
        the format gate (``write_refusal``), else the first reason the patches cannot be placed (empty: it would
        write them). Nothing is written."""
        return self._plan(changes, allow_unverified)[0]

    def not_written(self, changes: ChangeSet) -> list[str]:
        """Warnings for the inserts of ``changes`` that ``apply`` accepts but does not write (a t_stereotypes row:
        a package export holds none). The re-read after a write is not expected to give them back."""
        return not_written(changes)

    def apply(
        self,
        changes: ChangeSet,
        dest: Path | None = None,
        *,
        allow_unverified: bool = False,
        edits: Sequence[TextEdit] = (),
    ) -> Path:
        """Write ``changes`` to ``dest`` (``None``: the source file, in place) and return the written path.

        ``edits`` are whole-element text edits planned against this file's document; they are merged with the
        value patches and applied in the same pass. Warns (``UserWarning``) of a provisional exporter, of each
        ``format_warnings`` entry and of each insert accepted but not written (``not_written``)."""
        reasons, plan = self._plan(changes, allow_unverified)
        if reasons:
            raise XmiPatchError("; ".join(reasons))
        assert plan is not None
        doc = self._open()
        records = self.load()
        dest = self.path if dest is None else Path(dest)
        if doc.info.status == "provisional":
            warnings.warn(provisional_warning(doc.info), UserWarning, stacklevel=2)
        for warning in format_warnings(doc.info):
            warnings.warn(warning, UserWarning, stacklevel=2)
        for reason in not_written(changes):
            warnings.warn(f"WARNING: {reason}", UserWarning, stacklevel=2)

        # 4. Patch back to front, 5. encode.
        patches = merge_edits([*plan.edits, *edits])
        text = self._written_text(doc, patches)
        bom = doc.raw.startswith(_BOM.encode("utf-8"))
        try:
            data = (_BOM if bom else "").encode("utf-8") + text.encode(doc.encoding)
        except UnicodeEncodeError as exc:
            raise XmiPatchError(f"cannot encode the patched file as {doc.encoding}: {exc}") from exc

        if Path(self.path).read_bytes() != self._on_disk:
            raise XmiPatchError(f"{self.path} changed on disk since it was loaded; nothing was written")

        # 5. Temp file next to dest, 6. verify, rename.
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            self._verify(doc, records, patches, plan, tmp, bom)
            # mkstemp creates 0600; keep dest's mode, or take the source's for a new file
            os.chmod(tmp, stat.S_IMODE((dest if dest.exists() else self.path).stat().st_mode))
            os.replace(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if dest.resolve() == self.path.resolve():
            self._doc, self._index, self._records, self._source = None, None, None, SourceMap()
        return dest

    def _structural(self, changes: ChangeSet, records: RecordSet, structure: StructurePlan) -> list[str]:
        """1. Inserts and deletes the planner can place, and updates of editable columns: every refusal, one per
        refused insert or delete, non-editable or refused column, and record whose changes together cannot be
        written."""
        reasons = list(structure.refusals)
        by_record: dict[tuple[str, Key], dict[str, tuple[Any, Any]]] = {}
        refused_columns: set[tuple[str, Key]] = set()
        for update in changes.updates:
            for column in update.changes:
                what = _what(update.table, update.key, column)
                if (update.table, update.key, column) in structure.handled:
                    continue
                if column not in EDITABLE.get(update.table, frozenset()):
                    reasons.append(f"{what}: {not_editable(update.table, column)}")
                    refused_columns.add((update.table, update.key))
                    continue
                reason = self._source.refused.get((update.table, update.key, column))
                if reason is not None:
                    reasons.append(f"{what}: cannot be written: {reason}")
                    refused_columns.add((update.table, update.key))
            by_record.setdefault((update.table, update.key), {}).update(update.changes)
        # an attribute's type text must agree with its classifier's name as this change set leaves it
        classifiers = dict(self._source.classifiers)
        for (table, key), record_changes in by_record.items():
            if table == "t_object" and key in classifiers and "attr_name" in record_changes:
                classifiers[key] = record_changes["attr_name"][1]
        # a record's changes are judged together, however many updates carry them (a record with a column
        # already refused is not judged again: its changes cannot all be written anyway)
        for (table, key), record_changes in by_record.items():
            record = records.get(table, key)
            if record is None or (table, key) in refused_columns:
                continue
            reason = refusal(table, record.values, record_changes, self._source, classifiers)
            if reason is not None:
                reasons.append(f"{table} {key_str(key)}: {reason}")
        # a new attribute's bounds, type and classifier are judged as an edited one's (its new primitive is
        # planned; an untyped one, no type and classifier '0', is the planner's to judge)
        for insert in changes.inserts:
            record = insert.record
            if record.table != "t_attribute":
                continue
            new = {column: (None, value) for column, value in record.values.items()}
            if record.values.get("attr_type") is None and record.values.get("attr_classifier") in (None, "0"):
                new = {c: v for c, v in new.items() if c not in ("attr_type", "attr_classifier")}
            reason = refusal(record.table, {}, new, self._source, classifiers, new_primitive=True)
            if reason is not None:
                reasons.append(f"cannot insert t_attribute {key_str(record.key)} into XMI: {reason}")
        return reasons

    def _plan(self, changes: ChangeSet, allow_unverified: bool) -> tuple[list[str], _Plan | None]:
        """Steps 1-3 of ``apply``: the reasons it would refuse, else what it writes."""
        doc = self._open()
        records = self.load()
        structure = plan_structure(doc, self._document_index(), records, changes, doc.encoding)
        reasons = self._structural(changes, records, structure)
        # 2. Exporter gate.
        if doc.info.status == "unknown" and not (allow_unverified or self.allow_unverified):
            reasons.append(
                f"{self.path}: exporter {doc.info.exporter_id!r} is not verified; "
                "pass allow_unverified=True to write anyway"
            )
        # 2b. Format gate: a lossy format or option; allow_unverified does not lift it.
        refused = write_refusal(doc.info)
        if refused is not None:
            reasons.append(f"{self.path}: {refused}")
        if reasons:
            return reasons, None
        try:
            patches, intended = self._patches(doc, records, changes, structure.handled, structure.owned)
            edits = merge_edits(resolve_moves(doc.text, [*patches, *structure.edits], structure.moves))
            if self._unformatted:
                self._written_text(doc, edits)  # 4b. an unformatted export takes it back on one line
        except XmiPatchError as exc:
            return [str(exc)], None
        # the columns the planner wrote read back as the change set has them
        for update in changes.updates:
            for column, (_, new) in update.changes.items():
                if (update.table, update.key, column) in structure.handled:
                    intended[(update.table, update.key, column)] = new
        # columns of existing records EA derives from the change (a restack's dense seqno), as they must read back
        for (table, key, column), value in structure.derived.items():
            if records.get(table, key) is not None:
                intended[(table, key, column)] = value
        inserts = [insert.record for insert in changes.inserts if not_written_reason(insert.record) is None]
        deletes = {(delete.table, delete.key) for delete in changes.deletes}
        return [], _Plan(edits, intended, inserts, deletes, frozenset(structure.unheld), dict(structure.derived))

    def _written_text(self, doc: XmiDocument, patches: Sequence[_Patch | TextEdit]) -> str:
        """4. ``doc``'s text with ``patches`` applied (merged, back to front); an unformatted export's compacted back
        to its one line (``XmiPatchError`` if a line break would remain)."""
        text = doc.text
        for patch in reversed(patches):
            text = text[: patch.start] + patch.value + text[patch.end :]
        if not self._unformatted:
            return text
        written = compact(text, doc.tags[0].start)
        if written is None:
            raise XmiPatchError("the change set writes a line break into an unformatted export where EA writes none")
        return written

    def _patches(
        self,
        doc: XmiDocument,
        records: RecordSet,
        changes: ChangeSet,
        handled: AbstractSet[Field] = frozenset(),
        owned: AbstractSet[Slot] = frozenset(),
    ) -> tuple[list[_Patch], dict[Field, Any]]:
        """3. Old values at every location, then the patches. Columns that share an attribute compose. A slot the
        planner owns (``StructurePlan.owned``: a moved element's ``package_name``) gets no copy from here."""
        patches: list[_Patch] = []
        final: dict[Slot, str] = {}
        written_forms: dict[Slot, set[str]] = {}  # the forms each patched attribute was written in
        intended: dict[Field, Any] = {}
        pending: dict[Slot, list[tuple[str, str, Location, Any, Field]]] = {}
        seen: set[Field] = set()
        for update in changes.updates:
            if records.get(update.table, update.key) is None:
                raise XmiPatchError(f"{update.table} {key_str(update.key)}: no such record in {self.path}")
            for column, (old, new) in update.changes.items():
                if (update.table, update.key, column) in handled:
                    continue
                what = _what(update.table, update.key, column)
                locations = self._source.get((update.table, update.key, column))
                if not locations:
                    raise XmiPatchError(f"{what}: value not located in {self.path}")
                for loc in locations:
                    try:
                        current = self._current(doc, loc)
                    except ValueError as exc:
                        raise XmiPatchError(f"{what}: unreadable value in {self.path}: {exc}") from exc
                    try:
                        same = _holds(loc.form, current, old, exact=True)
                    except ValueError as exc:
                        raise XmiPatchError(f"{what}: {exc}") from exc
                    same = same or (not loc.present and current is None and old in (None, ""))
                    if not same:
                        raise XmiPatchError(
                            f"{what}: file has {current!r} at <{doc.tags[loc.tag_index].name} {loc.attr}>, "
                            f"change expects {old!r}"
                        )
                if old == new:
                    continue
                if (update.table, update.key, column) in seen:
                    raise XmiPatchError(f"{what}: location changed twice")
                seen.add((update.table, update.key, column))
                for loc in locations:
                    if (loc.tag_index, loc.attr) in owned:
                        continue
                    pending.setdefault((loc.tag_index, loc.attr), []).append(
                        (column, what, loc, new, (update.table, update.key, column))
                    )
        for slot, entries in pending.items():
            tag = doc.tags[slot[0]]
            span = tag.attrs.get(slot[1])
            text = None if span is None else decode_attr(doc.text[span.start : span.end])
            entries.sort(key=lambda e: (_FORM_ORDER[e[2].form], e[0]))
            written: dict[str, tuple[Field, Any]] = {}  # form -> (field, new) already written to this slot
            for column, what, loc, new, field in entries:
                if loc.form in written:
                    first, first_new = written[loc.form]
                    if first != field and not _same_value(first_new, new):
                        raise XmiPatchError(f"{what}: {_what(*first)} writes a different value to the same attribute")
                    continue
                try:
                    text = FORMS[loc.form].write(new, text)
                except ValueError as exc:
                    raise XmiPatchError(f"{what}: {exc}") from exc
                written[loc.form] = (field, new)
            # every column written here reads back from the composed text
            results: list[tuple[Field, Any]] = []
            for column, what, loc, new, field in entries:
                try:
                    got = FORMS[loc.form].read(text)
                    holds = _holds(loc.form, got, new)
                except ValueError as exc:
                    raise XmiPatchError(f"{what}: {exc}") from exc
                if not holds:
                    raise XmiPatchError(f"{what}: {new!r} would read back as {got!r}")
                if FORMS[loc.form].matches is None:
                    results.append((field, got))
            patch = self._patch(doc, entries[0][2], text, entries[0][1])
            if patch is not None:
                final[slot] = text or ""
                written_forms[slot] = set(written)
                patches.append(patch)
                for field, got in results:
                    intended[field] = got
        # a column not changed itself but located at a patched attribute must read there as before,
        # unless it is a mirror of a written column: located in the same form as one written there (a
        # package's two name rows, its two note rows), or at a location the reader declares a mirror
        # (``Location.mirror``). A mirror that changes must be written at every one of its locations,
        # with one value.
        for field, locations in self._source.items():
            if field in intended:
                continue
            hits = [loc for loc in locations if (loc.tag_index, loc.attr) in final]
            try:
                moved = [
                    (loc, value)
                    for loc in hits
                    if not _same_value(
                        value := FORMS[loc.form].read(final[loc.tag_index, loc.attr]), self._current(doc, loc)
                    )
                ]
            except ValueError as exc:
                raise XmiPatchError(f"{_what(*field)}: {exc}") from exc
            if not moved:
                continue
            for loc, _ in moved:
                if not (loc.mirror or loc.form in written_forms[loc.tag_index, loc.attr]):
                    raise XmiPatchError(
                        f"{_what(*field)}: would change at <{doc.tags[loc.tag_index].name} {loc.attr}>, "
                        "which the changes write, but is not a mirror of what they change"
                    )
            values = [value for loc, value in moved if FORMS[loc.form].matches is None]
            if len(moved) != len(locations) or not values or any(not _same_value(v, values[0]) for v in values):
                raise XmiPatchError(f"{_what(*field)}: the changes write only some of its copies, or different values")
            try:
                derived = all(_holds(loc.form, value, values[0]) for loc, value in moved)
            except ValueError as exc:
                raise XmiPatchError(f"{_what(*field)}: {exc}") from exc
            if not derived:
                raise XmiPatchError(f"{_what(*field)}: its copies would not agree on {values[0]!r}")
            intended[field] = values[0]

        return patches, intended

    @staticmethod
    def _current(doc: XmiDocument, loc: Location) -> Any:
        """The value at ``loc`` in ``.qea`` form, or None if the attribute is absent."""
        span = doc.tags[loc.tag_index].attrs.get(loc.attr)
        text = None if span is None else decode_attr(doc.text[span.start : span.end])
        return FORMS[loc.form].read(text)

    @staticmethod
    def _patch(doc: XmiDocument, loc: Location, text: str | None, what: str) -> _Patch | None:
        """Patch that makes the attribute at ``loc`` read ``text`` (decoded); None if nothing to write."""
        tag = doc.tags[loc.tag_index]
        escaped = encode_attr(text or "", doc.encoding)
        if loc.present:
            span = tag.attrs[loc.attr]
            if doc.text[span.start - 1] == "'":
                escaped = escaped.replace("'", "&apos;")
            return _Patch(span.start, span.end, escaped, loc, what)
        if not text:
            return None  # an empty value stays absent, as EA writes it
        if loc.attr in tag.attrs:
            raise XmiPatchError(f"{what}: <{tag.name} {loc.attr}> unexpectedly present")
        # F6: append as the last attribute, i.e. just before EA's '/>' or '>'
        at = max((span.end + 1 for span in tag.attrs.values()), default=tag.start + 1 + len(tag.name))
        return _Patch(at, at, f' {loc.attr}="{escaped}"', loc, what)

    def _verify(
        self,
        doc: XmiDocument,
        records: RecordSet,
        patches: Sequence[_Patch | TextEdit],
        plan: _Plan,
        tmp: Path,
        bom: bool,
    ) -> None:
        def fail(reason: str) -> XmiPatchError:
            return XmiPatchError(f"verification of the patched file failed: {reason}; nothing was written")

        # Bytes outside the patched spans are the original's (an unformatted export's compared indented, as planned).
        written = tmp.read_bytes()
        if self._unformatted:
            try:
                written = _indented(open_xmi(tmp)).raw
            except UnsupportedXmiError as exc:
                raise fail(f"output does not re-read: {exc}") from exc
        prefix = b"\xef\xbb\xbf" if bom else b""
        if not written.startswith(prefix) or not doc.raw.startswith(prefix):
            raise fail("byte order mark changed")
        old_at = new_at = len(prefix)
        cursor = 0
        for patch in [*patches, None]:
            end = len(doc.text) if patch is None else patch.start
            segment = doc.text[cursor:end].encode(doc.encoding)
            if doc.raw[old_at : old_at + len(segment)] != segment:
                raise fail(f"original bytes at {old_at} do not re-encode identically")
            if written[new_at : new_at + len(segment)] != segment:
                raise fail(f"bytes outside the patched spans differ near byte {new_at}")
            old_at += len(segment)
            new_at += len(segment)
            if patch is None:
                break
            old_at += len(doc.text[patch.start : patch.end].encode(doc.encoding))
            new_at += len(patch.value.encode(doc.encoding))
            cursor = patch.end
        if old_at != len(doc.raw) or new_at != len(written):
            raise fail("file length does not match the patches")

        # Records differ by exactly the intended changes.
        try:
            out = open_xmi(tmp)
            reread, _ = read_records(out)
        except UnsupportedXmiError as exc:
            raise fail(f"output does not re-read: {exc}") from exc
        # References the records do not show (APP bases, links entries, diagram objects, UML idrefs) still resolve,
        # and thecustomprofile's pairs follow its APPs.
        broken = check_references(scan_references(doc), scan_references(out))
        if broken:
            raise fail("; ".join(broken))
        got = diff(records, reread)
        # deletes by key
        removed = {(d.table, d.key) for d in got.deletes}
        if removed != plan.deletes:
            unexpected = sorted(f"{t} {key_str(k)}" for t, k in removed - plan.deletes)
            missing = sorted(f"{t} {key_str(k)}" for t, k in plan.deletes - removed)
            raise fail(f"records removed unexpectedly {unexpected}, not removed {missing}")
        added = {(i.record.table, i.record.key): i.record for i in got.inserts}
        wanted = {(r.table, r.key): r for r in plan.inserts}
        if added.keys() != wanted.keys():
            unexpected = sorted(f"{t} {key_str(k)}" for t, k in added.keys() - wanted.keys())
            missing = sorted(f"{t} {key_str(k)}" for t, k in wanted.keys() - added.keys())
            raise fail(f"records added unexpectedly {unexpected}, not added {missing}")
        # inserts: every column of the intended record reads back, and the re-read has no value the intended record
        # lacks (a column either lacks is None)
        for (table, key), record in wanted.items():
            back = added[table, key].values
            for column in dict.fromkeys([*record.values, *back]):
                if (table, key, column) in plan.unheld:
                    continue
                value = plan.derived.get((table, key, column), record.values.get(column))
                if not _same_value(value, back.get(column)):
                    raise fail(f"{_what(table, key, column)} reads back as {back.get(column)!r}, not {value!r}")
        # updates as intended
        expected = {
            (table, key, column): new
            for (table, key, column), new in plan.intended.items()
            if not _same_value(records.get(table, key).values.get(column), new)
        }
        actual = {(u.table, u.key, c): new for u in got.updates for c, (_, new) in u.changes.items()}
        wrong = {f for f in actual.keys() & expected.keys() if not _same_value(actual[f], expected[f])}
        if actual.keys() != expected.keys() or wrong:
            unexpected = sorted(f"{_what(*f)} = {actual[f]!r}" for f in (actual.keys() - expected.keys()) | wrong)
            missing = sorted(f"{_what(*f)} = {expected[f]!r}" for f in (expected.keys() - actual.keys()) | wrong)
            raise fail(f"unexpected changes {unexpected}, missing changes {missing}")
