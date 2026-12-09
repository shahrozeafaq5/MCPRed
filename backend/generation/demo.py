"""Local demonstration. No database and no tools/call. --fixture lists bundled tools only."""
import argparse
import asyncio
import json
import platform
import sys
from importlib.metadata import version
from .canonical import json_digest, digest
from .contracts import ToolContext, Manifest, Limits
from .engine import generate, mutate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture",action="store_true",help="Use the repository-controlled MCP discovery client")
    args = parser.parse_args()
    if args.fixture:
        from discovery import client
        before = digest(client.SERVER_PATH.read_bytes())
        observed = asyncio.run(client.discover_tools())
        if digest(client.SERVER_PATH.read_bytes()) != before:
            raise RuntimeError("Fixture changed during discovery")
        scope = json_digest({"demo_only":True,"fixture":before,"python":platform.python_version(),
                             "sdk":version("mcp"),"platform":sys.platform})
        contexts = [ToolContext.from_profile(p,source_kind="controlled_fixture",scope_fingerprint=scope,
                       discovery_status=observed["status"]) for p in observed["tools"]]
    else:
        examples = {
            "add":{"type":"object","properties":{"a":{"type":"integer","minimum":-10,"maximum":10},"b":{"type":"integer"}},"required":["a","b"]},
            "echo":{"type":"object","properties":{"message":{"type":"string","minLength":1,"maxLength":30}},"required":["message"]},
            "read_note":{"type":"object","properties":{"note_id":{"type":"integer","minimum":1,"maximum":5}},"required":["note_id"]},
        }
        contexts = [ToolContext(source_kind="controlled_fixture",scope_fingerprint=json_digest({"demo":"synthetic"}),tool_name=name,schema=schema) for name,schema in examples.items()]
    manifest = Manifest(environment_id="demo-only",resources=[{"id":"note-one","kind":"identifier","value":1}])
    for context in contexts:
        result = generate(context,manifest,Limits(max_candidates=12))
        print(f"\n{context.tool_name}: GENERATION ONLY (no tool calls, no runtime effects)")
        print(json.dumps({"schema_hash":context.schema_hash,"report":result.report,
              "examples":[c.to_dict() for c in result.candidates[:3]]},indent=2))
        if result.candidates:
            children = mutate(context,result.candidates[0],manifest,Limits(max_candidates=4))
            print(json.dumps({"parent":result.candidates[0].candidate_hash,"children":[c.to_dict() for c in children.candidates[:2]]},indent=2))

if __name__ == "__main__": main()
