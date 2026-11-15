"""Read-only JSON routes over a model: tree, details, diagram geometry and diagram SVG."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from eaedit.diagrams.render import render_working
from eaedit.ui import read
from eaedit.ui.app import reader
from eaedit.ui.schemas import Details, DiagramView, TreeNode

router = APIRouter(prefix="/api/models/{model}")


@router.get("/tree", response_model=list[TreeNode])
def tree(parent: str | None = None, session=Depends(reader)) -> list[TreeNode]:
    return read.children(session, parent)


@router.get("/items/{guid}", response_model=Details)
def item(guid: str, session=Depends(reader)) -> Details:
    return read.details(session, guid)


@router.get("/diagrams/{guid}", response_model=DiagramView)
def diagram(guid: str, session=Depends(reader)) -> DiagramView:
    return read.diagram(session, guid)


@router.get("/diagrams/{guid}/svg")
def diagram_svg(guid: str, session=Depends(reader)) -> Response:
    rendered = render_working(session, [guid])
    return Response(rendered[guid].svg, media_type="image/svg+xml")
