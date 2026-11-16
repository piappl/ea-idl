"""Text views: a package or diagram as pydantic-style Python, 1:1 with the model (render, parse, plan)."""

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
    TypeRef,
)
from eaedit.text.parse import ParseResult, TextError, parse, stub_error
from eaedit.text.plan import PlanItem, PlanResult, batch_ops, fingerprints, keep_refused, plan
from eaedit.text.profile import profile_for
from eaedit.text.render import build_diagram, build_package, format_text, render_diagram, render_package

__all__ = [
    "AttrItem",
    "ClassItem",
    "DelItem",
    "Item",
    "LiteralItem",
    "ParseResult",
    "PlanItem",
    "PlanResult",
    "Section",
    "StubItem",
    "TextError",
    "TextModel",
    "TypedefItem",
    "TypeRef",
    "batch_ops",
    "build_diagram",
    "build_package",
    "fingerprints",
    "format_text",
    "keep_refused",
    "parse",
    "plan",
    "profile_for",
    "render_diagram",
    "render_package",
    "stub_error",
]
