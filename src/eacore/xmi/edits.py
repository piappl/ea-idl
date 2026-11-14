"""Whole-element text edits on the decoded XMI text: remove, insert and move child elements.

An edit replaces ``text[start:end]`` with ``value`` (``start == end`` inserts). They are planned against one
``XmiDocument`` and applied together, back to front, with ``merge_edits`` resolving the ones that touch.
"""

from collections.abc import Sequence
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


def _is_removal(edit: Edit) -> bool:
    return getattr(edit, "removes", False) or (edit.value == "" and edit.end > edit.start)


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
    """Remove the element's lines. An only child leaves its parent in EA's empty form, ``<tags/>``."""
    tag = doc.tags[index]
    if tag.parent is None:
        raise XmiPatchError(f"{what}: cannot remove the root element")
    parent = doc.tags[tag.parent]
    if _children(doc, tag.parent) == [index]:
        # "<tags a='1'>...</tags>" -> "<tags a='1'/>"
        return TextEdit(parent.end - 1, parent.close_end, "/>", what, True)
    start, end = element_span(doc, index)
    return TextEdit(start, end, "", what, True)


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
    removal = TextEdit(start, end, "", what, True)
    if tag.parent is not None and _children(doc, tag.parent) == [index]:
        removal = remove_element(doc, index, what)
    return [removal, insert_child(doc, new_parent, fragment, what, after=after)]


def merge_edits(edits: Sequence[E]) -> list[E]:
    """Sort edits into one non-overlapping list ready to apply back to front.

    Edits inside a removed span are dropped (an insert exactly at its start or end is kept); inserts at one
    offset are concatenated in the order given; any other overlap raises ``XmiPatchError``.
    """
    ordered = sorted(edits, key=lambda e: (e.start, 0 if e.start == e.end else 1, -e.end))
    kept: list[E] = []
    cover: E | None = None  # the kept replacement or removal reaching furthest
    for edit in ordered:
        insert = edit.start == edit.end
        if cover is not None:
            if insert:
                if cover.start < edit.start < cover.end:
                    if _is_removal(cover):
                        continue
                    raise XmiPatchError(f"overlapping patches at offset {edit.start}")
            elif edit.start < cover.end:
                if _is_removal(cover) and edit.end <= cover.end:
                    continue
                raise XmiPatchError(f"overlapping patches at offset {edit.start}")
        if insert and kept and kept[-1].start == kept[-1].end == edit.start:
            prev = kept[-1]
            if not (isinstance(prev, TextEdit) and isinstance(edit, TextEdit)):
                raise XmiPatchError(f"overlapping patches at offset {edit.start}")
            kept[-1] = TextEdit(prev.start, prev.end, prev.value + edit.value, f"{prev.what}; {edit.what}")  # type: ignore[assignment]
            continue
        kept.append(edit)
        if not insert:
            cover = edit
    return kept
