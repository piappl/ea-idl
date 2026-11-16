"""Text views: a package or diagram as pydantic-style Python, 1:1 with the model (render; parse and plan later)."""

from eaedit.text.notation import (
    AttrItem,
    ClassItem,
    DelItem,
    Item,
    LiteralItem,
    Section,
    StubItem,
    TextModel,
    TypedefItem,
)
from eaedit.text.profile import profile_for
from eaedit.text.render import build_diagram, build_package, format_text, render_diagram, render_package

__all__ = [
    "AttrItem",
    "ClassItem",
    "DelItem",
    "Item",
    "LiteralItem",
    "Section",
    "StubItem",
    "TextModel",
    "TypedefItem",
    "build_diagram",
    "build_package",
    "format_text",
    "profile_for",
    "render_diagram",
    "render_package",
]
