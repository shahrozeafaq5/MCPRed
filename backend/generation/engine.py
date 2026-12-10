"""Offline generation and parent-guided mutation; no execution or effect claims."""
from dataclasses import dataclass, asdict
import json
import platform
from importlib.metadata import version, PackageNotFoundError
from .canonical import InputLimit, canonical, digest
from .contracts import Limits, Manifest, ToolContext, candidate_identity, VERSION
from .validation import SchemaValidator, DIALECT, FORMATS, FormatChecker
from .seeds import Planner, PlanningLimit, hint

# Inert lab marker descriptors, not executable payloads or real destinations.
def _optional_version(package):
    try: return version(package)
    except PackageNotFoundError: return None


PROBES = (("path_marker", "MCPRED_LAB_PATH"), ("shell_marker", "MCPRED_LAB_SHELL"),
          ("request_marker", "MCPRED_LAB_REQUEST"), ("template_marker", "MCPRED_LAB_TEMPLATE"))


@dataclass(frozen=True)
class Candidate:
    candidate_hash: str
    _arguments: bytes
    context_identity: str
    manifest_digest: str
    depth: int
    _bindings: bytes = b"[]"

    @property
    def arguments(self): return json.loads(self._arguments)

    def to_dict(self):
        return {"candidate_hash": self.candidate_hash, "arguments": self.arguments,
                "context_identity": self.context_identity, "manifest_digest": self.manifest_digest,
                "depth": self.depth, "validation_status": "valid",
                "resource_bindings": json.loads(self._bindings)}


@dataclass(frozen=True, init=False)
class Result:
    candidates: tuple
    _events: bytes
    _report: bytes

    def __init__(self, candidates, events, report):
        object.__setattr__(self, "candidates", tuple(candidates))
        object.__setattr__(self, "_events", json.dumps(events, ensure_ascii=False, separators=(",", ":")).encode())
        object.__setattr__(self, "_report", json.dumps(report, separators=(",", ":")).encode())

    @property
    def events(self):
        return tuple(json.loads(self._events))

    @property
    def report(self):
        return json.loads(self._report)

    def to_dict(self):
        return {**self.report, "candidates": [c.to_dict() for c in self.candidates], "events": list(self.events)}


def _change(value, path, replacement=None, remove=False):
    # Roundtrip copy is bounded by the parent/candidate limits; paths retain int indices.
    if not path: return replacement
    value = json.loads(json.dumps(value, ensure_ascii=False))
    target = value
    for key in path[:-1]: target = target[key]
    if remove: del target[path[-1]]
    else: target[path[-1]] = replacement
    return value


def _edits(planner, schema, value, name="", path=()):
    if schema is False: return
    schema = {} if schema is True else schema
    if not isinstance(schema, dict): return
    # Prefer actual field-level changes over replacing entire root objects.
    if isinstance(value, dict):
        props = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        required = set(schema.get("required", []))
        for key in sorted(set(props) | set(value)):
            sub = props.get(key, additional)
            if key in value:
                if key not in required:
                    yield path+(key,), None, True, "optional_remove"
                yield from _edits(planner, sub, value[key], key, path+(key,))
            else:
                for alt in planner.options(sub, key, len(path)+1)[:3]:
                    yield path+(key,), alt, False, "optional_add"
    elif isinstance(value, list):
        sub = schema.get("items", True)
        if value:
            yield path, value[:-1], False, "array_remove"
            if len(value) > 1: yield path, list(reversed(value)), False, "array_reorder"
        if len(value) < planner.limits.max_array_items:
            for alt in planner.options(sub, name, len(path)+1)[:3]:
                yield path, value+[alt], False, "array_append"
        for i,child in enumerate(value):
            yield from _edits(planner, sub, child, name, path+(i,))
    else:
        if type(value) in (int,float):
            for alt in (value+1, value-1): yield path, alt, False, "numeric_step"
        elif type(value) is bool:
            yield path, not value, False, "boolean_toggle"
        elif type(value) is str:
            # Resource values are data; never interpret them as commands or open them.
            for alt in (value.upper(), value.lower(), value+"a", value[:-1], " "+value):
                yield path, alt, False, "string_variant"
    if path:
        op = "resource_swap" if hint(name) else "schema_alternative"
        for alt in planner.options(schema, name, len(path)):
            yield path, alt, False, op


def _string_paths(value, path=()):
    if isinstance(value, dict):
        for key in sorted(value): yield from _string_paths(value[key], path+(key,))
    elif isinstance(value, list):
        for index, child in enumerate(value): yield from _string_paths(child, path+(index,))
    elif isinstance(value, str): yield path


def _bindings(value, schema, resources, path=(), name=""):
    schema = {} if isinstance(schema,bool) else schema
    if isinstance(value,dict):
        for key in sorted(value):
            yield from _bindings(value[key],schema.get("properties",{}).get(key,schema.get("additionalProperties",True)),resources,path+(key,),key)
    elif isinstance(value,list):
        for i,child in enumerate(value):
            yield from _bindings(child,schema.get("items",True),resources,path+(i,),name)
    else:
        fmt = schema.get("format") in ("uri","uri-reference")
        kind = hint(name) or ("url" if fmt else None)
        if kind:
            ids = [r["id"] for r in resources if r["kind"] == kind and type(r["value"]) is type(value) and r["value"] == value]
            yield {"path":list(path),"kind":kind,"hint_source":"name_heuristic" if hint(name) else "explicit_format",
                   "status":"manifest_match" if ids else "resource_unbound","resource_id":ids[0] if ids else None,
                   "matching_resource_count":len(ids)}


class _Pool:
    def __init__(self, context, manifest, limits, validator, parent=None):
        self.context, self.manifest, self.limits, self.validator = context, manifest, limits, validator
        self.parent = parent
        self.root = validator.expanded
        self.resources = manifest.data["resources"]
        self.candidates, self.events = [], []
        self.seen = {parent.candidate_hash} if parent else set()
        self.counts = dict(attempts=0, accepted=0, duplicates=0, invalid=0, indeterminate=0, skipped=0)
        self.bytes = 0
        self.stop = None
        self.ordinary = False
        self.probe_attempts = 0
        self.runtime = {"python":platform.python_version(), "jsonschema":version("jsonschema"),
                        "referencing":version("referencing"),
                        "rfc3339_validator":_optional_version("rfc3339-validator"),
                        "rfc3986_validator":_optional_version("rfc3986-validator"), "available_formats":sorted(FORMATS & set(FormatChecker.checkers))}
        self.plan = digest(canonical({"version": VERSION,"runtime":self.runtime, "context":context.identity,
            "manifest":manifest.fingerprint,"config":limits.fingerprint,
            "parent":parent.candidate_hash if parent else None,"depth":parent.depth if parent else 0}))

    def full(self):
        if self.stop: return True
        if len(self.candidates) >= self.limits.max_candidates: self.stop = "candidate_limit"
        elif self.counts["attempts"] >= self.limits.max_attempts: self.stop = "attempt_limit"
        return bool(self.stop)

    def offer(self, value, category, operator, path=()):
        if self.full(): return False
        self.counts["attempts"] += 1
        verdict = self.validator.validate(value, self.limits)
        if verdict != "valid":
            self.counts[verdict] += 1
            return False
        raw = self.limits.encode(value)
        h = candidate_identity(self.context,self.manifest,value,self.limits)
        duplicate = h in self.seen
        depth = self.parent.depth+1 if self.parent else 0
        try:
            rows = []
            remaining = 65534
            for binding in _bindings(value,self.root,self.resources):
                remaining -= len(canonical(binding)) + 1
                if remaining < 0: raise InputLimit("binding_metadata_limit")
                rows.append(binding)
            bindings = canonical(rows,max_bytes=65536,max_nodes=8192)
        except InputLimit:
            self.counts["skipped"] += 1
            self.stop = "binding_metadata_limit"
            return False
        cand = Candidate(h, raw, self.context.identity, self.manifest.fingerprint, depth, bindings)
        event = {"sequence":self.counts["attempts"],"candidate_hash":h,
                 "parent_hash":self.parent.candidate_hash if self.parent else None,
                 "operator":operator,"operator_version":1,"path":list(path),"category":category,
                 "duplicate":duplicate}
        event["event_id"] = digest(canonical({"plan":self.plan,"sequence":event["sequence"]}))
        try:
            cost = len(canonical(event)) + (0 if duplicate else len(canonical(cand.to_dict(), max_bytes=131072, max_text=4096, max_nodes=16384))) + 4
        except InputLimit:
            self.counts["skipped"] += 1
            self.stop = "pool_byte_limit"
            return False
        if self.bytes + cost > self.limits.max_pool_bytes:
            self.counts["skipped"] += 1
            self.stop = "pool_byte_limit"
            return False
        self.bytes += cost
        self.events.append(event)
        if duplicate:
            self.counts["duplicates"] += 1
            return False
        self.seen.add(h); self.candidates.append(cand); self.counts["accepted"] += 1
        if category == "ordinary": self.ordinary = True
        return True

    def result(self, planner=None, reason=None):
        limitations = []
        if self.validator.reason: limitations.append(self.validator.reason)
        if planner and planner.limited: limitations.append("bounded_proposal_search")
        if self.context.discovery_status == "partial": limitations.append("partial_discovery")
        if self.limits.probe_quota and self.context.source_kind != "controlled_fixture": limitations.append("probe_requires_controlled_fixture")
        stop = reason or self.stop or "proposal_exhausted"
        if not self.candidates and stop == "proposal_exhausted": stop = "no_valid_candidate_within_budget"
        status = "unsupported" if self.validator.status != "supported" else (
            "partial" if limitations or stop != "proposal_exhausted" else "complete")
        return Result(tuple(self.candidates),tuple(self.events),{
            "status":status,"schema_support":self.validator.status,"discovery_status":self.context.discovery_status,
            "ordinary_seed_found":self.ordinary,"stop_reason":stop,"limitations":limitations,
            "generator_version":VERSION,"generator_runtime":self.runtime,"dialect":DIALECT,"format_policy":"allowlisted_assertions", "coverage_claim":"bounded_proposals_only",
            "context_identity":self.context.identity,"schema_hash":self.context.schema_hash,
            "manifest_digest":self.manifest.fingerprint,"generation_config":asdict(self.limits),
            "generation_config_digest":self.limits.fingerprint,"plan_hash":self.plan,
            "retained_pool_bytes":self.bytes,"probe_attempts":self.probe_attempts,**self.counts})


def _probe(pool, base):
    if pool.context.source_kind != "controlled_fixture": return
    for path in _string_paths(base):
        for name, marker in PROBES:
            if pool.full() or pool.probe_attempts >= pool.limits.probe_quota: return
            pool.probe_attempts += 1
            pool.offer(_change(base,path,marker),"controlled_probe",name,path)


def generate(context: ToolContext, manifest=None, limits=None):
    manifest,limits = manifest or Manifest(),limits or Limits()
    validator = SchemaValidator(context.schema)
    pool = _Pool(context,manifest,limits,validator)
    if validator.status != "supported": return pool.result(reason="unsupported_schema")
    planner = Planner(validator,manifest,limits)
    root = validator.expanded
    # MCP calls require object arguments even for unconstrained JSON schemas.
    options = planner.options(root,object_only=True)
    first = None
    for value in options:
        if pool.full(): break
        if pool.offer(value,"ordinary" if first is None else "boundary","seed"):
            if first is None:
                first = value
                _probe(pool,first)
    if first is not None:
        try:
            for path, replacement, remove, op in _edits(planner,root,first):
                if pool.full(): break
                planner.charge()
                pool.offer(_change(first,path,replacement,remove),"boundary",op,path)
        except PlanningLimit:
            pass
    return pool.result(planner)


def mutate(context: ToolContext, parent: Candidate, manifest=None, limits=None):
    manifest, limits = manifest or Manifest(), limits or Limits()
    validator = SchemaValidator(context.schema)
    if not isinstance(parent,Candidate) or parent.context_identity != context.identity or parent.manifest_digest != manifest.fingerprint:
        raise InputLimit("parent_context_mismatch")
    if type(parent.depth) is not int or not 0 <= parent.depth <= 8:
        raise InputLimit("invalid_parent_depth")
    if not isinstance(parent._arguments,bytes) or len(parent._arguments)>limits.max_candidate_bytes:
        raise InputLimit("parent_byte_limit")
    try:
        args = parent.arguments
    except (ValueError, UnicodeError, RecursionError):
        raise InputLimit("invalid_parent_json") from None
    if candidate_identity(context,manifest,args,limits) != parent.candidate_hash:
        raise InputLimit("parent_identity_mismatch")
    pool = _Pool(context,manifest,limits,validator,parent)
    if validator.status != "supported": return pool.result(reason="unsupported_schema")
    if validator.validate(args,limits) != "valid": raise InputLimit("invalid_parent")
    if parent.depth >= limits.max_mutation_depth: return pool.result(reason="mutation_depth_limit")
    planner = Planner(validator,manifest,limits)
    root = validator.expanded
    _probe(pool,args)
    try:
        for path,replacement,remove,op in _edits(planner,root,args):
            if pool.full(): break
            planner.charge()
            pool.offer(_change(args,path,replacement,remove),"mutation",op,path)
    except PlanningLimit:
        pass
    return pool.result(planner)
