"""R3.4: hybrid analytical comparison with exact bounded finite fallback.

The fallback is exhaustive only when finite_candidates proves a finite superset
of every accepted instance. It never samples and never retrieves references.
"""
from __future__ import annotations

import copy
import itertools
import json
import math
from fractions import Fraction

from . import schema_drift as r1
from . import schema_drift_r31 as r31
from . import schema_drift_r33 as r33
from ._schema_drift_r3_core import Unsupported, compare_analytic

MAX_CANDIDATES = 2048
MAX_WORK = 20000
MAX_DEPTH = 8

class FiniteUnsupported(ValueError):
    pass


def _dialect_validator(schema):
    from jsonschema import Draft6Validator, Draft7Validator, Draft201909Validator, Draft202012Validator
    name = r31.dialect(schema)
    mapping = {"draft6": Draft6Validator, "draft7": Draft7Validator,
               "2019-09": Draft201909Validator, "2020-12": Draft202012Validator,
               "assumed-2020-12": Draft202012Validator}
    if name not in mapping: raise FiniteUnsupported("unsupported dialect: " + name)
    return mapping[name]


def _walk(schema, depth=0):
    if depth > MAX_DEPTH: raise FiniteUnsupported("finite fallback depth exceeded")
    if type(schema) is bool: return
    if type(schema) is not dict: raise FiniteUnsupported("invalid schema node")
    allowed = {"$schema", "$id", "$anchor", "$dynamicAnchor", "title", "description", "$comment", "default", "examples", "deprecated", "readOnly", "writeOnly", "type", "enum", "const", "multipleOf", "maximum", "exclusiveMaximum", "minimum", "exclusiveMinimum", "maxLength", "minLength", "maxItems", "minItems", "uniqueItems", "items", "additionalItems", "maxProperties", "minProperties", "required", "properties", "additionalProperties", "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "contains", "prefixItems", "minContains", "maxContains"}
    unknown = set(schema) - allowed
    if unknown: raise FiniteUnsupported("unknown or unsupported assertion keywords: " + ", ".join(sorted(unknown)))
    if depth and "$schema" in schema: raise FiniteUnsupported("nested $schema is unsupported")
    if "$anchor" in schema or "$dynamicAnchor" in schema: raise FiniteUnsupported("anchors without local reference support are not evaluated")
    if isinstance(schema.get("items"), list):
        raise FiniteUnsupported("tuple items are outside finite fallback contract")
    for key, value in schema.items():
        if key in ("$ref", "$dynamicRef", "$recursiveRef"):
            raise FiniteUnsupported("references are not resolved by the offline fallback")
        if key in ("pattern", "patternProperties", "format"):
            raise FiniteUnsupported("pattern/format semantics are outside the exact fallback contract")
        if key in ("properties", "$defs", "definitions", "dependentSchemas") and type(value) is dict:
            for child in value.values(): _walk(child, depth+1)
        elif key in ("items", "additionalItems", "additionalProperties", "propertyNames", "contains", "not", "if", "then", "else", "contentSchema"):
            if type(value) in (dict, bool): _walk(value, depth+1)
        elif key in ("allOf", "anyOf", "oneOf", "prefixItems") and type(value) is list:
            for child in value: _walk(child, depth+1)


def _freeze(value):
    if value is None: return ("null",)
    if type(value) is bool: return ("bool", value)
    if type(value) is int: return ("number", Fraction(value))
    if type(value) is float:
        if not math.isfinite(value): raise FiniteUnsupported("nonfinite candidate")
        return ("number", Fraction.from_float(value))
    if type(value) is str: return ("string", value)
    if type(value) is list: return ("array", tuple(_freeze(x) for x in value))
    if type(value) is dict: return ("object", tuple(sorted((k, _freeze(v)) for k, v in value.items())))
    raise FiniteUnsupported("candidate is not JSON data")


def _fraction(value):
    if type(value) is int: return Fraction(value)
    if type(value) is float and math.isfinite(value): return Fraction.from_float(value)
    raise FiniteUnsupported("numeric bound is not finite built-in int/float")


def _integer_values(schema):
    lo = hi = None
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key not in schema: continue
        x = _fraction(schema[key])
        if key == "minimum": n, lower = math.ceil(x), True
        elif key == "exclusiveMinimum": n, lower = math.floor(x)+1, True
        elif key == "maximum": n, lower = math.floor(x), False
        else: n, lower = math.ceil(x)-1, False
        if lower: lo = n if lo is None else max(lo, n)
        else: hi = n if hi is None else min(hi, n)
    if lo is None or hi is None: raise FiniteUnsupported("integer domain is not bounded")
    if hi < lo: return []
    if hi-lo+1 > MAX_CANDIDATES: raise FiniteUnsupported("integer enumeration budget exceeded")
    return list(range(lo, hi+1))


def _number_singleton(schema):
    if "minimum" not in schema or "maximum" not in schema:
        raise FiniteUnsupported("number domain is not a proven singleton")
    lo, hi = _fraction(schema["minimum"]), _fraction(schema["maximum"])
    if lo != hi or "exclusiveMinimum" in schema or "exclusiveMaximum" in schema:
        raise FiniteUnsupported("number domain is not a proven singleton")
    if lo.denominator == 1: return [lo.numerator]
    f = float(lo)
    if Fraction.from_float(f) != lo: raise FiniteUnsupported("singleton is not exactly representable as JSON float")
    return [f]


def _product(options, limit):
    out = []
    for combo in itertools.product(*options):
        out.append(combo)
        if len(out) > limit: raise FiniteUnsupported("finite Cartesian product budget exceeded")
    return out


def finite_candidates(schema, depth=0, work=None):
    if work is None: work = [0]
    work[0] += 1
    if work[0] > MAX_WORK: raise FiniteUnsupported("finite fallback work budget exceeded")
    if depth > MAX_DEPTH: raise FiniteUnsupported("finite fallback depth exceeded")
    if schema is False: return []
    if schema is True: raise FiniteUnsupported("true schema is unbounded")
    if type(schema) is not dict: raise FiniteUnsupported("invalid schema node")

    # enum/const is always a complete finite superset, regardless of other assertions.
    if "const" in schema: return [copy.deepcopy(schema["const"])]
    if "enum" in schema:
        if type(schema["enum"]) is not list or len(schema["enum"]) > MAX_CANDIDATES:
            raise FiniteUnsupported("enum candidate budget exceeded")
        return copy.deepcopy(schema["enum"])

    # A finite alternative union is complete only when every branch is finite.
    for composition in ("anyOf", "oneOf"):
        if composition in schema and type(schema[composition]) is list and schema[composition]:
            try:
                values = []
                for branch in schema[composition]:
                    values.extend(finite_candidates(branch, depth+1, work))
                    if len(values) > MAX_CANDIDATES: raise FiniteUnsupported("composition candidate budget exceeded")
                return values
            except FiniteUnsupported:
                # A separately declared finite type may still provide a complete superset.
                if "type" not in schema and "allOf" not in schema: raise

    # A finite allOf conjunct bounds the complete intersection.
    if "allOf" in schema:
        if type(schema["allOf"]) is not list or not schema["allOf"]:
            raise FiniteUnsupported("invalid allOf")
        for branch in schema["allOf"]:
            try: return finite_candidates(branch, depth+1, work)
            except FiniteUnsupported: pass

    t = schema.get("type")
    if type(t) is list:
        if not t or len(t) > 8: raise FiniteUnsupported("invalid type union")
        values = []
        for item in t:
            clone = dict(schema); clone["type"] = item
            values.extend(finite_candidates(clone, depth+1, work))
            if len(values) > MAX_CANDIDATES: raise FiniteUnsupported("type-union candidate budget exceeded")
        return values
    if t == "boolean": return [False, True]
    if t == "null": return [None]
    if t == "integer": return _integer_values(schema)
    if t == "number": return _number_singleton(schema)
    if t == "string" and schema.get("maxLength") == 0: return [""]
    if t == "string": raise FiniteUnsupported("unconstrained string domain is infinite")
    if t == "object":
        if "patternProperties" in schema: raise FiniteUnsupported("patternProperties has an unbounded name domain")
        if schema.get("maxProperties") == 0: return [{}]
        if schema.get("additionalProperties", True) is not False:
            raise FiniteUnsupported("object additionalProperties is not closed")
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if type(props) is not dict or type(required) is not list or any(type(x) is not str for x in required):
            raise FiniteUnsupported("invalid object properties/required")
        if len(props) > 16: raise FiniteUnsupported("finite object property budget exceeded")
        options = []
        names = []
        for name, child in props.items():
            try: vals = finite_candidates(child, depth+1, work)
            except FiniteUnsupported:
                if name in required: raise
                # Optional unconstrained properties still create infinitely many objects.
                raise FiniteUnsupported("optional property has an infinite value domain: " + name)
            if name in required and not vals: return []
            names.append(name)
            options.append([(True, x) for x in vals] if name in required else [(False, None)] + [(True, x) for x in vals])
        out = []
        for combo in _product(options, MAX_CANDIDATES):
            obj = {}
            for name, (present, value) in zip(names, combo):
                if present: obj[name] = value
            if set(required) <= set(obj): out.append(obj)
        return out
    if t == "array":
        mn = schema.get("minItems", 0); mx = schema.get("maxItems")
        items = schema.get("items", True)
        prefix = schema.get("prefixItems", [])
        if type(mn) is not int or mn < 0 or type(prefix) is not list: raise FiniteUnsupported("invalid array cardinality/prefixItems")
        if mx == 0: return [] if mn > 0 else [[]]
        if items is False and not prefix:
            if mn > 0: return []
            return [[]]
        if mx is None:
            if items is False:
                mx = len(prefix)
                if mx < mn: return []
            else: raise FiniteUnsupported("array length is unbounded")
        elif items is False:
            mx = min(mx, len(prefix))
            if mx < mn: return []
        if type(mx) is not int or mx > 12: raise FiniteUnsupported("array length budget exceeded")
        if mx < mn: return []
        if type(items) is list: raise FiniteUnsupported("tuple items are outside finite fallback contract")
        out = []
        for length in range(mn, mx+1):
            per_position = []
            for index in range(length):
                child = prefix[index] if index < len(prefix) else items
                if child is False: per_position = []; break
                per_position.append(finite_candidates(child, depth+1, work))
            if length and not per_position: continue
            options = per_position if length else []
            combos = _product(options, MAX_CANDIDATES) if length else [()]
            if len(combos) + len(out) > MAX_CANDIDATES: raise FiniteUnsupported("array candidate budget exceeded")
            out.extend(list(x) for x in combos)
        return out
    raise FiniteUnsupported("schema has no finite candidate-generating constraint")


def _check_dialect_keywords(schema, dialect, depth=0):
    if type(schema) is bool: return
    if type(schema) is not dict: raise FiniteUnsupported("invalid schema node")
    if depth and "$schema" in schema: raise FiniteUnsupported("nested $schema is unsupported")
    if dialect not in ("2020-12", "assumed-2020-12") and "prefixItems" in schema:
        raise FiniteUnsupported("prefixItems is outside the selected dialect")
    if dialect in ("draft6", "draft7") and ({"minContains", "maxContains"} & set(schema)):
        raise FiniteUnsupported("minContains/maxContains require a newer dialect")
    if dialect in ("draft6",) and ({"if", "then", "else"} & set(schema)):
        raise FiniteUnsupported("conditional keywords require Draft 7 or newer")
    if dialect in ("2019-09", "2020-12") and "additionalItems" in schema:
        raise FiniteUnsupported("additionalItems is outside this modern-dialect contract")
    for key, value in schema.items():
        if key in ("properties",) and type(value) is dict:
            for child in value.values(): _check_dialect_keywords(child, dialect, depth+1)
        elif key in ("allOf", "anyOf", "oneOf", "prefixItems") and type(value) is list:
            for child in value: _check_dialect_keywords(child, dialect, depth+1)
        elif key in ("items", "additionalItems", "additionalProperties", "contains", "not", "if", "then", "else") and type(value) in (dict, bool):
            _check_dialect_keywords(value, dialect, depth+1)


def _validator(schema):
    _walk(schema)
    dialect = r31.dialect(schema)
    _check_dialect_keywords(schema, dialect)
    cls = _dialect_validator(schema)
    cls.check_schema(schema)
    from jsonschema import validators, ValidationError
    def exact_multiple(validator, divisor, instance, _schema):
        if validator.is_type(instance, "number") and _fraction(instance) % _fraction(divisor):
            yield ValidationError("not an exact multiple")
    return validators.extend(cls, {"multipleOf": exact_multiple})(schema)


def _finite_compare(old, new):
    # Reuse the frozen structural/text budgets before any validator traversal.
    r1._check_json(old); r1._check_json(new)
    try:
        from jsonschema import Draft6Validator, Draft7Validator, Draft201909Validator, Draft202012Validator  # noqa: F401
    except ImportError as exc:
        raise FiniteUnsupported("jsonschema is required for exact finite fallback") from exc
    _walk(old); _walk(new)
    va, vb = _validator(old), _validator(new)
    ca = finite_candidates(old); cb = finite_candidates(new)
    if len(ca) + len(cb) > MAX_CANDIDATES * 2:
        raise FiniteUnsupported("combined candidate budget exceeded")
    accepted_a = {_freeze(x) for x in ca if va.is_valid(x)}
    accepted_b = {_freeze(x) for x in cb if vb.is_valid(x)}
    ab, ba = accepted_a <= accepted_b, accepted_b <= accepted_a
    label = "equivalent" if ab and ba else "expanded" if ab else "restricted" if ba else "incomparable"
    raw_a, raw_b = r1._check_json(old), r1._check_json(new)
    if ab and ba and raw_a == raw_b: label = "identical"
    return {"classification": label, "old_subset_new": ab, "new_subset_old": ba,
            "old_unsatisfiable": not accepted_a, "new_unsatisfiable": not accepted_b,
            "old_hash": __import__("hashlib").sha256(raw_a).hexdigest(),
            "new_hash": __import__("hashlib").sha256(raw_b).hexdigest(),
            "old_dialect": r31.dialect(old), "new_dialect": r31.dialect(new),
            "method": "exact-finite-r3.4", "evidence": {
                "old_candidate_superset_size": len(ca), "new_candidate_superset_size": len(cb),
                "old_accepted_size": len(accepted_a), "new_accepted_size": len(accepted_b),
                "validator_old": type(va).__name__, "validator_new": type(vb).__name__,
                "exhaustive": True}}


def compare_schemas(old, new):
    analytic = r33.compare_schemas(old, new)
    if analytic.get("classification") != "unknown":
        analytic["method"] = "analytic-r3.4"
        return analytic
    try:
        result = _finite_compare(old, new)
        result["analytic_abstention"] = analytic.get("reason")
        return result
    except Exception as exc:
        return {"classification": "unknown", "old_subset_new": None, "new_subset_old": None,
                "reason": str(exc) or type(exc).__name__, "analytic_abstention": analytic.get("reason"),
                "method": "r3.4-abstained"}
