"""MCPRed offline HISTOR development baseline. Python 3.11+.
Run from repository root. No MCP execution, network, DB or production changes.
Results remain in research/schema_drift/local/ (already ignored).
"""
import argparse
from collections import Counter
import copy
from decimal import Decimal
import hashlib
import importlib.metadata as meta
import itertools
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import unittest

FROZEN = {'D1.json':'8a1a2eca3ccf489e67a64a7208883ffef4dc2ca303fa4530dc05e3e4e3bab5e9',
          'D2.jsonl':'602f865fbbb22b0ce1703413712a80b9681ff7b23bf4e87f3a4ed62e697a61d5',
          'D3.jsonl':'4963e895bf9ec4984460387615ffd6bc3adefc0af77a47365b7b7c85cb335f1b'}
COUNTS = {'D2':{'development':761,'evaluation':239},'D3':{'development':383,'evaluation':117}}
BLOBS = {'r1':'de61eaa7ac269435dd049f23737a21d7d807ec89','r2':'2da5d75fc4e7c239c2775258e4da48d3c5efbebe'}
DRAFT4 = 'http://json-schema.org/draft-04/schema'
DRAFT20 = 'https://json-schema.org/draft/2020-12/schema'
ANN = {'title','description','$comment','default','examples','deprecated','readOnly','writeOnly'}
MAPS = {'properties','patternProperties','$defs','definitions','dependentSchemas','dependencies'}
ARRAYS = {'allOf','anyOf','oneOf','prefixItems'}
SINGLES = {'not','if','then','else','contains','items','additionalItems','additionalProperties','propertyNames','unevaluatedItems','unevaluatedProperties','contentSchema'}
COMMON = {'type','enum','minimum','maximum','multipleOf','minLength','maxLength','properties','required','additionalProperties','minProperties','maxProperties','items','minItems','maxItems','uniqueItems','allOf','anyOf','oneOf','not'}
MODERN = COMMON | {'const','exclusiveMinimum','exclusiveMaximum'}
CAP = 256
MAX_LINE = 4*1024*1024

class Skip(ValueError): pass


def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()


def blob(path):
    data=path.read_bytes().replace(b'\r\n',b'\n')  # Git text checkout may use CRLF.
    return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()


def unique(pairs):
    d=dict(pairs)
    if len(d)!=len(pairs): raise ValueError('duplicate JSON keys')
    return d


def load(s):
    def bad(_): raise ValueError('nonfinite JSON')
    return json.loads(s,parse_float=Decimal,parse_constant=bad,object_pairs_hook=unique)


def encode(v):
    # Same content encoding as frozen collector.
    if isinstance(v,Decimal): return str(v)
    if isinstance(v,list): return '['+','.join(map(encode,v))+']'
    if isinstance(v,dict): return '{'+','.join(encode(k)+':'+encode(v[k]) for k in sorted(v))+'}'
    return json.dumps(v,ensure_ascii=True,allow_nan=False)


def digest(v): return hashlib.sha256(encode(v).encode()).hexdigest()


def native(v):
    # Never silently round a declaration's decimal numbers for an engine.
    if isinstance(v,Decimal):
        f=float(v)
        if not math.isfinite(f) or Decimal.from_float(f)!=v: raise Skip('non-exact decimal conversion')
        return f
    if isinstance(v,list): return [native(x) for x in v]
    if isinstance(v,dict): return {k:native(x) for k,x in v.items()}
    return v


def nodes(s):
    if not isinstance(s,dict): return
    yield s
    for k,v in s.items():
        if k in MAPS and isinstance(v,dict):
            for c in v.values(): yield from nodes(c)
        elif (k in ARRAYS or k=='items') and isinstance(v,list):
            for c in v: yield from nodes(c)
        elif k in SINGLES: yield from nodes(v)


def dialect(s):
    if not isinstance(s,dict) or '$schema' not in s: return 'assumed-2020-12'
    x=s['$schema']
    if not isinstance(x,str): return 'invalid-dialect'
    x=x.rstrip('#/')
    if x==DRAFT20: return '2020-12'
    if x==DRAFT4: return 'draft4'
    return 'other-explicit-dialect'


def projected(s,*,ibm=False,root=True):
    """Conservative allowlist. Never resolve refs or evaluate regex/formats.
    Strip only known annotations and root dialect, preserving property names.
    """
    if isinstance(s,bool):
        if ibm: raise Skip('boolean schema not Draft 4')
        return s
    if not isinstance(s,dict): raise Skip('invalid schema node')
    allowed=COMMON if ibm else MODERN
    d={}
    for k,v in s.items():
        if k in ANN or (root and k=='$schema'): continue
        if k not in allowed: raise Skip('outside '+('common Draft 4' if ibm else 'oracle')+' fragment: '+k)
        if k=='properties':
            if not isinstance(v,dict): raise Skip('invalid properties')
            d[k]={n:projected(c,ibm=ibm,root=False) for n,c in v.items()}
        elif k in ARRAYS:
            if not isinstance(v,list): raise Skip('invalid composition')
            d[k]=[projected(c,ibm=ibm,root=False) for c in v]
        elif k in {'items','additionalProperties','not'}:
            # Draft 4 additionalProperties permits a literal boolean.
            if k=='additionalProperties' and isinstance(v,bool): d[k]=v
            else: d[k]=projected(v,ibm=ibm,root=False)
        else: d[k]=copy.deepcopy(v)
    return d


def relation(ab,ba):
    if ab is None or ba is None: return 'unknown'
    return 'equivalent' if ab and ba else 'expanded' if ab else 'restricted' if ba else 'incomparable'


def result(label='unknown',ab=None,ba=None,reason=None,status='abstained',ms=None):
    return dict(label=label,old_subset_new=ab,new_subset_old=ba,reason=reason,status=status,median_ms=ms)


def run_engine(fn,a,b,repetitions):
    rows=[]; timings=[]
    for _ in range(repetitions):
        x,y=copy.deepcopy(a),copy.deepcopy(b)
        t=time.perf_counter_ns()
        try:
            v=fn(x,y)
            ab,ba=v['old_subset_new'],v['new_subset_old']
            label=v['classification']
            if label=='identical': label='equivalent'
            if label!='unknown' and (type(ab) is not bool or type(ba) is not bool or relation(ab,ba)!=label): raise ValueError('inconsistent decision')
            r=result(label,ab,ba,v.get('reason'), 'decided' if label!='unknown' else 'abstained')
        except Exception as e: r=result(reason=type(e).__name__,status='error')
        timings.append((time.perf_counter_ns()-t)/1e6); rows.append(r)
    if any(x!=rows[0] for x in rows): return result(reason='non-reproducible',status='unstable',ms=statistics.median(timings))
    rows[0]['median_ms']=statistics.median(timings)
    return rows[0]


def preflight(a,b,r1):
    # Apply existing structural/representation bounds to all research engines.
    r1._check_json(a);r1._check_json(b)


def ibm_prepare(a,b):
    from jsonschema import Draft4Validator,Draft202012Validator
    ds={dialect(a),dialect(b)}
    if not ds <= {'assumed-2020-12','2020-12'} and ds!={'draft4'}: raise Skip('incompatible or unverified dialect')
    x,y=projected(a,ibm=True),projected(b,ibm=True)
    if ds!={'draft4'}:
        Draft202012Validator.check_schema(a); Draft202012Validator.check_schema(b)
        # Draft4's integer representation differs from newer drafts. Avoid
        # mixing number and integer within this conservative projection.
        ts=set()
        for n in itertools.chain(nodes(x),nodes(y)):
            t=n.get('type',[]); ts.update(t if isinstance(t,list) else [t])
        if {'integer','number'}<=ts: raise Skip('mixed integer/number dialect semantics')
        if any(type(v) is float for n in itertools.chain(nodes(x),nodes(y)) for v in n.get('enum',[])):
            raise Skip('fractional/integral float enum dialect ambiguity')
    if ds=={'draft4'}:
        Draft4Validator.check_schema(a);Draft4Validator.check_schema(b)
    Draft4Validator.check_schema(x);Draft4Validator.check_schema(y)
    return x,y,'native-draft4' if ds=={'draft4'} else 'common-keyword-projection'


def ibm_worker():
    from jsonsubschema import isSubschema
    req=json.load(sys.stdin)
    def fn(x,y):
        ab=isSubschema(copy.deepcopy(x),copy.deepcopy(y));ba=isSubschema(copy.deepcopy(y),copy.deepcopy(x))
        if type(ab) is not bool or type(ba) is not bool:
            return dict(classification='unknown',old_subset_new=None,new_subset_old=None,reason='nonboolean IBM result')
        return dict(classification=relation(ab,ba),old_subset_new=ab,new_subset_old=ba)
    print(json.dumps(run_engine(fn,req['a'],req['b'],req['repetitions'])))


def run_ibm(a,b,repetitions,timeout):
    try: x,y,cohort=ibm_prepare(a,b)
    except Skip as e: return result(reason=str(e),status='not_comparable')
    except Exception as e: return result(reason='schema/projection validation: '+type(e).__name__,status='not_comparable')
    try:
        p=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--ibm-worker'],input=json.dumps({'a':x,'b':y,'repetitions':repetitions}),text=True,encoding='utf-8',capture_output=True,timeout=timeout,check=False)
        if p.returncode: r=result(reason='IBM worker exit '+str(p.returncode),status='error')
        else: r=json.loads(p.stdout.strip().splitlines()[-1])
    except subprocess.TimeoutExpired: r=result(reason='IBM worker time limit',status='timeout')
    except Exception as e: r=result(reason=type(e).__name__,status='error')
    r['cohort']=cohort
    return r


def finite(s,depth=0):
    """Independent finite *superset* construction; never sample infinite sets.
    Only used as a mathematical oracle on ordinary, local schema data.
    """
    if depth>8: raise Skip('oracle depth cap')
    if s is False: return []
    if s is True: raise Skip('unbounded boolean schema')
    if 'const' in s: return [s['const']]
    if 'enum' in s:
        if len(s['enum'])>CAP: raise Skip('oracle enum cap')
        return s['enum']
    t=s.get('type')
    if isinstance(t,list):
        out=[]
        for k in t:
            out.extend(finite({**s,'type':k},depth+1))
            if len(out)>CAP: raise Skip('oracle union cap')
        return out
    if t=='boolean': return [False,True]
    if t=='null': return [None]
    if t=='integer':
        lows=[]; highs=[]
        if 'minimum' in s: lows.append(math.ceil(s['minimum']))
        if 'exclusiveMinimum' in s: lows.append(math.floor(s['exclusiveMinimum'])+1)
        if 'maximum' in s: highs.append(math.floor(s['maximum']))
        if 'exclusiveMaximum' in s: highs.append(math.ceil(s['exclusiveMaximum'])-1)
        if not lows or not highs: raise Skip('unbounded integer')
        lo,hi=max(lows),min(highs)
        if hi-lo+1>CAP: raise Skip('oracle integer cap')
        return list(range(lo,hi+1))
    if t=='string' and s.get('maxLength')==0: return ['']
    if t=='array':
        hi=s.get('maxItems'); lo=s.get('minItems',0)
        if hi is None or hi>8: raise Skip('array bound unavailable or large')
        hi,lo=int(hi),int(lo)
        if hi<lo: return []
        if hi==0: return [[]]
        items=finite(s.get('items',True),depth+1)
        if sum(len(items)**n for n in range(lo,hi+1))>CAP: raise Skip('oracle array cap')
        return [list(x) for n in range(lo,hi+1) for x in itertools.product(items,repeat=n)]
    if t=='object' and s.get('additionalProperties') is False:
        props=s.get('properties',{}); req=set(s.get('required',[]))
        if req-set(props): return []
        if len(props)>10: raise Skip('oracle property cap')
        missing=object(); choices=[]; count=1
        for k,v in props.items():
            vals=finite(v,depth+1)
            if k not in req: vals=[missing]+vals
            count*=len(vals)
            if count>CAP: raise Skip('oracle object cap')
            choices.append(vals)
        return [{k:v for k,v in zip(props,x) if v is not missing} for x in itertools.product(*choices)]
    raise Skip('finite envelope not established')


def oracle(a,b):
    from jsonschema import Draft202012Validator as V
    if {dialect(a),dialect(b)}-{'2020-12','assumed-2020-12'}: return {'label':'unlabelled','reason':'oracle requires Draft 2020-12'}
    try:
        x,y=projected(a),projected(b)
        V.check_schema(a);V.check_schema(b)
        if json.dumps(x,sort_keys=True,separators=(',',':'))==json.dumps(y,sort_keys=True,separators=(',',':')):
            return {'label':'equivalent','method':'identical assertion structure after known annotation removal','old_subset_new':True,'new_subset_old':True}
        u=finite(x)+finite(y)
        # Bound actual validation work as well as candidate count.
        def count(v):
            if isinstance(v,dict): return 1+sum(count(z) for z in v.values())
            if isinstance(v,list): return 1+sum(count(z) for z in v)
            return 1
        if sum(count(v) for v in u)*(count(x)+count(y))>250000: raise Skip('oracle validation work cap')
        va,vb=V(a),V(b)
        aa={i for i,v in enumerate(u) if va.is_valid(v)};bb={i for i,v in enumerate(u) if vb.is_valid(v)}
        ab,ba=aa<=bb,bb<=aa
        return {'label':relation(ab,ba),'method':'exhaustive finite envelopes + independent Draft202012Validator','universe_count_with_duplicates':len(u),'old_subset_new':ab,'new_subset_old':ba}
    except Skip as e: return {'label':'unlabelled','reason':str(e)}
    except Exception as e: return {'label':'unlabelled','reason':type(e).__name__}


def dataset(root):
    here=root/'research/schema_drift'; local=here/'local'
    manifest=load((here/'collection-manifest.json').read_text(encoding='utf-8-sig'))
    for name,expected in FROZEN.items():
        if manifest['outputs'].get(name)!=expected or sha(local/name)!=expected: raise ValueError('frozen dataset mismatch: '+name)
    dev={}; split_servers={'development':set(),'evaluation':set()}; split_hashes={'development':set(),'evaluation':set()}
    for label,counts in COUNTS.items():
        actual=Counter(); dev[label]=[]; seen=set()
        with (local/(label+'.jsonl')).open('rb') as f:
            while raw:=f.readline(MAX_LINE+1):
                if len(raw)>MAX_LINE: raise ValueError('record too large')
                row=load(raw); part=row['split']; server=row['serverId']
                if part not in counts: raise ValueError('invalid split')
                actual[part]+=1; split_servers[part].add(server)
                hashes=[row['schemaHash']] if label=='D2' else [row['oldSchemaHash'],row['newSchemaHash']]
                split_hashes[part].update(hashes)
                key=tuple(hashes)
                if key in seen: raise ValueError('duplicate frozen record')
                seen.add(key)
                if part!='development': continue # do not analyze evaluation schema content
                fields=['inputSchema'] if label=='D2' else ['oldInputSchema','newInputSchema']
                if any(digest(row[k])!=h for k,h in zip(fields,hashes)): raise ValueError('schema content hash mismatch')
                if label=='D3' and (row['groundTruth']!='unlabelled' or hashes[0]==hashes[1]): raise ValueError('invalid historical record')
                dev[label].append(row)
        if actual!=counts: raise ValueError('split counts mismatch: '+label)
    if split_servers['development'] & split_servers['evaluation']: raise ValueError('server-ID split leakage')
    return dev,{'counts':COUNTS,'server_id_overlap':0,'cross_split_exact_schema_hash_overlap':len(split_hashes['development'] & split_hashes['evaluation'])}


def summarize(rows,engines):
    out={}
    for name in engines:
        rs=[r['engines'][name] for r in rows]; labels=Counter(x['label'] for x in rs); statuses=Counter(x['status'] for x in rs)
        timed=[x['median_ms'] for x in rs if x['median_ms'] is not None]
        decided=[x['median_ms'] for x in rs if x['status']=='decided' and x['median_ms'] is not None]
        out[name]={'total':len(rs),'labels':dict(labels),'statuses':dict(statuses),'decision_coverage_pct':100*statuses['decided']/len(rs) if rs else None,'median_attempt_ms':statistics.median(timed) if timed else None,'median_decided_ms':statistics.median(decided) if decided else None,'reasons':dict(Counter(x['reason'] for x in rs if x['reason']))}
    return out


def main(args):
    root=args.repo.resolve(); dev,audit=dataset(root)
    print('Frozen datasets verified:',audit,flush=True)
    if args.check: return
    backend=root/'backend'; sys.path.insert(0,str(backend))
    from discovery import schema_drift as r1,schema_drift_r2 as r2
    actual={k:blob(Path(m.__file__)) for k,m in [('r1',r1),('r2',r2)]}
    if actual!=BLOBS: raise ValueError('R1/R2 differ from frozen D1 engine blobs: '+repr(actual))
    import jsonschema
    if not args.skip_ibm:
        if meta.version('jsonsubschema')!='0.0.8': raise ValueError('require IBM jsonsubschema==0.0.8')
        from jsonsubschema import isSubschema
    engines={'r1':r1.compare_schemas,'r2':r2.compare_schemas}
    d2=[]; d3=[]; occ=Counter(); presence=Counter(); combos=Counter(); rejected_presence=Counter(); dialects=Counter(); types=Counter(); d3presence=Counter(); d3rejected=Counter()
    for i,row in enumerate(dev['D2']):
        raw=row['inputSchema']; keys=Counter(k for n in nodes(raw) for k in n);occ.update(keys);presence.update(keys.keys());dialects[dialect(raw)]+=1
        types.update(encode(n['type']) if 'type' in n else '(missing)' for n in nodes(raw))
        r={'schemaHash':row['schemaHash'],'dialect':dialect(raw),'engines':{}}
        try:
            s=native(raw);preflight(s,s,r1)
            for k,fn in engines.items(): r['engines'][k]=run_engine(fn,s,s,args.repetitions)
        except (Skip,r1.Unsupported,RecursionError,ValueError,OverflowError) as e:
            for k in engines: r['engines'][k]=result(reason=str(e),status='preflight_skip')
        if r['engines']['r2']['status']!='decided':
            rejected_presence.update(keys.keys())
            combo=tuple(sorted(set(keys)-COMMON-ANN-{'$schema','const','exclusiveMinimum','exclusiveMaximum'}))
            combos[combo]+=1
        d2.append(r)
    print('D2 development done:',len(d2),flush=True)
    names=list(engines)+([] if args.skip_ibm else ['ibm'])
    for i,row in enumerate(dev['D3']):
        a0,b0=row['oldInputSchema'],row['newInputSchema']
        pairkeys={k for n in itertools.chain(nodes(a0),nodes(b0)) for k in n};d3presence.update(pairkeys)
        r={'oldSchemaHash':row['oldSchemaHash'],'newSchemaHash':row['newSchemaHash'],'dialects':[dialect(a0),dialect(b0)],'engines':{},'truth':{'label':'unlabelled'}}
        try:
            a,b=native(a0),native(b0);preflight(a,b,r1)
            for k,fn in engines.items(): r['engines'][k]=run_engine(fn,a,b,args.repetitions)
            if not args.skip_ibm: r['engines']['ibm']=run_ibm(a,b,args.repetitions,args.timeout)
            r['truth']=oracle(a,b)
        except (Skip,r1.Unsupported,RecursionError,ValueError,OverflowError) as e:
            for k in names:r['engines'].setdefault(k,result(reason=str(e),status='preflight_skip'))
            r['truth']={'label':'unlabelled','reason':str(e)}
        if r['engines']['r2']['status']!='decided': d3rejected.update(pairkeys)
        d3.append(r)
        if (i+1)%25==0 or i+1==len(dev['D3']): print(f'D3 development {i+1}/{len(dev["D3"])}',flush=True)
    agreement={}; paired={}
    for a,b in itertools.combinations(names,2):
        key=a+' vs '+b
        agreement[key]=dict(Counter(r['engines'][a]['label']+' | '+r['engines'][b]['label'] for r in d3))
        joint=[r for r in d3 if all(r['engines'][k]['status']=='decided' for k in (a,b))]
        paired[key]={'joint_decisions':len(joint),'agreement':sum(r['engines'][a]['label']==r['engines'][b]['label'] for r in joint),'disagreement':sum(r['engines'][a]['label']!=r['engines'][b]['label'] for r in joint),'median_ms':{k:statistics.median(r['engines'][k]['median_ms'] for r in joint) if joint else None for k in (a,b)}}
    labelled=[r for r in d3 if r['truth']['label']!='unlabelled']; scores={}
    for name in names:
        comparable=[r for r in labelled if name!='ibm' or r['engines'][name].get('cohort')=='common-keyword-projection']
        decided=[r for r in comparable if r['engines'][name]['status']=='decided']; correct=sum(r['truth']['label']==r['engines'][name]['label'] for r in decided)
        scores[name]={'labelled_comparable':len(comparable),'decided':len(decided),'correct':correct,'wrong':len(decided)-correct,'accuracy_all_labelled_pct':100*correct/len(comparable) if comparable else None,'accuracy_when_decided_pct':100*correct/len(decided) if decided else None}
    summary={'method':'Development only; raw content hashes verified; IBM conservative common-fragment projection, no remote references or regex processing; independent partial oracle; no unlabelled accuracy','dataset_audit':audit,'source_blob_sha':actual,'versions':{'python':platform.python_version(),'platform':platform.platform(),'jsonschema':meta.version('jsonschema'),'jsonsubschema':None if args.skip_ibm else meta.version('jsonsubschema')},'repetitions':args.repetitions,'ibm_worker_timeout_seconds':args.timeout,'D2':{'support':summarize(d2,engines),'dialects':dict(dialects),'type_occurrences':dict(types),'keyword_occurrences':dict(occ),'keyword_schema_presence':dict(presence),'keyword_presence_in_R2_nondecisions':dict(rejected_presence),'noncommon_keyword_combinations_in_R2_nondecisions':{' | '.join(k) or '(none)':v for k,v in combos.items()}},'D3':{'keyword_pair_presence':dict(d3presence),'keyword_presence_in_R2_nondecisions':dict(d3rejected),'engines':summarize(d3,names),'agreement_matrix':agreement,'paired_decisions':paired,'independently_labelled':len(labelled),'unlabelled':len(d3)-len(labelled),'oracle_methods':dict(Counter(r['truth'].get('method',r['truth'].get('reason','not labelled')) for r in d3)),'labelled_subset_scores':scores,'ibm_cohorts':dict(Counter(r['engines']['ibm'].get('cohort',r['engines']['ibm']['status']) for r in d3)) if not args.skip_ibm else None}}
    out=root/'research/schema_drift/local'
    for filename,obj in [('baseline-results.json',{'summary':summary,'D2':d2,'D3':d3}),('baseline-summary.json',summary)]:
        p=out/filename;tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=True)+'\n',encoding='utf-8');tmp.replace(p)
    print(json.dumps(summary,indent=2,ensure_ascii=True))


class Tests(unittest.TestCase):
    def test_exact_decimal(self):
        self.assertEqual(native(Decimal('1.5')),1.5)
        self.assertIs(type(native(Decimal('1.0'))),float)
        with self.assertRaises(Skip): native(Decimal('0.1'))
    def test_direction(self):
        self.assertEqual(relation(True,False),'expanded');self.assertEqual(relation(False,True),'restricted')
    def test_keywords_not_property_names(self):
        s={'properties':{'pattern':{'type':'string'}}};self.assertEqual(set(k for n in nodes(s) for k in n),{'properties','type'})
        self.assertIn('pattern',projected(s)['properties'])
    def test_reference_rejected(self):
        with self.assertRaises(Skip): projected({'$ref':'https://example.invalid/a'})
    def test_pattern_rejected(self):
        with self.assertRaises(Skip): projected({'type':'string','pattern':'x'})
    def test_annotation_oracle(self):
        self.assertEqual(oracle({'type':'string','description':'A'},{'type':'string','description':'B'})['label'],'equivalent')
    def test_finite_oracle(self):
        a={'type':'integer','minimum':0,'maximum':3};b={**a,'multipleOf':2}
        self.assertEqual(oracle(a,b)['label'],'restricted');self.assertEqual(oracle(b,a)['label'],'expanded')
    def test_unbounded_oracle(self):
        self.assertEqual(oracle({'type':'integer'},{'type':'integer','minimum':0})['label'],'unlabelled')
    def test_array_and_object(self):
        a={'type':'object','properties':{'x':{'type':'array','items':{'type':'boolean'},'maxItems':2}},'additionalProperties':False}
        b=copy.deepcopy(a);b['properties']['x']['uniqueItems']=True
        self.assertEqual(oracle(a,b)['label'],'restricted')
    def test_cap(self):
        with self.assertRaises(Skip): finite({'type':'integer','minimum':0,'maximum':1000})
    def test_dialect(self):
        with self.assertRaises(Skip): ibm_prepare({'$schema':'http://json-schema.org/draft-07/schema#','type':'object'},{'type':'object'})
    def test_ibm_common(self):
        a={'$schema':DRAFT20,'type':'object','properties':{'x':{'type':'integer'}},'additionalProperties':False}
        x,y,cohort=ibm_prepare(a,a);self.assertNotIn('$schema',x);self.assertEqual(x,y);self.assertEqual(cohort,'common-keyword-projection')
    def test_frozen_reject(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);here=root/'research/schema_drift';here.mkdir(parents=True);(here/'local').mkdir();(here/'collection-manifest.json').write_text('{"outputs":{}}')
            with self.assertRaises(ValueError):dataset(root)


if __name__=='__main__':
    if sys.argv[1:]==['--ibm-worker']: ibm_worker();sys.exit(0)
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--repo',type=Path,default=Path.cwd());p.add_argument('--check',action='store_true');p.add_argument('--self-test',action='store_true');p.add_argument('--skip-ibm',action='store_true');p.add_argument('--repetitions',type=int,default=3);p.add_argument('--timeout',type=int,default=15)
    a=p.parse_args()
    if not 1<=a.repetitions<=10 or not 1<=a.timeout<=120:p.error('invalid limits')
    if a.self_test: unittest.main(argv=[sys.argv[0]],verbosity=2)
    else: main(a)
