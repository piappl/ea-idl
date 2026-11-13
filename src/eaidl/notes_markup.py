"""Conversion between a note as EA stores it and the markdown of a notes file.

EA stores a note as lines of text separated by ``\\r\\n``, with a small set of inline HTML tags
(``<b>``, ``<i>``, ``<u>``, ``<font>``, ``<a>`` ...), lists written as::

    <ul>\\r\\n\\t<li>one</li>\\r\\n\\t<li>two</li>\\r\\n</ul>

and ``<``, ``>``, ``&`` in text as ``&lt;``, ``&gt;``, ``&amp;``.

The markdown is line based: one markdown line is one EA line, and a blank line is a blank EA line.
``**bold**``, ``*italic*`` and ``* item`` / ``1. item`` lists are converted; any other HTML tag is kept
as written, and ``\\`` escapes a character that would otherwise be read as markup (``\\*``, ``\\<``).
``_`` is never markup, so identifiers survive. ``ea_to_markdown`` only uses markdown where it reads
back to the same stored text; otherwise it keeps the tags.

``merge_markdown`` writes an edited note back: blocks the reviewer did not touch keep EA's stored
text byte for byte; only edited blocks are converted from markdown.
"""

import difflib
import hashlib
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

#: EA's line break
CRLF = "\r\n"

_SEPARATOR = re.compile(r"\r\n|\n|\r")
_TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)([ \t][^<>\r\n]*)?/?>")
_ENTITY = re.compile(r"&(#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
_INLINE = {"b", "i", "u", "strong", "em", "font", "a", "sup", "sub", "span", "s", "strike"}
_BOLD = {"b", "strong"}
_ITALIC = {"i", "em"}
#: characters ``\\`` escapes in notes markdown
_ESCAPABLE = set("\\*<>&-+.")

# EA's own list layout; any other layout is kept as text, so it converts back unchanged
_LIST_OPEN = re.compile(r"^<(ul|ol)>$")
_LIST_ITEM = re.compile(r"^\t<li>(.*)</li>$")
_NESTED = re.compile(r"</?(li|ul|ol)\b", re.IGNORECASE)
_MD_BULLET = re.compile(r"^[*+-](?:[ \t]+(.*))?$")
_MD_NUMBER = re.compile(r"^[0-9]+\.(?:[ \t]+(.*))?$")

_NO_BLANK_LINE = r"(?:(?!\n[ \t]*\n).)"
_EMPHASIS = [
    (
        re.compile(r"(?<![*\w])\*\*\*(?=[^\s*])(" + _NO_BLANK_LINE + r"+?)\*\*\*(?![*\w])", re.DOTALL),
        "<b><i>",
        "</i></b>",
    ),
    (re.compile(r"(?<![*\w])\*\*(?=[^\s*])(" + _NO_BLANK_LINE + r"+?)\*\*(?![*\w])", re.DOTALL), "<b>", "</b>"),
    (re.compile(r"(?<![*\w])\*(?=[^\s*])(" + _NO_BLANK_LINE + r"+?)\*(?![*\w])", re.DOTALL), "<i>", "</i>"),
]
_PLACEHOLDER_BASE = 0xE000


def normalise_markdown(md: Optional[str]) -> str:
    """Markdown as compared for "unchanged": outer blank lines and trailing spaces ignored."""
    text = _SEPARATOR.sub("\n", md or "").strip()
    return "\n".join(line.rstrip() for line in text.split("\n"))


def markdown_checksum(md: Optional[str]) -> str:
    """MD5 of the normalised markdown, recorded at export to tell whether a reviewer edited a note."""
    return hashlib.md5(normalise_markdown(md).encode("utf-8")).hexdigest()


# --- markdown -> EA -------------------------------------------------------------------------------


def _inline_to_ea(md: str) -> str:
    """Convert one run of markdown text (no list lines) to EA's stored form."""
    held: List[str] = []

    def hold(text: str) -> str:
        held.append(text)
        return chr(_PLACEHOLDER_BASE + len(held) - 1)

    out = []
    i = 0
    while i < len(md):
        ch = md[i]
        if ch == "\\" and i + 1 < len(md) and md[i + 1] in _ESCAPABLE:
            out.append(hold(md[i + 1]))
            i += 2
            continue
        if ch == "<":
            tag = _TAG.match(md, i)
            if tag:
                out.append(hold(tag.group(0)))
                i = tag.end()
                continue
            out.append("&lt;")
        elif ch == "&":
            entity = _ENTITY.match(md, i)
            if entity:
                out.append(hold(entity.group(0)))
                i = entity.end()
                continue
            out.append("&amp;")
        elif ch == ">":
            out.append("&gt;")
        else:
            out.append(ch)
        i += 1
    text = "".join(out)
    for pattern, opening, closing in _EMPHASIS:
        text = pattern.sub(lambda m, o=opening, c=closing: o + m.group(1) + c, text)
    text = "".join(
        held[ord(c) - _PLACEHOLDER_BASE] if _PLACEHOLDER_BASE <= ord(c) < _PLACEHOLDER_BASE + len(held) else c
        for c in text
    )
    return text.replace("\n", CRLF)


def _list_kind(line: str) -> Optional[Tuple[str, str]]:
    """(``ul``/``ol``, item text) when a markdown line is a list item."""
    for kind, pattern in (("ul", _MD_BULLET), ("ol", _MD_NUMBER)):
        m = pattern.match(line)
        if m:
            return kind, m.group(1) or ""
    return None


def markdown_to_ea(md: Optional[str]) -> str:
    """Convert notes markdown to the text EA stores."""
    if not md:
        return ""
    lines = _SEPARATOR.sub("\n", md).split("\n")
    blocks = []
    i = 0
    while i < len(lines):
        item = _list_kind(lines[i])
        if item:
            kind = item[0]
            items = []
            while i < len(lines) and (current := _list_kind(lines[i])) and current[0] == kind:
                items.append(f"\t<li>{_inline_to_ea(current[1])}</li>")
                i += 1
            blocks.append(CRLF.join([f"<{kind}>", *items, f"</{kind}>"]))
        else:
            start = i
            while i < len(lines) and not _list_kind(lines[i]):
                i += 1
            blocks.append(_inline_to_ea("\n".join(lines[start:i])))
    return CRLF.join(blocks)


# --- EA -> markdown -------------------------------------------------------------------------------


def _text_to_md(text: str, at_line_start: bool, following: str = "") -> str:
    """Escape a stretch of EA text (no tags) as markdown; ``&lt;`` ``&gt;`` ``&amp;`` become characters.

    ``following`` is the stored text after the stretch (a tag), which a trailing ``\\`` would escape.
    """
    # (character, came from one of the three entities, index in ``text``)
    chars: List[Tuple[str, bool, int]] = []
    i = 0
    while i < len(text):
        for entity, ch in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
            if text.startswith(entity, i):
                chars.append((ch, True, i))
                i += len(entity)
                break
        else:
            chars.append((text[i], False, i))
            i += 1
    decoded = "".join(c for c, _, _ in chars)

    out = []
    line_start = at_line_start
    pos = 0
    while pos < len(chars):
        ch, from_entity, source = chars[pos]
        rest = decoded[pos:]
        step = 1
        if ch == "<":
            # "&lt;" stays an entity where "<" would read back as a tag
            out.append(("&lt;" if _TAG.match(rest) else "<") if from_entity else "\\<")
        elif ch == ">":
            out.append(">" if from_entity else "\\>")
        elif ch == "&":
            if from_entity:
                out.append("&amp;" if _ENTITY.match(rest) else "&")
            else:
                out.append("&" if _ENTITY.match(text, source) else "\\&")
        elif ch == "*":
            out.append("\\*")
        elif ch == "\\":
            after = rest[1:2] or following[:1]
            out.append("\\\\" if after and after in _ESCAPABLE else "\\")
        elif line_start and (marker := re.match(r"[-+](?=[ \t\n]|$)|[0-9]+\.(?=[ \t\n]|$)", rest)):
            # text that would read back as a list item
            out.append(marker.group(0)[:-1] + "\\" + marker.group(0)[-1])
            step = len(marker.group(0))
        else:
            out.append(ch)
        if ch == "\n":
            line_start = True
        elif ch not in " \t":
            line_start = False
        pos += step
    return "".join(out)


def _inline_to_md(raw: str, pretty: bool) -> str:
    """EA inline text (may span lines) as markdown; ``pretty`` uses ``**``/``*`` for bold and italic."""
    out: List[str] = []
    stack: List[Tuple[str, Optional[str]]] = []
    pos = 0
    for tag in _TAG.finditer(raw):
        if tag.start() > pos:
            out.append(_text_to_md(raw[pos : tag.start()], not out or out[-1].endswith("\n"), tag.group(0)))
        pos = tag.end()
        closing, name, attrs = tag.group(1), tag.group(2).lower(), tag.group(3)
        marker = "**" if name in _BOLD else "*" if name in _ITALIC else None
        if not closing:
            use = marker if pretty and marker and not attrs and not "".join(out).endswith("*") else None
            stack.append((name, use))
            out.append(use or tag.group(0))
        else:
            use = None
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == name:
                    use = stack[k][1]
                    del stack[k]
                    break
            out.append(use or tag.group(0))
    if pos < len(raw):
        out.append(_text_to_md(raw[pos:], not out or out[-1].endswith("\n")))
    return "".join(out)


def _block_text_to_md(raw: str) -> str:
    """A text block as markdown; falls back to keeping the tags when ``**``/``*`` would not read back."""
    target = _SEPARATOR.sub(CRLF, raw)
    md = _inline_to_md(_SEPARATOR.sub("\n", raw), pretty=True)
    if _inline_to_ea(md) == target and not any(_list_kind(line) for line in md.split("\n")):
        return md
    return _inline_to_md(_SEPARATOR.sub("\n", raw), pretty=False)


@dataclass
class _Block:
    """A stretch of the stored note that converts to markdown on its own."""

    raw: str  # stored text, without the separator that follows it
    separator: str  # the line break after it ("" for the last block)
    md: str
    is_list: Optional[str] = None  # "ul"/"ol" for an EA list


def _tag_depth(line: str) -> int:
    depth = 0
    for tag in _TAG.finditer(line):
        if tag.group(2).lower() in _INLINE and not tag.group(0).endswith("/>"):
            depth += -1 if tag.group(1) else 1
    return depth


def _segments(raw: str) -> List[_Block]:
    parts = _SEPARATOR.split(raw)
    seps = _SEPARATOR.findall(raw) + [""]
    blocks: List[_Block] = []
    i = 0
    while i < len(parts):
        opened = _LIST_OPEN.match(parts[i])
        if opened:
            kind = opened.group(1).lower()
            j = i + 1
            items = []
            while j < len(parts) and (item := _LIST_ITEM.match(parts[j])) and not _NESTED.search(item.group(1)):
                items.append(item.group(1))
                j += 1
            if j < len(parts) and parts[j] == f"</{kind}>":
                marker = (lambda n: "*") if kind == "ul" else (lambda n: f"{n}.")
                md = "\n".join(
                    f"{marker(n)} {_block_text_to_md(text)}" if text else marker(n) for n, text in enumerate(items, 1)
                )
                text = "".join(p + s for p, s in zip(parts[i:j], seps[i:j])) + parts[j]
                blocks.append(_Block(text, seps[j], md, kind))
                i = j + 1
                continue
        # a text block: one line, or several while an inline tag stays open across them
        j = i
        depth = _tag_depth(parts[j])
        while depth > 0 and j + 1 < len(parts):
            j += 1
            depth += _tag_depth(parts[j])
        text = "".join(p + s for p, s in zip(parts[i:j], seps[i:j])) + parts[j]
        blocks.append(_Block(text, seps[j], _block_text_to_md(text)))
        i = j + 1
    return blocks


def ea_to_markdown(raw: Optional[str]) -> str:
    """Convert a note as EA stores it to notes markdown."""
    if not raw:
        return ""
    return "\n".join(block.md for block in _segments(raw))


# --- write back -----------------------------------------------------------------------------------


def merge_markdown(raw: Optional[str], md: Optional[str]) -> str:
    """The stored note after applying edited markdown ``md`` to ``raw``.

    Blocks of ``raw`` whose markdown the reviewer left alone (ignoring leading and trailing spaces)
    are kept exactly as stored; the rest of ``md`` is converted with :func:`markdown_to_ea`.
    Blank lines at the start and end of the stored note are kept, as a notes file may drop them.
    New text uses the line break the note already uses (EA's ``\\r\\n`` unless it was written otherwise).
    """
    if not normalise_markdown(md):
        # a note that is blank either way stays as stored
        return (raw or "") if not normalise_markdown(ea_to_markdown(raw)) else ""
    core = _SEPARATOR.sub("\n", md).split("\n")
    while not core[0].strip():
        core.pop(0)
    while not core[-1].strip():
        core.pop()
    if not normalise_markdown(ea_to_markdown(raw)):
        return markdown_to_ea("\n".join(core))

    blocks = _segments(raw)
    old_lines = [line for block in blocks for line in block.md.split("\n")]
    lead = next(k for k, line in enumerate(old_lines) if line.strip())
    trail = next(k for k, line in enumerate(reversed(old_lines)) if line.strip())
    # a notes file may drop blank lines at either end; they are kept as stored
    new_lines = old_lines[:lead] + core + old_lines[len(old_lines) - trail :]
    matcher = difflib.SequenceMatcher(
        None, [line.strip() for line in old_lines], [line.strip() for line in new_lines], autojunk=False
    )
    new_of_old = {}
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            new_of_old[a + k] = b + k

    unchanged = set(new_of_old.values())

    # new line index -> block kept there, for blocks wholly unchanged
    kept_at = {}
    first = 0
    for index in range(len(blocks)):
        count = blocks[index].md.count("\n") + 1
        mapped = [new_of_old.get(k) for k in range(first, first + count)]
        first += count
        if None in mapped or mapped != list(range(mapped[0], mapped[0] + count)):
            continue
        kind = blocks[index].is_list
        if kind:
            # a list item typed next to the list joins it, so the stored list no longer stands alone
            joined = any(
                0 <= n < len(new_lines) and n not in unchanged and (_list_kind(new_lines[n]) or ("",))[0] == kind
                for n in (mapped[0] - 1, mapped[-1] + 1)
            )
            if joined:
                continue
        kept_at[mapped[0]] = (index, count)

    segments: List[Tuple[str, object]] = []
    pending: List[str] = []
    n = 0
    while n < len(new_lines):
        if n in kept_at:
            if pending:
                segments.append(("md", pending))
                pending = []
            index, count = kept_at[n]
            segments.append(("raw", index))
            n += count
        else:
            pending.append(new_lines[n])
            n += 1
    if pending:
        segments.append(("md", pending))

    # new text follows the line breaks the note already uses (EA's CRLF unless written otherwise)
    found = _SEPARATOR.findall(raw)
    line_break = max((CRLF, "\n", "\r"), key=found.count)
    out = []
    previous: Optional[int] = None
    for kind, value in segments:
        if out:
            out.append(blocks[previous].separator if kind == "raw" and previous == value - 1 else line_break)
        if kind == "raw":
            out.append(blocks[value].raw)
            previous = value
        else:
            out.append(markdown_to_ea("\n".join(value)).replace(CRLF, line_break))
            previous = None
    return "".join(out)
