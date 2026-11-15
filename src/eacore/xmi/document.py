"""Open an EA XMI 2.1 export without altering its bytes."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

from eacore.xmi.scan import Tag, scan_tags

VERIFIED_EXPORTER_IDS: frozenset[str] = frozenset({"1628"})
_EA15_BUILDS = range(1500, 1600)

_DECL = re.compile(rb"""^\s*<\?xml[^>]*?encoding\s*=\s*(?:"([^"]+)"|'([^']+)')""")
_XMI_NS = "http://schema.omg.org/spec/XMI/2.1"
_XMI_VERSIONS = {
    _XMI_NS: "2.1",
    "http://www.omg.org/spec/XMI/20101101": "2.4",
    "http://www.omg.org/spec/XMI/20110701": "2.4.1",
    "http://www.omg.org/spec/XMI/20131001": "2.5",
}
_UML_VERSIONS = {
    **{f"http://schema.omg.org/spec/UML/{v}": v for v in ("2.0", "2.1", "2.1.1", "2.1.2", "2.2")},
    "http://www.omg.org/spec/UML/20090901": "2.3",
    "http://www.omg.org/spec/UML/20101101": "2.4",
    "http://www.omg.org/spec/UML/20110701": "2.4.1",
    "http://www.omg.org/spec/UML/20131001": "2.5",
    "http://www.omg.org/spec/UML/20161101": "2.5.1",
}
_BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
_XPDL_NS_PREFIX = "http://www.wfmc.org/"
_ADVICE = "export the package as XMI 2.1 (type 11)"


class UnsupportedXmiError(ValueError):
    """The file is not an EA XMI 2.1 export."""


@dataclass(frozen=True)
class ExporterInfo:
    xmi_version: str
    exporter: str
    exporter_version: str
    exporter_id: str
    status: Literal["verified", "provisional", "unknown"]
    uml_version: str = "2.1"
    options: frozenset[str] = frozenset()  # "no-diagrams", "stubs", "no-extensions"


@dataclass
class XmiDocument:
    path: Path
    raw: bytes
    encoding: str
    text: str
    tags: list[Tag]
    elements: list[ET.Element]
    info: ExporterInfo


def _encoding(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8"
    m = _DECL.match(raw)
    if not m:
        return "utf-8"
    return (m.group(1) or m.group(2)).decode("ascii")


def _status(exporter_id: str) -> Literal["verified", "provisional", "unknown"]:
    if exporter_id in VERIFIED_EXPORTER_IDS:
        return "verified"
    if exporter_id.isdigit() and int(exporter_id) in _EA15_BUILDS:
        return "provisional"
    return "unknown"


def _split(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, _, local = tag[1:].partition("}")
        return ns, local
    return "", tag


def _foreign_format(root: ET.Element) -> str | None:
    """The name of a format other than XMI 2.x that EA wrote, or None for an XMI 2.x root."""
    ns, local = _split(root.tag)
    if ns in _XMI_VERSIONS and local == "XMI":
        return None
    if not ns and local == "XMI":
        name = f"XMI {root.get('xmi.version', '?')}"
        exporter_version = root.findtext("XMI.header/XMI.documentation/XMI.exporterVersion") or ""
        return f"{name} for Rose" if exporter_version.strip().endswith("RR") else name
    if ns == _BPMN_NS:
        return "BPMN 2.0"
    if ns.startswith(_XPDL_NS_PREFIX):
        return "XPDL"
    if not ns and local == "Package":
        return "EA native XML"
    return f"<{root.tag}>"


def _options(root: ET.Element, xmi_ns: str) -> frozenset[str]:
    ext = next(
        (c for c in root.findall(f"{{{xmi_ns}}}Extension") if c.get("extender") == "Enterprise Architect"),
        None,
    )
    options = set()
    if ext is None or ext.find("elements") is None:
        options.add("no-extensions")
    if ext is None or ext.find("diagrams") is None:
        options.add("no-diagrams")
    if ext is not None and any(f.get("savedasstub") == "TRUE" for f in ext.iter("flags")):
        options.add("stubs")
    return frozenset(options)


def open_xmi(path: Path) -> XmiDocument:
    raw = Path(path).read_bytes()
    encoding = _encoding(raw)
    try:
        text = raw.decode(encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        raise UnsupportedXmiError(f"cannot decode {path} as {encoding}: {exc}") from exc
    text = text.removeprefix("﻿")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise UnsupportedXmiError(f"{path} is not well-formed XML: {exc}") from exc
    foreign = _foreign_format(root)
    if foreign is not None:
        raise UnsupportedXmiError(f"{path}: {foreign} is not supported; {_ADVICE}")
    try:
        tags = scan_tags(text)
    except ValueError as exc:
        raise UnsupportedXmiError(f"{path} is not well-formed XML: {exc}") from exc
    elements = list(root.iter())
    if len(elements) != len(tags):
        raise UnsupportedXmiError(f"{path}: scanner found {len(tags)} tags but parser {len(elements)} elements")
    xmi_ns, _ = _split(root.tag)
    version = _XMI_VERSIONS[xmi_ns]
    declared = root.get(f"{{{xmi_ns}}}version", "")
    if version == "2.1" and declared != "2.1":
        raise UnsupportedXmiError(f"{path}: only XMI 2.1 from EA is supported (xmi:version={declared!r})")
    # ElementTree drops namespace declarations, so the UML one is read from the root start tag.
    uml_span = tags[0].attrs.get("xmlns:uml")
    uml_ns = text[uml_span.start : uml_span.end] if uml_span else ""
    if uml_ns not in _UML_VERSIONS:
        raise UnsupportedXmiError(f"{path}: UML namespace {uml_ns or '(none)'} is not supported; {_ADVICE}")
    doc = root.find(f"{{{xmi_ns}}}Documentation")
    if doc is None or doc.get("exporter") != "Enterprise Architect":
        raise UnsupportedXmiError(f"{path}: not an Enterprise Architect export")
    exporter_id = doc.get("exporterID", "")
    info = ExporterInfo(
        xmi_version=version,
        exporter=doc.get("exporter", ""),
        exporter_version=doc.get("exporterVersion", ""),
        exporter_id=exporter_id,
        status=_status(exporter_id),
        uml_version=_UML_VERSIONS[uml_ns],
        options=_options(root, xmi_ns),
    )
    return XmiDocument(Path(path), raw, encoding, text, tags, elements, info)
