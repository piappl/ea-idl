"""Text -> TextModel: the parser inverts the renderer and reports exact positions."""

import dataclasses
from pathlib import Path

import pytest

from eacore.catalogue import TextProfile
from eaedit.index import index_for
from eaedit.session import Session
from eaedit.text import (
    AttrItem,
    ClassItem,
    DelItem,
    LiteralItem,
    Section,
    StubItem,
    TextModel,
    TypedefItem,
    TypeRef,
    build_diagram,
    build_package,
    format_text,
    profile_for,
)
from eaedit.text.notation import is_name
from eaedit.text.parse import TextError, parse, stub_error

PROFILE = TextProfile(
    kind_words={
        "Struct": "IDL::idlStruct",
        "Union": "IDL::idlUnion",
        "Enum": "IDL::idlEnum",
        "Map": "IDL::idlMap",
        "Typedef": "IDL::idlTypedef",
    },
    typedef_stereotypes=["IDL::idlTypedef"],
    enum_stereotypes=["IDL::idlEnum"],
)


def ok(text: str) -> TextModel:
    result = parse(text, PROFILE)
    assert result.errors == []
    assert result.model is not None
    return result.model


def items(text: str) -> list:
    return ok(text).sections[0].items


def only(text: str):
    found = items(text)
    assert len(found) == 1
    return found[0]


def errors(text: str) -> list[TextError]:
    result = parse(text, PROFILE)
    assert result.model is None
    assert result.errors
    return result.errors


def one_error(text: str) -> TextError:
    found = errors(text)
    assert len(found) == 1, found
    return found[0]


# --- notation rows ---


def test_header_and_package_notes():
    model = ok('# package core.data «DataModel»\n"""Package notes"""\n')
    assert model.header == "# package core.data «DataModel»"
    assert model.notes == "Package notes"
    assert model.sections == [Section(None, [])]


def test_multi_line_notes():
    model = ok('"""\nfirst\n  second\n\nthird\n"""\n')
    assert model.notes == "first\n  second\n\nthird"


def test_empty_text():
    model = ok("")
    assert model == TextModel(None, [Section(None, [])], None)


def test_class_kind_word_and_notes():
    item = only('class Store(Struct):\n    """Holds things"""\n')
    assert item == ClassItem("Store", kind_word="Struct", notes="Holds things", line=1)


def test_plain_class_and_ellipsis():
    assert only("class Message:\n    ...\n") == ClassItem("Message", line=1)
    assert only("class Message:\n    pass\n") == ClassItem("Message", line=1)


def test_bases_bare_dotted_and_qualified():
    item = only('class X(Struct, Base, L7.Message, "Model::core msg::Message"):\n    ...\n')
    assert item.kind_word == "Struct"
    assert item.bases == [TypeRef("Base"), TypeRef("L7.Message"), TypeRef("Model::core msg::Message", True)]
    assert item.bases[2].qualified and not item.bases[2].raw


def test_kind_word_not_in_profile_is_a_base():
    model = parse("class X(Struct):\n    ...\n", TextProfile()).model
    assert model.sections[0].items[0] == ClassItem("X", bases=[TypeRef("Struct")], line=1)


def test_element_word():
    item = only("class Colour(Enumeration):\n    RED\n")
    assert item.element_type == "Enumeration"
    assert item.literals == [LiteralItem("RED", line=2)]


def test_multiplicities():
    item = only(
        "class S(Struct):\n"
        "    a: T\n"
        "    b: T | None\n"
        "    c: list[T]\n"
        "    d: conlist(T, min_items=1, max_items=5)\n"
        "    e: conlist(T, max_items=5)\n"
        "    f: conlist(T, min_items=1)\n"
        '    g: conlist(T, min_items=2, max_items="n")\n'
    )
    got = [(a.name, a.type.text, a.type.quoted, a.lower, a.upper, a.line) for a in item.attributes]
    assert got == [
        ("a", "T", False, "1", "1", 2),
        ("b", "T", False, "0", "1", 3),
        ("c", "T", False, "0", "*", 4),
        ("d", "T", False, "1", "5", 5),
        ("e", "T", False, "0", "5", 6),
        ("f", "T", False, "1", "*", 7),
        ("g", "T", False, "2", "n", 8),
    ]


def test_types_dotted_quoted_and_empty():
    item = only(
        "class S:\n"
        "    a: core.message.Message\n"
        '    b: "unsigned long"\n'
        '    c: "Model::core msg::Message" | None\n'
        '    d: ""\n'
        '    e: "list"\n'
    )
    assert [a.type for a in item.attributes] == [
        TypeRef("core.message.Message"),
        TypeRef("unsigned long", True),
        TypeRef("Model::core msg::Message", True),
        None,
        TypeRef("list", True),
    ]
    assert item.attributes[1].type.raw and item.attributes[2].type.qualified


def test_attribute_notes_default_and_tags():
    item = only(
        "class S(Struct):\n"
        "    a: long = 5\n"
        '    """the a"""\n'
        "    b: Kind = Kind_ONE\n"
        '    c: string = "x y"\n'
        '    d: "unsigned long" | None = Field(default=7, k=None, n=-3, **{"default": "d", "my tag": ""})\n'
        "    e: long = -1.5\n"
    )
    a, b, c, d, e = item.attributes
    assert a == AttrItem("a", TypeRef("long"), default="5", notes="the a", line=2)
    assert b.default == "Kind_ONE"
    assert c.default == "x y"
    assert d == AttrItem(
        "d", TypeRef("unsigned long", True), "0", "1", "7", {"k": None, "n": "-3", "default": "d", "my tag": ""}, line=6
    )
    assert e.default == "-1.5"


def test_attribute_stereotypes():
    item = only('class S:\n    a: Annotated[conlist(Identifier, max_items=5), stereotype("optional", "IDL::x")]\n')
    assert item.attributes == [
        AttrItem("a", TypeRef("Identifier"), "0", "5", stereotypes=["optional", "IDL::x"], line=2)
    ]


def test_typedefs():
    found = items(
        "Name = string\n"
        "Gone = ...\n"
        'Children = "sequence<Node>"\n'
        "Ref = core.Name\n"
        'GUID = Annotated[string, Field(pattern="[0-9]", max_items=3), stereotype("x")]\n'
        '"""typedef notes"""\n'
        'Two = Annotated[octet, stereotype("y")]\n'
    )
    assert found == [
        TypedefItem("Name", TypeRef("string"), line=1),
        TypedefItem("Gone", None, line=2),
        TypedefItem("Children", TypeRef("sequence<Node>", True), line=3),
        TypedefItem("Ref", TypeRef("core.Name"), line=4),
        TypedefItem("GUID", TypeRef("string"), {"pattern": "[0-9]", "max_items": "3"}, ["x"], "typedef notes", line=5),
        TypedefItem("Two", TypeRef("octet"), stereotypes=["y"], line=7),
    ]


def test_typedef_with_empty_base_text():
    assert only('X = ""\n') == TypedefItem("X", TypeRef("", True), line=1)


def test_class_decorators():
    item = only(
        '@stereotype("collapse", "P::other")\n@tags(n=5, s="a", **{"my tag": None})\nclass U(Union):\n    ...\n'
    )
    assert item.stereotypes == ["collapse", "P::other"]
    assert item.tags == {"n": "5", "s": "a", "my tag": None}
    assert item.line == 3


def test_enum_literals():
    item = only('class E(Enum):\n    A\n    """first"""\n    B = 3\n    C = -1\n    D = "x"\n')
    assert item.literals == [
        LiteralItem("A", notes="first", line=2),
        LiteralItem("B", "3", line=4),
        LiteralItem("C", "-1", line=5),
        LiteralItem("D", "x", line=6),
    ]
    assert item.attributes == []


def test_del():
    assert items("del X\ndel core.Y, Z\n") == [DelItem("X", 1), DelItem("core.Y", 2), DelItem("Z", 2)]


def test_sections_and_stubs():
    model = ok(
        "# diagram d in core.data\n"
        '"""Diagram notes"""\n'
        "\n"
        "# %% core.data\n"
        "\n"
        '# read-only: Note "A note"\n'
        "\n"
        "class Node(Struct):\n"
        "    id: Identifier\n"
        "    # read-only: Part id\n"
        "\n"
        "# %% core msg.types\n"
        "\n"
        "Identifier = string\n"
        "# an ordinary comment\n"
    )
    assert model.header == "# diagram d in core.data"
    assert model.notes == "Diagram notes"
    assert model.sections == [
        Section(
            "core.data",
            [
                StubItem('# read-only: Note "A note"', line=6),
                ClassItem(
                    "Node",
                    kind_word="Struct",
                    attributes=[AttrItem("id", TypeRef("Identifier"), line=9)],
                    stubs=[StubItem("# read-only: Part id", line=10)],
                    line=8,
                ),
            ],
        ),
        Section("core msg.types", [TypedefItem("Identifier", TypeRef("string"), line=14)]),
    ]


def test_class_stubs_before_ellipsis():
    item = only("class R:\n    # read-only: Part A «Role»\n    # read-only: Part B\n    ...\n")
    assert item.stubs == [StubItem("# read-only: Part A «Role»", line=2), StubItem("# read-only: Part B", line=3)]


def test_items_before_first_section_keep_a_none_section():
    model = ok("class A:\n    ...\n\n# %% p\n\nclass B:\n    ...\n")
    assert [s.package for s in model.sections] == [None, "p"]


def test_stub_columns_are_recorded():
    item = only("class R:\n    # read-only: Part A\n    ...\n")
    assert item.stubs[0].col == 5


# --- errors, with exact positions (1-based lines and columns; end column exclusive, UTF-16 units) ---


def test_syntax_error_mid_edit():
    assert one_error("class S(Struct):\n    one: \n") == TextError(2, 10, 2, 11, "invalid syntax")


def test_unclosed_docstring():
    err = one_error('class S:\n    """open\n')
    assert (err.line, err.col) == (2, 5)
    assert "unterminated" in err.message


def test_tabs():
    assert one_error("class S:\n\ta: T\n") == TextError(2, 1, 2, 2, "use spaces")


def test_tab_inside_docstring_is_text():
    item = only('class S:\n    """\n    a\tb\n\tc\n    """\n')
    assert item.notes == "a\tb\n\tc"


def test_mixed_tab_error_is_use_spaces():
    err = one_error("class S:\n    a: T\n\tb: T\n")
    assert (err.line, err.message) == (3, "use spaces")


def test_unknown_top_level_statement():
    assert one_error("import os\n") == TextError(
        1,
        1,
        1,
        10,
        'expected class, typedef (Name = Type), @stereotype/@tags, del Name, or """notes""" – got: import os',
    )


def test_unknown_class_statement():
    assert one_error("class S:\n    print(x)\n") == TextError(
        2, 5, 2, 13, 'can\'t read "print(x)" – attributes are  name: Type'
    )


def test_bad_typedef():
    assert one_error("X = dict[str, int]\n") == TextError(
        1,
        5,
        1,
        19,
        'can\'t read typedef "dict[str, int]" – use Name = Type or Name = Annotated[Type, Field(...)]',
    )


def test_bad_attribute_type():
    err = one_error("class S:\n    a: dict[str, int]\n")
    assert (err.line, err.col, err.end_line, err.end_col) == (2, 8, 2, 22)
    assert err.message.startswith('can\'t read type "dict[str, int]"')


def test_bad_value():
    err = one_error("class S:\n    a: long = 1 + 2\n")
    assert (err.line, err.col, err.end_col) == (2, 15, 20)
    assert err.message.startswith('can\'t read value "1 + 2"')


def test_bad_decorator():
    err = one_error("@dataclass\nclass S:\n    ...\n")
    assert (err.line, err.col, err.end_line, err.end_col) == (1, 2, 1, 11)
    assert err.message.startswith('can\'t read decorator "dataclass"')


def test_docstring_belongs_to_nothing():
    assert one_error('class S:\n    ...\n"""stray"""\n') == TextError(3, 1, 3, 12, "docstring here belongs to nothing")
    assert one_error('class S:\n    a: T\n    """one"""\n    """two"""\n').message == (
        "docstring here belongs to nothing"
    )


def test_indented_stub_outside_a_class():
    assert one_error("X = string\n    # read-only: Part A\n") == TextError(2, 5, 2, 24, "indented line outside a class")


def test_edited_stub_prefix():
    assert one_error("#read-only: Part Asset1 «ResourceRole»\n") == TextError(
        1, 1, 1, 39, "read-only: Part Asset1 can't be edited in text"
    )


def test_stub_error_helper():
    item = only("class R:\n    # read-only: Part Asset1 «ResourceRole»\n    ...\n")
    assert stub_error(item.stubs[0]) == TextError(2, 5, 2, 44, "read-only: Part Asset1 can't be edited in text")
    note = StubItem('# read-only: Note "Random note."', line=4)
    assert stub_error(note).message == 'read-only: Note "Random note." can\'t be edited in text'


def test_attributes_and_literals_mixed():
    err = one_error("class E(Enum):\n    A\n    b: T\n")
    assert (err.line, err.col, err.end_line, err.end_col) == (1, 1, 3, 9)
    assert err.message == "E mixes attributes and enum literals"


def test_section_marker_inside_class():
    err = one_error("class S:\n    a: T\n# %% p\n    b: T\n")
    assert (err.line, err.col, err.end_col) == (3, 1, 7)
    assert err.message == "section marker inside class S"


def test_all_errors_are_reported():
    found = errors("import os\nclass S:\n    print(x)\n")
    assert [e.line for e in found] == [1, 3]


def test_columns_count_utf16_units_of_non_ascii():
    err = one_error("class Größe:\n    näme: long = 1 + 2\n")
    assert (err.line, err.col, err.end_col) == (2, 18, 23)
    err = one_error('class S:\n    a: "😀" = 1 + 2\n')
    assert (err.line, err.col, err.end_col) == (2, 15, 20)


# --- line ends, BOM, non-ASCII ---


TEXT = (
    "# package p\n"
    '"""\nNotes with ü and\n  indent\n"""\n'
    "\n"
    "class Größe(Struct):\n"
    '    """Ärger"""\n'
    "    wert: long = 5\n"
    '    """\n    two\n    lines\n    """\n'
)


def test_crlf_and_bom_parse_the_same():
    plain = ok(TEXT)
    assert ok("\ufeff" + TEXT.replace("\n", "\r\n")) == plain
    assert ok(TEXT.replace("\n", "\r")) == plain
    assert plain.notes == "Notes with ü and\n  indent"
    cls = plain.sections[0].items[0]
    assert cls.name == "Größe" and cls.notes == "Ärger"
    assert cls.attributes[0].notes == "two\nlines"


def test_trailing_spaces_are_ignored_outside_strings():
    spaced = "\n".join(
        line + "  " if line.startswith(("#", "class", "    wert")) else line for line in TEXT.split("\n")
    )
    assert ok(spaced) == ok(TEXT)


def test_name_python_would_normalise_is_not_a_name():
    assert not is_name("ﬁle")  # NFKC turns the ligature into "file"
    assert is_name("Größe")


def test_synthetic_model_round_trips():
    model = TextModel(
        "two\nlines",
        [
            Section(
                "pkg.sub",
                [
                    ClassItem(
                        "Colour",
                        element_type="Enumeration",
                        literals=[LiteralItem("RED", notes="warm"), LiteralItem("BLUE", "3")],
                        tags={"my tag": "x", "n": "5"},
                    ),
                    ClassItem(
                        "Thing",
                        kind_word="Struct",
                        bases=[TypeRef("other.Base"), TypeRef("Model::a b::C", True)],
                        stereotypes=["s1", "P::s2"],
                        notes='ends with "quote" and \\ and """ and \r',
                        attributes=[
                            AttrItem(
                                "a",
                                TypeRef("unsigned long", True),
                                "0",
                                "1",
                                default="7",
                                tags={"default": "d", "k": None},
                            ),
                            AttrItem("b", None, "2", "2", notes="\n\nlead\n  x\n"),
                            AttrItem("c", TypeRef("list", True), "1", "n", stereotypes=["s"]),
                            AttrItem("d", TypeRef("Identifier", True)),
                        ],
                        stubs=[StubItem("# read-only: Part p")],
                    ),
                    TypedefItem("Unknown", None, tags={"k": ""}),
                    DelItem("Gone"),
                ],
            ),
            Section("other", [StubItem('# read-only: Note "n"'), StubItem("# read-only: Part q")]),
        ],
        "# diagram d in pkg.sub",
    )
    text = format_text(model)
    assert parse(text, PROFILE).model == model


# --- the round trip over the test model ---


@pytest.fixture(scope="module")
def session():
    s = Session.open(Path(__file__).resolve().parents[2] / "data" / "nafv4.qea")
    yield s
    s.backend.close()


def without_guids(value):
    if isinstance(value, list):
        return [without_guids(v) for v in value]
    if dataclasses.is_dataclass(value):
        changes = {f.name: without_guids(getattr(value, f.name)) for f in dataclasses.fields(value)}
        for key in ("guid", "element_guid"):
            if key in changes:
                changes[key] = None
        return dataclasses.replace(value, **changes)
    return value


def views(session):
    ix = index_for(session)
    for p in [p for kids in ix.children_packages.values() for p in kids]:
        yield build_package(session, p.values["attr_ea_guid"])
    for d in session.working.records("t_diagram"):
        yield build_diagram(session, d.values["attr_ea_guid"])


def test_every_nafv4_package_and_diagram_round_trips(session):
    profile = profile_for(session)
    count = 0
    for model in views(session):
        text = format_text(model)
        expected = without_guids(model)
        result = parse(text, profile)
        assert result.errors == []
        assert result.model == expected, text
        assert parse("\ufeff" + text.replace("\n", "\r\n"), profile).model == expected
        count += 1
    assert count > 10


# --- more errors ---


def test_tag_given_twice():
    err = one_error('class S:\n    a: T = Field(k=1, **{"k": 2})\n')
    assert (err.line, err.col, err.end_col, err.message) == (2, 26, 29, "tag k given twice")


def test_second_kind_word():
    err = one_error("class S(Struct, Union):\n    ...\n")
    assert (err.line, err.col, err.end_col, err.message) == (1, 17, 22, "Union: a class has one kind")


def test_quoted_kind_word_is_a_base():
    assert only('class S("Struct"):\n    ...\n').bases == [TypeRef("Struct", True)]


def test_bad_base_and_stereotype_arguments():
    assert one_error("class S(f(x)):\n    ...\n").message.startswith('can\'t read base "f(x)"')
    assert one_error("@stereotype(1)\nclass S:\n    ...\n").message.startswith('can\'t read "1" – stereotypes')
    assert one_error("@tags(1)\nclass S:\n    ...\n").message.startswith("can't read decorator")


def test_marker_indented_after_class():
    err = one_error("class S:\n    a: T\n    # %% p\n")
    assert (err.line, err.col, err.message) == (3, 5, "section marker inside class S")


def test_marker_indented_outside_class():
    assert one_error("X = T\n    # %% p\n").message == "indented line outside a class"


def test_notes_only_before_everything():
    assert one_error('# read-only: Note "n"\n"""late"""\n').message == "docstring here belongs to nothing"
    assert one_error('# %% p\n"""late"""\n').message == "docstring here belongs to nothing"


def test_typedef_notes_once():
    assert one_error('X = T\n"""a"""\n"""b"""\n').line == 3


def test_empty_docstring_is_no_notes():
    assert only('class S:\n    """"""\n').notes is None


# --- review round 1 ---


def test_stub_names_with_line_breaks_and_trailing_space_round_trip(nafv4_path):
    s = Session.open(nafv4_path)
    try:
        ix = index_for(s)
        parts = {e.values["attr_name"]: e for rows in ix.elements_by_name.values() for e in rows}
        s.run("update_element", el=parts["Asset1"].values["attr_ea_guid"], name="Asset1 ")
        s.run("update_element", el=parts["Asset2"].values["attr_ea_guid"], name="two\nlines\x01\u2028x")
        s.run("update_element", el=parts["InteractionFragment1"].values["attr_ea_guid"], name="end \n")
        profile = profile_for(s)
        for model in views(s):
            text = format_text(model)
            assert parse(text, profile).model == without_guids(model), text
        lines = format_text(build_package(s, "Model::p2")).split("\n")
        assert "    # read-only: Part Asset1  «ResourceRole»" in lines
        assert "    # read-only: Part two lines x «ResourceRole»" in lines
        assert "# read-only: InteractionFragment end" in format_text(build_package(s, "Model::p6")).split("\n")
    finally:
        s.backend.close()


def test_comment_text_is_normalised_like_the_renderer():
    item = only("class R:\n    # read-only: Part A\x0c  \n    ...\n")
    assert item.stubs[0].text == "# read-only: Part A"


@pytest.mark.parametrize("notes", ['x"""', '"""', 'x""""', 'a"""b"', '"', 'x""', "a\u2028b\x85c", '"""\n""""\n"'])
def test_notes_with_quotes_round_trip(notes):
    model = TextModel(
        notes,
        [
            Section(
                None,
                [
                    ClassItem("C", notes=notes, attributes=[AttrItem("a", TypeRef("long"), notes=notes)]),
                    TypedefItem("T", TypeRef("string"), notes=notes),
                ],
            )
        ],
    )
    text = format_text(model)
    assert parse(text, PROFILE).model == model, text


def test_bare_reserved_words_are_not_types():
    for text, col, end in [
        ("class S:\n    a: list\n", 8, 12),
        ("class S:\n    a: Struct\n", 8, 14),
        ("class S:\n    a: Enumeration | None\n", 8, 26),
        ("class S:\n    a: list[None]\n", 8, 18),
    ]:
        err = one_error(text)
        assert (err.line, err.col, err.end_col) == (2, col, end)
        assert err.message.startswith("can't read type")
    assert one_error("X = Field\n").message.startswith('can\'t read typedef "Field"')
    assert one_error("class S(Annotated):\n    ...\n").message.startswith('can\'t read base "Annotated"')
    assert only('class S:\n    a: "list"\n').attributes[0].type == TypeRef("list", True)


def test_parse_never_raises():
    for text in ['x = "\x00"\n', "-" * 200000 + "1\n", "X = " + "[" * 5000 + "]" * 5000 + "\n"]:
        result = parse(text, PROFILE)
        assert result.model is None and len(result.errors) == 1
        assert result.errors[0].line == 1


def test_only_read_only_colon_comments_are_stubs():
    model = ok("# read-only stuff explained\nclass S:\n    ...\n")
    assert model.header == "# read-only stuff explained"
    assert one_error("# Read-Only : Part X\n").message == "read-only: Part X can't be edited in text"


def test_names_python_would_normalise_are_flagged():
    assert one_error("class ﬁle:\n    ...\n") == TextError(1, 7, 1, 10, "write the name as file")
    assert one_error("class S:\n    a: ﬁle\n") == TextError(2, 8, 2, 11, "write the name as file")


def test_more_error_positions():
    def at(text):
        err = one_error(text)
        return (err.line, err.col, err.end_line, err.end_col, err.message.split(" – ")[0])

    assert at("class S(f(x)):\n    ...\n") == (1, 9, 1, 13, 'can\'t read base "f(x)"')
    assert at("@stereotype(1)\nclass S:\n    ...\n") == (1, 13, 1, 14, 'can\'t read "1"')
    assert at("@tags(**x)\nclass S:\n    ...\n") == (1, 7, 1, 10, 'can\'t read "**x"')
    assert at("class S:\n    a: T = Field(**x)\n") == (2, 18, 2, 21, 'can\'t read "**x"')
    assert at("class S:\n    a: conlist(T, size=3)\n") == (2, 8, 2, 26, 'can\'t read type "conlist(T, size=3)"')
    assert at("class S:\n    a: conlist(T, max_items=None)\n") == (2, 29, 2, 33, 'can\'t read value "None"')
    inside = "X = Annotated[\n    string,\n    {}\n    Field(k=1),\n]\n"
    assert at(inside.format("# read-only: Part A")) == (3, 5, 3, 24, "read-only line inside a statement")
    assert at(inside.format("# %% p")) == (3, 5, 3, 11, "section marker inside a statement")
    assert at("X = Annotated[string, Foo(k=1)]\n") == (1, 5, 1, 32, 'can\'t read typedef "Annotated[string, Foo(k=1)]"')
    assert at("class S(metaclass=M):\n    ...\n") == (1, 9, 1, 20, 'can\'t read base "metaclass=M"')
    err = one_error('class S:\n    """open\n    a: T\n')
    assert (err.line, err.col, err.end_line, err.end_col) == (2, 5, 3, 9)


def test_item_spans_are_its_own_lines():
    text = (
        '@stereotype("collapse")\n'  # 1
        "class A(Struct):\n"  # 2
        "    a: long\n"  # 3
        '    # read-only: Note "n"\n'  # 4
        "# a comment of the user's\n"  # 5
        "\n"  # 6
        "T = long\n"  # 7
        '"""T\'s notes."""\n'  # 8
        "# another\n"  # 9
        "U = long\n"  # 10
    )
    result = parse(text, PROFILE)
    assert result.errors == []
    a, t, u = result.model.sections[0].items
    assert (a.start_line, a.line, a.end_line) == (1, 2, 4)
    assert (t.start_line, t.end_line) == (7, 8)
    assert (u.start_line, u.end_line) == (10, 10)


def test_comments_between_parts_of_an_item_are_noted():
    text = (
        "class A(Struct):\n"  # 1
        "    a: long\n"  # 2
        "# between body and stub\n"  # 3
        '    # read-only: Note "n"\n'  # 4
        "\n"  # 5
        "T = long\n"  # 6
        "# between typedef and docstring\n"  # 7
        '"""T\'s notes."""\n'  # 8
    )
    result = parse(text, PROFILE)
    assert result.errors == []
    a, t = result.model.sections[0].items
    assert (a.start_line, a.end_line, a.loose) == (1, 4, [3])
    assert (t.start_line, t.end_line, t.loose) == (6, 8, [7])
