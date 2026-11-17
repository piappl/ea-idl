"""Text -> ``TextModel``: the inverse of ``eaedit.text.render.format_text``. Pure: no session, no name resolution.

The text is read with Python's ``ast`` (statements) and ``tokenize`` (comments: the header, ``# %%`` section markers
and ``# read-only: ...`` stub lines). Types and bases are kept as written, as ``TypeRef`` (bare, dotted, or quoted:
a ``::`` qualified name or raw type text); ``eaedit.text.notation`` says which is which; the planner resolves them.
Comment lines are read as ``notation.one_line`` normalises them, the same way the renderer writes them.

Positions: every ``TextError`` has 1-based lines and 1-based columns counted in UTF-16 code units, the end column
exclusive, as a Monaco marker takes them. The text is normalised first (a leading BOM dropped, ``\\r\\n`` and ``\\r``
read as ``\\n``), which keeps line numbers and columns. Any error means no model: a partly read text must not plan
(an attribute missing from it would be deleted).
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field

from eacore.catalogue import TextProfile
from eaedit.text.notation import (
    ELEMENT_WORDS,
    NOTATION_NAMES,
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
    decode_docstring,
    dotted_name,
    one_line,
    value_text,
)


@dataclass
class TextError:
    line: int
    col: int
    end_line: int
    end_col: int
    message: str


@dataclass
class ParseResult:
    model: TextModel | None
    errors: list[TextError] = field(default_factory=list)


TOP_LEVEL = 'expected class, typedef (Name = Type), @stereotype/@tags, del Name, or """notes""" – got: {}'
IN_CLASS = 'can\'t read "{}" – attributes are  name: Type'
TYPEDEF = 'can\'t read typedef "{}" – use Name = Type or Name = Annotated[Type, Field(...)]'
TYPE = 'can\'t read type "{}" – use T, T | None, list[T] or conlist(T, min_items=.., max_items=..)'
VALUE = 'can\'t read value "{}" – use a number, a string, a name or None'
DECORATOR = 'can\'t read decorator "{}" – use @stereotype("name") or @tags(key=value)'
BASE = 'can\'t read base "{}" – bases are names, dotted names or "Model::qualified::Name"'
TAGS = 'can\'t read "{}" – tags are key=value or **{{"key": value}}'
STEREOTYPES = 'can\'t read "{}" – stereotypes are strings: stereotype("name")'
NOTHING = "docstring here belongs to nothing"
OUTSIDE = "indented line outside a class"

_MARKER = re.compile(r"#\s*%%(.*)")
_READ_ONLY = re.compile(r"#\s*read-only\s*:\s*", re.IGNORECASE)


def _u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _stub_message(body: str) -> str:
    """``read-only: <kind> <name> can't be edited in text`` for a stub's text after its prefix."""
    body = re.sub(r"\s*«[^»]*»\s*$", "", body.strip())
    return f"read-only: {body} can't be edited in text" if body else "read-only lines can't be edited in text"


def stub_error(stub: StubItem) -> TextError:
    """The error for a stub line the model does not have (the planner's check): the whole line is marked."""
    body = stub.text[len(STUB_PREFIX) :] if stub.text.startswith(STUB_PREFIX) else stub.text
    return TextError(stub.line, stub.col, stub.line, stub.col + _u16(stub.text), _stub_message(body))


class _Unreadable(Exception):
    def __init__(self, node: ast.AST, message: str) -> None:
        super().__init__(message)
        self.node = node
        self.message = message


def _is_doc(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _call_name(node: ast.expr) -> str | None:
    return node.func.id if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) else None


def _subscript(node: ast.expr, name: str) -> bool:
    return isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == name


@dataclass
class _Comment:
    line: int
    col: int  # 0-based character offset
    text: str
    kind: str  # marker | stub | bad | other


class _Parser:
    def __init__(self, text: str, profile: TextProfile) -> None:
        if text.startswith("﻿"):
            text = text[1:]
        self.source = text.replace("\r\n", "\n").replace("\r", "\n")
        self.lines = self.source.split("\n")
        self.kind_words = set(profile.kind_words)
        #: Words a type or base may not be written bare (the notation's own, element and kind words).
        self.reserved = NOTATION_NAMES | frozenset(ELEMENT_WORDS) | frozenset(self.kind_words)
        self.errors: list[TextError] = []

    # --- positions ---

    def line_text(self, line: int) -> str:
        return self.lines[line - 1] if 0 < line <= len(self.lines) else ""

    def chars(self, line: int, byte_col: int) -> int:
        """0-based character offset of an ``ast`` (UTF-8 byte) column."""
        return len(self.line_text(line).encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))

    def col(self, line: int, char_col: int) -> int:
        """1-based UTF-16 column; past the line's end (Python points at its newline) counts on in characters."""
        text = self.line_text(line)
        return 1 + _u16(text[:char_col]) + max(0, char_col - len(text))

    def error(self, line: int, char_col: int, end_line: int, end_char_col: int, message: str) -> None:
        if (end_line, end_char_col) <= (line, char_col):
            end_line, end_char_col = line, char_col + 1
        self.errors.append(
            TextError(line, self.col(line, char_col), end_line, self.col(end_line, end_char_col), message)
        )

    def node_error(self, node: ast.AST, message: str) -> None:
        self.error(
            node.lineno,
            self.chars(node.lineno, node.col_offset),
            node.end_lineno,
            self.chars(node.end_lineno, node.end_col_offset),
            message,
        )

    def segment(self, node: ast.AST) -> str:
        """The node's source, its first line only (``…`` marks the rest)."""
        line = self.line_text(node.lineno).encode("utf-8")
        if node.end_lineno == node.lineno:
            return line[node.col_offset : node.end_col_offset].decode("utf-8")
        return line[node.col_offset :].decode("utf-8") + " …"

    # --- the whole text ---

    def run(self) -> ParseResult:
        try:
            tree = ast.parse(self.source)
        except SyntaxError as e:
            self.syntax_error(e)
            return ParseResult(None, self.errors)
        self.check_tabs(tree)
        comments = self.comments()
        header = None
        if comments and comments[0].line == 1 and comments[0].col == 0 and comments[0].kind == "other":
            header = comments[0].text
        model = TextModel(None, [Section(None)], header)
        self.walk(tree, comments, model)
        return ParseResult(None if self.errors else model, self.errors)

    def syntax_error(self, e: SyntaxError) -> None:
        line = min(max(e.lineno or 1, 1), len(self.lines))
        start = max((e.offset or 1) - 1, 0)
        end_line = e.end_lineno or line
        end = (e.end_offset or 0) - 1
        message = "use spaces" if isinstance(e, TabError) else e.msg
        if message.startswith("unterminated triple-quoted"):  # Python marks the opening quote: mark the rest too
            end_line = len(self.lines) if self.lines[-1] or len(self.lines) == 1 else len(self.lines) - 1
            end = len(self.lines[end_line - 1])
        self.error(line, start, end_line, end, message)

    def check_tabs(self, tree: ast.Module) -> None:
        """Indentation must be spaces; a tab inside a multi-line string is text."""
        inside: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Constant, ast.JoinedStr)) and node.end_lineno > node.lineno:
                inside.update(range(node.lineno + 1, node.end_lineno + 1))
        for number, text in enumerate(self.lines, 1):
            indent = len(text) - len(text.lstrip(" \t"))
            if number not in inside and indent < len(text) and "\t" in text[:indent]:
                self.error(number, text.index("\t"), number, indent, "use spaces")

    def comments(self) -> list[_Comment]:
        found = []
        try:
            for tok in tokenize.generate_tokens(io.StringIO(self.source).readline):
                if tok.type == tokenize.NAME and unicodedata.normalize("NFKC", tok.string) != tok.string:
                    (line, start), (_, end) = tok.start, tok.end
                    normal = unicodedata.normalize("NFKC", tok.string)
                    self.error(line, start, line, end, f"write the name as {normal}")
                if tok.type != tokenize.COMMENT:
                    continue
                text = one_line(tok.string)
                if _MARKER.match(text):
                    kind = "marker"
                elif text.startswith(STUB_PREFIX) and len(text) > len(STUB_PREFIX):
                    kind = "stub"
                elif _READ_ONLY.match(text):
                    kind = "bad"
                else:
                    kind = "other"
                found.append(_Comment(tok.start[0], tok.start[1], text, kind))
        except (tokenize.TokenError, SyntaxError):  # ast accepted the text; tokenize agrees in practice
            pass
        return found

    def walk(self, tree: ast.Module, comments: list[_Comment], model: TextModel) -> None:
        statements = tree.body
        starts = [min([s.lineno, *(d.lineno for d in getattr(s, "decorator_list", []))]) for s in statements]
        events: list[tuple[int, int, object]] = [(start, 1, s) for start, s in zip(starts, statements)]
        events += [(c.line, 0, c) for c in comments if c.kind != "other"]
        events.sort(key=lambda e: (e[0], e[1]))
        items_of: dict[int, ClassItem] = {}
        last: object = None  # the latest top-level item, for docstring binding
        current: ClassItem | None = None  # the class an indented stub after its body belongs to

        for line, _, event in events:
            if isinstance(event, _Comment):
                index = bisect_right(starts, line) - 1
                around = statements[index] if index >= 0 and line <= statements[index].end_lineno else None
                if around is not None:
                    self.inner_comment(event, around, items_of.get(id(around)))
                else:
                    current, last = self.outer_comment(event, model, current, last)
                continue
            last = self.statement(event, model, last)
            current = last if isinstance(last, ClassItem) else None
            if current is not None:
                items_of[id(event)] = current

    def comment_error(self, comment: _Comment, message: str) -> None:
        self.error(comment.line, comment.col, comment.line, comment.col + len(comment.text), message)

    def bad_stub(self, comment: _Comment) -> None:
        self.comment_error(comment, _stub_message(comment.text[_READ_ONLY.match(comment.text).end() :]))

    def stub(self, comment: _Comment) -> StubItem:
        return StubItem(comment.text, line=comment.line, col=self.col(comment.line, comment.col))

    def class_stub(self, item: ClassItem, comment: _Comment) -> None:
        item.stubs.append(self.stub(comment))
        self.extend(item, comment.line, comment.line)

    def extend(self, item: ClassItem | TypedefItem, start: int, end: int) -> None:
        """Make lines ``start``..``end`` (a stub, a docstring) part of ``item``; a comment line between them and the
        item is the user's (``loose``)."""
        item.loose += [n for n in range(item.end_line + 1, start) if self.lines[n - 1].lstrip().startswith("#")]
        item.end_line = max(item.end_line, end)

    def inner_comment(self, comment: _Comment, around: ast.stmt, item: ClassItem | None) -> None:
        """A marker or stub line inside a top-level statement's lines."""
        if comment.kind == "bad":
            self.bad_stub(comment)
        elif not isinstance(around, ast.ClassDef):
            what = "section marker" if comment.kind == "marker" else "read-only line"
            self.comment_error(comment, f"{what} inside a statement")
        elif comment.kind == "marker":
            self.comment_error(comment, f"section marker inside class {around.name}")
        elif item is not None:
            self.class_stub(item, comment)

    def outer_comment(self, comment: _Comment, model: TextModel, current: ClassItem | None, last: object):
        if comment.kind == "bad":
            self.bad_stub(comment)
        elif comment.col > 0:
            if current is None:
                self.comment_error(comment, OUTSIDE)
            elif comment.kind == "marker":
                self.comment_error(comment, f"section marker inside class {current.name}")
            else:
                self.class_stub(current, comment)
            return current, last
        elif comment.kind == "marker":
            if len(model.sections) == 1 and model.sections[0].package is None and not model.sections[0].items:
                model.sections.pop()
            model.sections.append(Section(_MARKER.match(comment.text).group(1).strip(), line=comment.line))
            return None, comment
        else:
            stub = self.stub(comment)
            model.sections[-1].items.append(stub)
            return None, stub
        return current, last

    # --- top-level statements ---

    def statement(self, node: ast.stmt, model: TextModel, last: object) -> object:
        """Read one top-level statement into the current section; returns what a docstring after it binds to."""
        items: list[Item] = model.sections[-1].items
        try:
            if _is_doc(node):
                notes = self.doc(node)
                if last is None and model.notes is None:
                    model.notes = notes
                elif isinstance(last, TypedefItem) and last.notes is None:
                    last.notes = notes
                    self.extend(last, node.lineno, node.end_lineno)
                else:
                    self.node_error(node, NOTHING)
                return node
            if isinstance(node, ast.ClassDef):
                item = self.klass(node)
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                item = self.typedef(node)
            elif isinstance(node, ast.Delete):
                dels = []
                for target in node.targets:
                    name = dotted_name(target)
                    if name is None:
                        raise _Unreadable(target, TOP_LEVEL.format(self.segment(node)))
                    dels.append(DelItem(name, node.lineno))
                items.extend(dels)
                return dels[-1]
            else:
                raise _Unreadable(node, TOP_LEVEL.format(self.segment(node)))
        except _Unreadable as e:
            self.node_error(e.node, e.message)
            return node
        items.append(item)
        return item

    def doc(self, node: ast.Expr) -> str | None:
        """Notes from a docstring; an empty one means none, as in the model."""
        return decode_docstring(node.value.value, self.chars(node.lineno, node.col_offset)) or None

    def typedef(self, node: ast.Assign) -> TypedefItem:
        value = node.value
        item = TypedefItem(node.targets[0].id, None, line=node.lineno, start_line=node.lineno, end_line=node.end_lineno)
        unreadable = _Unreadable(value, TYPEDEF.format(self.segment(value)))
        if _subscript(value, "Annotated"):
            parts = value.slice.elts if isinstance(value.slice, ast.Tuple) else []
            if len(parts) < 2:
                raise unreadable
            item.base = self.typedef_base(parts[0], unreadable)
            for part in parts[1:]:
                name = _call_name(part)
                if name == "Field" and not part.args:
                    self.tags(part.keywords, item.tags)
                elif name == "stereotype":
                    item.stereotypes += self.stereotypes(part)
                else:
                    raise unreadable
        else:
            item.base = self.typedef_base(value, unreadable)
        return item

    def typedef_base(self, node: ast.expr, unreadable: _Unreadable) -> TypeRef | None:
        if isinstance(node, ast.Constant) and node.value is Ellipsis:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return self.ref(node, node.value, True)
        name = dotted_name(node)
        if name is None or not bare_allowed(name, self.reserved):
            raise unreadable
        return self.ref(node, name)

    # --- classes ---

    def klass(self, node: ast.ClassDef) -> ClassItem:
        start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        item = ClassItem(node.name, line=node.lineno, start_line=start, end_line=node.end_lineno)
        if node.type_params:
            raise _Unreadable(node, TOP_LEVEL.format(self.segment(node)))
        if node.keywords:
            raise _Unreadable(node.keywords[0], BASE.format(self.segment(node.keywords[0])))
        for decorator in node.decorator_list:
            name = _call_name(decorator)
            if name == "stereotype":
                item.stereotypes += self.stereotypes(decorator)
            elif name == "tags" and not decorator.args:
                self.tags(decorator.keywords, item.tags)
            else:
                raise _Unreadable(decorator, DECORATOR.format(self.segment(decorator)))
        for base in node.bases:
            name = dotted_name(base)
            if name in ELEMENT_WORDS and item.element_type == "Class":
                item.element_type = ELEMENT_WORDS[name]
            elif name in self.kind_words and item.kind_word is None:
                item.kind_word = name
            elif name in ELEMENT_WORDS or name in self.kind_words:
                raise _Unreadable(base, f"{name}: a class has one kind")
            elif name is not None and bare_allowed(name, self.reserved):
                item.bases.append(self.ref(base, name))
            elif isinstance(base, ast.Constant) and isinstance(base.value, str):
                item.bases.append(self.ref(base, base.value, True))
            else:
                raise _Unreadable(base, BASE.format(self.segment(base)))
        previous: AttrItem | LiteralItem | None = None
        for index, statement in enumerate(node.body):
            try:
                previous = self.member(item, statement, index, previous)
            except _Unreadable as e:
                self.node_error(e.node, e.message)
                previous = None
        if item.attributes and item.literals:
            self.node_error(node, f"{item.name} mixes attributes and enum literals")
        return item

    def member(self, item: ClassItem, node: ast.stmt, index: int, previous):
        """Read one statement of a class body; returns what a docstring after it binds to."""
        if _is_doc(node):
            notes = self.doc(node)
            if index == 0:
                item.notes = notes
            elif previous is not None and previous.notes is None:
                previous.notes = notes
            else:
                raise _Unreadable(node, NOTHING)
            return None
        if isinstance(node, ast.Pass) or (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and node.value.value is Ellipsis
        ):
            return None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            attribute = self.attribute(node)
            item.attributes.append(attribute)
            return attribute
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Name):
            literal = LiteralItem(node.value.id, line=node.lineno)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            literal = LiteralItem(node.targets[0].id, self.value(node.value), line=node.lineno)
        else:
            raise _Unreadable(node, IN_CLASS.format(self.segment(node)))
        item.literals.append(literal)
        return literal

    def attribute(self, node: ast.AnnAssign) -> AttrItem:
        annotation = node.annotation
        item = AttrItem(node.target.id, None, line=node.lineno)
        if _subscript(annotation, "Annotated"):
            parts = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else []
            if len(parts) != 2 or _call_name(parts[1]) != "stereotype":
                raise _Unreadable(annotation, TYPE.format(self.segment(annotation)))
            item.stereotypes = self.stereotypes(parts[1])
            inner = parts[0]
        else:
            inner = annotation
        item.type, item.lower, item.upper = self.multiplicity(inner, annotation)
        value = node.value
        if value is None:
            return item
        if _call_name(value) == "Field" and not value.args:
            defaults: list[str | None] = []
            self.tags(value.keywords, item.tags, defaults)
            item.default = defaults[0] if defaults else None
        else:
            item.default = self.value(value)
        return item

    def multiplicity(self, node: ast.expr, annotation: ast.expr) -> tuple[TypeRef | None, str, str]:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            if isinstance(node.right, ast.Constant) and node.right.value is None:
                return self.type_name(node.left, annotation), "0", "1"
        elif _subscript(node, "list") and not isinstance(node.slice, ast.Tuple):
            return self.type_name(node.slice, annotation), "0", "*"
        elif _call_name(node) == "conlist" and len(node.args) == 1:
            bounds = {"min_items": "0", "max_items": "*"}
            for keyword in node.keywords:
                if keyword.arg not in bounds:
                    raise _Unreadable(annotation, TYPE.format(self.segment(annotation)))
                bound = self.value(keyword.value)
                if bound is None:
                    raise _Unreadable(keyword.value, VALUE.format(self.segment(keyword.value)))
                bounds[keyword.arg] = bound
            return self.type_name(node.args[0], annotation), bounds["min_items"], bounds["max_items"]
        return self.type_name(node, annotation), "1", "1"

    def type_name(self, node: ast.expr, annotation: ast.expr) -> TypeRef | None:
        """A type as written: a (dotted) name not reserved, or a string; ``""`` is no type."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return self.ref(node, node.value, True) if node.value else None
        name = dotted_name(node)
        if name is None or not bare_allowed(name, self.reserved):
            raise _Unreadable(annotation, TYPE.format(self.segment(annotation)))
        return self.ref(node, name)

    def ref(self, node: ast.expr, text: str, quoted: bool = False) -> TypeRef:
        """A type or base as written, with the range it was read from."""
        line, end_line = node.lineno, node.end_lineno
        return TypeRef(
            text,
            quoted,
            line,
            self.col(line, self.chars(line, node.col_offset)),
            end_line,
            self.col(end_line, self.chars(end_line, node.end_col_offset)),
        )

    # --- values, tags, stereotypes ---

    def value(self, node: ast.expr) -> str | None:
        try:
            return value_text(node, self.lines)
        except ValueError:
            raise _Unreadable(node, VALUE.format(self.segment(node))) from None

    def tags(self, keywords: list[ast.keyword], tags: dict, defaults: list | None = None) -> None:
        """``k=v`` and ``**{"k": v}`` into ``tags``; with ``defaults``, ``default=`` is the initial value instead."""
        for keyword in keywords:
            if keyword.arg is not None:
                if defaults is not None and keyword.arg == "default":
                    defaults.append(self.value(keyword.value))
                    continue
                self.tag(tags, keyword.arg, keyword.value, keyword)
            elif isinstance(keyword.value, ast.Dict):
                for key, value in zip(keyword.value.keys, keyword.value.values):
                    if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                        raise _Unreadable(key or value, TAGS.format(self.segment(key or value)))
                    self.tag(tags, key.value, value, key)
            else:
                raise _Unreadable(keyword, TAGS.format(self.segment(keyword)))

    def tag(self, tags: dict, name: str, value: ast.expr, at: ast.AST) -> None:
        if name in tags:
            raise _Unreadable(at, f"tag {name} given twice")
        tags[name] = self.value(value)

    def stereotypes(self, call: ast.Call) -> list[str]:
        if call.keywords:
            raise _Unreadable(call, STEREOTYPES.format(self.segment(call)))
        names = []
        for arg in call.args:
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value):
                raise _Unreadable(arg, STEREOTYPES.format(self.segment(arg)))
            names.append(arg.value)
        return names


def parse(text: str, profile: TextProfile) -> ParseResult:
    """The ``TextModel`` a package or diagram text describes, or the errors that stop it being read."""
    try:
        return _Parser(text, profile).run()
    except (RecursionError, MemoryError, UnicodeError, ValueError) as e:
        message = "the text is nested too deeply" if isinstance(e, RecursionError) else f"can't read the text: {e}"
        return ParseResult(None, [TextError(1, 1, 1, 2, message)])
