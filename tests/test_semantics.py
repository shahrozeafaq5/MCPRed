"""Static JSON Schema semantics extraction checks."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from discovery.semantics import extract_parameter_semantics
from discovery.profiler import generate_fingerprint, profile_tool
from mcp.types import Tool


class ParameterSemanticsTests(unittest.TestCase):
    def extract(self, schema):
        result = extract_parameter_semantics(schema)
        # Result must be plain JSON-compatible data and deterministic.
        self.assertEqual(json.loads(json.dumps(result, sort_keys=True)), result)
        self.assertEqual(extract_parameter_semantics(schema), result)
        return result

    def test_basic_parameters_required_types_and_constraints(self):
        schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 20, "pattern": "^[a-z]+$"},
                "count": {"type": "integer", "minimum": 1, "maximum": 9, "default": 3, "enum": [1, 3, 5]},
                "mode": {"type": "string", "const": "safe"},
            },
            "required": ["query"],
            "additionalProperties": False,
        }
        original = copy.deepcopy(schema)
        result = self.extract(schema)
        self.assertEqual(result["status"], "supported")
        self.assertEqual(result["limitations"], [])
        by_name = {p["name"]: p for p in result["parameters"] if p["kind"] == "property"}
        self.assertEqual(set(by_name), {"query", "count", "mode"})
        self.assertTrue(by_name["query"]["required"])
        self.assertFalse(by_name["count"]["required"])
        self.assertEqual(by_name["query"]["declared_types"], ["string"])
        self.assertEqual(by_name["count"]["constraints"], {
            "minimum": 1, "maximum": 9, "default": 3, "enum": [1, 3, 5]
        })
        self.assertEqual(by_name["mode"]["constraints"]["const"], "safe")
        self.assertEqual(schema, original)

    def test_nested_object_array_and_additional_properties(self):
        result = self.extract({
            "type": "object", "properties": {
                "config": {"type": "object", "properties": {
                    "enabled": {"type": "boolean"},
                    "labels": {"type": "array", "items": {"type": "string", "minLength": 1}},
                }, "required": ["enabled"]},
                "values": {"type": "array", "items": {"type": "number"}},
            }, "additionalProperties": {"type": "string"}
        })
        self.assertEqual(result["status"], "supported")
        by_instance = {json.dumps(p["instance_path"], sort_keys=True): p for p in result["parameters"]}
        self.assertIn('["config"]', by_instance)
        self.assertTrue(by_instance['["config", "enabled"]']["required"])
        labels_items = '["config", "labels", {"kind": "items"}]'
        values_items = '["values", {"kind": "items"}]'
        self.assertEqual(by_instance[labels_items]["kind"], "items")
        self.assertEqual(by_instance[labels_items]["declared_types"], ["string"])
        self.assertEqual(by_instance[values_items]["declared_types"], ["number"])
        self.assertTrue(any(p["kind"] == "additional_properties" for p in result["parameters"]))

    def test_local_refs_resolve_and_recursive_refs_are_bounded(self):
        schema = {
            "type": "object", "$defs": {"Payload": {"type": "object", "properties": {
                "value": {"type": "string"}, "next": {"$ref": "#/$defs/Payload"}
            }}},
            "properties": {"data": {"$ref": "#/$defs/Payload"}}
        }
        result = self.extract(schema)
        self.assertEqual(result["status"], "partially_supported")
        self.assertIn('["data", "value"]', {json.dumps(p["instance_path"], sort_keys=True) for p in result["parameters"]})
        self.assertTrue(result["limitations"])

    def test_unresolved_and_external_refs_report_limits(self):
        result = self.extract({"type": "object", "properties": {
            "missing": {"$ref": "#/definitions/Absent"},
            "external": {"$ref": "https://example.test/schema.json"},
        }})
        self.assertEqual(result["status"], "partially_supported")
        self.assertTrue(result["limitations"])
        self.assertTrue(all("code" in item and "path" in item and "keyword" in item for item in result["limitations"]))

    def test_non_object_roots_unsupported_dialects_and_compositions(self):
        for schema in ([], None):
            with self.subTest(schema=schema):
                result = self.extract(schema)
                self.assertEqual(result["status"], "unsupported")
                self.assertTrue(result["limitations"])
        result = self.extract({"type": "object", "properties": {"choice": {
            "oneOf": [{"type": "string"}, {"type": "integer"}]
        }}})
        self.assertEqual(result["status"], "partially_supported")
        self.assertTrue(result["limitations"])

    def test_depth_and_node_limits_are_reported(self):
        deep = {"type": "object", "properties": {}}
        cursor = deep
        for index in range(40):
            child = {"type": "object", "properties": {}}
            cursor["properties"][f"level{index}"] = child
            cursor = child
        result = self.extract(deep)
        self.assertNotEqual(result["status"], "supported")
        self.assertTrue(result["limitations"])

    def test_numeric_exclusive_bounds_and_string_format(self):
        result = self.extract({"type": "object", "properties": {
            "amount": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 10},
            "email": {"type": "string", "format": "email", "minLength": 3},
        }})
        by_name = {p["name"]: p for p in result["parameters"]}
        self.assertEqual(by_name["amount"]["constraints"]["exclusiveMinimum"], 0)
        self.assertEqual(by_name["amount"]["constraints"]["exclusiveMaximum"], 10)
        self.assertEqual(by_name["email"]["constraints"]["format"], "email")

    def test_profile_adds_semantics_without_changing_fingerprint_inputs(self):
        tool = Tool(name="lookup", inputSchema={
            "type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]
        })
        original_metadata = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
        profile = profile_tool(tool)
        self.assertEqual(profile["schema_hash"], generate_fingerprint(original_metadata["inputSchema"]))
        self.assertEqual(profile["metadata_hash"], generate_fingerprint(original_metadata))
        self.assertIn("parameter_semantics", profile)
        self.assertEqual(profile["unsupported_schema_reasons"], profile["parameter_semantics"]["limitations"])
        self.assertEqual(profile["input_schema"], original_metadata["inputSchema"])


if __name__ == "__main__":
    unittest.main()
