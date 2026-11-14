"""Whole-element text edits on the decoded XMI text: remove, insert and move child elements.

An edit replaces ``text[start:end]`` with ``value`` (``start == end`` inserts). They are planned against one
``XmiDocument`` and applied together, back to front, with ``merge_edits`` resolving the ones that touch.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from eacore.xmi.document import XmiDocument


class XmiPatchError(RuntimeError):
    """A change set cannot be written safely to the XMI file; nothing was written."""


class Edit(Protocol):
    """Anything that replaces ``text[start:end]`` with ``value``: a ``TextEdit`` or a value patch."""

    @property
    def start(self) -> int: ...
    @property
    def end(self) -> int: ...
    @property
    def value(self) -> str: ...


E = TypeVar("E", bound=Edit)


@dataclass(frozen=True)
class TextEdit:
    start: int
    end: int
    value: str
    what: str
    removes: bool = False  # takes an element out: edits inside its span are moot
    # for a child's removal: (parent's ">", parent's end, first child line, parent's end-tag line), so that
    # merge_edits can collapse a parent left with no children to EA's empty form, or open it again for inserts
    owner: tuple[int, int, int, int] | None = None


def _is_removal(edit: Edit) -> bool:
    """An element taken out (``TextEdit.removes``). An edit that merely empties a span (a value patch, an attribute
    taken out) is no removal: an edit inside it overlaps it."""
    return getattr(edit, "removes", False)


def _name(edit: Edit) -> str:
    """What an edit writes, for an overlap's reason: a ``TextEdit``'s ``what``, a value patch's column."""
    what = getattr(edit, "what", None)
    return f"{what} [{edit.start}:{edit.end}]" if what else f"an edit at [{edit.start}:{edit.end}]"


def _overlap(at: int, first: Edit, second: Edit) -> XmiPatchError:
    return XmiPatchError(f"overlapping patches at offset {at}: {_name(first)} and {_name(second)}")


def element_span(doc: XmiDocument, index: int) -> tuple[int, int]:
    """The element's whole lines: from the start of its line (so the indentation) to just after its newline."""
    tag = doc.tags[index]
    start = doc.text.rfind("\n", 0, tag.start) + 1
    if doc.text[start : tag.start].strip():
        raise XmiPatchError(f"<{tag.name}> at offset {tag.start} does not start its line")
    if doc.text[tag.close_end : tag.close_end + 1] != "\n":
        raise XmiPatchError(f"<{tag.name}> at offset {tag.start} does not end its line")
    return start, tag.close_end + 1


def _children(doc: XmiDocument, index: int) -> list[int]:
    parent = doc.tags[index]
    found = []
    for j in range(index + 1, len(doc.tags)):
        tag = doc.tags[j]
        if tag.start >= parent.close_end:
            break
        if tag.parent == index:
            found.append(j)
    return found


def remove_element(doc: XmiDocument, index: int, what: str) -> TextEdit:
    """Remove the element's lines. An only child leaves its parent in EA's empty form, ``<tags/>``
    (``merge_edits`` opens it again if something is inserted into the same parent)."""
    tag = doc.tags[index]
    if tag.parent is None:
        raise XmiPatchError(f"{what}: cannot remove the root element")
    parent = doc.tags[tag.parent]
    start, end = element_span(doc, index)
    owner = None
    close = doc.text.rfind("</", parent.end, parent.close_end)
    line = doc.text.rfind("\n", 0, close) + 1
    if doc.text[parent.end : parent.end + 1] == "\n" and not doc.text[line:close].strip():
        owner = (parent.end - 1, parent.close_end, parent.end + 1, line)
    if owner is not None and _children(doc, tag.parent) == [index]:
        # "<tags a='1'>...</tags>" -> "<tags a='1'/>"
        return TextEdit(parent.end - 1, parent.close_end, "/>", what, True, owner)
    return TextEdit(start, end, "", what, True, owner)


def _indent(fragment: str, depth: int) -> str:
    pad = "\t" * depth
    return "".join(pad + line if line.strip() else line for line in fragment.splitlines(keepends=True))


def insert_child(
    doc: XmiDocument, parent_index: int, fragment: str, what: str, *, after: int | None = None
) -> TextEdit:
    """Insert ``fragment`` (unindented, ``\\n`` lines) as the parent's last child, or right after sibling ``after``."""
    parent = doc.tags[parent_index]
    body = _indent(fragment.rstrip("\n") + "\n", parent.depth + 1)
    if after is not None and doc.tags[after].parent != parent_index:
        raise XmiPatchError(f"{what}: element {after} is not a child of element {parent_index}")
    if parent.self_closing:
        if after is not None:
            raise XmiPatchError(f"{what}: <{parent.name}> has no children to insert after")
        head = doc.text[parent.start : parent.end].removesuffix("/>").rstrip()
        value = f">\n{body}{chr(9) * parent.depth}</{parent.name}>"
        return TextEdit(parent.start + len(head), parent.end, value, what)
    if after is not None:
        return _insert_at(element_span(doc, after)[1], body, what)
    close = doc.text.rfind("</", parent.end, parent.close_end)
    line = doc.text.rfind("\n", 0, close) + 1
    if doc.text[line:close].strip() or line < parent.end:
        raise XmiPatchError(f"{what}: </{parent.name}> does not start its line")
    return _insert_at(line, body, what)


def _insert_at(at: int, body: str, what: str) -> TextEdit:
    return TextEdit(at, at, body, what)


def move_element(
    doc: XmiDocument, index: int, new_parent: int, what: str, *, after: int | None = None
) -> list[TextEdit]:
    """Take the element out and put it under ``new_parent``, re-indented to its new depth."""
    tag = doc.tags[index]
    node = new_parent
    while node is not None:
        if node == index:
            raise XmiPatchError(f"{what}: cannot move an element into itself")
        node = doc.tags[node].parent
    if after == index:
        raise XmiPatchError(f"{what}: cannot move an element after itself")
    start, end = element_span(doc, index)
    lines = doc.text[start:end].splitlines(keepends=True)
    drop = "\t" * tag.depth
    fragment = "".join(line.removeprefix(drop) if line.startswith(drop) else line for line in lines)
    return [remove_element(doc, index, what), insert_child(doc, new_parent, fragment, what, after=after)]


def _resolve_collapses(edits: Sequence[E]) -> list[E]:
    """Settle each parent whose children are removed: with nothing inserted among them it ends as ``<tags/>``
    (several removals together covering all its children collapse it too); with an insert, the collapse is undone
    so the parent is left open with the new children only."""
    inserts = [e.start for e in edits if e.start == e.end]
    out: list[E] = []
    groups: dict[tuple[int, int, int, int], list[TextEdit]] = {}
    for edit in edits:
        owner = edit.owner if isinstance(edit, TextEdit) else None
        if owner is None:
            out.append(edit)
            continue
        open_ = any(owner[2] <= at <= owner[3] for at in inserts)
        if edit.value == "/>":  # an only child's collapse
            out.append(TextEdit(owner[2], owner[3], "", edit.what, True, owner) if open_ else edit)  # type: ignore[arg-type]
        else:
            groups.setdefault(owner, []).append(edit)
    for owner, removals in groups.items():
        reach = owner[2]
        for r in sorted(removals, key=lambda r: r.start):
            if r.start <= reach:
                reach = max(reach, r.end)
        if reach >= owner[3] and not any(owner[2] <= at <= owner[3] for at in inserts):
            what = "; ".join(r.what for r in removals)
            out.append(TextEdit(owner[0], owner[1], "/>", what, True, owner))  # type: ignore[arg-type]
        else:
            out.extend(removals)  # type: ignore[arg-type]
    return out


def merge_edits(edits: Sequence[E]) -> list[E]:
    """Sort edits into one non-overlapping list ready to apply back to front.

    Edits inside a removed span are dropped (an insert exactly at its start or end is kept); inserts at one
    offset are concatenated in the order given; any other overlap raises ``XmiPatchError``.
    """
    ordered = sorted(_resolve_collapses(edits), key=lambda e: (e.start, 0 if e.start == e.end else 1, -e.end))
    kept: list[E] = []
    cover: E | None = None  # the kept replacement or removal reaching furthest
    for edit in ordered:
        insert = edit.start == edit.end
        if cover is not None:
            if insert:
                if cover.start < edit.start < cover.end:
                    if _is_removal(cover):
                        continue
                    raise _overlap(edit.start, cover, edit)
            elif edit.start < cover.end:
                if _is_removal(cover) and edit.end <= cover.end:
                    continue
                raise _overlap(edit.start, cover, edit)
        if insert and kept and kept[-1].start == kept[-1].end == edit.start:
            prev = kept[-1]
            if not (isinstance(prev, TextEdit) and isinstance(edit, TextEdit)):
                raise _overlap(edit.start, prev, edit)
            kept[-1] = TextEdit(prev.start, prev.end, prev.value + edit.value, f"{prev.what}; {edit.what}")  # type: ignore[assignment]
            continue
        kept.append(edit)
        if not insert:
            cover = edit
    return kept


def resolve_moves(text: str, edits: Sequence[Edit], moves: Mapping[str, tuple[int, int, int]]) -> list[Edit]:
    """Build the copies of moved elements: each placeholder in an insert's value (``moves``: placeholder ->
    (start, end, depth) of the moved element's lines in ``text``) becomes the element's lines with every edit inside
    them applied (value patches, attribute and child edits), re-indented to the placeholder's depth. Those edits are
    taken out of the list; the element's own removal stays. An insert exactly at a moved element's start or end is
    outside it."""
    if not moves:
        return list(edits)
    spans = sorted(moves.items(), key=lambda m: m[1][1] - m[1][0])  # innermost first

    def owner(edit: Edit) -> str | None:
        for token, (start, end, _) in spans:
            if edit.start == start and edit.end == end and _is_removal(edit):
                continue  # the move's own removal
            if edit.start == edit.end:
                if start < edit.start < end:
                    return token
            elif start <= edit.start and edit.end <= end:
                return token
        return None

    outer: list[Edit] = []
    inner: dict[str, list[Edit]] = {token: [] for token in moves}
    for edit in edits:
        token = owner(edit)
        (outer if token is None else inner[token]).append(edit)
    bodies: dict[str, str] = {}

    def body(token: str, seen: tuple[str, ...] = ()) -> str:
        if token in seen:
            raise XmiPatchError("a moved element would be moved into itself")
        if token not in bodies:
            start, end, depth = moves[token]
            lines = text[start:end]
            for edit in reversed(merge_edits(inner[token])):
                lines = lines[: edit.start - start] + edit.value + lines[edit.end - start :]
            drop = "\t" * depth
            lines = "".join(line.removeprefix(drop) for line in lines.splitlines(keepends=True))
            bodies[token] = place(lines, (*seen, token))
        return bodies[token]

    def place(value: str, seen: tuple[str, ...] = ()) -> str:
        for token in moves:
            while token in value:
                at = value.index(token)
                line = value.rfind("\n", 0, at) + 1
                pad = value[line:at]
                if pad.strip():
                    raise XmiPatchError("a moved element's placeholder does not start its line")
                moved = "".join(pad + part for part in body(token, seen).splitlines(keepends=True))
                after = at + len(token)
                if value[after : after + 1] == "\n":
                    after += 1
                else:
                    moved = moved.removesuffix("\n")
                value = value[:line] + moved + value[after:]
        return value

    resolved: list[Edit] = []
    for edit in outer:
        if any(token in edit.value for token in moves):
            if not isinstance(edit, TextEdit):
                raise XmiPatchError("a moved element's placeholder in a value patch")
            edit = TextEdit(edit.start, edit.end, place(edit.value), edit.what, edit.removes, edit.owner)
        resolved.append(edit)
    for token in moves:
        if token not in bodies:
            raise XmiPatchError(f"a moved element at offset {moves[token][0]} has no place to go")
    return resolved
