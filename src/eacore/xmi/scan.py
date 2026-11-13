"""Byte-exact tag scanner for XMI text.

Reports where each start/empty-element tag and attribute value sits in the
decoded string, so callers can patch values in place without regenerating
the document.
"""

import re
from dataclasses import dataclass, field

# Markup that is skipped whole. Order matters: comment/CDATA/PI/DOCTYPE before tags.
_SKIP = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<![^>\[]*(?:\[.*?\])?\s*>|</[^>]*>", re.DOTALL)
_TAG_OPEN = re.compile(r"<([^\s/>=!?]+)")
_ATTR = re.compile(r"""\s*([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_TAG_END = re.compile(r"\s*(/?)>")


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True)
class Tag:
    index: int
    name: str
    start: int
    end: int
    attrs: dict[str, Span] = field(default_factory=dict)
    self_closing: bool = False


def scan_tags(text: str) -> list[Tag]:
    """Start and empty-element tags in document order; ``attrs`` spans exclude the quotes."""
    tags: list[Tag] = []
    pos = 0
    while True:
        lt = text.find("<", pos)
        if lt < 0:
            return tags
        skip = _SKIP.match(text, lt)
        if skip:
            pos = skip.end()
            continue
        opened = _TAG_OPEN.match(text, lt)
        if not opened:
            raise ValueError(f"malformed markup at offset {lt}")
        attrs: dict[str, Span] = {}
        cur = opened.end()
        while True:
            attr = _ATTR.match(text, cur)
            if not attr:
                break
            group = 2 if attr.group(2) is not None else 3
            attrs[attr.group(1)] = Span(attr.start(group), attr.end(group))
            cur = attr.end()
        close = _TAG_END.match(text, cur)
        if not close:
            raise ValueError(f"malformed tag <{opened.group(1)}> at offset {lt}")
        tags.append(Tag(len(tags), opened.group(1), lt, close.end(), attrs, close.group(1) == "/"))
        pos = close.end()
