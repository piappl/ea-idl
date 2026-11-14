"""How a value sits in an XMI attribute: the ``.qea`` value to and from the attribute's decoded text.

A ``Form`` works on decoded text only; escaping stays in ``codec.encode_attr``. ``read`` maps the
text (None if the attribute is absent) to the ``.qea`` value. ``write`` maps the new value and the
current text to the new text; None leaves an absent attribute absent. A ``ValueError`` from ``write``
means the value cannot be written in this form.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from eacore.xmi.codec import note_from_xmi, note_to_xmi

#: separates a tag's value from its notes in ``tag/@value``
TAG_NOTES = "#NOTES#"


@dataclass(frozen=True)
class Form:
    name: str
    read: Callable[[str | None], Any]
    write: Callable[[Any, str | None], str | None]


def _split_tag(text: str | None) -> tuple[str, str | None]:
    """``value#NOTES#notes`` to (value, notes as written); notes is None without the marker."""
    if text is None:
        return "", None
    if TAG_NOTES not in text:
        return text, None
    value, notes = text.split(TAG_NOTES, 1)
    return value, notes


def _join_tag(value: str, notes: str | None) -> str:
    return value if notes is None else f"{value}{TAG_NOTES}{notes}"


def _read_tag_value(text: str | None) -> str | None:
    if text is None:
        return None
    value, notes = _split_tag(text)
    return (value or None) if notes is not None else value


def _tag_text(value: str, notes: str | None, text: str | None) -> str | None:
    """The attribute text for ``value`` and ``notes``; None if the attribute is absent and stays so.
    No value and no notes would need the attribute removed, which is not supported."""
    joined = _join_tag(value, notes)
    if joined:
        return joined
    if text is None:
        return None
    raise ValueError("the attribute would have to be removed")


def _write_tag_value(new: Any, text: str | None) -> str | None:
    value = new or ""
    if TAG_NOTES in value:
        raise ValueError(f"a tag value cannot contain {TAG_NOTES!r}")
    return _tag_text(value, _split_tag(text)[1], text)


def _read_tag_notes(text: str | None) -> str | None:
    notes = _split_tag(text)[1]
    return None if notes is None else note_from_xmi(notes)


def _write_tag_notes(new: Any, text: str | None) -> str | None:
    return _tag_text(_split_tag(text)[0], note_to_xmi(new) if new else None, text)


def _read_int(text: str | None) -> int | None:
    return None if text is None else int(text)


def _write_text(new: Any, text: str | None) -> str | None:
    """EA leaves an empty value out, so emptying a written one would need the attribute removed."""
    if new is None or new == "":
        if text is None:
            return None
        raise ValueError("the attribute would have to be removed")
    return str(new)


FORMS: dict[str, Form] = {
    form.name: form
    for form in (
        Form(
            "note",
            lambda text: None if text is None else note_from_xmi(text),
            lambda new, text: note_to_xmi(new or ""),
        ),
        Form("text", lambda text: text, _write_text),
        Form("int", _read_int, _write_text),
        Form("date", lambda text: text, _write_text),
        Form("tag_value", _read_tag_value, _write_tag_value),
        Form("tag_notes", _read_tag_notes, _write_tag_notes),
    )
}
