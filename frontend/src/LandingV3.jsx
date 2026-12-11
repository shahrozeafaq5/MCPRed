import React, { useEffect, useRef, useState } from 'react';
import './landing-v3.css';
import './hero-editorial.css';
import WorkflowScroll from './WorkflowScroll.jsx';

const mark = import.meta.env.BASE_URL + 'mcpred-mark.svg';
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
    <header className="mr4-nav mr9-nav">
      <a className="mr4-brand" href="#/" aria-label="MCPRed home"><Mark/><span>MCP<b>Red</b></span></a>
      <nav aria-label="Landing navigation"><a href="#/overview">Workflow</a><a href="#/workflow">Evidence</a></nav>
      <button type="button" ref={cta} disabled={entering} onClick={begin} className="mr4-enter">Enter workspace <span aria-hidden="true">↗</span></button>
    </header>
    <main>
      <section className="mr4-hero mr9-hero" aria-labelledby="mcp-hero-title">
        <div className="mr9-hero-art" aria-hidden="true"><Mark/></div>
        <div className="mr9-hero-bottom">
          <h1 id="mcp-hero-title">Assess before<br/>you <em>trust.</em></h1>
          <div className="mr9-hero-context">
            <p>Inspect MCP server interfaces before onboarding. Register artifacts, discover tools in a controlled fixture, and review recorded offline inputs.</p>
            <a className="mr4-explore" href="#/overview">Explore the workflow <span aria-hidden="true">↓</span></a>
          </div>
        </div>
      </section>
      <WorkflowScroll/>
      <section id="workflow" className="mr6-section mr6-evidence" aria-labelledby="mcp-evidence-title"><div><h2 id="mcp-evidence-title">Evidence you<br/>can <em>inspect.</em></h2><p className="mr6-intro">Keep the recorded interface and its inputs available for review. Results remain connected to the stored discovery profile and generation context.</p></div><dl className="mr6-records">{records.map(([title,desc])=><div key={title}><dt>{title}</dt><dd>{desc}</dd></div>)}</dl><p className="mr6-scope">Current scope: discovery runs against the bundled fixture. Generation is offline; the workspace reads stored observations. Uploaded artifacts are not executed, and sandboxed runtime assessment is not yet available.</p></section>
    </main>
    <footer className="mr4-footer"><a href="#/" className="mr4-brand" aria-label="MCPRed home"><Mark/><span>MCP<b>Red</b></span></a><span>Pre-registry assessment research · Local workspace</span><a href="#/">Back to top ↑</a></footer>
    {entering&&<dialog ref={dialog} className="mr4-transition" aria-labelledby="mr4-loading-title" onCancel={e=>{e.preventDefault();cancel();}}><div className="mr4-loader"><Mark/><div className="mr4-loading-brand">MCP<b>Red</b></div><p id="mr4-loading-title" role="status">Opening workspace…</p><div className="mr4-loading-line" aria-hidden="true"><i/></div></div></dialog>}
  </div>;
}
