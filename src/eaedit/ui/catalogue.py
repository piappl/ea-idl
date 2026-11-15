"""What the properties pane offers to pick from: stereotypes with their tags, primitive type names and the model's
classifiers.

Stereotypes come from the session's catalogues: those given to ``eaedit serve -c``, plus what the model itself uses
(inferred when the session opens), so a model without a catalogue still lists its own.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from eacore.catalogue import UNKNOWN_PROFILE
from eacore.records import Ref
from eaedit.ops.query import PRIMITIVES
from eaedit.resolve import guid_of, is_package_twin, qualified_name
from eaedit.ui.app import with_session
from eaedit.ui.schemas import Catalogue, StereotypeInfo, TagInfo, TypeOption

router = APIRouter(prefix="/api/models/{model}")

#: Element types an attribute can be typed with.
CLASSIFIERS = frozenset({"Class", "Interface", "Enumeration", "DataType", "PrimitiveType"})


def _stereotypes(session) -> list[StereotypeInfo]:
    catalogues = session.catalogues
    fqnames = catalogues.fqnames()
    named = {fq.rpartition("::")[2] for fq in fqnames if fq.rpartition("::")[0] != UNKNOWN_PROFILE}
    result = []
    for fq in fqnames:
        profile, _, name = fq.rpartition("::")
        if profile == UNKNOWN_PROFILE and name in named:
            continue  # the same stereotype, applied before its profile was known: listed under the profile
        resolved = catalogues.resolved(fq)
        if resolved is None:
            continue
        tags = [
            TagInfo(name=t.name, type=t.type or None, enum=list(t.values) or None, default=t.default or None)
            for t in resolved.tags
        ]
        result.append(StereotypeInfo(fqname=fq, name=name, applies_to=resolved.applies_to, tags=tags))
    return result


def _types(session) -> list[TypeOption]:
    rs = session.working
    options = []
    for obj in rs.records("t_object"):
        if obj.values.get("attr_object_type") not in CLASSIFIERS or is_package_twin(obj):
            continue
        name = obj.values.get("attr_name")
        if not name:
            continue
        options.append(
            TypeOption(name=name, guid=guid_of(obj), qualified_name=qualified_name(rs, Ref("t_object", obj.key)))
        )
    options.sort(key=lambda o: (o.name, o.qualified_name or ""))
    options.extend(TypeOption(name=p, guid=None, qualified_name=None) for p in sorted(PRIMITIVES))
    return options


def catalogue(session) -> Catalogue:
    return Catalogue(stereotypes=_stereotypes(session), primitives=sorted(PRIMITIVES), types=_types(session))


@router.get("/catalogue", response_model=Catalogue)
def get_catalogue(request: Request, model: str) -> Catalogue:
    return with_session(request, model, catalogue)
