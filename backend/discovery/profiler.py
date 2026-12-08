
import hashlib
import json

from mcp.types import Tool
from discovery.semantics import extract_parameter_semantics


def generate_fingerprint(data) -> str:

    serialized = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def profile_tool(tool: Tool) -> dict:

    metadata = tool.model_dump(
        mode="json",
        by_alias=True,
        exclude_none=True
    )

    input_schema = metadata["inputSchema"]
    output_schema = metadata.get("outputSchema")
    semantics = extract_parameter_semantics(input_schema)

    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": input_schema,
        "output_schema": output_schema,
        "annotations": metadata.get("annotations"),
        "schema_hash": generate_fingerprint(input_schema),
        "metadata_hash": generate_fingerprint(metadata),
        "parameter_semantics": semantics,
        "unsupported_schema_reasons": semantics["limitations"],
        "metadata": metadata
    }
