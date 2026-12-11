// Illustrative industrial assemblies, not live assessment results.
const block=(x,y,z,sx,sy,sz,tone=0)=>({x,y,z,sx,sy,sz,tone});
const shapes=[[],[],[],[]];
const add=(i,...args)=>shapes[i].push(block(...args));
// Artifact: layered sealed package, fingerprint seam and inset identity plate.
for(let i=0;i<3;i++){
  const y=(i-1)*1.02;
  add(0,0,y,0,4.7,.82,3.2,0);
  add(0,0,y+.44,0,4.85,.09,3.3,1);
  add(0,-1.55,y,1.64,.62,.23,.11,2);
  for(let j=0;j<3;j++)add(0,.72+j*.36,y,1.65,.18,.16,.12,j===2?2:3);
}
add(0,0,1.58,0,3.6,.24,2.25,1);
for(let i=0;i<6;i++)add(0,-1.08+i*.43,1.74,0,.24,.11,1.25,i===0||i===5?2:3);
// Parameters: three physical slider banks, marked ranges and movable handles.
for(let r=0;r<3;r++){
  const y=(1-r)*1.75;
  add(1,0,y,0,5.5,.64,1.4,0);
  add(1,0,y,.76,4.25,.12,.14,1);
  for(let x=-2;x<=2;x++)add(1,x*.84,y-.18,.78,.07,.12,.08,3);
  add(1,[-1.25,1.15,.25][r],y,.96,.53,.63,.34,2);
  add(1,-2.36,y,.76,.17,.22,.12,3);
}
// MCP interface: central host, branching bus, three separate tool nodes.
add(2,0,2.25,0,2.55,.91,1.55,0);
add(2,0,2.25,.83,1.88,.12,.11,2);
add(2,0,1.23,0,.18,1.12,.18,2);
add(2,0,.55,0,5.0,.16,.2,1);
for(const x of [-2.4,0,2.4]){
  add(2,x,.07,0,.18,.84,.18,2);
  add(2,x,-.89,0,1.83,1.0,1.55,0);
  add(2,x,-.57,.82,1.35,.11,.12,2);
  add(2,x,-1.01,.82,.86,.10,.12,3);
  add(2,x,-1.61,0,.13,.4,.13,1);
  add(2,x,-2.02,0,1.32,.39,1.02,1);
  add(2,x,-2.02,.56,.7,.10,.10,3);
}
// Evidence: staggered immutable record plates with encoded field strips.
for(let l=0;l<3;l++){
  const x=(l-1)*.28,y=(l-1)*1.08,z=(1-l)*.32;
  add(3,x,y,z,4.65,.30,3.1,0);
  add(3,x-1.78,y+.19,z, .31,.12,2.5,2);
  for(let j=0;j<4;j++)add(3,x+.03,y+.21,z-1.0+j*.65,[2.65,1.95,2.35,1.45][j],.10,.15,j===0?2:3);
  add(3,x+1.77,y+.20,z+1.03,.36,.10,.36,1);
}
export const diagrams=Object.freeze(shapes.map(shape=>Object.freeze(shape.map(Object.freeze))));
export const instanceCount=Math.max(...diagrams.map(s=>s.length));
export const tones=Object.freeze(['#48404a','#8c253e','#f34761','#ad8c98']);
export function targets(stage){
  const shape=diagrams[stage];if(!shape)throw new RangeError('Unknown workflow stage');
  return Array.from({length:instanceCount},(_,i)=>shape[i]?{...shape[i],size:1}:{...block(0,0,0,.001,.001,.001),size:.001});
}
export function activeStage(centers,focus){
  if(!centers.length)return 0;
  return centers.reduce((best,center,i)=>Math.abs(center-focus)<Math.abs(centers[best]-focus)?i:best,0);
}
