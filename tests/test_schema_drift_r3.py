"""R3.2-R3.4 regression, differential and bounded-fallback tests."""
import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from discovery import schema_drift as r1
from discovery import schema_drift_r2 as r2
from discovery import schema_drift_r31 as r31
from discovery import schema_drift_r32 as r32
from discovery import schema_drift_r33 as r33
from discovery import schema_drift_r34 as r34
from discovery.schema_drift_benchmark import cases as r1_cases
from discovery.schema_drift_r2_benchmark import cases as r2_cases

D7 = "http://json-schema.org/draft-07/schema#"
D20 = "https://json-schema.org/draft/2020-12/schema"

def root(prop, dialect=D20):
    return {"$schema": dialect, "type": "object", "properties": {"value": prop}, "required": ["value"], "additionalProperties": False}

def label(engine, a, b): return engine.compare_schemas(root(a), root(b))["classification"]

class NumericTests(unittest.TestCase):
    def test_integer_is_subset_of_number(self):
        integer = {"type":"integer", "minimum":0, "maximum":10}
        number = {"type":"number", "minimum":0, "maximum":10}
        self.assertEqual(label(r32, integer, number), "expanded")
        self.assertEqual(label(r32, number, integer), "restricted")

    def test_fractional_interval_and_open_boundaries(self):
        a = {"type":"number", "minimum":0.5, "exclusiveMaximum":3.5}
        b = {"type":"number", "minimum":0.5, "maximum":3.5}
        self.assertEqual(label(r32, a, b), "expanded")
        self.assertEqual(label(r32, b, a), "restricted")

    def test_integer_rounding_of_fractional_bounds(self):
        a = {"type":"integer", "minimum":1.2, "maximum":4.8}
        b = {"type":"integer", "minimum":2, "maximum":4}
        self.assertEqual(label(r32, a, b), "equivalent")

    def test_singleton_number_is_subset_of_integer(self):
        a = {"type":"number", "minimum":2, "maximum":2}
        b = {"type":"integer", "minimum":2, "maximum":2}
        self.assertEqual(label(r32, a, b), "equivalent")

    def test_non_singleton_number_not_subset_of_integer(self):
        a = {"type":"number", "minimum":2, "maximum":3}
        b = {"type":"integer", "minimum":2, "maximum":3}
        self.assertEqual(label(r32, a, b), "restricted")

    def test_numeric_boolean_distinction(self):
        self.assertEqual(label(r32, {"type":"integer","enum":[1]}, {"type":"boolean"}), "incomparable")

    def test_numeric_enum(self):
        a = {"type":"number", "enum":[1, 2.5]}
        b = {"type":"number", "minimum":1, "maximum":2.5}
        self.assertEqual(label(r32, a, b), "expanded")

    def test_bounded_integer_range_is_subset_of_matching_enum(self):
        a = {"type":"integer", "minimum":1,"maximum":3}
        b = {"type":"integer", "enum":[1,2,3]}
        self.assertEqual(label(r32, a, b), "equivalent")

    def test_multiple_of_abstains_analytically(self):
        a = {"type":"number", "minimum":0, "maximum":10, "multipleOf":2}
        self.assertEqual(label(r32, a, a), "unknown")

    def test_old_baselines_preserved(self):
        old_cases = [
            (root({"type":"integer","minimum":0,"maximum":5}), root({"type":"integer","minimum":1,"maximum":5})),
            (root({"type":"string","minLength":2}), root({"type":"string","minLength":3})),
            (root({"type":"boolean"}), root({"type":"null"})),
        ]
        for a,b in old_cases:
            self.assertEqual(r31.compare_schemas(a,b)["classification"], r32.compare_schemas(a,b)["classification"])

class CompositionTests(unittest.TestCase):
    def test_type_union_nullable(self):
        a = {"type":["string","null"]}
        b = {"type":"string"}
        self.assertEqual(label(r33, a, b), "restricted")
        self.assertEqual(label(r33, {"type":["integer","number"]}, {"type":"number"}), "equivalent")

    def test_anyof_disjoint_scalar_branches(self):
        a = {"anyOf":[{"type":"boolean"},{"type":"null"}]}
        b = {"type":["boolean","null"]}
        self.assertEqual(label(r33, a, b), "equivalent")

    def test_allof_numeric_intersection(self):
        a = {"allOf":[{"type":"number","minimum":0},{"type":"number","maximum":5}]}
        b = {"type":"number","minimum":0,"maximum":5}
        self.assertEqual(label(r33, a, b), "equivalent")

    def test_allof_preserves_finite_numeric_enum(self):
        a = {"allOf":[{"type":"number","enum":[1,2]},{"type":"number","minimum":1,"maximum":3}]}
        b = {"type":"number","enum":[1,2]}
        self.assertEqual(label(r33, a, b), "equivalent")

    def test_anyof_integer_intervals_cover_adjacent_integer_domain(self):
        a = {"type":"integer", "minimum":-2, "maximum":2}
        b = {"anyOf":[{"type":"integer","minimum":-2,"maximum":0},{"type":"integer","minimum":1,"maximum":2}]}
        self.assertEqual(label(r33, a, b), "equivalent")

    def test_anyof_finite_intervals_do_not_cover_unbounded_integer_domain(self):
        a = {"type":"integer"}
        b = {"anyOf":[{"type":"integer","minimum":-10,"maximum":0},{"type":"integer","minimum":1,"maximum":10}]}
        self.assertEqual(label(r33, a, b), "restricted")

    def test_untyped_annotation_is_any(self):
        a = {}
        b = {"description":"no assertions"}
        self.assertEqual(label(r33, a, b), "equivalent")

    def test_untyped_assertion_abstains_analytically(self):
        self.assertEqual(label(r33, {"minimum":0}, {"type":"number","minimum":0}), "unknown")

    def test_untyped_enum_with_assertion_uses_finite_fallback(self):
        a = {"enum":[1,2], "minimum":2}
        b = {"const":2}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_oneof_overlapping_branches_uses_exactly_one(self):
        a = {"oneOf":[{"enum":[1,2]},{"enum":[2,3]}]}
        b = {"enum":[1,3]}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_oneof_defers_to_finite_fallback(self):
        a = {"oneOf":[{"const":True},{"const":False}]}
        b = {"type":"boolean"}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_finite_enum_and_not(self):
        a = {"type":"boolean", "not":{"const":True}}
        b = {"const":False}
        self.assertEqual(label(r34, a, b), "equivalent")

class FiniteFallbackTests(unittest.TestCase):
    def test_closed_object_boolean_property(self):
        a = {"type":"object", "properties":{"flag":{"type":"boolean"}}, "required":["flag"], "additionalProperties":False}
        b = {"type":"object", "properties":{"flag":{"enum":[True,False]}}, "required":["flag"], "additionalProperties":False}
        self.assertEqual(r34.compare_schemas(a,b)["classification"], "equivalent")

    def test_bounded_array_boolean_items(self):
        a = {"type":"array", "items":{"type":"boolean"}, "maxItems":2}
        b = {"type":"array", "items":{"enum":[True,False]}, "maxItems":2}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_prefix_items_and_closed_tuple_are_exhaustive(self):
        a = {"type":"array", "prefixItems":[{"type":"boolean"}], "items":False, "minItems":1, "maxItems":1}
        b = {"type":"array", "items":{"type":"boolean"}, "minItems":1, "maxItems":1}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_optional_null_property_keeps_present_null_candidate(self):
        a = {"type":"object", "properties":{"maybe":{"type":"null"}}, "additionalProperties":False}
        b = {"type":"object", "properties":{"maybe":{"enum":[None]}}, "additionalProperties":False}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_finite_integer_domain(self):
        a = {"type":"integer", "minimum":0, "maximum":3, "multipleOf":2}
        b = {"type":"integer", "enum":[0,2]}
        self.assertEqual(label(r34, a, b), "equivalent")

    def test_remote_reference_never_resolved(self):
        a = root({"$ref":"https://example.invalid/schema"})
        self.assertEqual(r34.compare_schemas(a,a)["classification"], "unknown")

    def test_draft4_remains_unknown(self):
        a = root({"type":"integer","minimum":0}, "http://json-schema.org/draft-04/schema#")
        self.assertEqual(r34.compare_schemas(a,a)["classification"], "unknown")

    def test_pattern_never_claimed(self):
        a = root({"type":"string", "pattern":"^a$"})
        self.assertEqual(r34.compare_schemas(a,a)["classification"], "unknown")

    def test_budget_abstains(self):
        a = root({"type":"integer", "minimum":0, "maximum":100000, "multipleOf":2})
        b = root({"type":"integer", "minimum":0, "maximum":100000, "multipleOf":2})
        self.assertEqual(r34.compare_schemas(a,b)["classification"], "unknown")

    def test_draft7_and_2020_cross_dialect(self):
        a = root({"type":"integer", "minimum":0, "maximum":3}, D7)
        b = root({"type":"integer", "minimum":0, "maximum":2}, D20)
        self.assertEqual(r34.compare_schemas(a,b)["classification"], "restricted")

    def test_r34_never_regresses_r31_decisions(self):
        cases = [
            (root({"type":"integer","minimum":0,"maximum":5}), root({"type":"integer","minimum":1,"maximum":5})),
            (root({"type":"string","minLength":2}), root({"type":"string","minLength":3})),
            (root({"type":"boolean"}), root({"type":"null"})),
        ]
        for a,b in cases:
            x,y = r31.compare_schemas(a,b), r34.compare_schemas(a,b)
            self.assertEqual((x["old_subset_new"],x["new_subset_old"]),(y["old_subset_new"],y["new_subset_old"]))

    def test_r34_preserves_all_frozen_r1_r2_decisions(self):
        for name, a, b, _expected in list(r1_cases()) + list(r2_cases()):
            prior = r31.compare_schemas(a, b)
            if prior["classification"] == "unknown":
                continue
            actual = r34.compare_schemas(a, b)
            self.assertEqual((prior["old_subset_new"], prior["new_subset_old"]),
                             (actual["old_subset_new"], actual["new_subset_old"]), name)

if __name__ == "__main__": unittest.main(verbosity=2)
