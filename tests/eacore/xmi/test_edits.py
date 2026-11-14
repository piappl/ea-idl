from pathlib import Path
from types import SimpleNamespace

import pytest

from eacore.xmi.document import open_xmi
from eacore.xmi.edits import (
    TextEdit,
    element_span,
    insert_child,
    merge_edits,
    move_element,
    remove_element,
    resolve_moves,
)
from eacore.backends import XmiPatchError
from eacore.xmi.scan import scan_tags

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"


def apply(text: str, edits: list) -> str:
    for e in reversed(merge_edits(edits)):
        text = text[: e.start] + e.value + text[e.end :]
    return text


def _tag(doc, name, parent_idref=None, **attrs):
    """First tag called ``name`` with the given attributes (decoded values), under the element with that idref."""
    for t in doc.tags:
        if t.name != name:
            continue
        if any(doc.text[t.attrs[a].start : t.attrs[a].end] != v for a, v in attrs.items() if a in t.attrs) or any(
            a not in t.attrs for a in attrs
        ):
            continue
        if parent_idref is not None:
            p = doc.tags[t.parent]
            if parent_idref not in doc.text[p.start : p.end]:
                continue
        return t
    raise LookupError(name)


def test_remove_only_child_collapses_parent():
    doc = open_xmi(BEFORE)
    conn = _tag(doc, "connector", **{"xmi:idref": "EAID_F610F724_B54B_493b_B763_ED4BD6079B71"})
    tags = next(t for t in doc.tags if t.parent == conn.index and t.name == "tags")
    tag = next(t for t in doc.tags if t.parent == tags.index)
    edit = remove_element(doc, tag.index, "drop URI")
    out = apply(doc.text, [edit])
    after = open_xmi(AFTER).text
    marker = '<xrefs value="$XREFPROP=$XID={58B0C455-6FDE-4243-AC6D-F2D78B2318D8}'
    got, want = out.index(marker), after.index(marker)
    tail = "\t\t\t\t<tags/>\n\t\t\t</connector>\n"
    assert out[got:].split("\n", 1)[1].startswith(tail) and after[want:].split("\n", 1)[1].startswith(tail)


def test_remove_one_of_many_removes_its_lines():
    doc = open_xmi(AFTER)
    zeta = _tag(doc, "element", **{"xmi:idref": "EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2"})
    tags = next(t for t in doc.tags if t.parent == zeta.index and t.name == "tags")
    first = next(t for t in doc.tags if t.parent == tags.index)
    start, end = element_span(doc, first.index)
    assert doc.text[start:end].startswith("\t\t\t\t\t<tag ") and doc.text[start:end].endswith("/>\n")
    edit = remove_element(doc, first.index, "x")
    assert (edit.start, edit.end, edit.value) == (start, end, "")


def test_insert_child_opens_empty_parent():
    doc = open_xmi(BEFORE)
    attr = _tag(doc, "attribute", **{"xmi:idref": "EAID_0B8380EF_9ABB_4ba6_B657_27D39107F602"})
    tags = next(t for t in doc.tags if t.parent == attr.index and t.name == "tags")
    edit = insert_child(
        doc,
        tags.index,
        '<tag xmi:id="EAID_D5E1E7C4_B585_47a2_809B_4311DA78C82E" name="newAttrTag" value="1"/>',
        "add tag",
    )
    out = apply(doc.text, [edit])
    after = open_xmi(AFTER).text
    ea = "<tags>\n" + after[after.index('\t\t\t\t\t\t\t<tag xmi:id="EAID_D5E1E7C4') :].split("</tags>")[0] + "</tags>"
    at = after.index(ea)
    assert out[tags.start : tags.start + len(ea)] == ea
    assert after[at - 1] == "\t" and out[tags.start - 1] == "\t"
    assert ea.endswith("\t\t\t\t\t\t</tags>")


def test_insert_child_last_and_after_sibling():
    text = "<r>\n\t<a>\n\t\t<x/>\n\t\t<y/>\n\t</a>\n</r>\n"
    doc = SimpleNamespace(text=text, tags=scan_tags(text))
    last = insert_child(doc, 1, "<z>\n\t<w/>\n</z>", "z")
    assert apply(text, [last]) == "<r>\n\t<a>\n\t\t<x/>\n\t\t<y/>\n\t\t<z>\n\t\t\t<w/>\n\t\t</z>\n\t</a>\n</r>\n"
    mid = insert_child(doc, 1, "<z/>", "z", after=2)
    assert apply(text, [mid]) == "<r>\n\t<a>\n\t\t<x/>\n\t\t<z/>\n\t\t<y/>\n\t</a>\n</r>\n"
    moved = move_element(doc, 3, 0, "m")
    assert apply(text, moved) == "<r>\n\t<a>\n\t\t<x/>\n\t</a>\n\t<y/>\n</r>\n"
    with pytest.raises(XmiPatchError):
        move_element(doc, 1, 2, "bad")


def test_nested_removals_merge():
    outer = TextEdit(10, 50, "", "outer", True)
    inner = TextEdit(20, 30, "", "inner", True)
    patch = TextEdit(25, 26, "x", "inside")
    other = TextEdit(60, 70, "", "other", True)
    assert merge_edits([other, inner, patch, outer]) == [outer, other]


def test_partial_overlap_raises():
    with pytest.raises(XmiPatchError):
        merge_edits([TextEdit(10, 30, "", "a", True), TextEdit(20, 40, "", "b", True)])


def test_edit_inside_an_emptied_value_overlaps():
    """Only an element's removal makes the edits inside it moot: a value patch that empties its span is no removal,
    so an edit inside it is an overlap, named by both edits, not silently dropped."""
    emptied = TextEdit(10, 30, "", "emptied value")
    with pytest.raises(XmiPatchError, match=r"emptied value \[10:30\] and inside \[20:21\]"):
        merge_edits([emptied, TextEdit(20, 21, "x", "inside")])
    with pytest.raises(XmiPatchError, match=r"emptied value .* and insert"):
        merge_edits([emptied, TextEdit(20, 20, "x", "insert")])
    value_patch = SimpleNamespace(start=10, end=30, value="")  # a value patch has no ``removes``
    with pytest.raises(XmiPatchError, match=r"an edit at \[10:30\] and inside"):
        merge_edits([value_patch, TextEdit(20, 21, "x", "inside")])


def test_boundary_inserts_are_kept():
    removal = TextEdit(10, 50, "", "r", True)
    start = TextEdit(10, 10, "s", "s")
    end = TextEdit(50, 50, "e", "e")
    inside = TextEdit(30, 30, "i", "i")
    assert merge_edits([end, removal, inside, start]) == [start, removal, end]
    assert apply("." * 60, [end, removal, start]) == "." * 10 + "s" + "e" + "." * 10


def test_inserts_at_same_offset_keep_order():
    merged = merge_edits([TextEdit(5, 5, "A", "a"), TextEdit(5, 5, "B", "b"), TextEdit(5, 5, "C", "c")])
    assert len(merged) == 1 and merged[0].value == "ABC" and merged[0].start == merged[0].end == 5


def _tree():
    text = "<r>\n\t<a>\n\t\t<x/>\n\t\t<y/>\n\t</a>\n\t<b/>\n</r>\n"
    return text, SimpleNamespace(text=text, tags=scan_tags(text))


def test_remove_only_child_then_insert_into_same_parent_opens_parent():
    text = "<r>\n\t<a>\n\t\t<x/>\n\t</a>\n</r>\n"
    doc = SimpleNamespace(text=text, tags=scan_tags(text))
    edits = [remove_element(doc, 2, "rm"), insert_child(doc, 1, '<n v="1"/>', "add")]
    assert apply(text, edits) == '<r>\n\t<a>\n\t\t<n v="1"/>\n\t</a>\n</r>\n'
    assert apply(text, edits[::-1]) == apply(text, edits)


def test_move_only_child_to_its_own_parent_is_a_noop():
    text = "<r>\n\t<a>\n\t\t<x/>\n\t</a>\n</r>\n"
    doc = SimpleNamespace(text=text, tags=scan_tags(text))
    assert apply(text, move_element(doc, 2, 1, "mv")) == text


def test_removing_all_children_one_by_one_ends_empty():
    text, doc = _tree()
    out = apply(text, [remove_element(doc, 2, "x"), remove_element(doc, 3, "y")])
    assert out == "<r>\n\t<a/>\n\t<b/>\n</r>\n"
    # one of two removed, and an insert beside the other, leave the parent open
    kept = apply(text, [remove_element(doc, 2, "x")])
    assert kept == "<r>\n\t<a>\n\t\t<y/>\n\t</a>\n\t<b/>\n</r>\n"


def test_removing_all_children_and_inserting_keeps_only_new():
    text, doc = _tree()
    edits = [remove_element(doc, 2, "x"), remove_element(doc, 3, "y"), insert_child(doc, 1, "<n/>", "n", after=2)]
    assert apply(text, edits) == "<r>\n\t<a>\n\t\t<n/>\n\t</a>\n\t<b/>\n</r>\n"


def test_removed_parent_swallows_its_children_collapse():
    text, doc = _tree()
    edits = [remove_element(doc, 2, "x"), remove_element(doc, 3, "y"), remove_element(doc, 1, "a")]
    assert apply(text, edits) == "<r>\n\t<b/>\n</r>\n"


def test_resolve_moves_carries_the_edits_inside_the_moved_element():
    """A move's copy is built from the element's lines with the edits inside them applied (a value patch and a
    child's insert), re-indented to where its placeholder is; an insert at its boundary stays outside."""
    text = '<a>\n\t<b>\n\t\t<c v="1"/>\n\t</b>\n\t<d>\n\t</d>\n</a>\n'
    b_start, b_end = text.index("\t<b>"), text.index("\t<d>")
    value = text.index('"1"') + 1
    c_end = text.index("\t</b>")
    d_close = text.index("\t</d>")
    edits = [
        TextEdit(b_start, b_end, "", "move b", True),
        TextEdit(value, value + 1, "2", "patch"),
        TextEdit(c_end, c_end, "\t\t<e/>\n", "insert e"),
        TextEdit(d_close, d_close, "\t\t\x00move0\x00\n", "move b into d"),
        TextEdit(b_end, b_end, "\t<f/>\n", "insert f after b"),
    ]
    resolved = resolve_moves(text, edits, {"\x00move0\x00": (b_start, b_end, 1)})
    out = apply(text, resolved)
    assert out == '<a>\n\t<f/>\n\t<d>\n\t\t<b>\n\t\t\t<c v="2"/>\n\t\t\t<e/>\n\t\t</b>\n\t</d>\n</a>\n'


def test_resolve_moves_refuses_an_unplaced_move():
    text = "<a>\n\t<b/>\n</a>\n"
    start, end = text.index("\t<b/>"), text.index("</a>")
    with pytest.raises(XmiPatchError, match="no place"):
        resolve_moves(text, [TextEdit(start, end, "", "move b", True)], {"\x00move0\x00": (start, end, 1)})
