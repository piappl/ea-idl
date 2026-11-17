"""Text views: a package or diagram as text, the plan of an edited text, and its application as one change."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request

from eaedit.errors import EaeditError
from eaedit.mcp.workspace import Workspace
from eaedit.text import (
    ClassItem,
    PlanItem,
    PlanResult,
    TextError,
    TextModel,
    TypedefItem,
    batch_ops,
    build_diagram,
    build_package,
    fingerprints,
    format_text,
    keep_refused,
    parse,
    plan,
    profile_for,
)
from eaedit.text.plan import section_key
from eaedit.text.profile import class_kind_words
from eaedit.text.render import item_text
from eaedit.ui import changes
from eaedit.ui.app import Refused, with_session
from eaedit.ui.edit import ACTOR, _emit, _guids, _refused, _session, with_workspace
from eaedit.ui.schemas import (
    OpOutcome,
    PlanItemOut,
    PlanResultOut,
    TextApplyOutcome,
    TextErrorOut,
    TextPlanRequest,
    TextRefusal,
    TextView,
)

router = APIRouter(prefix="/api/models/{model}/text/{scope}/{guid}")

Scope = Literal["package", "diagram"]


def _error(e: TextError) -> TextErrorOut:
    return TextErrorOut(line=e.line, col=e.col, end_line=e.end_line, end_col=e.end_col, message=e.message)


def _item(i: PlanItem) -> PlanItemOut:
    return PlanItemOut(
        kind=i.kind, target=i.target, summary=i.summary, ops=i.ops, line=i.line, flip=i.flip, flip_label=i.flip_label
    )


def _compare(item: PlanItemOut, conflict: PlanItem, built: TextModel, edited: TextModel, lines: list[str]) -> None:
    """Fill ``item`` (a conflict) with the model's current text of the refused item and the user's, with where the
    user's lines are: the item's own lines (first decorator through its last member, stub or docstring)."""
    if conflict.base_key is None or conflict.text_item is None or conflict.text_item.line <= 0:
        return
    section_text, _, name = conflict.base_key.rpartition("/")
    for section in built.sections:
        if section_key(section.package) == section_text:
            for current in section.items:
                if isinstance(current, (ClassItem, TypedefItem)) and current.name == name:
                    item.model_text = item_text(current)
    user = conflict.text_item
    item.user_text = item_text(user)
    if isinstance(user, (ClassItem, TypedefItem)) and user.start_line > 0 and user.end_line >= user.start_line:
        # the item's own lines: a comment between it and the next item is the user's, not the item's
        item.user_start_line, item.user_end_line = user.start_line, user.end_line
        if item.model_text is not None:
            item.take_text = "\n".join([item.model_text, *(lines[n - 1] for n in user.loose)])
        return
    start = user.line
    marks = [x.line for s in edited.sections for x in (s, *s.items) if x.line > start]
    end = min(marks, default=len(lines) + 1) - 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    item.user_start_line, item.user_end_line = start, end
    item.take_text = item.model_text


def _plan(session, scope: str, guid: str, body: TextPlanRequest) -> tuple[PlanResult, TextModel | None]:
    """The plan of ``body.text`` over ``session``, and the parsed text it was made from (its conflicts point into
    it); a text that does not parse is a result carrying only its errors, and no text."""
    parsed = parse(body.text, profile_for(session))
    if parsed.model is None or parsed.errors:
        return PlanResult(errors=list(parsed.errors)), None
    return plan(session, scope, guid, parsed.model, body.base, set(body.flips), _focus(session)), parsed.model


def _focus(session):
    """The packages ``session`` may edit (keys), for the plan's focus warnings; None when its scope is the whole
    model or does not refuse (no session open: the read-only snapshot's; policy ``advisory`` or ``off``)."""
    scope = session.scope
    if not scope.focus or scope.policy not in ("package", "connected"):
        return None
    return scope.focus_packages(session.working)


def _result(result: PlanResult) -> PlanResultOut:
    return PlanResultOut(
        items=[_item(i) for i in result.items],
        errors=[_error(e) for e in result.errors],
        conflicts=[_item(i) for i in result.conflicts],
        warnings=[_error(e) for e in result.warnings],
    )


def _build(session, scope: str, guid: str):
    return build_package(session, guid) if scope == "package" else build_diagram(session, guid)


def _view(session, scope: str, guid: str) -> TextView:
    built = _build(session, scope, guid)
    words = class_kind_words(profile_for(session))
    return TextView(text=format_text(built), base=fingerprints(built), scope=scope, target=guid, kind_words=words)


def _created(items: list[PlanItem]) -> int:
    """How many classes and typedefs ``items`` create (an attribute or literal is added, not created): in package
    text by ``create_element``, in diagram text by ``create_and_place``."""
    creates = {"create_element", "create_and_place"}
    return sum(1 for i in items if i.kind == "create" and any(op["op"] in creates for op in i.ops))


def _next_base(view: TextView, conflicts: list[PlanItem], base: dict[str, str] | None) -> dict[str, str]:
    """``view``'s fingerprints, but a conflicting item's as in ``base`` (left out when ``base`` has none)."""
    result = dict(view.base)
    base = base or {}
    for c in conflicts:
        if c.base_key is None:
            continue
        if c.base_key in base:
            result[c.base_key] = base[c.base_key]
        else:
            result.pop(c.base_key, None)
    return result


@router.get("", response_model=TextView)
def get_text(request: Request, model: str, scope: Scope, guid: str) -> TextView:
    return with_session(request, model, lambda session: _view(session, scope, guid))


@router.post("/plan", response_model=PlanResultOut)
def plan_text(request: Request, model: str, scope: Scope, guid: str, body: TextPlanRequest) -> PlanResultOut:
    """What the edited text would change; nothing is run."""

    def run(session) -> PlanResultOut:
        result, edited = _plan(session, scope, guid, body)
        out = _result(result)
        if result.conflicts and edited is not None:
            built, lines = _build(session, scope, guid), body.text.split("\n")
            for item, conflict in zip(out.conflicts, result.conflicts):
                _compare(item, conflict, built, edited, lines)
        return out

    return with_session(request, model, run)


@router.post(
    "/apply",
    response_model=TextApplyOutcome,
    responses={
        409: {"description": "no session"},
        400: {"model": TextRefusal, "description": "the text has errors, or eaedit refused an op"},
    },
)
def apply_text(request: Request, model: str, scope: Scope, guid: str, body: TextPlanRequest) -> TextApplyOutcome:
    """Plan the text again under the lock and run every item without a conflict as ONE ``batch``. Errors in the
    text are a 400 and nothing runs; an op eaedit refuses is a 400 as for ``POST ops``."""

    def run(workspace: Workspace) -> TextApplyOutcome:
        session = _session(workspace)
        result, edited = _plan(session, scope, guid, body)
        if result.errors:
            detail = "; ".join(f"line {e.line}: {e.message}" for e in result.errors)
            raise Refused(f"the text has errors: {detail}", errors=[_error(e).model_dump() for e in result.errors])
        conflicts = [_item(i) for i in result.conflicts]
        ops = batch_ops(result.items)

        def outcome_of(applied: int, outcome: OpOutcome | None) -> TextApplyOutcome:
            built = _build(session, scope, guid)
            view = TextView(text=format_text(built), base=fingerprints(built), scope=scope, target=guid)
            text = view.text
            if result.conflicts:  # a text with conflicts parsed: `edited` is its model
                # the model as it reads now, but the refused items as the user wrote them, where they wrote them
                text = format_text(keep_refused(built, edited, result.conflicts))
            return TextApplyOutcome(
                applied=applied,
                conflicts=conflicts,
                outcome=outcome,
                created=_created(result.items) if applied else 0,
                text=text,
                model_text=view.text,
                base=_next_base(view, result.conflicts, body.base),
            )

        if not ops:
            return outcome_of(0, None)
        try:
            ran = workspace.run("batch", {"ops": ops}, actor=ACTOR)
        except EaeditError as exc:
            raise _refused(session, exc) from None
        logged = session.log[-1]
        touched = changes.merge(changes.with_neighbours(session, [*_guids(ran), *logged.created]))
        _emit(request, model, "op", touched)
        outcome = OpOutcome(
            index=len(session.log) - 1,
            guid=ran.guid,
            guids=_guids(ran),
            warnings=[str(w) for w in ran.warnings],
            touched=touched,
        )
        return outcome_of(len(result.items), outcome)

    return with_workspace(request, model, run)
