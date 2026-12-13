"""Development-only R3.2-R3.4 evaluation on frozen HISTOR cohorts."""
from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research/schema_drift"))
import evaluate_schema_baseline as base

R31_BLOB = "b33ee4eb60a4105f86478b44b208947e75bb22f6"


def _key(label, row):
    """Return a stable D2/D3 identity from live or archived row formats."""
    expected = 1 if label == "D2" else 2 if label == "D3" else None
    if expected is None:
        raise ValueError("unknown dataset label: " + repr(label))

    # Frozen R3.1 result rows store identities in a compact `hashes` array.
    if "hashes" in row:
        hashes = row["hashes"]
        if type(hashes) is not list or len(hashes) != expected:
            raise ValueError("invalid archived hashes for " + label)
        if any(type(value) is not str or not value for value in hashes):
            raise ValueError("invalid archived hash value for " + label)
        return tuple(hashes)

    # The collection loader exposes named fields on fresh dataset rows.
    if label == "D2":
        value = row["schemaHash"]
        if type(value) is not str or not value:
            raise ValueError("invalid D2 schemaHash")
        return (value,)

    old_hash, new_hash = row["oldSchemaHash"], row["newSchemaHash"]
    if any(type(value) is not str or not value for value in (old_hash, new_hash)):
        raise ValueError("invalid D3 schema hash")
    return (old_hash, new_hash)


def _summarize(rows, engines):
    result = {}
    for name in engines:
        items = [row["engines"][name] for row in rows]
        statuses = Counter(x["status"] for x in items)
        labels = Counter(x["label"] for x in items)
        times = [x["median_ms"] for x in items if x.get("median_ms") is not None]
        decided = [x["median_ms"] for x in items if x["status"] == "decided" and x.get("median_ms") is not None]
        result[name] = {"total": len(items), "labels": dict(labels), "statuses": dict(statuses),
                        "decision_coverage_pct": 100 * statuses["decided"] / len(items) if items else None,
                        "median_attempt_ms": statistics.median(times) if times else None,
                        "median_decided_ms": statistics.median(decided) if decided else None,
                        "reasons": dict(Counter(x["reason"] for x in items if x.get("reason")))}
    return result


def _run(label, rows, archived, engines, repetitions):
    # R3.1 serializes its ordered join key as a JSON array.
    previous = {_key(label, row): row for row in archived}
    if len(previous) != len(archived) or len(previous) != len(rows) or set(previous) != {_key(label, row) for row in rows}:
        raise ValueError("frozen R3.1 result rows do not match development dataset: " + label)
    out = []
    for row in rows:
        key = _key(label, row); prior = previous[key]
        old = row["inputSchema"] if label == "D2" else row["oldInputSchema"]
        new = old if label == "D2" else row["newInputSchema"]
        item = {"hashes": list(key), "engines": {}}
        prepared = False
        try:
            a, b = base.native(old), base.native(new)
            base.preflight(a, b, engines["r1_module"])
            prepared = True
            for name in ("r2", "r31", "r32", "r33", "r34"):
                item["engines"][name] = base.run_engine(engines[name], a, b, repetitions)
        except (base.Skip, engines["r1_module"].Unsupported, RecursionError, ValueError, OverflowError) as exc:
            for name in ("r2", "r31", "r32", "r33", "r34"):
                item["engines"][name] = base.result(reason=str(exc), status="preflight_skip")
        if label == "D3":
            # Independent oracle is the pre-existing baseline implementation,
            # not any R3 engine and not IBM. It labels only provably finite Draft 2020 cases.
            archived_truth = prior.get("truth", {"label": "unlabelled"})
            fresh_truth = base.oracle(a, b) if prepared else {"label": "unlabelled", "reason": "preflight skipped"}
            if archived_truth.get("label") != "unlabelled" and fresh_truth.get("label") != "unlabelled" and archived_truth.get("label") != fresh_truth.get("label"):
                raise ValueError("independent oracle conflicts with frozen archived label: " + repr(key))
            if archived_truth.get("label") == "unlabelled" and fresh_truth.get("label") != "unlabelled":
                item["truth"] = {**fresh_truth, "source": "independent-baseline-finite-oracle-r3-expansion"}
            else:
                item["truth"] = {**archived_truth, "source": "frozen-baseline-oracle"}
        # Frozen prior outcomes are integrity checks, not ground truth.
        for name in ("r2", "r31"):
            before, after = prior["engines"][name], item["engines"][name]
            fields = ("label", "old_subset_new", "new_subset_old", "status")
            if any(before.get(field) != after.get(field) for field in fields):
                raise ValueError("frozen baseline changed for " + name + " on " + repr(key))
        if label == "D3":
            item.setdefault("truth", prior.get("truth", {"label": "unlabelled"}))
            item["archived_ibm"] = prior.get("archived_ibm", {})
        out.append(item)
    stats = _summarize(out, ("r2", "r31", "r32", "r33", "r34"))
    summary = {"engines": stats, "new_decisions_vs_r31": {}, "lost_decisions_vs_r31": {},
               "changed_joint_vs_r31": {}, "joint_median_ms": {}}
    for name in ("r32", "r33", "r34"):
        gain = [x for x in out if x["engines"]["r31"]["status"] != "decided" and x["engines"][name]["status"] == "decided"]
        lost = [x for x in out if x["engines"]["r31"]["status"] == "decided" and x["engines"][name]["status"] != "decided"]
        changed = [x for x in out if x["engines"]["r31"]["status"] == "decided" and x["engines"][name]["status"] == "decided" and (x["engines"]["r31"]["old_subset_new"], x["engines"]["r31"]["new_subset_old"]) != (x["engines"][name]["old_subset_new"], x["engines"][name]["new_subset_old"])]
        summary["new_decisions_vs_r31"][name] = len(gain)
        summary["lost_decisions_vs_r31"][name] = len(lost)
        summary["changed_joint_vs_r31"][name] = len(changed)
        joint = [x for x in out if x["engines"]["r31"]["status"] == "decided" and x["engines"][name]["status"] == "decided"]
        summary["joint_median_ms"][name] = {e: statistics.median([x["engines"][e]["median_ms"] for x in joint]) if joint else None for e in ("r31", name)}
    if label == "D3":
        labelled = [x for x in out if x["truth"].get("label") != "unlabelled"]
        newly_labelled = [x for x in out if x.get("truth", {}).get("source") == "independent-baseline-finite-oracle-r3-expansion"]
        summary["labelled_count"] = len(labelled)
        summary["newly_labelled_by_independent_oracle"] = len(newly_labelled)
        summary["label_sources"] = dict(Counter(x.get("truth", {}).get("source", "unknown") for x in labelled))
        summary["labelled_scores"] = {}
        for name in ("r2", "r31", "r32", "r33", "r34"):
            decided = [x for x in labelled if x["engines"][name]["status"] == "decided"]
            correct = sum(x["engines"][name]["label"] == x["truth"]["label"] for x in decided)
            summary["labelled_scores"][name] = {"decided": len(decided), "correct": correct, "wrong": len(decided)-correct}
        for name in ("r32", "r33", "r34"):
            if summary["labelled_scores"][name]["wrong"]:
                raise SystemExit("Known labelled regression in " + name + "; inspect reports before proceeding")
            shared = [x for x in out if x["engines"][name]["status"] == "decided" and x.get("archived_ibm", {}).get("status") == "decided"]
            summary.setdefault("archived_ibm_agreement", {})[name] = {
                "joint_decisions": len(shared),
                "agreement": sum(x["engines"][name]["label"] == x["archived_ibm"].get("label") for x in shared),
                "note": "Archived IBM decisions; agreement only, not ground truth or a fresh timing comparison."}
    return out, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--repo", type=Path, default=ROOT)
    args = parser.parse_args()
    if not 1 <= args.repetitions <= 10: parser.error("--repetitions must be 1..10")
    root = args.repo.resolve()
    dev, audit = base.dataset(root)
    sys.path.insert(0, str(root / "backend"))
    from discovery import schema_drift as r1, schema_drift_r2 as r2, schema_drift_r31 as r31
    from discovery import schema_drift_r32 as r32, schema_drift_r33 as r33, schema_drift_r34 as r34
    actual = {"r1": base.blob(Path(r1.__file__)), "r2": base.blob(Path(r2.__file__)), "r31": base.blob(Path(r31.__file__))}
    expected = {"r1": base.BLOBS["r1"], "r2": base.BLOBS["r2"], "r31": R31_BLOB}
    if actual != expected: raise ValueError("frozen R1/R2/R3.1 source mismatch: " + repr(actual))
    local = root / "research/schema_drift/local"
    archived = json.loads((local / "r31-results.json").read_bytes())
    archived_summary = archived["summary"]
    if archived_summary.get("source_blob_sha", {}).get("r31") != R31_BLOB:
        raise ValueError("R3.1 archive source fingerprint mismatch")
    if archived_summary.get("dataset_audit") != audit:
        raise ValueError("R3.1 archive dataset audit mismatch")
    baseline_path = local / "baseline-results.json"
    if archived_summary.get("baseline_results_sha256") != base.sha(baseline_path):
        raise ValueError("R3.1 archive does not match frozen baseline results")
    engines = {"r1_module": r1, "r2": r2.compare_schemas, "r31": r31.compare_schemas,
               "r32": r32.compare_schemas, "r33": r33.compare_schemas, "r34": r34.compare_schemas}
    actual.update({name: base.blob(Path(module.__file__)) for name, module in
                   (("r32", r32), ("r33", r33), ("r34", r34))})
    summary = {"method": "R3.2-R3.4 development-only; frozen R1/R2/R3.1; no held-out schema analysis; no server execution",
               "dataset_audit": audit, "source_blob_sha": actual,
               "baseline_results_sha256": base.sha(local / "baseline-results.json"),
               "r31_results_sha256": base.sha(local / "r31-results.json"), "repetitions": args.repetitions}
    result = {}
    for label in ("D2", "D3"):
        result[label], summary[label] = _run(label, dev[label], archived[label], engines, args.repetitions)
        print(label + " complete: " + str(len(result[label])), flush=True)
    for name, value in (("r3-summary.json", summary), ("r3-results.json", {"summary": summary, **result})):
        path = local / name; tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
    print(json.dumps(summary, indent=2))
    if any(summary[label]["lost_decisions_vs_r31"][engine] or summary[label]["changed_joint_vs_r31"][engine]
           for label in ("D2", "D3") for engine in ("r32", "r33", "r34")):
        raise SystemExit("R3 regression detected; inspect reports before committing")

if __name__ == "__main__": main()
