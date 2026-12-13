"""Public request and response schemas for discovery."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, JsonValue


class FixtureDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DiscoveryScopeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: Literal["controlled_fixture", "artifact_observation"]
    source_fingerprint: str
    artifact_id: int | None
    artifact_sha256: str | None
    execution_environment: dict[str, JsonValue]
    environment_hash: str


class DiscoveryRunResponse(BaseModel):
    id: int
    scope_id: int
    discovery_hash: str
    server_name: str
    server_version: str
    protocol_version: str
    status: Literal["complete", "partial"]
    limitations: list[JsonValue]
    tool_count: int
    first_seen_at: str
    last_seen_at: str
    observation_count: int
    scope: DiscoveryScopeResponse


class FixtureDiscoveryResponse(DiscoveryRunResponse):
    created: bool


class ArtifactDiscoveryResponse(DiscoveryRunResponse):
    created: bool


class ToolProfileResponse(BaseModel):
    id: int
    scope_id: int
    profile_hash: str
    name: str
    description: str | None
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None
    annotations: dict[str, JsonValue] | None
    schema_hash: str
    metadata_hash: str
    parameter_semantics: dict[str, JsonValue]
    unsupported_schema_reasons: list[JsonValue]
    metadata: dict[str, JsonValue]


Item = TypeVar("Item")


class DiscoveryPage(BaseModel, Generic[Item]):
    items: list[Item]
    total: int
    limit: int
    offset: int
