"""Read-only JSON routes over a model: tree, details, diagram geometry and diagram SVG."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from eaedit.diagrams.render import render_working
from eaedit.ui import read
from eaedit.ui.app import with_session
from eaedit.ui.schemas import Details, DiagramEntry, DiagramView, TreeNode
from eaedit.ui.view import Unreadable, view_settings

router = APIRouter(prefix="/api/models/{model}")


@router.get("/tree", response_model=list[TreeNode])
def tree(request: Request, model: str, parent: str | None = None) -> list[TreeNode]:
    return with_session(request, model, lambda session: read.children(session, parent))


@router.get("/items/{guid}", response_model=Details)
def item(request: Request, guid: str, model: str) -> Details:
    def run(session) -> Details:
        # under the app lock, after with_session found the model
        idl_layer = bool(request.app.state.models.get(model).config.idl_configs)
        return read.details(session, guid, idl_layer)

    return with_session(request, model, run)


@router.get("/diagrams", response_model=list[DiagramEntry])
def diagrams(request: Request, model: str) -> list[DiagramEntry]:
    return with_session(request, model, read.diagram_list)


@router.get("/diagrams/{guid}", response_model=DiagramView)
def diagram(request: Request, guid: str, model: str) -> DiagramView:
    """The diagram as the canvas draws it, with its view settings applied (notes on shapes). An unreadable view
    settings file does not hide the diagram: it is drawn with the default settings and ``notice`` says why."""

    def run(session) -> DiagramView:
        try:
            notes, notice = view_settings(request, model, session, guid).notes_on_shapes, None
        except Unreadable as exc:
            notes, notice = False, f"view settings ignored: {exc}"
        view = read.diagram(session, guid, notes_on_shapes=notes)
        # the diagram's own notice (a sequence diagram's stored positions lagging) comes after the settings one
        return view.model_copy(update={"notice": " ".join(filter(None, (notice, view.notice)))}) if notice else view

    return with_session(request, model, run)


@router.get("/diagrams/{guid}/svg")
def diagram_svg(request: Request, guid: str, model: str) -> Response:
    svg = with_session(request, model, lambda session: render_working(session, [guid])[guid].svg)
    return Response(svg, media_type="image/svg+xml")
