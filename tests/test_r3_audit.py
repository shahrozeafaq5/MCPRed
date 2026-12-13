"""Independent directional regressions using explicitly known value sets."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"backend"))
from discovery import schema_drift_r34 as engine


def box(s):
    return {"type":"object","properties":{"x":s},"required":["x"],"additionalProperties":False}


class Audit(unittest.TestCase):
    def check(self,a,b,ab=True,ba=True):
        for x,y,left,right in [(a,b,ab,ba),(b,a,ba,ab)]:
            result=engine.compare_schemas(box(x),box(y))
            self.assertEqual((result["old_subset_new"],result["new_subset_old"]),(left,right),result)

    def test_mixed_union(self):
        number={"type":"number","minimum":0}
        self.check(number,{"anyOf":[number,{"type":"integer"}]},True,False)

    def test_exclusive(self):
        self.check({"type":"integer","exclusiveMinimum":-2,"exclusiveMaximum":3,"not":{"const":0}},
                   {"enum":[-1,1,2]})

    def test_overlap(self):
        self.check({"oneOf":[{"enum":[False,0,1]},{"enum":[0,2]}]},{"enum":[False,1,2]})

    def test_arrays(self):
        self.check({"type":"array","items":{"type":"boolean"},"maxItems":2,"uniqueItems":True},
                   {"enum":[[],[True],[False],[True,False],[False,True]]})

    def test_empty(self):
        self.check({"allOf":[{"const":1},{"not":{"const":1}}]},{"const":False},True,False)

    def test_budget(self):
        s=box({"type":"integer","minimum":0,"maximum":2048,"not":{"const":1}})
        self.assertEqual(engine.compare_schemas(s,s)["classification"],"unknown")

    def test_prefix(self):
        self.check({"type":"array","prefixItems":[{"const":1}],"items":False},{"enum":[[],[1]]})

    def test_decimal_multiple(self):
        self.check({"enum":[0.5,0.75],"multipleOf":0.25},{"enum":[0.5,0.75]})

    def test_refused_tuple_reference(self):
        s={"$schema":"http://json-schema.org/draft-07/schema#","type":"array",
           "items":[{"$ref":"#/definitions/x"}],"enum":[[]]}
        self.assertEqual(engine.compare_schemas(s,s)["classification"],"unknown")
