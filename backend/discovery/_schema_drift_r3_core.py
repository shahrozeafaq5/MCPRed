"""Shared conservative semantic-domain machinery for MCPRed R3.2-R3.4."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import hashlib
import itertools
import math

from . import schema_drift as r1
from . import schema_drift_r31 as r31

MAX_DEPTH = 12
MAX_BRANCHES = 64
MAX_FINITE_VALUES = 2048
MAX_FINITE_WORK = 20000
ANNOTATIONS = set(r1.ANNOTATIONS) | {"$id", "$anchor", "$dynamicAnchor", "$vocabulary"}
DIALECTS = {
    "assumed-2020-12": "2020-12",
    "draft6": "draft6",
    "draft7": "draft7",
    "2019-09": "2019-09",
    "2020-12": "2020-12",
}

class Unsupported(r1.Unsupported):
    pass

@dataclass(frozen=True)
class AnyDomain:
    pass

@dataclass(frozen=True)
class EmptyDomain:
    pass

ANY = AnyDomain()
EMPTY = EmptyDomain()

@dataclass(frozen=True)
class ScalarDomain:
    kind: str
    lo: Fraction | int | None = None
    hi: Fraction | int | None = None
    lo_inc: bool = True
    hi_inc: bool = True
    finite: frozenset | None = None
    empty: bool = False

@dataclass(frozen=True)
class ArrayDomain:
    items: object
    lo: int
    hi: int | None
    empty: bool = False

@dataclass(frozen=True)
class ObjectDomain:
    props: dict
    required: frozenset
    additional: bool
    empty: bool = False

    def domain(self, name):
        return self.props.get(name, ANY if self.additional else EMPTY)

@dataclass(frozen=True)
class UnionDomain:
    branches: tuple

@dataclass(frozen=True)
class IntersectionDomain:
    branches: tuple


def _frac(value):
    if type(value) is int:
        return Fraction(value)
    if type(value) is float and math.isfinite(value):
        return Fraction.from_float(value)
    raise Unsupported("numeric value is not a finite built-in int/float")


def _value_key(value):
    if value is None: return ("null", None)
    if type(value) is bool: return ("boolean", value)
    if type(value) is str: return ("string", value)
    if type(value) in (int, float): return ("numeric", _frac(value))
    raise Unsupported("R3 analytical enum values must be scalar; use finite fallback")


def _empty(domain):
    if domain is EMPTY: return True
    if isinstance(domain, ScalarDomain): return domain.empty or domain.finite == frozenset()
    if isinstance(domain, (ObjectDomain, ArrayDomain)): return domain.empty
    if isinstance(domain, UnionDomain): return all(_empty(x) for x in domain.branches)
    if isinstance(domain, IntersectionDomain): return any(_empty(x) for x in domain.branches)
    return False


def _annotation_only(schema):
    return not (set(schema) - ANNOTATIONS - {"$schema"})


def _check_annotations(schema):
    for key in ("title", "description", "$comment"):
        if key in schema and type(schema[key]) is not str:
            raise Unsupported("invalid annotation: " + key)
    for key in ("deprecated", "readOnly", "writeOnly"):
        if key in schema and type(schema[key]) is not bool:
            raise Unsupported("invalid annotation: " + key)
    if "examples" in schema and type(schema["examples"]) is not list:
        raise Unsupported("invalid examples annotation")


def _integer_bounds(schema):
    lo = hi = None
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key not in schema: continue
        value = _frac(schema[key])
        if key == "minimum": n, inc, lower = math.ceil(value), True, True
        elif key == "exclusiveMinimum": n, inc, lower = math.floor(value) + 1, True, True
        elif key == "maximum": n, inc, lower = math.floor(value), True, False
        else: n, inc, lower = math.ceil(value) - 1, True, False
        if lower: lo = n if lo is None else max(lo, n)
        else: hi = n if hi is None else min(hi, n)
    return lo, hi


def _numeric_bounds(schema):
    lo = hi = None
    li = ui = True
    if "minimum" in schema: lo = _frac(schema["minimum"])
    if "exclusiveMinimum" in schema:
        x = _frac(schema["exclusiveMinimum"])
        if lo is None or x > lo: lo, li = x, False
        elif x == lo: li = False
    if "maximum" in schema: hi = _frac(schema["maximum"])
    if "exclusiveMaximum" in schema:
        x = _frac(schema["exclusiveMaximum"])
        if hi is None or x < hi: hi, ui = x, False
        elif x == hi: ui = False
    return lo, hi, li, ui


def _scalar_contains(domain, key):
    if domain.empty: return False
    if domain.finite is not None: return key in domain.finite
    kind, value = key
    if domain.kind == "integer":
        if kind != "numeric" or value.denominator != 1: return False
        return (domain.lo is None or value >= domain.lo) and (domain.hi is None or value <= domain.hi)
    if domain.kind == "number":
        if kind != "numeric": return False
        if domain.lo is not None and (value < domain.lo or (value == domain.lo and not domain.lo_inc)): return False
        if domain.hi is not None and (value > domain.hi or (value == domain.hi and not domain.hi_inc)): return False
        return True
    if domain.kind == "string":
        if kind != "string": return False
        n = len(value)
        return (domain.lo is None or n >= domain.lo) and (domain.hi is None or n <= domain.hi)
    if domain.kind == "boolean": return kind == "boolean"
    if domain.kind == "null": return kind == "null"
    return False


def _scalar(schema, kind):
    allowed = set(ANNOTATIONS) | {"type", "enum", "const"}
    if kind in ("integer", "number"):
        allowed |= {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}
        if "multipleOf" in schema:
            raise Unsupported("multipleOf requires exact discrete-domain fallback")
        if kind == "integer":
            lo, hi = _integer_bounds(schema)
            d = ScalarDomain(kind, lo, hi, True, True, empty=lo is not None and hi is not None and lo > hi)
        else:
            lo, hi, li, ui = _numeric_bounds(schema)
            empty = lo is not None and hi is not None and (lo > hi or (lo == hi and not (li and ui)))
            d = ScalarDomain(kind, lo, hi, li, ui, empty=empty)
    elif kind == "string":
        allowed |= {"minLength", "maxLength"}
        lo, hi = 0, None
        for key in ("minLength", "maxLength"):
            if key not in schema: continue
            value = schema[key]
            if type(value) is not int or value < 0:
                raise Unsupported("string length must be a nonnegative integer")
            if key == "minLength": lo = value
            else: hi = value
        d = ScalarDomain(kind, lo, hi, empty=hi is not None and lo > hi)
    elif kind == "boolean":
        d = ScalarDomain(kind, finite=frozenset({("boolean", True), ("boolean", False)}))
    elif kind == "null":
        d = ScalarDomain(kind, finite=frozenset({("null", None)}))
    else:
        raise Unsupported("unsupported scalar type: " + str(kind))
    extra = set(schema) - allowed
    if extra:
        raise Unsupported("unsupported scalar keywords: " + ", ".join(sorted(extra)))
    if "enum" in schema:
        values = schema["enum"]
        if type(values) is not list or not 1 <= len(values) <= r1.MAX_ENUM:
            raise Unsupported("unsupported enum size")
        keys = frozenset(_value_key(x) for x in values)
        d = ScalarDomain(d.kind, d.lo, d.hi, d.lo_inc, d.hi_inc,
                         frozenset(x for x in keys if _scalar_contains(d, x)), d.empty)
    if "const" in schema:
        key = _value_key(schema["const"])
        d = ScalarDomain(d.kind, d.lo, d.hi, d.lo_inc, d.hi_inc,
                         frozenset({key}) if _scalar_contains(d, key) else frozenset(), d.empty)
    if d.lo is not None and d.hi is not None:
        if d.lo > d.hi or (d.lo == d.hi and not (d.lo_inc and d.hi_inc)):
            return EMPTY
    if d.finite == frozenset() or d.empty: return EMPTY
    return d


def _parse(schema, dialect, *, root=False, depth=0, mode=2):
    if depth > MAX_DEPTH: raise Unsupported("schema recursion budget exceeded")
    if schema is True: return ANY
    if schema is False: return EMPTY
    if type(schema) is not dict: raise Unsupported("schema node must be an object or boolean")
    _check_annotations(schema)
    if root:
        d = r31.dialect(schema)
        if d not in DIALECTS: raise Unsupported("unsupported schema dialect: " + d)
        if schema.get("type") != "object": raise Unsupported("MCP input schema root must declare type object")
    elif "$schema" in schema:
        raise Unsupported("nested $schema is unsupported")

    if mode >= 3:
        if "anyOf" in schema:
            if set(schema) - (set(ANNOTATIONS) | {"$schema", "anyOf"}):
                # Intersections with sibling assertions are handled by R3.4 finite fallback.
                raise Unsupported("anyOf with sibling assertions requires finite fallback")
            branches = schema["anyOf"]
            if type(branches) is not list or not branches or len(branches) > MAX_BRANCHES:
                raise Unsupported("invalid or oversized anyOf")
            return _make_union(tuple(_parse(x, dialect, depth=depth+1, mode=mode) for x in branches))
        if "oneOf" in schema or "not" in schema:
            raise Unsupported("oneOf/not require exact finite-domain evaluation")
        if "allOf" in schema:
            if set(schema) - (set(ANNOTATIONS) | {"$schema", "allOf"}):
                raise Unsupported("allOf with sibling assertions requires finite fallback")
            branches = schema["allOf"]
            if type(branches) is not list or not branches or len(branches) > MAX_BRANCHES:
                raise Unsupported("invalid or oversized allOf")
            parsed = tuple(_parse(x, dialect, depth=depth+1, mode=mode) for x in branches)
            return _intersect_many(parsed)

    if _annotation_only(schema): return ANY
    t = schema.get("type")
    if t is None:
        if "enum" in schema or "const" in schema:
            if set(schema) - (set(ANNOTATIONS) | {"$schema", "enum", "const"}):
                raise Unsupported("untyped enum with sibling assertions requires finite fallback")
            vals = schema.get("enum", [schema.get("const")])
            if type(vals) is not list or not 1 <= len(vals) <= r1.MAX_ENUM:
                raise Unsupported("invalid untyped enum")
            keys = frozenset(_value_key(v) for v in vals)
            if "const" in schema:
                ck = _value_key(schema["const"]); keys = keys & {ck}
            return ScalarDomain("finite", finite=keys, empty=not keys)
        raise Unsupported("untyped assertion keywords require exact finite fallback")

    if mode >= 3 and type(t) is list:
        if not t or len(t) > 8 or any(type(x) is not str for x in t) or len(set(t)) != len(t):
            raise Unsupported("invalid type union")
        branches = []
        for item in t:
            clone = dict(schema); clone["type"] = item
            branches.append(_parse(clone, dialect, depth=depth+1, mode=mode))
        return _make_union(tuple(branches))
    if type(t) is not str: raise Unsupported("invalid schema type")

    if t in ("integer", "number", "string", "boolean", "null"):
        return _scalar(schema, t)

    if t == "object":
        allowed = set(ANNOTATIONS) | {"type", "properties", "required", "additionalProperties"}
        if root: allowed.add("$schema")
        extra = set(schema) - allowed
        if extra: raise Unsupported("unsupported object keywords: " + ", ".join(sorted(extra)))
        props = schema.get("properties", {})
        req = schema.get("required", [])
        additional = schema.get("additionalProperties", True)
        if type(props) is not dict or len(props) > r1.MAX_PROPERTIES or type(req) is not list or len(req) > r1.MAX_PROPERTIES or type(additional) is not bool:
            raise Unsupported("unsupported object shape")
        if any(type(k) is not str for k in req) or len(set(req)) != len(req): raise Unsupported("invalid required list")
        parsed = {k: _parse(v, dialect, depth=depth+1, mode=mode) for k, v in props.items()}
        empty = any(_empty(parsed.get(k, ANY if additional else EMPTY)) for k in req)
        return ObjectDomain(parsed, frozenset(req), additional, empty)

    if t == "array":
        allowed = set(ANNOTATIONS) | {"type", "items", "minItems", "maxItems"}
        extra = set(schema) - allowed
        if extra: raise Unsupported("unsupported array keywords: " + ", ".join(sorted(extra)))
        lo, hi = schema.get("minItems", 0), schema.get("maxItems")
        if type(lo) is not int or lo < 0 or (hi is not None and (type(hi) is not int or hi < 0)):
            raise Unsupported("invalid array cardinality")
        if hi is not None and lo > hi: return EMPTY
        items = _parse(schema.get("items", True), dialect, depth=depth+1, mode=mode)
        if _empty(items): hi = 0
        return ArrayDomain(items, lo, hi, hi is not None and lo > hi)

    raise Unsupported("unsupported JSON Schema type: " + t)


def _make_union(branches):
    flat = []
    for branch in branches:
        if branch is ANY: return ANY
        if _empty(branch): continue
        if isinstance(branch, UnionDomain): flat.extend(branch.branches)
        else: flat.append(branch)
    if not flat: return EMPTY
    # JSON Schema integer is a subset of number; a number branch absorbs integer branches.
    nums = [x for x in flat if isinstance(x, ScalarDomain) and x.kind == "number" and x.finite is None]
    flat = [branch for branch in flat if not (
        isinstance(branch, ScalarDomain) and branch.kind == "integer"
        and any(_scalar_subset(branch, number) for number in nums)
    )]
    unique = []
    for item in flat:
        if item not in unique: unique.append(item)
    if len(unique) == 1: return unique[0]
    if len(unique) > MAX_BRANCHES: raise Unsupported("union branch budget exceeded")
    return UnionDomain(tuple(unique))


def _intersect_scalar(a, b):
    if a is EMPTY or b is EMPTY: return EMPTY
    if not isinstance(a, ScalarDomain) or not isinstance(b, ScalarDomain): return None
    if a.finite is not None:
        vals = frozenset(x for x in a.finite if _scalar_contains(b, x))
        return ScalarDomain("finite", finite=vals, empty=not vals) if vals else EMPTY
    if b.finite is not None: return _intersect_scalar(b, a)
    numeric = {"integer", "number"}
    if a.kind in numeric and b.kind in numeric:
        kind = "integer" if "integer" in (a.kind, b.kind) else "number"
        if kind == "integer":
            # Intersect with integer points, converting numeric endpoints to integer bounds.
            lo, hi = None, None
            for d in (a, b):
                if d.kind == "integer": dl, dh = d.lo, d.hi
                else:
                    dl = None if d.lo is None else (math.floor(d.lo)+1 if not d.lo_inc else math.ceil(d.lo))
                    dh = None if d.hi is None else (math.ceil(d.hi)-1 if not d.hi_inc else math.floor(d.hi))
                lo = dl if lo is None else (lo if dl is None else max(lo, dl))
                hi = dh if hi is None else (hi if dh is None else min(hi, dh))
            return EMPTY if lo is not None and hi is not None and lo > hi else ScalarDomain("integer", lo, hi)
        lo, hi = _max_lower(a, b), _min_upper(a, b)
        if _invalid_interval(lo, hi): return EMPTY
        return ScalarDomain("number", lo[0], hi[0], lo[1], hi[1])
    if a.kind != b.kind: return EMPTY
    if a.kind in ("boolean", "null"):
        vals = a.finite & b.finite
        return ScalarDomain(a.kind, finite=vals, empty=not vals) if vals else EMPTY
    if a.kind == "string":
        lo = max(x for x in (a.lo, b.lo) if x is not None) if a.lo is not None or b.lo is not None else None
        hi = min(x for x in (a.hi, b.hi) if x is not None) if a.hi is not None or b.hi is not None else None
        return EMPTY if lo is not None and hi is not None and lo > hi else ScalarDomain("string", lo, hi)
    return None


def _max_lower(a, b):
    vals = [(a.lo, a.lo_inc), (b.lo, b.lo_inc)]
    vals = [x for x in vals if x[0] is not None]
    if not vals: return (None, True)
    v = max(x[0] for x in vals)
    return v, all(inc for x, inc in vals if x == v)


def _min_upper(a, b):
    vals = [(a.hi, a.hi_inc), (b.hi, b.hi_inc)]
    vals = [x for x in vals if x[0] is not None]
    if not vals: return (None, True)
    v = min(x[0] for x in vals)
    return v, all(inc for x, inc in vals if x == v)


def _invalid_interval(lo, hi):
    return lo[0] is not None and hi[0] is not None and (lo[0] > hi[0] or (lo[0] == hi[0] and not (lo[1] and hi[1])))


def _intersect_many(branches):
    current = ANY
    for branch in branches:
        if branch is ANY: continue
        if branch is EMPTY: return EMPTY
        if current is ANY: current = branch; continue
        if isinstance(current, ScalarDomain) and isinstance(branch, ScalarDomain):
            current = _intersect_scalar(current, branch)
            if current is None: raise Unsupported("allOf intersection not analytically supported")
            continue
        if isinstance(current, UnionDomain):
            candidates = []
            for x in current.branches:
                item = _intersect_scalar(x, branch) if isinstance(x, ScalarDomain) and isinstance(branch, ScalarDomain) else None
                if item is None: raise Unsupported("allOf union intersection requires finite fallback")
                if item is not EMPTY: candidates.append(item)
            current = _make_union(tuple(candidates))
            continue
        raise Unsupported("allOf structural intersection requires finite fallback")
    return current


def _scalar_subset(a, b):
    if _empty(a): return True
    if _empty(b): return False
    if b.finite is not None:
        if a.finite is not None: return a.finite <= b.finite
        if a.kind == "integer" and a.lo is not None and a.hi is not None:
            if a.hi - a.lo + 1 > len(b.finite): return False
            return all(_scalar_contains(b, ("numeric", Fraction(n))) for n in range(a.lo, a.hi + 1))
        if a.kind == "number" and a.lo is not None and a.hi is not None and a.lo == a.hi and a.lo_inc and a.hi_inc:
            return _scalar_contains(b, ("numeric", a.lo))
        if a.kind == "string" and a.lo == 0 and a.hi == 0:
            return _scalar_contains(b, ("string", ""))
        return False
    if a.finite is not None:
        return all(_scalar_contains(b, x) for x in a.finite)
    if a.kind == "finite": return all(_scalar_contains(b, x) for x in a.finite)
    if a.kind not in ("integer", "number") or b.kind not in ("integer", "number"):
        if a.kind != b.kind: return False
        if a.kind in ("boolean", "null"): return a.finite <= b.finite
        if a.kind == "string":
            return (b.lo is None or (a.lo is not None and a.lo >= b.lo)) and (b.hi is None or (a.hi is not None and a.hi <= b.hi))
        return False
    if a.kind == "integer":
        # Every source integer must satisfy target numeric/integer bounds.
        if b.kind == "integer":
            return (b.lo is None or (a.lo is not None and a.lo >= b.lo)) and (b.hi is None or (a.hi is not None and a.hi <= b.hi))
        first = a.lo
        last = a.hi
        if b.lo is not None:
            min_int = math.ceil(b.lo) if b.lo_inc else math.floor(b.lo) + 1
            if first is None or first < min_int: return False
        if b.hi is not None:
            max_int = math.floor(b.hi) if b.hi_inc else math.ceil(b.hi) - 1
            if last is None or last > max_int: return False
        return True
    # A non-singleton real interval cannot be a subset of the integer lattice.
    if b.kind == "integer":
        return a.lo is not None and a.hi is not None and a.lo == a.hi and a.lo.denominator == 1 and a.lo_inc and a.hi_inc and (b.lo is None or a.lo >= b.lo) and (b.hi is None or a.hi <= b.hi)
    # Real interval inclusion, respecting open/closed endpoints.
    lower_ok = b.lo is None or (a.lo is not None and (a.lo > b.lo or (a.lo == b.lo and (not a.lo_inc or b.lo_inc))))
    upper_ok = b.hi is None or (a.hi is not None and (a.hi < b.hi or (a.hi == b.hi and (not a.hi_inc or b.hi_inc))))
    return lower_ok and upper_ok


def _subset_union(a, b):
    if isinstance(a, UnionDomain):
        outcomes = [_subset(branch, b) for branch in a.branches]
        return all(outcomes)
    # Exact finite source values can be checked against the complete target union.
    if isinstance(a, ScalarDomain) and a.finite is not None:
        return all(any(_subset(ScalarDomain("finite", finite=frozenset({v})), x) for x in b.branches) for v in a.finite)
    # Sufficient proof: every source branch fits inside at least one target branch.
    if isinstance(b, UnionDomain):
        try:
            if any(_subset(a, branch) for branch in b.branches): return True
        except Unsupported:
            pass
        # Numeric target intervals may collectively cover an integer source interval.
        if isinstance(a, ScalarDomain) and a.kind == "integer":
            target_ints = []
            for branch in b.branches:
                if not isinstance(branch, ScalarDomain): continue
                if branch.finite is not None:
                    for kind, value in branch.finite:
                        if kind == "numeric" and value.denominator == 1:
                            target_ints.append((int(value), int(value)))
                elif branch.kind == "integer":
                    target_ints.append((branch.lo, branch.hi))
                elif branch.kind == "number":
                    lo = None if branch.lo is None else (math.ceil(branch.lo) if branch.lo_inc else math.floor(branch.lo)+1)
                    hi = None if branch.hi is None else (math.floor(branch.hi) if branch.hi_inc else math.ceil(branch.hi)-1)
                    if lo is None or hi is None or lo <= hi: target_ints.append((lo, hi))
            if _integer_interval_covered(a.lo, a.hi, target_ints): return True
            if target_ints: return False
        raise Unsupported("union inclusion requires finite fallback or stronger partition proof")
    raise Unsupported("union inclusion not provable analytically")


def _integer_interval_covered(lo, hi, intervals):
    intervals = sorted(intervals, key=lambda x: float("-inf") if x[0] is None else x[0])
    merged = []
    for a, b in intervals:
        if not merged: merged.append([a, b]); continue
        p, q = merged[-1]
        if q is None or a is None or a <= q + 1:
            merged[-1][1] = None if q is None or b is None else max(q, b)
        else: merged.append([a, b])
    for a, b in merged:
        starts = (lo is None and a is None) or (lo is not None and (a is None or a <= lo))
        ends = (hi is None and b is None) or (hi is not None and (b is None or b >= hi))
        if starts and ends: return True
    return False


def _subset(a, b):
    if a is EMPTY or _empty(a) or b is ANY: return True
    if a is ANY or b is EMPTY or _empty(b): return False
    if isinstance(b, UnionDomain): return _subset_union(a, b)
    if isinstance(a, UnionDomain): return all(_subset(x, b) for x in a.branches)
    if isinstance(a, ScalarDomain) and isinstance(b, ScalarDomain): return _scalar_subset(a, b)
    if isinstance(a, ObjectDomain) and isinstance(b, ObjectDomain):
        if not b.required <= a.required or (a.additional and not b.additional): return False
        return all(_subset(a.domain(k), b.domain(k)) for k in a.props.keys() | b.props.keys() | a.required | b.required)
    if isinstance(a, ArrayDomain) and isinstance(b, ArrayDomain):
        if a.lo < b.lo or (b.hi is not None and (a.hi is None or a.hi > b.hi)): return False
        return a.hi == 0 or _subset(a.items, b.items)
    if isinstance(a, (ObjectDomain, ArrayDomain)) or isinstance(b, (ObjectDomain, ArrayDomain)):
        return False
    return False


def _relation(ab, ba):
    return "equivalent" if ab and ba else "expanded" if ab else "restricted" if ba else "incomparable"


def compare_analytic(old, new, mode=2):
    try:
        old_raw = r1._check_json(old); new_raw = r1._check_json(new)
        d_old, d_new = r31.dialect(old), r31.dialect(new)
        if d_old not in DIALECTS or d_new not in DIALECTS:
            raise Unsupported("unsupported schema dialect")
        if type(old) is not dict or type(new) is not dict:
            raise Unsupported("MCP input schema root must be object")
        a = _parse(old, d_old, root=True, mode=mode)
        b = _parse(new, d_new, root=True, mode=mode)
        ab, ba = _subset(a, b), _subset(b, a)
        label = ("identical" if old_raw == new_raw else "equivalent") if ab and ba else _relation(ab, ba)
        return {"classification": label, "old_subset_new": ab, "new_subset_old": ba,
                "old_unsatisfiable": _empty(a), "new_unsatisfiable": _empty(b),
                "old_hash": hashlib.sha256(old_raw).hexdigest(), "new_hash": hashlib.sha256(new_raw).hexdigest(),
                "old_dialect": d_old, "new_dialect": d_new, "method": "analytic-r3." + str(mode)}
    except (r1.Unsupported, Unsupported, RecursionError, ValueError, OverflowError, TypeError) as exc:
        return {"classification": "unknown", "reason": str(exc) or type(exc).__name__,
                "old_subset_new": None, "new_subset_old": None, "method": "analytic-r3." + str(mode)}
