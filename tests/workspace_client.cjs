'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('workspace-context.js','utf8');
const location = {href:'https://studio.example/',origin:'https://studio.example'};
const ok = value => ({ok:true,json:async()=>value});
const tick = () => new Promise(resolve=>setImmediate(resolve));
function context(fetch, timers={setTimeout,clearTimeout}) {
  const window={fetch};
  vm.runInNewContext(source,{window,location,URL,Request,Headers,AbortController,DOMException,Promise,...timers});
  return window;
}
(async()=>{
  const calls=[]; let selected='one';
  const pinned=context(async(url,options)=>{calls.push([url,options]);return ok(url==='/api/workspaces/current'?{id:selected}:{ok:true});});
  await pinned.studioWorkspace.ready;
  await pinned.fetch('/api/projects',{method:'POST',headers:{'Content-Type':'application/json','X-Workspace-ID':'fake'}});
  assert.equal(calls.at(-1)[1].headers.get('X-Workspace-ID'),'one');
  selected='two'; await pinned.fetch('/api/projects');
  assert.equal(calls.at(-1)[1].headers.get('X-Workspace-ID'),'one','Existing page cannot silently retarget to changed workspace');
  await pinned.fetch('/api/workspaces/switch',{method:'POST'});
  assert.equal(calls.at(-1)[1].headers,undefined,'Explicit switch is not bound to stale scope');
  await pinned.fetch('https://other.example/api/projects');
  assert.equal(calls.at(-1)[1].headers,undefined,'Workspace IDs are never attached to external origins');
  let count=0;
  const retry=context(async url=>{if(url==='/api/workspaces/current'){count++;if(count===1)throw new Error('Temporary offline');return ok({id:'recovered'});}return ok({});});
  await tick(); await retry.fetch('/api/projects');
  assert.equal(count,2,'Refresh retries a failed bootstrap');
  const hanging=context(async url=>url==='/api/workspaces/current'?new Promise(()=>{}):ok({}),{setTimeout:()=>0,clearTimeout:()=>{}});
  const controller=new AbortController();const pending=hanging.fetch('/api/projects',{signal:controller.signal});controller.abort();
  await assert.rejects(pending,e=>e.name==='AbortError','A caller timeout also ends waiting for bootstrap');
  let timeout; const ownTimeout=context((url,opts)=>new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')))),{setTimeout:fn=>{timeout=fn;return 0;},clearTimeout:()=>{}});
  const bootstrap=ownTimeout.studioWorkspace.ready;timeout();await assert.rejects(bootstrap,e=>e.name==='AbortError');
  console.log('Workspace client checks passed: pinning, explicit selection, external origin, retry and both abort paths.');
})().catch(error=>{console.error(error);process.exitCode=1;});
