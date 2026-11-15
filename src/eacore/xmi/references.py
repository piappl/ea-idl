"""References between the copies of an XMI export, checked after a write (what the re-read of records cannot see).

A structural write must leave no reference it did not find dangling: every profile application's ``base_*``, every
EXT ``links`` entry's ``start``/``end``, every diagram object's ``subject``, every UML ``type``'s and
``annotatedElement``'s ``xmi:idref`` and every ``general``/``supplier``/``client`` names an ``xmi:id`` of the output
(or an EXT ``connector``'s ``xmi:idref``: a NoteLink has no UML element), unless the original already had as many
unresolved references from the same kind of place to that id. And thecustomprofile's stereotype/extension pairs
(PROFILE) follow its profile applications (APPs): a pair the write adds is applied by at least one APP, and an APP is
not left without the pair it had.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import islice, takewhile

from eacore.xmi.codec import decode_attr
from eacore.xmi.document import XmiDocument

_CUSTOM = "thecustomprofile"
#: attributes naming one or more (space-separated) ids, on any element
_ID_LISTS = ("general", "supplier", "client")


@dataclass
class References:
    #: every ``xmi:id`` in the document
    ids: set[str] = field(default_factory=set)
    #: (where, id) -> how many references there are: ``where`` is the element and attribute holding it
    refs: Counter[tuple[str, str]] = field(default_factory=Counter)
    #: thecustomprofile APPs by (stereotype, metaclass), and its PROFILE pairs
    apps: set[tuple[str, str]] = field(default_factory=set)
    pairs: set[tuple[str, str]] = field(default_factory=set)

    def dangling(self) -> Counter[tuple[str, str]]:
        return Counter({ref: n for ref, n in self.refs.items() if ref[1] not in self.ids})


def scan_references(doc: XmiDocument) -> References:
    """One pass over the document's tags."""
    tags, text = doc.tags, doc.text
    found = References()

    def get(tag, name: str) -> str | None:
        span = tag.attrs.get(name)
        return None if span is None else decode_attr(text[span.start : span.end])

    model = next((t.index for t in tags if t.name == "uml:Model" and t.parent == 0), -1)
    custom = {t.index for t in tags if t.name == "uml:Profile" and get(t, "nsPrefix") == _CUSTOM}
    for tag in tags:
        parent = tags[tag.parent] if tag.parent is not None else None
        own = get(tag, "xmi:id")
        if own and (parent is None or parent.name != "links"):  # a links entry is a copy, named by its connector's id
            found.ids.add(own)
        if tag.parent == model and tag.parent >= 0 and tag.name != "packagedElement":
            bases = [name for name in tag.attrs if name.startswith("base_")]
            for name in bases:
                value = get(tag, name)
                if value:
                    found.refs[(f"<{tag.name} {name}>", value)] += 1
            prefix, _, local = tag.name.partition(":")
            if prefix == _CUSTOM and len(bases) == 1:
                found.apps.add((get(tag, "__EAStereoName") or local, bases[0][len("base_") :]))
        for name in _ID_LISTS:
            for value in (get(tag, name) or "").split():
                found.refs[(f"<{tag.name} {name}>", value)] += 1
        if tag.name in ("type", "annotatedElement"):
            value = get(tag, "xmi:idref")
            if value:
                found.refs[(f"<{tag.name} xmi:idref>", value)] += 1
        if parent is None:
            continue
        if tag.name == "connector" and parent.name == "connectors":
            # EA's extension copy of a connector: a NoteLink has no UML element, its EXT connector is its only one
            ref = get(tag, "xmi:idref")
            children = takewhile(lambda c: c.start < tag.close_end, islice(tags, tag.index + 1, None))
            if ref and any(
                c.parent == tag.index and c.name == "properties" and get(c, "ea_type") == "NoteLink" for c in children
            ):
                found.ids.add(ref)
        if parent.name == "links":
            for name in ("start", "end"):
                value = get(tag, name)
                if value:
                    found.refs[(f"<links/{tag.name} {name}>", value)] += 1
        elif tag.name == "element" and parent.name == "elements" and parent.parent is not None:
            if tags[parent.parent].name == "diagram":
                value = get(tag, "subject")
                if value:
                    found.refs[("<diagram element subject>", value)] += 1
        elif tag.name == "ownedEnd" and parent.parent in custom and get(parent, "xmi:type") == "uml:Extension":
            # a pair's extension is "<metaclass>_<stereotype>", its end typed by the stereotype
            extension, stereotype = get(parent, "xmi:id") or "", get(tag, "type")
            if stereotype and extension.endswith("_" + stereotype):
                found.pairs.add((stereotype, extension[: -len(stereotype) - 1]))
    return found


def check_references(before: References, after: References) -> list[str]:
    """What the write broke: references left dangling that were not, and PROFILE pairs out of step with the APPs."""
    problems = [
        f"{where} names {value}, which is not in the output"
        for where, value in sorted(after.dangling() - before.dangling())  # only counts that grew
    ]
    for name, meta in sorted(after.pairs - before.pairs):
        if (name, meta) not in after.apps:
            problems.append(f"thecustomprofile stereotype {name} on {meta} is added with no profile application")
    for name, meta in sorted(after.apps & (before.pairs - after.pairs)):
        problems.append(f"profile applications of {name} on {meta} are left without their thecustomprofile stereotype")
    return problems
