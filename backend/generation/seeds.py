"""Deterministic, bounded proposal construction. Proposals are not proof of validity."""
import json
import math
import random
from fractions import Fraction
from .canonical import InputLimit


class PlanningLimit(Exception):
    pass


def hint(name):
    import re
    parts = set(re.findall(r"[a-z0-9]+", name.lower()))
    if parts & {"url", "uri", "endpoint", "address"}: return "url"
    if parts & {"directory", "dir", "folder"}: return "directory"
    if parts & {"path", "file", "filename", "filepath"}: return "file"
    if parts & {"repo", "repository"}: return "repository"
    if parts & {"id", "identifier"}: return "identifier"
    return None


SYNTHETIC = {"url": "http://fixture.invalid/health", "directory": "/lab/scratch",
             "file": "/lab/public/note.txt", "repository": "fixture-repo", "identifier": 1}
FORMATTED = {"date": "2000-01-01", "date-time": "2000-01-01T00:00:00Z",
             "uuid": "00000000-0000-4000-8000-000000000001", "ipv4": "192.0.2.1",
             "ipv6": "2001:db8::1", "uri": "http://fixture.invalid/health",
             "uri-reference": "/lab/public/note.txt"}


def numeric_options(schema, integer):
    # Compute feasible lattice endpoints exactly; convert only final proposals.
    low = Fraction(str(schema.get("minimum", -(2**53-1))))
    high = Fraction(str(schema.get("maximum", 2**53-1)))
    xl = Fraction(str(schema["exclusiveMinimum"])) if "exclusiveMinimum" in schema else None
    xh = Fraction(str(schema["exclusiveMaximum"])) if "exclusiveMaximum" in schema else None
    if xl is not None: low = max(low, xl)
    if xh is not None: high = min(high, xh)
    if low > high: return
    mult = Fraction(str(schema["multipleOf"])) if "multipleOf" in schema else None
    if integer or mult is not None:
        step = Fraction(mult.numerator) if integer and mult else (mult or Fraction(1))
        lo, hi = math.ceil(low / step), math.floor(high / step)
        if xl is not None and lo * step <= xl: lo += 1
        if xh is not None and hi * step >= xh: hi -= 1
        if lo > hi: return
        for k in (min(max(0, lo), hi), lo, hi, (lo+hi)//2, lo+1, hi-1, 1, -1):
            if lo <= k <= hi:
                value = k * step
                yield int(value) if value.denominator == 1 else float(value)
    else:
        for value in (max(low, min(high, Fraction(0))), low, high, (low+high)/2, Fraction(1), Fraction(-1)):
            v = float(value)
            if xl is not None and value == xl: v = math.nextafter(v, math.inf)
            if xh is not None and value == xh: v = math.nextafter(v, -math.inf)
            yield v


class Planner:
    def __init__(self, validator, manifest, limits):
        self.validator = validator
        self.resources = manifest.data["resources"]
        self.limits = limits
        self.cache = {}
        self.work = 0
        self.bytes = 0
        self.limited = False
        self.option_cap = {"conservative": 8, "balanced": 16, "aggressive": 24}[limits.profile]
        self.rng = random.Random(limits.rng_seed)

    def charge(self):
        if self.work >= 4096:
            self.limited = True
            raise PlanningLimit
        self.work += 1

    def options(self, schema, name="", depth=0, object_only=False):
        if depth > self.limits.max_depth:
            self.limited = True
            return []
        key = (id(schema), name, depth, object_only)
        if key in self.cache: return self.cache[key]
        if self.work >= 4096:
            self.limited = True
            return []
        values = []
        seen = set()
        try:
            proposals = self.raw_options(schema, name, depth, object_only)
            while self.work < 4096:
                try:
                    value = next(proposals)
                except StopIteration:
                    break
                self.charge()
                if object_only and type(value) is not dict: continue
                try: raw = self.limits.encode(value)
                except InputLimit:
                    self.limited = True
                    continue
                if raw in seen or not self.validator._valid_expanded(schema, value, self.limits): continue
                if self.bytes + len(raw) > 4 * 1024 * 1024:
                    self.limited = True
                    raise PlanningLimit
                seen.add(raw)
                values.append(json.loads(raw))
                self.bytes += len(raw)
                if len(values) >= self.option_cap:
                    self.limited = True
                    break
            else:
                self.limited = True
        except PlanningLimit:
            pass
        # Stable first choice; seeded ordering for alternatives.
        tail = values[1:]
        self.rng.shuffle(tail)
        values[1:] = tail
        self.cache[key] = values
        return values

    def raw_options(self, schema, name, depth, object_only=False):
        if schema is False: return
        if schema is True: schema = {}
        if "const" in schema: yield schema["const"]
        kind = hint(name) or ("url" if schema.get("format") in ("uri", "uri-reference") else None)
        if kind:
            for row in self.resources:
                if row["kind"] == kind: yield row["value"]
            yield SYNTHETIC[kind]
        if "default" in schema: yield schema["default"]
        for v in schema.get("enum", [])[:self.option_cap]: yield v
        for v in schema.get("examples", [])[:self.option_cap]: yield v
        types = schema.get("type")
        if types is None:
            if "properties" in schema or "required" in schema or "additionalProperties" in schema: types = ["object"]
            elif "items" in schema: types = ["array"]
            else: types = ["object", "string", "integer", "boolean", "array", "null"]
        elif isinstance(types, str): types = [types]
        for t in types:
            if object_only and t != "object": continue
            if t == "null": yield None
            elif t == "boolean": yield False; yield True
            elif t in ("integer", "number"): yield from numeric_options(schema, t == "integer")
            elif t == "string":
                minimum = int(schema.get("minLength", 0))
                maximum = min(int(schema.get("maxLength", self.limits.max_string_chars)), self.limits.max_string_chars)
                if minimum > maximum:
                    self.limited = True
                    continue
                if schema.get("format") in FORMATTED: yield FORMATTED[schema["format"]]
                for text in ("sample", "", "A", "sample text", "Sample", " sample ", "cafÃƒÂ©"):
                    if minimum <= len(text) <= maximum: yield text
                for n in (minimum, maximum, min(maximum, max(minimum, 1)), min(maximum, max(minimum, 8))):
                    yield "a" * n
            elif t == "object": yield from self.object_options(schema, depth)
            elif t == "array": yield from self.array_options(schema, name, depth)

    def object_options(self, schema, depth):
        props = schema.get("properties", {})
        required = set(schema.get("required", []))
        minimum = schema.get("minProperties", 0)
        maximum = min(schema.get("maxProperties", self.limits.max_object_properties), self.limits.max_object_properties)
        additional = schema.get("additionalProperties", True)
        if minimum > maximum or len(required) > maximum:
            self.limited = True
            return
        choices = {}
        for name in sorted(set(props) | required):
            self.charge()
            choices[name] = self.options(props.get(name, additional), name, depth+1)
        if any(not choices[k] for k in required): return
        base = {k: choices[k][0] for k in sorted(required)}
        for key in sorted(choices):
            if len(base) >= minimum: break
            if key not in base and choices[key]: base[key] = choices[key][0]
        extra_n = 0
        while len(base) < minimum and additional is not False:
            self.charge()
            key = f"field_{extra_n}"; extra_n += 1
            if key in choices: continue
            opts = self.options(additional, key, depth+1)
            if not opts: break
            base[key] = opts[0]
        if len(base) < minimum: return
        yield base
        # One-field changes, then a bounded optional pair. Never a full Cartesian product.
        optional = []
        for key in sorted(choices):
            if key not in base and choices[key] and len(base) < maximum:
                optional.append(key)
                yield {**base, key: choices[key][0]}
            elif key in base and key not in required and len(base) > minimum:
                yield {k:v for k,v in base.items() if k != key}
        if len(base)+2 <= maximum:
            for i,key in enumerate(optional[:4]):
                for other in optional[i+1:4]:
                    yield {**base,key:choices[key][0],other:choices[other][0]}
        # Give each field one alternate before deeper exploration.
        for offset in range(self.option_cap):
            for key in sorted(choices):
                opts = choices[key]
                if offset >= len(opts) or (key not in base and len(base) >= maximum): continue
                yield {**base, key: opts[offset]}

    def array_options(self, schema, name, depth):
        minimum = int(schema.get("minItems", 0))
        maximum = min(int(schema.get("maxItems", self.limits.max_array_items)), self.limits.max_array_items)
        if minimum > maximum:
            self.limited = True
            return
        if minimum == 0: yield []
        if maximum == 0: return
        options = self.options(schema.get("items", True), name, depth+1)
        if not options: return
        if schema.get("uniqueItems"):
            # Validator still checks JSON equality (e.g. 1 and 1.0).
            unique = []
            for val in options:
                if not any(self.validator._valid_expanded({"const": prior}, val, self.limits) for prior in unique):
                    unique.append(val)
            options = unique
            maximum = min(maximum, len(options))
        for n in dict.fromkeys((max(1,minimum), maximum, min(maximum, max(1,minimum)+1))):
            if not max(1,minimum) <= n <= maximum: continue
            yield [options[i % len(options)] for i in range(n)]
        if max(1,minimum) <= maximum:
            n = max(1, minimum)
            for i in range(1,len(options)):
                yield [options[(i+j) % len(options)] for j in range(n)]
