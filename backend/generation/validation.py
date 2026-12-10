"""Fail-closed Draft 2020-12 subset; no remote resolution or schema regexes."""
import json
from fractions import Fraction
from jsonschema import Draft202012Validator, FormatChecker, validators
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry
from referencing.exceptions import NoSuchResource
from .canonical import canonical, InputLimit
from .contracts import Limits

DIALECT = "https://json-schema.org/draft/2020-12/schema"
ANNOTATIONS = frozenset({"title", "description", "$comment", "default", "examples",
                         "readOnly", "writeOnly", "deprecated"})
ASSERTIONS = frozenset({"type", "enum", "const", "minimum", "maximum", "exclusiveMinimum",
                        "exclusiveMaximum", "multipleOf", "minLength", "maxLength", "format",
                        "properties", "required", "additionalProperties", "minProperties",
                        "maxProperties", "items", "minItems", "maxItems", "uniqueItems", "$ref", "$defs"})
FORMATS = frozenset({"date", "date-time", "uuid", "ipv4", "ipv6", "uri", "uri-reference"})


def _no_retrieve(uri):
    raise NoSuchResource(ref=uri)


def _multiple_of(validator, divisor, instance, schema):
    # Compare JSON-decimal representations exactly rather than binary float remainder.
    if validator.is_type(instance, "number"):
        if (Fraction(str(instance)) / Fraction(str(divisor))).denominator != 1:
            yield ValidationError("multipleOf constraint failed")


Validator = validators.extend(Draft202012Validator, {"multipleOf": _multiple_of})


class Unsupported(ValueError):
    pass


class SchemaValidator:
    def __init__(self, schema):
        self.status = "supported"
        self.reason = None
        self._validator = None
        self._expanded = None
        try:
            root = json.loads(canonical(schema))
            if type(root) not in (dict, bool):
                raise Unsupported("invalid_schema_root")
            self._inspect(root, root=True)
            # Check the original full schema only after rejecting unbounded features.
            Draft202012Validator.check_schema(root)
            defs = root.get("$defs", {}) if type(root) is dict else {}
            budget = [4096]
            expanded = self._expand(root, defs, (), budget, 0)
            # Bound retained expanded literals and depth as well as reference visits.
            canonical(expanded)
            checker = FormatChecker(formats=sorted(FORMATS & set(FormatChecker.checkers)))
            self._validator = Validator(root, registry=Registry(retrieve=_no_retrieve),
                                        format_checker=checker)
            self._expanded = expanded
        except (InputLimit, Unsupported) as error:
            self.status, self.reason = "unsupported", str(error)
        except (SchemaError, TypeError, ValueError, KeyError, RecursionError, OverflowError):
            self.status, self.reason = "unsupported", "invalid_schema"

    def _inspect(self, node, *, root=False):
        if type(node) is bool:
            return
        if type(node) is not dict:
            raise Unsupported("invalid_subschema")
        if "$schema" in node and (not root or node["$schema"] not in (DIALECT, DIALECT + "#")):
            raise Unsupported("unsupported_dialect")
        if set(node) - ASSERTIONS - ANNOTATIONS - ({"$schema"} if root else set()):
            raise Unsupported("unsupported_schema_keyword")
        if "format" in node:
            fmt = node["format"]
            if type(fmt) is not str or fmt not in FORMATS or fmt not in FormatChecker.checkers:
                raise Unsupported("unsupported_format")
        if "$ref" in node:
            ref = node["$ref"]
            # Only direct root definition pointers; no URI escape or remote retrieval.
            if type(ref) is not str or not ref.startswith("#/$defs/") or not ref[8:] or "/" in ref[8:] or "%" in ref:
                raise Unsupported("unsupported_reference")
            if set(node) - ANNOTATIONS - {"$ref", "$defs", "$schema"}:
                raise Unsupported("reference_siblings_unsupported")
        for key in ("properties", "$defs"):
            if key in node:
                if type(node[key]) is not dict:
                    raise Unsupported("invalid_schema_mapping")
                for sub in node[key].values():
                    self._inspect(sub)
        for key in ("items", "additionalProperties"):
            if key in node:
                self._inspect(node[key])

    def _expand(self, node, defs, active, budget, depth):
        budget[0] -= 1
        if budget[0] < 0 or depth > 24:
            raise Unsupported("reference_expansion_limit")
        if type(node) is bool:
            return node
        if "$ref" in node:
            raw = node["$ref"][8:]
            # Reject invalid pointer escapes; decode in JSON Pointer order.
            if any(c == "~" and (i + 1 == len(raw) or raw[i+1] not in "01") for i,c in enumerate(raw)):
                raise Unsupported("invalid_reference_pointer")
            name = raw.replace("~1", "/").replace("~0", "~")
            if name in active or len(active) >= 16:
                raise Unsupported("recursive_or_deep_reference")
            if name not in defs:
                raise Unsupported("unresolved_reference")
            return self._expand(defs[name], defs, active + (name,), budget, depth + 1)
        result = {key: val for key, val in node.items() if key not in ("$defs", "$schema", "properties", "items", "additionalProperties")}
        if "properties" in node:
            result["properties"] = {k: self._expand(v, defs, active, budget, depth+1)
                                    for k,v in sorted(node["properties"].items())}
        for key in ("items", "additionalProperties"):
            if key in node:
                result[key] = self._expand(node[key], defs, active, budget, depth+1)
        return result

    @property
    def expanded(self):
        # Return copy; do not allow mutation of validated state.
        return json.loads(canonical(self._expanded)) if self.status == "supported" else None

    def validate(self, arguments, limits=None):
        if self.status != "supported":
            return "indeterminate"
        if type(arguments) is not dict:
            return "invalid"
        try:
            (limits or Limits()).encode(arguments)
            return "valid" if self._validator.is_valid(arguments) else "invalid"
        except (InputLimit, ValueError, TypeError, RecursionError, OverflowError):
            return "indeterminate"

    def valid_local(self, node, value, limits):
        if self.status != "supported":
            return False
        checked = SchemaValidator(node)
        if checked.status != "supported":
            return False
        return checked._valid_expanded(checked._expanded, value, limits)

    def _valid_expanded(self, node, value, limits):
        # Internal planner nodes come from the preflighted expansion.
        try:
            limits.encode(value)
            return self._validator.evolve(schema=node).is_valid(value)
        except (InputLimit, ValueError, TypeError, RecursionError, OverflowError):
            return False
