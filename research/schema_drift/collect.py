"""Build local, static HISTOR research corpora. Python 3.11+, standard library."""
from collections import Counter, defaultdict
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "dataset"
OUT = HERE / "local"
SEED = "mcpred-histor-v1"
PIN = "a7bfc9e09ab9782157ad6c7a4bb136477609746a7e7e6f9c6695ea2012e926fc"
URL = "https://huggingface.co/datasets/alexar76/histor-mcp-tool-definitions/tree/snapshot-2026-10-20"
SENSITIVE = re.compile(r"security|attack|threat|vuln|hack|reconnaissance|pentest|phish|osint|firewall|credential|token|command|shell|powershell|cmd.line|terminal|ssh|dns|proxy|vpn|network.info|port.scan|packet|kubernetes|k8s|cloudflare|iam.policy|permission|access.control|secrets?|authenticat|authoriz|encrypt|decrypt|password|keychain|private.key|surveillance|intelligence.gather|weapon|military|email|inbox|mailbox|patient|medical.record|trading|financial|banking|credit.card|blockchain|etherscan|solana|robinhood|private.message|sql.query|execute|sandbox|file.system|filesystem|malware|exploit|credential|password|api[_ -]?key|secret|pentest|vulnerab|cybersecurity|shell command|execute command|payload|prompt injection|ignore previous|private key|wallet|crypto|payment|bank account|penetration|access token|surveillance|weapon|phishing|authentication|oauth|subprocess|terminal command", re.I)
DOMAIN = re.compile(r"weather|forecast|recipe|cooking|ingredient|book|library|catalog|product|inventory|music|album|artist|movie|film|restaurant|travel|hotel|flight|transit|station|schedule|calendar|museum|artwork|geograph|location|address|map|places|citation|publication|article|journal|paper|dataset|document|encyclopedia|language|translation|dictionary|sport|game|education|course|tourism|shopping", re.I)
READ = re.compile(r"^(?:.*[_.:/-])?(?:get|list|search|find|lookup|browse|describe|fetch|read|count|translate|convert|calculate|filter|recommend|compare|query)(?:[A-Z_./:-]|$)", re.ASCII)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def filehash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def encode(v):
    # Preserve decimal values without binary floating point conversion.
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, list):
        return "[" + ",".join(map(encode, v)) + "]"
    if isinstance(v, dict):
        return "{" + ",".join(encode(k)+":"+encode(v[k]) for k in sorted(v)) + "}"
    return json.dumps(v, ensure_ascii=True, allow_nan=False)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON member")
    return obj


def records(name):
    with gzip.open(SOURCE / (name+".jsonl.gz"), "rt", encoding="utf8") as f:
        for line in f:
            yield json.loads(line, object_pairs_hook=unique)


def extract(raw, counts):
    tools = json.loads(raw, parse_float=Decimal, object_pairs_hook=unique)
    names = Counter(t.get("name") for t in tools if isinstance(t,dict))
    out = {}
    for t in tools:
        if not isinstance(t,dict):
            counts["invalid declaration"] += 1
            continue
        n = t.get("name")
        schema = t.get("inputSchema")
        if not isinstance(n,str) or names[n]!=1 or not isinstance(schema,(bool,dict)):
            counts["missing/ambiguous tool or schema"] += 1
        elif not READ.search(n) or not DOMAIN.search(n+" "+str(t.get("description",""))):
            counts["outside ordinary application read scope"] += 1
        elif SENSITIVE.search(n) or SENSITIVE.search(str(t.get("description",""))) or SENSITIVE.search(encode(schema)):
            counts["sensitive declaration"] += 1
        else:
            data = encode(schema)
            out[n] = (sha(data.encode()), data)
    return out


def rank(key):
    return sha((SEED+"|"+key).encode())


def split(server):
    return "evaluation" if int(rank("split|"+server),16)%5==0 else "development"


def sample(groups, limit):
    # First give each server one opportunity, then another.
    servers = sorted(groups,key=lambda s:rank("server|"+s))
    rows = {s:iter(sorted(groups[s],key=lambda x:rank(encode(x)))) for s in servers}
    seen = set()
    while servers and len(seen)<limit:
        active = []
        for s in servers:
            for item in rows[s]:
                key=item[0]
                if key not in seen:
                    seen.add(key)
                    yield s,item
                    active.append(s)
                    break
            if len(seen)==limit:
                return
        servers=active


def keywords(schema, counts):
    if not isinstance(schema,dict):
        return
    counts.update(schema.keys())
    for k,v in schema.items():
        if k in ("properties","patternProperties","$defs","definitions","dependentSchemas","dependencies") and isinstance(v,dict):
            for child in v.values(): keywords(child,counts)
        elif k in ("allOf","anyOf","oneOf","prefixItems","items") and isinstance(v,list):
            for child in v: keywords(child,counts)
        elif k in ("if","then","else","not","contains","items","additionalItems","additionalProperties","propertyNames","unevaluatedItems","unevaluatedProperties","contentSchema"):
            keywords(v,counts)


def main():
    manifest=SOURCE/"manifest.json"
    if filehash(manifest)!=PIN:
        raise ValueError("unexpected manifest")
    meta=json.loads(manifest.read_bytes())
    hashes={}
    for name in ("servers","toolsets","changes"):
        path=SOURCE/(name+".jsonl.gz")
        hashes[path.name]=filehash(path)
        if hashes[path.name]!=meta["files"][path.name]["sha256"]:
            raise ValueError("archive mismatch: "+path.name)
    counts=Counter()
    servers={}
    for r in records("servers"):
        if any(r.get(k) for k in ("delisted","blockMatches","adviseMatches","recordMatches","classifierFlags","skipReason")) or r.get("lastStatus")!="ok":
            counts["server status or upstream flags"]+=1
        elif SENSITIVE.search(" ".join(str(r.get(k,"")) for k in ("name","title","description","endpoint"))):
            counts["sensitive server"]+=1
        elif r.get("toolSetDigest") and r.get("lastObserved"):
            servers[r["id"]]=r
        else: counts["missing current pin/date"]+=1
    changes=[]
    for r in records("changes"):
        if r["serverId"] in servers:
            changes.append(r)
        else:
            counts["event excluded server"]+=1
    needed={r["toolSetDigest"] for r in servers.values()}
    for c in changes: needed.update([c["fromToolSetDigest"],c["toToolSetDigest"]])
    tools={}
    for t in records("toolsets"):
        d=t["digest"]
        if d in needed:
            try: tools[d]=extract(t["toolsJson"],counts)
            except (ValueError,RecursionError):
                counts["unparseable/ambiguous toolset"]+=1
    groups=defaultdict(list)
    pairs=defaultdict(list)
    for s,r in servers.items():
        for name,(h,_) in tools.get(r["toolSetDigest"],{}).items():
            groups[s].append((h,name))
    events={}
    for c in changes:
        a,b=c["fromToolSetDigest"],c["toToolSetDigest"]
        if a not in tools or b not in tools:
            counts["event missing eligible toolset endpoint"]+=1
            continue
        events[c["id"]]=c
        for n in tools[a].keys() & tools[b].keys():
            h,j=tools[a][n][0],tools[b][n][0]
            if h!=j: pairs[c["serverId"]].append(((h,j),n,c["id"]))
    OUT.mkdir(exist_ok=True)
    stats={}
    d1=ROOT/"schema-comparison-results.json"
    if filehash(d1)!="8a1a2eca3ccf489e67a64a7208883ffef4dc2ca303fa4530dc05e3e4e3bab5e9" or len(json.loads(d1.read_bytes())["cases"])!=528:
        raise ValueError("D1 differs from the preserved baseline")
    shutil.copyfile(d1,OUT/"D1.json")
    for label,source,target in [("D2",groups,1000),("D3",pairs,500)]:
        kw=Counter(); ids=set(); splits=Counter()
        with (OUT/(label+".jsonl")).open("w",encoding="ascii",newline="\n") as f:
            for s,item in sample(source,target):
                h,n,*rest=item
                r=servers[s]
                row=dict(serverId=s,tool=n,split=split(s),registryName=r["name"],sourcePage=r["page"],
                         snapshotRegistryVersion=r.get("version"),snapshotPackageVersion=r.get("packageVersion"))
                if label=="D2":
                    d=r["toolSetDigest"]
                    row.update(observedAt=r["lastObserved"],subjectDigest=r.get("subjectDigest"),toolSetDigest=d,schemaHash=h)
                    schemas={"inputSchema":tools[d][n][1]}
                else:
                    c=events[rest[0]]
                    row.update({k:v for k,v in c.items() if k!="summaryJson"})
                    row.update(oldSchemaHash=h[0],newSchemaHash=h[1],groundTruth="unlabelled")
                    schemas={k:tools[c[field]][n][1] for k,field in [("oldInputSchema","fromToolSetDigest"),("newInputSchema","toToolSetDigest")]}
                for k,data in schemas.items():
                    row[k]=json.loads(data,parse_float=Decimal)
                    keywords(row[k],kw)
                f.write(encode(row)+"\n")
                splits[split(s)]+=1;ids.add(s)
        stats[label]=dict(records=sum(splits.values()),servers=len(ids),split=splits,keywordOccurrences=kw,
                          eligibleObservations=sum(map(len,source.values())),distinctIdentities=len({x[0] for rows in source.values() for x in rows}))
    report=dict(snapshot=URL,license=meta["license"],manifestSha256=PIN,sourceHashes=hashes,seed=SEED,D1Comparisons=528,
                statistics=stats,exclusions=counts,sourceChanges=len(changes),outputs={p.name:filehash(p) for p in sorted(OUT.glob("D*"))})
    (HERE/"collection-manifest.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="ascii")
    print([(k,v["records"],v["servers"],v["split"]) for k,v in stats.items()])


if __name__=="__main__":
    main()
