"""Synthetic boundary cases for the offline library."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from referencing.exceptions import Unresolvable
from generation import Limits, Manifest, SchemaValidator, ToolContext
from generation.canonical import InputLimit, canonical
from generation.engine import _Pool
from generation.seeds import Planner, PlanningLimit


def nested(depth):
    value = None
    for _ in range(depth):
        value = [value]
    return value


def reference_chain(count):
    defs = {str(i): {"$ref": "#/$defs/" + str(i + 1)} for i in range(count - 1)}
    defs[str(count - 1)] = True
    return {"$defs": defs, "$ref": "#/$defs/0"}


class ResourceTests(unittest.TestCase):
    def test_exact_wire_bytes(self):
        for value in [None, False, True, -3, -0.0, 1e-20, [], {}, {"a": [0, '"\n\0', "\u20ac"]}]:
            raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(canonical(value, max_bytes=len(raw)), raw)
            with patch("generation.canonical.json.dumps", side_effect=AssertionError), self.assertRaises(InputLimit):
                canonical(value, max_bytes=len(raw)-1)

    def test_numeric_identity(self):
        self.assertEqual([canonical(v) for v in (1, 1.0, 0.0, -0.0)], [b"1", b"1.0", b"0.0", b"-0.0"])

    def test_structure_boundaries(self):
        limits = Limits(max_depth=24, max_nodes=1024, max_string_chars=4096,
                        max_array_items=64, max_object_properties=128)
        for accepted, rejected in [(nested(24), nested(25)), ("x"*4096, "x"*4097),
                                   ([None]*64, [None]*65),
                                   ({str(i): i for i in range(128)}, {str(i): i for i in range(129)})]:
            limits.encode(accepted)
            with self.assertRaises(InputLimit):
                limits.encode(rejected)
        canonical([0]*4095)
        with self.assertRaises(InputLimit):
            canonical([0]*4096)

    def test_reference_budgets(self):
        self.assertEqual(SchemaValidator(reference_chain(16)).status, "supported")
        self.assertEqual(SchemaValidator(reference_chain(17)).reason, "recursive_or_deep_reference")
        # Each property costs a reference visit plus one visit to its target.
        validator = SchemaValidator(True)
        node = {"properties": {"a": {"$ref": "#/$defs/v"}}}
        self.assertEqual(validator._expand(node, {"v": True}, (), [3], 0), {"properties": {"a": True}})
        with self.assertRaisesRegex(ValueError, "reference_expansion_limit"):
            validator._expand(node, {"v": True}, (), [2], 0)

    def test_expansion_visit_ceiling(self):
        # One root, 63 groups of 64 visits each and a final 63-visit group.
        defs = {str(n): {"properties": {str(i): True for i in range(n)}}
                for n in (61, 62)}
        props = {str(i): {"$ref": "#/$defs/62"} for i in range(63)}
        props["last"] = {"$ref": "#/$defs/61"}
        validator = SchemaValidator(True)
        remaining = [4096]
        validator._expand({"properties": props}, defs, (), remaining, 0)
        self.assertEqual(remaining, [0])
        props["extra"] = True
        with self.assertRaisesRegex(ValueError, "reference_expansion_limit"):
            validator._expand({"properties": props}, defs, (), [4096], 0)

    def test_cached_option_byte_boundary(self):
        for room, expected in [(3, ["x"]), (2, [])]:
            planner = Planner(SchemaValidator(True), Manifest(), Limits())
            planner.bytes = 4 * 1024 * 1024 - room
            self.assertEqual(planner.options({"const": "x"}), expected)
            self.assertLessEqual(planner.bytes, 4 * 1024 * 1024)

    def test_schema_diagnostic_categories(self):
        for schema, reason in [({"required": [{}]}, "invalid_schema"),
                               ({"pattern": "plain"}, "unsupported_schema_keyword")]:
            for _ in range(2):
                validator = SchemaValidator(schema)
                self.assertEqual((validator.reason, validator.validate({})), (reason, "indeterminate"))
        contradictory = SchemaValidator({"minProperties": 2, "maxProperties": 1})
        self.assertEqual((contradictory.status, contradictory.validate({})), ("supported", "invalid"))

    def test_validation_diagnostics(self):
        validator = SchemaValidator(True)
        with patch.object(type(validator._validator), "is_valid", side_effect=Unresolvable(ref="local")):
            self.assertEqual(validator.validate({}), "indeterminate")
        with patch.object(type(validator._validator), "is_valid", side_effect=TypeError("internal bug")):
            with self.assertRaisesRegex(TypeError, "internal bug"):
                validator.validate({})

    def test_planner_exhaustion(self):
        planner = Planner(SchemaValidator(True), Manifest(), Limits())
        planner.work = 4095
        planner.charge()
        with self.assertRaises(PlanningLimit):
            planner.charge()
        with patch.object(planner, "raw_options", side_effect=AssertionError):
            self.assertEqual(planner.options(True), [])
        self.assertEqual(planner.work, 4096)
        self.assertFalse(planner.cache)

    def test_attempts_and_retention(self):
        schema = {"type": "object", "maxProperties": 0}
        context = ToolContext(schema=schema, tool_name="sample", source_kind="controlled_fixture",
                              scope_fingerprint="a"*64)
        def pool(**kwargs):
            return _Pool(context, Manifest(), Limits(**kwargs), SchemaValidator(schema))
        sample = pool(max_attempts=10)
        for _ in range(10):
            sample.offer({}, "ordinary", "example")
        exact = sample.bytes
        for cap, expected in [(exact, 10), (exact-1, 9)]:
            bounded = pool(max_pool_bytes=cap, max_attempts=10)
            for _ in range(20):
                bounded.offer({}, "ordinary", "example")
            self.assertEqual(len(bounded.events), expected)
            self.assertEqual(len(bounded.candidates), 1)
            self.assertEqual(bounded.counts["duplicates"], expected-1)
            self.assertLessEqual(bounded.bytes, cap)
        rejects = pool(max_attempts=10)
        for _ in range(20):
            rejects.offer({"x": 1}, "ordinary", "example")
        self.assertEqual(rejects.counts["invalid"], 10)
        self.assertEqual((rejects.bytes, rejects.events), (0, []))
