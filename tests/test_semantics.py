"""Static JSON Schema semantics extraction checks."""
import asyncio
import copy
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from discovery import client
from discovery.persistence import generate_discovery_hash
from discovery.profiler import generate_fingerprint, profile_tool
from discovery.semantics import _MAX_SEMANTICS_BYTES, extract_parameter_semantics
from mcp.types import Tool


def reverse_mappings(value):
    if isinstance(value, dict):
        return {key: reverse_mappings(child) for key, child in reversed(value.items())}
    if isinstance(value, list):
        return [reverse_mappings(child) for child in value]
    return value


def repeated_reference_schema():
    return {
        "type": "object",
        "$defs": {"shared": {"type": "array", "default": ["🐙" * 4096] * 2}},
        "properties": {f"choice_{index:02d}": {"$ref": "#/$defs/shared"} for index in range(12)},
    }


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

    def test_wide_property_selection_is_independent_of_insertion_order(self):
        schema = {"type": "object", "properties": {
            f"field_{index:03d}": {"type": "string"} for index in range(300)
        }}
        result = self.extract(schema)
        self.assertEqual(result, self.extract(reverse_mappings(schema)))
        self.assertEqual([item["name"] for item in result["parameters"][1:]], [
            f"field_{index:03d}" for index in range(255)
        ])
        self.assertEqual(result["limitations"], [
            {"code": "node_limit", "path": "/properties", "keyword": "properties"}
        ])

    def test_keyword_selection_is_independent_of_insertion_order(self):
        schema = {"type": "object", **{f"ext_{index:03d}": True for index in range(80)}}
        result = self.extract(schema)
        self.assertEqual(result, self.extract(reverse_mappings(schema)))
        self.assertEqual(result["parameters"][0]["declared_types"], ["object"])
        self.assertEqual(result["limitations"][0]["code"], "keyword_limit")
        self.assertEqual([item["keyword"] for item in result["limitations"][1:]], [
            f"ext_{index:03d}" for index in range(64)
        ])

    def test_nested_mapping_order_has_stable_profiles_and_discovery_hashes(self):
        schema = {"type": "object", "properties": {"nested": {
            "type": "object", "required": ["z", "a"], "properties": {
                "z": {"enum": [{"z": 1, "a": 2}, {"z": 2, "a": 1}]},
                "a": {"prefixItems": [{"type": "string"}, {"type": "integer"}]},
            }, **{f"ext_{index:03d}": True for index in range(80)},
        }}}

        def observe(input_schema):
            profile = profile_tool(Tool(name="lookup", inputSchema=input_schema))
            result = {
                "server_name": "fixture", "server_version": "1", "protocol_version": "2025-03-26",
                "tool_count": 1, "tools": [profile],
            }
            return profile, generate_discovery_hash(result, status="complete")

        profile, digest = observe(schema)
        reordered, reordered_digest = observe(reverse_mappings(schema))
        self.assertEqual(profile, reordered)
        self.assertEqual(digest, reordered_digest)
        parameters = profile["parameter_semantics"]["parameters"]
        self.assertEqual(parameters[1]["constraints"]["required"], ["z", "a"])
        self.assertEqual([item["declared_types"] for item in parameters if item["kind"] == "prefix_item"],
                         [["string"], ["integer"]])
        reversed_enum = copy.deepcopy(schema)
        reversed_enum["properties"]["nested"]["properties"]["z"]["enum"].reverse()
        changed, changed_digest = observe(reversed_enum)
        self.assertNotEqual(profile["schema_hash"], changed["schema_hash"])
        self.assertNotEqual(profile["metadata_hash"], changed["metadata_hash"])
        self.assertNotEqual(digest, changed_digest)

    def test_repeated_reference_literals_count_against_the_byte_budget(self):
        schema = repeated_reference_schema()
        original = json.dumps(schema)
        result = self.extract(schema)
        self.assertEqual(result, self.extract(reverse_mappings(schema)))
        self.assertEqual(result["status"], "partially_supported")
        self.assertEqual([item["code"] for item in result["limitations"]], ["semantics_byte_limit"])
        self.assertLessEqual(len(json.dumps(result)), _MAX_SEMANTICS_BYTES)
        defaults = [item["constraints"]["default"] for item in result["parameters"]
                    if "default" in item["constraints"]]
        self.assertEqual(defaults, [schema["$defs"]["shared"]["default"]] * 2)
        self.assertEqual(json.dumps(schema), original)

    def test_paths_and_limitation_details_count_against_the_byte_budget(self):
        schema = {"properties": {
            f"{index:03d}" + "~é/" * 1000: {"$ref": "https://example.test/" + "a" * 4000}
            for index in range(24)
        }}
        result = self.extract(schema)
        self.assertEqual(result, self.extract(reverse_mappings(schema)))
        self.assertEqual(result["status"], "partially_supported")
        self.assertLessEqual(len(json.dumps(result)), _MAX_SEMANTICS_BYTES)
        self.assertEqual(result["limitations"][-1]["code"], "semantics_byte_limit")
        self.assertTrue(any(item["code"] == "external_reference" for item in result["limitations"]))
        self.assertLess(len(result["parameters"]), 25)

    def test_complete_discovery_retains_tools_with_partial_semantics(self):
        @asynccontextmanager
        async def stdio(_params):
            yield "read", "write"

        @asynccontextmanager
        async def session(*_args, **_kwargs):
            yield SimpleNamespace(
                initialize=AsyncMock(return_value=SimpleNamespace(
                    serverInfo=SimpleNamespace(name="fixture", version="1"),
                    protocolVersion="2025-03-26",
                )),
                list_tools=AsyncMock(return_value=SimpleNamespace(tools=[tool], nextCursor=None)),
            )

        schema = repeated_reference_schema()
        tool = Tool(name="lookup", inputSchema=schema)
        with patch.object(client, "stdio_client", stdio), patch.object(client, "ClientSession", session):
            result = asyncio.run(client.discover_tools())
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["limitations"], [])
        self.assertEqual(result["tool_count"], 1)
        profile = result["tools"][0]
        self.assertEqual(profile["input_schema"], schema)
        self.assertEqual(profile["parameter_semantics"]["status"], "partially_supported")
        self.assertEqual(profile["unsupported_schema_reasons"],
                         [{"code": "semantics_byte_limit", "path": "", "keyword": None}])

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
