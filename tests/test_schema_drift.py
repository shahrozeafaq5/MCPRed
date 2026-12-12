import itertools
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from discovery.schema_drift import compare_schemas
from discovery.schema_drift_benchmark import cases, obj, integer, string, one, run
from jsonschema import Draft202012Validator

class SchemaDriftTests(unittest.TestCase):
    def test_labelled_cases(self):
        for name,a,b,expected in cases():
            with self.subTest(name=name):
                self.assertEqual(compare_schemas(a,b)['classification'],expected)

    def test_independent_finite_domain_oracle(self):
        # These closed finite schemas admit only objects enumerated below.
        # Expected inclusion is computed independently using jsonschema.
        domains=[integer(enum=[0]),integer(enum=[0,1]),integer(enum=[1]),string(enum=['x']),{'type':'boolean'},integer(minimum=1,maximum=0)]
        schemas=[obj({'a':d,'b':{'type':'boolean'}},r) for d in domains for r in [[],['a'],['b'],['a','b']]]
        missing=object(); values=[missing,0,1,'x',True,False]
        universe=[{k:v for k,v in zip(('a','b'),p) if v is not missing} for p in itertools.product(values,repeat=2)]
        accepted=[{i for i,x in enumerate(universe) if Draft202012Validator(s).is_valid(x)} for s in schemas]
        for i,j in itertools.product(range(len(schemas)),repeat=2):
            got=compare_schemas(schemas[i],schemas[j])
            self.assertEqual(got['old_subset_new'],accepted[i]<=accepted[j],(i,j))
            self.assertEqual(got['new_subset_old'],accepted[j]<=accepted[i],(i,j))

    def test_reversed_direction(self):
        for name,a,b,_ in cases():
            x,y=compare_schemas(a,b),compare_schemas(b,a)
            self.assertEqual(x['old_subset_new'],y['new_subset_old'],name)

    def test_no_mutation(self):
        a=one(integer(enum=[2,1])); b=one(integer(enum=[1,2]))
        compare_schemas(a,b)
        self.assertEqual(a['properties']['value']['enum'],[2,1])

    def test_unknown_and_malformed(self):
        for s in [None,[],{'type':'object','required':[1]},one(integer(minimum=True)),one(string(maxLength=-1)),one(integer(enum=[1,1.0])),one(integer(enum=[float('nan')])),one({'type':'integer','format':'int64'}),one({'type':'integer','$id':'urn:x'}),obj(title=3)]:
            self.assertEqual(compare_schemas(s,obj())['classification'],'unknown')

    def test_resource_limits(self):
        cycle=[];cycle.append(cycle)
        for s in [obj(default=cycle),obj(default='x'*4097),obj(default=[0]*2049),obj({str(i):integer() for i in range(65)}),one(integer(enum=list(range(65))))]:
            self.assertEqual(compare_schemas(s,obj())['classification'],'unknown')

    def test_absent_properties_default_open(self):
        self.assertEqual(compare_schemas({'type':'object'},obj(extra=True))['classification'],'equivalent')

    def test_benchmark_report(self):
        r=run(); self.assertEqual(r['semantic']['correct_all'],40)
        self.assertEqual(r['semantic']['supported_total'],32)
        self.assertEqual(r['baseline']['supported_correct'],4)

if __name__=='__main__': unittest.main()
