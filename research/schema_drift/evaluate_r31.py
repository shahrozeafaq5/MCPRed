"""Evaluate R3.1 against frozen R2 on HISTOR development records only."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics
import sys
import evaluate_schema_baseline as base

ROOT=Path(__file__).resolve().parents[2]

def key(label,row):
    return (row['schemaHash'],) if label=='D2' else (row['oldSchemaHash'],row['newSchemaHash'])

def evaluate_rows(label, rows, baseline, r1, r2, r31, repetitions):
    previous={key(label,r):r for r in baseline}
    if len(previous)!=len(baseline) or set(previous)!={key(label,r) for r in rows}: raise ValueError('baseline/development record mismatch: '+label)
    out=[]; dialects=Counter(); transitions=Counter()
    for row in rows:
        k=key(label,row); prior=previous[k]; a0=row['inputSchema'] if label=='D2' else row['oldInputSchema'];b0=a0 if label=='D2' else row['newInputSchema']
        ds=[r31.dialect(a0),r31.dialect(b0)];dialects[' | '.join(ds) if label=='D3' else ds[0]]+=1
        r={'hashes':list(k),'dialects':ds,'engines':{}}
        try:
            a,b=base.native(a0),base.native(b0);base.preflight(a,b,r1)
            for n,fn in [('r2',r2.compare_schemas),('r31',r31.compare_schemas)]:r['engines'][n]=base.run_engine(fn,a,b,repetitions)
        except (base.Skip,r1.Unsupported,RecursionError,ValueError,OverflowError) as e:
            for n in ('r2','r31'):r['engines'][n]=base.result(reason=str(e),status='preflight_skip')
        old,new=r['engines']['r2'],r['engines']['r31']
        # Compare directions too, not merely printed labels. Archived timings are not reused for fresh R2.
        fields=('label','old_subset_new','new_subset_old','status')
        if any(old[f]!=prior['engines']['r2'][f] for f in fields):raise ValueError('R2 baseline outcome mismatch: '+str(k))
        transitions[old['label']+' | '+new['label']]+=1
        if label=='D3':r['truth']=prior['truth'];r['archived_ibm']=prior['engines']['ibm']
        out.append(r)
    joint=[r for r in out if all(r['engines'][n]['status']=='decided' for n in ('r2','r31'))]
    gain=[r for r in out if r['engines']['r2']['status']!='decided' and r['engines']['r31']['status']=='decided']
    lost=[r for r in out if r['engines']['r2']['status']=='decided' and r['engines']['r31']['status']!='decided']
    changes=[r for r in joint if r['engines']['r2']['label']!=r['engines']['r31']['label']]
    stats=base.summarize(out,['r2','r31']);summary={'engines':stats,'dialect_counts':dict(dialects),'transitions':dict(transitions),'new_decisions':len(gain),'lost_decisions':len(lost),'changed_joint_decisions':len(changes),'new_decisions_by_dialect':dict(Counter(' | '.join(r['dialects']) for r in gain)),'coverage_gain_pp':stats['r31']['decision_coverage_pct']-stats['r2']['decision_coverage_pct'],'joint_count':len(joint),'joint_median_ms':{n:statistics.median(r['engines'][n]['median_ms'] for r in joint) if joint else None for n in ('r2','r31')}}
    if label=='D3':
        labelled=[r for r in out if r['truth']['label']!='unlabelled'];summary['labelled_count']=len(labelled);summary['labelled_scores']={}
        for n in ('r2','r31'):
            d=[r for r in labelled if r['engines'][n]['status']=='decided'];c=sum(r['engines'][n]['label']==r['truth']['label'] for r in d);summary['labelled_scores'][n]={'decided':len(d),'correct':c,'wrong':len(d)-c}
        shared=[r for r in out if r['engines']['r31']['status']=='decided' and r['archived_ibm']['status']=='decided']
        summary['archived_ibm_agreement']={'joint_decisions':len(shared),'agreement':sum(r['engines']['r31']['label']==r['archived_ibm']['label'] for r in shared),'note':'Archived IBM results; agreement only, not accuracy or a fresh timing comparison.'}
    return out,summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--repetitions',type=int,default=3);args=p.parse_args()
    if not 1<=args.repetitions<=10:p.error('repetitions must be 1..10')
    dev,audit=base.dataset(ROOT);sys.path.insert(0,str(ROOT/'backend'))
    from discovery import schema_drift as r1,schema_drift_r2 as r2,schema_drift_r31 as r31
    actual={n:base.blob(Path(m.__file__)) for n,m in [('r1',r1),('r2',r2),('r31',r31)]}
    if {n:actual[n] for n in base.BLOBS}!=base.BLOBS:raise ValueError('frozen engine source changed')
    local=ROOT/'research/schema_drift/local';bp=local/'baseline-results.json';baseline=json.loads(bp.read_bytes());old=baseline['summary']
    if old['source_blob_sha']!=base.BLOBS or old['dataset_audit']!=audit:raise ValueError('baseline metadata mismatch')
    summary={'method':'R3.1 development-only; fresh R2 timings; frozen baseline labels and archived IBM results; no server execution','dataset_audit':audit,'source_blob_sha':actual,'baseline_results_sha256':base.sha(bp),'repetitions':args.repetitions}
    result={}
    for label in ('D2','D3'):
        result[label],summary[label]=evaluate_rows(label,dev[label],baseline[label],r1,r2,r31,args.repetitions)
        print(label,'complete:',len(result[label]),flush=True)
    for name,obj in [('r31-summary.json',summary),('r31-results.json',{'summary':summary,**result})]:
        path=local/name;tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2)+'\n',encoding='utf8');tmp.replace(path)
    print(json.dumps(summary,indent=2))
    if any(summary[k]['lost_decisions'] or summary[k]['changed_joint_decisions'] for k in ('D2','D3')) or summary['D3']['labelled_scores']['r31']['wrong']:
        raise SystemExit('Regression detected; inspect reports before committing.')
if __name__=='__main__':main()
