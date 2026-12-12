"""Labelled development cases for recursive schema compatibility."""
import json
from time import perf_counter
from .schema_drift import compare_schemas as r1
from .schema_drift_r2 import compare_schemas as r2
from .schema_drift_benchmark import cases as original, obj, one, integer, string


def arr(items=True, **kw):
    return {'type': 'array', 'items': items, **kw}


def cases():
    i = integer(); s = string(); b = {'type':'boolean'}
    x = obj({'name':s}, ['name'])
    y = obj({'name':s, 'enabled':b}, ['name'])
    return [
        ('nested_same', one(x), one(x), 'identical'),
        ('nested_annotation', one(x), one({**x,'title':'Settings'}), 'equivalent'),
        ('nested_expand', one(x), one(y), 'expanded'),
        ('nested_restrict', one(y), one(x), 'restricted'),
        ('nested_required', one(y), one(obj({'name':s,'enabled':b},['name','enabled'])), 'restricted'),
        ('nested_open', one(x), one({**x,'additionalProperties':True}), 'expanded'),
        ('nested_unsat', one(obj({'x':False},['x'])), one(x), 'expanded'),
        ('nested_optional_false', one(obj({'x':False})), one(obj()), 'equivalent'),
        ('array_same', one(arr(i)), one(arr(i)), 'identical'),
        ('array_length_expand', one(arr(i,maxItems=2)), one(arr(i,maxItems=3)), 'expanded'),
        ('array_length_restrict', one(arr(i)), one(arr(i,minItems=1)), 'restricted'),
        ('array_item_expand', one(arr(integer(enum=[1]))), one(arr(integer(enum=[1,2]))), 'expanded'),
        ('array_item_restrict', one(arr(True)), one(arr(i)), 'restricted'),
        ('array_disjoint_items', one(arr(i)), one(arr(s)), 'incomparable'),
        ('array_empty_only', one(arr(False)), one(arr(i,maxItems=0)), 'equivalent'),
        ('array_impossible', one(arr(False,minItems=1)), one(arr(i)), 'expanded'),
        ('array_incompatible_lengths', one(arr(i,maxItems=1)), one(arr(i,minItems=2)), 'incomparable'),
        ('array_nested_object', one(arr(x)), one(arr(y)), 'expanded'),
        ('array_nested_array', one(arr(arr(i,maxItems=2))), one(arr(arr(i,maxItems=3))), 'expanded'),
        ('scalar_structural', one(i), one(x), 'incomparable'),
        ('boolean_property', one(True), one(i), 'restricted'),
        ('nested_pattern', one(x), one(obj({'name':string(pattern='a')})), 'unknown'),
        ('unique_items', one(arr(i)), one(arr(i,uniqueItems=True)), 'unknown'),
        ('tuple_items', one(arr(i)), one(arr(i,prefixItems=[i])), 'unknown'),
        ('array_contains', one(arr(i)), one(arr(i,contains=i)), 'unknown'),
        ('nested_ref', one(x), one(obj({'name':{'$ref':'#/defs/name'}})), 'unknown'),
    ]


def run():
    rows=[]
    for name,a,b,expected in cases():
        row={'case':name,'expected':expected}
        for label,fn in [('r1',r1),('r2',r2)]:
            start=perf_counter(); actual=fn(a,b); row[label]=actual['classification']; row[label+'_ms']=round((perf_counter()-start)*1000,4)
        rows.append(row)
    supported=[r for r in rows if r['expected']!='unknown']
    def score(key):
        return {'supported_total':len(supported),'correct_supported':sum(r[key]==r['expected'] for r in supported),'supported_decisions':sum(r[key]!='unknown' for r in supported),'correct_all':sum(r[key]==r['expected'] for r in rows),'total':len(rows),'unsupported_correct':sum(r[key]=='unknown' for r in rows if r['expected']=='unknown')}
    return {'dataset':'curated recursive development cases; not held-out','r1':score('r1'),'r2':score('r2'),'cases':rows}

if __name__=='__main__':
    r=run(); print(json.dumps(r,indent=2)); raise SystemExit(0 if all(x['r2']==x['expected'] for x in r['cases']) else 1)
