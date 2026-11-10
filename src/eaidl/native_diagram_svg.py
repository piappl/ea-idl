"""
Native EA Diagram SVG Renderer.

Converts a :class:`~eaidl.native_diagram_model.NativeDiagram` (the portable
AST produced by :class:`~eaidl.native_diagram_extractor.NativeDiagramExtractor`)
into a standalone SVG string.

Visual conventions
------------------
* **Class / Part nodes** — header band + attribute compartment.
* **Note nodes** — dog-eared note with portable SVG text.
* **Generalization** — solid line, hollow triangle arrowhead at parent.
* **Association** — solid line; arrowheads follow the EA direction setting.
* **Aggregation** — diamond at the aggregate end; fill follows its EA flag.
* **Usage / dependency / abstraction / realization** — dashed lines.
* **NoteLink** — dashed line, no arrowhead.

Coordinate system
-----------------
EA stores positions in a canvas space where Y is zero or negative (Y decreases
downward on screen).  Conversion to SVG coordinates::

    svg_x      = node.rect_left
    svg_y      = -node.rect_top
    svg_width  = node.rect_right  - node.rect_left
    svg_height = node.rect_top    - node.rect_bottom

The SX/SY and EX/EY offsets in the geometry string express displacements from
the geometric centre of the source/target node in EA space (positive Y = up).
When all are zero/absent the renderer clips the straight line to the node border.

Styling
-------
Pass a :class:`~eaidl.config.NativeDiagramStyleConfig` to :func:`render_svg`
to override any colour or font.  The defaults match a clean blue-and-white theme.
"""

from __future__ import annotations

import base64
import colorsys
import copy
import heapq
import math
import re
import textwrap
import xml.etree.ElementTree as ET
from html import unescape
from html.parser import HTMLParser
from io import StringIO
from typing import Dict, List, Optional, Tuple

from eaidl import native_font_metrics
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeSequenceMessage,
)

# ---------------------------------------------------------------------------
# Layout constants (geometry only — not user-overridable)
# ---------------------------------------------------------------------------
PADDING_X = 8  # horizontal text padding inside a node
PADDING_Y = 5  # vertical text padding
HEADER_H = 22  # fixed height of the header band
ATTR_ROW_H = 16  # height per attribute row
NOTE_FOLD = 12  # EA's dog-ear fold size for Note objects
SVG_PAD = 30  # white-space margin around the whole diagram
NOTE_INNER_PAD = 6  # padding inside note content area
LIFELINE_HEAD_H = 50  # EA's standard lifeline head height
LIFELINE_TAIL = 50  # EA runs lifelines past the lowest sequence content
ACTIVATION_BAR_W = 12  # width of execution specification (activation) box
LIFELINE_MSG_FIRST_GAP = 39  # EA drops the first unplaced message 39 below the head
LIFELINE_MSG_STEP = 38  # EA steps successive unplaced messages down by 38
LIFELINE_HEAD_W = 120  # head box width given to a lifeline without a stored rect

# ---------------------------------------------------------------------------
# HTML → XHTML conversion for Note content
# ---------------------------------------------------------------------------

# Block-level tags that generate their own line-breaks in HTML layout;
# we strip adjacent bare \r\n next to these so we don't double-space.
_BLOCK_TAGS = {"ul", "ol", "li"}

# Tags whose end form is also a block-level tag
_BLOCK_END_TAGS = {"/ul", "/ol", "/li"}

# Tags allowed through unchanged (void → self-close)
_VOID_TAGS = {"br", "img", "hr"}

# Tags EA typically uses for inline formatting
_INLINE_TAGS = {"b", "i", "u"}


class _XhtmlEmitter(HTMLParser):
    """Parse EA HTML and emit well-formed XHTML into a StringIO buffer."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._buf = StringIO()
        self._in_block = 0  # nesting level inside block elements

    def handle_starttag(self, tag: str, attrs) -> None:
        tag_l = tag.lower()
        if tag_l in _VOID_TAGS:
            self._buf.write(f"<{tag_l}/>")
        else:
            attr_str = ""
            for name, val in attrs:
                if val is None:
                    attr_str += f" {name}"
                else:
                    val_esc = val.replace("&", "&amp;").replace('"', "&quot;")
                    attr_str += f' {name}="{val_esc}"'
            self._buf.write(f"<{tag_l}{attr_str}>")
        if tag_l in _BLOCK_TAGS:
            self._in_block += 1

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in _VOID_TAGS:
            return  # already self-closed in handle_starttag
        self._buf.write(f"</{tag_l}>")
        if tag_l in _BLOCK_TAGS:
            self._in_block = max(0, self._in_block - 1)

    def handle_data(self, data: str) -> None:
        # Normalise line endings
        data = data.replace("\r\n", "\n").replace("\r", "\n")
        if self._in_block == 0:
            # Outside lists: convert newlines to <br/>
            data = data.replace("\n", "<br/>")
            self._buf.write(data)
        else:
            # Inside lists: strip structural whitespace, escape text nodes
            stripped = data.strip("\n\t ")
            if stripped:
                esc = stripped.replace("&", "&amp;").replace("<", "&lt;")
                self._buf.write(esc)

    def handle_entityref(self, name: str) -> None:
        self._buf.write(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._buf.write(f"&#{name};")

    def result(self) -> str:
        return self._buf.getvalue()


def _ea_html_to_xhtml(raw: Optional[str]) -> str:
    """
    Convert EA note HTML to a well-formed XHTML fragment suitable for
    embedding inside an SVG ``<foreignObject>``.

    Handles ``<b>``, ``<i>``, ``<u>``, ``<ul>``, ``<ol>``, ``<li>``,
    ``<br>``, ``\\r\\n`` line-breaks, and basic character entities.
    """
    if not raw:
        return ""
    emitter = _XhtmlEmitter()
    emitter.feed(raw)
    xhtml = emitter.result()
    # Remove trailing empty inline-formatting wrappers EA sometimes emits
    xhtml = re.sub(r"(<(?:b|i|u)>)\s*(<br/>)?\s*(</(?:b|i|u)>)", "", xhtml)
    # Collapse runs of 3+ consecutive <br/> into two
    xhtml = re.sub(r"(<br/>){3,}", "<br/><br/>", xhtml)
    return xhtml.strip()


class _PlainNoteEmitter(HTMLParser):
    """Preserve EA note paragraphs and list markers for portable SVG text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: List[str] = []
        self.current: List[str] = []
        self.lists: List[List[object]] = []
        self.in_item = False

    def _flush(self) -> None:
        line = re.sub(r"\s+", " ", "".join(self.current)).strip()
        if line:
            self.lines.append(line)
        self.current.clear()

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("ul", "ol"):
            self._flush()
            self.lists.append([tag, 0])
        elif tag == "li":
            self._flush()
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                self.current.append(f"{self.lists[-1][1]}. ")
            else:
                self.current.append("- ")
            self.in_item = True
        elif tag in ("br", "p", "div"):
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "li":
            self._flush()
            self.in_item = False
        elif tag in ("ul", "ol"):
            self._flush()
            if self.lists:
                self.lists.pop()
        elif tag in ("p", "div"):
            self._flush()

    def handle_data(self, data: str) -> None:
        data = data.replace("\r\n", "\n").replace("\r", "\n")
        if self.in_item:
            self.current.append(data.replace("\n", " "))
        else:
            parts = data.split("\n")
            for index, part in enumerate(parts):
                if index:
                    self._flush()
                self.current.append(part)


def _plain_note_lines(raw: str) -> List[str]:
    emitter = _PlainNoteEmitter()
    emitter.feed(raw)
    emitter._flush()
    return emitter.lines


class _FormattedNoteEmitter(HTMLParser):
    """Keep the inline formatting and explicit paragraph gaps EA stores."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: List[List[Tuple[str, Dict[str, str]]]] = [[]]
        self.formats: List[Tuple[str, Dict[str, str]]] = []
        self.lists: List[List[object]] = []

    def _break(self, explicit: bool = False) -> None:
        if explicit or self.rows[-1]:
            self.rows.append([])

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("b", "strong", "i", "em", "u", "font"):
            attributes = dict(attrs)
            formatting = {}
            if tag in ("b", "strong"):
                formatting["font-weight"] = "bold"
            elif tag in ("i", "em"):
                formatting["font-style"] = "italic"
            elif tag == "u":
                formatting["text-decoration"] = "underline"
            elif re.fullmatch(r"#[0-9a-fA-F]{6}", attributes.get("color") or ""):
                formatting["fill"] = attributes["color"]
            self.formats.append((tag, formatting))
        elif tag == "br":
            self._break(explicit=True)
        elif tag in ("p", "div"):
            self._break()
        elif tag in ("ul", "ol"):
            self._break()
            self.lists.append([tag, 0])
        elif tag == "li":
            self._break()
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                self.handle_data(f"{self.lists[-1][1]}. ")
            else:
                self.handle_data("- ")

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.formats) - 1, -1, -1):
            if self.formats[index][0] == tag:
                del self.formats[index:]
                break
        if tag in ("p", "div", "li"):
            self._break()
        elif tag in ("ul", "ol"):
            self._break()
            if self.lists:
                self.lists.pop()

    def handle_data(self, data: str) -> None:
        formatting = {}
        for _, values in self.formats:
            formatting.update(values)
        data = data.replace("\r\n", "\n").replace("\r", "\n")
        if self.lists:
            # CRLF and indentation between list tags describe the HTML,
            # not blank lines in the displayed note.  Newlines inside an
            # item are ordinary whitespace; explicit <br> still breaks rows.
            data = data.replace("\n", " ")
            if not data.strip() and not self.rows[-1]:
                return
        parts = data.split("\n")
        for index, part in enumerate(parts):
            if index:
                self._break(explicit=True)
            if part:
                self.rows[-1].append((part, formatting.copy()))


def _formatted_note_rows(raw: str, width: float, font_size: float) -> List[List[Tuple[str, Dict[str, str]]]]:
    """Wrap styled words together, retaining empty source lines as vertical space."""
    emitter = _FormattedNoteEmitter()
    emitter.feed(raw)
    rows = []
    for paragraph in emitter.rows:
        if not paragraph:
            rows.append([])
            continue
        current = []
        line_width = 0.0
        pending_space = False
        for text, formatting in paragraph:
            bold = formatting.get("font-weight") == "bold"
            # KD-30: force-split any token wider than the wrap width into
            # measured-width chunks glued without spaces (EA-ish force-wrap),
            # so an unbreakable path token cannot overflow the note box.  The
            # force-break is deliberately scoped to note bodies: EA clips (not
            # wraps) overflowing header/attribute text, so forcing splits
            # there would regress diagrams where EA renders clipped single
            # lines.
            tokens: List[Tuple[str, bool]] = []
            gap = pending_space
            for token in re.findall(r"\s+|\S+", text):
                if token.isspace():
                    gap = True
                    continue
                if _measured_text_width(token, font_size, bold) > width:
                    chunks = _force_break_width(token, width, font_size, bold)
                    tokens.append((chunks[0], gap))
                    tokens.extend((chunk, False) for chunk in chunks[1:])
                else:
                    tokens.append((token, gap))
                gap = False
            pending_space = gap
            for token, space_before in tokens:
                prefix = " " if space_before and current else ""
                token_width = _measured_text_width(prefix + token, font_size, bold)
                if current and line_width + token_width > width:
                    rows.append(current)
                    current = []
                    line_width = 0.0
                    prefix = ""
                piece = prefix + token
                if current and current[-1][1] == formatting:
                    current[-1] = (current[-1][0] + piece, formatting)
                else:
                    current.append((piece, formatting))
                line_width += _measured_text_width(piece, font_size, bold)
        rows.append(current)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _set_note_row(label: ET.Element, row: List[Tuple[str, Dict[str, str]]]) -> None:
    """Use tspans only when the source has formatting, keeping plain SVG text simple."""
    if all(not formatting for _, formatting in row):
        label.text = "".join(text for text, _ in row)
    else:
        label.set("xml:space", "preserve")
        defaults = {
            "font-weight": label.get("font-weight", "normal"),
            "font-style": label.get("font-style", "normal"),
            "text-decoration": label.get("text-decoration", "none"),
            "fill": label.get("fill", "#000000"),
        }
        label.text = row[0][0]
        label.attrib.update(row[0][1])
        for text, formatting in row[1:]:
            ET.SubElement(label, "tspan", **(defaults | formatting)).text = text


def ea_text_width(text: str, font_size: float) -> float:
    """Approximate EA/Carlito glyph widths without a platform font dependency (also sizes eaedit's layout boxes)."""
    width = 0.0
    for char in text:
        if char in "ilI.,:;!|'`":
            width += 2.2
        elif char in "frtJ":
            width += 3.3
        elif char == " ":
            width += 2.5
        elif char in "mwMW@":
            width += 7.2
        elif char.isupper():
            width += 5.8
        elif char.isdigit():
            width += 5.0
        elif char in "()[]":
            width += 3.0
        elif char in "-_":
            width += 5.0
        else:
            width += 4.5
    return width * font_size / 10


#: The name the renderer's own callers use.
_ea_text_width = ea_text_width


def _force_break_width(text: str, max_width: float, font_size: float, bold: bool = False) -> List[str]:
    """Split a token wider than ``max_width`` into consecutive measured-width chunks.

    EA's force-wrap breaks unbreakable words (long paths, URLs) mid-token: the
    text is scanned greedily and cut at the last character that still fits,
    always keeping at least one character per chunk so the split terminates
    even when a single glyph exceeds the width.
    """
    chunks: List[str] = []
    chunk = ""
    for char in text:
        if chunk and _measured_text_width(chunk + char, font_size, bold) > max_width:
            chunks.append(chunk)
            chunk = char
        else:
            chunk += char
    if chunk:
        chunks.append(chunk)
    return chunks


def _wrap_measured_text(paragraph: str, max_width: float, font_size: float, bold: bool = False) -> List[str]:
    """Wrap greedily on measured Carlito widths, honouring ``::`` as a break opportunity.

    Whitespace breaks work like ``_wrap_ea_text`` (at least one unit per line, no
    leading space on continuations).  A position immediately after a ``::`` inside
    a token is also a legal break, so qualified names wrap after the separator
    with the ``::`` staying on the broken-before fragment.
    """
    units: List[Tuple[str, bool]] = []
    space_before = False
    for token in re.findall(r"\s+|\S+", paragraph):
        if token.isspace():
            space_before = True
            continue
        for fragment in re.split(r"(?<=::)", token):
            if fragment:
                units.append((fragment, space_before))
                space_before = False
    if not units:
        return []
    lines = []
    current = units[0][0]
    for text, gap in units[1:]:
        candidate = f"{current} {text}" if gap else current + text
        if _measured_text_width(candidate, font_size, bold) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = text
    lines.append(current)
    return lines


def _wrap_ea_text(paragraph: str, max_width: float, font_size: float) -> List[str]:
    """Wrap on words using measured glyph widths rather than character count."""
    return _wrap_measured_text(paragraph, max_width, font_size)


def _measured_text_width(text: str, font_size: float, bold: bool = False) -> float:
    """Measure the bundled EA reference face for fitting, without changing layout estimates."""
    return native_font_metrics.text_width(text, font_size, bold)


def _fit_ea_label(text: str, max_width: float, font_size: float, bold: bool = False) -> str:
    """Return *text* unchanged when it fits; otherwise trim to a ``...`` ellipsis prefix."""
    if _measured_text_width(text, font_size, bold) <= max_width + 1e-9:
        return text
    trimmed = text
    while True:
        trimmed = trimmed[:-1]
        candidate = trimmed.rstrip() + "..."
        if _measured_text_width(candidate, font_size, bold) <= max_width + 1e-9:
            return candidate
        if not trimmed:
            return ""


def _set_fitted_label(label: ET.Element, text: str, fitted: str) -> None:
    """Set fitted label text, keeping the full value reachable via a child title."""
    label.text = fitted
    if fitted != text:
        ET.SubElement(label, "title").text = text


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _node_link_href(node: NativeDiagramNode, style) -> Optional[str]:
    """
    Compute the href for a linkable node, or ``None`` if links are disabled.

    * When ``style.node_link_template`` is ``""``  → no link.
    * When it is ``None``  → placeholder ``eaidl:{guid}`` (or ``eaidl:#{object_id}``
      if the node has no GUID).
    * Otherwise the template is formatted with ``name``, ``guid``,
      ``object_id``, ``stereotype``.
    """
    template = style.node_link_template
    if template == "":
        return None
    guid = node.ea_guid or f"#{node.object_id}"
    if template is None:
        return f"eaidl:{guid}"
    return template.format(
        name=node.name,
        guid=guid,
        object_id=node.object_id,
        stereotype=node.stereotype or "",
    )


def svg_link_map(diagram: NativeDiagram) -> Dict[str, Dict]:
    """
    Return a dict mapping each named node\'s ``ea_guid`` to its metadata.

    The returned structure is deliberately compatible with the YAML exported by
    ``model_export.py``.  Keys match ``ModelClass.guid`` so post-processors can
    join the two data sources on GUID::

        link_map = svg_link_map(diagram)
        # link_map['{3522A830-...}'] ==
        #   {'name': 'Message', 'object_id': 35,
        #    'object_type': 'Class', 'stereotype': 'struct',
        #    'href_placeholder': 'eaidl:{3522A830-...}'}

    Nodes without a GUID (unusual) use the key ``"#<object_id>"`` instead.
    """
    result: Dict[str, Dict] = {}
    for node in diagram.nodes:
        if node.object_type == "Note":
            continue
        key = node.ea_guid or f"#{node.object_id}"
        result[key] = {
            "name": node.name,
            "object_id": node.object_id,
            "object_type": node.object_type,
            "stereotype": node.stereotype,
            "href_placeholder": f"eaidl:{key}",
        }
    return result


def rewrite_svg_links(svg: str, guid_to_url: Dict[str, str]) -> str:
    """
    Replace ``eaidl:{guid}`` placeholder hrefs in *svg* with real URLs.

    :param svg: SVG string as produced by :func:`render_svg`.
    :param guid_to_url: Mapping of ``ea_guid`` → URL string, e.g. from a
        post-processor that has consulted the model YAML.
    :return: Updated SVG string.
    """
    for guid, url in guid_to_url.items():
        svg = svg.replace(f"eaidl:{guid}", url)
    return svg


def _ea_to_svg(node: NativeDiagramNode) -> Tuple[float, float, float, float]:
    """Return (x, y, width, height) in SVG coordinates for *node*."""
    x = float(node.rect_left)
    y = float(-node.rect_top)
    w = float(node.rect_right - node.rect_left)
    h = float(node.rect_top - node.rect_bottom)
    return x, y, w, h


def _node_center(node: NativeDiagramNode) -> Tuple[float, float]:
    x, y, w, h = _ea_to_svg(node)
    return x + w / 2, y + h / 2


def _colorref_to_css(colorref: int, fallback: Optional[str] = None) -> Optional[str]:
    """Convert an EA Windows COLORREF (0x00BBGGRR) to CSS RGB."""
    if colorref < 0:
        return fallback
    r = colorref & 0xFF
    g = (colorref >> 8) & 0xFF
    b = (colorref >> 16) & 0xFF
    return f"#{r:02x}{g:02x}{b:02x}"


def _connector_saved_color(conn: NativeDiagramConnector) -> Optional[str]:
    """Explicit saved connector colour: placement Color, then t_connector.LineColor."""
    return _colorref_to_css(conn.style.color) or _colorref_to_css(conn.default_color)


def _node_border(node: NativeDiagramNode, style, fallback: str) -> str:
    """
    Effective node border: explicit placement LCol, then the model-wide
    ``t_object.Bordercolor``, then the caller's theme/config fallback.
    Disrespecting EA colours disables every saved colour.
    """
    if style.respect_ea_colors:
        color = _colorref_to_css(node.style.line_color) or _colorref_to_css(node.default_line_color)
        if color:
            return color
    return fallback


def _slot_rotation_transform(slot, x, y) -> Optional[str]:
    """SVG rotate transform for a label slot with a nonzero ROT value."""
    rotation = getattr(slot, "rotation", 0) if slot is not None else 0
    if not rotation:
        return None
    return f"rotate({rotation},{x},{y})"


def _node_backfill(node: NativeDiagramNode, style, fallback: str) -> str:
    """Effective node fill from saved colours: placement BCol, then t_object.Backcolor."""
    if style.respect_ea_colors:
        color = _colorref_to_css(node.style.background_color) or _colorref_to_css(node.default_background_color)
        if color:
            return color
    return fallback


def _node_font(node: NativeDiagramNode, style, fallback: str) -> str:
    """Effective node text colour: the model-wide ``t_object.Fontcolor``, then the fallback.

    Explicitly styled rich-text runs keep their own colours; those override this
    value downstream (``_set_note_row`` merges run formatting over the base).
    """
    if style.respect_ea_colors:
        color = _colorref_to_css(node.default_font_color)
        if color:
            return color
    return fallback


def _darker_fill(hex_base: str) -> str:
    """Hex ``rrggbb`` one sixteenth darker in HSL lightness (clamped, rounded)."""
    r, g, b = (int(hex_base[i : i + 2], 16) / 255 for i in (0, 2, 4))
    hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
    lightness = min(max(lightness - 1 / 16, 0.0), 1.0)
    r2, g2, b2 = colorsys.hls_to_rgb(hue, lightness, saturation)
    return "#{:02x}{:02x}{:02x}".format(round(r2 * 255), round(g2 * 255), round(b2 * 255))


def _theme_fill_paint(fill: str, style) -> str:
    """EA's horizontal body gradient for a coloured EA-detail body fill.

    Returns ``url(#ea-fill-hex)`` only in EA-detail + respect-EA-colours mode
    for a non-white six-digit hex fill; white and any other paint stay flat.
    The definition is appended afterwards by :func:`_append_used_color_defs`
    (only referenced gradients materialise).  Callers decide shape
    eligibility; this only interprets the paint.
    """
    if not (style.ea_detail_nodes and style.respect_ea_colors):
        return fill
    match = re.fullmatch(r"#([0-9a-fA-F]{6})", fill)
    if match and match.group(1).lower() != "ffffff":
        return f"url(#ea-fill-{match.group(1).lower()})"
    return fill


_GRADIENT_URL = re.compile(r"url\(#ea-fill-([0-9a-f]{6})\)")
_CLONE_URL = re.compile(r"url\(#(.+)-([0-9a-f]{6})\)")


def _append_used_color_defs(root: ET.Element) -> None:
    """Materialise the deferred colour defs by scanning the finished tree.

    Collects ``url(#ea-fill-hex)`` fills and ``url(#base-hex)`` marker
    references actually present in *root*, then appends sorted gradient and
    deep-copied marker clones to ``<defs>``.  Recolouring touches the stroke
    and only solid fills that equalled the original stroke (hollow, white and
    ``none`` interiors are preserved).  Render-local: nothing is remembered
    between calls, so renders are isolated and reentrant.
    """
    defs = root.find("defs")
    if defs is None:
        return
    gradient_bases: set = set()
    clone_pairs: set = set()
    for element in root.iter():
        if element.tag == "marker":
            continue
        fill = element.get("fill")
        if fill and fill.startswith("url(#ea-fill-"):
            match = _GRADIENT_URL.fullmatch(fill)
            if match:
                gradient_bases.add(match.group(1))
        for key in ("marker-start", "marker-end"):
            url = element.get(key)
            if url and re.search(r"-[0-9a-f]{6}\)$", url):
                match = _CLONE_URL.fullmatch(url)
                if match:
                    clone_pairs.add((match.group(2), match.group(1)))
    for base in sorted(gradient_bases):
        gradient = ET.SubElement(defs, "linearGradient", id=f"ea-fill-{base}", x1="0%", y1="0%", x2="100%", y2="0%")
        ET.SubElement(gradient, "stop", offset="0%", **{"stop-color": f"#{base}"})
        ET.SubElement(gradient, "stop", offset="20%", **{"stop-color": f"#{base}"})
        ET.SubElement(gradient, "stop", offset="100%", **{"stop-color": _darker_fill(base)})
    original_markers = {marker.get("id"): marker for marker in defs.findall("marker")}
    for color, base_id in sorted(clone_pairs):
        original = original_markers.get(base_id)
        if original is None:
            raise KeyError(f"cannot recolour marker '{base_id}': no such base marker in defs")
        clone = copy.deepcopy(original)
        clone.set("id", f"{base_id}-{color}")
        new_color = f"#{color}"
        for child in clone.iter():
            original_stroke = child.get("stroke")
            if original_stroke and original_stroke != "none":
                child.set("stroke", new_color)
                if child.get("fill") == original_stroke:
                    child.set("fill", new_color)
        defs.append(clone)


def _node_background(node: NativeDiagramNode, style) -> str:
    """Use an explicit EA fill, then a stereotype fill, then the default."""
    ea_stereotype_fills = (
        {
            "InformationElement": "#66b2e4",
            "DataElement": "#ef7d00",
            "idlEnum": "#ef7d00",
            "idlStruct": "#ef7d00",
            "idlUnion": "#ef7d00",
            "idlTypedef": "#ef7d00",
            "ResourceArchitecture": "#ef7d00",
            "ResourceRole": "#ff9b37",
            "ResourceArtifact": "#ef7d00",
            "ResourceInterface": "#ef7d00",
            "ResourceConstraint": "#ef7d00",
            "ResourceStateDescription": "#ef7d00",
            "System": "#ef7d00",
            "Standard": "#ffd618",
            "ArchitecturalDescription": "#ffd618",
            "View": "#ffd618",
            "Viewpoint": "#ffd618",
            "OperationalActivity": "#66b2e4",
            "OperationalArchitecture": "#66b2e4",
            "OperationalPerformer": "#66b2e4",
            "OperationalRole": "#c8e1fa",
            "OperationalStateDescription": "#66b2e4",
        }
        if style.ea_detail_nodes
        else {}
    )
    fallback = style.stereotype_bg_colors.get(
        node.stereotype, ea_stereotype_fills.get(node.stereotype, style.node_bg_color)
    )
    if style.respect_ea_colors:
        color = _colorref_to_css(node.style.background_color) or _colorref_to_css(node.default_background_color)
        return color or fallback
    return fallback


def _compact_label_lines(name: str, width: float, height: float, style, has_context: bool) -> Tuple[int, List[str]]:
    """Fit a class name into its EA box, preferring CamelCase break points."""
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|\d+|[^A-Za-z\d]+", name)
    usable_h = max(10, height - (22 if has_context else 10))
    for font_size in range(max(8, min(style.font_size, 16)), 7, -1):
        max_chars = max(2, int((width - 12) / (font_size * 0.58)))
        lines: List[str] = []
        current = ""
        for part in parts:
            while part:
                room = max_chars - len(current)
                if room <= 0:
                    lines.append(current)
                    current = ""
                    room = max_chars
                if len(part) <= room:
                    current += part
                    part = ""
                else:
                    if current:
                        lines.append(current)
                        current = ""
                    else:
                        lines.append(part[:max_chars])
                        part = part[max_chars:]
        if current:
            lines.append(current)
        if len(lines) * font_size * 1.2 <= usable_h:
            return font_size, lines or [name]
    return 8, lines or [name]


def _clip_to_rect(
    cx: float,
    cy: float,
    w: float,
    h: float,
    dx: float,
    dy: float,
) -> Tuple[float, float]:
    """
    Return the point where the ray from (cx, cy) in direction (dx, dy) first
    crosses the boundary of the axis-aligned rectangle centred at (cx, cy)
    with dimensions w×h.  If dx==dy==0 returns (cx, cy).
    """
    if dx == 0 and dy == 0:
        return cx, cy
    hw, hh = w / 2, h / 2
    # Clip in X and Y separately
    tx = (hw / abs(dx)) if dx != 0 else math.inf
    ty = (hh / abs(dy)) if dy != 0 else math.inf
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def _stateflow_anchor_endpoint(
    node: NativeDiagramNode,
    offset_x: Optional[int],
    offset_y: Optional[int],
    tolerance: float = 4.0,
) -> Optional[Tuple[float, float]]:
    """
    Anchor-faithful StateFlow endpoint: EA measures SX/SY/EX/EY from the
    element centre, so the drawn endpoint is centre + offset.  Accept only
    when the point lies on the bounding rect border or within *tolerance*
    pixels of it (inward or outward).  A deeply-interior point is a stale
    value left by a moved element and an outside point is out of date; both
    return None so the caller keeps the existing heuristic endpoint.
    """
    if not offset_x and not offset_y:
        return None
    cx, cy = _node_center(node)
    x, y, width, height = _ea_to_svg(node)
    left, top, right, bottom = x, y, x + width, y + height
    px, py = cx + (offset_x or 0), cy - (offset_y or 0)
    outside_x = max(left - px, px - right, 0.0)
    outside_y = max(top - py, py - bottom, 0.0)
    if outside_x or outside_y:
        distance = math.hypot(outside_x, outside_y)
    else:
        distance = min(px - left, right - px, py - top, bottom - py)
    if distance > tolerance:
        return None
    return px, py


def _edge_points(
    src: NativeDiagramNode,
    tgt: NativeDiagramNode,
    sx: Optional[int] = None,
    sy: Optional[int] = None,
    ex: Optional[int] = None,
    ey: Optional[int] = None,
    waypoints: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """
    Compute the start (on source border) and end (on target border) of a
    connector line.

    EA stores endpoint offsets from each node centre. Some offsets specify
    only the coordinate *along* a side (the other coordinate is zero or near
    zero). In that case, project the point onto the side facing the next bend
    or other node. With no offset, clip the centre-to-centre ray as before.
    """
    scx, scy = _node_center(src)
    tcx, tcy = _node_center(tgt)
    _, _, sw, sh = _ea_to_svg(src)
    _, _, tw, th = _ea_to_svg(tgt)

    first_target = waypoints[0] if waypoints else (tcx, tcy)
    last_source = waypoints[-1] if waypoints else (scx, scy)

    def anchored(node, cx, cy, width, height, ox, oy, toward):
        if (ox is None and oy is None) or (abs(ox or 0) <= 1 and abs(oy or 0) <= 1):
            dx, dy = toward[0] - cx, toward[1] - cy
            return _clip_to_rect(cx, cy, width, height, dx, dy)

        candidate = (cx + (ox or 0), cy - (oy or 0))
        left, top, _, _ = _ea_to_svg(node)
        right, bottom = left + width, top + height
        distances = (
            abs(candidate[0] - left),
            abs(candidate[0] - right),
            abs(candidate[1] - top),
            abs(candidate[1] - bottom),
        )
        if min(distances) <= 3 and left - 3 <= candidate[0] <= right + 3 and top - 3 <= candidate[1] <= bottom + 3:
            return candidate

        dx, dy = toward[0] - cx, toward[1] - cy
        if abs(dx / max(width, 1)) >= abs(dy / max(height, 1)):
            return (right if dx >= 0 else left, min(max(candidate[1], top), bottom))
        return (min(max(candidate[0], left), right), bottom if dy >= 0 else top)

    p1 = anchored(src, scx, scy, sw, sh, sx, sy, first_target)
    p2 = anchored(tgt, tcx, tcy, tw, th, ex, ey, last_source)

    return p1, p2


def _waypoints_svg(conn: NativeDiagramConnector) -> List[Tuple[float, float]]:
    """Convert stored waypoints to SVG coordinate space."""
    return [(float(wp[0]), float(-wp[1])) for wp in conn.geometry.waypoints]


def _bend_edge_point(node: NativeDiagramNode, bend: Tuple[float, float]) -> Optional[Tuple[float, float]]:
    """Continue an orthogonal bend to the nearest side of its class box."""
    x, y, width, height = _ea_to_svg(node)
    bx, by = bend
    if x <= bx <= x + width:
        if by < y:
            return bx, y
        if by > y + height:
            return bx, y + height
    if y <= by <= y + height:
        if bx < x:
            return x, by
        if bx > x + width:
            return x + width, by
    return None


def _diamond_anchor(node: NativeDiagramNode, toward: Tuple[float, float]) -> Tuple[float, float]:
    """Attach an activity flow to a decision/merge diamond's actual vertex."""
    x, y, width, height = _ea_to_svg(node)
    cx, cy = x + width / 2, y + height / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if abs(dx / width) >= abs(dy / height):
        return (x + width if dx >= 0 else x, cy)
    return (cx, y + height if dy >= 0 else y)


def _single_stale_bend(
    src: NativeDiagramNode,
    tgt: NativeDiagramNode,
    waypoints: List[Tuple[float, float]],
) -> bool:
    """A lone point far outside both nodes is likely an obsolete EA Path."""
    if len(waypoints) != 1:
        return False
    sx, sy, sw, sh = _ea_to_svg(src)
    tx, ty, tw, th = _ea_to_svg(tgt)
    left, right = min(sx, tx), max(sx + sw, tx + tw)
    top, bottom = min(sy, ty), max(sy + sh, ty + th)
    bx, by = waypoints[0]
    return max(left - bx, bx - right, top - by, by - bottom) > 75


def _ea_straight_route(
    src: NativeDiagramNode,
    tgt: NativeDiagramNode,
    conn: NativeDiagramConnector,
    waypoints: List[Tuple[float, float]],
) -> Optional[List[Tuple[float, float]]]:
    """Use EA's horizontal/vertical EDGE routes when the boxes overlap.

    EA may retain obsolete Path points after a connector becomes straight.
    In that case its export follows the EDGE mode and the current boxes, not
    the stored Path. Explicit endpoint offsets still select a position along
    the common edge (notably for tall classes).
    """
    geo = conn.geometry
    has_diamond = src.object_type in ("Decision", "MergeNode") or tgt.object_type in ("Decision", "MergeNode")
    if (
        src.object_id == tgt.object_id
        or has_diamond
        and not (geo.edge_style == 4 and _single_stale_bend(src, tgt, waypoints))
        or geo.edge_style not in (2, 3, 4)
        or conn.source_feature_guid
        or conn.target_feature_guid
    ):
        return None
    sx, sy, sw, sh = _ea_to_svg(src)
    tx, ty, tw, th = _ea_to_svg(tgt)
    scx, scy = sx + sw / 2, sy + sh / 2
    tcx, tcy = tx + tw / 2, ty + th / 2
    overlap_y = (max(sy, ty), min(sy + sh, ty + th))
    overlap_x = (max(sx, tx), min(sx + sw, tx + tw))

    both_centres_share_row = overlap_y[0] <= scy <= overlap_y[1] and overlap_y[0] <= tcy <= overlap_y[1]
    explicit_same_row = (
        geo.source_y is not None
        and geo.end_y is not None
        and (geo.source_y != 0 or geo.end_y != 0)
        and abs((scy - geo.source_y) - (tcy - geo.end_y)) <= 3
    )
    wide_target = th >= 2 * sh and ty <= scy <= ty + th
    wide_source = sh >= 2 * th and sy <= tcy <= sy + sh
    horizontal_ea_route = (
        geo.edge_style == 4
        and both_centres_share_row
        or geo.edge_style == 2
        and (explicit_same_row or wide_target or wide_source or abs(scy - tcy) <= 3)
    )
    if horizontal_ea_route and overlap_y[0] <= overlap_y[1] and (sx + sw <= tx or tx + tw <= sx):
        # Keep a meaningful authored bend. A bend outside the shared row is
        # stale for this straight route, as in EA's Object generalization.
        if waypoints and any(overlap_y[0] <= y <= overlap_y[1] for _, y in waypoints):
            return None
        y = scy - geo.source_y if geo.source_y is not None else scy
        if not overlap_y[0] <= y <= overlap_y[1]:
            y = tcy - geo.end_y if geo.end_y is not None else tcy
        y = min(max(y, overlap_y[0]), overlap_y[1])
        return [(sx + sw, y), (tx, y)] if scx < tcx else [(sx, y), (tx + tw, y)]

    vertical_gap = max(ty - (sy + sh), sy - (ty + th), 0)
    explicit_vertical = (
        geo.source_x is not None and geo.end_x is not None and abs((scx + geo.source_x) - (tcx + geo.end_x)) <= 3
    )
    source_vertical = (
        geo.source_x is not None and geo.end_x is None and overlap_x[0] <= scx + geo.source_x <= overlap_x[1]
    )
    if (
        geo.edge_style in (3, 4)
        and overlap_x[0] <= overlap_x[1]
        and (sy + sh <= ty or ty + th <= sy)
        and (
            explicit_vertical
            or source_vertical
            or (vertical_gap > 3 * max(sh, th) and geo.source_x in (None, 0) and geo.end_x in (None, 0))
        )
    ):
        if waypoints and any(overlap_x[0] <= x <= overlap_x[1] for x, _ in waypoints):
            return None
        x = scx + geo.source_x if explicit_vertical or source_vertical else (overlap_x[0] + overlap_x[1]) / 2
        if not overlap_x[0] <= x <= overlap_x[1]:
            x = tcx + geo.end_x if explicit_vertical else x
        x = min(max(x, overlap_x[0]), overlap_x[1])
        return [(x, sy + sh), (x, ty)] if scy < tcy else [(x, sy), (x, ty + th)]
    return None


def _ea_contained_flow_route(
    src: NativeDiagramNode, tgt: NativeDiagramNode, conn: NativeDiagramConnector, waypoints: List[Tuple[float, float]]
) -> Optional[List[Tuple[float, float]]]:
    """Route contained operational exchanges along EA's selected EDGE side.

    The enclosing architecture and child share the child's saved coordinate
    along that side, regardless of model ownership or the enclosing offset.
    """
    geo = conn.geometry
    if (
        conn.connector_type != "InformationFlow"
        or waypoints
        or conn.source_feature_guid
        or conn.target_feature_guid
        or geo.edge_style not in (1, 2, 3, 4)
    ):
        return None

    def contains(outer: NativeDiagramNode, inner: NativeDiagramNode) -> bool:
        if outer.object_type != "Class" or outer.stereotype != "OperationalArchitecture":
            return False
        x, y, width, height = _ea_to_svg(inner)
        px, py, pw, ph = _ea_to_svg(outer)
        return px <= x and py <= y and x + width <= px + pw and y + height <= py + ph and (width < pw or height < ph)

    source_contains, target_contains = contains(src, tgt), contains(tgt, src)
    if source_contains == target_contains:
        return None
    child, outer = (tgt, src) if source_contains else (src, tgt)
    x, y, width, height = _ea_to_svg(child)
    px, py, pw, ph = _ea_to_svg(outer)
    if geo.edge_style in (1, 3):
        offset = geo.end_x if source_contains else geo.source_x
        if offset is None:
            return None
        anchor = min(max(x + width / 2 + offset, x), x + width)
        child_point = (anchor, y if geo.edge_style == 1 else y + height)
        parent_point = (anchor, py if geo.edge_style == 1 else py + ph)
    else:
        offset = geo.end_y if source_contains else geo.source_y
        if offset is None:
            return None
        anchor = min(max(y + height / 2 - offset, y), y + height)
        child_point = (x + width if geo.edge_style == 2 else x, anchor)
        parent_point = (px + pw if geo.edge_style == 2 else px, anchor)
    return [parent_point, child_point] if source_contains else [child_point, parent_point]


def _ea_information_flow_lines(conn: NativeDiagramConnector, show_element_stereotypes: bool) -> List[str]:
    """Resolve full conveyed names without modifying EA's cached label text."""
    items = conn.conveyed_items
    slot = conn.geometry.labels.get("LMT")
    # Allow integer rounding for a single item; multi-item lists retain their
    # saved width so adjacent conveyed labels do not gain wider lines.
    width = slot.cx + (2 if len(items) == 1 else 0) if slot and slot.cx > 0 else 100
    if items and all(item.name is not None for item in items):
        names = []
        for item in items:
            stereotypes = item.stereotypes or ([item.stereotype] if item.stereotype else [])
            prefix = f"«{','.join(stereotypes)}» " if stereotypes and show_element_stereotypes else ""
            names.append(prefix + item.name)
        conveyed = ", ".join(names)
        paragraphs = [conn.name, f"[{conveyed}]"] if conn.name else [conveyed]
    else:
        # Broken references and old snapshots retain their authored cache.
        paragraphs = [conn.top_mid_label or conn.name] if conn.top_mid_label or conn.name else []
    return [line for paragraph in paragraphs for line in _wrap_ea_text(paragraph, width, 10)]


def _is_owned_property_part(node: NativeDiagramNode) -> bool:
    """EA renders class-diagram Part boxes stereotyped ``…Part`` with a
    display context as owned-property mini-boxes (bare name + owner footer)."""
    return (
        node.object_type == "Part"
        and bool(node.display_context)
        and node.stereotype is not None
        and node.stereotype != "ResourceRole"
        and node.stereotype.endswith("Part")
    )


def _ea_detail_name_lines(node: NativeDiagramNode, font_size: float = 10) -> List[str]:
    """Wrap an EA class name within its stored box using Carlito text widths."""
    if node.object_type == "Part" and node.stereotype == "OperationalRole":
        display_name = node.name + (f": {node.classifier_name}" if node.classifier_name else "")
        if node.multiplicity:
            display_name += f"[{node.multiplicity}]"
    elif node.object_type == "Object" and node.classifier_name:
        # EA instance cards ink "instance: Classifier"; a NULL Name leaves the
        # instance half empty (":Classifier") but the classifier still shows.
        display_name = f"{node.name}: {node.classifier_name}" if node.name else f":{node.classifier_name}"
    elif _is_owned_property_part(node):
        # EA shows only the bare feature name; the owner moves below the box.
        display_name = node.name
    else:
        display_name = (
            f"{node.display_context}::{node.name}"
            if node.display_context and not node.foreign_package_path
            else node.name
        )
        if node.object_type == "Part" and node.classifier_name:
            display_name += f" / {node.classifier_name}"
    if node.style.font_size > 0:
        # A stored EA size (in 1/7.5 pt units) overrides the base header size.
        font_size = round(node.style.font_size / 7.5)
    width = node.rect_right - node.rect_left
    # EA wraps against the actual Carlito bold text width the header renders at.
    max_width = max(10.0, width - 10)
    lines = []
    for paragraph in display_name.splitlines() or [display_name]:
        leading = paragraph[: len(paragraph) - len(paragraph.lstrip(" "))]
        wrapped = _wrap_measured_text(
            paragraph.strip(),
            max_width - _measured_text_width(leading, font_size, bold=True),
            font_size,
            bold=True,
        )
        if wrapped:
            wrapped[0] = leading + wrapped[0]
            lines.extend(wrapped)
    return lines or [display_name]


def _ea_genlink_annotation(node: NativeDiagramNode) -> Optional[str]:
    """Typedef/base annotation from ``t_object.GenLinks`` on a class-card node."""
    value = node.genlink_parent
    if value and node.object_type in ("Class", "Enumeration", "Part"):
        return value
    return None


def _ea_genlink_compound(annotation: Optional[str]) -> bool:
    """EA renders GenLinks values containing ``<`` or ``@`` as a header text line."""
    return bool(annotation) and ("<" in annotation or "@" in annotation)


def _ea_detail_header_height(node: NativeDiagramNode, font_size: float = 10) -> int:
    height = 53 if node.parent_name else 37
    annotation = _ea_genlink_annotation(node)
    if _ea_genlink_compound(annotation) or (annotation and node.parent_name):
        height += 13
    return height + 13 * (len(_ea_detail_name_lines(node, font_size)) - 1)


def _ea_visible_attributes(node: NativeDiagramNode) -> List[NativeDiagramAttribute]:
    """EA groups ordinary attributes before stereotyped attributes."""
    visibility_key = {"Public": "AttPub", "Private": "AttPri", "Protected": "AttPro", "Package": "AttPkg"}
    attributes = [
        attr
        for attr in node.attributes
        if node.style.extra.get(visibility_key.get(attr.visibility or "Public", "AttPub")) != "0"
    ]
    # Object slots come from t_object.RunState and keep their stored order;
    # EA never sorts them with the class-attribute key.
    slots = sorted((attr for attr in attributes if attr.slot_op is not None), key=lambda attr: attr.position)
    if node.object_type == "Enumeration":
        # EA lists enumeration literals in t_attribute.Pos order, not with
        # the class-field sort key.
        fields = sorted(
            (attr for attr in attributes if attr.slot_op is None),
            key=lambda attr: (attr.inheritance_depth, attr.inherited_from or "", attr.position),
        )
    else:
        fields = sorted(
            (attr for attr in attributes if attr.slot_op is None),
            key=lambda attr: (
                bool(attr.stereotype),
                attr.stereotype or "",
                attr.inheritance_depth,
                attr.name.casefold(),
                attr.name,
            ),
        )
    return slots + fields


def _ea_union_members(node: NativeDiagramNode) -> List[str]:
    """Member names from ``t_object.Note`` for EA's ``union`` class cards.

    The build recipe stores ``Union members: A | B | C`` in the Note of a
    class stereotyped ``union``; EA draws each member as a plain body line
    (no visibility glyph).  ``idlUnion`` cards use a different notation and
    are deliberately not affected.
    """
    if (node.stereotype or "").strip().lower() != "union":
        return []
    note = node.note_text or ""
    if not note.startswith("Union members:"):
        return []
    return [member.strip() for member in note[len("Union members:") :].split(" | ") if member.strip()]


def _ea_attribute_layout(
    node: NativeDiagramNode,
    attributes: List[NativeDiagramAttribute],
    font_size: float,
    slot_rows: bool,
    pitch: float,
    heading_gap: float,
    owner_gap: float,
) -> List[Tuple[NativeDiagramAttribute, float]]:
    """Lay out *attributes* as class-card rows with the given spacing."""
    # EA lays object-slot rows out more compactly than class fields:
    # first baseline 12 px under the header divider, 11 px pitch.
    baseline = _ea_detail_header_height(node, font_size) + (12 if slot_rows else 14)
    pitch = 11 if slot_rows else pitch
    previous_stereotype = None
    previous_owner = None
    rows = []
    for attribute in attributes:
        if attribute.stereotype and attribute.stereotype != previous_stereotype:
            # The stereotype heading sits between the preceding row and the
            # row it introduces.
            baseline += heading_gap
        if attribute.inherited_from and attribute.inherited_from != previous_owner:
            baseline += owner_gap
        rows.append((attribute, baseline))
        baseline += pitch
        previous_stereotype = attribute.stereotype
        previous_owner = attribute.inherited_from
    # Union member lines ride the same row machinery as class fields so the
    # height pre-pass and the break-on-height clip treat them identically;
    # the renderer draws them without a visibility glyph.
    for member in _ea_union_members(node):
        rows.append((NativeDiagramAttribute(name=member, type=""), baseline))
        baseline += pitch
    return rows


# Original class-field spacing (the layout EA-sized AttInh=1 boxes use) and
# the compact grouped spacing that tight SIA boxes (e.g. stanag4817 661) were
# stored to fit; (pitch, heading gap, owner gap) with the matching
# (owner-stripe, heading-stripe) text offsets.
_EA_ORIGINAL_SPACING = ((13, 17, 16), (13.0, 16.0))
_EA_COMPACT_SPACING = ((12, 11, 11), (11.0, 11.0))
# EA re-sizes an undersized class box to its content when exporting, so a
# stored rect slightly short of the full block still displayed it (621/9618:
# 154 -> 168, 715/10417: 312 -> 325); 14 px covers the observed resize plus
# the 8 px the height pre-pass keeps below the last baseline.  A box sized to
# own rows alone misses this bar by a wide margin (own-only fixture: 50 px).
_EA_EXPORT_RESIZE = 14


def _ea_attribute_block(
    node: NativeDiagramNode, font_size: float = 10
) -> Tuple[List[Tuple[NativeDiagramAttribute, float]], Tuple[float, float]]:
    """Return class-card rows and their (owner-stripe, heading-stripe) offsets.

    Prefer the original spacing (pitch 13 / gaps 17 / 16): a card that
    displayed its inherited block was sized for that layout, and EA resized an
    undersized box at export, so the block is kept when it fits the stored
    height plus the export-resize slack (the height pre-pass then grows the
    box exactly as step5b rendered it).  A stored box that only fits the
    compact grouped layout (pitch 12, gaps 11, no slack) — the tight SIA cards
    of stanag4817 661 — gets the compact spacing; a box sized to own rows
    alone fits neither spacing and never displayed the block, so it is dropped.
    """
    attributes = _ea_visible_attributes(node)
    # EA lays object-slot rows out more compactly than class fields:
    # first baseline 12 px under the header divider, 11 px pitch.
    slot_rows = bool(attributes) and all(attr.slot_op is not None for attr in attributes)
    if slot_rows or not any(attr.inherited_from for attr in attributes):
        (pitch, heading, owner), stripes = _EA_ORIGINAL_SPACING
        return _ea_attribute_layout(node, attributes, font_size, slot_rows, pitch, heading, owner), stripes
    stored_height = float(node.rect_top - node.rect_bottom)
    (pitch, heading, owner), stripes = _EA_ORIGINAL_SPACING
    rows = _ea_attribute_layout(node, attributes, font_size, False, pitch, heading, owner)
    if rows[-1][1] + 8 <= stored_height + _EA_EXPORT_RESIZE:
        return rows, stripes
    (pitch, heading, owner), stripes = _EA_COMPACT_SPACING
    rows = _ea_attribute_layout(node, attributes, font_size, False, pitch, heading, owner)
    if rows[-1][1] <= stored_height - 5:
        return rows, stripes
    # The inherited block fits at no spacing: EA hid it, leaving the plain
    # own-row layout (pitch 13, heading 17) it sized the box to.
    own_attributes = [attr for attr in attributes if not attr.inherited_from]
    (pitch, heading, owner), stripes = _EA_ORIGINAL_SPACING
    return _ea_attribute_layout(node, own_attributes, font_size, False, pitch, heading, owner), stripes


def _ea_attribute_rows(node: NativeDiagramNode, font_size: float = 10) -> List[Tuple[NativeDiagramAttribute, float]]:
    """Return each attribute and its baseline relative to the node top."""
    return _ea_attribute_block(node, font_size)[0]


def _ea_tag_lines(node: NativeDiagramNode, max_width: float, font_size: float) -> List[str]:
    """Wrapped ``key = value`` lines for EA's tag compartment, one logical line per tag."""
    lines: List[str] = []
    for key, value in node.tags:
        logical = f"{key} = {value}"
        lines.extend(_wrap_measured_text(logical, max_width, font_size) or [logical])
    return lines


def _feature_anchor(
    node: NativeDiagramNode,
    guid: Optional[str],
    side: Optional[str],
    toward: Tuple[float, float],
) -> Optional[Tuple[float, float]]:
    """Place an LFSP/LFEP endpoint beside its attached EA attribute row."""
    if not guid or side not in ("L", "R"):
        return None
    for attribute, baseline in _ea_attribute_rows(node):
        if attribute.ea_guid == guid:
            x, y, width, height = _ea_to_svg(node)
            row_y = y + min(height - 8, baseline - 4)
            # L/R identifies EA's feature label side. The connector itself
            # leaves the class border facing the other element.
            facing_right = toward[0] > x + width / 2
            return (x + width if facing_right else x, row_y)
    return None


def _polyline_midpoint(points: List[Tuple[float, float]]) -> Tuple[float, float]:
    """Return the point halfway along a routed connector's visible length."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    remaining = sum(lengths) / 2
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if remaining <= length and length:
            fraction = remaining / length
            return (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)
        remaining -= length
    return points[0]


def _coincident_connector_offsets(diagram: NativeDiagram) -> Dict[int, float]:
    """Lateral separation for coincident named Association connectors.

    Connectors with no saved waypoints that share an unordered endpoint pair
    and edge style all draw the identical polyline, so they fuse into one
    stroke on canvas.  Only ``Association`` connectors participate, and a
    group separates only when every member carries a non-empty stripped
    ``name`` and the names are pairwise distinct: EA deliberately renders
    unnamed coincident links as one fused stroke, and a named model shows
    each parallel link with its own label, so only fully-named distinct
    groups are meant to be pulled apart.  A separating group of ``n``
    members gets each member (in document order) a perpendicular offset of
    ``8 * (i - (n - 1) / 2)`` px from the shared chord, keyed by connector
    id.  Lone connectors and waypoint-routed links (whose stored bends
    already separate them) get no entry, so single-link diagrams render
    unchanged.
    """
    groups: Dict[Tuple[int, int, int], List[NativeDiagramConnector]] = {}
    for conn in diagram.connectors:
        if conn.hidden or conn.geometry.waypoints:
            continue
        if conn.connector_type != "Association":
            continue
        key = (
            min(conn.source_object_id, conn.target_object_id),
            max(conn.source_object_id, conn.target_object_id),
            conn.geometry.edge_style,
        )
        groups.setdefault(key, []).append(conn)
    offsets: Dict[int, float] = {}
    for members in groups.values():
        count = len(members)
        if count < 2:
            continue
        names = [(member.name or "").strip() for member in members]
        if not all(names) or len(set(names)) != count:
            continue
        for ordinal, member in enumerate(members):
            # Orient offsets along the first member's chord. Comparing
            # endpoint identities within the group also survives numeric-ID
            # remapping during import; ordering those IDs would not.
            direction = 1 if member.source_object_id == members[0].source_object_id else -1
            offsets[member.connector_id] = direction * 8.0 * (ordinal - (count - 1) / 2)
    return offsets


# ---------------------------------------------------------------------------
# Sequence diagram helpers
# ---------------------------------------------------------------------------


def _sequence_lifeline_bottom(diagram: NativeDiagram) -> Optional[float]:
    """SVG-space y the lifelines of a Sequence diagram should reach.

    EA draws a dashed tail past a lifeline's stored bottom on every sequence
    diagram, regardless of where the lowest content sits.  The tail reaches
    content bottom + LIFELINE_TAIL but is clamped to 27 px below the
    lifelines' own stored bottom (EA's page bottom margin) so it never grows
    the canvas.
    """
    if diagram.diagram_type != "Sequence" or not diagram.nodes:
        return None
    lifelines = [n for n in diagram.nodes if n.object_type in ("Part", "Class")]
    if not lifelines:
        # eaedit-built models draw their lifelines as Lifeline elements
        # (t_object.Object_Type 'Sequence'); EA-saved diagrams use Parts.
        lifelines = [n for n in diagram.nodes if n.object_type == "Sequence"]
    if not lifelines:
        return None
    lifeline_bottom = max(-n.rect_bottom for n in lifelines)
    content_bottom = max(
        (-n.rect_bottom for n in diagram.nodes if n.object_type not in ("Part", "Class")),
        default=lifeline_bottom,
    )
    for msg in diagram.sequence_messages:
        content_bottom = max(content_bottom, -msg.start_y, -msg.end_y)
    return min(max(content_bottom, lifeline_bottom) + LIFELINE_TAIL, lifeline_bottom + 27)


def _sequence_lifelines(diagram: NativeDiagram) -> List[NativeDiagramNode]:
    """Select named EA-saved or eaedit-built lifelines."""
    lifelines = [
        n
        for n in diagram.nodes
        if n.object_type in ("Part", "Class") and n.name  # exclude unnamed stubs
    ]
    if not lifelines:
        # eaedit-built models draw their lifelines as Lifeline elements
        # (t_object.Object_Type 'Sequence'); EA-saved diagrams use Parts.
        lifelines = [n for n in diagram.nodes if n.object_type == "Sequence" and n.name]
    return lifelines


def _lay_out_sequence_diagram(
    diagram: NativeDiagram, lifelines: List[NativeDiagramNode]
) -> Tuple[List[NativeDiagramNode], List[NativeSequenceMessage]]:
    """Deterministic EA-style layout for a sequence diagram stored without geometry.

    eaedit-built "eaidl" models place Lifeline elements (``Object_Type``
    ``Sequence``) and record messages only as sequence order plus a PDATA5/SY
    offset: ``PtStartX/Y``/``PtEndX/Y`` stay zero, so the stored-geometry path
    emits degenerate arrows.  Lifelines keep their stored rects; a lifeline
    without one is spaced evenly across the placed span.  Messages without any
    stored endpoints run from lifeline centre to lifeline centre below the
    head boxes, ordered by SeqNo, honouring the stored SY offsets when they
    step down in order and falling back to a fixed 38 px ladder otherwise.
    Diagrams that already carry usable geometry are returned unchanged.
    """
    unplaced = [n for n in lifelines if not (n.rect_right > n.rect_left and n.rect_top > n.rect_bottom)]
    placed = [n for n in lifelines if n not in unplaced]
    laid_lifelines = list(lifelines)
    if unplaced and placed:
        left = min(n.rect_left for n in placed)
        right = max(n.rect_right for n in placed)
        top = max(n.rect_top for n in placed)
        bottom = min(n.rect_bottom for n in placed)
        for index, node in enumerate(unplaced, 1):
            cx = left + (right - left) * index / (len(unplaced) + 1)
            laid_lifelines[laid_lifelines.index(node)] = node.model_copy(
                update={
                    "rect_left": int(round(cx - LIFELINE_HEAD_W / 2)),
                    "rect_right": int(round(cx + LIFELINE_HEAD_W / 2)),
                    "rect_top": top,
                    "rect_bottom": bottom,
                }
            )
    elif unplaced:
        # With no saved span, give every lifeline a head and a tail long
        # enough for the message ladder. Keep the source model unchanged.
        height = max(
            300,
            LIFELINE_HEAD_H
            + LIFELINE_MSG_FIRST_GAP
            + LIFELINE_MSG_STEP * max(0, len(diagram.sequence_messages) - 1)
            + LIFELINE_TAIL,
        )
        laid_lifelines = [
            node.model_copy(
                update={
                    "rect_left": 40 + index * (LIFELINE_HEAD_W + 120),
                    "rect_right": 40 + index * (LIFELINE_HEAD_W + 120) + LIFELINE_HEAD_W,
                    "rect_top": -40,
                    "rect_bottom": -40 - height,
                }
            )
            for index, node in enumerate(lifelines)
        ]

    unplaced_messages = [m for m in diagram.sequence_messages if not (m.start_x or m.start_y or m.end_x or m.end_y)]
    if not unplaced and not unplaced_messages:
        return lifelines, diagram.sequence_messages
    if not laid_lifelines or not unplaced_messages:
        return laid_lifelines, diagram.sequence_messages

    centers = {n.object_id: n.rect_left + (n.rect_right - n.rect_left) / 2 for n in laid_lifelines}
    head_bottom = max(n.rect_top for n in laid_lifelines) - LIFELINE_HEAD_H
    heights = [m.activation_bar_height for m in unplaced_messages]
    follow_stored = all(h > 0 for h in heights) and all(b > a for a, b in zip(heights, heights[1:]))
    relaid: Dict[int, NativeSequenceMessage] = {}
    for index, msg in enumerate(unplaced_messages):
        x1 = centers.get(msg.source_object_id)
        x2 = centers.get(msg.target_object_id)
        if x1 is None or x2 is None:
            continue
        step = heights[index] - heights[0] if follow_stored else LIFELINE_MSG_STEP * index
        y = head_bottom - LIFELINE_MSG_FIRST_GAP - step
        relaid[msg.connector_id] = msg.model_copy(
            update={
                "start_x": int(round(x1)),
                "start_y": int(y),
                "end_x": int(round(x2)),
                "end_y": int(y),
            }
        )
    messages = [relaid.get(m.connector_id, m) for m in diagram.sequence_messages]
    return laid_lifelines, messages


def _render_lifeline(
    parent: ET.Element,
    node: NativeDiagramNode,
    style,
    parent_node: Optional[NativeDiagramNode] = None,
    show_stereotype: bool = True,
    line_bottom: Optional[float] = None,
) -> None:
    """Render a sequence-diagram lifeline (head box + dashed vertical line)."""
    x, y, w, h = _ea_to_svg(node)
    cx = x + w / 2

    head_h = min(LIFELINE_HEAD_H, h)
    line_bot = y + h
    if parent_node is not None:
        _, parent_y, _, _ = _ea_to_svg(parent_node)
        y = parent_y + LIFELINE_HEAD_H
        head_h = min(25, line_bot - y)
    bg = (
        _node_background(node, style) if style.ea_detail_nodes else _node_backfill(node, style, style.node_header_color)
    )
    border = _node_border(
        node, style, "#9a8484" if style.ea_detail_nodes and style.respect_ea_colors else style.node_border_color
    )

    href = _node_link_href(node, style)
    container = parent
    if href and node.name:
        a = ET.SubElement(parent, "a")
        a.set("href", href)
        a.set("xlink:href", href)
        container = a

    g = ET.SubElement(container, "g", **{"class": "lifeline", "data-object-id": str(node.object_id)})

    # Head box
    if style.ea_detail_nodes and style.respect_ea_colors:
        ET.SubElement(
            g,
            "rect",
            x=str(x + 3),
            y=str(y + 3),
            width=str(w),
            height=str(head_h),
            fill="#d4d4d4",
            stroke="none",
        )
    ET.SubElement(
        g,
        "rect",
        x=str(x),
        y=str(y),
        width=str(w),
        height=str(head_h),
        fill=_theme_fill_paint(bg, style),
        stroke=border,
        **{"stroke-width": "1"},
    )

    # EA sequence heads display the role and classifier as one label; EA inks it black.
    name_y = y + head_h - PADDING_Y
    if style.ea_detail_nodes:
        text_color = _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_header_text_color)
        label_y = y + 13
        if node.stereotype and show_stereotype:
            ET.SubElement(
                g,
                "text",
                x=str(cx),
                y=str(label_y),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "9",
                    "fill": text_color,
                },
            ).text = f"\u00ab{node.stereotype}\u00bb"
            label_y += 15
        label = node.name + (f": {node.classifier_name}" if node.classifier_name else "")
        lines = _wrap_ea_text(label, w - 12, 10)
        # EA truncates a long classifier label rather than letting it overlap
        # the foreign-package context immediately below the fixed head box.
        max_lines = max(1, int((head_h - (label_y - y) + 4) // 13) + 1)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            last = lines[-1]
            while last and _ea_text_width(last + "...", 10) > w - 12:
                last = last[:-1]
            lines[-1] = last.rstrip() + "..."
        for index, line in enumerate(lines):
            # EA positions a run from its estimated width.  Centring with SVG
            # text-anchor shifts it when the viewer has different font metrics.
            ET.SubElement(
                g,
                "text",
                x=str(round(cx - _ea_text_width(line, 10) / 2)),
                y=str(label_y + index * 13),
                **{
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": text_color,
                },
            ).text = line
        if node.display_context:
            ET.SubElement(
                g,
                "text",
                x=str(cx),
                y=str(y + head_h + 15),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "9",
                    "font-style": "italic",
                    "fill": text_color,
                },
            ).text = f"(from {node.display_context})"
    else:
        if node.stereotype and show_stereotype:
            ET.SubElement(
                g,
                "text",
                x=str(cx),
                y=str(y + 14),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "9",
                    "font-style": "italic",
                    "fill": _node_font(node, style, style.node_header_text_color),
                },
            ).text = f"\u00ab{node.stereotype}\u00bb"
            name_y = y + head_h - 3

        ET.SubElement(
            g,
            "text",
            x=str(cx),
            y=str(name_y),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": str(style.font_size),
                "font-weight": "bold",
                "fill": _node_font(node, style, style.node_header_text_color),
            },
        ).text = node.name

    # Dashed lifeline extending downward.  EA export rasters (810/812/599) show
    # a 12 px raster dash period (8 px dash / 4 px gap) at the harness raster
    # scale of ~1.373x, so the SVG-unit pattern is 6,3; the colour is the
    # measured dash-core grey rgb(154,132,132) (= #9a8484), decoupled from the
    # head-box border; generic rendering keeps border stroke and 6,4.
    if style.ea_detail_nodes:
        line_stroke, line_dash = "rgb(154,132,132)", "6,3"
    else:
        line_stroke, line_dash = border, "6,4"
    line_top = y + head_h
    if line_bottom is not None:
        line_bot = max(line_bot, line_bottom)
    ET.SubElement(
        g,
        "line",
        x1=str(cx),
        y1=str(line_top),
        x2=str(cx),
        y2=str(line_bot),
        stroke=line_stroke,
        **{"stroke-width": "1", "stroke-dasharray": line_dash},
    )


def _render_interaction_fragment(parent: ET.Element, node: NativeDiagramNode, style) -> None:
    """Render a UML CombinedFragment (alt/opt/loop) box with keyword tab."""
    x, y, w, h = _ea_to_svg(node)
    border = _node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color)
    frame_fill = _node_backfill(node, style, "none")

    g = ET.SubElement(parent, "g", **{"class": "fragment", "data-object-id": str(node.object_id)})

    # EA puts a subtle lower-right frame shadow behind the one-pixel border.
    if style.respect_ea_colors:
        ET.SubElement(
            g,
            "path",
            d=f"M {x + 3},{y + h + 1} L {x + w + 1},{y + h + 1} L {x + w + 1},{y + 3}",
            fill="none",
            stroke="#a3a3a3",
            **{"stroke-width": "2"},
        )
    ET.SubElement(
        g,
        "rect",
        x=str(x),
        y=str(y),
        width=str(w),
        height=str(h),
        fill=frame_fill,
        stroke=border,
        **{"stroke-width": "1"},
    )

    keyword = {
        0: "alt",
        1: "opt",
        2: "break",
        3: "par",
        4: "loop",
        5: "critical",
        6: "consider",
        7: "ignore",
        8: "strict",
    }.get(node.ntype, node.stereotype or "alt")
    label = f"{keyword} {node.name}".strip()
    tw = min(w * 0.4, _ea_text_width(label, 10) + 22)
    tab_pts = f"{x},{y} {x},{y + 20} {x + tw - 13},{y + 20} {x + tw},{y + 6} {x + tw},{y}"
    ET.SubElement(
        g,
        "polygon",
        points=tab_pts,
        fill=_node_backfill(node, style, "#f1faed" if style.respect_ea_colors else style.node_header_color),
        stroke=border,
        **{"stroke-width": "1"},
    )
    ET.SubElement(
        g,
        "text",
        x=str(x + 5),
        y=str(y + 13),
        **{
            "font-family": style.font_family,
            "font-size": "10",
            "font-weight": "bold",
            "fill": _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_header_text_color),
        },
    ).text = label
    partition_top = 0
    for index, (guard, size) in enumerate(node.interaction_operands):
        if index:
            ET.SubElement(
                g,
                "line",
                x1=str(x),
                x2=str(x + w),
                y1=str(y + partition_top),
                y2=str(y + partition_top),
                stroke=border,
                **{"stroke-dasharray": "3,3"},
            )
        if guard and guard != "<anonymous>":
            ET.SubElement(
                g,
                "text",
                x=str(x + 5),
                y=str(y + (33 if index == 0 else partition_top + 15)),
                **{
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": _node_font(
                        node, style, "#000000" if style.respect_ea_colors else style.node_header_text_color
                    ),
                },
            ).text = f"[{guard}]"
        partition_top += size


def _add_seq_cross_marker(parent: ET.Element, cx: float, cy: float, stroke: str) -> None:
    """Draw an EA destroy/lost 'X' (arms ~6px) centred at (cx, cy)."""
    arm = 6 / 2**0.5
    for dx, dy in ((-arm, -arm), (-arm, arm)):
        ET.SubElement(
            parent,
            "line",
            x1=str(cx + dx),
            y1=str(cy + dy),
            x2=str(cx - dx),
            y2=str(cy - dy),
            stroke=stroke,
            **{"stroke-width": "1", "data-seq-destroy": "1"},
        )


def _render_sequence_message(
    parent: ET.Element,
    msg: NativeSequenceMessage,
    activation_spans: Dict[int, List[Tuple[float, float]]],
    style,
    show_stereotype: bool = True,
    bounds: Optional[tuple] = None,
) -> None:
    """Render one sequence message as a horizontal (or self-referencing) arrow."""
    x1 = float(msg.start_x)
    y1 = float(-msg.start_y)  # EA Y is negative
    x2 = float(msg.end_x)
    y2 = float(-msg.end_y)

    call_type = (msg.call_type or "").strip().lower()
    is_return = msg.is_return or call_type == "reply"
    is_self = msg.source_object_id == msg.target_object_id

    g = ET.SubElement(parent, "g", **{"class": "seq-message", "data-seq": str(msg.seq_no)})

    stroke = "#69738c" if style.ea_detail_nodes and style.respect_ea_colors else style.connector_color
    stroke_w = "1"
    arrow = "url(#arrow-open)"
    if style.ea_detail_nodes and style.respect_ea_colors:
        if is_return:
            arrow = "url(#arrow-sequence-return)"
        elif call_type == "asynchronous":
            arrow = "url(#arrow-open)"
        else:
            arrow = "url(#arrow-sequence)"
    # t_connector.LineColor on the message itself wins over the palette; the
    # arrowhead follows through a recoloured clone of the chosen base marker
    # (materialised by _append_used_color_defs).  Labels keep the palette.
    saved = _colorref_to_css(msg.color) if style.respect_ea_colors else None
    if saved:
        stroke = saved
        arrow = f"url(#{arrow[len('url(#') : -1]}-{saved[1:].lower()})"

    if is_self:
        # Self-referencing loop: small rectangle on the right side
        loop_w = 40
        loop_bottom = y2 if y2 > y1 else y1 + 15
        d = f"M {x1},{y1} L {x1 + loop_w},{y1} L {x1 + loop_w},{loop_bottom} L {x2},{loop_bottom}"
        path_attrs = {"stroke-width": stroke_w, "marker-end": arrow}
        if is_return:
            path_attrs["stroke-dasharray"] = "6,3"
        ET.SubElement(g, "path", d=d, fill="none", stroke=stroke, **path_attrs)
    else:
        path_attrs: Dict[str, str] = {
            "d": f"M {x1},{y1} L {x2},{y2}",
            "fill": "none",
            "stroke": stroke,
            "stroke-width": stroke_w,
            "marker-end": arrow,
        }
        if is_return:
            path_attrs["stroke-dasharray"] = "6,3"
        ET.SubElement(g, "path", **path_attrs)

    # End/destroy and found/lost markers follow the stored message kind
    # (t_connector.PDATA3), never a style flag.  EA keeps the arrow path.
    message_kind = (msg.message_kind or "").strip().lower()
    if message_kind == "destroy":
        _add_seq_cross_marker(g, x2, loop_bottom if is_self else y2, stroke)
    elif message_kind == "lost":
        _add_seq_cross_marker(g, x1, y1, stroke)
    elif message_kind == "create":
        ET.SubElement(
            g,
            "circle",
            cx=str(x1),
            cy=str(y1),
            r="4",
            fill="none",
            stroke=stroke,
            **{"stroke-width": "1", "data-seq-create": "1"},
        )

    # Activation box at the destination end (arrowhead tip).
    # The actual rectangles are rendered by _render_activation_bars; nothing here.

    # Build label: Name(params) / Name(params): retval.  A Top_Start_Label
    # override (msg.connector_label) stands in for an empty Name verbatim,
    # except on self-messages: EA draws note-link self arrows unlabelled.
    label = msg.name or ""
    is_label_override = False
    if not label and msg.connector_label and not is_self:
        label = msg.connector_label
        is_label_override = True
    if not is_label_override and label and (msg.param_values or style.ea_detail_nodes):
        label += f"({msg.param_values or ''})"
    if is_self and msg.stereotype and style.ea_detail_nodes and show_stereotype:
        label = f"\u00ab{msg.stereotype}\u00bb {label}"
    ret_label = ""
    if msg.return_value:
        ret_label = msg.return_value

    mid_x = (x1 + x2) / 2
    label_y = y1 - (4 if style.ea_detail_nodes else 5)

    if msg.stereotype and not style.ea_detail_nodes and show_stereotype:
        ET.SubElement(
            g,
            "text",
            x=str(mid_x),
            y=str(label_y - 11),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "9",
                "font-style": "italic",
                "fill": style.connector_color,
            },
        ).text = f"\u00ab{msg.stereotype}\u00bb"
        label_y -= 2

    if label:
        anchor_start = (is_self and style.ea_detail_nodes) or (is_label_override and not is_self)
        label_x = x1 + 4 if anchor_start else mid_x
        if bounds:
            min_x, max_x = bounds
            label_width = _ea_text_width(label, style.font_size)
            # EA renders over-wide interlifeline labels as a single unclamped
            # line crossing lifelines to the page edge (runs/review-A2
            # batch-B task 4), so exempt them; self and moderate labels clamp.
            if is_self or label_width <= 2.0 * abs(x2 - x1):
                if anchor_start:
                    label_x = min(label_x, max_x - label_width)
                else:
                    label_x = max(min(label_x, max_x - label_width / 2), min_x + label_width / 2)
        ET.SubElement(
            g,
            "text",
            x=str(label_x),
            y=str(label_y),
            **{
                "text-anchor": "start" if anchor_start else "middle",
                "font-family": style.font_family,
                "font-size": str(style.font_size),
                "fill": "#000000" if style.ea_detail_nodes and style.respect_ea_colors else style.node_border_color,
            },
        ).text = label

    if ret_label:
        ET.SubElement(
            g,
            "text",
            x=str(mid_x),
            y=str(label_y + 11),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": str(style.font_size),
                "fill": style.node_border_color,
            },
        ).text = ret_label

    if msg.stereotype and style.ea_detail_nodes and not is_self and show_stereotype:
        ET.SubElement(
            g,
            "text",
            x=str(x1 + 4 if is_self else mid_x),
            y=str(y1 + 13),
            **{
                "text-anchor": "start" if is_self else "middle",
                "font-family": style.font_family,
                "font-size": "9",
                "fill": "#000000" if style.respect_ea_colors else style.connector_color,
            },
        ).text = f"\u00ab{msg.stereotype}\u00bb"


def _compute_activation_spans(
    messages: List[NativeSequenceMessage],
    node_map: Dict[int, NativeDiagramNode],
) -> Dict[int, List[Tuple[float, float]]]:
    """
    Compute activation bar (execution-specification) spans per lifeline.

    Primary source: EA's stored activation-box geometry.  When a connector's
    PDATA5 carries ``SY`` (``msg.activation_bar_height > 0``), the activation
    bar belongs to the DESTINATION lifeline and starts at the message's own Y,
    extending down by the stored height.

    Fallback: for messages with no stored height, the DESTINATION lifeline
    becomes "active" at that message's Y and stays active until the next
    message that departs FROM that same lifeline.  The span is
    ``(top_svg_y, bottom_svg_y)``.

    Returns a dict mapping ``object_id -> list of (top, bottom)`` spans in
    SVG coordinate space, with overlapping/touching spans merged per lifeline.
    """
    spans: Dict[int, List[Tuple[float, float]]] = {}

    # Primary: stored PDATA5/SY heights on the destination lifeline.
    heuristic_messages: List[NativeSequenceMessage] = []
    for msg in messages:
        if msg.activation_bar_height > 0:
            top = float(-msg.start_y)  # EA y is negative → SVG y is positive
            spans.setdefault(msg.target_object_id, []).append((top, top + float(msg.activation_bar_height)))
        else:
            heuristic_messages.append(msg)

    # Fallback heuristic for lifelines/messages without a stored height.
    events: List[Tuple[float, int, str]] = []  # (svg_y, object_id, 'arrive'|'depart')
    for msg in heuristic_messages:
        y_svg = float(-msg.start_y)
        events.append((y_svg, msg.source_object_id, "depart"))
        events.append((y_svg, msg.target_object_id, "arrive"))
    events.sort(key=lambda e: e[0])

    # Find contiguous arrive→depart pairs per lifeline
    pending: Dict[int, float] = {}  # object_id → svg_y where activation started

    for y_svg, obj_id, role in events:
        if role == "arrive":
            if obj_id not in pending:
                pending[obj_id] = y_svg
        elif role == "depart":
            if obj_id in pending:
                top = pending.pop(obj_id)
                spans.setdefault(obj_id, []).append((top, y_svg))

    # Close any unclosed activations (last message had no return)
    for obj_id, top in pending.items():
        bottom = top + 20
        spans.setdefault(obj_id, []).append((top, bottom))

    # Merge overlapping/touching spans on the same lifeline.
    merged: Dict[int, List[Tuple[float, float]]] = {}
    for obj_id, obj_spans in spans.items():
        obj_spans.sort()
        merged_spans: List[Tuple[float, float]] = [obj_spans[0]]
        for top, bottom in obj_spans[1:]:
            if top <= merged_spans[-1][1]:
                merged_spans[-1] = (merged_spans[-1][0], max(merged_spans[-1][1], bottom))
            else:
                merged_spans.append((top, bottom))
        merged[obj_id] = merged_spans

    return merged


def _render_activation_bars(
    parent: ET.Element,
    spans: Dict[int, List[Tuple[float, float]]],
    node_map: Dict[int, NativeDiagramNode],
    style,
) -> None:
    """Draw activation (execution specification) rectangles for each lifeline."""
    hw = ACTIVATION_BAR_W / 2
    for obj_id, obj_spans in spans.items():
        node = node_map.get(obj_id)
        if node is None:
            continue
        _, _, w, _ = _ea_to_svg(node)
        cx_node = float(node.rect_left) + w / 2  # centre x of lifeline
        border = _node_border(
            node, style, "#9a8484" if style.ea_detail_nodes and style.respect_ea_colors else style.node_border_color
        )
        for top, bottom in obj_spans:
            h = max(bottom - top, 4)
            ET.SubElement(
                parent,
                "rect",
                x=str(cx_node - hw),
                y=str(top),
                width=str(ACTIVATION_BAR_W),
                height=str(h),
                fill=style.node_bg_color,
                stroke=border,
                **{"stroke-width": "1"},
            )


def _render_note_connector_refs(
    parent: ET.Element,
    notes: List[NativeDiagramNode],
    messages: List[NativeSequenceMessage],
    style,
) -> None:
    """
    Draw dashed lines from notes that reference a sequence message connector
    (``note_connector_ref``) to the midpoint of that message arrow.
    """
    msg_by_id = {m.connector_id: m for m in messages}

    for note in notes:
        if note.note_connector_ref is None:
            continue
        msg = msg_by_id.get(note.note_connector_ref)
        if msg is None:
            continue

        # Note centre
        nx = float(note.rect_left + note.rect_right) / 2
        ny = float(-note.rect_top + -(note.rect_bottom)) / 2  # avg of svg y values
        # actually: note svg coords
        nx = float(note.rect_left + note.rect_right) / 2
        ny = (-float(note.rect_top) + -float(note.rect_bottom)) / 2

        # Message midpoint
        mx = (float(msg.start_x) + float(msg.end_x)) / 2
        my = (-float(msg.start_y) + -float(msg.end_y)) / 2

        ET.SubElement(
            parent,
            "line",
            x1=str(nx),
            y1=str(ny),
            x2=str(mx),
            y2=str(my),
            stroke=style.connector_note_color,
            **{"stroke-width": "1", "stroke-dasharray": "5,3"},
        )


# Placeholder tag replaced with <foreignObject> after ET serialisation
_NOTE_PLACEHOLDER = "__NOTEFO_{oid}__"


def _build_defs(root: ET.Element, style, diagram: NativeDiagram) -> None:
    """Add shared ``<defs>`` (arrow markers) using colours from *style*."""
    defs = ET.SubElement(root, "defs")
    c = "#69738c" if style.ea_detail_nodes and style.respect_ea_colors else style.connector_color
    open_fill = "#faf1ec" if style.ea_detail_nodes and style.respect_ea_colors else style.canvas_bg_color

    # Open chevrons for directed associations and dependencies.
    for marker_id, orientation in (("arrow-open", "auto"), ("arrow-open-start", "auto-start-reverse")):
        marker_size = (16, 11) if style.ea_detail_nodes else (10, 7)
        tip_x = 15 if style.ea_detail_nodes else 9
        mid_y = marker_size[1] / 2
        m = ET.SubElement(
            defs,
            "marker",
            id=marker_id,
            markerWidth=str(marker_size[0]),
            markerHeight=str(marker_size[1]),
            refX=str(tip_x),
            refY=str(mid_y),
            orient=orientation,
        )
        ET.SubElement(
            m,
            "polyline",
            points=f"0,0 {tip_x},{mid_y} 0,{marker_size[1]}",
            fill="none",
            stroke=c,
            **{"stroke-width": "1" if style.ea_detail_nodes else "1.2"},
        )

    sequence_marker = ET.SubElement(
        defs, "marker", id="arrow-sequence", markerWidth="12", markerHeight="8", refX="12", refY="4", orient="auto"
    )
    # EA synchronous calls use a closed triangle; returns use the open marker.
    ET.SubElement(
        sequence_marker, "polygon", points="0,0 12,4 0,8", fill="#69738c", stroke="#69738c", **{"stroke-width": "1"}
    )
    return_marker = ET.SubElement(
        defs,
        "marker",
        id="arrow-sequence-return",
        markerWidth="12",
        markerHeight="8",
        refX="12",
        refY="4",
        orient="auto",
    )
    ET.SubElement(
        return_marker,
        "polyline",
        points="0,0 12,4 0,8",
        fill="none",
        stroke="#69738c",
        **{"stroke-width": "1"},
    )

    # EA's activity-flow head is 16 units long and 12 units wide. Keep its
    # tip at the path endpoint so flows into diamonds meet the actual vertex.
    flow_marker = ET.SubElement(
        defs, "marker", id="arrow-control", markerWidth="16", markerHeight="12", refX="16", refY="6", orient="auto"
    )
    flow_color = style.control_flow_color or c
    ET.SubElement(
        flow_marker, "polygon", points="0,0 16,6 0,12", fill=flow_color, stroke=flow_color, **{"stroke-width": "1"}
    )
    information_marker = ET.SubElement(
        defs,
        "marker",
        id="arrow-information",
        markerWidth="16",
        markerHeight="11",
        refX="15",
        refY="5.5",
        orient="auto",
    )
    ET.SubElement(
        information_marker,
        "polyline",
        points="0,0 15,5.5 0,11",
        fill="none",
        stroke=style.information_flow_color or c,
        **{"stroke-width": "1"},
    )
    state_marker_colors = [("arrow-state", "#69738c")]
    if style.ea_detail_nodes and any(
        conn.connector_type == "StateFlow"
        and (
            conn.style.color >= 0
            and _colorref_to_css(conn.style.color) == "#ff0000"
            or conn.style.color < 0
            and (conn.transition_event or "").startswith("TaskAdminActionEnum.")
            and conn.transition_event != "TaskAdminActionEnum.CANCEL"
        )
        for conn in diagram.connectors
    ):
        state_marker_colors.append(("arrow-state-action", "#ff0000"))
    if style.ea_detail_nodes and any(
        conn.connector_type == "StateFlow"
        and conn.transition_event == "TaskAdminActionEnum.CANCEL"
        and conn.style.color < 0
        for conn in diagram.connectors
    ):
        state_marker_colors.append(("arrow-state-cancel", "#ff4500"))
    for marker_id, color in state_marker_colors:
        marker = ET.SubElement(
            defs, "marker", id=marker_id, markerWidth="10", markerHeight="7", refX="9", refY="3.5", orient="auto"
        )
        ET.SubElement(marker, "polyline", points="0,0 9,3.5 0,7", fill="none", stroke=color, **{"stroke-width": "1"})

    # Hollow triangle (Generalization — points *to* the parent)
    triangle_length = 15 if style.ea_detail_nodes else 9
    triangle_height = 14 if style.ea_detail_nodes else 7
    m2 = ET.SubElement(
        defs,
        "marker",
        id="arrow-generalization",
        markerWidth=str(triangle_length + 1),
        markerHeight=str(triangle_height),
        refX=str(triangle_length),
        refY=str(triangle_height / 2),
        orient="auto",
    )
    ET.SubElement(
        m2,
        "polygon",
        points=f"0,0 {triangle_length},{triangle_height / 2} 0,{triangle_height}",
        fill=open_fill if style.ea_detail_nodes else style.node_bg_color,
        stroke=c,
        **{"stroke-width": "1"},
    )

    # The EA aggregate flags identify which end owns the diamond and whether
    # it is hollow (shared) or filled (composite).
    for marker_id, at_start, filled in (
        ("diamond-open-start", True, False),
        ("diamond-open-end", False, False),
        ("diamond-filled-start", True, True),
        ("diamond-filled-end", False, True),
    ):
        size = 16 if style.ea_detail_nodes else 10
        half_height = 6 if style.ea_detail_nodes else 4
        m = ET.SubElement(
            defs,
            "marker",
            id=marker_id,
            markerWidth=str(size + 2),
            markerHeight=str(half_height * 2),
            refX="0" if at_start else str(size),
            refY=str(half_height),
            orient="auto",
        )
        ET.SubElement(
            m,
            "polygon",
            points=f"0,{half_height} {size / 2},0 {size},{half_height} {size / 2},{half_height * 2}",
            fill=c if filled else open_fill,
            stroke=c,
            **{"stroke-width": "1"},
        )


def _attr_link_href(attr, style, node=None) -> Optional[str]:
    """Return the link href for an attribute row, or ``None``.

    Priority:
    1. ``attr.type_guid`` → links to the type class.
    2. Enum-literal fallback: when the attribute name starts with the parent
       node name (EA convention ``EnumName_LITERAL_VALUE``), link back to the
       parent node itself so the literal is navigable to its enum definition.
    """
    template = style.node_link_template
    if template == "":
        return None
    if attr.type_guid:
        guid = attr.type_guid
        if template is None:
            return f"eaidl:{guid}"
        return template.format(
            name=attr.type,
            guid=guid,
            object_id="",
            stereotype="",
        )
    # Enum-literal fallback: self-link to the parent node
    if node is not None and node.ea_guid and node.name and attr.name.startswith(node.name + "_"):
        return _node_link_href(node, style)
    return None


def _node_min_width(node: NativeDiagramNode, style) -> float:
    """Return the minimum node width needed to display the header and all
    attribute labels without clipping."""
    if style.compact_nodes or style.ea_detail_nodes or node.object_type == "Note":
        return float(node.rect_right - node.rect_left)
    _char_w_name = style.font_size * 0.62
    _char_w_attr = style.attr_font_size * 0.62
    header_lines = []
    if node.stereotype:
        header_lines.append(f"\u00ab{node.stereotype}\u00bb")
    header_lines.append(f"\u00ababstract\u00bb {node.name}" if node.is_abstract else (node.name or ""))
    min_w = max((len(line) * _char_w_name for line in header_lines), default=0) + 2 * PADDING_X
    for attr in node.attributes:
        lb, ub = attr.lower_bound or "", attr.upper_bound or ""
        card = f" [{lb}..{ub}]" if (lb or ub) else ""
        label = f"+ {attr.name} : {attr.type}{card}"
        min_w = max(min_w, len(label) * _char_w_attr + 2 * PADDING_X)
    return min_w


def _node_min_height(node: NativeDiagramNode, style) -> float:
    stored_height = float(node.rect_top - node.rect_bottom)
    if style.compact_nodes or style.ea_detail_nodes or node.object_type == "Note":
        return stored_height
    return max(stored_height, HEADER_H + ATTR_ROW_H * max(1, len(node.attributes)) + 2 * PADDING_Y)


def _ea_package_contents(node: NativeDiagramNode) -> List[Tuple[str, str]]:
    """Return visible children without discarding the exported model data."""
    if node.style.extra.get("PkgContents") == "0":
        return []
    # NAF's ArchitecturalDescription shape shows an empty package body by
    # default, unlike UML packages and GlossaryCategory package contents.
    if node.stereotype == "ArchitecturalDescription" and node.style.extra.get("PkgContents") != "1":
        return []
    return node.package_contents


def _render_ea_package_node(parent: ET.Element, node: NativeDiagramNode, style, show_stereotype: bool = True) -> None:
    """Draw a UML package tab and the direct contents EA shows by default."""
    x, y, width, height = _ea_to_svg(node)
    contents = _ea_package_contents(node)
    border = _node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color)
    fill = _node_background(node, style)
    color = _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_border_color)
    group = ET.SubElement(parent, "g", **{"class": "node-package", "data-object-id": str(node.object_id)})
    ET.SubElement(group, "title").text = node.note_text or node.name
    visible_stereotype = bool(node.stereotype) and show_stereotype
    tab_height = 36 if visible_stereotype else 24
    tab_label_width = max(
        _ea_text_width(node.name, 10), _ea_text_width(f"«{node.stereotype}»", 10) if visible_stereotype else 0
    )
    tab_width = min(width, max(104, tab_label_width + 16))
    ET.SubElement(
        group, "rect", x=str(x), y=str(y), width=str(tab_width), height=str(tab_height), fill=fill, stroke=border
    )
    ET.SubElement(
        group,
        "rect",
        x=str(x),
        y=str(y + tab_height),
        width=str(width),
        height=str(max(0, height - tab_height)),
        fill=_theme_fill_paint(fill, style),
        stroke=border,
    )
    if visible_stereotype:
        ET.SubElement(
            group,
            "text",
            x=str(x + 5),
            y=str(y + 12),
            **{"font-family": style.font_family, "font-size": "10", "fill": color},
        ).text = f"«{node.stereotype}»"
    ET.SubElement(
        group,
        "text",
        x=str(x + 5),
        y=str(y + tab_height - 11),
        **{"font-family": style.font_family, "font-size": "10", "font-weight": "bold", "fill": color},
    ).text = node.name
    for index, (name, object_type) in enumerate(contents):
        row_y = y + tab_height + 5 + index * 16
        # EA's browser-style class icon is a sheet with coloured compartment lines.
        ET.SubElement(
            group, "rect", x=str(x + 5), y=str(row_y), width="10", height="14", fill="#ffffff", stroke="#6485c7"
        )
        for offset, line_color in ((3, "#6485c7"), (6, "#b75e5e"), (9, "#6485c7")):
            ET.SubElement(
                group,
                "line",
                x1=str(x + 7),
                x2=str(x + 13),
                y1=str(row_y + offset),
                y2=str(row_y + offset),
                stroke=line_color,
            )
        ET.SubElement(
            group,
            "text",
            x=str(x + 22),
            y=str(row_y + 10),
            **{"font-family": style.font_family, "font-size": "10", "fill": color, "data-object-type": object_type},
        ).text = "+ " + name
    if node.note_text and node.style.extra.get("Notes") not in (None, "0"):
        note_top = y + tab_height + (len(contents) * 16 + 6 if contents else 0)
        for index, row in enumerate(_formatted_note_rows(node.note_text, width - 10, style.note_font_size)):
            baseline = note_top + 27 + index * 13
            if baseline > y + height:
                break
            label = ET.SubElement(
                group,
                "text",
                x=str(x + 5),
                y=str(baseline),
                **{
                    "font-family": style.font_family,
                    "font-size": str(style.note_font_size),
                    "fill": _node_font(node, style, "#808080"),
                },
            )
            _set_note_row(label, row)


def _ea_is_enum_node(node: NativeDiagramNode) -> bool:
    """True for UML Enumerations and IDL enums (primary or secondary idlEnum)."""
    if node.object_type == "Enumeration":
        return True
    if (node.stereotype or "").strip() == "idlEnum":
        return True
    return any(stereotype.strip() == "idlEnum" for stereotype in node.stereotypes)


def _render_ea_detail_node(
    parent: ET.Element, node: NativeDiagramNode, style, show_stereotype: bool = True, is_container: bool = False
) -> None:
    """Render content within EA's stored bounds, including visible notes."""
    if node.object_type == "Package" and node.style.extra.get("Tag") != "1":
        _render_ea_package_node(parent, node, style, show_stereotype=show_stereotype)
        return
    x, y, width, height = _ea_to_svg(node)
    fill = _node_background(node, style)
    owned_property = _is_owned_property_part(node)
    if (
        owned_property
        and style.respect_ea_colors
        and node.style.background_color < 0
        and node.default_background_color < 0
    ):
        # EA paints owned-property Part bodies a flat light blue.
        fill = "#daeafc"
    border = _node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color)
    header_text = _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_border_color)
    attribute_text = _node_font(node, style, "#66413f" if style.respect_ea_colors else style.node_border_color)
    description_text = _node_font(node, style, "#808080" if style.respect_ea_colors else style.node_border_color)
    g = ET.SubElement(parent, "g", **{"class": "node-class", "data-object-id": str(node.object_id)})
    ET.SubElement(g, "title").text = node.note_text or node.name
    eligible_card = node.object_type in ("Class", "Enumeration", "Part")
    # KD-15: a saved non-white fill earns the card treatment (gradient + shadow)
    # regardless of object type; white-filled non-whitelist nodes stay flat.
    saved_fill_card = (
        bool(re.fullmatch(r"#[0-9a-fA-F]{6}", fill))
        and fill.lower() != "#ffffff"
        and node.object_type != "StateMachine"
    )
    card_paint = eligible_card or saved_fill_card or node.object_type == "StateMachine"
    if style.ea_detail_nodes and style.respect_ea_colors and (eligible_card or saved_fill_card):
        # EA drops a plain offset card shadow behind every simple detail card.
        ET.SubElement(
            g,
            "rect",
            x=str(x + 3),
            y=str(y + 3),
            width=str(width),
            height=str(height),
            fill="#d1d1d1",
            stroke="none",
            **{"class": "ea-node-shadow"},
        )
    body = ET.SubElement(
        g,
        "rect",
        x=str(x),
        y=str(y),
        width=str(width),
        height=str(height),
        fill=_theme_fill_paint(fill, style) if card_paint else fill,
        stroke=border,
    )
    if node.object_type == "StateMachine":
        body.set("rx", str(min(20, width / 2, height / 2)))
        if not node.style.hide_icon:
            icon = ET.SubElement(g, "g", **{"class": "ea-state-machine-icon"})
            for offset in (25, 11):
                ET.SubElement(
                    icon,
                    "ellipse",
                    cx=str(x + width - offset),
                    cy=str(y + height - 14),
                    rx="5",
                    ry="3",
                    fill="none",
                    stroke=border,
                )
            ET.SubElement(
                icon,
                "line",
                x1=str(x + width - 20),
                x2=str(x + width - 16),
                y1=str(y + height - 14),
                y2=str(y + height - 14),
                stroke=border,
            )

    if node.object_type == "Part" and node.stereotype == "ResourceRole":
        if show_stereotype:
            ET.SubElement(
                g,
                "text",
                x=str(x + width / 2),
                y=str(y + 15),
                **{"text-anchor": "middle", "font-family": style.font_family, "font-size": "9", "fill": header_text},
            ).text = "«ResourceRole»"
        label = node.name + (f" / {node.classifier_name}" if node.classifier_name else "")
        lines = textwrap.wrap(label, width=max(8, int((width - 8) / 5.5)))
        for index, line in enumerate(lines):
            ET.SubElement(
                g,
                "text",
                x=str(x + width / 2),
                y=str(y + (30 if show_stereotype else 15) + index * 12),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "font-weight": "bold",
                    "fill": header_text,
                },
            ).text = line
        return

    fit_header = node.object_type in ("Class", "Enumeration", "Part")
    # Wrap the header name at the size the name text elements are emitted with.
    name_size = round(node.style.font_size / 7.5) if node.style.font_size > 0 else style.font_size
    name_lines = _ea_detail_name_lines(node, name_size)
    hidden_stereotype_height = 13 if node.stereotype and not show_stereotype else 0
    header_height = min(height, _ea_detail_header_height(node, name_size) - hidden_stereotype_height)
    attributes = _ea_visible_attributes(node)
    show_note = bool(node.note_text) and (
        node.style.extra.get("Notes") not in (None, "0")
        or (node.stereotype == "GlossaryEntry" and node.style.extra.get("Notes") is None)
    )
    naf_container = (
        is_container
        and node.object_type == "Class"
        and node.stereotype in ("OperationalArchitecture", "OperationalPerformer")
    )
    if attributes or show_note or naf_container:
        ET.SubElement(
            g, "line", x1=str(x), x2=str(x + width), y1=str(y + header_height), y2=str(y + header_height), stroke=border
        )
    header_shift = 16 if node.parent_name else 0
    genlink_annotation = _ea_genlink_annotation(node)
    genlink_compound = _ea_genlink_compound(genlink_annotation)
    genlink_shift = 13 if genlink_compound or (genlink_annotation and node.parent_name) else 0
    if genlink_compound:
        # EA draws a compound GenLinks value (typedef type expression) as an
        # italic line right-aligned at the top-right of the card, above the
        # chip; a generalization parent label is corner-aligned the same way.
        annotation_label = ET.SubElement(
            g,
            "text",
            x=str(x + width - 8),
            y=str(y + 13 + header_shift),
            **{
                "text-anchor": "end",
                "font-family": style.font_family,
                "font-size": "9",
                "font-style": "italic",
                "fill": header_text,
            },
        )
        annotation_label.text = genlink_annotation
    if node.parent_name:
        # EA draws the generalization parent as an italic corner label at the
        # top-right of the card, not centred above the name.
        parent_label = ET.SubElement(
            g,
            "text",
            x=str(x + width - 8),
            y=str(y + 13 + (genlink_shift if genlink_compound else 0)),
            **{
                "text-anchor": "end",
                "font-family": style.font_family,
                "font-size": "10",
                "font-style": "italic",
                "fill": header_text,
            },
        )
        parent_label.text = node.parent_name

    if node.stereotype and show_stereotype:
        stereotype_display = f"«{','.join(node.stereotypes) if node.stereotypes else node.stereotype}»"
        stereotype_label = ET.SubElement(
            g,
            "text",
            x=str(x + width / 2),
            y=str(y + 16 + header_shift + genlink_shift),
            **{"text-anchor": "middle", "font-family": style.font_family, "font-size": "10", "fill": header_text},
        )
        _set_fitted_label(
            stereotype_label,
            stereotype_display,
            _fit_ea_label(stereotype_display, width - 8, 10) if fit_header else stereotype_display,
        )
    for index, line in enumerate(name_lines):
        name_label = ET.SubElement(
            g,
            "text",
            x=str(x + width / 2),
            y=str(
                y
                + min(
                    29 + header_shift + genlink_shift + 13 * index - hidden_stereotype_height,
                    header_height - 5,
                )
            ),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": str(name_size),
                "font-weight": "bold",
                "fill": header_text,
            },
        )
        name_label.text = line

    if genlink_annotation and not genlink_compound:
        # A plain GenLinks value is an italic grey corner tag: right aligned
        # near the top-right of the card, without growing the header.
        corner_label = ET.SubElement(
            g,
            "text",
            x=str(x + width - 8),
            y=str(y + 13 + header_shift),
            **{
                "text-anchor": "end",
                "font-family": style.font_family,
                "font-size": "9",
                "font-style": "italic",
                "fill": "#808080",
            },
        )
        corner_label.text = genlink_annotation

    owner_footer = node.foreign_package_path or (node.display_context if owned_property else None)
    if owner_footer:
        parts = owner_footer.split("::")
        footer_lines = []
        line = "(from "
        for index, part in enumerate(parts):
            segment = part + ("::" if index < len(parts) - 1 else ")")
            if _ea_text_width(line + segment, 10) > width - 8:
                if line == "(from ":
                    # EA lets the "(from" prefix fall onto its own line when
                    # even the first owner segment will not fit beside it.
                    footer_lines.append("(from")
                    line = segment
                else:
                    footer_lines.append(line)
                    line = segment
            else:
                line += segment
        footer_lines.append(line)
        for index, line in enumerate(footer_lines):
            ET.SubElement(
                g,
                "text",
                x=str(x + width / 2),
                y=str(y + height + 15 + 13 * index),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "font-style": "italic",
                    "fill": header_text,
                },
            ).text = line

    shown_rows = []
    previous_stereotype = None
    previous_owner = None
    is_enum_node = _ea_is_enum_node(node)
    union_members = set(_ea_union_members(node))
    attr_rows, (owner_stripe, heading_stripe) = _ea_attribute_block(node, name_size)
    for attr, baseline in attr_rows:
        # Slot rows sit 2 px above the card border; class fields 5 px.
        if baseline > height - (2 if attr.slot_op is not None else 5):
            break
        new_owner = bool(attr.inherited_from and attr.inherited_from != previous_owner)
        if attr.stereotype and attr.stereotype != previous_stereotype:
            ET.SubElement(
                g,
                "text",
                x=str(x + 12),
                y=str(y + baseline - owner_stripe - (heading_stripe if new_owner else 0)),
                **{"font-family": style.font_family, "font-size": "10", "fill": header_text},
            ).text = f"«{attr.stereotype}»"
        if new_owner:
            ET.SubElement(
                g,
                "text",
                x=str(x + 5),
                y=str(y + baseline - owner_stripe),
                **{"font-family": style.font_family, "font-size": "10", "font-style": "italic", "fill": header_text},
            ).text = f"::{attr.inherited_from}"
        if union_members and not attr.type and attr.name in union_members:
            # EA's union notation lists members as plain body text without a
            # visibility glyph.
            ET.SubElement(
                g,
                "text",
                x=str(x + 5),
                y=str(y + baseline),
                **{"font-family": style.font_family, "font-size": str(style.attr_font_size), "fill": attribute_text},
            ).text = attr.name
            shown_rows.append(baseline)
            continue
        if attr.slot_op is not None:
            # Object slot rows carry no visibility glyph and no bounds; the
            # stored RunState Op '==' renders as a single '='.
            operator = "=" if attr.slot_op == "==" else attr.slot_op
            ET.SubElement(
                g,
                "text",
                x=str(x + 5),
                y=str(y + baseline),
                **{"font-family": style.font_family, "font-size": str(style.attr_font_size), "fill": attribute_text},
            ).text = f"{attr.name} {operator} {attr.type}"
            shown_rows.append(baseline)
            continue
        bounds = (
            f" [{attr.lower_bound or ''}..{attr.upper_bound or ''}]"
            if (attr.lower_bound or attr.upper_bound) and (attr.lower_bound, attr.upper_bound) != ("1", "1")
            else ""
        )
        if is_enum_node and not attr.type:
            # EA lists untyped enum literals without a type; the type
            # separator would render a dangling colon, so omit it.
            label = f"{attr.name}{bounds}"
        else:
            label = f"{attr.name}: {attr.type}{bounds}"
        visibility_symbol = {"Private": "-", "Protected": "#", "Package": "~"}.get(attr.visibility, "+")
        ET.SubElement(
            g,
            "text",
            x=str(x + 5),
            y=str(y + baseline),
            **{"font-family": style.font_family, "font-size": str(style.attr_font_size), "fill": attribute_text},
        ).text = visibility_symbol + " "
        ET.SubElement(
            g,
            "text",
            x=str(x + 22),
            y=str(y + baseline),
            **{"font-family": style.font_family, "font-size": str(style.attr_font_size), "fill": attribute_text},
        ).text = label
        shown_rows.append(baseline)
        previous_stereotype = attr.stereotype
        previous_owner = attr.inherited_from

    if show_note:
        note_top = y + (shown_rows[-1] + 8 if shown_rows else header_height)
        if note_top < y + height - 8:
            ET.SubElement(g, "line", x1=str(x), x2=str(x + width), y1=str(note_top), y2=str(note_top), stroke=border)
            raw = node.note_text or ""
            note_height = y + height - note_top
            font_size = style.note_font_size
            # EA's class documentation compartment uses its description
            # font and colour even when the source notes have inline tags.
            rows = [[(text, {}) for text, _ in row] for row in _formatted_note_rows(raw, width - 15, font_size)]
            lines = ["".join(text for text, _ in row) for row in rows]
            max_lines = max(1, int((note_height - 16) / 13))
            if len(lines) > max_lines:
                lines = lines[:max_lines]
                lines[-1] = lines[-1].rstrip(". ") + "…"
            for index, line in enumerate(lines):
                label = ET.SubElement(
                    g,
                    "text",
                    x=str(x + 10),
                    y=str(note_top + 27 + index * 13),
                    **{"font-family": style.font_family, "font-size": str(font_size), "fill": description_text},
                )
                if index == len(lines) - 1 and line.endswith("…"):
                    label.text = line
                else:
                    _set_note_row(label, rows[index])

    tag_lines: List[str] = []
    if eligible_card and node.style.extra.get("Tag") == "1" and node.tags:
        tag_lines = _ea_tag_lines(node, width - 10, style.attr_font_size)
    if tag_lines:
        tag_top = y + (shown_rows[-1] + 8 if shown_rows else header_height)
        ET.SubElement(g, "line", x1=str(x), x2=str(x + width), y1=str(tag_top), y2=str(tag_top), stroke=border)
        caption = ET.SubElement(
            g,
            "text",
            x=str(x + width / 2),
            y=str(tag_top + 14),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "10",
                "font-style": "italic",
                "fill": header_text,
            },
        )
        caption.text = "tags"
        for index, line in enumerate(tag_lines):
            ET.SubElement(
                g,
                "text",
                x=str(x + 5),
                y=str(tag_top + 28 + index * 13),
                **{"font-family": style.font_family, "font-size": str(style.attr_font_size), "fill": attribute_text},
            ).text = line

    if (
        style.ea_detail_nodes
        and style.respect_ea_colors
        and node.object_type == "Class"
        and node.stereotype == "View"
        and not node.style.hide_icon
        and width >= 60
        and height >= 40
    ):
        # KD-08: NAFv4 «View» cards carry a custom stereotype icon top-right
        # and an interface pill glyph bottom-right.
        badge = ET.SubElement(g, "g", **{"class": "ea-view-badge"})
        icon_x, icon_y, icon_w, icon_h = x + width - 6 - 13, y + 4.5, 13, 15
        ET.SubElement(
            badge,
            "rect",
            x=str(icon_x),
            y=str(icon_y),
            width=str(icon_w),
            height=str(icon_h),
            fill="#e7f7df",
            stroke="#4d4d4d",
        )
        ET.SubElement(
            badge,
            "rect",
            x=str(icon_x + (icon_w - 10.4) / 2),
            y=str(icon_y + 2),
            width="10.4",
            height="1.5",
            fill="#0e0ede",
            stroke="none",
        )
        ET.SubElement(
            badge,
            "rect",
            x=str(icon_x + 1),
            y=str(icon_y + 5.8),
            width=str(icon_w - 2),
            height="1.2",
            fill="#1a1a1a",
            stroke="none",
        )
        lens_rx = min(2.7, (icon_w - 4) / 4) + 0.45
        lens_ry = lens_rx
        glasses_y = icon_y + 7
        centre = icon_x + icon_w / 2
        for lens_cx in (centre - (lens_rx + 0.6), centre + (lens_rx + 0.6)):
            ET.SubElement(
                badge,
                "path",
                d=(f"M {lens_cx - lens_rx} {glasses_y} A {lens_rx} {lens_ry} 0 0 0 {lens_cx + lens_rx} {glasses_y} Z"),
                fill="#e7f7df",
                stroke="#1a1a1a",
                **{"stroke-width": "0.8"},
            )
        pill = ET.SubElement(g, "g", **{"class": "ea-view-pill"})
        pill_cy = y + height - 14
        pill_rx, pill_ry = 4.8, 3.4
        right_cx = x + width - 5 - pill_rx
        left_cx = right_cx - (24 - 2 * pill_rx)
        for cx in (left_cx, right_cx):
            ET.SubElement(
                pill,
                "ellipse",
                cx=str(cx),
                cy=str(pill_cy),
                rx=str(pill_rx),
                ry=str(pill_ry),
                fill="none",
                stroke=border,
                **{"stroke-width": "1.2"},
            )
        ET.SubElement(
            pill,
            "line",
            x1=str(left_cx + pill_rx),
            x2=str(right_cx - pill_rx),
            y1=str(pill_cy),
            y2=str(pill_cy),
            stroke=border,
            **{"stroke-width": "1.2"},
        )

    if style.ea_detail_nodes and node.nested_diagram is not None:
        _render_nested_diagram_into(g, node, style, x, y, width, height, header_height)


def _render_nested_diagram_into(
    g: ET.Element,
    node: NativeDiagramNode,
    style,
    x: float,
    y: float,
    width: float,
    height: float,
    header_height: float,
    draw_header_divider: bool = True,
) -> None:
    """Scale a UMLDiagram shape's child diagram into its interior below the header.

    EA's nested-diagram shapes (``Object_Type='UMLDiagram'``, child id stored in
    ``t_object.PDATA1``) export the child content scaled to fit the container.
    The child is rendered into a clip-path-guarded group carrying a single
    uniform ``translate/translate scale`` transform; content cannot bleed past
    the container border.
    """
    child = node.nested_diagram
    if child is None or not child.nodes:
        return
    avail_x, avail_y = x + 2, y + header_height + 2
    avail_w, avail_h = width - 4, height - header_height - 4
    if avail_w <= 4 or avail_h <= 4:
        return
    lefts, tops, rights, bottoms = [], [], [], []
    for child_node in child.nodes:
        cx, cy, cw, ch = _ea_to_svg(child_node)
        if cw <= 0 or ch <= 0:
            continue
        lefts.append(cx)
        tops.append(cy)
        rights.append(cx + cw)
        bottoms.append(cy + ch)
    for conn in child.connectors:
        if conn.hidden:
            continue
        for wx, wy in _waypoints_svg(conn):
            lefts.append(wx)
            tops.append(wy)
            rights.append(wx)
            bottoms.append(wy)
    if not lefts:
        return
    left, top = min(lefts), min(tops)
    right, bottom = max(rights), max(bottoms)
    child_w, child_h = right - left, bottom - top
    if child_w <= 0 or child_h <= 0:
        return
    scale = min(avail_w / child_w, avail_h / child_h)
    tx = avail_x + (avail_w - child_w * scale) / 2 - left * scale
    ty = avail_y - top * scale
    if draw_header_divider:
        ET.SubElement(
            g,
            "line",
            x1=str(x),
            x2=str(x + width),
            y1=str(y + header_height),
            y2=str(y + header_height),
            stroke=_node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color),
        )
    clip_id = f"ea-nested-clip-{node.object_id}"
    clip = ET.SubElement(g, "clipPath", id=clip_id)
    # The clip-path is referenced from the transformed viewport, so the clip
    # rect (the container interior) is mapped back into the child coordinate
    # space the viewport's own user space uses.
    clip_x, clip_y = x + 1, y + header_height
    clip_w, clip_h = max(0.0, width - 2), max(0.0, height - header_height - 1)
    ET.SubElement(
        clip,
        "rect",
        x=str((clip_x - tx) / scale),
        y=str((clip_y - ty) / scale),
        width=str(clip_w / scale),
        height=str(clip_h / scale),
    )
    content = ET.SubElement(
        g,
        "g",
        **{
            "transform": f"translate({tx},{ty}) scale({scale},{scale})",
            "clip-path": f"url(#{clip_id})",
            "class": "ea-nested-diagram",
        },
    )
    child_map: Dict[int, NativeDiagramNode] = {n.object_id: n for n in child.nodes}
    conn_group = ET.SubElement(content, "g", id=f"nested-connectors-{node.object_id}", **{"class": "nested-connectors"})
    for conn in child.connectors:
        if conn.hidden:
            continue
        _render_connector(
            conn_group,
            conn,
            child_map,
            style,
            show_stereotype=not child.hide_connector_stereotypes,
            show_element_stereotypes=not child.hide_element_stereotypes,
        )
    node_group = ET.SubElement(content, "g", id=f"nested-nodes-{node.object_id}", **{"class": "nested-nodes"})
    for child_node in child.nodes:
        if child_node.object_type == "Note":
            _render_note_node(node_group, child_node, style, {})
        elif child.diagram_type == "Statechart" and child_node.object_type in (
            "StateMachine",
            "State",
            "StateNode",
            "Text",
        ):
            _render_statechart_node(node_group, child_node, child.name, style)
        else:
            _render_class_node(node_group, child_node, style, show_stereotype=not child.hide_element_stereotypes)

    # Preview objects belong to the child diagram. Keep their identity for
    # inspection without making top-level object/connector selectors match
    # multiple instances of the same model object.
    for element in content.iter():
        for kind in ("object", "connector"):
            identity = element.attrib.pop(f"data-{kind}-id", None)
            if identity is not None:
                element.set(f"data-nested-{kind}-id", identity)
                element.set("data-nested-container-id", str(node.object_id))


def _render_picture_node(parent: ET.Element, node: NativeDiagramNode, style) -> None:
    """Render an embedded picture (KD-09): EA draws the Boundary frame as a
    white canvas with a thin border and stretches the ``t_image`` blob to
    fill its interior, aspect preserved.  ``picture_rotation`` (from the
    ``ROT``/``ImageRotation`` style token) rotates frame and image together
    about the frame centre; 0 emits no transform element at all."""
    x, y, width, height = _ea_to_svg(node)
    if width <= 0 or height <= 0 or not node.picture_data:
        return
    g = ET.SubElement(parent, "g", **{"class": "ea-picture", "data-object-id": str(node.object_id)})
    ET.SubElement(g, "title").text = node.name or "Picture"
    frame: ET.Element = g
    rotation = float(node.picture_rotation or 0.0)
    if rotation:
        frame = ET.SubElement(g, "g", transform=f"rotate({rotation},{x + width / 2},{y + height / 2})")
    ET.SubElement(
        frame,
        "rect",
        x=str(x),
        y=str(y),
        width=str(width),
        height=str(height),
        fill="#ffffff",
        stroke="#808080",
        **{"stroke-width": "1"},
    )
    inset = 2.0
    data = node.picture_data
    mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    uri = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    image = ET.SubElement(
        frame,
        "image",
        x=str(x + inset),
        y=str(y + inset),
        width=str(max(1.0, width - 2 * inset)),
        height=str(max(1.0, height - 2 * inset)),
        **{"preserveAspectRatio": "xMidYMid meet"},
    )
    image.set("href", uri)
    image.set("{http://www.w3.org/1999/xlink}href", uri)


def _render_diagram_preview_tile(parent: ET.Element, node: NativeDiagramNode, style) -> None:
    """Render a nested-diagram preview thumbnail (KD-09): a Text/NType=82 box
    previews its child diagram inside a bordered light-gray tile with the
    node name centred as a caption along the top edge (matching the EA
    reference rasters).  The child content itself is delegated to the shared
    :func:`_render_nested_diagram_into` renderer."""
    x, y, width, height = _ea_to_svg(node)
    if width <= 0 or height <= 0:
        return
    border = _node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color)
    g = ET.SubElement(parent, "g", **{"class": "ea-diagram-thumbnail", "data-object-id": str(node.object_id)})
    ET.SubElement(g, "title").text = node.name
    if style.respect_ea_colors:
        ET.SubElement(
            g,
            "rect",
            x=str(x + 3),
            y=str(y + 3),
            width=str(width),
            height=str(height),
            fill="#d1d1d1",
            stroke="none",
            **{"class": "ea-node-shadow"},
        )
    ET.SubElement(
        g,
        "rect",
        x=str(x),
        y=str(y),
        width=str(width),
        height=str(height),
        rx="6",
        fill="#ececec",
        stroke=border,
    )
    if node.name:
        ET.SubElement(
            g,
            "text",
            x=str(x + width / 2),
            y=str(y + 14),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "11",
                "fill": "#404040",
            },
        ).text = node.name
    _render_nested_diagram_into(g, node, style, x, y, width, height, 20, draw_header_divider=False)


def _render_class_node(
    parent: ET.Element, node: NativeDiagramNode, style, show_stereotype: bool = True, is_container: bool = False
) -> None:
    """Render a Class or Part node.  The header links to the class; each
    attribute row links to the type of that attribute (when resolvable)."""
    x, y, w, h = _ea_to_svg(node)
    if style.ea_detail_nodes:
        _render_ea_detail_node(parent, node, style, show_stereotype=show_stereotype, is_container=is_container)
        return
    if style.compact_nodes:
        g = ET.SubElement(parent, "g", **{"class": "node-class", "data-object-id": str(node.object_id)})
        ET.SubElement(g, "title").text = f"{node.name} ({node.stereotype or node.object_type})"
        ET.SubElement(
            g,
            "rect",
            x=str(x),
            y=str(y),
            width=str(w),
            height=str(h),
            rx="7",
            fill=_node_background(node, style),
            stroke=_node_border(node, style, style.node_border_color),
            **{"stroke-width": str(style.node_border_width)},
        )
        name_font_size, lines = _compact_label_lines(node.name, w, h, style, bool(node.display_context))
        line_h = name_font_size * 1.2
        label_mid = y + (h - (18 if node.display_context else 0)) / 2
        first_y = label_mid - (len(lines) - 1) * line_h / 2 + name_font_size * 0.35
        for index, line in enumerate(lines):
            ET.SubElement(
                g,
                "text",
                x=str(x + w / 2),
                y=str(first_y + index * line_h),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": str(name_font_size),
                    "font-weight": "bold",
                    "fill": _node_font(node, style, style.node_border_color),
                },
            ).text = line
        if node.display_context:
            ET.SubElement(
                g,
                "text",
                x=str(x + w / 2),
                y=str(y + h / 2 + 15),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": str(style.attr_font_size),
                    "fill": _node_font(node, style, style.note_text_color),
                },
            ).text = node.display_context
        return
    w = max(w, _node_min_width(node, style))
    h = max(h, _node_min_height(node, style))
    # Per-node colour overrides from objectstyle take precedence over config
    bg = _node_background(node, style)
    # Parts inside composite diagrams get a slightly lighter fill by default
    if node.object_type == "Part" and (
        not style.respect_ea_colors or (node.style.background_color < 0 and node.default_background_color < 0)
    ):
        bg = style.part_bg_color
    border = _node_border(node, style, style.node_border_color)
    lw = node.style.line_width if node.style.line_width > 0 else style.node_border_width

    g = ET.SubElement(parent, "g", **{"class": "node-class", "data-object-id": str(node.object_id)})

    # Body rectangle (rendered before header so header border paints on top).
    # Expand too-small EA boxes so their labels fit within the node border.
    body_y = y + HEADER_H
    body_h = h - HEADER_H
    ET.SubElement(
        g,
        "rect",
        x=str(x),
        y=str(body_y),
        width=str(w),
        height=str(body_h),
        fill=bg,
        stroke=border,
        **{"stroke-width": str(lw)},
    )

    # Header — optionally wrapped in a link to the class itself
    node_href = _node_link_href(node, style)
    hdr_container: ET.Element = g
    if node_href and node.name:
        a = ET.SubElement(g, "a")
        a.set("href", node_href)
        a.set("xlink:href", node_href)
        hdr_container = a

    ET.SubElement(
        hdr_container,
        "rect",
        x=str(x),
        y=str(y),
        width=str(w),
        height=str(HEADER_H),
        fill=style.node_header_color,
        stroke=border,
        **{"stroke-width": str(lw)},
    )

    # Stereotype (small italic, rendered first so name sits below it)
    name_text = f"«abstract» {node.name}" if node.is_abstract else node.name
    text_y = y + HEADER_H - PADDING_Y
    if node.stereotype and show_stereotype:
        ET.SubElement(
            hdr_container,
            "text",
            x=str(x + w / 2),
            y=str(y + 10),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "9",
                "font-style": "italic",
                "fill": _node_font(node, style, style.node_header_text_color),
            },
        ).text = f"«{node.stereotype}»"
        text_y = y + HEADER_H - 2

    # Class name (bold)
    ET.SubElement(
        hdr_container,
        "text",
        x=str(x + w / 2),
        y=str(text_y),
        **{
            "text-anchor": "middle",
            "font-family": style.font_family,
            "font-size": str(style.font_size),
            "font-weight": "bold",
            "fill": _node_font(node, style, style.node_header_text_color),
        },
    ).text = name_text

    # Attribute labels now fit the measured node width and height.
    for i, attr in enumerate(node.attributes):
        ay = body_y + PADDING_Y + (i + 0.8) * ATTR_ROW_H
        lb, ub = attr.lower_bound or "", attr.upper_bound or ""
        card = f" [{lb}..{ub}]" if (lb or ub) else ""
        label = f"+ {attr.name} : {attr.type}{card}"
        type_href = _attr_link_href(attr, style, node)
        if type_href:
            a = ET.SubElement(g, "a")
            a.set("href", type_href)
            a.set("xlink:href", type_href)
            txt_parent: ET.Element = a
        else:
            txt_parent = g
        ET.SubElement(
            txt_parent,
            "text",
            x=str(x + PADDING_X),
            y=str(ay),
            **{
                "font-family": style.font_family,
                "font-size": str(style.attr_font_size),
                "fill": _node_font(node, style, style.node_border_color),
            },
        ).text = label


def _ea_note_layout(node: NativeDiagramNode, style) -> Tuple[str, str, bool, int, int, int, List, List[str]]:
    """Resolve a note's font metrics and measured wrapped rows.

    Shared by :func:`_render_note_node` and the EA page bounds pass so the
    grown note box and the page frame agree on the same text layout.
    Returns ``(raw, note_font, is_code, font_size, line_height,
    first_baseline, rows, lines)``.
    """
    w = float(node.rect_right - node.rect_left)
    raw = node.note_text or node.name or ""
    note_font = node.style.extra.get("font") or style.font_family
    if style.ea_detail_nodes and note_font.lower() == "calibri":
        # EA's SVG export substitutes Carlito for its Calibri note font.
        note_font = style.font_family
    is_code = note_font.lower() == "courier new"
    font_size = (
        10
        if is_code and style.ea_detail_nodes
        else round(node.style.font_size / 7.5)
        if node.style.font_size > 0
        else style.note_font_size
    )
    line_height = 12 if is_code and style.ea_detail_nodes else 14 if font_size >= 12 else 13
    first_baseline = 25 if font_size >= 12 else 24
    if is_code and style.ea_detail_nodes:
        # EA keeps the source's line breaks and indentation in code notes.
        lines = [line.rstrip() for line in unescape(re.sub(r"<[^>]*>", "", raw)).splitlines()]
        rows = [[(line, {})] for line in lines]
    else:
        rows = _formatted_note_rows(raw, w - 10, font_size)
        lines = ["".join(text for text, _ in row) for row in rows]
    return raw, note_font, is_code, font_size, line_height, first_baseline, rows, lines


def _render_note_node(
    parent: ET.Element,
    node: NativeDiagramNode,
    style,
    fo_map: Dict[int, str],
    force_regular: bool = False,
) -> None:
    """Render Note text as portable SVG text inside a dog-eared box.

    ``force_regular`` makes the body render at regular weight even when the
    EA note carries bold styling (EA's own sequence-note raster inks the body
    regular whatever the stored markup says); it suppresses font-weight only,
    never italic, underline or colour.
    """
    x, y, w, h = _ea_to_svg(node)
    f = NOTE_FOLD
    note_bg = _node_backfill(node, style, style.note_bg_color)
    # EA's saved LCol / Bordercolor win over the fixed note border.
    note_border = _node_border(node, style, "#658a99" if style.respect_ea_colors else style.note_border_color)
    fold_fill = "#dcdcdc" if style.respect_ea_colors else "#fff9c4"

    g = ET.SubElement(parent, "g", **{"class": "node-note", "data-object-id": str(node.object_id)})

    raw, note_font, is_code, font_size, line_height, first_baseline, rows, lines = _ea_note_layout(node, style)
    if force_regular:
        rows = [
            [
                (text, {key: value for key, value in formatting.items() if key != "font-weight"})
                for text, formatting in row
            ]
            for row in rows
        ]
    max_lines = max(1, int((h - first_baseline) / line_height) + 1)
    if len(lines) > max_lines:
        if style.ea_detail_nodes:
            # EA re-wraps notes with its own metrics at export and grows the
            # box so all text is visible; extend the drawn outline instead of
            # truncating, leaving ~8 px of slack under the last baseline.
            h = first_baseline + (len(lines) - 1) * line_height + 8
        else:
            lines = lines[:max_lines]
            lines[-1] = lines[-1].rstrip(". ") + "…"

    shape = (node.style.shape or "").strip().lower()
    if shape in ("line", "underlined"):
        # EA's "line" note has no box at all: just the text over an underline
        # drawn along the bottom of the stored bounds.
        ET.SubElement(
            g,
            "line",
            x1=str(x),
            x2=str(x + w),
            y1=str(y + h),
            y2=str(y + h),
            stroke=note_border,
            **{"stroke-width": "1"},
        )
    elif shape in ("square", "rect", "rectangle"):
        points = f"{x},{y} {x + w},{y} {x + w},{y + h} {x},{y + h}"
        ET.SubElement(g, "polygon", points=points, fill=note_bg, stroke=note_border, **{"stroke-width": "1"})
    elif shape == "forest":
        # EA's "forest" note keeps the box square-cornered at the top and
        # folds the bottom-right corner: read as a vertical mirror of the
        # default dog-ear.
        points = f"{x},{y} {x + w},{y} {x + w},{y + h - f} {x + w - f},{y + h} {x},{y + h}"
        ET.SubElement(g, "polygon", points=points, fill=note_bg, stroke=note_border, **{"stroke-width": "1"})
        fold_pts = f"{x + w - f},{y + h} {x + w},{y + h - f} {x + w - f},{y + h - f}"
        ET.SubElement(g, "polygon", points=fold_pts, fill=fold_fill, stroke=note_border, **{"stroke-width": "1"})
    else:
        # Dog-eared polygon (also the shape=None/""/"corner" default).
        points = f"{x},{y} {x + w - f},{y} {x + w},{y + f} {x + w},{y + h} {x},{y + h}"
        ET.SubElement(g, "polygon", points=points, fill=note_bg, stroke=note_border, **{"stroke-width": "1"})

        # Fold triangle
        fold_pts = f"{x + w - f},{y} {x + w},{y + f} {x + w - f},{y + f}"
        ET.SubElement(g, "polygon", points=fold_pts, fill=fold_fill, stroke=note_border, **{"stroke-width": "1"})

    ET.SubElement(g, "title").text = "\n".join(_plain_note_lines(raw))
    for index, line in enumerate(lines):
        if not line:
            continue
        label = ET.SubElement(
            g,
            "text",
            x=str(x + 5),
            y=str(y + first_baseline + index * line_height),
            **{
                "font-family": note_font,
                "font-size": str(font_size),
                "fill": _node_font(node, style, style.note_text_color),
                "xml:space": "preserve" if is_code else "default",
            },
        )
        if node.style.bold and not force_regular:
            label.set("font-weight", "bold")
        if node.style.italic:
            label.set("font-style", "italic")
        if node.style.underline:
            label.set("text-decoration", "underline")
        if index == len(lines) - 1 and line.endswith("…"):
            label.text = line
        else:
            _set_note_row(label, rows[index])


def _render_statechart_node(parent: ET.Element, node: NativeDiagramNode, diagram_name: str, style) -> None:
    """Render EA Statechart frames, rounded states, and initial/final nodes."""
    x, y, width, height = _ea_to_svg(node)
    border = _node_border(node, style, "#9a8484" if style.respect_ea_colors else style.node_border_color)
    # The statechart renderer keeps its own shape/frame fill logic.
    fill = _node_backfill(node, style, "#f5edd8" if style.respect_ea_colors else style.node_bg_color)
    label_color = _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_border_color)
    group = ET.SubElement(parent, "g", **{"class": "node-state", "data-object-id": str(node.object_id)})
    if node.object_type == "StateMachine":
        ET.SubElement(
            group,
            "rect",
            x=str(x),
            y=str(y),
            width=str(width),
            height=str(height),
            fill="none",
            stroke="#b4b4b4",
            **{"stroke-width": "2"},
        )
        ET.SubElement(
            group, "rect", x=str(x), y=str(y), width=str(width), height=str(height), fill="none", stroke=border
        )
        tab_width = min(width / 2, max(80, len(f"stm {diagram_name}") * 4.2 + 22))
        tab = f"{x},{y + 20} {x + tab_width - 13},{y + 20} {x + tab_width},{y + 6} {x + tab_width},{y} {x},{y}"
        ET.SubElement(group, "polygon", points=tab, fill="#ffffff", stroke=border)
        ET.SubElement(
            group,
            "text",
            x=str(x + 7),
            y=str(y + 13),
            **{"font-family": style.font_family, "font-size": "10", "fill": label_color},
        ).text = f"stm {diagram_name}"
    elif node.object_type == "StateNode":
        cx, cy = x + width / 2, y + height / 2
        name_lower = (node.name or "").lower()
        theme_border = "#9a8484" if style.respect_ea_colors else style.node_border_color
        # EA paints pseudo-state symbols in brown-grey with a light-green
        # accent fill; an explicitly saved node border colour wins over
        # that theme default.
        if style.respect_ea_colors and border != theme_border:
            pseudo_ink = border
            pseudo_fill = None
        elif style.respect_ea_colors:
            pseudo_ink = "#9a8484"
            pseudo_fill = "#cce2a0"
        else:
            pseudo_ink = style.node_border_color
            pseudo_fill = None
        if node.ntype == 3 or name_lower == "initial":
            kind = "initial"
        elif node.ntype == 4 or name_lower in ("final", "terminate"):
            kind = "final"
        elif node.ntype == 11 or name_lower.endswith("?"):
            kind = "choice"
        else:
            kind = "unknown"
        if kind == "initial":
            ET.SubElement(
                group,
                "ellipse",
                cx=str(cx),
                cy=str(cy),
                rx=str(width / 2),
                ry=str(height / 2),
                fill=pseudo_ink,
                stroke=pseudo_ink,
            )
        elif kind == "final":
            ET.SubElement(
                group,
                "ellipse",
                cx=str(cx),
                cy=str(cy),
                rx=str(width / 2),
                ry=str(height / 2),
                fill="none",
                stroke=pseudo_ink,
            )
            inner = min(5.0, width / 4, height / 4)
            ET.SubElement(
                group, "ellipse", cx=str(cx), cy=str(cy), rx=str(inner), ry=str(inner), fill=pseudo_fill or pseudo_ink
            )
        elif kind == "choice":
            ET.SubElement(
                group,
                "polygon",
                points=f"{cx},{y} {x + width},{cy} {cx},{y + height} {x},{cy}",
                fill=pseudo_fill or "#ffffff",
                stroke=pseudo_ink,
            )
        else:
            ET.SubElement(
                group,
                "ellipse",
                cx=str(cx),
                cy=str(cy),
                rx=str(width / 2),
                ry=str(height / 2),
                fill="#ffffff",
                stroke=pseudo_ink,
            )
        if node.name:
            ET.SubElement(
                group,
                "text",
                x=str(cx),
                y=str(y + height + 20),
                **{"text-anchor": "middle", "font-family": style.font_family, "font-size": "10", "fill": label_color},
            ).text = node.name
    elif node.object_type == "Text":
        if node.legend_entries:
            ET.SubElement(
                group,
                "rect",
                x=str(x),
                y=str(y),
                width=str(width),
                height=str(height),
                rx="3",
                fill=node.legend_background_color or "#e2e0dd",
                stroke="#ffffff",
            )
            color = node.legend_text_color or "#003060"
            ET.SubElement(
                group,
                "text",
                x=str(x + 20),
                y=str(y + 19),
                **{
                    "font-family": style.font_family,
                    "font-size": "16",
                    "font-weight": "bold",
                    "fill": color,
                    "textLength": str(max(20, width - 40)),
                    "lengthAdjust": "spacingAndGlyphs",
                },
            ).text = node.name or node.legend_title
            for index, (label, swatch_color) in enumerate(node.legend_entries):
                row_y = y + 37 + index * 17
                ET.SubElement(
                    group, "line", x1=str(x + 10), x2=str(x + 26), y1=str(row_y), y2=str(row_y), stroke=swatch_color
                )
                ET.SubElement(
                    group,
                    "text",
                    x=str(x + 31),
                    y=str(row_y + 4),
                    **{"font-family": style.font_family, "font-size": "10", "fill": color},
                ).text = label
        elif node.name:
            ET.SubElement(
                group,
                "text",
                x=str(x + 10),
                y=str(y + 13),
                **{"font-family": style.font_family, "font-size": "10", "fill": label_color},
            ).text = node.name
    else:
        ET.SubElement(
            group, "rect", x=str(x), y=str(y), width=str(width), height=str(height), rx="20", fill=fill, stroke=border
        )
        for index, line in enumerate((node.name or "").splitlines()):
            ET.SubElement(
                group,
                "text",
                x=str(x + width / 2),
                y=str(y + 13 + index * 13),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "font-weight": "bold",
                    "fill": label_color,
                },
            ).text = line
        if node.note_text and node.style.extra.get("Notes") not in (None, "0"):
            ET.SubElement(group, "line", x1=str(x), x2=str(x + width), y1=str(y + 21), y2=str(y + 21), stroke=border)
            raw = unescape(re.sub(r"<[^>]*>", "", node.note_text)).strip()
            max_chars = max(8, int((width - 16) / 4))
            lines = textwrap.wrap(raw, width=max_chars)
            max_lines = max(1, int((height - 48) / 13) + 1)
            if len(lines) > max_lines:
                lines = lines[:max_lines]
                lines[-1] = lines[-1].rstrip(". ") + "…"
            for index, line in enumerate(lines[:max_lines]):
                ET.SubElement(
                    group,
                    "text",
                    x=str(x + 10),
                    y=str(y + 48 + index * 13),
                    **{"font-family": style.font_family, "font-size": "10", "fill": _node_font(node, style, "#808080")},
                ).text = line


def _render_activity_node(parent: ET.Element, node: NativeDiagramNode, style) -> None:
    """Render the UML activity symbols used by EA's P4 diagrams."""
    x, y, width, height = _ea_to_svg(node)
    activity_border = "#808080" if node.object_type in ("Activity", "StateNode") else "#9a8484"
    border = _node_border(node, style, activity_border if style.respect_ea_colors else style.node_border_color)
    text_color = _node_font(node, style, "#000000" if style.respect_ea_colors else style.node_border_color)
    fill = _node_background(node, style)
    group = ET.SubElement(parent, "g", **{"class": "node-activity", "data-object-id": str(node.object_id)})
    kind = node.object_type
    if kind == "Text":
        if node.legend_title:
            ET.SubElement(
                group,
                "text",
                x=str(x + 10),
                y=str(y + 25),
                **{"font-family": style.font_family, "font-size": "16", "font-weight": "bold", "fill": text_color},
            ).text = node.legend_title
        for index, (label, color) in enumerate(node.legend_entries):
            row_y = y + 40 + index * 19
            ET.SubElement(group, "rect", x=str(x + 1), y=str(row_y), width="17", height="17", fill=color, stroke=border)
            ET.SubElement(
                group,
                "text",
                x=str(x + 22),
                y=str(row_y + 12),
                **{"font-family": style.font_family, "font-size": "10", "fill": text_color},
            ).text = label
        return
    if kind in ("Activity", "Action"):
        if style.ea_detail_nodes and style.respect_ea_colors:
            # EA rounds the drop shadow to the same corner radius as the body.
            ET.SubElement(
                group,
                "rect",
                x=str(x + 3),
                y=str(y + 3),
                width=str(width),
                height=str(height),
                rx="13" if kind == "Activity" else "11",
                fill="#bababa",
                stroke="none",
                **{"class": "ea-node-shadow"},
            )
        ET.SubElement(
            group,
            "rect",
            x=str(x),
            y=str(y),
            width=str(width),
            height=str(height),
            rx="13" if kind == "Activity" else "11",
            fill=_theme_fill_paint(fill, style),
            stroke=border,
        )
        if kind == "Action" and width >= 24 and height >= 26:
            right, bottom = x + width, y + height
            icon = (
                f"M {right - 11},{bottom - 20} L {right - 11},{bottom - 5} "
                f"M {right - 7},{bottom - 5} L {right - 7},{bottom - 13} "
                f"L {right - 15},{bottom - 13} L {right - 15},{bottom - 5}"
            )
            ET.SubElement(group, "path", d=icon, fill="none", stroke=border)
    elif kind == "Artifact":
        # KD-24: EA draws artifacts as a rectangle with a folded top-right
        # corner (dog-ear) and a «artifact» stereotype above the box.
        fold = min(14.0, width / 3, height / 3)
        if style.ea_detail_nodes and style.respect_ea_colors:
            ET.SubElement(
                group,
                "rect",
                x=str(x + 3),
                y=str(y + 3),
                width=str(width),
                height=str(height),
                fill="#bababa",
                stroke="none",
                **{"class": "ea-node-shadow"},
            )
        ET.SubElement(
            group,
            "path",
            d=(
                f"M {x},{y} L {x + width - fold},{y} L {x + width},{y + fold} "
                f"L {x + width},{y + height} L {x},{y + height} Z"
            ),
            fill=_theme_fill_paint(fill, style),
            stroke=border,
        )
        ET.SubElement(
            group,
            "polygon",
            points=f"{x + width - fold},{y} {x + width - fold},{y + fold} {x + width},{y + fold}",
            fill=fill,
            stroke=border,
        )
        ET.SubElement(
            group,
            "text",
            x=str(x + width / 2),
            y=str(y - 4),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "9",
                "font-style": "italic",
                "fill": text_color,
            },
        ).text = f"«{(node.stereotype or 'artifact').lower()}»"
    elif kind in ("Decision", "MergeNode"):
        cx, cy = x + width / 2, y + height / 2
        ET.SubElement(
            group, "polygon", points=f"{cx},{y} {x + width},{cy} {cx},{y + height} {x},{cy}", fill=fill, stroke=border
        )
    elif kind == "StateNode":
        cx, cy = x + width / 2, y + height / 2
        initial = node.ntype != 101
        ET.SubElement(
            group,
            "ellipse",
            cx=str(cx),
            cy=str(cy),
            rx=str(width / 2),
            ry=str(height / 2),
            fill=border if initial else fill,
            stroke=border,
        )
        if not initial:
            ET.SubElement(group, "ellipse", cx=str(cx), cy=str(cy), rx="4", ry="4", fill=border)
    elif kind in ("Synchronization", "ForkNode", "JoinNode"):
        ET.SubElement(
            group, "rect", x=str(x), y=str(y), width=str(width), height=str(height), fill=border, stroke=border
        )
    elif kind == "ActionPin":
        ET.SubElement(group, "rect", x=str(x), y=str(y), width=str(width), height=str(height), fill=fill, stroke=border)
    else:
        _render_class_node(parent, node, style)
        parent.remove(group)
        return

    if not node.name:
        return
    if kind in ("Decision", "MergeNode"):
        label_style = node.style.extra.get("LBL", "")
        saved = dict(re.findall(r"(?:^|:)(CX|CY|OX|OY)=(-?\d+)", label_style))
        if style.ea_detail_nodes and kind == "Decision" and all(key in saved for key in ("CX", "CY", "OX", "OY")):
            # LBL's OX/OY is the label box's top-left offset from the
            # diamond's top-left; CX/CY is that box's stored size.
            label_x = x + int(saved["OX"])
            label_y = y + int(saved["OY"])
            label_width = int(saved["CX"])
            for index, line in enumerate(_wrap_ea_text(node.name, label_width + 3, 10)):
                ET.SubElement(
                    group,
                    "text",
                    x=str(label_x + (label_width - _ea_text_width(line, 10)) / 2),
                    y=str(label_y + 10 + index * 13),
                    **{"font-family": style.font_family, "font-size": "10", "fill": text_color},
                ).text = line
            return
        lines = textwrap.wrap(node.name, width=23)
        for index, line in enumerate(lines):
            ET.SubElement(
                group,
                "text",
                x=str(x - 5),
                y=str(y + height / 2 + (index - (len(lines) - 1) / 2) * 12 + 3),
                **{"text-anchor": "end", "font-family": style.font_family, "font-size": "10", "fill": text_color},
            ).text = line
        return
    if kind not in ("Activity", "Action", "Artifact"):
        return
    raw_lines = re.split(r"\r?\n", node.name)
    lines = [part for line in raw_lines for part in _wrap_ea_text(line, width - 20, 10)]
    line_height = 13
    if kind == "Artifact":
        start = y + height / 2 - (len(lines) - 1) * line_height / 2 + 4
    else:
        start = y + 16
    for index, line in enumerate(lines):
        ET.SubElement(
            group,
            "text",
            x=str(x + width / 2),
            y=str(start + index * line_height),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "10",
                "font-weight": "bold",
                "fill": text_color,
            },
        ).text = line


def _render_connector(
    parent: ET.Element,
    conn: NativeDiagramConnector,
    node_map: Dict[int, NativeDiagramNode],
    style,
    show_stereotype: bool = True,
    show_element_stereotypes: bool = True,
    lateral_offset: Optional[float] = None,
) -> None:
    """Render a single connector with appropriate routing and arrowhead."""
    src = node_map.get(conn.source_object_id)
    tgt = node_map.get(conn.target_object_id)
    if src is None or tgt is None:
        return

    g = ET.SubElement(parent, "g", **{"class": "connector", "data-connector-id": str(conn.connector_id)})

    geo = conn.geometry
    wpts = _waypoints_svg(conn)
    stale_bend = False
    if (
        conn.connector_type in ("ControlFlow", "ObjectFlow")
        and geo.edge_style == 4
        and len(wpts) == 2
        and abs(wpts[0][0] - wpts[1][0]) <= 1
    ):
        source_centre = _node_center(src)
        target_centre = _node_center(tgt)
        route_y = source_centre[1]
        if (
            abs(route_y - target_centre[1]) <= 5
            and min(wpts[0][1], wpts[1][1]) < route_y < max(wpts[0][1], wpts[1][1])
            and max(abs(point[1] - route_y) for point in wpts) < 35
        ):
            # EA ignores a short saved vertical detour when both endpoints
            # still lie on one horizontal activity-flow route.
            wpts = []
    if (
        len(wpts) == 1
        and geo.edge_style == 1
        and conn.connector_type == "Generalization"
        and max(src.rect_left, tgt.rect_left) <= min(src.rect_right, tgt.rect_right)
    ):
        wpts = []
    if len(wpts) == 1 and conn.connector_type in ("Abstraction", "Generalization", "Realisation"):
        sx, sy, sw, sh = _ea_to_svg(src)
        tx, ty, tw, th = _ea_to_svg(tgt)
        left, right = min(sx, tx), max(sx + sw, tx + tw)
        top, bottom = min(sy, ty), max(sy + sh, ty + th)
        bx, by = wpts[0]
        if max(left - bx, bx - right, top - by, by - bottom) > 75:
            # EA can retain an old bend after the classes are moved. It then
            # exports an automatic route and ignores that lone Path point.
            wpts = []
            stale_bend = True
    p1, p2 = _edge_points(src, tgt, geo.source_x, geo.source_y, geo.end_x, geo.end_y, wpts)
    if wpts and geo.edge_style in (1, 3, 4):
        p1 = _bend_edge_point(src, wpts[0]) or p1
        p2 = _bend_edge_point(tgt, wpts[-1]) or p2
    p1 = _feature_anchor(src, conn.source_feature_guid, conn.source_feature_side, _node_center(tgt)) or p1
    p2 = _feature_anchor(tgt, conn.target_feature_guid, conn.target_feature_side, _node_center(src)) or p2
    source_x, source_y, source_width, source_height = _ea_to_svg(src)
    target_x, target_y, target_width, target_height = _ea_to_svg(tgt)
    horizontally_separate = source_x + source_width <= target_x or target_x + target_width <= source_x
    implicit_property = (
        conn.connector_type == "Association"
        and not wpts
        and not conn.source_feature_guid
        and not conn.target_feature_guid
        and bool(conn.target_role)
        and horizontally_separate
        and max(source_y, target_y) <= min(source_y + source_height, target_y + target_height)
        and all(
            offset is None
            for offset in (
                geo.source_x,
                geo.source_y,
                geo.end_x,
                geo.end_y,
            )
        )
    )
    if implicit_property:
        # Some EA property associations do not carry LFSP.  Their role names
        # still identify the source attribute, and EA attaches at that row.
        matches = [attr for attr in src.attributes if attr.name == conn.target_role]
        if matches:
            p1 = _feature_anchor(src, matches[0].ea_guid, "R", _node_center(tgt)) or p1
            target_rows = _ea_attribute_rows(tgt)
            if target_rows:
                tx, ty, tw, _ = _ea_to_svg(tgt)
                p2 = (tx if _node_center(src)[0] < tx + tw / 2 else tx + tw, ty + target_rows[0][1] - 4)
    if (
        conn.source_feature_guid
        and not conn.target_feature_guid
        and geo.end_x not in (None, 0)
        and p1[1] < _ea_to_svg(tgt)[1]
    ):
        # For a property link approaching a class from above, EA uses the
        # target's top edge and its saved horizontal endpoint displacement.
        tx, ty, tw, _ = _ea_to_svg(tgt)
        p2 = (min(max(tx + 3, _node_center(tgt)[0] - geo.end_x - 3), tx + tw - 3), ty)
    if src.object_type in ("Decision", "MergeNode"):
        p1 = _diamond_anchor(src, wpts[0] if wpts else _node_center(tgt))
    if tgt.object_type in ("Decision", "MergeNode"):
        p2 = _diamond_anchor(tgt, wpts[-1] if wpts else _node_center(src))

    ctype = conn.connector_type or "Association"
    is_note_link = ctype == "NoteLink"
    is_generalisation = ctype == "Generalization"
    is_aggregation = ctype in ("Aggregation", "Composition")
    sx, sy, sw, sh = _ea_to_svg(src)
    tx, ty, tw, th = _ea_to_svg(tgt)
    if src.object_type == "MergeNode" and tgt.object_type == "Synchronization":
        diamond_x = sx + sw / 2
        if tx <= diamond_x <= tx + tw and ty >= sy + sh:
            p1 = (diamond_x, sy + sh)
            p2 = (diamond_x, ty)

    corner_clipped_diagonal = False
    if ctype == "StateFlow" and not wpts and src.object_type == "State":
        scx, scy = _node_center(src)
        tcx, tcy = _node_center(tgt)
        dx, dy = tcx - scx, tcy - scy
        if tgt.object_type == "StateNode" and abs(dx) > 140:
            # EA routes transitions into a final node from the visible state
            # boundary. The saved SX/SY can instead point to a stale location
            # in the middle of that state.
            p1 = _clip_to_rect(scx, scy, sw, sh, dx, dy)
        elif (
            tgt.object_type == "State"
            and src.note_text
            and tgt.note_text
            and abs(dx) > 80
            and abs(dy) > 70
            and geo.edge_style in (1, 2, 4)
        ):
            # For diagonal leaf-state transitions EA chooses the corners
            # facing the other state, rather than the stored centre offsets.
            p1 = _clip_to_rect(scx, scy, sw, sh, dx, dy)
            p2 = _clip_to_rect(tcx, tcy, tw, th, -dx, -dy)
            if geo.edge_style == 1 and dx < 0 and dy < 0:
                # EA's automatic upward-left route leaves the top of the
                # lower state and enters the right of the upper state.
                p1 = (sx + sw / 3, sy)
                p2 = (tx + tw, ty + th * 0.75)
            elif geo.edge_style == 4 and dx < 0 and dy > 0:
                # Direct down-left transitions attach near opposite rounded
                # corners of the two state boxes.
                p1 = (sx, sy + sh - 8)
                p2 = (tx + tw * 0.63, ty)
            elif geo.edge_style == 2 and dx > 0 and dy < 0:
                # EA's upward-right orthogonal mode clips this diagonal at
                # the upper-right and lower-left rounded corners.
                p1 = (sx + sw, sy + 13)
                p2 = (tx + tw * 0.17, ty + th)
                corner_clipped_diagonal = True

    # A feature link must retain its attribute endpoint even when EA's edge
    # mode would otherwise allow a centre-to-centre straight route.
    implicit_property = implicit_property and any(attr.name == conn.target_role for attr in src.attributes)
    straight = (
        None
        if conn.source_feature_guid or conn.target_feature_guid or implicit_property
        else _ea_straight_route(src, tgt, conn, wpts)
    )
    contained_flow = _ea_contained_flow_route(src, tgt, conn, wpts) if style.ea_detail_nodes else None
    same_bounds = _ea_to_svg(src) == _ea_to_svg(tgt) and src.object_id != tgt.object_id
    if contained_flow is not None:
        all_pts = contained_flow
    elif (
        ctype == "Association"
        and geo.edge_style == 1
        and not wpts
        and conn.source_role
        and conn.target_role
        and (geo.source_y or 0) > 0
        and (geo.end_y or 0) > 0
        and tx - (sx + sw) > sw
        and sy - (ty + th) > 30
    ):
        # EA's automatic route for two named association ends uses the open
        # corridor above a remote, upper-right target.
        route_x = sx + sw - min(20, sw / 8)
        route_y = ty + min(45, th / 2)
        all_pts = [(route_x, sy), (route_x, route_y), (tx, route_y)]
    elif (
        stale_bend
        and max(sh, th) < 1.6 * min(sh, th)
        and max(sy, ty) <= min(sy + sh, ty + th)
        and (sx + sw <= tx or tx + tw <= sx)
    ):
        y = min(max((sy + sh / 2 + ty + th / 2) / 2, max(sy, ty)), min(sy + sh, ty + th))
        all_pts = [(sx + sw, y), (tx, y)] if sx < tx else [(sx, y), (tx + tw, y)]
    elif stale_bend and geo.edge_style == 4 and (sy + sh <= ty or ty + th <= sy):
        source_x = sx + sw if tx > sx else sx
        target_y = ty if sy < ty else ty + th
        target_x = tx + tw / 2
        source_y = sy + sh / 2
        all_pts = [(source_x, source_y), (target_x, source_y), (target_x, target_y)]
    elif same_bounds and not wpts:
        # Distinct elements can be superimposed in an EA diagram. Their
        # connector must remain visible instead of collapsing to a point.
        x, y, width, height = _ea_to_svg(src)
        all_pts = [(x + width / 2, y + height / 2), (x + width / 2 + 3, y + height + 25)]
    elif straight is not None:
        all_pts = straight
    elif (
        ctype == "Association"
        and geo.edge_style == 3
        and not wpts
        and tx > sx + sw
        and ty > sy + sh
        and (geo.source_x or 0) < -0.35 * sw
        and (geo.end_x or 0) < -0.35 * tw
    ):
        # EA's rectangular route leaves the bottom of the upper-left class,
        # then enters the lower-right class on its left edge. The saved SX/EX
        # values identify the sides, but are not the final route coordinates.
        route_y = min(max(ty + th / 2 - (geo.end_y or 0) - 2, ty), ty + th)
        source_mid_x = sx + sw / 2
        all_pts = [(source_mid_x, sy + sh), (source_mid_x, route_y), (tx, route_y)]
    elif (
        geo.edge_style == 3
        and conn.connector_type == "Association"
        and not wpts
        and max(sh, th) >= 2 * min(sh, th)
        and (sy + sh <= ty or ty + th <= sy)
        and not conn.source_feature_guid
        and not conn.target_feature_guid
    ):
        overlap = max(0, min(sx + sw, tx + tw) - max(sx, tx))
        blend = 0.35 if overlap < 0.5 * min(sw, tw) else 1.0
        source_x = sx + sw / 2 + (p1[0] - sx - sw / 2) * blend
        target_x = tx + tw / 2 + (p2[0] - tx - tw / 2) * blend
        all_pts = [(source_x, sy + sh), (target_x, ty)] if sy < ty else [(source_x, sy), (target_x, ty + th)]
    elif (
        geo.edge_style == 4
        and ctype != "StateFlow"
        and not wpts
        and not conn.source_feature_guid
        and not conn.target_feature_guid
        and abs(p1[0] - p2[0]) > 150
        and abs(p1[1] - p2[1]) > 80
    ):
        # EA's orthogonal edge mode adds elbows even when Path is empty.
        middle_x = (p1[0] + p2[0]) / 2
        all_pts = [p1, (middle_x, p1[1]), (middle_x, p2[1]), p2]
    elif (
        ctype == "StateFlow"
        and geo.edge_style == 2
        and not wpts
        and conn.style.mode != 10
        and not conn.source_feature_guid
        and not conn.target_feature_guid
        and not corner_clipped_diagonal
        and abs(p1[1] - p2[1]) > 40
        and (
            (abs(p1[0] - p2[0]) > 150 and abs(p1[1] - p2[1]) > 80)
            or (abs(p1[0] - p2[0]) > 60 and abs(p1[1] - p2[1]) > 0.6 * abs(p1[0] - p2[0]))
        )
    ):
        # Stored EDGE=2 with an empty Path still renders as an orthogonal
        # elbow route in EA, for StateFlow transitions included.  EA keeps a
        # straight route when facing anchors take a shallow chord or the leg
        # leaves a rounded top/bottom edge; pseudo-state targets are entered
        # along their centre column and steep facing pairs cross in between.
        orthogonal_facing = (p1[0] <= p2[0] and abs(p1[0] - (sx + sw)) < 4 and abs(p2[0] - tx) < 4) or (
            p1[0] >= p2[0] and abs(p1[0] - sx) < 4 and abs(p2[0] - (tx + tw)) < 4
        )
        # A stale center clip can park p1 on a top/bottom edge even though
        # the saved SX/SY anchor (which the endpoint override will restore)
        # clearly sits on a left/right border; that link still takes an elbow.
        saved_source_anchor = _stateflow_anchor_endpoint(src, geo.source_x, geo.source_y)
        side_anchor = saved_source_anchor is not None and (
            abs(saved_source_anchor[0] - sx) < 4 or abs(saved_source_anchor[0] - (sx + sw)) < 4
        )
        if (
            (abs(p1[1] - sy) < 4 or abs(p1[1] - (sy + sh)) < 4)
            and not side_anchor
            or (orthogonal_facing and abs(p1[1] - p2[1]) <= 0.6 * abs(p1[0] - p2[0]))
        ):
            all_pts = [p1] + wpts + [p2]
        elif tgt.object_type == "StateNode":
            # EA reaches a pseudo-state along its centre column.
            all_pts = [p1, (p2[0], p1[1]), p2]
        elif orthogonal_facing:
            # Facing anchors on a steep chord cross over in the column
            # between the boxes, unless the target anchor sits on a
            # top/bottom edge and the route can turn in the source column.
            if abs(p2[1] - ty) < 4 or abs(p2[1] - (ty + th)) < 4:
                all_pts = [p1, (p1[0], p2[1]), p2]
            else:
                middle_x = (p1[0] + p2[0]) / 2
                all_pts = [p1, (middle_x, p1[1]), (middle_x, p2[1]), p2]
        elif abs(p1[0] - sx) < 4 or abs(p1[0] - (sx + sw)) < 4 or abs(p1[0] - p2[0]) >= abs(p1[1] - p2[1]):
            all_pts = [p1, (p2[0], p1[1]), p2]
        else:
            all_pts = [p1, (p1[0], p2[1]), p2]
    else:
        all_pts = [p1] + wpts + [p2]
    if ctype == "StateFlow" and not wpts:
        src_anchor = _stateflow_anchor_endpoint(src, geo.source_x, geo.source_y)
        tgt_anchor = _stateflow_anchor_endpoint(tgt, geo.end_x, geo.end_y)
        if src_anchor is not None or tgt_anchor is not None:
            # Saved anchors beat the centre-chord heuristics (including the
            # >140px and diagonal-leaf fallbacks above) wherever the staleness
            # guard confirms the anchor still sits on the element border.
            original_points = list(all_pts)
            if src_anchor is not None:
                all_pts[0] = src_anchor
            if tgt_anchor is not None:
                all_pts[-1] = tgt_anchor
            if len(all_pts) in (3, 4):
                # An elbow route must stay axis-aligned after the endpoints
                # jump to the saved anchors: re-snap the bend to the column
                # or row it shares with the replaced endpoint.
                horizontal_first = original_points[0][1] == original_points[1][1]
                if len(all_pts) == 3:
                    all_pts[1] = (
                        (all_pts[-1][0], all_pts[0][1]) if horizontal_first else (all_pts[0][0], all_pts[-1][1])
                    )
                elif horizontal_first:
                    all_pts[1] = (all_pts[1][0], all_pts[0][1])
                    all_pts[-2] = (all_pts[-2][0], all_pts[-1][1])
                else:
                    all_pts[1] = (all_pts[0][0], all_pts[1][1])
                    all_pts[-2] = (all_pts[-1][0], all_pts[-2][1])
    if lateral_offset:
        # Rigidly shift the whole polyline across the chord so coincident
        # zero-waypoint links (and the labels riding on them) separate.
        chord_dx = all_pts[-1][0] - all_pts[0][0]
        chord_dy = all_pts[-1][1] - all_pts[0][1]
        chord_length = math.hypot(chord_dx, chord_dy) or 1
        shift_x = -chord_dy / chord_length * lateral_offset
        shift_y = chord_dx / chord_length * lateral_offset
        all_pts = [(px + shift_x, py + shift_y) for px, py in all_pts]
    p1, p2 = all_pts[0], all_pts[-1]
    curved_state_control_y: Optional[float] = None
    if ctype == "StateFlow" and conn.style.mode == 10 and src.object_type == "State" and tgt.object_type == "State":
        sx, sy, sw, _ = _ea_to_svg(src)
        tx, ty, tw, _ = _ea_to_svg(tgt)
        # The saved waypoint says which side of the states the arc traverses.
        # EDGE alone is insufficient: both upper and lower CQL2 arcs use 2/4.
        top_arc = (wpts[0][1] < sy + sh / 2) if wpts else geo.edge_style == 2
        row = 12 if top_arc else 46
        p1 = (sx + sw if _node_center(src)[0] < _node_center(tgt)[0] else sx, sy + row)
        p2 = (tx if _node_center(src)[0] < _node_center(tgt)[0] else tx + tw, ty + row)
        dx = p2[0] - p1[0]
        control_y = (p1[1] + p2[1]) / 2 + (-18 if top_arc else 10)
        curved_state_control_y = control_y
        d = f"M {p1[0]},{p1[1]} C {p1[0] + dx * 0.28},{control_y} {p1[0] + dx * 0.72},{control_y} {p2[0]},{p2[1]}"
        all_pts = [p1, p2]
    else:
        d = "M " + " L ".join(f"{px},{py}" for px, py in all_pts)

    # Effective saved colour (placement Color, then t_connector.LineColor) is
    # painted before the palette and before the inferred StateFlow fallbacks.
    saved_stroke = _connector_saved_color(conn) if style.respect_ea_colors else None
    stroke = saved_stroke or (
        ("#658a99" if style.respect_ea_colors else style.connector_note_color)
        if is_note_link
        else style.control_flow_color
        if ctype == "ControlFlow" and style.control_flow_color
        else style.connector_color
    )
    if ctype == "InformationFlow" and style.information_flow_color and saved_stroke is None:
        stroke = style.information_flow_color
    if ctype == "ObjectFlow" and style.control_flow_color and saved_stroke is None:
        stroke = style.control_flow_color
    if ctype == "StateFlow" and style.ea_detail_nodes and style.respect_ea_colors and saved_stroke is None:
        if conn.transition_event == "TaskAdminActionEnum.CANCEL":
            stroke = "#ff4500"
        elif (conn.transition_event or "").startswith("TaskAdminActionEnum."):
            stroke = "#ff0000"
        else:
            stroke = "#69738c"
    if (
        style.ea_detail_nodes
        and style.respect_ea_colors
        and saved_stroke is None
        and ctype
        in (
            "Association",
            "Aggregation",
            "Composition",
            "Generalization",
            "Dependency",
            "Abstraction",
            "Realisation",
            "Usage",
        )
    ):
        stroke = "#69738c"
    # Pre-change stroke value (placement colour and legacy inferences only, no
    # t_connector.LineColor): decides the StateFlow base marker so a retained
    # global colour recolours that base instead of re-picking it.
    legacy_stroke = (_colorref_to_css(conn.style.color) if style.respect_ea_colors else None) or (
        style.connector_note_color
        if is_note_link
        else style.control_flow_color
        if ctype == "ControlFlow" and style.control_flow_color
        else style.connector_color
    )
    if ctype == "StateFlow" and style.ea_detail_nodes and style.respect_ea_colors and conn.style.color < 0:
        if conn.transition_event == "TaskAdminActionEnum.CANCEL":
            legacy_stroke = "#ff4500"
        elif (conn.transition_event or "").startswith("TaskAdminActionEnum."):
            legacy_stroke = "#ff0000"
        else:
            legacy_stroke = "#69738c"
    stroke_w = str(max(conn.style.line_width, 1))

    path_attrs: Dict[str, str] = {
        "d": d,
        "fill": "none",
        "stroke": stroke,
        "stroke-width": stroke_w,
    }
    if is_note_link:
        path_attrs["stroke-dasharray"] = "4,3"
    elif ctype in ("Usage", "Dependency", "Abstraction", "Realisation"):
        path_attrs["stroke-dasharray"] = "5,3"
    elif ctype == "InformationFlow" and style.ea_detail_nodes:
        path_attrs["stroke-dasharray"] = "6,3"

    def navigable(setting: Optional[str], default: bool) -> bool:
        if setting == "Navigable":
            return True
        if setting == "Non-Navigable":
            return False
        return default

    source_arrow = navigable(conn.source_navigability, conn.direction in ("Destination -> Source", "Bi-Directional"))
    target_arrow = navigable(conn.target_navigability, conn.direction in ("Source -> Destination", "Bi-Directional"))
    if is_generalisation or ctype == "Realisation":
        path_attrs["marker-end"] = "url(#arrow-generalization)"
    elif is_aggregation or conn.source_is_aggregate or conn.target_is_aggregate:
        if conn.source_is_aggregate:
            kind = "filled" if conn.source_is_aggregate == 2 else "open"
            path_attrs["marker-start"] = f"url(#diamond-{kind}-start)"
        if conn.target_is_aggregate or is_aggregation and not conn.source_is_aggregate:
            kind = "filled" if conn.target_is_aggregate == 2 or ctype == "Composition" else "open"
            path_attrs["marker-end"] = f"url(#diamond-{kind}-end)"
        # EA exports diamond links with a plain line at the opposite end
        # (26/26 diamond groups across the reference exports), even when the
        # role style says Navigable; no navigability arrow is added there.
    elif ctype == "ControlFlow" and style.ea_detail_nodes:
        path_attrs["marker-end"] = "url(#arrow-control)"
    elif ctype == "InformationFlow" and style.ea_detail_nodes:
        path_attrs["marker-end"] = "url(#arrow-information)"
    elif ctype == "ObjectFlow" and style.ea_detail_nodes:
        path_attrs["marker-end"] = "url(#arrow-information)"
    elif ctype == "StateFlow" and style.ea_detail_nodes:
        path_attrs["marker-end"] = (
            "url(#arrow-state-action)"
            if legacy_stroke == "#ff0000"
            else "url(#arrow-state-cancel)"
            if legacy_stroke == "#ff4500"
            else "url(#arrow-state)"
        )
    elif ctype in ("Usage", "Dependency", "Abstraction", "StateFlow", "ControlFlow", "InformationFlow"):
        path_attrs["marker-end"] = "url(#arrow-open)"
    elif not is_note_link:
        if ctype in ("Association", "Aggregation", "Composition"):
            if source_arrow:
                path_attrs["marker-start"] = "url(#arrow-open-start)"
            if target_arrow:
                path_attrs["marker-end"] = "url(#arrow-open)"
        elif conn.direction == "Source -> Destination":
            path_attrs["marker-end"] = "url(#arrow-open)"
        elif conn.direction == "Destination -> Source":
            path_attrs["marker-start"] = "url(#arrow-open-start)"
        elif conn.direction == "Bi-Directional":
            path_attrs["marker-start"] = "url(#arrow-open-start)"
            path_attrs["marker-end"] = "url(#arrow-open)"

    # Explicitly coloured connectors reference a recoloured clone of their
    # chosen base marker, so the arrowhead matches the painted line.  The
    # clone itself materialises in _append_used_color_defs from this URL.
    if saved_stroke:
        clone_suffix = saved_stroke[1:].lower()
        for marker_key in ("marker-start", "marker-end"):
            url = path_attrs.get(marker_key)
            if url and url.startswith("url(#") and url.endswith(")"):
                path_attrs[marker_key] = f"url(#{url[len('url(#') : -1]}-{clone_suffix})"

    ET.SubElement(g, "path", **path_attrs)
    detail_label_color = "#595959" if style.ea_detail_nodes and style.respect_ea_colors else style.node_border_color

    def slot_fill(slot_name: str, fallback: str) -> str:
        """Honour a saved label-slot CLR (``geometry.labels[slot].color >= 0``)."""
        slot = geo.labels.get(slot_name)
        if style.respect_ea_colors and slot is not None and slot.color >= 0:
            return _colorref_to_css(slot.color, fallback)
        return fallback

    if style.ea_detail_nodes and ctype == "InformationFlow" and conn.stereotype == "OperationalExchange":
        midpoint = _polyline_midpoint(all_pts)
        slot = geo.labels.get("LMT")
        if slot is None or not slot.hidden:
            lines = _ea_information_flow_lines(conn, show_element_stereotypes)
            # Named exchanges remain centred on their route. EA's saved X
            # adjustment is useful for unnamed conveyed lists, but named
            # exchanges can carry a stale cached-label adjustment.
            label_x = midpoint[0] + (slot.ox if slot and not conn.name else 0)
            baseline = midpoint[1] + (slot.oy - 4 if slot else -7)
            for index, line in enumerate(lines):
                caption = ET.SubElement(
                    g,
                    "text",
                    x=str(label_x),
                    y=str(baseline + 13 * index),
                    **{
                        "text-anchor": "middle",
                        "font-family": style.font_family,
                        "font-size": "10",
                        "fill": slot_fill("LMT", detail_label_color),
                    },
                )
                caption.text = line
                rotation = _slot_rotation_transform(slot, label_x, baseline + 13 * index)
                if rotation:
                    caption.set("transform", rotation)
        label = conn.bottom_mid_label
        slot = geo.labels.get("LMB")
        semantic_stereotype = conn.stereotype and label == f"«{conn.stereotype}»"
        if label and (show_stereotype or not semantic_stereotype) and (slot is None or not slot.hidden):
            ET.SubElement(
                g,
                "text",
                x=str(midpoint[0] + (slot.ox if slot else 0)),
                y=str(midpoint[1] + 13 + (slot.oy if slot else 0)),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": slot_fill("LMB", detail_label_color),
                },
            ).text = label
    elif style.ea_detail_nodes and ctype == "InformationFlow":
        midpoint = _polyline_midpoint(all_pts)
        for label, slot_name, offset in ((conn.top_mid_label, "LMT", -7), (conn.bottom_mid_label, "LMB", 13)):
            if not show_stereotype and slot_name == "LMB" and conn.stereotype and label == f"«{conn.stereotype}»":
                continue
            if label:
                ET.SubElement(
                    g,
                    "text",
                    x=str(midpoint[0]),
                    y=str(midpoint[1] + offset),
                    **{
                        "text-anchor": "middle",
                        "font-family": style.font_family,
                        "font-size": "10",
                        "fill": slot_fill(slot_name, detail_label_color),
                    },
                ).text = label
    elif (
        style.ea_detail_nodes
        and ctype in ("ControlFlow", "ObjectFlow")
        and conn.name in ("Yes", "No")
        and src.object_type == "Decision"
    ):
        # Branch guards belong to the decision they leave.  EA places them
        # beside the first segment, including ObjectFlow branches.
        first, next_point = all_pts[:2]
        dx, dy = next_point[0] - first[0], next_point[1] - first[1]
        _, source_y, source_w, source_h = _ea_to_svg(src)
        if abs(dx) > abs(dy):
            label_x = src.rect_right + 8 if dx > 0 else src.rect_left - _ea_text_width(conn.name, 10) - 6
            label_y = source_y + source_h - 3
        else:
            saved = conn.geometry.labels.get("LRT")
            label_x = src.rect_left + (saved.ox if saved else source_w / 2) - 6
            label_y = source_y + source_h + 14
        ET.SubElement(
            g,
            "text",
            x=str(label_x),
            y=str(label_y),
            **{"font-family": style.font_family, "font-size": "10", "fill": slot_fill("LMT", detail_label_color)},
        ).text = conn.name
    elif style.ea_detail_nodes and ctype == "ControlFlow" and conn.name:
        if len(all_pts) > 1:
            first, next_point = all_pts[:2]
            decision_label = src.style.extra.get("LBL", "") if src.object_type == "Decision" else ""
            offset = re.search(r"(?:^|:)OY=(-?\d+)", decision_label)
            below_decision = offset and int(offset.group(1)) > sh / 2
            if below_decision and wpts:
                label_x = wpts[0][0] - (8 if wpts[0][0] > first[0] else 0)
                label_y = wpts[0][1] - 6
            else:
                label_x = first[0] + (8 if next_point[0] >= first[0] else -8)
                label_y = first[1] + (-6 if abs(next_point[0] - first[0]) > abs(next_point[1] - first[1]) else 14)
            ET.SubElement(
                g,
                "text",
                x=str(label_x),
                y=str(label_y),
                **{
                    "text-anchor": "middle" if below_decision and wpts else "start",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": slot_fill("LMT", detail_label_color),
                },
            ).text = conn.name

    if ctype == "StateFlow" and (conn.transition_event or conn.name):
        trigger_label = conn.transition_event or conn.name
        label_x, label_y = _polyline_midpoint(all_pts)
        label_position = conn.geometry.labels.get("LMT") if style.ea_detail_nodes else None
        if label_position and not label_position.hidden:
            label_x += label_position.ox - label_position.cx / 2
            if curved_state_control_y is not None:
                # EA labels these arcs along the outer side of the curve.
                label_y = curved_state_control_y + label_position.oy / 2 + 2
            else:
                label_y += label_position.oy - 4
            anchor = "start"
        else:
            label_y -= 8
            anchor = "middle"
        caption = ET.SubElement(
            g,
            "text",
            x=str(label_x),
            y=str(label_y),
            **{
                "text-anchor": anchor,
                "font-family": style.font_family,
                "font-size": "10" if style.ea_detail_nodes else "11",
                "fill": slot_fill("LMT", "#595959" if style.ea_detail_nodes else style.node_border_color),
            },
        )
        caption.text = trigger_label
        rotation = _slot_rotation_transform(label_position, label_x, label_y)
        if rotation:
            caption.set("transform", rotation)

    if (
        style.ea_detail_nodes
        and ctype in ("Abstraction", "Generalization", "Dependency", "Usage")
        and conn.stereotype
        and (show_stereotype or (ctype == "Abstraction" and conn.stereotype in ("Implements", "IsCapableToPerform")))
    ):
        label_position = conn.geometry.labels.get("LMB")
        if label_position is None or not label_position.hidden:
            midpoint = _polyline_midpoint(all_pts)
            label_x, label_y = midpoint[0] + 1, midpoint[1] + 12
            label_width = label_position.cx if label_position else _ea_text_width(f"«{conn.stereotype}»", 10)
            first_dx = all_pts[1][0] - all_pts[0][0]
            first_dy = all_pts[1][1] - all_pts[0][1]
            centered_label = False
            ordinary_dependency = ctype == "Dependency" and not (conn.source_feature_guid or conn.target_feature_guid)
            if ctype == "Generalization" and len(all_pts) > 2 and abs(first_dy) > 2 * abs(first_dx):
                # EA labels the first vertical trunk of a routed generalization.
                label_x = all_pts[0][0] + 3
                label_y = (all_pts[0][1] + all_pts[1][1]) / 2 - 2
            elif ctype == "Dependency" and len(all_pts) > 2 and abs(first_dx) > 2 * abs(first_dy):
                # A routed dependency keeps its label beside the source row.
                label_x = (all_pts[0][0] + all_pts[-1][0]) / 2 - 1
                label_y = all_pts[0][1] + 13
            elif (
                len(all_pts) == 2
                and first_dx != 0
                and (
                    abs(first_dx) > 2 * abs(first_dy)
                    or (
                        ordinary_dependency
                        and abs(first_dy) <= 2 * abs(first_dx)
                        and (label_position is None or (label_position.ox == 0 and label_position.oy == 0))
                    )
                )
            ):
                # Center unadjusted ordinary Dependency diagonals; explicit offsets retain their anchor.
                label_x = midpoint[0] - label_width / 2 + 1
                centered_label = ordinary_dependency
            if centered_label:
                # EA clears connector strokes behind the label, including spaces.
                ET.SubElement(
                    g,
                    "rect",
                    x=str(label_x + (label_position.ox if label_position else 0) - 1),
                    y=str(label_y + (label_position.oy if label_position else 0) - 10),
                    width=str(max(label_width, _ea_text_width(f"«{conn.stereotype}»", 10)) + 2),
                    height="13",
                    fill=style.canvas_bg_color,
                    stroke="none",
                    **{"class": "connector-label-background"},
                )
            caption_x = label_x + (label_position.ox if label_position else 0)
            caption_y = label_y + (label_position.oy if label_position else 0)
            caption = ET.SubElement(
                g,
                "text",
                x=str(caption_x),
                y=str(caption_y),
                **{
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": slot_fill("LMB", detail_label_color),
                },
            )
            caption.text = f"«{conn.stereotype}»"
            rotation = _slot_rotation_transform(label_position, caption_x, caption_y)
            if rotation:
                caption.set("transform", rotation)

    if style.ea_detail_nodes and ctype == "Association":
        midpoint = _polyline_midpoint(all_pts)
        for label, slot_name, offset, slot_required in (
            (conn.name, "LMT", -4, False),
            (f"«{conn.stereotype}»" if conn.stereotype and show_stereotype else None, "LMB", 13, True),
        ):
            slot = conn.geometry.labels.get(slot_name)
            if not label or not label.strip():
                continue
            if slot is not None and slot.hidden:
                continue
            if slot is None and slot_required:
                continue
            ET.SubElement(
                g,
                "text",
                x=str(midpoint[0] + (slot.ox if slot else 0)),
                y=str(midpoint[1] + offset + (slot.oy if slot else 0)),
                **{
                    "text-anchor": "middle",
                    "font-family": style.font_family,
                    "font-size": "10",
                    "fill": slot_fill(slot_name, detail_label_color),
                },
            ).text = label

    association_class = node_map.get(conn.association_class_object_id)
    if association_class is not None:
        link_start = _polyline_midpoint(all_pts)
        cx, cy = _node_center(association_class)
        _, _, width, height = _ea_to_svg(association_class)
        link_end = _clip_to_rect(cx, cy, width, height, link_start[0] - cx, link_start[1] - cy)
        ET.SubElement(
            g,
            "path",
            d=f"M {link_start[0]},{link_start[1]} L {link_end[0]},{link_end[1]}",
            fill="none",
            stroke=style.connector_note_color,
            **{"class": "association-class-link", "stroke-width": "1", "stroke-dasharray": "5,3"},
        )

    if style.ea_detail_nodes and not is_note_link:
        for endpoint, neighbor, role, cardinality, role_slot, card_slot in (
            (p1, all_pts[1], conn.source_role, conn.source_cardinality, "LLT", "LLB"),
            (p2, all_pts[-2], conn.target_role, conn.target_cardinality, "LRT", "LRB"),
        ):
            dx, dy = neighbor[0] - endpoint[0], neighbor[1] - endpoint[1]
            length = math.hypot(dx, dy) or 1
            label_x = endpoint[0] + dx / length * 10
            label_y = endpoint[1] + dy / length * 10
            role_position = conn.geometry.labels.get(role_slot)
            card_position = conn.geometry.labels.get(card_slot)
            horizontal = abs(dx) >= 2 * abs(dy)
            vertical = abs(dy) >= 2 * abs(dx)
            if horizontal or vertical:
                role_text = "+" + role.lstrip("+") if role else ""
                role_width = _ea_text_width(role_text, 10)
                card_width = _ea_text_width(cardinality, 10) if cardinality else 0
                if horizontal:
                    if dx > 0:
                        role_x = endpoint[0] + 3 + (role_position.ox if role_position else 0)
                        card_x = endpoint[0] + 3 + (card_position.ox if card_position else 0)
                    else:
                        role_x = endpoint[0] - role_width - 3 + (role_position.ox if role_position else 0)
                        card_x = endpoint[0] - card_width - 3 + (card_position.ox if card_position else 0)
                    role_y = endpoint[1] - 8 + (role_position.oy if role_position else 0)
                    card_y = endpoint[1] + 15 + (card_position.oy if card_position else 0)
                    if role and cardinality and abs(role_y - card_y) < 9:
                        role_x = card_x + card_width + 7 if dx > 0 else card_x - role_width - 7
                else:
                    baseline = endpoint[1] + (15 if dy > 0 else (-7 if role_slot == "LLT" else -8))
                    side_gap = 3 if role_slot == "LLT" else 8
                    role_x = endpoint[0] - role_width - side_gap + (role_position.ox if role_position else 0)
                    card_x = endpoint[0] + side_gap + (card_position.ox if card_position else 0)
                    role_y = baseline + (role_position.oy if role_position else 0)
                    card_y = baseline + (card_position.oy if card_position else 0)
                if role:
                    lines = _wrap_ea_text(role_text, role_position.cx or 1000, 10) if role_position else [role_text]
                    for index, line in enumerate(lines):
                        centered = (
                            max(0, ((role_position.cx or role_width) - _ea_text_width(line, 10)) / 2) if index else 0
                        )
                        ET.SubElement(
                            g,
                            "text",
                            x=str(role_x + centered),
                            y=str(role_y + 13 * index),
                            **{
                                "font-family": style.font_family,
                                "font-size": "10",
                                "fill": slot_fill(role_slot, detail_label_color),
                            },
                        ).text = line
                if cardinality:
                    ET.SubElement(
                        g,
                        "text",
                        x=str(card_x),
                        y=str(card_y),
                        **{
                            "font-family": style.font_family,
                            "font-size": "10",
                            "fill": slot_fill(card_slot, detail_label_color),
                        },
                    ).text = cardinality
                continue
            if role:
                ET.SubElement(
                    g,
                    "text",
                    x=str(label_x),
                    y=str(label_y - 5),
                    **{
                        "text-anchor": "middle",
                        "font-family": style.font_family,
                        "font-size": "10",
                        "fill": slot_fill(role_slot, detail_label_color),
                    },
                ).text = "+" + role.lstrip("+")
            if cardinality:
                ET.SubElement(
                    g,
                    "text",
                    x=str(label_x),
                    y=str(label_y + 10),
                    **{
                        "text-anchor": "middle",
                        "font-family": style.font_family,
                        "font-size": "10",
                        "fill": slot_fill(card_slot, detail_label_color),
                    },
                ).text = cardinality

    # Compact views label the relation once, near its midpoint.
    if style.compact_nodes and style.compact_connector_labels and not is_note_link:
        relation = conn.target_role or (
            "is a"
            if is_generalisation
            else "implements"
            if ctype == "Abstraction" and conn.stereotype == "Implements"
            else ctype.lower()
        )
        lx = (p1[0] + p2[0]) / 2
        ly = (p1[1] + p2[1]) / 2 - 6
    elif not style.compact_nodes and not style.ea_detail_nodes and conn.target_role:
        relation = conn.target_role
        lx = p2[0] * 0.8 + p1[0] * 0.2
        ly = p2[1] * 0.8 + p1[1] * 0.2 - 6
    else:
        relation = None
    if relation:
        if style.compact_nodes:
            label_width = max(36, len(relation) * 6.8 + 14)
            ET.SubElement(
                g,
                "rect",
                x=str(lx - label_width / 2),
                y=str(ly - 12),
                width=str(label_width),
                height="18",
                rx="4",
                fill=style.canvas_bg_color,
            )
        ET.SubElement(
            g,
            "text",
            x=str(lx),
            y=str(ly),
            **{
                "text-anchor": "middle" if style.compact_nodes else "start",
                "font-family": style.font_family,
                "font-size": "12" if style.compact_nodes else "9",
                "fill": style.node_border_color,
            },
        ).text = relation


def _ea_line_jumps(parent: ET.Element, connectors: List[NativeDiagramConnector]) -> None:
    """Add EA-style bridges where a later transition crosses earlier flows."""
    types = {conn.connector_id: conn.connector_type for conn in connectors}
    earlier: List[Tuple[int, Tuple[float, float], Tuple[float, float]]] = []
    for group in parent.findall("g"):
        connector_id = int(group.get("data-connector-id", "0"))
        path = group.find("path")
        if path is None:
            continue
        d = path.get("d", "")
        if set(re.findall(r"[A-Za-z]", d)) - {"M", "L"}:
            continue
        values = [float(value) for value in re.findall(r"-?\d+(?:\.\d+)?", d)]
        points = list(zip(values[::2], values[1::2]))
        segments = list(zip(points, points[1:]))
        if len(segments) == 1:
            start, end = segments[0]
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(dx, dy)
            state_jump = types.get(connector_id) == "StateFlow" and abs(dx) > 20 and abs(dy) > 20
            activity_jump = types.get(connector_id) == "ControlFlow" and abs(dx) > 250 and abs(dy) < 2
            if (state_jump or activity_jump) and length > 30:
                hits = []
                for old_id, other_start, other_end in earlier:
                    if state_jump and types.get(old_id) != "StateFlow":
                        continue
                    if activity_jump and types.get(old_id) not in ("ControlFlow", "ObjectFlow"):
                        continue
                    ax, ay = start
                    bx, by = end
                    cx, cy = other_start
                    ex, ey = other_end
                    denominator = (ax - bx) * (cy - ey) - (ay - by) * (cx - ex)
                    if abs(denominator) < 1e-8:
                        continue
                    t = ((ax - cx) * (cy - ey) - (ay - cy) * (cx - ex)) / denominator
                    u = ((ax - cx) * (ay - by) - (ay - cy) * (ax - bx)) / denominator
                    if 12 / length < t < 1 - 12 / length and 0.04 < u < 0.96:
                        hits.append(t)
                if hits:
                    ux, uy = dx / length, dy / length
                    route = [f"M {start[0]},{start[1]}"]
                    for t in sorted(set(hits)):
                        cx, cy = start[0] + t * dx, start[1] + t * dy
                        before = (cx - 6 * ux, cy - 6 * uy)
                        after = (cx + 6 * ux, cy + 6 * uy)
                        route.append(f"L {before[0]},{before[1]}")
                        route.append(f"A 6 -6 180 0 0 {after[0]},{after[1]}")
                    route.append(f"L {end[0]},{end[1]}")
                    path.set("d", " ".join(route))
        elif types.get(connector_id) == "Association" and len(segments) > 1:
            # EA also bridges crossings on a horizontal leg of a routed
            # association, as in Point -> Frame in the Positions diagram.
            route = [f"M {points[0][0]},{points[0][1]}"]
            bridged = False
            for start, end in segments:
                dx, dy = end[0] - start[0], end[1] - start[1]
                length = math.hypot(dx, dy)
                hits = []
                if abs(dx) > 250 and abs(dy) < 2:
                    for _, other_start, other_end in earlier:
                        ox = other_end[0] - other_start[0]
                        oy = other_end[1] - other_start[1]
                        if abs(ox) > 2 or abs(oy) < 20:
                            continue
                        t = (other_start[0] - start[0]) / dx
                        u = (start[1] - other_start[1]) / oy
                        if 12 / length < t < 1 - 12 / length and 0.04 < u < 0.96:
                            hits.append(t)
                for t in sorted(set(hits)):
                    cx = start[0] + t * dx
                    before = (cx - 6 * math.copysign(1, dx), start[1])
                    after = (cx + 6 * math.copysign(1, dx), start[1])
                    route.append(f"L {before[0]},{before[1]}")
                    route.append(f"A 6 -6 180 0 0 {after[0]},{after[1]}")
                    bridged = True
                route.append(f"L {end[0]},{end[1]}")
            if bridged:
                path.set("d", " ".join(route))
        earlier.extend((connector_id, start, end) for start, end in segments)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def _ea_detail_rows(diagram: NativeDiagram) -> List[Tuple[str, str]]:
    """Label/value pairs for the EA ShowDetails metadata block, in display order."""
    if diagram.package_name:
        package_value = (
            f"«{diagram.package_stereotype}» {diagram.package_name}"
            if diagram.package_stereotype
            else diagram.package_name
        )
    else:
        package_value = ""
    return [
        ("Name:", diagram.name or ""),
        ("Package:", package_value),
        ("Version:", diagram.version or ""),
        ("Author:", diagram.author or ""),
    ]


def _ea_details_bounds(diagram: NativeDiagram) -> Tuple[float, float, float, float]:
    """Logical bounds of the metadata block anchored at (40, 17)."""
    rows = _ea_detail_rows(diagram)
    right = max(
        [80 + _ea_text_width(value, 9.6) for _, value in rows] + [40 + _ea_text_width(label, 9.6) for label, _ in rows]
    )
    return 40.0, 17.0, right, 64.0


def _expand_ea_flow_label_frame(root: ET.Element, diagram: NativeDiagram) -> None:
    """Include visible operational exchange labels in the page's lower/right margins.

    Stored node and connector coordinates remain unchanged. EA's page frame
    encloses these labels even when they sit outside an architecture container.
    """
    frame = root.find("./g[@id='ea-page-frame']/rect")
    if frame is None:
        return
    ids = {
        str(conn.connector_id)
        for conn in diagram.connectors
        if not conn.hidden and conn.connector_type == "InformationFlow" and conn.stereotype == "OperationalExchange"
    }
    right = float(frame.get("x")) + float(frame.get("width"))
    bottom = float(frame.get("y")) + float(frame.get("height"))
    new_right, new_bottom = right, bottom
    for group in root.iter("g"):
        if group.get("data-connector-id") not in ids:
            continue
        for label in group.findall("text"):
            if not label.text:
                continue
            size = float(label.get("font-size", "10"))
            width = max(_ea_text_width(label.text, size), _measured_text_width(label.text, size))
            x, y = float(label.get("x")), float(label.get("y"))
            anchor = label.get("text-anchor", "start")
            label_right = x + (width / 2 if anchor == "middle" else 0 if anchor == "end" else width)
            # Keep EA's existing margins unless text would cross the frame.
            if label_right > right:
                new_right = max(new_right, math.ceil(label_right + 12))
            if y + size * 0.3 > bottom:
                new_bottom = max(new_bottom, math.ceil(y + size * 0.3 + 12))
    if new_right == right and new_bottom == bottom:
        return
    frame.set("width", str(new_right - float(frame.get("x"))))
    frame.set("height", str(new_bottom - float(frame.get("y"))))
    vx, vy, vw, vh = map(float, root.get("viewBox").split())
    vw, vh = max(vw, new_right + 6 - vx), max(vh, new_bottom + 6 - vy)
    root.set("viewBox", f"{vx} {vy} {vw} {vh}")
    root.set("width", str(int(vw)))
    root.set("height", str(int(vh)))
    background = root.find("rect")
    background.set("width", str(vw))
    background.set("height", str(vh))


def render_svg(diagram: NativeDiagram, style=None) -> str:
    """
    Render *diagram* to a UTF-8 SVG string.

    :param diagram: A :class:`~eaidl.native_diagram_model.NativeDiagram` as
                    produced by :class:`~eaidl.native_diagram_extractor.NativeDiagramExtractor`.
    :param style: A :class:`~eaidl.config.NativeDiagramStyleConfig` instance.
                  When ``None`` the default style (blue-and-white theme) is used.
    :return: A complete standalone SVG document as a ``str``.
    """
    if style is None:
        from eaidl.config import NativeDiagramStyleConfig

        style = NativeDiagramStyleConfig()

    # Database-local connector IDs and query order change after an import.
    # Paint and crossing bridges must use the same order in both models.
    diagram = diagram.model_copy(
        update={"connectors": sorted(diagram.connectors, key=lambda conn: (conn.ea_guid or "", conn.connector_id))}
    )

    if any(attr.inherited_from for n in diagram.nodes for attr in n.attributes):
        # Per-node display decision: an explicit AttInh token decides on its
        # own; without one the diagram's SIA flag decides (EA persists it only
        # on diagrams that display inherited attributes).  Stripped cards lay
        # out from own attributes only; kept cards stay fit-gated in
        # _ea_attribute_block against the EA-sized stored box height.
        stripped = [
            node.model_copy(update={"attributes": [a for a in node.attributes if not a.inherited_from]})
            if not node.style.inherited_attributes_visible(diagram.show_inherited_attrs)
            and any(attr.inherited_from for attr in node.attributes)
            else node
            for node in diagram.nodes
        ]
        if any(a is not b for a, b in zip(stripped, diagram.nodes)):
            diagram = diagram.model_copy(update={"nodes": stripped})

    # KD-23: paint-order classification needs the geometry as stored, because
    # the auto-expand prepass below can grow a child box past the frame of the
    # package that contains it and hide that containment.
    stored_nodes: Dict[int, NativeDiagramNode] = {node.object_id: node for node in diagram.nodes}

    if style.ea_detail_nodes and diagram.diagram_type != "Sequence":
        # EA enlarges an undersized class box to show its full attribute
        # compartment when exporting, and grows a note box whose text wraps
        # past its stored height.  Apply the effective bounds before routing
        # connectors, so links clip to the same visible rectangle.
        expanded_nodes = []
        for node in diagram.nodes:
            if diagram.hide_attributes and node.object_type == "Class":
                node = node.model_copy(update={"attributes": []})
            rows = _ea_attribute_rows(node) if node.object_type == "Class" else []
            required_height = rows[-1][1] + 8 if rows else 0
            if node.object_type == "Note":
                _, _, _, _, note_lh, note_fb, _, note_lines = _ea_note_layout(node, style)
                note_stored = float(node.rect_top - node.rect_bottom)
                note_max_lines = max(1, int((note_stored - note_fb) / note_lh) + 1)
                if note_lines and len(note_lines) > note_max_lines:
                    # Same formula as _render_note_node: the grown box keeps
                    # ~8 px of slack below the last baseline.
                    required_height = max(required_height, note_fb + (len(note_lines) - 1) * note_lh + 8)
            if (
                node.tags
                and node.object_type in ("Class", "Enumeration", "Part")
                and node.style.extra.get("Tag") == "1"
            ):
                name_size = round(node.style.font_size / 7.5) if node.style.font_size > 0 else style.font_size
                tag_attr_rows = rows if node.object_type == "Class" else _ea_attribute_rows(node, name_size)
                tag_top = tag_attr_rows[-1][1] + 8 if tag_attr_rows else _ea_detail_header_height(node, name_size)
                tag_lines = _ea_tag_lines(node, (node.rect_right - node.rect_left) - 10, style.attr_font_size)
                if tag_lines:
                    required_height = max(required_height, tag_top + 28 + 13 * (len(tag_lines) - 1) + 6)
            contents = _ea_package_contents(node) if node.object_type == "Package" else []
            if contents and node.style.extra.get("Tag") != "1":
                required_height = (36 if node.stereotype else 24) + 16 * len(contents) + 6
            current_height = node.rect_top - node.rect_bottom
            if required_height > current_height:
                node = node.model_copy(update={"rect_bottom": node.rect_top - required_height})
            expanded_nodes.append(node)
        diagram = diagram.model_copy(update={"nodes": expanded_nodes})

    if diagram.diagram_type == "Sequence":
        lifelines = _sequence_lifelines(diagram)
        laid_lifelines, messages = _lay_out_sequence_diagram(diagram, lifelines)
        if any(a is not b for a, b in zip(laid_lifelines, lifelines)) or messages is not diagram.sequence_messages:
            laid_by_id = {node.object_id: node for node in laid_lifelines}
            # Layout must precede page bounds, or generated lifelines are
            # placed outside the zero-size canvas computed from stored rects.
            diagram = diagram.model_copy(
                update={
                    "nodes": [laid_by_id.get(node.object_id, node) for node in diagram.nodes],
                    "sequence_messages": messages,
                }
            )

    node_map: Dict[int, NativeDiagramNode] = {n.object_id: n for n in diagram.nodes}

    # Compute bounding box over all nodes to set viewBox.
    # Use the effective right edge (accounting for min-width expansion) so
    # nodes whose names or attribute labels are wider than the EA-stored
    # rectangle are not clipped by the canvas.
    ea_page_frame = style.ea_detail_nodes and diagram.diagram_type != "Statechart" and bool(diagram.nodes)
    if ea_page_frame:
        # EA's non-statechart page encloses the stored objects with fixed
        # margins: left 29, top 34, right 44, bottom 27, then a 6 px gutter.
        # With ShowDetails the metadata block participates in the enclosed
        # bounds alongside the nodes, so a long package path widens the page
        # instead of clipping the text.
        bounds_left = min(n.rect_left for n in diagram.nodes)
        bounds_top = min(-n.rect_top for n in diagram.nodes)
        bounds_right = max(n.rect_right for n in diagram.nodes)
        bounds_bottom = max(-n.rect_bottom for n in diagram.nodes)
        if diagram.show_details:
            detail_left, detail_top, detail_right, detail_bottom = _ea_details_bounds(diagram)
            bounds_left = min(bounds_left, detail_left)
            bounds_top = min(bounds_top, detail_top)
            bounds_right = max(bounds_right, detail_right)
            bounds_bottom = max(bounds_bottom, detail_bottom)
        frame_x = bounds_left - 29
        # EA's sequence page fit leaves 17 more units of headroom when a
        # Boundary lifeline owns the page top (measured against reference
        # rasters: 599/600 gain, 812 regresses without the gate — runs/ A/B).
        ea_seq_headroom = diagram.diagram_type == "Sequence" and any(n.object_type == "Boundary" for n in diagram.nodes)
        frame_y = bounds_top - (51 if ea_seq_headroom else 34)
        frame_right = bounds_right + 44
        frame_bottom = bounds_bottom + 27
        min_x, min_y = frame_x - 6, frame_y - 6
        max_x, max_y = frame_right + 6, frame_bottom + 6
    elif diagram.nodes:
        xs_left = [n.rect_left for n in diagram.nodes]
        xs_right = [
            n.rect_left + max(float(n.rect_right - n.rect_left), _node_min_width(n, style)) for n in diagram.nodes
        ]
        ys_top = [-n.rect_top for n in diagram.nodes]
        ys_bot = [-n.rect_top + _node_min_height(n, style) for n in diagram.nodes]
        min_x = min(xs_left) - SVG_PAD
        min_y = min(ys_top) - SVG_PAD
        max_x = max(xs_right) + SVG_PAD
        max_y = max(ys_bot) + SVG_PAD
    else:
        min_x, min_y, max_x, max_y = 0, 0, float(diagram.canvas_width), float(diagram.canvas_height)

    vw = max_x - min_x
    vh = max_y - min_y

    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        version="1.1",
        viewBox=f"{min_x} {min_y} {vw} {vh}",
        width=str(int(vw)),
        height=str(int(vh)),
    )
    root.set("xmlns:xlink", "http://www.w3.org/1999/xlink")

    # Background
    ET.SubElement(root, "rect", x=str(min_x), y=str(min_y), width=str(vw), height=str(vh), fill=style.canvas_bg_color)

    _build_defs(root, style, diagram)
    # Body paints may reference url(#ea-fill-hex) and recoloured marker
    # clones; _append_used_color_defs materialises exactly the referenced
    # subset once all content is rendered.

    ET.SubElement(root, "title").text = diagram.name

    if ea_page_frame:
        group = ET.SubElement(root, "g", id="ea-page-frame")
        ET.SubElement(
            group,
            "rect",
            x=str(frame_x),
            y=str(frame_y),
            width=str(frame_right - frame_x),
            height=str(frame_bottom - frame_y),
            fill="none",
            stroke="#000000",
        )
        title = diagram.name
        prefix = re.match(r"^([PL]\d+)\s*:", title)
        if diagram.view_id:
            title = f"{diagram.view_id} {title}"
        elif prefix:
            title = f"{prefix.group(1)} {title}"
        else:
            # KD-10: EA titles the page-frame tab "<type-keyword> <name>"
            # when it carries neither a view-id nor a P/L-prefix name.
            keyword = {"Logical": "class", "Custom": "custom"}.get(diagram.diagram_type)
            if keyword:
                title = f"{keyword} {title}"
        legacy_tab_right = frame_x + _ea_text_width(title, 10) + 20
        measured_title_width = _measured_text_width(title, 9.6, bold=True)
        if legacy_tab_right - (frame_x + 5 + measured_title_width) < 8:
            tab_right = frame_x + measured_title_width + 20
        else:
            tab_right = legacy_tab_right
        # Narrow title tabs end before the right frame border.
        tab_capped = tab_right > frame_right - 6
        tab_right = min(tab_right, frame_right - 6)
        tab = (
            f"{frame_x},{frame_y + 20} {tab_right - 13},{frame_y + 20} "
            f"{tab_right},{frame_y + 6} {tab_right},{frame_y} {frame_x},{frame_y}"
        )
        ET.SubElement(group, "polygon", points=tab, fill="#ffffff", stroke="#000000")
        ET.SubElement(
            group,
            "text",
            x=str(frame_x + 5),
            y=str(frame_y + 12),
            **{"font-family": style.font_family, "font-size": "9.6", "font-weight": "bold", "fill": "#000000"},
        ).text = _fit_ea_label(title, tab_right - frame_x - 20, 9.6, bold=True) if tab_capped else title

        if diagram.show_details:
            # EA's ShowDetails block sits at a fixed page position, independent
            # of the nodes, as plain non-editable labels.
            details = ET.SubElement(root, "g", id="ea-diagram-details")
            for index, (label, value) in enumerate(_ea_detail_rows(diagram)):
                baseline = str(29 + 11 * index)
                for x, text in (("40", label), ("80", value)):
                    ET.SubElement(
                        details,
                        "text",
                        x=x,
                        y=baseline,
                        **{
                            "font-family": style.font_family,
                            "font-size": "9.6",
                            "font-weight": "normal",
                            "fill": "#0000ff",
                        },
                    ).text = text

    fo_map: Dict[int, str] = {}

    if diagram.diagram_type == "Sequence":
        _render_sequence_content(root, diagram, node_map, style, fo_map)
    else:
        _render_class_content(root, diagram, node_map, style, fo_map, stored_nodes)

    # Statecharts display their title in the EA state-machine frame.
    if diagram.diagram_type != "Statechart" and not ea_page_frame:
        ET.SubElement(
            root,
            "text",
            x=str(min_x + 6),
            y=str(min_y + 9),
            **{
                "font-family": style.font_family,
                "font-size": "10",
                "font-weight": "bold",
                "fill": style.node_border_color,
            },
        ).text = diagram.name

    if ea_page_frame:
        _expand_ea_flow_label_frame(root, diagram)

    _append_used_color_defs(root)

    ET.indent(root, space="  ")
    # Pretty-print whitespace between tspans becomes visible when xml:space
    # preserves source spaces.  Styled text runs already contain their spaces.
    for label in root.iter("text"):
        for span in label.findall("tspan"):
            span.tail = None
        for tooltip in label.findall("title"):
            tooltip.tail = None
            if not (label.text or "").strip():
                label.text = None
    svg_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

    # Splice foreignObject HTML in place of each placeholder <desc> element
    for oid, fo_html in fo_map.items():
        placeholder = f"<desc>{_NOTE_PLACEHOLDER.format(oid=oid)}</desc>"
        svg_str = svg_str.replace(placeholder, fo_html)

    return svg_str


def _render_class_content(
    root: ET.Element,
    diagram: NativeDiagram,
    node_map: Dict[int, NativeDiagramNode],
    style,
    fo_map: Dict[int, str],
    stored_nodes: Optional[Dict[int, NativeDiagramNode]] = None,
) -> None:
    """Render connectors + nodes for a standard class/composite diagram."""

    def render_node(parent: ET.Element, node: NativeDiagramNode, is_container: bool = False) -> None:
        if node.object_type == "Note":
            _render_note_node(parent, node, style, fo_map)
        elif node.picture_data:
            # KD-09: Boundary frame hydrating a t_image blob.
            _render_picture_node(parent, node, style)
        elif node.nested_diagram is not None and node.object_type == "Text" and node.ntype == 82:
            # KD-09: nested-diagram preview thumbnail tile.  Routed ahead of
            # the statechart/activity branches because EA stores thumbnails as
            # Text boxes, which those branches would otherwise claim on Custom
            # and Activity diagrams.
            _render_diagram_preview_tile(parent, node, style)
        elif diagram.diagram_type == "Statechart" and node.object_type in (
            "StateMachine",
            "State",
            "StateNode",
            "Text",
        ):
            _render_statechart_node(parent, node, diagram.name, style)
        elif (
            diagram.diagram_type
            in (
                "Custom",
                "Activity",
            )
            and node.object_type
            in (
                "Activity",
                "Action",
                "ActionPin",
                "Decision",
                "MergeNode",
                "StateNode",
                "Synchronization",
                "ForkNode",
                "JoinNode",
                "Text",
                "Artifact",
            )
            # KD-24: the dog-eared artifact glyph is activity notation, so it
            # is only ever routed on Activity diagrams; on Custom diagrams an
            # Artifact keeps rendering as a class card.
            and (diagram.diagram_type == "Activity" or node.object_type != "Artifact")
            and style.ea_detail_nodes
        ):
            _render_activity_node(parent, node, style)
        else:
            _render_class_node(
                parent, node, style, show_stereotype=not diagram.hide_element_stereotypes, is_container=is_container
            )

    def stored_of(node: NativeDiagramNode) -> NativeDiagramNode:
        return (stored_nodes or {}).get(node.object_id, node)

    # Cache both bounds once. The horizontal sweep below only compares
    # nodes whose stored/effective envelopes overlap in both dimensions.
    effective_rects = {node.object_id: _ea_to_svg(node) for node in diagram.nodes}
    stored_rects = {
        node.object_id: effective_rects[node.object_id] if stored_of(node) is node else _ea_to_svg(stored_of(node))
        for node in diagram.nodes
    }

    def _contains_rect(outer_rect, inner_rect) -> bool:
        ox, oy, ow, oh = outer_rect
        ix, iy, iw, ih = inner_rect
        return ox <= ix and oy <= iy and ox + ow >= ix + iw and oy + oh >= iy + ih and (ow > iw or oh > ih)

    def contains(outer: NativeDiagramNode, inner: NativeDiagramNode) -> bool:
        # Stored containment survives any auto-expansion of the child.
        return _contains_rect(effective_rects[outer.object_id], effective_rects[inner.object_id]) or _contains_rect(
            stored_rects[outer.object_id], stored_rects[inner.object_id]
        )

    def _draws_title_band(node: NativeDiagramNode) -> bool:
        # True when the node is rendered with a drawn title band (package tab
        # or class-card header); notes, labels and glyph-style activity/state
        # nodes carry no band that a covering body could hide.
        if node.object_type in ("Note", "Text"):
            return False
        if diagram.diagram_type == "Statechart" and node.object_type in ("StateMachine", "State", "StateNode"):
            return False
        if diagram.diagram_type in ("Custom", "Activity") and node.object_type in (
            "Activity",
            "Action",
            "ActionPin",
            "Decision",
            "MergeNode",
            "Synchronization",
            "ForkNode",
            "JoinNode",
            "Artifact",
        ):
            return False
        return True

    def paints_over(outer: NativeDiagramNode, inner: NativeDiagramNode) -> bool:
        # KD-23: an auto-expanded opaque body may not hide another node's
        # title bar; the covered node must paint after the covering rect.
        # The rule is scoped to composite frames — packages drawn with EA's
        # tabbed header + contents listing — because only their expanded body
        # is a flat opaque fill; an ordinary auto-expanded class/attribute
        # card keeps its stored document order (gate A/B: MIM ids 270/236).
        if outer.object_id == inner.object_id or stored_of(outer).rect_bottom == outer.rect_bottom:
            return False
        if outer.object_type != "Package" or stored_of(outer).style.extra.get("Tag") == "1":
            return False
        if not _draws_title_band(inner):
            return False
        ix, iy, iw, ih = stored_rects[inner.object_id]
        ox, oy, ow, oh = effective_rects[outer.object_id]
        # The covering body must swallow the inner's whole stored height; an
        # expansion that only bites into the top edge of the box below leaves
        # the reference z-order intact (gate A/B: MIM id 1 regressed when a
        # 222 px expansion reordered the 144 px package under it).
        return ox < ix + iw and ix < ox + ow and oy <= iy and oy + oh >= iy + ih

    must_precede: Dict[int, set] = {node.object_id: set() for node in diagram.nodes}
    successors: Dict[int, set] = {node.object_id: set() for node in diagram.nodes}
    container_ids: set = set()
    envelopes = {}
    for node in diagram.nodes:
        ex, ey, ew, eh = effective_rects[node.object_id]
        sx, sy, sw, sh = stored_rects[node.object_id]
        envelopes[node.object_id] = (min(ex, sx), min(ey, sy), max(ex + ew, sx + sw), max(ey + eh, sy + sh))

    active: Dict[int, NativeDiagramNode] = {}
    expiry = []
    for inner in sorted(diagram.nodes, key=lambda node: envelopes[node.object_id][0]):
        ix, iy, _, ib = envelopes[inner.object_id]
        while expiry and expiry[0][0] < ix:
            _, expired_id = heapq.heappop(expiry)
            active.pop(expired_id, None)
        for other in active.values():
            _, oy, _, ob = envelopes[other.object_id]
            if ob < iy or ib < oy:
                continue
            for outer, child in ((other, inner), (inner, other)):
                containment = contains(outer, child)
                if containment:
                    container_ids.add(outer.object_id)
                if containment or paints_over(outer, child):
                    must_precede[child.object_id].add(outer.object_id)
                    successors[outer.object_id].add(child.object_id)
        active[inner.object_id] = inner
        heapq.heappush(expiry, (envelopes[inner.object_id][2], inner.object_id))

    def paint_ordered(nodes: List[NativeDiagramNode]) -> List[NativeDiagramNode]:
        # Stable Kahn ordering: a heap keeps the preferred order among ready
        # nodes; each dependency is visited once instead of rescanning every
        # remaining node after each pick. Cycles retain the original fallback.
        ranks = {node.object_id: index for index, node in enumerate(nodes)}
        indegrees = {oid: sum(parent in ranks for parent in must_precede[oid]) for oid in ranks}
        ready = [ranks[oid] for oid, degree in indegrees.items() if degree == 0]
        heapq.heapify(ready)
        remaining = set(ranks)
        ordered = []
        fallback = 0
        while remaining:
            while ready and nodes[ready[0]].object_id not in remaining:
                heapq.heappop(ready)
            if ready:
                pick = nodes[heapq.heappop(ready)]
            else:
                while nodes[fallback].object_id not in remaining:
                    fallback += 1
                pick = nodes[fallback]
            remaining.remove(pick.object_id)
            ordered.append(pick)
            for child in successors[pick.object_id]:
                if child in remaining:
                    indegrees[child] -= 1
                    if indegrees[child] == 0:
                        heapq.heappush(ready, ranks[child])
        return ordered

    containers = [node for node in diagram.nodes if node.object_id in container_ids]
    container_group = ET.SubElement(root, "g", id="containers")
    for node in paint_ordered(
        sorted(containers, key=lambda item: -(item.rect_right - item.rect_left) * (item.rect_top - item.rect_bottom))
    ):
        render_node(container_group, node, is_container=True)

    conn_group = ET.SubElement(root, "g", id="connectors")
    coincidence_offsets = _coincident_connector_offsets(diagram)
    for conn in diagram.connectors:
        if not conn.hidden:
            _render_connector(
                conn_group,
                conn,
                node_map,
                style,
                show_stereotype=not diagram.hide_connector_stereotypes,
                show_element_stereotypes=not diagram.hide_element_stereotypes,
                lateral_offset=coincidence_offsets.get(conn.connector_id),
            )
    if style.ea_detail_nodes:
        _ea_line_jumps(conn_group, diagram.connectors)

    node_group = ET.SubElement(root, "g", id="nodes")
    for node in paint_ordered([node for node in diagram.nodes if node.object_id not in container_ids]):
        render_node(node_group, node)
    if style.ea_detail_nodes:
        feature_group = ET.SubElement(root, "g", id="feature-attachments")
        for conn in diagram.connectors:
            if conn.hidden:
                continue
            src = node_map.get(conn.source_object_id)
            tgt = node_map.get(conn.target_object_id)
            if src is None or tgt is None:
                continue
            for node, guid, side, toward in (
                (src, conn.source_feature_guid, conn.source_feature_side, _node_center(tgt)),
                (tgt, conn.target_feature_guid, conn.target_feature_side, _node_center(src)),
            ):
                endpoint = _feature_anchor(node, guid, side, toward)
                if endpoint is None:
                    continue
                nx, _, nw, _ = _ea_to_svg(node)
                inset = 3 if abs(endpoint[0] - nx) <= 1 else -3
                if abs(endpoint[0] - nx) > 1 and abs(endpoint[0] - nx - nw) > 1:
                    continue
                bx = endpoint[0] + inset
                tip = endpoint[0] + inset * 4
                stroke = (_connector_saved_color(conn) if style.respect_ea_colors else None) or (
                    "#69738c" if style.respect_ea_colors else style.connector_color
                )
                ET.SubElement(
                    feature_group,
                    "path",
                    d=(
                        f"M {tip},{endpoint[1] - 5} L {bx},{endpoint[1] - 5} "
                        f"L {bx},{endpoint[1] + 5} L {tip},{endpoint[1] + 5}"
                    ),
                    fill="none",
                    stroke=stroke,
                    **{"stroke-width": "1"},
                )


def _render_sequence_content(
    root: ET.Element,
    diagram: NativeDiagram,
    node_map: Dict[int, NativeDiagramNode],
    style,
    fo_map: Dict[int, str],
) -> None:
    """Render a sequence diagram: lifelines, messages, fragments, notes."""
    lifelines = _sequence_lifelines(diagram)
    fragments = [n for n in diagram.nodes if n.object_type == "InteractionFragment"]
    notes = [n for n in diagram.nodes if n.object_type == "Note"]
    boundaries = [n for n in diagram.nodes if n.object_type == "Boundary"]

    # 1. Interaction fragments (lowest layer)
    frag_group = ET.SubElement(root, "g", id="fragments")
    for frag in fragments:
        _render_interaction_fragment(frag_group, frag, style)

    # 2. Lifelines
    line_bottom = _sequence_lifeline_bottom(diagram)
    lf_group = ET.SubElement(root, "g", id="lifelines")
    for node in lifelines:
        _render_lifeline(
            lf_group,
            node,
            style,
            node_map.get(node.parent_object_id),
            show_stereotype=not diagram.hide_element_stereotypes,
            line_bottom=line_bottom,
        )

    # 3. Messages
    msg_group = ET.SubElement(root, "g", id="messages")
    # The sampled EA exports contain no execution bars, including messages
    # with nonzero PDATA5/SY.  That field describes message geometry and does
    # not by itself establish a visible execution specification.
    activation_spans = {} if style.ea_detail_nodes else _compute_activation_spans(diagram.sequence_messages, node_map)
    # Content bounds (rect_left/rect_right live in the same space the labels are
    # placed in: _ea_to_svg preserves x), used to clamp over-wide message labels.
    bounded = lifelines + fragments + notes + boundaries
    content_bounds = (min(n.rect_left for n in bounded), max(n.rect_right for n in bounded)) if bounded else None
    for msg in diagram.sequence_messages:
        _render_sequence_message(
            msg_group,
            msg,
            activation_spans,
            style,
            show_stereotype=not diagram.hide_connector_stereotypes,
            bounds=content_bounds,
        )

    # Sequence separators are EA Boundary objects, not interaction fragments.
    boundary_group = ET.SubElement(root, "g", id="sequence-boundaries")
    for node in boundaries:
        x, y, width, height = _ea_to_svg(node)
        group = ET.SubElement(
            boundary_group, "g", **{"class": "sequence-boundary", "data-object-id": str(node.object_id)}
        )
        ET.SubElement(
            group,
            "rect",
            x=str(x),
            y=str(y),
            width=str(width),
            height=str(height),
            fill="none",
            stroke="#000000",
            **{"stroke-width": "2"},
        )
        ET.SubElement(
            group,
            "text",
            x=str(x + width / 2),
            y=str(y + 16),
            **{
                "text-anchor": "middle",
                "font-family": style.font_family,
                "font-size": "13",
                "font-weight": "bold",
                "fill": "#000000" if style.respect_ea_colors else style.node_border_color,
            },
        ).text = node.name

    # 3b. Activation bars (drawn over messages, under notes)
    act_group = ET.SubElement(root, "g", id="activation-bars")
    _render_activation_bars(act_group, activation_spans, node_map, style)

    # 4. NoteLink connectors to lifeline objects
    conn_group = ET.SubElement(root, "g", id="note-connectors")
    for conn in diagram.connectors:
        if conn.connector_type == "NoteLink" and not conn.hidden:
            _render_connector(conn_group, conn, node_map, style)

    # 4b. Note-to-message connector refs (dashed lines from notes to messages)
    ref_group = ET.SubElement(root, "g", id="note-message-refs")
    _render_note_connector_refs(ref_group, notes, diagram.sequence_messages, style)

    # 5. Notes on top
    note_group = ET.SubElement(root, "g", id="notes")
    for note in notes:
        # EA exports sequence-note bodies at regular weight regardless of the
        # bold styling (incl. inline <b>) stored in t_object.Note.
        _render_note_node(note_group, note, style, fo_map, force_regular=True)
