"""Repeatable offline conformance checks on fixed, benign JSON examples.

No external schema input, tool calls, mutation, database or network access.
"""
import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from statistics import median
from time import perf_counter_ns

from jsonschema import Draft202012Validator

from .contracts import Limits, Manifest, ToolContext
from .engine import generate


def _cases():
    def object_schema(properties, required):
        return {"type": "object", "properties": properties,
                "required": required, "additionalProperties": False}

    return (
        ("empty_object", object_schema({}, []), "ordinary"),
        ("bounded_integer", object_schema({"quantity": {"type": "integer", "minimum": 1, "maximum": 5}}, ["quantity"]), "ordinary"),
        ("enum_and_optional", object_schema({"colour": {"enum": ["red", "blue"]}, "enabled": {"type": "boolean"}}, ["colour"]), "ordinary"),
        ("nested_record", object_schema({"record": object_schema({"label": {"type": "string", "minLength": 2, "maxLength": 8}}, ["label"])}, ["record"]), "ordinary"),
        ("bounded_array", object_schema({"values": {"type": "array", "items": {"enum": [1, 2, 3]}, "minItems": 1, "maxItems": 3, "uniqueItems": True}}, ["values"]), "ordinary"),
        ("unsatisfiable", object_schema({"quantity": {"type": "integer", "minimum": 5, "maximum": 1}}, ["quantity"]), "empty"),
        ("unsupported_pattern", object_schema({"label": {"type": "string", "pattern": "^[a-z]+$"}}, ["label"]), "unsupported"),
    )


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _reverse_keys(value):
    if isinstance(value, dict):
        return {k: _reverse_keys(v) for k, v in reversed(list(value.items()))}
    if isinstance(value, list):
        return [_reverse_keys(v) for v in value]
    return value


def run_benchmark(repetitions=3):
    if type(repetitions) is not int or not 1 <= repetitions <= 10:
        raise ValueError("repetitions must be an integer from 1 to 10")
    limits = Limits(max_candidates=8, max_attempts=64, probe_quota=0)
    manifest = Manifest(environment_id="benign-conformance-v1")
    scope = hashlib.sha256(b"mcpred-benign-conformance-v1").hexdigest()
    rows = []
    for name, schema, expectation in _cases():
        def make_context(s):
            return ToolContext(source_kind="controlled_fixture", scope_fingerprint=scope,
                               tool_name=name, schema=s)
        context = make_context(schema)
        results, timings = [], []
        independent = Draft202012Validator(schema)
        for _ in range(repetitions):
            started = perf_counter_ns()
            result = generate(context, manifest, limits)
            timings.append((perf_counter_ns() - started) / 1_000_000)
            results.append(result)
        first = results[0]
        report = first.report
        baseline = _encoded(first.to_dict())
        stable = all(_encoded(r.to_dict()) == baseline for r in results)
        reordered = generate(make_context(_reverse_keys(schema)), manifest, limits)
        order_independent = _encoded(reordered.to_dict()) == baseline
        valid = all(independent.is_valid(c.arguments) for r in results for c in r.candidates)
        unique = all(len({c.candidate_hash for c in r.candidates}) == len(r.candidates) for r in results)
        bounded = all(len(r.candidates) <= limits.max_candidates and
                      r.report["attempts"] <= limits.max_attempts and
                      r.report["retained_pool_bytes"] <= limits.max_pool_bytes and
                      r.report["probe_attempts"] == 0 for r in results)
        if expectation == "ordinary":
            expected = bool(first.candidates) and report["ordinary_seed_found"] and report["schema_support"] == "supported"
        elif expectation == "empty":
            expected = not first.candidates and not report["ordinary_seed_found"] and report["schema_support"] == "supported"
        else:
            expected = not first.candidates and report["status"] == "unsupported"
        rows.append({"case": name, "expectation": expectation, "status": report["status"],
                     "schema_support": report["schema_support"], "stop_reason": report["stop_reason"],
                     "candidate_count": len(first.candidates), "attempts": report["attempts"],
                     "all_arguments_valid": valid, "unique_identities": unique,
                     "within_reported_limits": bounded, "repeatable": stable,
                     "mapping_order_independent": order_independent, "expected_outcome": bool(expected),
                     "output_sha256": hashlib.sha256(baseline).hexdigest(),
                     "median_generation_ms": round(median(timings), 3), "max_generation_ms": round(max(timings), 3),
                     "passed": all((valid, unique, bounded, stable, order_independent, expected))})
    return {"benchmark": "benign-conformance-v1", "repetitions": repetitions,
            "python": platform.python_version(), "jsonschema": version("jsonschema"),
            "referencing": version("referencing"), "config_digest": limits.fingerprint,
            "cases": rows, "passed": all(row["passed"] for row in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    report = run_benchmark(args.repetitions)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
