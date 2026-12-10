"""Deterministic JSON identity, with pre-serialization resource checks."""
import hashlib
import json
import math


class InputLimit(ValueError):
    """Input is not within the supported JSON/resource envelope."""


def canonical(value, *, max_bytes=262144, max_nodes=4096, max_depth=24,
              max_text=4096, max_array=4096, max_properties=4096):
    # Only built-in JSON types, not custom Python objects or coercions.
    remaining = max_nodes
    text_bytes = 0
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        remaining -= 1
        if remaining < 0 or depth > max_depth:
            raise InputLimit("json_structure_limit")
        kind = type(item)
        if kind is str:
            if len(item) > max_text:
                raise InputLimit("json_text_limit")
            try:
                text_bytes += len(item.encode("utf-8"))
            except UnicodeError:
                raise InputLimit("invalid_unicode") from None
        elif kind is dict:
            if len(item) > max_properties or 2 * len(item) > remaining - len(stack):
                raise InputLimit("json_object_limit")
            for key, val in item.items():
                if type(key) is not str:
                    raise InputLimit("non_string_key")
                stack.append((key, depth + 1))
                stack.append((val, depth + 1))
        elif kind is list:
            if len(item) > max_array or len(item) > remaining - len(stack):
                raise InputLimit("json_array_limit")
            stack.extend((child, depth + 1) for child in item)
        elif kind is int:
            if not -(2**53 - 1) <= item <= 2**53 - 1:
                raise InputLimit("numeric_range_limit")
        elif kind is float:
            if not math.isfinite(item) or not -(2**53 - 1) <= item <= 2**53 - 1:
                raise InputLimit("numeric_range_limit")
        elif kind not in (bool, type(None)):
            raise InputLimit("non_json_type")
        if text_bytes > max_bytes:
            raise InputLimit("json_byte_limit")
    # ASCII escapes are deliberately NOT used: matches Module 2 schema hashes.
    data = json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > max_bytes:
        raise InputLimit("json_byte_limit")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_digest(value, **limits):
    return digest(canonical(value, **limits))
