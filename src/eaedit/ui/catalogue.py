"""What the properties pane offers to pick from: stereotypes with their tags, primitive type names and the model's
classifiers.

Stereotypes come from the session's catalogues: those given to ``eaedit serve -c``, plus what the model itself uses
(inferred when the session opens), so a model without a catalogue still lists its own. The result is built from the
read index and kept with it, so it is computed once per model version however often browsers refetch it.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from eacore.catalogue import UNKNOWN_PROFILE
from eacore.records import Ref
from eaedit.ops.query import PRIMITIVES
from eaedit.resolve import guid_of, qualified_name
from eaedit.ui.app import with_session
from eaedit.ui.index import index_for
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
    """The model's classifiers from the read index (top-level ones by their package's path, computed once per
    package), then the primitives."""
    rs = session.working
    index = index_for(session)
    paths: dict = {}
    options = []
    for package_key, elements in index.elements_by_package.items():
        for obj in elements:
            name = obj.values.get("attr_name")
            if obj.values.get("attr_object_type") not in CLASSIFIERS or not name:
                continue
            if package_key not in paths:
                package = rs.get("t_package", package_key)
                paths[package_key] = (qualified_name(rs, Ref("t_package", package_key)), guid_of(package))
            path, package_guid = paths[package_key]
            options.append(
                TypeOption(name=name, guid=guid_of(obj), qualified_name=f"{path}::{name}", package=package_guid)
            )
    for nested in index.nested_by_parent.values():
        for obj in nested:
            name = obj.values.get("attr_name")
            if obj.values.get("attr_object_type") not in CLASSIFIERS or not name:
                continue
            ref = Ref("t_object", obj.key)
            package = rs.owner_package(ref)
            package_guid = guid_of(rs.resolve(Ref(package.table, package.key))) if package is not None else None
            options.append(
                TypeOption(name=name, guid=guid_of(obj), qualified_name=qualified_name(rs, ref), package=package_guid)
            )
    options.sort(key=lambda o: (o.name, o.qualified_name or ""))
    options.extend(TypeOption(name=p, guid=None, qualified_name=None, package=None) for p in sorted(PRIMITIVES))
    return options


def catalogue(session) -> Catalogue:
    """The catalogue of ``session`` as of its current version (cached with the read index)."""
    derived = index_for(session).derived
    cached = derived.get("catalogue")
    if not isinstance(cached, Catalogue):
        cached = derived["catalogue"] = Catalogue(
            stereotypes=_stereotypes(session), primitives=sorted(PRIMITIVES), types=_types(session)
        )
    return cached


@router.get("/catalogue", response_model=Catalogue)
def get_catalogue(request: Request, model: str) -> Catalogue:
    return with_session(request, model, catalogue)
