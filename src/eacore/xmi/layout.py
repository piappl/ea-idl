"""EA's unformatted export (FormatXML=0): the whole model on the line after the XML declaration.

Whole-element edits (``eacore.xmi.edits``) work on lines, as EA's formatted export lays them out. An unformatted
export holds the same content (probe 6, O2; its import round-trips like the formatted one, I1), so the backend plans
against an indented copy (``indent``: a newline and one tab per depth before each tag that follows another tag) and
writes the result back without that whitespace (``compact``). Values hold their newlines and tabs as character
references, so after an edit every literal newline in the model is one ``indent`` or a fragment added.
"""

import re

from eacore.xmi.scan import Tag

_BETWEEN_TAGS = re.compile(r">\n\t*<")


def is_unformatted(text: str, tags: list[Tag]) -> bool:
    """True if nothing from the root on is on a line of its own: no newline from the root's start tag on."""
    return bool(tags) and "\n" not in text[tags[0].start :]


def indent(text: str, tags: list[Tag]) -> str:
    """``text`` with a newline and ``depth`` tabs before every start or end tag that directly follows another tag."""
    at: list[tuple[int, int]] = []
    for tag in tags[1:]:
        if text[tag.start - 1] == ">":
            at.append((tag.start, tag.depth))
    for tag in tags:
        if tag.self_closing:
            continue
        close = text.rfind("</", tag.end, tag.close_end)
        if close > 0 and text[close - 1] == ">":
            at.append((close, tag.depth))
    out: list[str] = []
    cursor = 0
    for pos, depth in sorted(at):
        out.append(text[cursor:pos])
        out.append("\n" + "\t" * depth)
        cursor = pos
    out.append(text[cursor:])
    return "".join(out)


def compact(text: str, root: int) -> str | None:
    """Undo ``indent`` from offset ``root`` (the root's start tag) on; ``None`` if a newline would remain (a
    fragment with a newline that is not between two tags)."""
    body = _BETWEEN_TAGS.sub("><", text[root:])
    return None if "\n" in body else text[:root] + body
