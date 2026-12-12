import itertools
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from jsonschema import Draft202012Validator
from discovery.schema_drift_r2 import compare_schemas
from discovery.schema_drift_benchmark import cases as r1_cases, one, obj, integer
from discovery.schema_drift_r2_benchmark import arr, cases, run

class RecursiveSchemaDriftTests(unittest.TestCase):
    def test_labelled_cases(self):
        for name,a,b,expected in cases():
            with self.subTest(name=name): self.assertEqual(compare_schemas(a,b)['classification'],expected)
    def test_preserve_original_supported_cases(self):
        for name,a,b,expected in r1_cases():
            if name in ('unknown_nested','unknown_array'): expected='incomparable'
            with self.subTest(name=name): self.assertEqual(compare_schemas(a,b)['classification'],expected)
    def test_independent_finite_oracle(self):
        # Exhaustive accepted-instance universe for these finite, closed schemas.
        v=[integer(enum=[0]),integer(enum=[0,1]),{'type':'boolean'},False]
        inner=[obj({'n':d}, req) for d in v for req in ([],['n'])]
        arrays=[arr(d,minItems=lo,maxItems=hi) for d in v for lo,hi in ((0,0),(0,2),(1,2))]
        schemas=[one(d) for d in inner+arrays]+[obj({'value':d}) for d in (inner[0],arrays[1])]
        values=[0,1,True,False]
        universe=[{}, {'value':{}}]+[{'value':{'n':x}} for x in values]+[{'value':list(p)} for n in range(3) for p in itertools.product(values,repeat=n)]
        accepted=[{i for i,x in enumerate(universe) if Draft202012Validator(s).is_valid(x)} for s in schemas]
        for i,j in itertools.product(range(len(schemas)),repeat=2):
            got=compare_schemas(schemas[i],schemas[j]); self.assertEqual(got['old_subset_new'],accepted[i]<=accepted[j],(i,j)); self.assertEqual(got['new_subset_old'],accepted[j]<=accepted[i],(i,j))
    def test_reverse_direction(self):
        for name,a,b,_ in cases():
            self.assertEqual(compare_schemas(a,b)['old_subset_new'],compare_schemas(b,a)['new_subset_old'],name)
    def test_unsupported_and_invalid(self):
        for s in (one(arr(minItems=True)),one(arr(maxItems=-1)),one(arr(minItems=1.5)),one(arr(items=[])),one(obj({'a':{'type':'integer','$schema':'x'}})),one(arr(uniqueItems=False)),one(arr({'type':'number'}))):
            self.assertEqual(compare_schemas(s,obj())['classification'],'unknown')
    def test_budget(self):
        x={'type':'integer'}
        for _ in range(20): x=arr(x)
        self.assertEqual(compare_schemas(one(x),obj())['classification'],'unknown')
    def test_zero_length_and_integral_cardinality(self):
        self.assertEqual(compare_schemas(one(arr(integer(),maxItems=0)),one(arr({'type':'boolean'},maxItems=0.0)))['classification'],'equivalent')
        self.assertEqual(compare_schemas(one(arr(False,minItems=2)),one(arr(integer(),minItems=3,maxItems=1)))['classification'],'equivalent')
    def test_report(self):
        r=run(); self.assertEqual(r['r2']['correct_all'],len(cases())); self.assertEqual(r['r2']['supported_total'],21)

if __name__=='__main__': unittest.main()
