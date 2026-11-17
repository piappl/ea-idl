"""Text -> plan: what applying an edited text view changes, as eaedit operations."""

import sqlite3
import time
from pathlib import Path

import pytest

from eacore.catalogue import Catalogue, Source, StereotypeDef, TagDef
from eacore.records import Record, Ref
from eaedit.index import index_for
from eaedit.ops import OPERATIONS
from eaedit.resolve import guid_of
from eaedit.session import Session
from eaedit.text import Section, TextModel, build_diagram, build_package, format_text, parse, profile_for
from eaedit.text.plan import batch_ops, fingerprints, plan

DATA = Path(__file__).resolve().parents[2] / "data" / "nafv4.qea"
CORE_DATA = "Model::core::data"
CORE_MESSAGE = "Model::core::message"
L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"  # diagram L7 in package L7
IDENTIFIER = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}"  # diagram identifier in core.data


@pytest.fixture(scope="module")
def ro():
    """A session the tests only read (plan never changes the model)."""
    s = Session.open(DATA)
    yield s
    s.backend.close()


@pytest.fixture
def s(qea_copy):
    session = Session.open(qea_copy(DATA), focus=[], policy="off")
    yield session
    session.backend.close()


def text_of(session, scope, target):
    model = build_package(session, target) if scope == "package" else build_diagram(session, target)
    return format_text(model)


def planned(session, scope, target, text, **kwargs):
    result = parse(text, profile_for(session))
    assert result.errors == [], result.errors
    return plan(session, scope, target, result.model, **kwargs)


def edit(session, scope, target, old, new, count=1, **kwargs):
    text = text_of(session, scope, target)
    assert text.count(old) == count, (old, text)
    return planned(session, scope, target, text.replace(old, new), **kwargs), text.replace(old, new)


def ok(result):
    assert result.errors == [], result.errors
    return result


def summaries(result):
    return [item.summary for item in result.items]


def apply(session, result):
    ok(result)
    assert not result.conflicts
    session.run("batch", ops=batch_ops(result.items))


def element(session, qualified):
    return session.working.resolve(session.find(qualified, kinds=("element",)))


def attribute(session, owner, name):
    rec = element(session, owner)
    return next(
        a for a in index_for(session).attributes_by_owner[Ref("t_object", rec.key)] if a.values["attr_name"] == name
    )


def messages(result):
    return [e.message for e in result.errors]


# --- round trip ---


def views(session):
    ix = index_for(session)
    for p in [p for kids in ix.children_packages.values() for p in kids]:
        yield "package", p.values["attr_ea_guid"]
    for d in session.working.records("t_diagram"):
        yield "diagram", d.values["attr_ea_guid"]


def test_every_nafv4_package_and_diagram_plans_nothing(ro):
    count = 0
    for scope, target in views(ro):
        model = build_package(ro, target) if scope == "package" else build_diagram(ro, target)
        text = format_text(model)
        for base in (None, fingerprints(model)):
            result = planned(ro, scope, target, text, base_version=base)
            assert (result.items, result.errors, result.conflicts) == ([], [], []), (text, result)
        count += 1
    assert count > 10


def test_applied_plan_renders_as_the_edited_text(s):
    old = text_of(s, "package", CORE_DATA)
    new = (
        old.replace('    one: "Identifier"\n', "    one: Identifier\n    added: long | None = 5\n")
        .replace(
            "class FlexibleName(Struct):\n    value: string",
            'class FlexibleName(Union):\n    """Flex"""\n    value: list[string]',
        )
        .replace('@stereotype("collapse")\nclass Measurement', "class Measurement")
        .replace("    IdentifierOrNameTypeEnum_NAME = 3\n", "    IdentifierOrNameTypeEnum_NAME = 4\n    EXTRA\n")
        + "\nclass Fresh(Store):\n    x: Fresh | None\n\nAlias = Annotated[long, Field(min_items=1)]\n"
    )
    result = planned(s, "package", CORE_DATA, new)
    apply(s, result)
    # the model now reads as the edited text (classes in name order, so the new ones move up)
    after = text_of(s, "package", CORE_DATA)
    fresh = "class Fresh(Store):\n    x: Fresh | None\n\n"
    alias = "Alias = Annotated[long, Field(min_items=1)]\n\n"
    expected = (
        new.replace("\n" + fresh + alias.rstrip("\n") + "\n", "")
        .replace('"""Flex"""', "@@")  # FlexibleName's own block keeps its place
        .replace("class FlexibleName(Union)", alias + "class FlexibleName(Union)")
        .replace("class IdentifierOrName(Union)", fresh + "class IdentifierOrName(Union)")
        .replace("@@", '"""Flex"""')
    )
    assert after == expected
    assert summaries(planned(s, "package", CORE_DATA, after)) == []
    assert summaries(planned(s, "package", CORE_DATA, new)) == []


# --- attributes ---


def test_type_change_links_the_classifier(s):
    result, _ = edit(s, "package", CORE_DATA, '    one: "Identifier"\n', "    one: Identifier\n")
    ok(result)
    assert summaries(result) == ['~ Store.one type "Identifier" → Identifier']
    target = guid_of(element(s, "Model::core::common::types::Identifier"))
    one = attribute(s, f"{CORE_DATA}::Store", "one")
    assert result.items[0].ops == [{"op": "update_attribute", "args": {"attr": guid_of(one), "type": target}}]
    assert result.items[0].target == guid_of(one)
    apply(s, result)
    one = attribute(s, f"{CORE_DATA}::Store", "one")
    assert one.values["attr_classifier"] == Ref("t_object", element(s, "Model::core::common::types::Identifier").key)


def test_unchanged_attribute_keeps_its_link_and_text(ro):
    # DataMessage.values is linked; its text is unchanged, so no op touches it even when the class changes
    result, _ = edit(
        ro, "package", CORE_MESSAGE, "    values: FlexibleName\n", "    values: FlexibleName\n    more: long\n"
    )
    assert summaries(ok(result)) == ["+ DataMessage.more: long"]


def test_quoted_text_is_raw_and_quoted_qualified_name_is_a_reference(ro):
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", '    value: "Model::core::message::Message"\n')
    message = guid_of(element(ro, "Model::core::message::Message"))
    assert ok(result).items[0].ops[0]["args"]["type"] == message
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", '    value: "Model::nowhere::X"\n')
    assert ok(result).items[0].ops[0]["args"]["type"] == "Model::nowhere::X"
    result, _ = edit(ro, "package", CORE_DATA, '    one: "Identifier"\n', "    one: Unknown\n")
    assert ok(result).items[0].ops[0]["args"]["type"] == "Unknown"


def test_multiplicity_default_notes_tags_and_stereotypes(ro):
    result, _ = edit(
        ro,
        "package",
        CORE_DATA,
        '    sequence_regular: list["Identifier"]\n',
        '    sequence_regular: Annotated[conlist("Identifier", min_items=2), stereotype("optional")] = Field(default=3, k="v")\n'
        '    """\n    Some notes\n    on two lines\n    """\n',
    )
    ok(result)
    assert summaries(result) == [
        "~ Store.sequence_regular mult 0..* → 2..*",
        "~ Store.sequence_regular default None → 3",
        "~ Store.sequence_regular notes",
        "~ Store.sequence_regular stereotypes → optional",
        '~ Store.sequence_regular tag k = "v"',
    ]
    ops = [op for item in result.items for op in item.ops]
    assert [op["op"] for op in ops] == [
        "update_attribute",
        "update_attribute",
        "update_attribute",
        "add_stereotype",
        "set_tag",
    ]
    assert ops[0]["args"] | {} == {"attr": ops[0]["args"]["attr"], "lower": "2", "upper": "*"}
    assert ops[2]["args"]["notes"] == "Some notes\r\non two lines"


def test_missing_attribute_is_deleted_and_new_one_added_in_place(s):
    result, new = edit(
        s,
        "package",
        CORE_DATA,
        '    sequence_regular: list["Identifier"]\n    optional_one',
        "    optional_one",
    )
    assert summaries(ok(result)) == ["− Store.sequence_regular"]
    result, new = edit(s, "package", CORE_DATA, '    one: "Identifier"\n', '    one: "Identifier"\n    zero: string\n')
    assert summaries(ok(result)) == ["+ Store.zero: string", "~ Store attribute order"]
    assert [op["op"] for op in result.items[0].ops] == ["add_attribute"]
    assert [op["op"] for op in result.items[1].ops] == ["move_attribute"]
    apply(s, result)
    assert text_of(s, "package", CORE_DATA) == new


def test_attribute_rename_pairs_by_position_and_flips(s):
    result, new = edit(s, "package", CORE_DATA, '    one: "Identifier"\n', '    first: "Identifier"\n')
    ok(result)
    (item,) = result.items
    assert (item.kind, item.summary) == ("rename", "~ Store.one → Store.first")
    one = guid_of(attribute(s, f"{CORE_DATA}::Store", "one"))
    assert item.flip == one and item.target == one
    assert item.ops == [{"op": "update_attribute", "args": {"attr": one, "name": "first"}}]
    flipped = planned(s, "package", CORE_DATA, new, flips={item.flip})
    assert [i.kind for i in flipped.items] == ["delete", "create", "update"]
    assert summaries(flipped) == ["− Store.one", '+ Store.first: "Identifier"', "~ Store attribute order"]
    assert [i.flip for i in flipped.items[:2]] == [item.flip, item.flip]  # either one flips it back
    assert item.flip_label == "as delete + add"
    assert [i.flip_label for i in flipped.items] == ["as rename", "as rename", None]
    apply(s, result)
    assert guid_of(attribute(s, f"{CORE_DATA}::Store", "first")) == one
    assert text_of(s, "package", CORE_DATA) == new


def test_duplicate_attribute_and_literal_in_a_class(ro):
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: string\n    value: long\n")
    assert messages(result) == ["FlexibleName.value declared twice"]
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: string\n", count=1)
    assert ok(result).items == []


def test_literal_in_a_class_that_is_not_an_enum(ro):
    text = text_of(ro, "package", CORE_DATA)
    text = text.replace("class FlexibleNameValues(Enum):", "class FlexibleNameValues(Struct):")
    result = planned(ro, "package", CORE_DATA, text)
    assert messages(result) == [
        "FlexibleNameValues.FlexibleNameValues_ONE_VALUE: enum literal in a class that is not an enum",
        "FlexibleNameValues.FlexibleNameValues_OTHER_VALUE: enum literal in a class that is not an enum",
    ]
    assert result.errors[0].line == text.split("\n").index("    FlexibleNameValues_ONE_VALUE = 1") + 1


def test_literal_changes(ro):
    result, _ = edit(
        ro,
        "package",
        CORE_DATA,
        "    FlexibleNameValues_OTHER_VALUE = 5\n",
        "    FlexibleNameValues_OTHER_VALUE = 6\n    LAST\n",
    )
    assert summaries(ok(result)) == [
        "~ FlexibleNameValues.FlexibleNameValues_OTHER_VALUE value 5 → 6",
        "+ FlexibleNameValues.LAST",
    ]
    assert result.items[1].ops[0]["args"]["name"] == "LAST"


# --- classes ---


def test_missing_class_is_left_alone(ro):
    result, _ = edit(ro, "package", CORE_DATA, "class FlexibleName(Struct):\n    value: string\n\n", "")
    assert ok(result).items == []


def test_del_deletes_a_class(ro):
    result, _ = edit(ro, "package", CORE_DATA, "class FlexibleName(Struct):\n    value: string\n", "del FlexibleName\n")
    ok(result)
    (item,) = result.items
    flex = guid_of(element(ro, f"{CORE_DATA}::FlexibleName"))
    assert (item.kind, item.summary, item.target) == ("delete", "− delete class FlexibleName from the model", flex)
    assert item.ops == [{"op": "delete_element", "args": {"el": flex}}]
    result, _ = edit(ro, "package", CORE_DATA, "class FlexibleName(Struct):\n    value: string\n", "del Nothing\n")
    assert messages(result) == ["del Nothing: no such class here"]


def test_class_rename_keeps_identity_and_references(s):
    flex = guid_of(element(s, f"{CORE_DATA}::FlexibleName"))
    result, new = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):")
    ok(result)
    (item,) = result.items
    summary = "~ rename FlexibleName → Flex — also sets type text of 1 attribute(s) in core.message"
    assert (item.kind, item.summary, item.flip, item.target) == ("rename", summary, flex, flex)
    flipped = planned(s, "package", CORE_DATA, new, flips={flex})
    (created,) = flipped.items  # FlexibleName itself is left alone
    assert created.summary.startswith("+ struct Flex in core.data (1 attr)")
    assert created.summary.endswith(" — old class FlexibleName stays — write `del FlexibleName` to delete it")
    assert created.flip == flex
    assert (item.flip_label, created.flip_label) == ("as new class (old stays)", "as rename")
    apply(s, result)
    assert guid_of(element(s, f"{CORE_DATA}::Flex")) == flex
    values = attribute(s, f"{CORE_MESSAGE}::DataMessage", "values")
    assert values.values["attr_classifier"] == Ref("t_object", element(s, f"{CORE_DATA}::Flex").key)
    assert s.working.get("t_object", element(s, f"{CORE_DATA}::Flex").key) is not None


@pytest.mark.parametrize("change", ["delete", "retype"])
def test_rename_follow_on_does_not_count_attributes_the_plan_deletes_or_retypes(s, change):
    flex = guid_of(element(s, f"{CORE_DATA}::FlexibleName"))
    s.run("add_attribute", el=guid_of(element(s, f"{CORE_DATA}::Store")), name="flexy", type=flex)
    old = text_of(s, "package", CORE_DATA)
    assert "flexy: FlexibleName\n" in old
    new = old.replace("class FlexibleName(Struct):", "class Flex(Struct):")
    new = new.replace("    flexy: FlexibleName\n", "" if change == "delete" else "    flexy: string\n")
    result = planned(s, "package", CORE_DATA, new)
    (rename,) = [i for i in result.items if i.kind == "rename"]
    # DataMessage.values (core.message) still follows; Store.flexy (core.data) is left to the plan's own change
    assert rename.summary == "~ rename FlexibleName → Flex — also sets type text of 1 attribute(s) in core.message"
    # the focus-warning half: focused on core.data, the follow-on into core.message is warned (not Store.flexy)
    focus = {package_key(s, CORE_DATA)}
    assert [w.message for w in planned(s, "package", CORE_DATA, new, focus=focus).warnings] == [
        "rename FlexibleName → Flex also sets type text of attributes in core.message, outside the session focus"
        " – widen the focus to include core.message before applying"
    ]
    # and when nothing is left for the rename to follow into, there is no note and no warning at all
    s.run("delete_attribute", attr=guid_of(attribute(s, f"{CORE_MESSAGE}::DataMessage", "values")))
    result = planned(s, "package", CORE_DATA, new)
    (rename,) = [i for i in result.items if i.kind == "rename"]
    assert rename.summary == "~ rename FlexibleName → Flex"
    assert planned(s, "package", CORE_DATA, new, focus=focus).warnings == []


def test_rename_follow_on_does_not_count_attributes_of_a_class_the_plan_deletes(s):
    flex = guid_of(element(s, f"{CORE_DATA}::FlexibleName"))
    s.run("add_attribute", el=guid_of(element(s, f"{CORE_DATA}::Store")), name="flexy", type=flex)
    s.run("delete_attribute", attr=guid_of(attribute(s, f"{CORE_MESSAGE}::DataMessage", "values")))
    text = text_of(s, "package", CORE_DATA).replace("class FlexibleName(Struct):", "class Flex(Struct):")
    assert "~ rename FlexibleName → Flex — also sets" in summaries(planned(s, "package", CORE_DATA, text))[0]
    head, _, rest = text.partition("class Store(Struct):")
    block, _, tail = rest.partition("\n\n")
    result = planned(s, "package", CORE_DATA, f"{head}del Store\n\n{tail}")
    assert "~ rename FlexibleName → Flex" in summaries(result)
    assert not any("also sets" in x for x in summaries(result))


def test_rename_and_retype_to_the_new_name_in_one_text(s):
    old = text_of(s, "package", CORE_DATA)
    new = old.replace("class FlexibleName(Struct):", "class Flex(Struct):").replace(
        '    one: "Identifier"\n', "    one: Flex\n"
    )
    result = ok(planned(s, "package", CORE_DATA, new))
    apply(s, result)
    one = attribute(s, f"{CORE_DATA}::Store", "one")
    assert one.values["attr_type"] == "Flex"
    assert one.values["attr_classifier"] == Ref("t_object", element(s, f"{CORE_DATA}::Flex").key)


def test_kind_change_is_one_replace(ro):
    result, _ = edit(ro, "package", CORE_DATA, "class FlexibleName(Struct):", "class FlexibleName(Union):")
    ok(result)
    flex = guid_of(element(ro, f"{CORE_DATA}::FlexibleName"))
    assert summaries(result) == ["~ FlexibleName kind Struct → Union"]
    assert result.items[0].ops == [
        {"op": "replace_stereotype", "args": {"target": flex, "old": "IDL::idlStruct", "new": "IDL::idlUnion"}}
    ]


def test_class_notes_tags_and_stereotypes(s):
    result, new = edit(
        s,
        "package",
        CORE_DATA,
        '@stereotype("collapse")\nclass Measurement(Union):\n',
        '@stereotype("collapse", "interface")\n@tags(k="v")\nclass Measurement(Union):\n    """Notes"""\n',
    )
    assert summaries(ok(result)) == [
        "~ Measurement stereotypes → collapse, interface",
        '~ Measurement tag k = "v"',
        "~ Measurement notes",
    ]
    apply(s, result)
    assert text_of(s, "package", CORE_DATA) == new
    result, new = edit(s, "package", CORE_DATA, '@stereotype("collapse", "interface")\n@tags(k="v")\n', "")
    assert summaries(ok(result)) == ["~ Measurement stereotypes → ∅", "~ Measurement tag k = (removed)"]
    apply(s, result)
    assert text_of(s, "package", CORE_DATA) == new


def test_base_change_connects_and_disconnects(s):
    result, new = edit(
        s, "package", CORE_MESSAGE, "class MessageHeader(AbstractMessageHeader):", "class MessageHeader(Message):"
    )
    ok(result)
    assert summaries(result) == ["~ MessageHeader base AbstractMessageHeader → Message"]
    assert [op["op"] for op in result.items[0].ops] == ["delete_connector", "connect"]
    apply(s, result)
    assert text_of(s, "package", CORE_MESSAGE) == new


def test_unknown_base(ro):
    result, _ = edit(
        ro, "package", CORE_MESSAGE, "class MessageHeader(AbstractMessageHeader):", "class MessageHeader(Nope):"
    )
    assert messages(result) == ['MessageHeader: unknown base "Nope"']


def test_typedef_base_keeps_its_origin(s):
    result, new = edit(s, "package", CORE_MESSAGE, "GUIDBytes = Annotated[octet,", "GUIDBytes = Annotated[char,")
    ok(result)
    guid = guid_of(element(s, f"{CORE_MESSAGE}::GUIDBytes"))
    assert summaries(result) == ["~ GUIDBytes base octet → char"]
    assert result.items[0].ops == [{"op": "update_element", "args": {"el": guid, "genlinks": "Implements=char;"}}]
    apply(s, result)
    assert text_of(s, "package", CORE_MESSAGE) == new


def test_two_message_classes(ro):
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: Message\n")
    assert messages(result) == ['FlexibleName.value: "Message" is ambiguous – write L7.Message or message.Message']
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: L7.Message\n")
    assert ok(result).items[0].ops[0]["args"]["type"] == guid_of(element(ro, "Model::L7::Message"))
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: nowhere.Message\n")
    assert messages(result) == ['FlexibleName.value: unknown type "nowhere.Message"']
    # within core.message, the bare name is the local one
    result, _ = edit(ro, "package", CORE_MESSAGE, "    key: string\n", "    key: Message\n")
    assert ok(result).items[0].ops[0]["args"]["type"] == guid_of(element(ro, f"{CORE_MESSAGE}::Message"))


def test_duplicate_class_and_edited_stub(ro):
    text = text_of(ro, "package", CORE_DATA)
    result = planned(ro, "package", CORE_DATA, text + "\nclass Store:\n    ...\n")
    assert messages(result) == ["class Store declared twice"]
    edited = text.replace('# read-only: Note "Not that', '# read-only: Note "Now that')
    result = planned(ro, "package", CORE_DATA, edited)
    assert messages(result) == ['read-only: Note "Now that this enum has values set." can\'t be edited in text']


def test_section_markers_only_in_diagram_text(ro):
    text = text_of(ro, "package", CORE_DATA) + "\n# %% core.message\n\nclass X:\n    ...\n"
    assert messages(planned(ro, "package", CORE_DATA, text)) == ["section markers belong in diagram text"]


# --- creation ---


def test_new_class_gets_implied_stereotypes(s):
    result, new = edit(
        s, "package", CORE_DATA, "class Store(Struct):", "class Fresh(Struct):\n    a: string\n\nclass Store(Struct):"
    )
    ok(result)
    (item,) = result.items
    assert (item.kind, item.summary) == (
        "create",
        "+ struct Fresh in core.data (1 attr)",
    )
    create = item.ops[0]
    assert create["op"] == "create_element"
    assert create["args"]["stereotype"] == "NAFv4-Core::DataElement"
    assert item.ops[1] == {"op": "add_stereotype", "args": {"target": item.target, "name": "IDL::idlStruct"}}
    apply(s, result)
    fresh = element(s, f"{CORE_DATA}::Fresh")
    assert guid_of(fresh) == item.target
    assert summaries(planned(s, "package", CORE_DATA, new)) == []


def test_new_typedef(s):
    result, new = edit(s, "package", CORE_MESSAGE, "OptionValue = string\n", "OptionValue = string\n\nCount = long\n")
    assert summaries(ok(result)) == ["+ typedef Count in core.message (0 attr)"]
    apply(s, result)
    assert element(s, f"{CORE_MESSAGE}::Count").values["attr_genlinks"] == "Parent=long;"
    assert summaries(planned(s, "package", CORE_MESSAGE, new)) == []


def test_new_classes_referring_to_each_other(s):
    text = text_of(s, "package", CORE_DATA) + "\nclass A(Struct):\n    b: B\n\nclass B(A):\n    a: A | None\n"
    result = ok(planned(s, "package", CORE_DATA, text))
    assert [i.kind for i in result.items] == ["create", "create"]
    apply(s, result)
    a, b = element(s, f"{CORE_DATA}::A"), element(s, f"{CORE_DATA}::B")
    assert attribute(s, f"{CORE_DATA}::A", "b").values["attr_classifier"] == Ref("t_object", b.key)
    assert attribute(s, f"{CORE_DATA}::B", "a").values["attr_classifier"] == Ref("t_object", a.key)
    assert summaries(planned(s, "package", CORE_DATA, text)) == []


# --- diagram text ---


def test_diagram_new_class_is_created_and_placed_in_the_section_package(s):
    result, new = edit(
        s, "diagram", L7, "class Message(Struct):", "class Brand(Struct):\n    ...\n\nclass Message(Struct):"
    )
    ok(result)
    (item,) = result.items
    assert item.summary == "+ struct Brand in core.message (0 attr) · placed on diagram"
    op = item.ops[0]
    assert op["op"] == "create_and_place"
    assert op["args"]["diagram"] == L7
    assert op["args"]["package"] == s.working.resolve(s.find(CORE_MESSAGE, kinds=("package",))).values["attr_ea_guid"]
    assert op["args"]["stereotypes"] == ["NAFv4-Core::DataElement", "IDL::idlStruct"]
    assert "rect" not in op["args"]
    apply(s, result)
    assert summaries(planned(s, "diagram", L7, new)) == []


def test_diagram_class_in_the_package_but_not_on_the_diagram(ro):
    result, _ = edit(
        ro, "diagram", L7, "class Message(Struct):", "class Options(Struct):\n    ...\n\nclass Message(Struct):"
    )
    assert messages(result) == ["Options exists in core.message but is not on this diagram – drag it on, or rename"]


def test_diagram_unknown_section(ro):
    text = text_of(ro, "diagram", L7) + "\n# %% nowhere.pkg\n\nclass X:\n    ...\n"
    result = planned(ro, "diagram", L7, text)
    assert messages(result) == ['unknown package section "nowhere.pkg"']
    assert result.errors[0].line == text.split("\n").index("# %% nowhere.pkg") + 1


def test_diagram_notes_and_package_notes(ro):
    text = text_of(ro, "diagram", L7).replace("# diagram L7 in L7\n", '# diagram L7 in L7\n"""Diagram notes"""\n')
    result = ok(planned(ro, "diagram", L7, text))
    assert summaries(result) == ["~ diagram L7 notes"]
    assert result.items[0].ops == [{"op": "update_diagram", "args": {"diagram": L7, "notes": "Diagram notes"}}]
    text = text_of(ro, "package", CORE_DATA).replace("(DataElement implied)\n", '(DataElement implied)\n"""Pkg"""\n')
    result = ok(planned(ro, "package", CORE_DATA, text))
    assert summaries(result) == ["~ package core.data notes"]
    assert result.items[0].ops[0]["op"] == "update_package"


def test_section_marker_is_one_line():
    text = format_text(TextModel(None, [Section("a\nb  ", [])]))
    assert "# %% a b" in text.split("\n")


# --- conflicts ---


def test_conflicts_with_base_version(s):
    base = fingerprints(build_package(s, CORE_DATA))
    text = text_of(s, "package", CORE_DATA)
    s.run("update_element", el=guid_of(element(s, f"{CORE_DATA}::Store")), notes="agent")
    s.run("update_element", el=guid_of(element(s, f"{CORE_DATA}::FlexibleName")), notes="agent")
    edited = text.replace('    one: "Identifier"\n', "    one: long\n").replace(
        "    IdentifierOrNameTypeEnum_NAME = 3\n", "    IdentifierOrNameTypeEnum_NAME = 4\n"
    )
    result = planned(s, "package", CORE_DATA, edited, base_version=base)
    ok(result)
    # Store: changed in the model and in the text: refused; FlexibleName: changed in the model only: left as it is
    assert [c.summary for c in result.conflicts] == ["! Store changed in the model since the text was loaded"]
    assert result.conflicts[0].kind == "conflict"
    assert summaries(result) == ["~ IdentifierOrNameTypeEnum.IdentifierOrNameTypeEnum_NAME value 3 → 4"]
    # without a base the text wins: FlexibleName's notes would be cleared
    assert "~ FlexibleName notes" in summaries(planned(s, "package", CORE_DATA, edited))


def test_conflict_when_deleted_or_renamed_in_the_model(s):
    base = fingerprints(build_package(s, CORE_DATA))
    text = text_of(s, "package", CORE_DATA)
    s.run("update_element", el=guid_of(element(s, f"{CORE_DATA}::Store")), name="Depot")
    unchanged = planned(s, "package", CORE_DATA, text, base_version=base)
    assert (unchanged.items, unchanged.errors, unchanged.conflicts) == ([], [], [])
    edited = text.replace('    one: "Identifier"\n', "    one: long\n")
    result = planned(s, "package", CORE_DATA, edited, base_version=base)
    assert [c.summary for c in result.conflicts] == ["! Store changed in the model since the text was loaded"]
    assert result.items == []


# --- performance ---


def test_large_package_plans_fast(s, monkeypatch):
    package = s.working.resolve(s.find(CORE_DATA, kinds=("package",)))

    def insert(sess):
        base = 10_000_000
        for i in range(5000):
            oid = base + i
            sess.put(
                Record(
                    "t_object",
                    oid,
                    {
                        "attr_object_id": oid,
                        "attr_object_type": "Class",
                        "attr_name": f"Bulk{i:05d}",
                        "attr_ea_guid": f"{{BBBBBBBB-0000-0000-0000-{i:012d}}}",
                        "attr_package_id": Ref("t_package", package.key),
                    },
                )
            )
            for j in range(4):
                aid = base * 2 + i * 4 + j
                sess.put(
                    Record(
                        "t_attribute",
                        aid,
                        {
                            "attr_id": aid,
                            "attr_object_id": Ref("t_object", oid),
                            "attr_name": f"a{j}",
                            "attr_type": "string",
                            "attr_pos": j,
                            "attr_ea_guid": f"{{CCCCCCCC-0000-0000-0000-{i * 4 + j:012d}}}",
                        },
                    )
                )

    monkeypatch.setitem(OPERATIONS, "test_bulk", insert)
    s.run("test_bulk")
    model = build_package(s, CORE_DATA)
    base = fingerprints(model)
    text = format_text(model).replace("class Bulk04999:\n    a0: string", "class Bulk04999:\n    a0: long")
    parsed = parse(text, profile_for(s)).model
    index_for(s)  # built once per model version, as the server does
    for version in (base, None):
        took = float("inf")
        for _ in range(3):
            start = time.perf_counter()
            result = plan(s, "package", CORE_DATA, parsed, base_version=version)
            took = min(took, time.perf_counter() - start)
        print(f"plan of 5000 classes ({'with' if version else 'no'} base): {took:.3f} s")
        assert summaries(result) == ["~ Bulk04999.a0 type string → long"]
        assert took < 1


def test_reordered_attributes_are_moved(s):
    result, new = edit(
        s,
        "package",
        CORE_MESSAGE,
        "    key: string\n    value: OptionValue\n",
        "    value: OptionValue\n    key: string\n",
    )
    ok(result)
    assert summaries(result) == ["~ Options attribute order"]
    assert [op["op"] for op in result.items[0].ops] == ["move_attribute"]
    apply(s, result)
    assert text_of(s, "package", CORE_MESSAGE) == new


def test_new_stereotype_tags_with_defaults_are_unset_unless_written(qea_copy, tmp_path):
    """A stereotype from a catalogue file brings its tags with their defaults; the text names every tag that has a
    value, so the plan unsets the ones the text does not write (nafv4's inferred tags have no defaults)."""
    yaml_path = tmp_path / "idl.yaml"
    typedef = StereotypeDef(name="idlTypedef", applies_to=["Class"], tags=[TagDef(name="bound", default="8")])
    Catalogue(profile="IDL", source=Source(kind="yaml"), stereotypes=[typedef]).save_yaml(yaml_path)
    s = Session.open(qea_copy(DATA), focus=[], policy="off", catalogues=[yaml_path])
    try:
        result, new = edit(
            s, "package", CORE_MESSAGE, "OptionValue = string\n", "OptionValue = string\n\nCount = long\n"
        )
        assert result.items[0].summary.endswith("(1 stereotype tags left unset)")
        cleared = [
            op["args"]["name"] for op in result.items[0].ops if op["op"] == "set_tag" and op["args"]["value"] is None
        ]
        assert cleared == ["bound"]
        apply(s, result)
        assert "\nCount = long\n" in text_of(s, "package", CORE_MESSAGE)
    finally:
        s.backend.close()


# --- review fixes ---


def test_rename_of_a_class_changed_in_the_model_is_a_conflict(s):
    base = fingerprints(build_package(s, CORE_DATA))
    text = text_of(s, "package", CORE_DATA)
    s.run("update_element", el=guid_of(element(s, f"{CORE_DATA}::FlexibleName")), notes="agent")
    edited = text.replace("class FlexibleName(Struct):", "class Flex(Struct):")
    result = planned(s, "package", CORE_DATA, edited, base_version=base)
    assert result.items == []
    assert [c.summary for c in result.conflicts] == ["! FlexibleName changed in the model since the text was loaded"]


def test_reorder_and_add_end_in_text_order(s):
    result, new = edit(
        s,
        "package",
        CORE_MESSAGE,
        "    key: string\n    value: OptionValue\n",
        "    value: OptionValue\n    new: long\n    key: string\n",
    )
    assert summaries(ok(result)) == ["+ Options.new: long", "~ Options attribute order"]
    apply(s, result)
    owner = Ref("t_object", element(s, f"{CORE_MESSAGE}::Options").key)
    assert [a.values["attr_name"] for a in index_for(s).attributes_by_owner[owner]] == ["value", "new", "key"]
    assert text_of(s, "package", CORE_MESSAGE) == new


TYPES = "Model::core::common::types"


def test_rename_offers_to_retype_attributes_typed_by_name(s):
    by_name = [
        a
        for a in s.working.records("t_attribute")
        if a.values.get("attr_type") == "Identifier" and not isinstance(a.values.get("attr_classifier"), Ref)
    ]
    assert by_name
    result, new = edit(s, "package", TYPES, "\nIdentifier = ", "\nIdent = ")
    ok(result)
    rename, follow = result.items
    ident = guid_of(element(s, f"{TYPES}::Identifier"))
    assert rename.summary == "~ rename Identifier → Ident"
    assert follow.summary == f"~ also update {len(by_name)} attribute(s) typed 'Identifier' by name"
    assert follow.flip == f"retype:{ident}"
    assert (rename.flip_label, follow.flip_label) == ("as new class (old stays)", "turn off")
    assert {op["args"]["attr"] for op in follow.ops} == {guid_of(a) for a in by_name}
    assert all(op["args"]["type"] == "Ident" for op in follow.ops)
    off = planned(s, "package", TYPES, new, flips={follow.flip})
    assert off.items[1].summary.endswith("(off)") and off.items[1].ops == []
    assert off.items[1].flip_label == "turn on"
    apply(s, result)
    assert attribute(s, f"{CORE_DATA}::Store", "one").values["attr_type"] == "Ident"


def test_retype_by_name_leaves_attributes_the_text_retypes(ro):
    text = text_of(ro, "diagram", IDENTIFIER)
    edited = text.replace("\nIdentifier = ", "\nIdent = ").replace(
        '    identifier: "Identifier"\n', "    identifier: Ident\n"
    )
    result = ok(planned(ro, "diagram", IDENTIFIER, edited))
    retyped = guid_of(attribute(ro, f"{CORE_DATA}::IdentifierOrName", "identifier"))
    follow = next(i for i in result.items if i.flip and i.flip.startswith("retype:"))
    assert retyped not in {op["args"]["attr"] for op in follow.ops}
    assert any(op["args"].get("attr") == retyped and op["args"].get("type") for i in result.items for op in i.ops)


def test_type_and_base_errors_mark_the_reference(ro):
    text = text_of(ro, "package", CORE_DATA).replace("    value: string\n", "    value: list[nowhere.Message]\n")
    (err,) = planned(ro, "package", CORE_DATA, text).errors
    line = text.split("\n").index("    value: list[nowhere.Message]") + 1
    assert (err.line, err.col, err.end_line, err.end_col) == (line, 17, line, 32)
    text = text_of(ro, "package", CORE_MESSAGE).replace("(AbstractMessageHeader):", "(Nope):")
    (err,) = planned(ro, "package", CORE_MESSAGE, text).errors
    assert (err.col, err.end_col, err.message) == (21, 25, 'MessageHeader: unknown base "Nope"')


def test_type_matching_no_element_is_quoted_and_warned(ro):
    result, _ = edit(
        ro, "package", CORE_MESSAGE, "    value: OptionValue\n", "    value: OptionValue\n    other: Identifer\n"
    )
    assert summaries(ok(result)) == ['+ Options.other: "Identifer"']
    (warning,) = result.warnings
    assert warning.message == "type 'Identifer' is not a class in the model; kept as plain text"
    assert (warning.col, warning.end_col) == (12, 21)
    result, _ = edit(
        ro, "package", CORE_MESSAGE, "    value: OptionValue\n", "    value: OptionValue\n    other: long\n"
    )
    assert (summaries(result), result.warnings) == (["+ Options.other: long"], [])


def test_references_name_classifiers_only(ro):
    # Asset1 is a Part (in p2): no type or base names it
    result, _ = edit(ro, "package", CORE_DATA, "    value: string\n", "    value: Asset1\n")
    assert ok(result).items[0].ops[0]["args"]["type"] == "Asset1"
    result, _ = edit(ro, "package", CORE_MESSAGE, "(AbstractMessageHeader):", "(Asset1):")
    assert messages(result) == ['MessageHeader: unknown base "Asset1"']


# --- whole-plan review fixes ---


def package_key(session, qualified):
    return session.find(qualified, kinds=("package",)).key


def test_rename_summary_counts_the_attributes_its_follow_on_retypes(s):
    # DataMessage.values (core.message) is typed by FlexibleName by classifier: eaedit's rename follow-on retypes it
    result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):")
    (item,) = ok(result).items
    assert item.summary == "~ rename FlexibleName → Flex — also sets type text of 1 attribute(s) in core.message"
    assert result.warnings == []  # no focus: the whole model


def test_rename_follow_on_outside_the_focus_is_warned(s):
    focus = {package_key(s, CORE_DATA)}
    result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):", focus=focus)
    (item,) = ok(result).items
    (warning,) = result.warnings
    assert warning.message == (
        "rename FlexibleName → Flex also sets type text of attributes in core.message, outside the session focus"
        " – widen the focus to include core.message before applying"
    )
    assert warning.line == item.line
    # the focus covering it: no warning
    wide = {package_key(s, CORE_DATA), package_key(s, CORE_MESSAGE)}
    result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):", focus=wide)
    assert result.warnings == []


def test_rename_summary_counts_the_operation_types_its_follow_on_retypes(qea_copy):
    # nafv4 has no operations: DataMessage (core.message) gets get(p) -> FlexibleName, both by classifier
    path = qea_copy(DATA)
    db = sqlite3.connect(path)
    try:
        [(owner,)] = db.execute("SELECT Object_ID FROM t_object WHERE Name = 'DataMessage'").fetchall()
        [(flex,)] = db.execute("SELECT Object_ID FROM t_object WHERE Name = 'FlexibleName'").fetchall()
        db.execute(
            "INSERT INTO t_operation (Object_ID, Name, Type, Classifier, ea_guid) VALUES (?, 'get', 'FlexibleName', ?,"
            " '{0A000000-0000-4000-8000-000000000001}')",
            (owner, str(flex)),
        )
        [(op,)] = db.execute("SELECT OperationID FROM t_operation WHERE Name = 'get'").fetchall()
        db.execute(
            "INSERT INTO t_operationparams (OperationID, Name, Type, Classifier, ea_guid) VALUES (?, 'p',"
            " 'FlexibleName', ?, '{0A000000-0000-4000-8000-000000000003}')",
            (op, str(flex)),
        )
        db.commit()
    finally:
        db.close()
    s = Session.open(path, focus=[], policy="off")
    try:
        result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):")
        (item,) = ok(result).items
        assert item.summary == (
            "~ rename FlexibleName → Flex — also sets type text of 1 attribute(s), 1 operation(s), 1 parameter(s)"
            " in core.message"
        )
        s.run("delete_attribute", attr=guid_of(attribute(s, f"{CORE_MESSAGE}::DataMessage", "values")))
        result, _ = edit(
            s,
            "package",
            CORE_DATA,
            "class FlexibleName(Struct):",
            "class Flex(Struct):",
            focus={package_key(s, CORE_DATA)},
        )
        (item,) = ok(result).items
        assert item.summary.endswith("also sets type text of 1 operation(s), 1 parameter(s) in core.message")
        (warning,) = result.warnings
        assert warning.message.startswith(
            "rename FlexibleName → Flex also sets type text of operations in core.message"
        )
        s.follow_ons = 2
        result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):")
        assert summaries(ok(result)) == ["~ rename FlexibleName → Flex"]
    finally:
        s.backend.close()


def test_rename_at_follow_on_level_1_counts_nothing(s):
    s.follow_ons = 1
    result, _ = edit(s, "package", CORE_DATA, "class FlexibleName(Struct):", "class Flex(Struct):")
    assert summaries(ok(result)) == ["~ rename FlexibleName → Flex"]


def test_rename_follow_on_item_retypes_typedef_bases_too(s):
    name = guid_of(element(s, f"{TYPES}::Name"))
    time_ = guid_of(element(s, f"{TYPES}::Time"))
    s.update_element(el=name, genlinks="Parent=Identifier;")
    s.update_element(el=time_, genlinks="Implements=Identifier;")
    result, new = edit(s, "package", TYPES, "\nIdentifier = ", "\nIdent = ")
    ok(result)
    follow = next(i for i in result.items if i.flip and i.flip.startswith("retype:"))
    assert follow.summary.endswith(" and 2 typedef base(s) naming 'Identifier'")
    genlinks = {op["args"]["el"]: op["args"]["genlinks"] for op in follow.ops if op["op"] == "update_element"}
    assert genlinks == {name: "Parent=Ident;", time_: "Implements=Ident;"}
    off = planned(s, "package", TYPES, new, flips={follow.flip})
    assert next(i for i in off.items if i.flip == follow.flip).ops == []
    apply(s, result)
    assert element(s, f"{TYPES}::Name").values["attr_genlinks"] == "Parent=Ident;"


def test_attribute_rename_pairs_when_an_attribute_is_inserted_above(s):
    one = guid_of(attribute(s, f"{CORE_DATA}::Store", "sequence_bound"))
    text = text_of(s, "package", CORE_DATA)
    new = text.replace("class Store(Struct):\n", "class Store(Struct):\n    zero: string\n", 1).replace(
        "    sequence_bound: conlist(", "    bound_sequence: conlist("
    )
    result = ok(planned(s, "package", CORE_DATA, new))
    rename = next(i for i in result.items if i.kind == "rename")
    assert rename.summary == "~ Store.sequence_bound → Store.bound_sequence" and rename.target == one
    apply(s, result)
    assert guid_of(attribute(s, f"{CORE_DATA}::Store", "bound_sequence")) == one
    assert text_of(s, "package", CORE_DATA) == new


def test_attribute_rename_pairs_the_only_removed_and_added_one(s):
    one = guid_of(attribute(s, f"{CORE_DATA}::Store", "one"))
    text = text_of(s, "package", CORE_DATA)
    # `one` renamed and moved below `sequence_regular`: positions do not line up
    new = text.replace(
        '    one: "Identifier"\n    sequence_regular: list["Identifier"]\n',
        '    sequence_regular: list["Identifier"]\n    sequence_regular_x: string\n',
    )
    new = new.replace("    sequence_regular_x: string\n", '    first: "Identifier"\n')
    result = ok(planned(s, "package", CORE_DATA, new))
    rename = next(i for i in result.items if i.kind == "rename")
    assert rename.summary == "~ Store.one → Store.first" and rename.target == one
    apply(s, result)
    assert guid_of(attribute(s, f"{CORE_DATA}::Store", "first")) == one
    assert text_of(s, "package", CORE_DATA) == new


def test_typedef_base_typo_is_warned(ro):
    result, _ = edit(ro, "package", TYPES, "\nName = string\n", "\nName = strnig\n")
    (warning,) = ok(result).warnings
    assert warning.message == "unknown-base: 'strnig' is not a type in the model; kept as text"
    result, _ = edit(ro, "package", TYPES, "\nName = string\n", "\nName = string\n\nNick = strnig\n")
    (warning,) = ok(result).warnings
    assert warning.message == "unknown-base: 'strnig' is not a type in the model; kept as text"
    result, _ = edit(ro, "package", TYPES, "\nName = string\n", "\nName = float\n")
    assert ok(result).warnings == []  # another typedef's base


def test_duplicate_class_names_render_the_others_as_stubs(s):
    pkg = guid_of(s.working.resolve(s.find(CORE_DATA, kinds=("package",))))
    s.create_element(package=pkg, name="Store", type="Class")
    text = text_of(s, "package", CORE_DATA)
    assert text.count("class Store") == 1
    assert "# read-only: Class Store (duplicate name)" in text
    assert ok(planned(s, "package", CORE_DATA, text)).items == []
    result, _ = edit(s, "package", CORE_DATA, "    value: string\n", "    value: long\n")
    assert summaries(ok(result)) == ["~ FlexibleName.value type string → long"]


def test_stub_says_why_the_text_cannot_edit_it(s):
    pkg = guid_of(s.working.resolve(s.find(CORE_DATA, kinds=("package",))))
    odd = s.create_element(package=pkg, name="Odd", type="Class").guid
    s.add_attribute(el=odd, name="has space", type="string")
    s.create_element(package=pkg, name="not a name", type="Class")
    text = text_of(s, "package", CORE_DATA)
    assert "# read-only: Class Odd (attribute 'has space' has no Python name)" in text
    assert "# read-only: Class not a name (name is not a Python name)" in text
    assert ok(planned(s, "package", CORE_DATA, text)).items == []
