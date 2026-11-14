"""Byte-exact tag scanner for XMI text.

Reports where each start/empty-element tag and attribute value sits in the
decoded string, so callers can patch values in place without regenerating
the document.
"""

import re
from dataclasses import dataclass, field, replace

# Markup that is skipped whole. Order matters: comment/CDATA/PI/DOCTYPE before tags.
_SKIP = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<![^>\[]*(?:\[.*?\])?\s*>", re.DOTALL)
_END_TAG = re.compile(r"</[^>]*>")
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
    close_end: int = -1  # just after the end tag, or after "/>" of an empty-element tag
    parent: int | None = None  # index of the enclosing tag
    depth: int = 0  # 0 for the root


def scan_tags(text: str) -> list[Tag]:
    """Start and empty-element tags in document order; ``attrs`` spans exclude the quotes.

    ``close_end``, ``parent`` and ``depth`` give each element's extent and place in the tree."""
    tags: list[Tag] = []
    stack: list[int] = []
    pos = 0
    while True:
        lt = text.find("<", pos)
        if lt < 0:
            if stack:
                raise ValueError(f"unclosed element <{tags[stack[-1]].name}>")
            return tags
        skip = _SKIP.match(text, lt)
        if skip:
            pos = skip.end()
            continue
        ended = _END_TAG.match(text, lt)
        if ended:
            if not stack:
                raise ValueError(f"unmatched end tag at offset {lt}")
            top = stack.pop()
            tags[top] = replace(tags[top], close_end=ended.end())
            pos = ended.end()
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
        empty = close.group(1) == "/"
        parent = stack[-1] if stack else None
        tags.append(
            Tag(
                len(tags),
                opened.group(1),
                lt,
                close.end(),
                attrs,
                empty,
                close.end() if empty else -1,
                parent,
                len(stack),
            )
        )
        if not empty:
            stack.append(len(tags) - 1)
        pos = close.end()
