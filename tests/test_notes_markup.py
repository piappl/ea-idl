"""Conversion between a note as EA stores it and notes markdown."""

import pytest

from eaidl.notes_markup import ea_to_markdown, markdown_to_ea, merge_markdown

# A note as EA stores it: CRLF lines, blank lines, quotes, an EA list, inline tags and an entity
RICH = (
    'First paragraph with it\'s "quoted" text.\r\n'
    "\r\n"
    "Second paragraph to edit.\r\n"
    "<ul>\r\n"
    "\t<li>alpha</li>\r\n"
    "\t<li>beta's</li>\r\n"
    "</ul>\r\n"
    "\r\n"
    "Last <b>bold</b> and <u>underlined</u> line &amp; more."
)

# note 69 in nafv4.qea, as EA wrote it
NOTE_69 = (
    "This is formatted note.\r\nWe have bullets:\r\n<ul>\r\n\t<li>one </li>\r\n\t<li>two</li>\r\n</ul>\r\n"
    "Enumeration\r\n<ol>\r\n\t<li>one</li>\r\n\t<li>two</li>\r\n</ol>\r\n\r\n\r\n"
    "Ther is <b>bold, </b><i>italic, </i><u>underline </u><b><i><u>and all of them.</u></i></b>\r\n"
    "<b><i><u>\r\n</u></i></b>"
)


def test_markdown_keeps_quotes_blank_lines_and_list():
    assert ea_to_markdown(RICH) == (
        'First paragraph with it\'s "quoted" text.\n'
        "\n"
        "Second paragraph to edit.\n"
        "* alpha\n"
        "* beta's\n"
        "\n"
        "Last **bold** and <u>underlined</u> line & more."
    )


@pytest.mark.parametrize(
    "raw",
    [
        RICH,
        NOTE_69,
        "Line one\r\n\r\nSecond",
        'it\'s "x"',
        "a &lt; b &gt; c",
        "",
        "- not a list\r\n1. nor this\r\n+ nor that",
        "2 * 3 * 4 and a_b_c",
        "C:\\dir\\*.txt",
        "&lt;b&gt;literal&lt;/b&gt; and &amp;lt;",
        '<font color="#ff0000">red</font> <b> spaced </b>',
        "\t<ul>\r\n<li>not EA's layout</li></ul>",
    ],
)
def test_markdown_converts_back_to_the_stored_note(raw):
    assert markdown_to_ea(ea_to_markdown(raw)) == raw


def test_merge_changes_only_the_edited_paragraph():
    edited_md = ea_to_markdown(RICH).replace("Second paragraph to edit.", "Second paragraph, edited.")
    assert merge_markdown(RICH, edited_md) == RICH.replace("Second paragraph to edit.", "Second paragraph, edited.")


def test_merge_keeps_unedited_lines_even_with_bare_newlines():
    raw = "One 'a'\n\nTwo\nThree &quot;q&quot;"
    md = ea_to_markdown(raw).replace("Two", "Deux")
    assert merge_markdown(raw, md) == "One 'a'\n\nDeux\nThree &quot;q&quot;"


def test_merge_extends_a_list():
    raw = "Items:\r\n<ul>\r\n\t<li>one</li>\r\n</ul>\r\nEnd"
    md = ea_to_markdown(raw).replace("* one", "* one\n* two")
    assert merge_markdown(raw, md) == "Items:\r\n<ul>\r\n\t<li>one</li>\r\n\t<li>two</li>\r\n</ul>\r\nEnd"


def test_merge_keeps_blank_lines_a_file_dropped():
    raw = "\r\nBody\r\nMore\r\n\r\n"
    assert merge_markdown(raw, "Body\nChanged") == "\r\nBody\r\nChanged\r\n\r\n"


def test_markdown_markup():
    assert markdown_to_ea("**b** *i* ***bi*** a_b \\* <u>u</u> x < y & z") == (
        "<b>b</b> <i>i</i> <b><i>bi</i></b> a_b * <u>u</u> x &lt; y &amp; z"
    )
