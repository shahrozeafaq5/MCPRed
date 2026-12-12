"""Small, labelled, benign development benchmark; not a held-out evaluation."""
import json
from time import perf_counter
from .schema_drift import compare_schemas, _check_json, Unsupported


def obj(props=None, required=(), extra=False, **kw):
    return {'type':'object','properties':props or {},'required':list(required),'additionalProperties':extra,**kw}


def integer(**kw): return {'type':'integer',**kw}
def string(**kw): return {'type':'string',**kw}
def one(s, **kw): return obj({'value':s}, ['value'], **kw)


def cases():
    i=integer(); s=string(); flag={'type':'boolean'}; null={'type':'null'}
    a=one(integer(minimum=1,maximum=100))
    b=one(integer(minimum=1,maximum=50))
    c=one(integer(minimum=50,maximum=150))
    return [
      ('same_integer',one(i),one(i),'identical'),
      ('same_empty',obj(),obj(),'identical'),
      ('same_open',obj(extra=True),obj(extra=True),'identical'),
      ('key_order',a,dict(reversed(list(a.items()))),'identical'),
      ('title_change',a,{**a,'title':'Count'},'equivalent'),
      ('description_change',one(i),one(integer(description='Count')),'equivalent'),
      ('required_order',obj({'a':i,'b':s},['a','b']),obj({'a':i,'b':s},['b','a']),'equivalent'),
      ('integer_rounding',one(integer(minimum=1.2)),one(integer(minimum=2)),'equivalent'),
      ('exclusive_bounds',one(integer(exclusiveMinimum=0,exclusiveMaximum=4)),one(integer(minimum=1,maximum=3)),'equivalent'),
      ('enum_order',one(string(enum=['red','blue'])),one(string(enum=['blue','red'])),'equivalent'),
      ('finite_range_enum',one(integer(minimum=1,maximum=3)),one(integer(enum=[1,2,3])),'equivalent'),
      ('const_enum',one(string(const='red')),one(string(enum=['red'])),'equivalent'),
      ('boolean_enum',one(flag),one({'type':'boolean','enum':[True,False]}),'equivalent'),
      ('empty_sets',one(integer(minimum=2,maximum=1)),one(string(minLength=2,maxLength=1)),'equivalent'),
      ('range_expansion',b,a,'expanded'),
      ('range_restriction',a,b,'restricted'),
      ('range_overlap',a,c,'incomparable'),
      ('type_switch',one(i),one(s),'incomparable'),
      ('required_removed',one(i),obj({'value':i}),'expanded'),
      ('required_added',obj({'value':i}),one(i),'restricted'),
      ('optional_added_closed',obj(),obj({'value':i}),'expanded'),
      ('optional_added_open',obj(extra=True),obj({'value':i},extra=True),'restricted'),
      ('open_to_closed',obj(extra=True),obj(),'restricted'),
      ('closed_to_open',obj(),obj(extra=True),'expanded'),
      ('enum_expansion',one(string(enum=['a'])),one(string(enum=['a','b'])),'expanded'),
      ('enum_disjoint',one(string(enum=['a'])),one(string(enum=['b'])),'incomparable'),
      ('string_length_expansion',one(string(minLength=2,maxLength=3)),one(string(maxLength=4)),'expanded'),
      ('string_length_restriction',one(s),one(string(minLength=1)),'restricted'),
      ('empty_string',one(string(maxLength=0)),one(string(const='')),'equivalent'),
      ('nullable_type_switch',one(null),one(flag),'incomparable'),
      ('empty_to_nonempty',one(integer(minimum=3,maximum=2)),one(i),'expanded'),
      ('optional_impossible',obj({'value':integer(minimum=3,maximum=2)}),obj(),'equivalent'),
      ('unknown_pattern',one(s),one(string(pattern='a')),'unknown'),
      ('unknown_nested',one(i),one(obj({'inner':i})),'unknown'),
      ('unknown_array',one(i),one({'type':'array','items':i}),'unknown'),
      ('unknown_union',one(i),one({'type':['integer','null']}),'unknown'),
      ('unknown_ref',one(i),one({'$ref':'#/$defs/item'}),'unknown'),
      ('unknown_conditional',a,{**a,'if':{},'then':{}},'unknown'),
      ('unknown_dialect',a,{**a,'$schema':'http://json-schema.org/draft-07/schema#'},'unknown'),
      ('unknown_multiple',one(i),one(integer(multipleOf=2)),'unknown'),
    ]


def run():
    rows=[]
    for name,a,b,expected in cases():
        start=perf_counter()
        result=compare_schemas(a,b)
        elapsed=(perf_counter()-start)*1000
        try:
            baseline='identical' if _check_json(a)==_check_json(b) else 'unknown'
        except Unsupported:
            baseline='unknown'
        rows.append({'case':name,'expected':expected,'baseline':baseline,'actual':result['classification'],'ms':round(elapsed,4)})
    supported=[r for r in rows if r['expected']!='unknown']
    def score(field):
        correct=sum(r[field]==r['expected'] for r in rows)
        decided=sum(r[field]!='unknown' for r in supported)
        correct_supported=sum(r[field]==r['expected'] for r in supported)
        return {'correct_all':correct,'total':len(rows),'supported_correct':correct_supported,'supported_total':len(supported),'supported_decisions':decided,'supported_accuracy_pct':round(100*correct_supported/len(supported),2),'supported_coverage_pct':round(100*decided/len(supported),2)}
    return {'dataset':'curated development cases; not held-out','baseline':score('baseline'),'semantic':score('actual'),'cases':rows}

if __name__=='__main__':
    report=run()
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if all(r['actual']==r['expected'] for r in report['cases']) else 1)
