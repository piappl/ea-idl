"""How the text names an element: bare where that is unambiguous, else by the shortest dotted package path.

A bare name means the element of that name in the text's own package (the section's), else the only element of
that name in the model. A dotted name ``p.q.Name`` means the element called ``Name`` whose package path ends with
``p.q``; ``reference`` writes the shortest such path that names exactly one element.

Where such a path would hold a part that is not a Python name (``core msg``, ``class``), the reference is the
element's EA qualified name instead, ``Model::core msg::Message``, which the text writes as a string.
"""

from __future__ import annotations

from collections.abc import Iterable

from eacore.records import Key, Record, Ref
from eaedit.text.notation import ELEMENT_WORDS, NOTATION_NAMES, is_name


class Names:
    def __init__(self, session, index, reserved: Iterable[str] = ()) -> None:
        self.index = index
        #: Words a bare name must not be (the profile's kind words, the notation's own names).
        self.reserved = frozenset(reserved) | NOTATION_NAMES | frozenset(ELEMENT_WORDS)
        self._paths: dict[Key, tuple[str, ...]] = {}
        parent_of: dict[Key, Key | None] = {}
        names: dict[Key, str] = {}
        for parent, children in index.children_packages.items():
            for p in children:
                parent_of[p.key] = parent
                names[p.key] = p.values.get("attr_name") or ""
        for key in names:
            path, current, seen = [], key, set()
            while current is not None and current in names and current not in seen:
                seen.add(current)
                path.append(names[current])
                current = parent_of.get(current)
            self._paths[key] = tuple(reversed(path))
        below_root = {key: path[1:] or path for key, path in self._paths.items()}
        taken: dict[tuple[str, ...], int] = {}
        for path in below_root.values():
            taken[path] = taken.get(path, 0) + 1
        #: Dotted section path per package: below the model root, unless two packages share it.
        self._sections = {
            key: ".".join(path if taken[path] == 1 else self._paths[key]) for key, path in below_root.items()
        }

    # --- packages ---

    def path(self, package: Key | None) -> tuple[str, ...]:
        """Full package path, the model root first."""
        return self._paths.get(package, ())

    def section(self, package: Key | None) -> str:
        """The dotted path a diagram text's section marker names (``core.data``)."""
        return self._sections.get(package, "")

    def package_of(self, element: Record) -> Key | None:
        package = element.values.get("attr_package_id")
        return package.key if isinstance(package, Ref) else None

    def package_path(self, element: Record) -> tuple[str, ...]:
        return self.path(self.package_of(element))

    def find_section(self, text: str) -> list[Key]:
        """Packages a section marker names: by section path, else by full path."""
        found = [key for key, section in self._sections.items() if section == text]
        return found or [key for key, path in self._paths.items() if ".".join(path) == text]

    # --- elements ---

    def reference(self, element: Record, package: Key | None) -> str:
        """How text in ``package`` names ``element``."""
        name = element.values.get("attr_name") or ""
        candidates = self.index.elements_by_name.get(name, [])
        if not is_name(name):
            return self.qualified(element)
        if name not in self.reserved:
            local = [c for c in candidates if self.package_of(c) == package]
            if local == [element] or (not local and candidates == [element]):
                return name
        path = self.package_path(element)
        for size in range(1, len(path) + 1):
            suffix = path[-size:]
            if [c for c in candidates if self.package_path(c)[-size:] == suffix] == [element]:
                return ".".join((*suffix, name)) if all(map(is_name, suffix)) else self.qualified(element)
        return name  # two elements of one name in one package: no path tells them apart

    def qualified(self, element: Record) -> str:
        """The element's EA qualified name: package path from the model root, then its name."""
        return "::".join((*self.package_path(element), element.values.get("attr_name") or ""))

    def resolve(self, text: str, package: Key | None) -> list[Record]:
        """Elements ``text`` may name from ``package`` (exactly one when it is unambiguous)."""
        if "::" in text:
            *path, name = text.split("::")
            wanted = tuple(path)
            return [c for c in self.index.elements_by_name.get(name, []) if self.package_path(c) == wanted]
        *prefix, name = text.split(".")
        candidates = self.index.elements_by_name.get(name, [])
        if not prefix:
            if name in self.reserved:
                return []
            local = [c for c in candidates if self.package_of(c) == package]
            return local or list(candidates)
        suffix = tuple(prefix)
        return [c for c in candidates if self.package_path(c)[-len(suffix) :] == suffix]
