"""Model -> text: the pydantic-style notation of a package or a diagram."""

import ast

import pytest

from eacore.catalogue import Catalogue, ImpliedStereotype, Source, TextProfile, load_yaml_all, save_yaml_all
from eaedit.catalogue.merge import by_profile, merge
from eaedit.session import Session
from eaedit.text import (
    ClassItem,
    StubItem,
    TypedefItem,
    build_package,
    profile_for,
    render_diagram,
    render_package,
)
from eaedit.text.names import Names
from eaedit.text.profile import class_kind_words
from eaedit.text.notation import (
    decode_docstring,
    docstring_lines,
    TypeRef,
    normal_bounds,
    py_str,
    type_source,
    value_source,
    value_text,
)
from eaedit.index import index_for


@pytest.fixture(scope="module")
def session():
    from pathlib import Path

    s = Session.open(Path(__file__).resolve().parents[2] / "data" / "nafv4.qea")
    yield s
    s.backend.close()


@pytest.fixture(scope="module")
def data_text(session):
    return render_package(session, "Model::core::data")


def lines_of(text: str) -> list[str]:
    return text.split("\n")


# --- package text ---


def test_struct_header_and_multiplicities(data_text):
    lines = lines_of(data_text)
    assert "class Store(Struct):" in lines
    assert '    one: "Identifier"' in lines  # unlinked type text a bare name would link
    assert '    sequence_regular: list["Identifier"]' in lines
    assert '    sequence_upper_bound: conlist("Identifier", max_items=5)' in lines
    assert '    sequence_lower_bound: conlist("Identifier", min_items=1)' in lines
    assert '    sequence_bound: conlist("Identifier", min_items=1, max_items=5)' in lines


def test_attribute_order_is_model_order(data_text):
    lines = lines_of(data_text)
    start = lines.index("class Store(Struct):")
    names = [line.split(":")[0].strip() for line in lines[start + 1 : start + 9]]
    assert names == [
        "one",
        "sequence_regular",
        "optional_one",
        "sequence_upper_bound",
        "sequence_lower_bound",
        "sequence_bound",
        "optional_sequence",
        "optional_sequence_upper_bound",
    ]


def test_attribute_stereotypes_in_annotated(data_text):
    lines = lines_of(data_text)
    assert '    optional_one: Annotated["Identifier", stereotype("optional")]' in lines
    assert (
        '    optional_sequence_upper_bound: Annotated[conlist("Identifier", max_items=5), stereotype("optional")]'
        in lines
    )


def test_enum_literals(data_text):
    lines = lines_of(data_text)
    at = lines.index("class MeasurementTypeEnum(Enum):")
    assert lines[at + 1 : at + 3] == [
        "    MeasurementTypeEnum_TEMPERATURE_MEASUREMENT = 1",
        "    MeasurementTypeEnum_PRIMITIVE = 0",
    ]


def test_extra_stereotype_decorator_and_union(data_text):
    lines = lines_of(data_text)
    at = lines.index("class Measurement(Union):")
    assert lines[at - 1] == '@stereotype("collapse")'


def test_implied_data_element_not_written(data_text):
    assert "DataElement" not in data_text.replace("# package core.data «DataModel» (DataElement implied)", "")
    assert lines_of(data_text)[0] == "# package core.data «DataModel» (DataElement implied)"


def test_hidden_empty_stereotype_tags(data_text):
    assert "URI" not in data_text
    assert "isEncapsulated" not in data_text


def test_note_elements_are_stubs(data_text):
    assert '# read-only: Note "Various combinations of optional and multiplicity."' in lines_of(data_text)


def test_typedefs_and_tags(session):
    lines = lines_of(render_package(session, "Model::core::common::types"))
    assert "Name = string" in lines
    assert (
        "Identifier = Annotated[string, Field(pattern_ecma262="
        "'\"[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}\"')]"
    ) in lines
    assert "TemperatureMeasurement = Annotated[float, Field(minimum=-40, exclusive_maximum=100)]" in lines
    at = next(i for i, line in enumerate(lines) if line.startswith("Time = "))
    assert lines[at + 1] == '"""ISO timestamp"""'


def test_message_package(session):
    text = render_package(session, "Model::core::message")
    lines = lines_of(text)
    assert "Nationality = Annotated[string, Field(max_items=3, min_items=3)]" in lines
    at = lines.index("Nationality = Annotated[string, Field(max_items=3, min_items=3)]")
    assert lines[at + 1] == '"""Nationality is 3 letter ISO country code. """'
    assert "GUIDBytes = Annotated[octet, Field(max_items=16, min_items=16)]" in lines  # Implements=octet;
    header = next(i for i, line in enumerate(lines) if line.startswith("class MessageHeader("))
    assert lines[header + 1] == '    """Message header"""'
    assert "    message_type: MessageTypeEnum = MessageTypeEnum_MEASUREMENT" in lines
    data_message = next(i for i, line in enumerate(lines) if line.startswith("class DataMessage("))
    assert lines[data_message - 1] == '@stereotype("interface")'
    assert '    """This is a sequence"""' in lines
    assert "    body: conlist(Measurement, min_items=1, max_items=5)" in lines
    assert "    test_comment_optional: boolean | None" in lines


def test_typedef_base_that_is_not_a_name(session):
    lines = lines_of(render_package(session, "Model::core::recursion"))
    assert 'Children = "sequence<Node>"' in lines
    assert '    children: Annotated[list["Node"], stereotype("optional")]' in lines


def test_nested_part_is_a_stub_inside_its_class(session):
    lines = lines_of(render_package(session, "Model::p2"))
    at = lines.index('@stereotype("ResourceArchitecture")')
    assert lines[at + 1] == "class ResourceArchitecture:"
    assert "    # read-only: Part Asset1 «ResourceRole»" in lines
    assert "    # read-only: Part Asset2 «ResourceRole»" in lines


def test_non_classifier_is_a_stub(session):
    lines = lines_of(render_package(session, "Model::p6"))
    assert "# read-only: InteractionFragment InteractionFragment1" in lines


def test_plain_class_with_naf_stereotype(session):
    lines = lines_of(render_package(session, "Model::L7"))
    at = lines.index("class Message:")
    assert lines[at - 1] == '@stereotype("InformationElement")'


def test_sub_packages_are_listed(session):
    assert "# read-only: package data" in lines_of(render_package(session, "Model::core"))


# --- text model ---


def test_text_model_items_and_lines(session):
    model = build_package(session, "Model::core::data")
    text = render_package(session, "Model::core::data")
    (section,) = model.sections
    assert section.package is None
    store = next(i for i in section.items if isinstance(i, ClassItem) and i.name == "Store")
    assert store.kind_word == "Struct" and store.stereotypes == [] and store.bases == []
    assert store.guid
    one = store.attributes[0]
    assert (one.name, one.type, one.lower, one.upper) == ("one", TypeRef("Identifier", True), "1", "1")
    assert one.guid
    upper = store.attributes[3]
    assert (upper.lower, upper.upper) == ("0", "5")
    from eaedit.text import format_text

    formatted = format_text(model)
    assert formatted == text
    lines = lines_of(formatted)
    assert lines[store.line - 1] == "class Store(Struct):"
    assert lines[one.line - 1] == '    one: "Identifier"'
    enum = next(i for i in section.items if isinstance(i, ClassItem) and i.name == "MeasurementTypeEnum")
    assert [(lit.name, lit.value) for lit in enum.literals] == [
        ("MeasurementTypeEnum_TEMPERATURE_MEASUREMENT", "1"),
        ("MeasurementTypeEnum_PRIMITIVE", "0"),
    ]
    assert enum.attributes == []
    stubs = [i for i in section.items if isinstance(i, StubItem)]
    assert len(stubs) == 3 and all(s.element_guid for s in stubs)
    assert all(lines[s.line - 1] == s.text for s in stubs)


def test_typedef_items(session):
    model = build_package(session, "Model::core::common::types")
    by_name = {i.name: i for i in model.sections[0].items}
    ident = by_name["Identifier"]
    assert isinstance(ident, TypedefItem)
    assert ident.base == TypeRef("string")
    assert list(ident.tags) == ["pattern_ecma262"]


# --- diagram text ---


def test_diagram_sections(session):
    text = render_diagram(session, "Model::core::message::message")
    lines = lines_of(text)
    assert lines[0] == "# diagram message in core.message"
    sections = [line for line in lines if line.startswith("# %% ")]
    assert sections[0] == "# %% core.message"
    assert sections[1:] == sorted(sections[1:])
    assert len(sections) == len(set(sections))


def test_diagram_own_package_section_comes_first(session):
    for d in session.working.records("t_diagram"):
        lines = lines_of(render_diagram(session, d.values["attr_ea_guid"]))
        own = lines[0].rpartition(" in ")[2]
        assert next(line for line in lines if line.startswith("# %% ")) == f"# %% {own}"


def test_diagram_nested_part_listed_inside_its_shown_parent(session):
    lines = lines_of(render_diagram(session, "Model::p2::p2"))
    assert lines.count("    # read-only: Part Asset1 «ResourceRole»") == 1
    assert "# read-only: Part Asset1 «ResourceRole»" not in lines


# --- formatting of what nafv4 does not exercise ---


def test_format_synthetic_items():
    from eaedit.text import AttrItem, DelItem, LiteralItem, Section, TextModel, format_text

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
                        bases=[TypeRef("other.Base")],
                        attributes=[
                            AttrItem(
                                "a",
                                TypeRef("unsigned long", True),
                                "0",
                                "1",
                                default="7",
                                tags={"default": "d", "k": None},
                            ),
                            AttrItem("b", None, "2", "2"),
                        ],
                    ),
                    TypedefItem("Unknown", None),
                    DelItem("Gone"),
                ],
            )
        ],
    )
    text = format_text(model)
    ast.parse(text)
    assert text == (
        '"""\ntwo\nlines\n"""\n'
        "\n# %% pkg.sub\n"
        '\n@tags(n=5, **{"my tag": "x"})\nclass Colour(Enumeration):\n    RED\n    """warm"""\n    BLUE = 3\n'
        "\nclass Thing(Struct, other.Base):\n"
        '    a: "unsigned long" | None = Field(default=7, k=None, **{"default": "d"})\n'
        '    b: conlist("", min_items=2, max_items=2)\n'
        "\nUnknown = ...\n"
        "\ndel Gone\n"
    )
    colour = model.sections[0].items[0]
    assert text.split("\n")[colour.line - 1] == "class Colour(Enumeration):"


# --- every view parses as Python and renders deterministically ---


def test_every_package_and_diagram_is_valid_python(session):
    ix = index_for(session)
    packages = [p for kids in ix.children_packages.values() for p in kids]
    assert packages
    for p in packages:
        ast.parse(render_package(session, p.values["attr_ea_guid"]))
    for d in session.working.records("t_diagram"):
        ast.parse(render_diagram(session, d.values["attr_ea_guid"]))


def test_every_view_renders_the_same_from_a_fresh_session(session, nafv4_path):
    other = Session.open(nafv4_path)
    try:
        ix = index_for(session)
        for p in [p for kids in ix.children_packages.values() for p in kids]:
            guid = p.values["attr_ea_guid"]
            assert render_package(session, guid) == render_package(other, guid)
        for d in session.working.records("t_diagram"):
            guid = d.values["attr_ea_guid"]
            assert render_diagram(session, guid) == render_diagram(other, guid)
    finally:
        other.backend.close()


def test_nested_element_without_its_parent_on_a_diagram_is_a_stub(nafv4_path):
    s = Session.open(nafv4_path)
    try:
        ix = index_for(s)
        node = ix.elements_by_name["Node"][0]
        (part,) = [p for p in ix.nested_by_parent[node.key] if p.values["attr_name"] == "id"]
        diagram = "Model::core::recursion::recursion"
        s.run("place", diagram=diagram, element=part.values["attr_ea_guid"])
        s.run("remove_from_diagram", diagram=diagram, element=node.values["attr_ea_guid"])
        lines = lines_of(render_diagram(s, diagram))
        assert "# read-only: Part id" in lines
        assert not any(line.startswith("class Node") for line in lines)
    finally:
        s.backend.close()


# --- profile ---


def test_profile_has_idl_words_and_naf_rule(session):
    profile = profile_for(session)
    assert profile.kind_words["Struct"] == "IDL::idlStruct"
    assert profile.kind_words["Typedef"] == "IDL::idlTypedef"
    assert class_kind_words(profile) == ["Struct", "Union", "Enum", "Map"]  # a typedef is written X = T
    assert {(r.package_stereotype, r.element_stereotype) for r in profile.implied} >= {
        ("NAFv4-Core::DataModel", "NAFv4-Core::DataElement")
    }


def test_model_without_idl_stereotypes_gets_no_kind_words(nafv4_path):
    s = Session.open(nafv4_path, infer=False)
    try:
        assert profile_for(s).kind_words == {}
        assert class_kind_words(profile_for(s)) == []
        lines = lines_of(render_package(s, "Model::core::data"))
        assert "class Store:" in lines
        assert not any("(Struct)" in line for line in lines)
    finally:
        s.backend.close()


def test_catalogue_text_section_round_trips(tmp_path):
    text = TextProfile(
        kind_words={"Struct": "IDL::idlStruct"},
        implied=[ImpliedStereotype(package_stereotype="P::Pkg", element_stereotype="P::El")],
    )
    cat = Catalogue(profile="X", source=Source(kind="yaml"), text=text)
    save_yaml_all([cat], tmp_path / "c.yaml")
    assert load_yaml_all(tmp_path / "c.yaml") == [cat]
    plain = Catalogue(profile="X", source=Source(kind="yaml"))
    assert "text" not in plain.model_dump(exclude_defaults=True)


def test_by_profile_keeps_text_sections():
    a = Catalogue(profile="X", source=Source(kind="yaml"), text=TextProfile(kind_words={"A": "X::a"}))
    b = Catalogue(profile="X", source=Source(kind="inferred"), text=TextProfile(kind_words={"A": "X::z", "B": "X::b"}))
    (merged,) = by_profile(merge(a, b))
    assert merged.text.kind_words == {"A": "X::a", "B": "X::b"}


# --- names ---


def test_names_same_package_unique_and_dotted(session):
    ix = index_for(session)
    names = Names(session, ix)
    (l7_message,) = [e for e in ix.elements_by_name["Message"] if names.package_path(e)[-1] == "L7"]
    (core_message,) = [e for e in ix.elements_by_name["Message"] if names.package_path(e)[-1] == "message"]
    l7 = l7_message.values["attr_package_id"].key
    core = core_message.values["attr_package_id"].key
    data_pkg = next(e for e in ix.elements_by_name["Store"]).values["attr_package_id"].key
    assert names.reference(core_message, core) == "Message"
    assert names.reference(l7_message, l7) == "Message"
    assert names.reference(core_message, l7) == "message.Message"
    assert names.reference(l7_message, data_pkg) == "L7.Message"
    identifier = ix.elements_by_name["Identifier"][0]
    assert names.reference(identifier, data_pkg) == "Identifier"


def test_names_reference_resolves_back_everywhere(session):
    ix = index_for(session)
    names = Names(session, ix)
    packages = [p.key for kids in ix.children_packages.values() for p in kids]
    elements = [e for rows in ix.elements_by_name.values() for e in rows if e.values.get("attr_name")]
    for element in elements:
        for package in packages:
            ref = names.reference(element, package)
            assert names.resolve(ref, package) == [element], (element.values["attr_name"], ref)


def test_references_through_non_name_packages_use_qualified_strings(nafv4_path):
    s = Session.open(nafv4_path)
    try:
        s.run("update_package", pkg="Model::L7", name="L7 msg")
        s.run("update_package", pkg="Model::core::message", name="class")
        ix = index_for(s)
        names = Names(s, ix)
        (l7_message,) = [e for e in ix.elements_by_name["Message"] if names.package_path(e)[-1] == "L7 msg"]
        (core_message,) = [e for e in ix.elements_by_name["Message"] if names.package_path(e)[-1] == "class"]
        store = ix.elements_by_name["Store"][0]
        data = store.values["attr_package_id"].key
        assert names.reference(l7_message, data) == "Model::L7 msg::Message"
        assert names.reference(core_message, data) == "Model::core::class::Message"
        assert names.resolve("Model::L7 msg::Message", data) == [l7_message]
        assert names.resolve("Model::core::class::Message", data) == [core_message]

        s.run(
            "connect",
            source=store.values["attr_ea_guid"],
            target=l7_message.values["attr_ea_guid"],
            type="Generalization",
        )
        s.run("add_attribute", el=store.values["attr_ea_guid"], name="msg", type=core_message.values["attr_ea_guid"])
        text = render_package(s, "Model::core::data")
        ast.parse(text)
        lines = lines_of(text)
        assert 'class Store(Struct, "Model::L7 msg::Message"):' in lines
        assert '    msg: "Model::core::class::Message"' in lines
        ast.parse(render_package(s, "Model::core::class"))
        ast.parse(render_package(s, "Model::L7 msg"))
    finally:
        s.backend.close()


def test_unlinked_type_text_equal_to_a_notation_word_is_quoted():
    from eaedit.text import AttrItem, Section, TextModel, format_text

    item = ClassItem("X", attributes=[AttrItem(w, TypeRef(w, True)) for w in ("Annotated", "Field", "conlist", "list")])
    text = format_text(TextModel(None, [Section(None, [item])]))
    assert '    Annotated: "Annotated"' in lines_of(text)
    assert '    list: "list"' in lines_of(text)
    ast.parse(text)


# --- lexical helpers ---

NOTES = [
    "plain",
    "trailing space ",
    "  leading",
    'ends with quote "',
    'has """ triple',
    '""""',
    "back\\slash",
    "two\nlines",
    "ends with newline\n",
    "\nstarts with newline",
    "blank\n\nline",
    "tab\there",
    "last line spaces\n   ",
    "lone\rcarriage",
    "ctrl\x01char",
    "zażółć gęślą jaźń ✓",
    "html <b>bold</b>\n<ul>\n\t<li>one </li>\n</ul>",
]


@pytest.mark.parametrize("notes", NOTES)
@pytest.mark.parametrize("indent", ["", "    "])
def test_docstring_round_trip(notes, indent):
    lines = docstring_lines(notes, indent)
    source = "\n".join(lines) + "\n"
    if indent:
        source = "class X:\n" + source
        node = ast.parse(source).body[0].body[0]
    else:
        node = ast.parse(source).body[0]
    assert isinstance(node.value, ast.Constant)
    assert decode_docstring(node.value.value, node.col_offset) == notes


@pytest.mark.parametrize(
    "text",
    ["5", "-40", "1.5", "05", "1e5", "abc", "a.b", "None", "True", "", "two words", '"quoted"', "it's", "x\ny", None],
)
@pytest.mark.parametrize("bare_names", [True, False])
def test_value_round_trip(text, bare_names):
    source = value_source(text, bare_names=bare_names)
    node = ast.parse(source, mode="eval").body
    assert value_text(node, source) == text


def test_value_source_forms():
    assert value_source("5") == "5"
    assert value_source("-40") == "-40"
    assert value_source("05") == '"05"'
    assert value_source("MessageTypeEnum_MEASUREMENT") == "MessageTypeEnum_MEASUREMENT"
    assert value_source("abc", bare_names=False) == '"abc"'
    assert value_source(None) == "None"
    assert value_source("None") == '"None"'


def test_py_str_is_a_python_literal():
    for s in ['a"b', "a'b", "a'\"b", "\\", "\x00\x7f", "ż"]:
        assert ast.literal_eval(py_str(s)) == s
    assert py_str('"x"') == "'\"x\"'"


def test_type_source():
    assert type_source(TypeRef("long")) == "long"
    assert type_source(TypeRef("L7.Message")) == "L7.Message"
    assert type_source(TypeRef("Identifier", True)) == '"Identifier"'
    assert type_source(TypeRef("unsigned long", True)) == '"unsigned long"'
    assert type_source(None) == '""'


def test_normal_bounds():
    assert normal_bounds(None, None) == ("1", "1")
    assert normal_bounds("0", "*") == ("0", "*")
    assert normal_bounds("", "5") == ("1", "5")
