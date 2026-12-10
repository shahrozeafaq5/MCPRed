"""Immutable input contracts: nested JSON is held as canonical bytes."""
from dataclasses import dataclass, asdict
import json
import re
from .canonical import canonical, digest, InputLimit

VERSION = "seed-engine-v1"
_HEX = re.compile(r"[0-9a-f]{64}\Z")


def _hex(value):
    if type(value) is not str or not _HEX.fullmatch(value):
        raise InputLimit("invalid_fingerprint")
    return value


def _text(value, maxlen=256):
    if type(value) is not str or not 0 < len(value) <= maxlen:
        raise InputLimit("invalid_identity_text")
    canonical(value, max_text=maxlen)
    return value


@dataclass(frozen=True)
class Limits:
    rng_seed: int = 42
    max_candidates: int = 32
    max_attempts: int = 256
    max_depth: int = 16
    max_nodes: int = 256
    max_string_chars: int = 1024
    max_array_items: int = 32
    max_object_properties: int = 64
    max_candidate_bytes: int = 16384
    max_pool_bytes: int = 524288
    max_mutation_depth: int = 3
    probe_quota: int = 0
    profile: str = "balanced"

    def __post_init__(self):
        caps = {"rng_seed": (0, 2**32-1), "max_candidates": (1, 128),
                "max_attempts": (1, 1024), "max_depth": (1, 24),
                "max_nodes": (4, 1024), "max_string_chars": (1, 4096),
                "max_array_items": (1, 64), "max_object_properties": (1, 128),
                "max_candidate_bytes": (128, 65536), "max_pool_bytes": (1024, 2097152),
                "max_mutation_depth": (0, 8), "probe_quota": (0, 8)}
        for name, (lo, hi) in caps.items():
            v = getattr(self, name)
            if type(v) is not int or not lo <= v <= hi:
                raise InputLimit("invalid_limit:" + name)
        if type(self.profile) is not str or self.profile not in ("conservative", "balanced", "aggressive"):
            raise InputLimit("invalid_generation_profile")

    def encode(self, value):
        return canonical(value, max_bytes=self.max_candidate_bytes,
                         max_nodes=self.max_nodes, max_depth=self.max_depth,
                         max_text=self.max_string_chars,
                         max_array=self.max_array_items,
                         max_properties=self.max_object_properties)

    @property
    def fingerprint(self):
        return digest(canonical(asdict(self)))


@dataclass(frozen=True, init=False)
class ToolContext:
    source_kind: str
    scope_fingerprint: str
    tool_name: str
    schema_hash: str
    profile_hash: str | None
    discovery_status: str
    _schema: bytes

    def __init__(self, *, source_kind, scope_fingerprint, tool_name, schema,
                 schema_hash=None, profile_hash=None, discovery_status="complete"):
        if type(source_kind) is not str or source_kind not in ("controlled_fixture", "artifact_observation"):
            raise InputLimit("invalid_source_kind")
        if type(discovery_status) is not str or discovery_status not in ("complete", "partial"):
            raise InputLimit("invalid_discovery_status")
        raw = canonical(schema)
        computed = digest(raw)
        if schema_hash is not None and _hex(schema_hash) != computed:
            raise InputLimit("schema_hash_mismatch")
        for k, v in dict(source_kind=source_kind, scope_fingerprint=_hex(scope_fingerprint),
                         tool_name=_text(tool_name), schema_hash=computed,
                         profile_hash=_hex(profile_hash) if profile_hash is not None else None,
                         discovery_status=discovery_status, _schema=raw).items():
            object.__setattr__(self, k, v)

    @property
    def schema(self):
        return json.loads(self._schema)

    @classmethod
    def from_profile(cls, profile, *, source_kind, scope_fingerprint, discovery_status="complete"):
        """Caller must obtain profile and scope from trusted discovery data, not HTTP input."""
        return cls(source_kind=source_kind, scope_fingerprint=scope_fingerprint,
                   tool_name=profile["name"], schema=profile["input_schema"],
                   schema_hash=profile["schema_hash"], profile_hash=profile.get("profile_hash"),
                   discovery_status=discovery_status)

    @property
    def identity(self):
        return digest(canonical({"source": self.source_kind, "scope": self.scope_fingerprint,
                                 "tool": self.tool_name, "schema": self.schema_hash,
                                 "profile": self.profile_hash}))


KINDS = frozenset({"file", "directory", "url", "repository", "identifier"})


@dataclass(frozen=True, init=False)
class Manifest:
    _data: bytes
    def __init__(self, *, environment_id="synthetic-offline-v1", resources=(),
                 reset_mode="fresh_per_invocation"):
        _text(environment_id)
        if type(reset_mode) is not str or reset_mode not in ("fresh_per_invocation", "stateful"):
            raise InputLimit("invalid_reset_mode")
        if type(resources) not in (tuple, list) or len(resources) > 64:
            raise InputLimit("manifest_resource_limit")
        rows = []
        ids = set()
        for row in resources:
            if type(row) is not dict or len(row) != 3 or set(row) != {"id", "kind", "value"}:
                raise InputLimit("invalid_resource")
            key = _text(row["id"])
            if key in ids or type(row["kind"]) is not str or row["kind"] not in KINDS:
                raise InputLimit("invalid_resource")
            if type(row["value"]) not in (str, int):
                raise InputLimit("invalid_resource_value")
            if row["kind"] != "identifier" and type(row["value"]) is not str:
                raise InputLimit("invalid_resource_value")
            canonical(row["value"], max_text=4096)
            ids.add(key)
            rows.append(row)
        data = {"version": 1, "environment_id": environment_id, "reset_mode": reset_mode,
                "resources": sorted(rows, key=lambda x: x["id"])}
        object.__setattr__(self, "_data", canonical(data))

    @property
    def fingerprint(self):
        return digest(self._data)

    @property
    def data(self):
        return json.loads(self._data)


def candidate_identity(context, manifest, arguments, limits):
    raw = limits.encode(arguments)
    return digest(canonical({"identity_version": 1, "context": context.identity,
                             "manifest": manifest.fingerprint, "arguments_sha256": digest(raw)}))
