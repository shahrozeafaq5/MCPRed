import React, { useEffect, useRef, useState } from 'react';
import './landing-v3.css';

const mark = import.meta.env.BASE_URL + 'mcpred-mark.svg';
const steps = [
  ['Register an artifact', 'Create a project, register a version and upload its content. Record the SHA-256 fingerprint and previous version.'],
  ['Configure an assessment', 'Set the assessment budget and other parameters. Preserve the configuration and artifact identity in an assessment snapshot.'],
  ['Inspect the interface', 'Discover the bundled MCP fixture and inspect tool declarations, input schemas and parameter semantics.'],
  ['Review generated examples', 'Inspect stored, schema-validated offline examples, their resource bindings and generation reports.'],
];
const records = [
  ['Artifact identity', 'Version history and content fingerprints'],
  ['Interface inventory', 'Tool declarations, schemas and discovery coverage'],
  ['Generation history', 'Canonical JSON examples and recorded provenance'],
];
function Mark({className=''}) { return <img className={className} src={mark} alt="" aria-hidden="true" draggable={false}/>; }
function Flow(){
  return <div className="mr4-atmosphere" aria-hidden="true">
    <div className="mr5-light" style={{backgroundImage: `url("${import.meta.env.BASE_URL}mcpred-flow-v5.webp")`}}/>
    <div className="mr5-veil"/>
  </div>;
}
export default function LandingV3(){
  const [entering,setEntering]=useState(false);
  const dialog=useRef(null), cta=useRef(null), pending=useRef(false);
  function begin(){if(pending.current)return;pending.current=true;setEntering(true);}
  function cancel(){pending.current=false;setEntering(false);requestAnimationFrame(()=>cta.current?.focus());}
  useEffect(()=>{
    if(!entering)return;
    const modal=dialog.current;modal.showModal();
    const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timer=window.setTimeout(()=>{window.scrollTo(0,0);window.location.hash='/app/projects';},reduced?350:1100);
    const changed=()=>{if(!location.hash.startsWith('#/app'))cancel();};
    window.addEventListener('hashchange',changed);
    return()=>{clearTimeout(timer);window.removeEventListener('hashchange',changed);if(modal.open)modal.close();};
  },[entering]);
  return <div className="mr4-landing" data-entering={entering}>
    <Flow/>
    <a className="mr4-skip" href="#/overview">Skip to workflow</a>
    <header className="mr4-nav"><a className="mr4-brand" href="#/" aria-label="MCPRed home"><Mark/><span>MCP<b>Red</b></span></a><nav aria-label="Landing navigation"><a href="#/overview">Workflow</a><a href="#/workflow">Evidence</a></nav></header>
    <main>
      <section className="mr4-hero" aria-labelledby="mcp-hero-title"><div className="mr4-copy"><h1 id="mcp-hero-title">Assess before<br/>you <em>trust.</em></h1><p>Inspect MCP server interfaces before onboarding. MCPRed brings artifact registration, controlled discovery and offline input review into one traceable assessment workspace.</p><div className="mr6-actions"><button type="button" ref={cta} disabled={entering} onClick={begin} className="mr4-enter">Enter workspace <span aria-hidden="true">↗</span></button><a className="mr4-explore" href="#/overview">See how it works <span aria-hidden="true">↓</span></a></div></div><div className="mr4-emblem" aria-hidden="true"><Mark/></div></section>
      <section id="overview" className="mr6-section mr6-workflow" aria-labelledby="mcp-workflow-title"><div className="mr6-section-head"><h2 id="mcp-workflow-title">From artifact to<br/><em>recorded evidence.</em></h2><p>Follow the assessment workflow, with identity and provenance preserved as you move between steps.</p></div><ol className="mr6-steps">{steps.map(([title,desc],i)=><li key={title}><span className="mr6-step-number">0{i+1}</span><h3>{title}</h3><p>{desc}</p></li>)}</ol></section>
      <section id="workflow" className="mr6-section mr6-evidence" aria-labelledby="mcp-evidence-title"><div><h2 id="mcp-evidence-title">Evidence you<br/>can <em>inspect.</em></h2><p className="mr6-intro">Keep the recorded interface and its inputs available for review. Results remain connected to the stored discovery profile and generation context.</p></div><dl className="mr6-records">{records.map(([title,desc])=><div key={title}><dt>{title}</dt><dd>{desc}</dd></div>)}</dl><p className="mr6-scope">Current scope: discovery runs against the bundled fixture. Generation is offline; the workspace reads stored observations. Uploaded artifacts are not executed, and sandboxed runtime assessment is not yet available.</p></section>
    </main>
    <footer className="mr4-footer"><a href="#/" className="mr4-brand" aria-label="MCPRed home"><Mark/><span>MCP<b>Red</b></span></a><span>Pre-registry assessment research · Local workspace</span><a href="#/">Back to top ↑</a></footer>
    {entering&&<dialog ref={dialog} className="mr4-transition" aria-labelledby="mr4-loading-title" onCancel={e=>{e.preventDefault();cancel();}}><div className="mr4-loader"><Mark/><div className="mr4-loading-brand">MCP<b>Red</b></div><p id="mr4-loading-title" role="status">Opening workspace…</p><div className="mr4-loading-line" aria-hidden="true"><i/></div></div></dialog>}
  </div>;
}
