"""Extract bounded, static declarations from JSON Schema documents."""

import re
from heapq import nsmallest
from json import JSONEncoder
from math import isfinite
from urllib.parse import unquote


_MAX_DEPTH = 24
_MAX_NODES = 256
_MAX_KEYWORDS = 64
_MAX_VALUE_NODES = 256
_MAX_TEXT_LENGTH = 4096
_MAX_SEMANTICS_BYTES = 256 * 1024
_BYTE_LIMIT = {"code": "semantics_byte_limit", "path": "", "keyword": None}
_JSON_ENCODER = JSONEncoder(allow_nan=False)
_ENVELOPE_BYTES = len(_JSON_ENCODER.encode({
    "status": "partially_supported", "parameters": [], "limitations": [_BYTE_LIMIT],
}))

_DIALECTS = {
    f"{scheme}://json-schema.org/{path}": draft
    for scheme in ("http", "https")
    for path, draft in (
        ("draft-04/schema", "4"),
        ("draft-06/schema", "6"),
        ("draft-07/schema", "7"),
        ("draft/2019-09/schema", "2019-09"),
        ("draft/2020-12/schema", "2020-12"),
    )
}
_LEGACY_REF_DRAFTS = {"4", "6", "7"}
_TYPES = {"array", "boolean", "integer", "null", "number", "object", "string"}
_CONSTRAINTS = (
    "default", "enum", "const", "minimum", "maximum", "exclusiveMinimum",
    "exclusiveMaximum", "multipleOf", "minLength", "maxLength", "pattern",
    "format", "minItems", "maxItems", "uniqueItems", "minProperties",
    "maxProperties", "required",
)
_COMPOSITIONS = {"allOf", "anyOf", "oneOf", "not", "if", "then", "else"}
_STRUCTURAL = {"properties", "items", "prefixItems", "additionalItems", "additionalProperties"}
_NUMERIC = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"}
_COUNTS = {"minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"}
_METADATA = {
    "$schema", "$id", "$anchor", "$dynamicAnchor", "$recursiveAnchor", "$ref",
    "$comment", "$defs", "definitions", "title", "description", "examples",
    "deprecated", "readOnly", "writeOnly",
}


def _pointer(path, *tokens):
    return path + "".join(
        "/" + str(token).replace("~", "~0").replace("/", "~1") for token in tokens
    )


def _valid_text(value):
    return isinstance(value, str) and len(value) <= _MAX_TEXT_LENGTH


def _bounded_value(value, depth=0, remaining=_MAX_VALUE_NODES):
    """Count a small JSON literal while retaining its exact value for the caller."""
    if remaining < 1 or depth > _MAX_DEPTH:
        return None
    if value is None or isinstance(value, bool) or _valid_text(value):
        return 1
    if isinstance(value, int):
        return 1 if value.bit_length() <= _MAX_TEXT_LENGTH else None
    if isinstance(value, float):
        return 1 if isfinite(value) else None
    if not isinstance(value, (dict, list)) or len(value) >= remaining:
        return None
    if isinstance(value, dict) and not all(_valid_text(key) for key in value):
        return None
    count = 1
    for child in value.values() if isinstance(value, dict) else value:
        size = _bounded_value(child, depth + 1, remaining - count)
        if size is None:
            return None
        count += size
    return count


def _valid_constraint(keyword, value, draft):
    if keyword in _COUNTS:
        integer = type(value) is int or isinstance(value, float) and value.is_integer()
        return integer and value >= 0
    if keyword in {"exclusiveMinimum", "exclusiveMaximum"} and draft == "4":
        return isinstance(value, bool)
    if keyword in _NUMERIC:
        return type(value) in (int, float) and (keyword != "multipleOf" or value > 0)
    if keyword in {"pattern", "format"}:
        return isinstance(value, str)
    if keyword == "enum":
        return isinstance(value, list)
    if keyword == "uniqueItems":
        return isinstance(value, bool)
    if keyword == "required":
        return (isinstance(value, list) and all(isinstance(name, str) for name in value)
                and len(set(value)) == len(value))
    return True


class _SemanticsByteLimit(Exception):
    """Stop extraction when the next declaration cannot fit in the budget."""


class _Extractor:
    def __init__(self, schema):
        self.schema = schema
        self.parameters = []
        self.limitations = []
        self.remaining = _MAX_NODES
        self.remaining_bytes = _MAX_SEMANTICS_BYTES - _ENVELOPE_BYTES
        self.usable = False
        self.node_limit_reported = False

    def charge(self, value):
        # Reserve a separator and count each emitted JSON fragment, including
        # repeated literals and paths, before it is attached to the output.
        self.remaining_bytes -= 2
        for chunk in _JSON_ENCODER.iterencode(value):
            self.remaining_bytes -= len(chunk)
            if self.remaining_bytes < 0:
                raise _SemanticsByteLimit

    def set_value(self, mapping, key, value):
        self.charge({key: value})
        mapping[key] = value

    def limit(self, code, path, keyword=None, detail=None):
        if code == "node_limit":
            if self.node_limit_reported:
                return
            self.node_limit_reported = True
        issue = {"code": code, "path": path, "keyword": keyword}
        if detail is not None:
            issue["detail"] = detail
        self.charge(issue)
        self.limitations.append(issue)

    def claim(self, path, depth):
        if self.remaining == 0:
            self.limit("node_limit", path)
            return False
        self.remaining -= 1
        if depth > _MAX_DEPTH:
            self.limit("depth_limit", path)
            return False
        return True

    def resolve(self, ref, path, scoped, active, draft):
        if not _valid_text(ref):
            self.limit("unresolved_reference", path, "$ref", "Invalid or oversized reference")
            return None
        if not ref.startswith("#"):
            self.limit("external_reference", path, "$ref", ref)
            return None
        if scoped:
            self.limit("unsupported_reference_scope", path, "$ref", ref)
            return None
        try:
            if re.search(r"%(?![0-9A-Fa-f]{2})", ref):
                raise ValueError
            fragment = unquote(ref[1:], errors="strict")
        except (UnicodeError, ValueError):
            self.limit("unresolved_reference", path, "$ref", ref)
            return None
        if fragment and not fragment.startswith("/"):
            self.limit("unsupported_reference_fragment", path, "$ref", ref)
            return None
        tokens = fragment.split("/")[1:]
        if len(tokens) > 2 * _MAX_DEPTH:
            self.limit("reference_pointer_limit", path, "$ref", ref)
            return None
        target = self.schema
        target_path = ""
        id_keyword = "id" if draft == "4" else "$id"
        try:
            for token in tokens:
                if re.search(r"~(?![01])", token):
                    raise ValueError
                token = token.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict):
                    target = target[token]
                elif isinstance(target, list) and re.fullmatch(r"0|[1-9][0-9]{0,9}", token):
                    target = target[int(token)]
                else:
                    raise ValueError
                target_path = _pointer(target_path, token)
                if isinstance(target, dict) and isinstance(target.get(id_keyword), str):
                    self.limit("unsupported_reference_scope", path, "$ref", ref)
                    return None
            if not isinstance(target, (dict, bool)):
                raise ValueError
        except (IndexError, KeyError, ValueError):
            self.limit("unresolved_reference", path, "$ref", ref)
            return None
        if target_path in active:
            self.limit("recursive_reference", path, "$ref", ref)
            return None
        return target, target_path

    def walk(self, schema, path="", schema_path="", instance_path=(), parent_path=None,
             kind="root", name=None, required=None, depth=0, active=frozenset(),
             draft="2020-12", scoped=False):
        if not self.claim(path, depth):
            return
        record = {
            "path": path,
            "schema_path": schema_path,
            "parent_path": parent_path,
            "instance_path": list(instance_path),
            "kind": kind,
            "name": name,
            "required": required,
            "declared_types": [],
            "constraints": {},
        }
        self.charge(record)
        self.parameters.append(record)
        if not self.populate(record, schema, schema_path, depth, active, draft, scoped):
            self.parameters.pop()

    def populate(self, record, schema, source, depth, active, draft, scoped):
        path = record["path"]
        active = active | {source}
        if isinstance(schema, bool) and draft != "4":
            if record["schema_path"] != source:
                self.set_value(record, "schema_path", source)
            self.set_value(record, "boolean_schema", schema)
            self.usable = True
            return True
        if not isinstance(schema, dict):
            self.limit("invalid_schema", path)
            return False
        if "$schema" in schema:
            dialect = schema["$schema"]
            draft = _DIALECTS.get(dialect.removesuffix("#")) if _valid_text(dialect) else None
            if draft is None:
                self.limit("unsupported_dialect", path, "$schema", dialect if _valid_text(dialect) else None)
                return False
        if record["schema_path"] != source:
            self.set_value(record, "schema_path", source)
        id_keyword = "id" if draft == "4" else "$id"
        scoped = scoped or (source != "" and isinstance(schema.get(id_keyword), str))
        keys = set(nsmallest(_MAX_KEYWORDS, filter(_valid_text, schema)))
        if len(schema) > _MAX_KEYWORDS:
            self.limit("keyword_limit", path)
        metadata = _METADATA | {id_keyword}
        if "$ref" in schema:
            ref = schema["$ref"]
            if _valid_text(ref):
                if "references" in record:
                    self.charge(ref)
                    record["references"].append(ref)
                else:
                    self.set_value(record, "references", [ref])
            target = self.resolve(ref, path, scoped, active, draft)
            siblings = bool(keys - metadata) or len(schema) > _MAX_KEYWORDS
            if siblings and draft in _LEGACY_REF_DRAFTS:
                self.limit("ignored_reference_siblings", path, "$ref")
            if not siblings or draft in _LEGACY_REF_DRAFTS:
                if target is not None and self.claim(path, depth + 1):
                    target_schema, target_path = target
                    self.populate(record, target_schema, target_path, depth + 1, active, draft, False)
                return True
            self.limit("uncombined_reference_siblings", path, "$ref")
            if target is not None:
                target_schema, target_path = target
                self.walk(target_schema, _pointer(path, "$ref"), target_path,
                          record["instance_path"], path, "reference", depth=depth + 1,
                          active=active, draft=draft)

        self.keyword_declarations(record, schema, keys, metadata, draft)
        self.children(record, schema, source, depth, active, draft, scoped)
        return True

    def keyword_declarations(self, record, schema, keys, metadata, draft):
        path = record["path"]
        constraints = record["constraints"]
        if "type" in schema:
            declared = schema["type"]
            types = [declared] if isinstance(declared, str) else declared
            if (isinstance(types, list) and 0 < len(types) <= len(_TYPES)
                    and all(_valid_text(value) and value in _TYPES for value in types)
                    and len(set(types)) == len(types)):
                self.set_value(record, "declared_types", list(types))
                self.usable = True
            else:
                self.limit("invalid_keyword", path, "type")
        for keyword in _CONSTRAINTS:
            if keyword not in schema:
                continue
            value = schema[keyword]
            if _bounded_value(value) is None:
                self.limit("value_limit", path, keyword)
            elif keyword == "const" and draft == "4":
                self.limit("unsupported_keyword_form", path, keyword)
            elif not _valid_constraint(keyword, value, draft):
                self.limit("invalid_keyword", path, keyword)
            else:
                self.set_value(constraints, keyword, value)
                self.usable = True
        known = metadata | _STRUCTURAL | set(_CONSTRAINTS) | {"type"}
        for keyword in sorted(keys - known):
            code = "unsupported_composition" if keyword in _COMPOSITIONS else "unsupported_keyword"
            self.limit(code, path, keyword)
        if any(not _valid_text(key) for key in schema):
            self.limit("invalid_keyword", path)

    def children(self, record, schema, source, depth, active, draft, scoped):
        path = record["path"]

        def visit(child, tokens, segment, kind, name=None, required=None):
            self.walk(child, _pointer(path, *tokens), _pointer(source, *tokens),
                      record["instance_path"] + [segment], path, kind, name, required,
                      depth + 1, active, draft, scoped)

        if "properties" in schema:
            properties = schema["properties"]
            if not isinstance(properties, dict):
                self.limit("invalid_keyword", path, "properties")
            else:
                self.usable = True
                required = set(record["constraints"].get("required", ()))
                known = "required" not in schema or "required" in record["constraints"]
                names = nsmallest(self.remaining, filter(_valid_text, properties))
                if self.remaining < len(properties):
                    self.limit("node_limit", _pointer(path, "properties"), "properties")
                for name in names:
                    if not self.remaining:
                        self.limit("node_limit", _pointer(path, "properties"), "properties")
                        break
                    visit(properties[name], ("properties", name), name, "property", name,
                          name in required if known else None)
                if any(not _valid_text(name) for name in properties):
                    self.limit("invalid_property_name", path, "properties")

        modern = draft == "2020-12"
        tuple_keyword = "prefixItems" if modern else "items"
        tuple_items = schema.get(tuple_keyword)
        if isinstance(tuple_items, list):
            kind = "prefix_item" if modern else "tuple_item"
            for index, child in enumerate(tuple_items):
                if not self.remaining:
                    self.limit("node_limit", _pointer(path, tuple_keyword), tuple_keyword)
                    break
                visit(child, (tuple_keyword, index), index, kind)
        elif modern and "prefixItems" in schema:
            self.limit("invalid_keyword", path, "prefixItems")
        if not modern and "prefixItems" in schema:
            self.limit("unsupported_keyword_form", path, "prefixItems")

        items_keyword = "additionalItems" if not modern and isinstance(tuple_items, list) else "items"
        for keyword, kind in ((items_keyword, "items"), ("additionalProperties", "additional_properties")):
            if keyword not in schema:
                continue
            child = schema[keyword]
            if isinstance(child, bool):
                if draft != "4" or keyword != "items":
                    self.set_value(record["constraints"], keyword, child)
                    self.usable = True
                if draft == "4" and keyword != "items":
                    continue
            visit(child, (keyword,), {"kind": kind}, kind)
        if "additionalItems" in schema and items_keyword != "additionalItems":
            self.limit("unsupported_keyword_form", path, "additionalItems")


def extract_parameter_semantics(schema):
    """Return declarations and extraction limitations for a JSON-decoded schema.

    ``path`` is an RFC 6901 pointer in the schema as expanded at the use site.
    ``schema_path`` points into the supplied document. ``instance_path`` is a
    list of property strings, tuple indices, and selector dictionaries for
    homogeneous items or additional properties. ``required`` applies within
    the immediate containing object when the value is a property.
    The retained result is bounded by its ASCII JSON size, counting every
    reference use separately when it contributes to the output.
    """
    extractor = _Extractor(schema)
    status = "supported"
    try:
        extractor.walk(schema)
    except _SemanticsByteLimit:
        extractor.limitations.append(dict(_BYTE_LIMIT))
        status = "partially_supported"
    else:
        if extractor.limitations:
            status = "partially_supported" if extractor.usable else "unsupported"
    return {"status": status, "parameters": extractor.parameters, "limitations": extractor.limitations}
