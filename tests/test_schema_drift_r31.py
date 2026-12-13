import copy
import itertools
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from discovery import schema_drift_r31 as r31, schema_drift_r2 as r2
from discovery.schema_drift_benchmark import cases as r1_cases
from discovery.schema_drift_r2_benchmark import cases as r2_cases
from jsonschema import Draft6Validator,Draft7Validator,Draft201909Validator,Draft202012Validator

DIALECTS=[('http://json-schema.org/draft-06/schema#',Draft6Validator),('http://json-schema.org/draft-07/schema#',Draft7Validator),('https://json-schema.org/draft/2019-09/schema',Draft201909Validator),('https://json-schema.org/draft/2020-12/schema',Draft202012Validator)]
def obj(s): return {'type':'object','properties':{'value':s},'required':['value'],'additionalProperties':False}

def schema(uri,s):return {'$schema':uri,**obj(s)}

class Tests(unittest.TestCase):
    def test_frozen_cases(self):
        for name,a,b,_ in r1_cases()+r2_cases():
            expected = 'equivalent' if name == 'unknown_dialect' else r2.compare_schemas(a,b)['classification']
            self.assertEqual(r31.compare_schemas(a,b)['classification'],expected,name)
    def test_cross_dialect(self):
        for a,b in itertools.product(DIALECTS,repeat=2):
            s=schema(a[0],{'type':'integer','minimum':0,'maximum':3});t=schema(b[0],{'type':'integer','minimum':0,'maximum':2})
            self.assertEqual(r31.compare_schemas(s,t)['classification'],'restricted')
    def test_exact_hashes_and_no_mutation(self):
        a=schema(DIALECTS[0][0],{'type':'boolean'});b=schema(DIALECTS[1][0],{'type':'boolean'});before=copy.deepcopy([a,b]);x=r31.compare_schemas(a,b)
        self.assertEqual([a,b],before);self.assertEqual(x['classification'],'equivalent');self.assertNotEqual(x['old_hash'],x['new_hash'])
    def test_unsupported_dialects(self):
        for uri in ['http://json-schema.org/draft-04/schema#','http://json-schema.org/schema#','https://example.invalid/schema',None,False,'http://json-schema.org/draft-07/schema#other']:
            s=schema(uri,{'type':'integer'});self.assertEqual(r31.compare_schemas(s,s)['classification'],'unknown')
    def test_unsupported_constructs(self):
        for uri,_ in DIALECTS:
            for prop in [{'$ref':'https://example.invalid/schema'},{'type':'string','pattern':'x'},{'type':'string','format':'email'},{'type':'array','items':[{'type':'string'}]},{'type':'string','anyOf':[{'type':'string'}]},{'type':'integer','exclusiveMinimum':True},{'type':'string','$schema':DIALECTS[0][0]},{'type':'number'},{'type':['string','null']}]:
                s=schema(uri,prop);self.assertEqual(r31.compare_schemas(s,s)['classification'],'unknown')
    def test_empty_fragment(self):
        a=schema(DIALECTS[-1][0]+'#',{'type':'boolean'});b=schema(DIALECTS[-1][0],{'type':'boolean'})
        self.assertEqual(r31.compare_schemas(a,b)['classification'],'equivalent')
    def test_independent_exhaustive_finite_domains(self):
        # Exhaustive universe for these closed finite integer/boolean/object/array schemas.
        ds=[{'type':'integer','minimum':0,'maximum':2},{'type':'integer','exclusiveMinimum':0,'maximum':2},{'type':'integer','enum':[1]}, {'type':'boolean'}, {'type':'array','items':{'type':'boolean'},'maxItems':2}, {'type':'array','items':False,'maxItems':2}, {'type':'object','properties':{'flag':{'type':'boolean'}},'additionalProperties':False}]
        values=[0,1,2,0.0,1.0,2.0,True,False,{}, {'flag':True},{'flag':False}]+[list(x) for n in range(3) for x in itertools.product([True,False],repeat=n)]
        universe=[{'value':v} for v in values]; pairs=[(schema(uri,s),V) for uri,V in DIALECTS for s in ds]
        domains=[]
        for s,V in pairs:
            V.check_schema(s);validator=V(s);domains.append({i for i,v in enumerate(universe) if validator.is_valid(v)})
        for i,j in itertools.product(range(len(pairs)),repeat=2):
            got=r31.compare_schemas(pairs[i][0],pairs[j][0]);self.assertEqual((got['old_subset_new'],got['new_subset_old']),(domains[i]<=domains[j],domains[j]<=domains[i]),(i,j))
    def test_resource_limits(self):
        a=schema(DIALECTS[1][0],{'type':'string','title':'a'*4097});self.assertEqual(r31.compare_schemas(a,a)['classification'],'unknown')

class EvaluationTests(unittest.TestCase):
    def test_evaluation_rows(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'research/schema_drift'))
        import evaluate_r31 as ev
        from discovery import schema_drift as r1
        a=schema(DIALECTS[1][0],{'type':'integer','minimum':0,'maximum':2});b=schema(DIALECTS[-1][0],{'type':'integer','minimum':0,'maximum':1})
        row={'oldSchemaHash':ev.base.digest(a),'newSchemaHash':ev.base.digest(b),'oldInputSchema':a,'newInputSchema':b}
        prior={k:row[k] for k in ('oldSchemaHash','newSchemaHash')}
        prior['engines']={'r2':ev.base.run_engine(r2.compare_schemas,a,b,1),'ibm':ev.base.result(reason='not comparable',status='not_comparable')};prior['truth']={'label':'unlabelled'}
        rows,summary=ev.evaluate_rows('D3',[row],[prior],r1,r2,r31,1)
        self.assertEqual(summary['new_decisions'],1);self.assertEqual(summary['labelled_count'],0);self.assertEqual(rows[0]['engines']['r31']['label'],'restricted')
        with self.assertRaises(ValueError):ev.evaluate_rows('D3',[row],[],r1,r2,r31,1)

if __name__=='__main__': unittest.main()
