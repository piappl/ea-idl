"""Fragment builders reproduce EA's own text for new objects (probe 4's after export)."""

import re
from pathlib import Path

import pytest

from eacore.records import Ref
from eacore.xmi import fragments as f
from eacore.xmi.codec import encode_attr
from eacore.xmi.document import open_xmi
from eacore.xmi.index import index_document, xmi_id
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"

FRESH = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"
FRESH_ENUM = "{AAFF0628-B561-4118-A477-5619E8B297D3}"
LIT_A = "{DB25B864-C20D-4c4b-8AEF-599ED3AB30E8}"
FRESH_PKG = "{967F9088-2ECC-489f-9264-0AFDDC6B9856}"
IN_FRESH = "{F72D9280-CF1B-486c-811F-37B5C9C54612}"
REQ_1 = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
LINKS = "{8DDC7CF1-005B-4c4f-958C-91F4DAF4B828}"
GENERALIZATION = "{6864E39F-5AC8-424b-A56A-F6A7F335F6DB}"
USES = "{B2ECD17A-F30C-4fb4-BFDC-1D73A09CB817}"
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"
ADDED_INT = "{3995BBE2-4EF3-42a9-93A2-F92DDFD1A1BF}"
ADDED_CLASS = "{D4530F76-F8F4-460f-8451-42C1101BEAE9}"
ADDED_NEW_PRIM = "{99AA4EB8-1E27-4b32-B32A-9D3D2FDED1AF}"
AA_SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"
ZZ_LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"
TAGS = {
    "newTag": ("t_objectproperties", "{C012AE52-011B-4a29-B9FE-93B7AEDE48A3}"),
    "newEmpty": ("t_objectproperties", "{324157E4-1BFC-4c11-8499-626B4D2C38B2}"),
    "newMemo": ("t_objectproperties", "{600C7D43-4619-4c6e-B186-DDDA3E53F883}"),
    "newWithNotes": ("t_objectproperties", "{F0451237-E057-4cc3-8B77-8007BB7701D5}"),
    "newAttrTag": ("t_attributetag", "{D5E1E7C4-B585-47a2-809B-4311DA78C82E}"),
    "connTag": ("t_connectortag", "{4DA473FF-8C1E-42f7-A3BE-D98DE27D3E27}"),
}
ENC = "windows-1252"


@pytest.fixture(scope="module")
def doc():
    return open_xmi(AFTER)


@pytest.fixture(scope="module")
def rs(doc):
    return read_records(doc)[0]


@pytest.fixture(scope="module")
def idx(doc):
    return index_document(doc)


def flat(text: str) -> str:
    """Text with each line's leading tabs removed: indentation is ``insert_child``'s job."""
    return "\n".join(line.lstrip("\t") for line in text.split("\n"))


def ea(doc, index: int) -> str:
    tag = doc.tags[index]
    return flat(doc.text[tag.start : tag.close_end])


def ea_lines(doc, *indexes: int) -> str:
    return "\n".join(ea(doc, i) for i in indexes)


def values(rs, table, key):
    return rs.get(table, key).values


def xrefs(rs, doc, owner_tag: int) -> list[dict]:
    """The t_xref rows the reader made from ``owner``'s ``xrefs/@value``, in their order."""
    text = doc.text[doc.tags[owner_tag].start : doc.tags[owner_tag].close_end]
    found = re.search(r'\n\t*<xrefs value="([^"]*)"/>\n(?!.*<xrefs )', text, re.S)
    if found is None:
        return []
    return [values(rs, "t_xref", xid) for xid in re.findall(r"\$XID=(.*?)\$XID;", found.group(1))]


def child(doc, parent: int, name: str) -> int:
    return next(t.index for t in doc.tags if t.parent == parent and t.name == name)


def test_xmi_id():
    assert xmi_id(FRESH) == "EAID_32E9D5EA_185B_43ec_9465_F08A6C63E14B"
    assert xmi_id(FRESH_PKG, package=True) == "EAPK_967F9088_2ECC_489f_9264_0AFDDC6B9856"


def test_index_finds_copies(doc, idx):
    fresh = xmi_id(FRESH)
    assert doc.tags[idx.uml[fresh]].name == "packagedElement"
    assert idx.uml_package_of[fresh] == "EAPK_6C2D8279_3CBE_4ff4_9E5E_211D1FE8EF25"
    assert idx.uml_package_of[xmi_id(IN_FRESH)] == xmi_id(FRESH_PKG, package=True)
    assert doc.tags[idx.ext_elements[fresh]].name == "element"
    assert doc.tags[idx.ext_attributes[xmi_id(ADDED_INT)]].name == "attribute"
    assert doc.tags[idx.ext_connectors[xmi_id(LINKS)]].name == "connector"
    assert len(idx.links[xmi_id(LINKS)]) == 2
    assert [doc.tags[i].name for i in idx.apps[xmi_id(ZETA)]].count("thecustomprofile:newTag") == 1
    stereotype, extension = idx.profile_stereotypes["newTag"]
    assert 'xmi:id="Class_newTag"' in doc.text[doc.tags[extension].start : doc.tags[extension].end]
    assert doc.tags[stereotype].name == "packagedElement"
    assert "DataElement" in idx.embedded_profiles["NAFv4-Core"]
    assert "newTag" in idx.embedded_profiles["thecustomprofile"]
    assert {"thecustomprofile", "NAFv4-Core", "SysML", "EAUML"} <= idx.declared_prefixes
    assert "IDL" not in idx.declared_prefixes
    assert {"float", "int", "string"} <= set(idx.primitives)
    assert doc.tags[idx.uml_model].name == "uml:Model"
    assert doc.tags[idx.primitivetypes].name == "primitivetypes"
    assert doc.tags[idx.custom_profile].name == "uml:Profile"
    assert idx.max_literal == max(int(n) for n in re.findall(r'xmi:id="EAID_LI(\d{6})', doc.text))
    assert idx.max_localid["element"] >= 97 and idx.max_localid["package"] >= 19
    subject = next(iter(idx.diagram_objects))
    assert all(doc.tags[i].name == "element" for i in idx.diagram_objects[subject])


def test_ext_element_matches_ea(doc, rs, idx):
    fresh = idx.ext_elements[xmi_id(FRESH)]
    links = [f.links_entry(values(rs, "t_connector", key), encoding=ENC) for key in (GENERALIZATION, LINKS, USES)]
    built = f.ext_element(values(rs, "t_object", FRESH), localid=93, package_name="probe", links=links, encoding=ENC)
    assert flat(built) == ea(doc, fresh)

    enum = idx.ext_elements[xmi_id(FRESH_ENUM)]
    literal = idx.ext_attributes[xmi_id(LIT_A)]
    attribute = f.ext_attribute(values(rs, "t_attribute", LIT_A), 57, xrefs=xrefs(rs, doc, literal), encoding=ENC)
    built = f.ext_element(
        values(rs, "t_object", FRESH_ENUM), localid=94, package_name="probe", attributes=[attribute], encoding=ENC
    )
    assert flat(built) == ea(doc, enum)

    in_fresh = idx.ext_elements[xmi_id(IN_FRESH)]
    built = f.ext_element(values(rs, "t_object", IN_FRESH), localid=97, package_name="fresh_pkg", encoding=ENC)
    assert flat(built) == ea(doc, in_fresh)

    req = idx.ext_elements[xmi_id(REQ_1)]
    built = f.ext_element(values(rs, "t_object", REQ_1), localid=88, package_name="data", encoding=ENC)
    assert flat(built) == ea(doc, req)

    pkg = idx.ext_elements[xmi_id(FRESH_PKG, package=True)]
    built = f.ext_element(
        values(rs, "t_object", FRESH_PKG),
        values(rs, "t_package", FRESH_PKG),
        localid=19,
        package_name="probe",
        encoding=ENC,
    )
    assert flat(built) == ea(doc, pkg)


def test_uml_class_and_enum_match_ea(doc, rs, idx):
    general = f.uml_generalization(values(rs, "t_connector", GENERALIZATION), encoding=ENC)
    built = f.uml_class(values(rs, "t_object", FRESH), "uml:Class", children=[general], encoding=ENC)
    assert flat(built) == ea(doc, idx.uml[xmi_id(FRESH)])

    literal = f.uml_attribute(values(rs, "t_attribute", LIT_A), None, (101, 102), encoding=ENC)
    built = f.uml_class(values(rs, "t_object", FRESH_ENUM), "uml:Enumeration", children=[literal], encoding=ENC)
    assert flat(built) == ea(doc, idx.uml[xmi_id(FRESH_ENUM)])

    in_fresh = f.uml_class(values(rs, "t_object", IN_FRESH), "uml:Class", encoding=ENC)
    assert flat(in_fresh) == ea(doc, idx.uml[xmi_id(IN_FRESH)])
    built = f.uml_package(values(rs, "t_package", FRESH_PKG), children=[in_fresh], encoding=ENC)
    assert flat(built) == ea(doc, idx.uml[xmi_id(FRESH_PKG, package=True)])

    req = f.uml_class(values(rs, "t_object", REQ_1), "uml:Class", encoding=ENC)
    assert flat(req) == ea(doc, idx.uml[xmi_id(REQ_1)])


@pytest.mark.parametrize(
    ("key", "type_ref", "literals", "localid"),
    [
        (ADDED_INT, "EAJava_int", (87, 88), 54),
        (ADDED_CLASS, xmi_id(ALPHA), (85, 86), 55),
        (ADDED_NEW_PRIM, "EAJava_float", (89, 90), 56),
        (LIT_A, None, (101, 102), 57),
    ],
)
def test_attribute_fragments_match_ea(doc, rs, idx, key, type_ref, literals, localid):
    record = values(rs, "t_attribute", key)
    assert flat(f.uml_attribute(record, type_ref, literals, encoding=ENC)) == ea(doc, idx.uml[xmi_id(key)])
    ext = idx.ext_attributes[xmi_id(key)]
    assert flat(f.ext_attribute(record, localid, xrefs=xrefs(rs, doc, ext), encoding=ENC)) == ea(doc, ext)


def test_connector_fragments_match_ea(doc, rs, idx):
    fresh, zeta, alpha = (values(rs, "t_object", key) for key in (FRESH, ZETA, ALPHA))
    for key, target, localid, end_localids in (
        (GENERALIZATION, zeta, 65, (93, 85)),
        (LINKS, alpha, 64, (93, 86)),
        (USES, alpha, 66, (93, 86)),
    ):
        connector = values(rs, "t_connector", key)
        ext = idx.ext_connectors[xmi_id(key)]
        built = f.ext_connector(connector, fresh, target, localid, end_localids=end_localids, encoding=ENC)
        assert flat(built) == ea(doc, ext)
        for link in idx.links[xmi_id(key)]:
            assert flat(f.links_entry(connector, encoding=ENC)) == ea(doc, link)

    links = values(rs, "t_connector", LINKS)
    built = f.uml_association(links, {"src": (99, 100), "dst": (83, 84)}, encoding=ENC)
    assert flat(built) == ea(doc, idx.uml[xmi_id(LINKS)])
    generalization = values(rs, "t_connector", GENERALIZATION)
    assert flat(f.uml_generalization(generalization, encoding=ENC)) == ea(doc, idx.uml[xmi_id(GENERALIZATION)])
    assert flat(f.uml_dependency(values(rs, "t_connector", USES), encoding=ENC)) == ea(doc, idx.uml[xmi_id(USES)])


def test_annotated_element_matches_ea(doc, rs, idx):
    note_link = values(rs, "t_connector", "{325CDAC2-2CA1-4767-9C7C-BAFF4BBF081E}")
    note = Ref("t_object", "{4BB77D14-ABDA-432e-854A-3BD0A4D48744}")
    comment = idx.uml["EAID_4BB77D14_ABDA_432e_854A_3BD0A4D48744"]
    assert flat(f.annotated_element(note_link, note=note, encoding=ENC)) == ea(
        doc, child(doc, comment, "annotatedElement")
    )


@pytest.mark.parametrize("name", list(TAGS))
def test_tag_fragments_match_ea(doc, rs, name):
    table, key = TAGS[name]
    found = [t for t in doc.tags if t.name == "tag" and doc.text[t.start : t.end].find(xmi_id(key)) > 0]
    assert len(found) == 1
    assert flat(f.ext_tag(table, values(rs, table, key), encoding=ENC)) == ea(doc, found[0].index)


def _app(doc, idx, owner: str, name: str) -> int:
    return next(i for i in idx.apps[owner] if doc.tags[i].name == name)


def test_app_and_profile_stereotype_match_ea(doc, idx):
    for name, meta, owner, attrs in (
        ("newTag", "Class", xmi_id(ZETA), {"newTag": "x"}),
        ("newAttrTag", "Property", xmi_id(AA_SECOND), {"newAttrTag": "1"}),
        ("connTag", "Association", xmi_id(OWNS), {"connTag": "c"}),
        ("optional", "Property", xmi_id(ZZ_LAST), {}),
    ):
        app = _app(doc, idx, owner, f"thecustomprofile:{name}")
        assert flat(f.app("thecustomprofile", name, meta, owner, attrs, encoding=ENC)) == ea(doc, app)
        stereotype, extension = idx.profile_stereotypes[name]
        built = f.profile_stereotype(name, meta, tag=bool(attrs), encoding=ENC)
        assert flat(built) == ea_lines(doc, stereotype, extension)
    typedef = _app(doc, idx, "EAID_C80FCE8A_8284_4170_8861_36ECC06D8915", "thecustomprofile:IDL__idlTypedef")
    built = f.app(
        "thecustomprofile",
        "IDL__idlTypedef",
        "Class",
        "EAID_C80FCE8A_8284_4170_8861_36ECC06D8915",
        {"__EAStereoName": "IDL::idlTypedef"},
        encoding=ENC,
    )
    assert flat(built) == ea(doc, typedef)


def test_primitive_matches_ea(doc, idx):
    assert flat(f.primitive("float", encoding=ENC)) == ea(doc, idx.primitives["float"])
    assert flat(f.primitive("int", encoding=ENC)) == ea(doc, idx.primitives["int"])
    assert flat(f.primitive("Node", encoding=ENC)) == ea(doc, idx.primitives["Node"])


@pytest.mark.parametrize("path", [BEFORE, AFTER])
def test_xrefs_value_round_trips(path):
    doc = open_xmi(path)
    rs = read_records(doc)[0]
    count = 0
    for tag in doc.tags:
        if tag.name != "xrefs" or "value" not in tag.attrs:
            continue
        span = tag.attrs["value"]
        raw = doc.text[span.start : span.end]
        rows = [values(rs, "t_xref", xid) for xid in re.findall(r"\$XID=(.*?)\$XID;", raw)]
        assert encode_attr(f.xrefs_value(rows), doc.encoding) == raw
        count += 1
    assert count > 10


@pytest.mark.parametrize("name", ['a"b<é€ü\n', "x→y"])
def test_fragment_escapes_like_ea(doc, rs, idx, tmp_path, name):
    record = dict(values(rs, "t_object", FRESH), attr_name=name)
    general = f.uml_generalization(values(rs, "t_connector", GENERALIZATION), encoding=ENC)
    uml = f.uml_class(record, "uml:Class", children=[general], encoding=ENC)
    assert f' name="{encode_attr(name, ENC)}" ' in uml
    links = [f.links_entry(values(rs, "t_connector", key), encoding=ENC) for key in (GENERALIZATION, LINKS, USES)]
    ext = f.ext_element(record, localid=93, package_name="probe", links=links, encoding=ENC)
    assert f' name="{encode_attr(name, ENC)}" ' in ext
    text = doc.text
    for index, built in sorted(
        ((idx.uml[xmi_id(FRESH)], uml), (idx.ext_elements[xmi_id(FRESH)], ext)), key=lambda p: -doc.tags[p[0]].start
    ):
        tag = doc.tags[index]
        depth = "\t" * tag.depth
        text = text[: tag.start] + built.replace("\n", "\n" + depth) + text[tag.close_end :]
    path = tmp_path / "escaped.xmi"
    path.write_bytes(text.encode(ENC))
    patched = read_records(open_xmi(path))[0]
    assert patched.get("t_object", FRESH).values["attr_name"] == name


def test_fragments_nest_with_relative_tabs(doc, rs, idx):
    """A fragment's lines are EA's lines less the root's depth, so ``insert_child`` reproduces EA's text."""

    def relative(index: int) -> str:
        tag = doc.tags[index]
        return "\n".join(
            line.removeprefix("\t" * tag.depth) for line in doc.text[tag.start : tag.close_end].split("\n")
        )

    literal = idx.ext_attributes[xmi_id(LIT_A)]
    attribute = f.ext_attribute(values(rs, "t_attribute", LIT_A), 57, xrefs=xrefs(rs, doc, literal), encoding=ENC)
    enum = f.ext_element(
        values(rs, "t_object", FRESH_ENUM), localid=94, package_name="probe", attributes=[attribute], encoding=ENC
    )
    assert enum == relative(idx.ext_elements[xmi_id(FRESH_ENUM)])
    links = f.uml_association(values(rs, "t_connector", LINKS), {"src": (99, 100), "dst": (83, 84)}, encoding=ENC)
    assert links == relative(idx.uml[xmi_id(LINKS)])
    stereotype, extension = idx.profile_stereotypes["newTag"]
    assert f.profile_stereotype("newTag", "Class", tag=True, encoding=ENC) == relative(stereotype) + "\n" + relative(
        extension
    )


NODE_ID = "{8A0299CF-0289-42f6-984A-BCD72B6581B9}"  # Node -> Identifier "id", navigable target (before export)
SELF = "{73C21C82-3D34-46f5-A7E4-4130E050BE84}"  # Node -> Node "children", navigable target


@pytest.mark.parametrize("key", [NODE_ID, SELF])
def test_navigable_association_matches_ea(key):
    """A navigable target end is not an ``ownedEnd`` of the association but an ``ownedAttribute`` (with
    ``association=``) of the source class; the association keeps both ``memberEnd``s (EA's own text, byte for
    byte, in the before export)."""
    before = open_xmi(BEFORE)
    rs, idx = read_records(before)[0], index_document(before)
    connector = values(rs, "t_connector", key)
    assert connector["attr_destisnavigable"] == 1
    assert f.uml_association(connector, {}, encoding=ENC) == relative(before, idx.uml[xmi_id(key)])
    end = idx.uml["EAID_dst" + xmi_id(key)[7:]]
    assert before.tags[end].name == "ownedAttribute"
    assert f.uml_navigable_end(connector, (), encoding=ENC) == relative(before, end)


def test_navigable_source_end_not_evidenced():
    connector = {"attr_ea_guid": NODE_ID, "attr_sourceisnavigable": 1, "attr_destisnavigable": 0}
    with pytest.raises(ValueError, match="navigable src end"):
        f.uml_association(connector, {}, encoding=ENC)
    with pytest.raises(ValueError, match="not navigable"):
        f.uml_navigable_end(connector, (), encoding=ENC)


def relative(doc, index: int) -> str:
    tag = doc.tags[index]
    return "\n".join(line.removeprefix("\t" * tag.depth) for line in doc.text[tag.start : tag.close_end].split("\n"))
