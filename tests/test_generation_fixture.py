"""Integration with real repository-controlled tools/list only, never tools/call."""
import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0,str(BACKEND))
from generation import ToolContext, Limits, Manifest, SchemaValidator, generate, mutate
from generation.canonical import digest


@unittest.skipUnless((BACKEND / "discovery" / "client.py").is_file() and
                     (BACKEND / "fixtures" / "sample_server.py").is_file() and
                     importlib.util.find_spec("mcp") is not None,
                     "Requires existing MCPRed controlled fixture and SDK")
class FixtureIntegrationTests(unittest.TestCase):
    def test_real_discovery_to_generation(self):
        from discovery import client
        self.assertEqual(client.SERVER_PATH.resolve(),(BACKEND / "fixtures" / "sample_server.py").resolve())
        fingerprint=digest(client.SERVER_PATH.read_bytes())
        result=asyncio.run(client.discover_tools())
        self.assertEqual(fingerprint,digest(client.SERVER_PATH.read_bytes()))
        self.assertEqual(result["status"],"complete")
        known={"add","echo","read_note"}
        self.assertTrue(known <= {p["name"] for p in result["tools"]})
        manifest=Manifest(environment_id="integration-test-only",resources=[{"id":"note-one","kind":"identifier","value":1}])
        limits=Limits(max_candidates=8)
        for profile in result["tools"]:
            if profile["name"] not in known: continue
            with self.subTest(tool=profile["name"]):
                c=ToolContext.from_profile(profile,source_kind="controlled_fixture",scope_fingerprint=fingerprint)
                candidates=generate(c,manifest,limits)
                self.assertTrue(candidates.report["ordinary_seed_found"],candidates.report)
                for candidate in candidates.candidates:
                    self.assertEqual(SchemaValidator(c.schema).validate(candidate.arguments,limits),"valid")
                self.assertEqual(candidates.to_dict(),generate(c,manifest,limits).to_dict())
                for child in mutate(c,candidates.candidates[0],manifest,limits).candidates:
                    self.assertEqual(SchemaValidator(c.schema).validate(child.arguments,limits),"valid")


if __name__ == "__main__": unittest.main()
