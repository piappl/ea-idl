"""Pydantic shapes of the browser UI's read model."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

LinkStatus = Literal["linked", "unlinked", "primitive", "unknown"]


class TreeNode(BaseModel):
    guid: str
    kind: Literal["package", "element", "diagram", "attribute"]
    name: str | None
    type: str | None
    stereotype: str | None
    has_notes: bool
    has_children: bool
    link: LinkStatus | None = None


class AttributeRow(BaseModel):
    guid: str
    name: str | None
    type: str | None
    lower: str | None
    upper: str | None
    notes: str | None
    default: str | None
    link: LinkStatus
    classifier: str | None
    position: int


class ConnectorRef(BaseModel):
    guid: str
    type: str | None
    name: str | None
    source: str
    target: str
    source_role: str | None
    target_role: str | None
    source_card: str | None
    target_card: str | None


class Details(BaseModel):
    guid: str
    kind: str
    name: str | None
    qualified_name: str
    type: str | None
    stereotypes: list[str]
    notes: str | None
    fields: dict[str, Any]
    tags: dict[str, Any]
    package: str | None
    attributes: list[AttributeRow] = []
    literals: list[str] = []
    connectors: list[ConnectorRef] = []
    link: LinkStatus | None = None


class DiagramObject(BaseModel):
    element: str | None
    kind: str
    name: str | None
    stereotypes: list[str]
    rect: tuple[int, int, int, int]
    z: int
    notes: str | None
    attributes: list[AttributeRow] = []
    literals: list[str] = []
    off_diagram: int = 0
    #: CSS fill as the server renderer draws it: the object's EA fill, else its stereotype's; None for notes and
    #: dangling objects without an EA fill (the canvas uses its theme there).
    fill: str | None = None
    #: The name as EA shows it in the header, e.g. ``types::Name`` for an element from another package.
    display_name: str | None = None


class DiagramLine(BaseModel):
    connector: str
    type: str
    source: str
    target: str
    source_role: str | None
    target_role: str | None
    source_card: str | None
    target_card: str | None
    name: str | None
    #: EA's ``Direction``: "Source -> Destination", "Destination -> Source", "Bi-Directional" or "Unspecified".
    direction: str | None = None
    #: The connector's stereotype, as EA stores it (the short name the server SVG writes).
    stereotype: str | None = None
    #: Texts the server SVG draws at the line's middle: the name above it, «stereotype» below it.
    mid_top: str | None = None
    mid_bottom: str | None = None


class DiagramView(BaseModel):
    guid: str
    name: str | None
    type: str
    stereotype: str | None
    package: str
    notes: str | None
    objects: list[DiagramObject]
    lines: list[DiagramLine]
    editable: bool
