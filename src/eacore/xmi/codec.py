"""EA's XML attribute escaping, and note newline conversion.

EA escapes ``< > & "`` as named entities, newline and tab as ``&#xA;`` /
``&#x9;``, and writes characters its file encoding cannot hold as uppercase-hex
character references. Everything else stays raw.
"""

import re
from html import unescape

_REF = re.compile(r"&(?:#[xX][0-9A-Fa-f]+|#[0-9]+|[A-Za-z][A-Za-z0-9]*);")
_NAMED = {"&lt;": "<", "&gt;": ">", "&amp;": "&", "&quot;": '"', "&apos;": "'"}
_ENCODE = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "\n": "&#xA;", "\r": "&#xD;", "\t": "&#x9;"}


def _decode_ref(match: re.Match[str]) -> str:
    ref = match.group(0)
    if ref in _NAMED:
        return _NAMED[ref]
    if ref.startswith("&#"):
        body = ref[2:-1]
        return chr(int(body[1:], 16) if body[0] in "xX" else int(body))
    return unescape(ref)


def decode_attr(raw: str) -> str:
    """Unescape an attribute value as written in the file."""
    return _REF.sub(_decode_ref, raw)


def encode_attr(value: str, encoding: str) -> str:
    """Escape ``value`` the way EA does for a file in ``encoding``."""
    out: list[str] = []
    for ch in value:
        if ch in _ENCODE:
            out.append(_ENCODE[ch])
            continue
        try:
            ch.encode(encoding)
        except UnicodeEncodeError:
            out.append(f"&#x{ord(ch):X};")
        else:
            out.append(ch)
    return "".join(out)


def note_from_xmi(value: str) -> str:
    """XMI newline (``\\n``) to record form (``\\r\\n``)."""
    return value.replace("\r\n", "\n").replace("\n", "\r\n")


def note_to_xmi(value: str) -> str:
    """Record newline (``\\r\\n``) to XMI form (``\\n``)."""
    return value.replace("\r\n", "\n")
