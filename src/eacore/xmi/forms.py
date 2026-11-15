"""How a value sits in an XMI attribute: the ``.qea`` value to and from the attribute's decoded text.

A ``Form`` works on decoded text only; escaping stays in ``codec.encode_attr``. ``read`` maps the
text (None if the attribute is absent) to the ``.qea`` value. ``write`` maps the new value and the
current text to the new text; None leaves an absent attribute absent. A ``ValueError`` from ``write``
means the value cannot be written in this form.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from eacore.records import Ref
from eacore.xmi.codec import note_from_xmi, note_to_xmi

#: separates a tag's value from its notes in ``tag/@value``
TAG_NOTES = "#NOTES#"


@dataclass(frozen=True)
class Form:
    name: str
    read: Callable[[str | None], Any]
    write: Callable[[Any, str | None], str | None]
    matches: Callable[[Any, Any], bool] | None = None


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


# Bounds and multiplicities. UML writes a bound as a LiteralInteger, and ``*`` as -1 in a
# LiteralUnlimitedNatural (probe 3); ``n``, ``n..m`` and ``n..*`` are the multiplicities evidenced.

_STAR = "*"
_UNLIMITED = "uml:LiteralUnlimitedNatural"
_INTEGER = "uml:LiteralInteger"
_CARD = re.compile(r"(\d+)(?:\.\.(\d+|\*))?")


def _bound(value: Any, star: bool) -> str:
    text = "" if value is None else str(value)
    if text.isdigit() or (star and text == _STAR):
        return text
    raise ValueError(f"{value!r} is not a bound: a bound is a whole number{' or *' if star else ''}")


def _upper_text(upper: Any) -> str:
    """An upper bound (``*`` or a whole number) as UML's ``upperValue/@value``."""
    bound = _bound(upper, True)
    return "-1" if bound == _STAR else bound


def _upper_type(upper: Any) -> str:
    """The ``upperValue/@xmi:type`` UML gives an upper bound."""
    return _UNLIMITED if _bound(upper, True) == _STAR else _INTEGER


def _card(card: Any) -> tuple[str, str]:
    """``n``, ``n..m`` or ``n..*`` to (lower, upper); ``n`` is ``n..n``."""
    match = _CARD.fullmatch(card or "")
    if match is None:
        raise ValueError(
            f"{card!r} is not a multiplicity of the form n, n..m or n..* (its UML bounds are derived from it)"
        )
    lower, upper = match.groups()
    if upper is not None and upper != _STAR and int(upper) < int(lower):
        raise ValueError(f"{card!r}: its upper bound is below its lower bound")
    return lower, upper or lower


# A type: an attribute's UML ``type/@xmi:idref`` is ``EAID_…`` for a class (its Classifier, a Ref)
# and ``EAJava_<Type>`` for a primitive (Classifier ``'0'``).

_PRIMITIVE = "EAJava_"
_ELEMENT = "EAID_"


def _read_idref(text: str | None) -> Ref | str | None:
    if not text:
        return None
    if text.startswith(_ELEMENT):
        return Ref("t_object", "{" + text[len(_ELEMENT) :].replace("_", "-") + "}")
    return "0"


def _write_idref(new: Any, text: str | None) -> str:
    if isinstance(new, Ref) and new.table == "t_object" and new.key.startswith("{") and new.key.endswith("}"):
        return _ELEMENT + new.key[1:-1].replace("-", "_")
    if new == "0" and text and text.startswith(_PRIMITIVE):
        return text  # attr_type, written before, named the primitive
    if new == "0":
        raise ValueError("a primitive classifier is named by attr_type: change attr_type with it")
    raise ValueError(f"{new!r} is not a classifier: a t_object Ref or '0'")


def _write_idref_type(new: Any, text: str | None) -> str:
    if not new:
        raise ValueError("the type would have to be removed")
    return _PRIMITIVE + str(new)


# A role in a connector's labels keeps its visibility sign: ``+owner`` (probe 3).

_SIGNS = "+-#~"


def _read_label_role(text: str | None) -> str | None:
    if text is None:
        return None
    return text[1:] if text[:1] in _SIGNS else text


def _write_label_role(new: Any, text: str | None) -> str | None:
    if not new:
        if text is None:
            return None
        raise ValueError("how EA labels a cleared role is not evidenced")
    if text is None:
        raise ValueError("how EA labels a new role (its visibility sign) is not evidenced")
    return (text[0] if text[:1] in _SIGNS else "") + str(new)


# Diagram objects and links (probe 5, D2 and D3). An object's ``geometry`` is ``Left=;Top=;Right=;Bottom=;``,
# with Top and Bottom positive where the .qea stores them negative. A link's ``geometry`` is its Geometry
# followed by ``Path=<Path>;``, a bend's ``;`` written as ``$``; its ``style`` is its Style followed by
# ``Hidden=<0|1>;``, a NULL Style written as ``;``.

#: ``Path=…;`` ending a link's geometry, from the first ``Path=`` that starts an item
_PATH = re.compile(r"(?:^|(?<=;))Path=(.*);\Z", re.S)
#: ``Hidden=n;`` ending a link's style
_HIDDEN = re.compile(r"(?:^|(?<=;))Hidden=([^;]*);\Z")
#: what EA writes for a link with no Style before ``Hidden=``
_NO_STYLE = ";"


def _rect_key(key: str) -> re.Pattern[str]:
    return re.compile(rf"(?:^|(?<=;)){re.escape(key)}=([^;]*)")


def _rect_form(name: str, key: str, sign: int) -> Form:
    """``key`` of an object's ``geometry`` as an integer column, times ``sign``."""
    pattern = _rect_key(key)

    def read(text: str | None) -> int | None:
        match = pattern.search(text or "")
        return None if match is None else sign * int(match.group(1))

    def write(new: Any, text: str | None) -> str:
        match = pattern.search(text or "")
        if match is None or text is None:
            raise ValueError(f"the geometry has no {key}=")
        if isinstance(new, bool) or not isinstance(new, int):
            raise ValueError(f"{new!r} is not a whole number")
        return f"{text[: match.start(1)]}{sign * new}{text[match.end(1) :]}"

    return Form(name, read, write)


def _split_path(text: str | None) -> tuple[str | None, str | None]:
    """A link's ``geometry`` as (Geometry, Path text as written); Path text is None without ``Path=``."""
    if text is None:
        return None, None
    match = _PATH.search(text)
    if match is None:
        return text or None, None
    return text[: match.start()] or None, match.group(1)


def _read_link_path(text: str | None) -> str | None:
    path = _split_path(text)[1]
    if path is not None and ";" in path:
        raise ValueError(f"Path {path!r} is not in EA's form (a bend's ';' is written '$')")
    return path.replace("$", ";") if path else None


def _write_link_geometry(new: Any, text: str | None) -> str:
    if not new:
        raise ValueError("EA writes no empty Geometry (a NULL one is SX=0;SY=0;EX=0;EY=0;, which reads back as that)")
    match = _PATH.search(text or "")
    return str(new) + (text[match.start() :] if match is not None and text is not None else "")


def _write_link_path(new: Any, text: str | None) -> str:
    match = _PATH.search(text or "")
    if match is None or text is None:
        raise ValueError("the geometry has no Path=")
    path = "" if new is None else str(new)
    if "$" in path:
        raise ValueError(f"a Path cannot contain '$': {path!r}")
    return f"{text[: match.start()]}Path={path.replace(';', '$')};"


def _read_link_style(text: str | None) -> str | None:
    if text is None:
        return None
    match = _HIDDEN.search(text)
    style = text if match is None else text[: match.start()]
    return None if style in ("", _NO_STYLE) else style


def _write_link_style(new: Any, text: str | None) -> str:
    match = _HIDDEN.search(text or "")
    if match is None or text is None:
        raise ValueError("the style has no Hidden=")
    return (str(new) if new else _NO_STYLE) + text[match.start() :]


def _read_link_hidden(text: str | None) -> int | None:
    match = _HIDDEN.search(text or "")
    return None if match is None else int(match.group(1))


def _write_link_hidden(new: Any, text: str | None) -> str:
    match = _HIDDEN.search(text or "")
    if match is None or text is None:
        raise ValueError("the style has no Hidden=")
    if new not in (0, 1) or isinstance(new, bool):
        raise ValueError(f"Hidden is 0 or 1, not {new!r}")
    return f"{text[: match.start(1)]}{new}{text[match.end(1) :]}"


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
        # an attribute's bounds: UML lowerValue/@value; upperValue/@value (* is -1) and its xmi:type
        Form("bound_lower", lambda text: text, lambda new, text: _bound(new, False)),
        Form("bound_upper", lambda text: _STAR if text == "-1" else text, lambda new, text: _upper_text(new)),
        Form(
            "bound_upper_type",
            lambda text: text,
            lambda new, text: _upper_type(new),
            lambda read, value: read == _upper_type(value),
        ),
        # a connector end's multiplicity in its UML end's lowerValue and upperValue
        Form(
            "card_lower",
            lambda text: text,
            lambda new, text: _bound(_card(new)[0], False),
            lambda read, value: read == _card(value)[0],
        ),
        Form(
            "card_upper",
            lambda text: text,
            lambda new, text: _upper_text(_card(new)[1]),
            lambda read, value: read == _upper_text(_card(value)[1]),
        ),
        Form(
            "card_upper_type",
            lambda text: text,
            lambda new, text: _upper_type(_card(new)[1]),
            lambda read, value: read == _upper_type(_card(value)[1]),
        ),
        # attr_type in type/@xmi:idref: a primitive's name; a class idref does not name the type
        # (attr_classifier does, and must agree with attr_type: reader.refusal). Before "idref", so
        # attr_classifier '0' keeps the primitive attr_type wrote.
        Form(
            "idref_type",
            lambda text: text[len(_PRIMITIVE) :] if text and text.startswith(_PRIMITIVE) else None,
            _write_idref_type,
            lambda read, value: read is None or read == value,
        ),
        Form("idref", _read_idref, _write_idref),
        Form("label_role", _read_label_role, _write_label_role),
        # a diagram object's geometry, one form per key (an attribute is written once per form)
        _rect_form("rect_left", "Left", 1),
        _rect_form("rect_top_negated", "Top", -1),
        _rect_form("rect_right", "Right", 1),
        _rect_form("rect_bottom_negated", "Bottom", -1),
        # a diagram link's geometry and style
        Form("link_geometry", lambda text: _split_path(text)[0], _write_link_geometry),
        Form("link_path", _read_link_path, _write_link_path),
        Form("link_style", _read_link_style, _write_link_style),
        Form("link_hidden", _read_link_hidden, _write_link_hidden),
    )
}
