"""Start an isolated Modules 1-3 demo with two explicitly synthetic declarations."""
import argparse
import os
from pathlib import Path
import tempfile

import uvicorn


def seed(session):
    from mcp.types import Tool
    from discovery.persistence import persist_discovery_run
    from discovery.profiler import generate_fingerprint, profile_tool

    declarations = []
    for maximum in (10, 20):
        schema = {
            "type": "object", "additionalProperties": False, "required": ["count"],
            "properties": {"count": {"type": "integer", "minimum": 1, "maximum": maximum}},
        }
        declarations.append(Tool(name="list_books", description="Synthetic catalog page", inputSchema=schema))
    identity = generate_fingerprint([t.model_dump(mode="json") for t in declarations])
    for version, tool in enumerate(declarations, start=1):
        snapshot = {
            "server_name": "Synthetic catalog (offline declarations)",
            "server_version": str(version), "protocol_version": "2025-03-26",
            "tool_count": 1, "tools": [profile_tool(tool)],
        }
        persist_discovery_run(session, snapshot, source="controlled_fixture",
                              source_fingerprint=identity, status="complete",
                              execution_environment={"fixture": "static catalog sequence"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()
    # database.py binds its SQLite path relative to the working directory.
    original = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="mcpred-demo-") as directory:
        os.chdir(directory)
        try:
            from main import app
            from database import engine, SessionLocal
            from compatibility import install_compatibility
            from generation.storage_models import install_generation_storage

            with engine.begin() as connection:
                install_generation_storage(connection)
                install_compatibility(connection)
            with SessionLocal.begin() as session:
                seed(session)
            uvicorn.run(app, host="127.0.0.1", port=args.port)
        finally:
            os.chdir(original)
            if "engine" in locals():
                engine.dispose()


if __name__ == "__main__":
    main()
