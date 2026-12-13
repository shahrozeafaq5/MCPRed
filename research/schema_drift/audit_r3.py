"""Audit the finite-envelope step separately from validator eligibility."""
import json
from collections import Counter
from evaluate_r3 import ROOT, base, _key
import sys
sys.path.insert(0,str(ROOT/"backend"))
from discovery import schema_drift_r34 as finite

dev,_=base.dataset(ROOT)
local=ROOT/"research/schema_drift/local"
results=json.loads((local/"r3-results.json").read_bytes())
for label in ("D2","D3"):
    rows={_key(label,r):r for r in dev[label]}
    counts=Counter()
    for r in results[label]:
        e=r["engines"]
        for a,b in zip(("r31","r32","r33"),("r32","r33","r34")):
            if e[a]["status"]=="decided":
                for field in ("status","label","old_subset_new","new_subset_old"):
                    assert e[a][field]==e[b][field], (label,r["hashes"],field)
        if e["r33"]["status"]=="decided":continue
        row=rows[tuple(r["hashes"])]
        if e["r34"]["status"]=="preflight_skip":
            counts["preflight"]+=1
            continue
        try:
            for field in (["inputSchema"] if label=="D2" else ["oldInputSchema","newInputSchema"]):
                finite.finite_candidates(base.native(row[field]))
            counts["candidate construction completed"]+=1
        except finite.FiniteUnsupported as exc:
            counts[str(exc).split(":")[0]]+=1
    print(label,counts)
