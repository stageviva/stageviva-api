"""Literal, document-bound evidence references; no fuzzy quote acceptance."""
from __future__ import annotations

import copy
import hashlib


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
            ref = value.strip().strip("[]").casefold()
            return refs.get(ref, value)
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
