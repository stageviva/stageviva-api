"""Literal, document-bound evidence references; no fuzzy quote acceptance."""
from __future__ import annotations

import copy
import hashlib
import re


def registry(source):
    prefix = "svref:" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:10] + ":"
    result = {}
    for line in source.splitlines():
        rest = line.strip()
        while rest:
            end = min(len(rest), 900)
            if end < len(rest):
                boundary = rest.rfind(" ", 0, end)
                end = boundary if boundary > 400 else end
            quote, rest = rest[:end].strip(), rest[end:].strip()
            if quote:
                result[prefix+str(len(result)+1).zfill(4)] = quote
    return result


def indexed_source(source):
    return "\n".join(f"[{reference}] {quote}" for reference, quote in registry(source).items())


def resolve(document, source):
    refs = registry(source)
    def evidence(value):
        if isinstance(value, str):
            # Models may copy the whole displayed '[id] literal text' line.
            # The document-bound ID selects the stored source, never its tail.
            # Some structured responses omit the display prefix `svref:`.
            # The complete document hash AND line id must still match exactly;
            # a bare line number or a foreign document's reference is rejected.
            match = re.fullmatch(r"\[?(?:svref:)?([0-9a-f]{10}:\d{4,})\]?(?:\s+.*)?", value.strip(), re.I | re.S)
            return refs.get("svref:" + match[1].casefold(), value) if match else value
        if isinstance(value, list):
            return [evidence(item) for item in value]
        return value
    def visit(value):
        if isinstance(value, dict):
            return {k: evidence(v) if k.endswith("evidence") else visit(v) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v) for v in value]
        return value
    return visit(copy.deepcopy(document))
