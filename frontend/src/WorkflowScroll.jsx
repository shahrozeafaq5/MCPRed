import React, { useEffect, useRef, useState } from 'react';
import { activeStage, diagrams, instanceCount, targets, tones } from './workflowGeometry.js';
import './workflow-scroll.css';

const steps = [
  {label:'Artifact', title:'Register the artifact', description:'Create a project, upload a server version and record its SHA-256 fingerprint and predecessor.', detail:'Artifact identity / version lineage', diagram:'Versioned artifact package'},
  {label:'Parameters', title:'Configure the assessment', description:'Set budgets and limits, then preserve the selected configuration with the artifact identity.', detail:'Configuration / assessment snapshot', diagram:'Assessment control banks'},
  {label:'Interface', title:'Discover the MCP interface', description:'Enumerate tools in the bundled fixture and inspect the declared input schemas and constraints.', detail:'MCP tools / JSON Schema', diagram:'MCP host and tool hierarchy'},
  {label:'Records', title:'Review generated examples', description:'Inspect stored, schema-validated offline arguments, resource bindings and generation reports.', detail:'Validated JSON / provenance', diagram:'Recorded example stack'},
];

// Orthographic SVG fallback, using the same geometry as the WebGL scene.
const VoxelFallback = React.memo(function VoxelFallback({stage}) {
  const project=([x,y,z])=>[200+(x-z)*29,150+(x+z)*12-y*31];
  const face=(p,vertices)=>vertices.map(([x,y,z])=>project([p.x+x*p.sx/2,p.y+y*p.sy/2,p.z+z*p.sz/2]).join(',')).join(' ');
  const points=[...diagrams[stage]].sort((a,b)=>(a.x+a.z+a.y*.7)-(b.x+b.z+b.y*.7));
  const shades=[['#4b424c','#302a32','#70616c'],['#81243a','#4e1426','#b1455d'],['#e8445d','#a4223d','#ff788c'],['#a58a96','#695461','#c8aeb9']];
  return <svg className="mrf-fallback" viewBox="0 0 400 300" aria-hidden="true" focusable="false">
    {points.map((p,i)=><g key={i} stroke="#e3b3bd" strokeOpacity=".21" strokeWidth=".6" strokeLinejoin="round">
      <polygon points={face(p,[[1,-1,-1],[1,-1,1],[1,1,1],[1,1,-1]])} fill={shades[p.tone][0]}/>
      <polygon points={face(p,[[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]])} fill={shades[p.tone][1]}/>
      <polygon points={face(p,[[-1,1,-1],[1,1,-1],[1,1,1],[-1,1,1]])} fill={shades[p.tone][2]}/>
    </g>)}
  </svg>;
});

function VoxelScene({stage, enabled}) {
  const host=useRef(null), controller=useRef(null), latest=useRef(stage);
  const [ready,setReady]=useState(false);
  latest.current=stage;
  useEffect(()=>{
    if(!enabled) return;
    const node=host.current;
    let alive=true, cleanup=()=>{};
    setReady(false);
    import('three').then(T=>{
      if(!alive) return;
      let renderer, mesh, geometry, material, resizeObserver, frame=0;
      let canvas, lost, visibility;
      let failed=false;
      cleanup=()=>{
        cancelAnimationFrame(frame); resizeObserver?.disconnect();
        if(canvas&&lost)canvas.removeEventListener('webglcontextlost',lost);
        if(visibility)document.removeEventListener('visibilitychange',visibility);
        controller.current=null;
        mesh?.dispose(); geometry?.dispose(); material?.dispose();
        renderer?.dispose();
        canvas?.remove();
        renderer?.forceContextLoss();
      };
      try {
        renderer=new T.WebGLRenderer({alpha:true,antialias:true,powerPreference:'low-power'});
        renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));
        renderer.setClearColor(0x000000,0);
        canvas=renderer.domElement; canvas.setAttribute('aria-hidden','true');
        node.appendChild(canvas);
        const scene=new T.Scene();
        const camera=new T.OrthographicCamera(-6,6,6,-6,.1,100);
        camera.position.set(10,7.3,13); camera.lookAt(0,0,0);
        scene.add(new T.HemisphereLight(0xfff1f4,0x302330,1.65));
        const key=new T.DirectionalLight(0xffedf0,2.25); key.position.set(-5,9,6); scene.add(key);
        const rim=new T.DirectionalLight(0xff3657,2.1); rim.position.set(6,3,-6); scene.add(rim);
        // A single bevelled unit geometry gives the assemblies clean machined edges.
        const profile=new T.Shape();
        profile.moveTo(-.45,-.45);profile.lineTo(.45,-.45);profile.lineTo(.45,.45);profile.lineTo(-.45,.45);profile.closePath();
        geometry=new T.ExtrudeGeometry(profile,{depth:.9,bevelEnabled:true,bevelThickness:.05,bevelSize:.05,bevelSegments:1,steps:1,curveSegments:1});
        geometry.center();
        material=new T.MeshStandardMaterial({roughness:.43,metalness:.20});
        mesh=new T.InstancedMesh(geometry,material,instanceCount);
        mesh.instanceMatrix.setUsage(T.DynamicDrawUsage); mesh.frustumCulled=false; scene.add(mesh);
        const dummy=new T.Object3D(), color=new T.Color();
        const palette=tones.map(t=>new T.Color(t));
        let current=targets(latest.current), from=current, dest=current, selected=latest.current, started=0;
        const render=()=>{
          for(let i=0;i<instanceCount;i++) {
            const p=current[i]; dummy.position.set(p.x,p.y,p.z); dummy.scale.set(p.sx,p.sy,p.sz); dummy.updateMatrix();
            mesh.setMatrixAt(i,dummy.matrix);
            color.copy(p.color||palette[p.tone]); mesh.setColorAt(i,color);
          }
          mesh.instanceMatrix.needsUpdate=true; mesh.instanceColor.needsUpdate=true;
          renderer.render(scene,camera);
        };
        const finish=()=>{current=dest; render();};
        const animate=now=>{
          frame=0;if(!alive||failed||document.hidden)return;
          const u=Math.min(1,(now-started)/680);const t=1-Math.pow(1-u,3);
          current=from.map((a,i)=>{const b=dest[i];return {
            x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t,z:a.z+(b.z-a.z)*t,
            size:a.size+(b.size-a.size)*t,sx:a.sx+(b.sx-a.sx)*t,sy:a.sy+(b.sy-a.sy)*t,sz:a.sz+(b.sz-a.sz)*t,tone:b.tone,
            color:(a.color||palette[a.tone]).clone().lerp(palette[b.tone],t),
          };});
          render(); if(u<1)frame=requestAnimationFrame(animate);else current=dest;
        };
        const resize=()=>{
          if(failed||!alive)return;
          const width=Math.max(1,node.clientWidth),height=Math.max(1,node.clientHeight),aspect=width/height;
          // Bound drawing-buffer dimensions, even on very wide monitors.
          renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5,1200/width,900/height));
          renderer.setSize(width,height,false);
          const half=Math.max(3.8,4.4/aspect);camera.left=-half*aspect;camera.right=half*aspect;camera.top=half;camera.bottom=-half;camera.updateProjectionMatrix();render();
        };
        controller.current={setStage(next){
          if(next===selected||failed)return; selected=next;
          cancelAnimationFrame(frame);frame=0;from=current;dest=targets(next);started=performance.now();
          if(document.hidden)current=dest;else frame=requestAnimationFrame(animate);
        }};
        visibility=()=>{if(document.hidden){cancelAnimationFrame(frame);frame=0;}else if(!failed){finish();}};
        document.addEventListener('visibilitychange',visibility);
        lost=event=>{event.preventDefault();failed=true;cancelAnimationFrame(frame);frame=0;setReady(false);};
        canvas.addEventListener('webglcontextlost',lost);
        resizeObserver=new ResizeObserver(resize);resizeObserver.observe(node);resize();
        setReady(true);
      } catch(error) { cleanup();cleanup=()=>{};if(alive)setReady(false); }
    }).catch(()=>{if(alive)setReady(false);});
    return()=>{alive=false;cleanup();};
  },[enabled]);
  useEffect(()=>{controller.current?.setStage(stage);},[stage]);
  return <div className="mrf-scene" aria-hidden="true">
    {(!ready||!enabled)&&<VoxelFallback stage={stage}/>}
    <div className="mrf-canvas" ref={host} style={{visibility:ready&&enabled?'visible':'hidden'}}/>
  </div>;
}

export default function WorkflowScroll(){
  const section=useRef(null), rows=useRef([]);
  const [stage,setStage]=useState(0),[visible,setVisible]=useState(false),[desktop,setDesktop]=useState(false);
  useEffect(()=>{
    const mq=matchMedia('(min-width: 901px) and (min-height: 600px) and (prefers-reduced-motion: no-preference) and (pointer: fine)');
    let frame=0, inView=false;
    const measure=()=>{frame=0;const centers=rows.current.filter(Boolean).map(row=>{const r=row.getBoundingClientRect();return r.top+r.height/2;});setStage(activeStage(centers,window.innerHeight*.50));};
    const queue=()=>{if(inView&&!frame)frame=requestAnimationFrame(measure);};
    const configure=()=>{setDesktop(mq.matches);queue();};
    const observer=new IntersectionObserver(([entry])=>{inView=entry.isIntersecting;setVisible(inView);if(inView)queue();});
    observer.observe(section.current);
    window.addEventListener('scroll',queue,{passive:true});window.addEventListener('resize',queue,{passive:true});mq.addEventListener('change',configure);configure();
    return()=>{observer.disconnect();cancelAnimationFrame(frame);window.removeEventListener('scroll',queue);window.removeEventListener('resize',queue);mq.removeEventListener('change',configure);};
  },[]);
  return <section id="overview" className="mr6-section mrf-workflow" ref={section} data-mrf-active={visible&&desktop} aria-labelledby="mcp-workflow-title">
    <div className="mrf-grid">
      <div className="mrf-copy">
        <h2 id="mcp-workflow-title">From artifact<br/>to evidence.</h2>
        <p className="mrf-lede">A traceable path from server registration to recorded input examples.</p>
        <ol className="mrf-steps">
          {steps.map((step,i)=><li key={step.label} ref={node=>{rows.current[i]=node;}} className={stage===i?'is-active':''} aria-current={stage===i?'step':undefined}>
            <div className="mrf-index">{String(i+1).padStart(2,'0')} <span>{step.label}</span></div>
            <div className="mrf-text"><h3>{step.title}</h3><p>{step.description}</p><small>{step.detail}</small></div>
            {!desktop&&<div className="mrf-mobile-diagram"><VoxelFallback stage={i}/></div>}
          </li>)}
        </ol>
      </div>
      <div className="mrf-visual">
        <figure className="mrf-sticky">
          <VoxelScene stage={stage} enabled={visible&&desktop}/>
          <figcaption><span className="mrf-caption-number">{String(stage+1).padStart(2,'0')} / 04</span><span className="mrf-caption-name">{steps[stage].diagram}</span><span className="mrf-caption-type">Concept diagram</span></figcaption>
        </figure>
      </div>
    </div>
  </section>;
}
