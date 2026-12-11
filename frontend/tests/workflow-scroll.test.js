import test from 'node:test';
import assert from 'node:assert/strict';
import { diagrams, instanceCount, targets, activeStage } from '../src/workflowGeometry.js';

test('all four diagram shapes fit the single bounded instance pool',()=>{
  assert.equal(diagrams.length,4);assert.ok(instanceCount<=64);
  for(let i=0;i<4;i++){
    const result=targets(i);assert.equal(result.length,instanceCount);
    assert.equal(result.filter(p=>p.size>.01).length,diagrams[i].length);
    assert.ok(result.every(p=>[p.x,p.y,p.z,p.size].every(Number.isFinite)));
    const keys=diagrams[i].map(p=>[p.x,p.y,p.z].join(','));assert.equal(new Set(keys).size,keys.length);
  }
});
test('shapes are distinct and target snapshots do not mutate original geometry',()=>{
  assert.equal(new Set(diagrams.map(s=>JSON.stringify(s))).size,4);
  const a=targets(0);a[0].x=999;assert.notEqual(targets(0)[0].x,999);
  assert.throws(()=>targets(4),RangeError);
});
test('scroll focus selects stages forward and backward, including boundary cases',()=>{
  assert.equal(activeStage([100,300,500,700],450),2);
  assert.equal(activeStage([-600,-400,-200,10],400),3);
  assert.equal(activeStage([600,800,1000,1200],400),0);
  assert.equal(activeStage([100,300,500,700],160),0);
  assert.equal(activeStage([],300),0);
  assert.equal(activeStage([100,300],200),0);
});

test('industrial blocks have bounded positive dimensions, distinct centers and valid colors',()=>{
  for(let i=0;i<4;i++){
    assert.ok(diagrams[i].some(p=>p.sx!==p.sy));
    for(const p of targets(i)){
      assert.ok([p.sx,p.sy,p.sz].every(v=>Number.isFinite(v)&&v>0&&v<=6));
      assert.ok(Number.isInteger(p.tone)&&p.tone>=0&&p.tone<=3);
    }
  }
});
