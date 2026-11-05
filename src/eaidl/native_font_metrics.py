"""Measured text widths from the bundled Carlito faces.

Uses fontTools to read the ``cmap``/``hmtx``/``head`` tables of the Carlito
TTF files shipped with the HTML template assets, so widths match the font
the SVGs declare without any platform font lookup.  Glyph advances are summed
un-kerned, which is conservative for text fitting.
"""

from __future__ import annotations

import pathlib
from typing import Dict, Tuple

_FONT_DIR = pathlib.Path(__file__).resolve().parent / "templates" / "html" / "assets" / "fonts" / "carlito"
_FACES = {False: "Carlito-Regular.ttf", True: "Carlito-Bold.ttf"}

#: face key -> (codepoint -> advance in font units, unitsPerEm)
_metrics_cache: Dict[bool, Tuple[Dict[int, int], int]] = {}


def _face_metrics(bold: bool) -> Tuple[Dict[int, int], int]:
    metrics = _metrics_cache.get(bold)
    if metrics is None:
        from fontTools.ttLib import TTFont

        font = TTFont(_FONT_DIR / _FACES[bold], lazy=True)
        try:
            cmap = font.getBestCmap()
            head = font["head"]
            hmtx = font["hmtx"]
            advances = {codepoint: hmtx[glyph_name][0] for codepoint, glyph_name in cmap.items()}
            metrics = (advances, int(head.unitsPerEm))
        finally:
            font.close()
        _metrics_cache[bold] = metrics
    return metrics


def text_width(text: str, font_size: float, bold: bool = False) -> float:
    """Return the sum of glyph advances of *text* rendered at *font_size*."""
    advances, units_per_em = _face_metrics(bold)
    total = 0
    for char in text:
        advance = advances.get(ord(char))
        if advance is None:
            # Unmapped glyph: assume one em, conservative for fitting.
            advance = units_per_em
        total += advance
    return total * font_size / units_per_em
