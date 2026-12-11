import test from 'node:test';
import assert from 'node:assert/strict';
import {recordId,offsetValue,pageUrl,api,APIError} from '../src/api.js';
test('record ids must be safe positive decimal integers',()=>{assert.equal(recordId('12'),12);for(const x of ['0','-1','1.2','1e3','9007199254740992','../1'])assert.throws(()=>recordId(x));});
test('pagination has a bounded offset',()=>{assert.equal(offsetValue(10000),10000);assert.equal(offsetValue(10001),0);assert.equal(pageUrl('/generation/runs',16,16),'/generation/runs?limit=16&offset=16');});
test('JSON request forwarding and sanitized error handling',async()=>{const original=global.fetch;try{global.fetch=async(path,options)=>{assert.equal(path,'/api/projects');assert.equal(options.method,'POST');assert.equal(options.body,'{"name":"Lab"}');return new Response('{"id":1}',{status:201});};assert.deepEqual(await api('/projects',{method:'POST',body:{name:'Lab'}}),{id:1});global.fetch=async()=>new Response('{"detail":"Migration required"}',{status:503});await assert.rejects(api('/generation/runs'),e=>e instanceof APIError&&e.status===503&&e.message==='Migration required');}finally{global.fetch=original;}});
test('network and non-JSON errors are readable',async()=>{const original=global.fetch;try{global.fetch=async()=>{throw new Error('socket');};await assert.rejects(api('/health'),e=>e.status===0);global.fetch=async()=>new Response('not JSON',{status:404});await assert.rejects(api('/health'),e=>e.status===404);await assert.rejects(api('//example.com'));}finally{global.fetch=original;}});
import {paginationRoute} from '../src/api.js';
test('linked observations and tool pages keep independent offsets',()=>{
  assert.equal(paginationRoute('/app/discovery/1?offset=40','generationOffset',20),
    '/app/discovery/1?offset=40&generationOffset=20');
  assert.equal(paginationRoute('/app/discovery/1?generationOffset=20','offset',40),
    '/app/discovery/1?generationOffset=20&offset=40');
});
test('proxy failure reports backend availability',async()=>{
  const original=global.fetch;
  try {
    global.fetch=async()=>new Response('',{status:502});
    await assert.rejects(api('/health'),e=>e.status===502 && /proxy is unavailable/.test(e.message));
  } finally { global.fetch=original; }
});
