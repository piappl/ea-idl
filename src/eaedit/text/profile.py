"""The text profile a session uses: its catalogues' text sections, then the defaults eaedit ships."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from eacore.catalogue import AmbiguousStereotype, Catalogue, TextProfile, load_yaml_all
from eaedit.catalogue.merge import merge_text

DEFAULTS = Path(__file__).resolve().parents[1] / "catalogue" / "data" / "text.yaml"


@cache
def default_catalogues() -> tuple[Catalogue, ...]:
    """The shipped text sections (IDL kind words, NAF ``DataModel -> DataElement``)."""
    return tuple(load_yaml_all(DEFAULTS))


def _known(catalogues, fqname: str) -> bool:
    """Whether a loaded catalogue defines ``fqname``, or (as models often store them) its bare name."""
    try:
        return bool(catalogues.lookup(fqname) or catalogues.lookup(fqname.rpartition("::")[2]))
    except AmbiguousStereotype:
        return True


def profile_for(session) -> TextProfile:
    """The session's text profile. A kind word whose stereotype no catalogue of the session knows is dropped, so a
    model without IDL stereotypes writes ``class X:`` and reads a base named ``Struct`` as a class."""
    merged = merge_text([c.text for c in session.catalogues.catalogues] + [c.text for c in default_catalogues()])
    words = {w: st for w, st in merged.kind_words.items() if _known(session.catalogues, st)}
    return merged.model_copy(update={"kind_words": words})


def class_kind_words(profile: TextProfile) -> list[str]:
    """The kind words a class header may name (``class X(Struct):``), in profile order: a typedef's kind is written
    ``X = T`` instead, so its word is left out."""
    return [w for w, st in profile.kind_words.items() if st not in profile.typedef_stereotypes]


def matches(entry: tuple[str, str | None], fqname: str) -> bool:
    """Whether a stereotype entry ``(name, fqname)`` is ``fqname``; one stored without a profile matches by name."""
    name, fq = entry
    return fq == fqname if fq else name == fqname.rpartition("::")[2]
