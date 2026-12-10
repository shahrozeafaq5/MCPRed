import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from generation import Limits, Manifest, SchemaValidator
from generation.canonical import canonical, InputLimit
from generation.engine import Result
from generation.seeds import Planner


class DefensiveBoundaryTests(unittest.TestCase):
    def test_pending_nodes_charge_the_structure_budget(self):
        with self.assertRaisesRegex(InputLimit, "json_array_limit"):
            canonical([None, [None, None]], max_nodes=4)
        self.assertEqual(canonical([None, [None, None]], max_nodes=5), b"[null,[null,null]]")

    def test_manifest_rejects_container_subclasses_before_iteration(self):
        class ForeignList(list):
            def __iter__(self):
                self.fail_if_called = True
                raise AssertionError("unexpected iteration")

        with self.assertRaises(InputLimit):
            Manifest(resources=ForeignList())

    def test_configuration_requires_plain_strings(self):
        class ForeignString(str):
            pass

        with self.assertRaises(InputLimit):
            Limits(profile=ForeignString("balanced"))

    def test_local_validation_observes_schema_policy(self):
        validator = SchemaValidator(True)
        self.assertFalse(validator.valid_local({"pattern": "sample"}, "sample", Limits()))
        self.assertFalse(SchemaValidator({"unknown": True}).valid_local(True, 1, Limits()))
        self.assertTrue(validator.valid_local({"const": "sample"}, "sample", Limits()))

    def test_integral_decimal_cardinalities(self):
        for schema in (
            {"type": "string", "minLength": 2.0, "maxLength": 3.0},
            {"type": "array", "minItems": 2.0, "maxItems": 3.0, "items": {"const": 1}},
        ):
            with self.subTest(schema=schema):
                validator = SchemaValidator(schema)
                options = Planner(validator, Manifest(), Limits()).options(validator.expanded)
                self.assertTrue(options)
                self.assertTrue(all(2 <= len(value) <= 3 for value in options))

    def test_exported_metadata_has_no_aliases(self):
        result = Result((), ({"path": ["name"]},), {"limitations": ["example"]})
        result.events[0]["path"].clear()
        result.report["limitations"].clear()
        exported = result.to_dict()
        exported["events"][0]["path"].clear()
        exported["limitations"].clear()
        self.assertEqual(result.events[0]["path"], ["name"])
        self.assertEqual(result.report["limitations"], ["example"])
