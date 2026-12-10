"""Offline Module 3 checks. No import of main, database, discovery, or SDK."""
import copy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from generation import Limits, Manifest, ToolContext, SchemaValidator, generate, mutate
from generation.canonical import canonical, digest, InputLimit
from generation.contracts import candidate_identity


def context(schema, **kwargs):
    return ToolContext(**dict({"source_kind":"controlled_fixture","scope_fingerprint":"a"*64,
                              "tool_name":"test","schema":schema}, **kwargs))


def obj(props, required=None, **kwargs):
    return {"type":"object","properties":props,"required":list(props) if required is None else required,
            "additionalProperties":False, **kwargs}


def reverse(x):
    if isinstance(x, dict): return {k:reverse(v) for k,v in reversed(list(x.items()))}
    if isinstance(x, list): return [reverse(v) for v in x]
    return x


class ValidationTests(unittest.TestCase):
    def test_required_and_optional(self):
        v=SchemaValidator(obj({"x":{"type":"integer"},"y":{"type":"string"}},["x"]))
        self.assertEqual(v.validate({"x":1}),"valid")
        self.assertEqual(v.validate({}),"invalid")
        self.assertEqual(v.validate({"x":1,"y":""}),"valid")
        self.assertEqual(v.validate({"x":1,"z":1}),"invalid")
    def test_bool_not_integer(self):
        self.assertEqual(SchemaValidator(obj({"x":{"type":"integer"}})).validate({"x":True}),"invalid")
    def test_mcp_object_root(self):
        self.assertEqual(SchemaValidator(True).validate([]),"invalid")
        self.assertEqual(SchemaValidator(True).validate({}),"valid")
        self.assertEqual(SchemaValidator(False).validate({}),"invalid")
    def test_exact_decimal_multiple(self):
        v=SchemaValidator(obj({"x":{"type":"number","multipleOf":0.1}}))
        self.assertEqual(v.validate({"x":0.3}),"valid")
        self.assertEqual(v.validate({"x":0.31}),"invalid")
    def test_exclusive_bounds(self):
        v=SchemaValidator(obj({"x":{"type":"integer","exclusiveMinimum":1,"exclusiveMaximum":3}}))
        self.assertEqual(v.validate({"x":2}),"valid")
        self.assertEqual(v.validate({"x":3}),"invalid")
    def test_array_unique_and_lengths(self):
        v=SchemaValidator(obj({"x":{"type":"array","items":{"type":"number"},"uniqueItems":True,"minItems":2,"maxItems":3}}))
        self.assertEqual(v.validate({"x":[1,1.0]}),"invalid")
        self.assertEqual(v.validate({"x":[1,2]}),"valid")
        self.assertEqual(v.validate({"x":[1]}),"invalid")
    def test_local_ref(self):
        s=obj({"x":{"$ref":"#/$defs/a~1b"}}, **{"$defs":{"a/b":{"type":"integer","minimum":3}}})
        v=SchemaValidator(s)
        self.assertEqual(v.validate({"x":3}),"valid")
        self.assertEqual(v.validate({"x":2}),"invalid")
    def test_ref_multiple_of(self):
        s=obj({"x":{"$ref":"#/$defs/n"}}, **{"$defs":{"n":{"type":"number","multipleOf":0.1}}})
        self.assertEqual(SchemaValidator(s).validate({"x":0.3}),"valid")
    def test_external_refs_refused(self):
        for ref in ("https://example.invalid/a", "file:///tmp/a", "#/properties/x", "#/$defs/%61"):
            with self.subTest(ref=ref),patch("generation.validation._no_retrieve") as fetch:
                v=SchemaValidator({"$ref":ref})
                self.assertEqual(v.validate({}),"indeterminate")
                fetch.assert_not_called()
    def test_recursive_ref(self):
        v=SchemaValidator({"$ref":"#/$defs/x","$defs":{"x":{"properties":{"a":{"$ref":"#/$defs/x"}}}}})
        self.assertEqual(v.reason,"recursive_or_deep_reference")
    def test_unresolved_ref(self):
        self.assertEqual(SchemaValidator({"$ref":"#/$defs/x"}).reason,"unresolved_reference")
    def test_ref_siblings_fail_closed(self):
        s={"$ref":"#/$defs/x","type":"object","$defs":{"x":True}}
        self.assertEqual(SchemaValidator(s).status,"unsupported")
    def test_unsupported_features(self):
        for s in ({"pattern":"(a+)+$"},{"oneOf":[True,False]},{"anyOf":[True,False]},
                  {"$id":"https://example.invalid"},{"$dynamicRef":"#x"},
                  {"$schema":"http://json-schema.org/draft-07/schema#"},
                  {"format":"unknown"},{"unevaluatedProperties":False},{"customKeyword":True}):
            with self.subTest(s=s): self.assertEqual(SchemaValidator(s).validate({}),"indeterminate")
    def test_schema_invalid(self):
        for s in ({"type":"int"},{"multipleOf":0},{"minItems":-1},{"properties":[]}):
            self.assertEqual(SchemaValidator(s).status,"unsupported")
    def test_empty_enum_no_candidate(self):
        v=SchemaValidator({"enum":[]})
        self.assertEqual(v.validate({}),"invalid")
        self.assertFalse(generate(context({"enum":[]})).candidates)
    def test_format_uuid_and_ipv4(self):
        v=SchemaValidator(obj({"x":{"type":"string","format":"uuid"}}))
        self.assertEqual(v.validate({"x":"bad"}),"invalid")
        self.assertEqual(v.validate({"x":"00000000-0000-4000-8000-000000000001"}),"valid")
        v=SchemaValidator(obj({"x":{"type":"string","format":"ipv4"}}))
        self.assertEqual(v.validate({"x":"999.1.1.1"}),"invalid")
    def test_amplified_ref_graph(self):
        defs={"x0":{"type":"string","default":"a"*4096}}
        for i in range(1,14):
            defs[f"x{i}"]={"properties":{"a":{"$ref":f"#/$defs/x{i-1}"},"b":{"$ref":f"#/$defs/x{i-1}"}}}
        self.assertEqual(SchemaValidator({"$ref":"#/$defs/x13","$defs":defs}).status,"unsupported")
    def test_bad_json_and_size(self):
        v=SchemaValidator(True)
        for data in ({"x":float("nan")},{"x":float("inf")},{"x":"a"*1025},{"x":2**100},{"x":object()},{1:2}):
            self.assertEqual(v.validate(data),"indeterminate")
    def test_cyclic_python_json(self):
        x={}; x["loop"]=x
        with self.assertRaises(InputLimit): canonical(x)
    def test_default_not_validation(self):
        v=SchemaValidator(obj({"x":{"type":"integer","default":"not integer"}}))
        self.assertEqual(v.validate({"x":1}),"valid")
        self.assertEqual(v.validate({"x":"not integer"}),"invalid")


class EngineTests(unittest.TestCase):
    def check(self,c,r,limits=None):
        v=SchemaValidator(c.schema)
        self.assertEqual(len({x.candidate_hash for x in r.candidates}),len(r.candidates))
        for candidate in r.candidates:
            self.assertEqual(v.validate(candidate.arguments,limits),"valid",candidate.arguments)
        a=r.report
        self.assertEqual(a["attempts"],sum(a[k] for k in ("accepted","duplicates","invalid","indeterminate","skipped")))
        self.assertEqual(a["accepted"],len(r.candidates))
    def test_ordinary_add(self):
        c=context(obj({"a":{"type":"integer"},"b":{"type":"integer"}})); r=generate(c)
        self.assertTrue(r.report["ordinary_seed_found"]); self.assertEqual(r.candidates[0].arguments,{"a":0,"b":0}); self.check(c,r)
    def test_no_argument_tool(self):
        c=context(obj({})); r=generate(c)
        self.assertEqual([x.arguments for x in r.candidates],[{}]); self.check(c,r)
    def test_unsatisfiable_no_claim(self):
        c=context(obj({"x":{"type":"integer","minimum":10,"maximum":1}})); r=generate(c)
        self.assertEqual(r.report["stop_reason"],"no_valid_candidate_within_budget"); self.check(c,r)
    def test_number_boundaries(self):
        c=context(obj({"x":{"type":"integer","minimum":1,"maximum":100}})); r=generate(c)
        self.assertTrue({1,100}<={x.arguments["x"] for x in r.candidates}); self.check(c,r)
    def test_integer_fractional_multiple(self):
        c=context(obj({"x":{"type":"integer","multipleOf":1.5,"minimum":1,"maximum":10}})); r=generate(c)
        self.assertEqual(r.candidates[0].arguments,{"x":3}); self.check(c,r)
    def test_decimal_multiple_exclusive(self):
        c=context(obj({"x":{"type":"number","multipleOf":0.1,"exclusiveMinimum":0.1,"exclusiveMaximum":0.5}})); r=generate(c)
        self.assertTrue({0.2,0.4}<={x.arguments["x"] for x in r.candidates}); self.check(c,r)
    def test_enum_const_union(self):
        c=context(obj({"a":{"enum":["red","blue"]},"b":{"const":1},"c":{"type":["null","boolean"]}})); r=generate(c)
        self.assertEqual({x.arguments["a"] for x in r.candidates},{"red","blue"}); self.check(c,r)
    def test_bad_default_fallback(self):
        c=context(obj({"x":{"type":"integer","default":"wrong","examples":["bad",7]}})); r=generate(c)
        self.assertTrue(r.candidates); self.check(c,r)
    def test_optional_pair(self):
        c=context(obj({"a":{"type":"boolean"},"b":{"type":"integer","minimum":1,"maximum":2}},[])); r=generate(c)
        self.assertTrue(any(set(x.arguments)=={"a","b"} for x in r.candidates)); self.check(c,r)
    def test_nested_array(self):
        c=context(obj({"x":{"type":"array","items":obj({"a":{"type":"boolean"}}),"minItems":1,"maxItems":2}})); r=generate(c)
        self.assertTrue(r.candidates); self.check(c,r)
    def test_min_properties_additional(self):
        c=context({"type":"object","minProperties":2,"maxProperties":2,"additionalProperties":{"type":"boolean"}}); r=generate(c)
        self.assertEqual(len(r.candidates[0].arguments),2); self.check(c,r)
    def test_required_unknown_additional(self):
        c=context({"type":"object","required":["x"],"additionalProperties":{"type":"integer"}}); r=generate(c)
        self.assertTrue(r.candidates); self.check(c,r)
    def test_unique_array_seeds(self):
        c=context(obj({"x":{"type":"array","items":{"enum":[1,2,3]},"uniqueItems":True,"minItems":2,"maxItems":3}})); r=generate(c)
        self.assertTrue(r.candidates); self.check(c,r)
    def test_string_bounds(self):
        c=context(obj({"x":{"type":"string","minLength":4,"maxLength":8}})); r=generate(c)
        self.assertTrue({4,8}<={len(x.arguments["x"]) for x in r.candidates}); self.check(c,r)
    def test_resource_manifest(self):
        m=Manifest(resources=[{"id":"n","kind":"file","value":"/lab/a.txt"},{"id":"m","kind":"file","value":"/lab/b.txt"}]); c=context(obj({"path":{"type":"string"}})); r=generate(c,m)
        self.assertEqual(r.candidates[0].arguments["path"],"/lab/b.txt") # IDs sorted m,n
        self.assertEqual(r.candidates[0].to_dict()["resource_bindings"][0]["status"],"manifest_match")
        self.check(c,r)
    def test_unbound_resource_explicit(self):
        c=context(obj({"path":{"type":"string"}})); r=generate(c)
        self.assertEqual(r.candidates[0].to_dict()["resource_bindings"][0]["status"],"resource_unbound")
    def test_deterministic_reordering(self):
        schema=obj({"a":{"type":"integer"},"b":{"type":"string"}})
        self.assertEqual(generate(context(schema)).to_dict(),generate(context(reverse(schema))).to_dict())
    def test_rng_reproducible_and_config_sensitive(self):
        c=context(obj({"x":{"type":"integer"}})); a=generate(c,limits=Limits(rng_seed=10)); b=generate(c,limits=Limits(rng_seed=11))
        self.assertEqual(a.to_dict(),generate(c,limits=Limits(rng_seed=10)).to_dict())
        self.assertNotEqual(a.report["plan_hash"],b.report["plan_hash"])
    def test_payload_identity_distinct_scope_and_manifest(self):
        s=obj({}); a=context(s); b=context(s,scope_fingerprint="b"*64); m=Manifest()
        self.assertNotEqual(candidate_identity(a,m,{},Limits()),candidate_identity(b,m,{},Limits()))
        self.assertNotEqual(candidate_identity(a,m,{},Limits()),candidate_identity(a,Manifest(environment_id="different"),{},Limits()))
    def test_parent_mutation_and_lineage(self):
        c=context(obj({"a":{"type":"boolean"},"b":{"type":"integer","minimum":0,"maximum":3}})); parent=generate(c).candidates[0]; old=parent.arguments
        r=mutate(c,parent); self.assertTrue(r.candidates); self.assertEqual(parent.arguments,old); self.check(c,r)
        self.assertTrue(all(x.depth==1 for x in r.candidates)); self.assertTrue(all(e["parent_hash"]==parent.candidate_hash for e in r.events))
    def test_escaped_paths_nested(self):
        c=context(obj({"a.b/~0":obj({"0":{"type":"boolean"}})})); p=generate(c).candidates[0]; r=mutate(c,p)
        self.assertTrue(any(e["path"]==["a.b/~0","0"] for e in r.events)); self.check(c,r)
    def test_mutation_array_and_optional(self):
        c=context(obj({"x":{"type":"array","items":{"type":"boolean"}},"y":{"type":"boolean"}},["x"])); p=generate(c).candidates[0]; r=mutate(c,p)
        self.assertTrue(any(e["operator"]=="array_append" for e in r.events)); self.assertTrue(any(e["operator"]=="optional_add" for e in r.events)); self.check(c,r)
    def test_parent_mismatch_and_tamper(self):
        c=context(obj({})); p=generate(c).candidates[0]
        with self.assertRaises(InputLimit): mutate(context(obj({}),scope_fingerprint="b"*64),p)
        with self.assertRaises(InputLimit): mutate(c,replace(p,candidate_hash="b"*64))
    def test_mutation_depth(self):
        c=context(obj({"a":{"type":"boolean"}})); p=generate(c).candidates[0]
        self.assertEqual(mutate(c,p,limits=Limits(max_mutation_depth=0)).report["stop_reason"],"mutation_depth_limit")
    def test_attempt_and_candidate_caps(self):
        c=context(obj({"x":{"type":"integer"}})); l=Limits(max_attempts=2,max_candidates=1); r=generate(c,limits=l)
        self.assertLessEqual(r.report["attempts"],2); self.assertLessEqual(len(r.candidates),1); self.check(c,r,l)
    def test_pool_byte_cap(self):
        c=context(obj({"x":{"type":"string","minLength":1}})); l=Limits(max_pool_bytes=1024); r=generate(c,limits=l)
        self.assertLessEqual(r.report["retained_pool_bytes"],1024); self.assertEqual(r.report["stop_reason"],"pool_byte_limit"); self.check(c,r,l)
    def test_array_and_string_resource_bound(self):
        for s in (obj({"x":{"type":"string","minLength":1000000000}}),obj({"x":{"type":"array","minItems":1000000000}})):
            r=generate(context(s)); self.assertFalse(r.candidates); self.assertIn("bounded_proposal_search",r.report["limitations"])
    def test_schema_and_candidate_immutability(self):
        s=obj({"x":{"type":"boolean"}}); c=context(s); original=copy.deepcopy(s); p=generate(c).candidates[0]
        c.schema["properties"].clear(); p.arguments.clear(); self.assertEqual(c.schema,original); self.assertTrue(p.arguments); self.assertEqual(s,original)
    def test_unsupported_status_and_partial_discovery(self):
        c=context(obj({"x":{"pattern":".*"}})); r=generate(c); self.assertEqual(r.report["status"],"unsupported"); self.assertFalse(r.candidates)
        c=context(obj({}),discovery_status="partial"); r=generate(c); self.assertIn("partial_discovery",r.report["limitations"])
    def test_probe_quota_and_source(self):
        s=obj({"text":{"type":"string"}}); c=context(s); l=Limits(probe_quota=2); r=generate(c,limits=l)
        self.assertEqual(r.report["probe_attempts"],2); self.assertTrue(any(e["category"]=="controlled_probe" for e in r.events)); self.check(c,r,l)
        b=context(s,source_kind="artifact_observation"); r=generate(b,limits=l); self.assertEqual(r.report["probe_attempts"],0)
    def test_no_probe_default(self):
        r=generate(context(obj({"text":{"type":"string"}}))); self.assertEqual(r.report["probe_attempts"],0)
    def test_profile_adapter_checks_hash(self):
        s=obj({}); profile={"name":"x","input_schema":s,"schema_hash":digest(canonical(s)),"parameter_semantics":{"status":"partially_supported"}}
        c=ToolContext.from_profile(profile,source_kind="controlled_fixture",scope_fingerprint="a"*64); self.assertTrue(generate(c).candidates)
        profile["schema_hash"]="0"*64
        with self.assertRaises(InputLimit): ToolContext.from_profile(profile,source_kind="controlled_fixture",scope_fingerprint="a"*64)
    def test_no_process_or_network_calls(self):
        with patch("subprocess.Popen",side_effect=AssertionError("process")),patch("socket.create_connection",side_effect=AssertionError("network")):
            c=context(obj({"x":{"type":"string"}})); r=generate(c); self.assertTrue(mutate(c,r.candidates[0]).candidates)
    def test_a_b_a_payload_identity_and_distinct_derivation(self):
        c=context(obj({"flag":{"type":"boolean"}})); a=generate(c).candidates[0]
        b=mutate(c,a).candidates[0]; back=mutate(c,b)
        self.assertEqual(back.candidates[0].candidate_hash,a.candidate_hash)
        self.assertEqual(back.candidates[0].depth,2)
        self.assertNotEqual(back.report["plan_hash"],mutate(c,a).report["plan_hash"])
    def test_independent_validator_matrix(self):
        from jsonschema import Draft202012Validator
        # Independent standard validator for integer/string/bool subsets.
        for low in (-3,0,2,7):
            for width in (0,1,5):
                for required_flag in (False,True):
                    s=obj({"n":{"type":"integer","minimum":low,"maximum":low+width},
                           "label":{"type":"string","minLength":1,"maxLength":4},
                           "flag":{"type":"boolean"}},["n","label","flag"] if required_flag else ["n","label"])
                    c=context(s); r=generate(c,limits=Limits(max_candidates=12))
                    self.assertTrue(r.candidates)
                    oracle=Draft202012Validator(s)
                    for candidate in r.candidates:
                        self.assertTrue(oracle.is_valid(candidate.arguments))
                    m=mutate(c,r.candidates[0],limits=Limits(max_candidates=8))
                    for candidate in m.candidates: self.assertTrue(oracle.is_valid(candidate.arguments))
    def test_wide_schema_bounded(self):
        s=obj({f"field_{i:03d}":{"type":"boolean"} for i in range(300)},[])
        l=Limits(max_attempts=10,max_candidates=5); r=generate(context(s),limits=l)
        self.assertLessEqual(r.report["attempts"],10)
        self.assertLessEqual(len(r.candidates),5)
        self.check(context(s),r,l)
    def test_root_any_schema_only_object_arguments(self):
        r=generate(context(True)); self.assertEqual(r.candidates[0].arguments,{})
        self.assertEqual(r.report["invalid"],0)
    def test_bad_limits_and_manifest(self):
        for kw in ({"max_attempts":0},{"max_candidates":True},{"max_depth":1000},{"probe_quota":9}):
            with self.assertRaises(InputLimit): Limits(**kw)
        with self.assertRaises(InputLimit): Manifest(resources=[{"id":"x","kind":"file","value":False}])


if __name__ == "__main__": unittest.main()
