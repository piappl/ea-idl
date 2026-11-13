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


class UnsupportedXmiError(ValueError):
    """The file is not an EA XMI 2.1 export."""


@dataclass(frozen=True)
class ExporterInfo:
    xmi_version: str
    exporter: str
    exporter_version: str
    exporter_id: str
    status: Literal["verified", "provisional", "unknown"]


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
        tags = scan_tags(text)
    except (ET.ParseError, ValueError) as exc:
        raise UnsupportedXmiError(f"{path} is not well-formed XML: {exc}") from exc
    elements = list(root.iter())
    if len(elements) != len(tags):
        raise UnsupportedXmiError(f"{path}: scanner found {len(tags)} tags but parser {len(elements)} elements")
    version = root.get(f"{{{_XMI_NS}}}version", "")
    if version != "2.1":
        raise UnsupportedXmiError(f"{path}: only XMI 2.1 from EA is supported (xmi:version={version!r})")
    doc = root.find(f"{{{_XMI_NS}}}Documentation")
    if doc is None or doc.get("exporter") != "Enterprise Architect":
        raise UnsupportedXmiError(f"{path}: not an Enterprise Architect export")
    exporter_id = doc.get("exporterID", "")
    info = ExporterInfo(
        xmi_version=version,
        exporter=doc.get("exporter", ""),
        exporter_version=doc.get("exporterVersion", ""),
        exporter_id=exporter_id,
        status=_status(exporter_id),
    )
    return XmiDocument(Path(path), raw, encoding, text, tags, elements, info)
