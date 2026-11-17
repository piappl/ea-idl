"""The text notation's data (``TextModel``) and its lexical rules, shared by the renderer and the parser.

Values in a ``TextModel`` are the model's own text (a type name, a tag value, an initial value), never their Python
spelling; the helpers here turn one into the other and back, so that rendering and parsing are exact inverses.

Types and bases
---------------
Every type and base is a ``TypeRef``, which keeps whether the text quotes it:

- Bare (``Identifier``, ``L7.Message``): a reference, resolved as ``eaedit.text.names`` says. A bare name that
  resolves to no element is type text the model does not define (``string``, ``long``). A bare name may not be one
  the notation reserves (``NOTATION_NAMES``, ``ELEMENT_WORDS``, the profile's kind words).
- Quoted, containing ``::`` (``"Model::core msg::Message"``): a reference by EA qualified name, written so where a
  dotted path would need a part that is not a Python name.
- Any other quoted text (``"unsigned long"``, ``"Annotated"``, ``""``): raw type text, linked to nothing, even where it
  names a model element. The renderer quotes type text that is not linked to a classifier whenever written bare it
  would resolve to an element (``Store.one: "Identifier"``), so the three forms never overlap.

An element whose own name is not a Python name is listed as a stub, so it is never declared by the text.

Planner invariants
------------------
The notation leaves out some model data. When a text item is unchanged, the planner must leave that data as it is
(counts are from ``tests/data/nafv4.qea``):

- Enum literals: their type, stereotypes, tags and bounds. 8 literals: 6 typed ``int``, 2 untyped; all bounds 1..1;
  none have stereotypes or tags.
- An attribute's classifier link while its type text is unchanged; only a changed type text is resolved again. 8 of
  the 33 attributes are linked; 25 have only type text (e.g. ``Store.one: "Identifier"``).
- A typedef base's origin in ``genlinks`` (``Parent=`` in 8 typedefs, ``Implements=`` in 1, ``GUIDBytes``), and the
  ``genlinks`` of a typedef written in class form (``class X(Typedef):``; none in nafv4).
- The order of stereotypes and of tags: compare them as sets and dicts. 15 elements have two or more stereotypes
  (written implied, kind and extras in a fixed order); 3 typedefs have two or more visible tags.
- Empty against unset values: ``""`` and None read the same in the text for notes and initial values (tag values
  keep the difference: ``""`` against ``None``). nafv4 stores only None: 34 of 41 attributes and literals have no
  initial value, 38 of 41 no notes; 38 elements have no notes; 78 tag values are unset.
"""

from __future__ import annotations

import ast
import keyword
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Union


@dataclass(frozen=True)
class TypeRef:
    """A type or base as written: ``text`` without quotes, and whether the text quotes it (see "Types and bases")."""

    text: str
    quoted: bool = False
    #: Where the parser read it (1-based line, UTF-16 columns, end exclusive; 0: not from a text); not its value.
    line: int = field(default=0, compare=False, repr=False)
    col: int = field(default=0, compare=False, repr=False)
    end_line: int = field(default=0, compare=False, repr=False)
    end_col: int = field(default=0, compare=False, repr=False)

    @property
    def qualified(self) -> bool:
        """A reference by EA qualified name (``"Model::core::Message"``)."""
        return self.quoted and "::" in self.text

    @property
    def raw(self) -> bool:
        """Raw type text, linked to nothing."""
        return self.quoted and "::" not in self.text


@dataclass
class AttrItem:
    name: str
    #: Type as the text names it: a reference to the classifier, or the model's type text; None when it has none.
    type: TypeRef | None
    #: Multiplicity bounds, normalised (``normal_bounds``): ``"1"``/``"1"`` when the model leaves them unset.
    lower: str = "1"
    upper: str = "1"
    #: Initial value (EA "Initial"), as model text.
    default: str | None = None
    tags: dict[str, str | None] = field(default_factory=dict)
    notes: str | None = None
    line: int = 0
    #: Stereotypes as written (short name, or ``Profile::Name`` where the short one is ambiguous).
    stereotypes: list[str] = field(default_factory=list)
    guid: str | None = None


@dataclass
class LiteralItem:
    name: str
    value: str | None = None
    notes: str | None = None
    line: int = 0
    guid: str | None = None


@dataclass
class StubItem:
    """An element the notation does not cover, listed read-only (a comment line)."""

    text: str
    element_guid: str | None = None
    line: int = 0
    #: 1-based column (UTF-16 units) where the parser found the line; not part of the item's value.
    col: int = field(default=1, compare=False, repr=False)


@dataclass
class ClassItem:
    name: str
    #: The profile's word for the class's kind stereotype (``Struct``); None for a plain class or one that
    #: inherits its kind from a base.
    kind_word: str | None = None
    #: Generalization targets, as references (bare, dotted where the bare name would be ambiguous, or qualified).
    bases: list[TypeRef] = field(default_factory=list)
    #: Stereotypes beyond the kind and the implied ones, as written.
    stereotypes: list[str] = field(default_factory=list)
    tags: dict[str, str | None] = field(default_factory=dict)
    notes: str | None = None
    attributes: list[AttrItem] = field(default_factory=list)
    literals: list[LiteralItem] = field(default_factory=list)
    line: int = 0
    #: EA element type; anything but ``Class`` is written as a first base (``ELEMENT_WORDS``).
    element_type: str = "Class"
    #: Elements nested in this one that the notation does not cover.
    stubs: list[StubItem] = field(default_factory=list)
    guid: str | None = None
    #: The item's own lines in the text it was read from (first decorator through its last member, stub or
    #: docstring; 0: not from a text); not part of the item's value.
    start_line: int = field(default=0, compare=False, repr=False)
    end_line: int = field(default=0, compare=False, repr=False)
    #: Comment lines of the user's inside those lines but between parts of the item (not the item's).
    loose: list[int] = field(default_factory=list, compare=False, repr=False)


@dataclass
class TypedefItem:
    name: str
    #: The aliased type (model text: ``string``, ``sequence<Node>``); None when the model names none.
    base: TypeRef | None
    tags: dict[str, str | None] = field(default_factory=dict)
    stereotypes: list[str] = field(default_factory=list)
    notes: str | None = None
    line: int = 0
    guid: str | None = None
    #: The item's own lines in the text it was read from (first decorator through its last member, stub or
    #: docstring; 0: not from a text); not part of the item's value.
    start_line: int = field(default=0, compare=False, repr=False)
    end_line: int = field(default=0, compare=False, repr=False)
    #: Comment lines of the user's inside those lines but between parts of the item (not the item's).
    loose: list[int] = field(default_factory=list, compare=False, repr=False)


@dataclass
class DelItem:
    name: str
    line: int = 0


Item = Union[ClassItem, TypedefItem, StubItem, DelItem]


@dataclass
class Section:
    #: Dotted package path (``core.data``) of a diagram text's section; None: the package of a package text.
    package: str | None
    items: list[Item] = field(default_factory=list)
    #: Line of the section marker (0: none); not part of the section's value.
    line: int = field(default=0, compare=False, repr=False)


@dataclass
class TextModel:
    notes: str | None
    sections: list[Section] = field(default_factory=list)
    #: The informational comment at the top (``# package core.data``); not part of the model.
    header: str | None = None


#: Element types other than Class the notation covers, by the word written as their first base.
ELEMENT_WORDS = {"Enumeration": "Enumeration", "DataType": "DataType"}
#: Names the notation itself uses; a model name equal to one is always written dotted.
NOTATION_NAMES = frozenset({"Annotated", "Field", "conlist", "list", "stereotype", "tags", "None"})
#: Prefix of the comment line that lists a stub.
STUB_PREFIX = "# read-only: "
#: Characters an editor may take as a line break besides ``\n``/``\r`` (Monaco drops the Unicode ones).
UNUSUAL_BREAKS = frozenset("\x85\u2028\u2029")

_CONTROL_RUN = re.compile("[\x00-\x1f\x7f\x85\u2028\u2029]+")


def one_line(text: str) -> str:
    """A comment line's text as written and read back: control characters and line breaks, each run as one space;
    no trailing whitespace."""
    return _CONTROL_RUN.sub(" ", text).rstrip()


# --- names and values ---

_INT = re.compile(r"-?(0|[1-9][0-9]*)")


def is_name(text: str | None) -> bool:
    """A Python identifier that is not a keyword (``match``/``type`` are soft keywords: allowed), and that Python
    reads back unchanged: it normalises identifiers to NFKC, so ``ﬁle`` would be read as ``file``."""
    return (
        bool(text)
        and text.isidentifier()
        and not keyword.iskeyword(text)
        and unicodedata.normalize("NFKC", text) == text
    )


def is_dotted_name(text: str | None) -> bool:
    return bool(text) and all(is_name(part) for part in text.split("."))


def _is_number(text: str) -> bool:
    if _INT.fullmatch(text):
        return True
    try:
        number = float(text)
    except ValueError:
        return False
    return number == number and abs(number) != float("inf") and repr(number) == text


def py_str(text: str) -> str:
    """A Python string literal for ``text``: double quotes, single ones when that spares escaping."""
    quote = "'" if '"' in text and "'" not in text else '"'
    out = []
    for ch in text:
        if ch == "\\" or ch == quote:
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append(f"\\x{ord(ch):02x}")
        elif ch in UNUSUAL_BREAKS:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return quote + "".join(out) + quote


def value_source(text: str | None, bare_names: bool = True) -> str:
    """Python source for a value held as model text (a tag value, an initial value, an enum literal's value).

    None (no value) is ``None``; a number in its canonical form stays bare; with ``bare_names`` so does a (dotted)
    name, e.g. an enum literal as initial value; anything else is a string literal. ``value_text`` reads it back.
    """
    if text is None:
        return "None"
    if _is_number(text) or (bare_names and is_dotted_name(text)):
        return text
    return py_str(text)


def _segment(source: str | list[str], node: ast.expr) -> str | None:
    """The source of ``node``; with ``source`` as lines, a one-line node is sliced from its line alone."""
    if isinstance(source, str):
        return ast.get_source_segment(source, node)
    if node.lineno != node.end_lineno:
        return ast.get_source_segment("\n".join(source), node)
    return source[node.lineno - 1].encode("utf-8")[node.col_offset : node.end_col_offset].decode("utf-8")


def value_text(node: ast.expr, source: str | list[str]) -> str | None:
    """Model text of a value expression (inverse of ``value_source``); ValueError for any other expression.

    ``source`` is the parsed text, or its lines (``text.split("\\n")``), which spares splitting it per value."""
    if isinstance(node, ast.Constant):
        if node.value is None:
            return None
        if isinstance(node.value, str):
            return node.value
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return _segment(source, node)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
        and not isinstance(node.operand.value, bool)
    ):
        return _segment(source, node)
    dotted = dotted_name(node)
    if dotted is not None:
        return dotted
    raise ValueError("expected a number, a string, a name or None")


def dotted_name(node: ast.expr) -> str | None:
    """``a.b.c`` for a Name/Attribute chain, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def type_source(ref: TypeRef | None) -> str:
    """A type or base as written: bare or as a string, as ``ref`` says; no type at all is ``""``."""
    if ref is None:
        return '""'
    return py_str(ref.text) if ref.quoted else ref.text


def bare_allowed(text: str, reserved: frozenset[str] | set[str] = NOTATION_NAMES) -> bool:
    """Whether ``text`` may be written bare as a type or base: a (dotted) name, not a word in ``reserved``."""
    return is_dotted_name(text) and text not in reserved


def normal_bounds(lower: str | None, upper: str | None) -> tuple[str, str]:
    """Multiplicity bounds as the text means them: an unset bound is 1, as EA shows it."""
    return (lower if lower not in (None, "") else "1", upper if upper not in (None, "") else "1")


def multiplicity_source(type_text: str, lower: str, upper: str) -> str:
    """``T``, ``T | None``, ``list[T]`` or ``conlist(T, min_items=.., max_items=..)`` for bounds ``lower..upper``."""
    if (lower, upper) == ("1", "1"):
        return type_text
    if (lower, upper) == ("0", "1"):
        return f"{type_text} | None"
    if (lower, upper) == ("0", "*"):
        return f"list[{type_text}]"
    args = [type_text]
    if lower != "0":
        args.append(f"min_items={value_source(lower)}")
    if upper != "*":
        args.append(f"max_items={value_source(upper)}")
    return f"conlist({', '.join(args)})"


def notes_text(value: str | None) -> str | None:
    """Notes as the text shows them: EA's CRLF line ends as LF; no notes and empty notes are both None."""
    if not value:
        return None
    return value.replace("\r\n", "\n")


# --- docstrings ---


def _escape_doc(text: str, last: bool = False) -> str:
    """``text`` inside triple quotes: backslashes and control characters escaped, and every third quote of a run
    (so no three quotes close the string early); with ``last``, also the final quote, which would join the closing
    quotes."""
    out = []
    run = 0  # unescaped quotes just written
    for ch in text:
        if ch == '"':
            if run == 2:
                out.append('\\"')
                run = 0
            else:
                out.append(ch)
                run += 1
            continue
        run = 0
        if ch == "\\":
            out.append("\\\\")
        elif ch == "\r":
            out.append("\\r")
        elif ch != "\n" and ch != "\t" and (ord(ch) < 32 or ord(ch) == 127):
            out.append(f"\\x{ord(ch):02x}")
        elif ch in UNUSUAL_BREAKS:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    if last and run:
        out[-1] = '\\"'
    return "".join(out)


def docstring_lines(text: str, indent: str) -> list[str]:
    """Lines of a docstring whose value, read back with ``decode_docstring``, is exactly ``text``.

    One line: ``\"\"\"text\"\"\"``. Several: the quotes on their own lines and every non-empty line indented, so
    the text reads as it is; ``decode_docstring`` removes that indentation again.
    """
    if "\n" not in text:
        body = _escape_doc(text, last=True)
        return [f'{indent}"""{body}"""']
    lines = [f'{indent}"""']
    lines += [f"{indent}{_escape_doc(line)}" if line else "" for line in text.split("\n")]
    lines.append(f'{indent}"""')
    return lines


def decode_docstring(value: str, column: int) -> str:
    """The text of a docstring whose literal starts at ``column`` (inverse of ``docstring_lines``)."""
    if not value.startswith("\n"):
        return value
    lines = value[1:].split("\n")
    if lines and not lines[-1].strip(" \t"):
        lines.pop()  # the closing quotes' line
    indent = " " * column
    return "\n".join(line[column:] if line.startswith(indent) else line for line in lines)
