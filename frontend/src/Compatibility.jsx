import React, {useState, useEffect, useRef} from 'react';
import {api, recordId, offsetValue, pageUrl, fmtDate} from './api.js';
import './compatibility.css';

const home = '#/app/compatibility';
const meanings = {
  identical: 'The stored input schemas match exactly.',
  equivalent: 'Both schemas accept the same inputs.',
  expanded: 'All earlier inputs remain valid. The later schema accepts additional inputs.',
  restricted: 'The later schema rejects some earlier inputs and admits no new ones.',
  incomparable: 'Each schema accepts some inputs the other rejects.',
  unknown: 'The engine could not prove the relationship within its supported rules and limits.'
};
const resultName = value => value === 'identical' ? 'Equivalent' : value[0].toUpperCase() + value.slice(1);
const runKey = r => r.run_id + '/' + r.profile_id;
const toolName = r => [r.server_name, r.name, 'scope #' + r.scope_id, r.source.replaceAll('_', ' ')].join(' · ');
const versionName = r => '#' + r.run_id + ' · ' + r.version + ' · ' + fmtDate(r.observed_at) + ' · ' + r.status;
const order = (a,b) => {
  if (a.observed_at === b.observed_at) return a.run_id - b.run_id;
  return a.observed_at < b.observed_at ? -1 : 1;
};

export async function loadComparison(signal, id, params) {
  const get = path => api(path, {signal});
  if (id) return {report: await get('/compatibility/history/' + recordId(id))};
  const project = params.has('project') ? recordId(params.get('project')) : null;
  const artifact = params.has('artifact') ? recordId(params.get('artifact')) : null;
  const anchor = params.has('run') ? [recordId(params.get('run')),recordId(params.get('profile'))] : null;
  const [projects, artifacts, capabilities, history] = await Promise.all([
    get('/projects'), project ? get('/projects/' + project + '/artifacts') : [],
    get('/compatibility/capabilities'),
    get(pageUrl('/compatibility/history', offsetValue(params.get('offset')))).catch(error => ({error}))
  ]);
  if (artifact && !artifacts.some(a => a.id === artifact)) throw Error('Artifact unavailable in this project.');
  return {projects, artifacts, capabilities, history, anchor, project, artifact, params};
}

function Select({label, value, onChange, children, disabled}) {
  return <label>{label}<select disabled={disabled} value={value ?? ''} onChange={e=>onChange(e.target.value)}>
    {children}
  </select></label>;
}

function Controls({data}) {
  const {project,artifact,projects,artifacts,anchor,history} = data;
  const [tool,setTool] = useState(null);
  const [tools,setTools] = useState([]);
  const [versions,setVersions] = useState([]);
  const [old,setOld] = useState('');
  const [next,setNext] = useState('');
  const [busy,setBusy] = useState(false);
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState('');
  const alive = useRef(true);
  useEffect(()=>{
    alive.current=true;
    return ()=>{alive.current=false;};
  },[]);
  useEffect(()=>{
    const controller = new AbortController();
    const {signal} = controller;
    async function load() {
      setLoading(true);
      setError('');
      setVersions([]);
      const selected = anchor || (tool && [tool.run_id,tool.profile_id]);
      if (!selected && project && !artifact) {
        setTools([]);
        return;
      }
      const filter = selected ? '&run_id='+selected[0]+'&profile_id='+selected[1] :
        artifact ? '&artifact_id='+artifact : '';
      const records = [];
      let offset = 0;
      while (true) {
        const page = await api(pageUrl('/compatibility/tools',offset,100)+filter,{signal});
        records.push(...page.items);
        offset += page.items.length;
        if (offset >= page.total) break;
        if (!page.items.length || offset>10000) throw Error('Too many records. Open the tool from Discovery.');
      }
      if (signal.aborted) return;
      if (!selected) {
        const groups = new Map();
        for (const r of records) { const key = JSON.stringify([r.scope_id,r.server_name,r.name]); if (!groups.has(key)) groups.set(key,r); }
        setTools([...groups.values()]);
        return;
      }
      const sorted = records.sort(order);
      setVersions(sorted);
      const index = anchor ? sorted.findIndex(r=>runKey(r)===anchor.join('/')) : sorted.length-1;
      if (index<0) throw Error('Selected declaration unavailable.');
      setOld(runKey(sorted[Math.max(0,index-1)]));
      setNext(sorted.length>1 ? runKey(sorted[Math.max(index,1)]) : '');
    }
    load().catch(e=>{if (!signal.aborted) setError(e.message);})
      .finally(()=>{if (!signal.aborted) setLoading(false);});
    return ()=>controller.abort();
  },[anchor,project,artifact,tool]);
  const a = versions.find(r=>runKey(r)===old);
  const b = versions.find(r=>runKey(r)===next);
  const valid = a && b && order(a,b)<0;
  async function submit() {
    if (!valid || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await api('/compatibility/compare',{method:'POST', body:{
        old_run_id:a.run_id, old_profile_id:a.profile_id, new_run_id:b.run_id, new_profile_id:b.profile_id
      }});
      if (alive.current) location.hash=home+'/'+recordId(result.id);
    } catch(e) {
      if (alive.current) setError(e.message);
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  const versionOptions = versions.map(r=><option key={runKey(r)} value={runKey(r)}>{versionName(r)}</option>);
  return <section className="panel"><header><h2>{anchor && a ? toolName(a) : 'Stored declarations'}</h2>
    {anchor && <a className="ux-link" href={home}>Browse all tools</a>}</header>
    <div className="cmp-form">
      {!anchor && <>
        <Select label="Project" value={project} disabled={busy} onChange={v=>location.hash=v?home+'?project='+v:home}>
          <option value="">All stored tools, including fixtures</option>
          {projects.map(p=><option key={p.id} value={p.id}>{p.name} · #{p.id}</option>)}
        </Select>
        <Select label="Artifact" value={artifact} disabled={!project || busy} onChange={v=>location.hash=home+'?project='+project+(v?'&artifact='+v:'')}>
          <option value="">{project && !artifacts.length ? 'No registered artifacts' : 'Choose an artifact'}</option>
          {artifacts.map(r=><option key={r.id} value={r.id}>{r.source} · {r.version} · #{r.id}</option>)}
        </Select>
        <Select label="Server / tool" value={tool ? runKey(tool) : ''} disabled={busy || loading || !tools.length}
          onChange={v=>setTool(tools.find(r=>runKey(r)===v) || null)}>
          <option value="">Choose a stored tool</option>
          {tools.map(r=><option key={runKey(r)} value={runKey(r)}>{toolName(r)}</option>)}
        </Select>
      </>}
      {loading ? <p role="status">Loading declarations…</p> : versions.length ? <>
        <Select label="Earlier snapshot" value={old} disabled={busy} onChange={setOld}>{versionOptions}</Select>
        <Select label="Later snapshot" value={next} disabled={busy || versions.length<2} onChange={setNext}>
          <option value="">Choose a later snapshot</option>{versionOptions}
        </Select>
        {!valid && <p role="status">{versions.length===1 ? 'Only one snapshot is available. A second stored snapshot of the same tool is required.' : 'Select two distinct snapshots in chronological order.'}</p>}
        <button className="button primary" disabled={busy || !valid} onClick={submit}>
          {busy?'Comparing…':'Compare schemas'}
        </button>
      </> : !tools.length && !error && <p>{artifact?'No stored declarations for this artifact.':project?'Select an artifact to view its stored tools.':'No discovery snapshots yet.'}</p>}
      {error && <p role="alert" className="ux-error">{error}</p>}
    </div>
  </section>;
}

function differences(a,b) {
  const rows=[];
  function walk(x,y,path) {
    if (x===y) return;
    if (x && y && typeof x==='object' && typeof y==='object' && Array.isArray(x)===Array.isArray(y)) {
      for (const key of new Set([...Object.keys(x),...Object.keys(y)])) {
        walk(Object.hasOwn(x,key)?x[key]:undefined,Object.hasOwn(y,key)?y[key]:undefined,
          path+'/'+key.replaceAll('~','~0').replaceAll('/','~1'));
      }
    } else rows.push([path||'/',x,y]);
  }
  walk(a,b,'');
  return rows;
}

function History({page,params}) {
  const url = offset => {
    const query=new URLSearchParams(params);
    query.set('offset',String(offset));
    return home+'?'+query.toString();
  };
  const {offset,limit,total,items,error}=page;
  return <section className="panel">
    <header><h2>Comparison history</h2></header>
    {error ? <p role="alert" className="notice error">{error.message}</p> : <>
      <div className="table-scroll"><table>
        <thead><tr>{['Tool','Snapshots','Result','Compared','Engine'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{items.map(r=><tr key={r.id}>
          <td><a href={home+'/'+r.id}>{r.server_name} / {r.name} · #{r.id}</a></td>
          <td>#{r.old_run_id} → #{r.new_run_id}</td><td>{resultName(r.classification)}</td>
          <td>{fmtDate(r.created_at)}</td><td>{r.engine}</td>
        </tr>)}</tbody>
      </table></div>
      {!items.length && <p className="empty">No stored comparisons on this page.</p>}
      <div className="pagination"><span>{total} comparisons</span><div>
        {offset>0 && <a className="button outline" href={url(Math.max(0,offset-limit))}>Previous</a>}
        {offset+limit<total && offset+limit<=10000 && <a className="button outline" href={url(offset+limit)}>Next</a>}
      </div></div>
    </>}
  </section>;
}

function Verdict({value}) {
  return <b>{value==null ? 'Unknown' : value ? 'Yes' : 'No'}</b>;
}

function Report({r}) {
  const changes=differences(r.old_schema,r.new_schema);
  const value=v=>v===undefined?'Absent':JSON.stringify(v);
  const constraints=[...new Set([r.reason,...(r.unsupported_constraints||[])].filter(Boolean))];
  return <>
    <header className="page-head"><div><div className="kicker">{r.server_name} / {r.name}</div>
      <h1>{resultName(r.classification)}</h1><p>{meanings[r.classification]}</p></div>
      <a className="button outline" href={home}>Comparison history</a>
    </header>
    <section className="panel"><header><h2>Directional inclusion</h2></header>
      <dl className="kv">
        <dt>Earlier inputs accepted by later schema</dt><dd><Verdict value={r.old_subset_new}/></dd>
        <dt>Later inputs accepted by earlier schema</dt><dd><Verdict value={r.new_subset_old}/></dd>
        <dt>Engine</dt><dd>{r.engine} · {r.method} · {r.duration_ms} ms</dd>
        <dt>Revision</dt><dd><code>{r.revision}</code></dd>
        <dt>Compared</dt><dd>{fmtDate(r.created_at)}</dd>
      </dl>
      {constraints.length>0 && <div className="notice" role="status"><strong>Comparison limits</strong>
        {constraints.map(c=><p key={c}>{c}</p>)}</div>}
      {r.evidence && <details className="ux-json"><summary>Supporting evidence</summary>
        <pre>{JSON.stringify(r.evidence,null,2)}</pre></details>}
    </section>
    <section className="panel"><header><h2>Declaration changes</h2></header>
      {changes.length ? <>
        <p className="cmp-note">{['equivalent','identical'].includes(r.classification)
          ? 'The recorded edits preserve the set of accepted inputs.'
          : 'These differences show edits to the JSON declaration. The inclusion result above describes their combined effect.'}</p>
        <div className="table-scroll"><table className="cmp-diff">
          <thead><tr><th>JSON pointer</th><th>Earlier</th><th>Later</th></tr></thead>
          <tbody>{changes.map(([path,x,y])=><tr key={path}><td><code>{path}</code></td>
            <td><code>{value(x)}</code></td><td><code>{value(y)}</code></td></tr>)}</tbody>
        </table></div>
      </> : <p className="cmp-note">No differences in the displayed JSON values.</p>}
    </section>
    <div className="cmp-pair">{['old','new'].map((side,i)=>
      <section className="panel" key={side}><header><h2>{i?'Later':'Earlier'} · #{r[side+'_run_id']}</h2>
        <a className="ux-link" href={'#/app/discovery/'+r[side+'_run_id']}>Discovery</a></header>
        <p className="cmp-note">{r[side+'_version']} · {r[side+'_dialect']}<br/>
          <code>{r[side+'_hash']}</code></p>
        <pre>{JSON.stringify(r[side+'_schema'],null,2)}</pre>
      </section>)}</div>
  </>;
}

export default function Compatibility({data}) {
  const c=data.capabilities;
  return <div className="cmp">
    {data.report ? <Report r={data.report}/> : <>
      <header className="page-head"><div><div className="kicker">03 / {c.engine}</div>
        <h1>Schema compatibility</h1><p>Compare accepted inputs across two snapshots of the same tool and discovery scope.</p></div>
      </header>
      <Controls data={data}/>
      <History page={data.history} params={data.params}/>
      <details className="ux-section"><summary>Engine capabilities and limits</summary>
        <p>{c.engine} · {c.revision}</p><p>Dialects · {c.dialects.join(', ')}</p>
        <p>Methods · {c.methods.join(', ')}</p>
        {c.limitations.map(item=><p key={item}>{item}</p>)}
        <pre>{JSON.stringify(c.limits,null,2)}</pre>
      </details>
    </>}
  </div>;
}
