import unittest
from collections import Counter
from decimal import Decimal
from collect import encode, extract, filehash, keywords, sample, sha, split


class CollectionTests(unittest.TestCase):
    def test_lossless_unsupported_schema(self):
        schema = {"futureKeyword":{"text":"untouched"}, "multipleOf":Decimal("0.1234567890123456789")}
        tools = extract(encode([{"name":"get_recipe", "inputSchema":schema}]), Counter())
        self.assertEqual(tools["get_recipe"][1],encode(schema))

    def test_sensitive_and_ambiguous_exclusions(self):
        t={"name":"get_book","inputSchema":True}
        counts=Counter()
        self.assertFalse(extract(encode([t,t]), counts))
        self.assertFalse(extract(encode([dict(t,description="get API key")]), counts))
        self.assertEqual(counts["sensitive declaration"],1)

    def test_sampling_is_distinct_and_order_independent(self):
        groups={"one":[("hash1","a"),("hash2","b")],"two":[("hash1","c")]}
        reverse={k:list(reversed(v)) for k,v in reversed(list(groups.items()))}
        a=list(sample(groups,100))
        self.assertEqual(a,list(sample(reverse,100)))
        self.assertEqual(len({item[0] for _,item in a}),2)

    def test_server_split_across_corpora(self):
        from pathlib import Path
        import json
        local=Path(__file__).parent/"local"
        if not (local/"D3.jsonl").exists():
            self.skipTest("run collection for corpus audit")
        partitions={"development":set(),"evaluation":set()}
        for dataset in ("D2","D3"):
            seen=set()
            with (local/(dataset+".jsonl")).open() as f:
                for line in f:
                    r=json.loads(line,parse_float=Decimal)
                    self.assertEqual(r["split"],split(r["serverId"]))
                    partitions[r["split"]].add(r["serverId"])
                    key=r.get("schemaHash") or (r["oldSchemaHash"],r["newSchemaHash"])
                    self.assertNotIn(key,seen)
                    seen.add(key)
                    if dataset=="D3":
                        self.assertNotEqual(*key)
                        self.assertEqual(r["groundTruth"],"unlabelled")
        self.assertFalse(set.intersection(*partitions.values()))

    def test_collection_provenance_and_checksums(self):
        from pathlib import Path
        import json
        here=Path(__file__).parent
        local=here/"local"
        if not (local/"D3.jsonl").exists():
            self.skipTest("run collection for corpus audit")
        report=json.loads((here/"collection-manifest.json").read_bytes())
        for filename,expected in report["outputs"].items():
            self.assertEqual(filehash(local/filename),expected)
        self.assertEqual(filehash(local/"D1.json"),filehash(here.parents[1]/"schema-comparison-results.json"))
        for dataset,mapping in [("D2",[("inputSchema","schemaHash")]),
                                ("D3",[("oldInputSchema","oldSchemaHash"),("newInputSchema","newSchemaHash")])]:
            with (local/(dataset+".jsonl")).open() as f:
                for line in f:
                    row=json.loads(line,parse_float=Decimal)
                    for schema,hash_field in mapping:
                        self.assertEqual(sha(encode(row[schema]).encode()),row[hash_field])
                    self.assertTrue(row["sourcePage"] and row["observedAt"])
                    if dataset=="D3":
                        self.assertNotEqual(row["fromToolSetDigest"],row["toToolSetDigest"])

    def test_keyword_positions(self):
        counts=Counter()
        keywords({"properties":{"const":{"type":"string"}},"examples":[{"type":"literal"}]},counts)
        self.assertEqual(counts,{"properties":1,"examples":1,"type":1})
