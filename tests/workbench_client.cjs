'use strict';
// Actual Studio authoring scripts with a controlled DOM/network, not a browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const V = require('../video-duration.js'), B = require('../workbench-model.js');
const clone = value => JSON.parse(JSON.stringify(value));
const tick = () => new Promise(resolve => setImmediate(resolve));
const source = fs.readFileSync('tests/video_duration_client.cjs','utf8').split('\n(async()=>{')[0];
const helpers = {require,console,process,setImmediate,setTimeout,clearTimeout,AbortController,URL};
vm.runInNewContext(source+'\nglobalThis.fixtureHelpers={Element,dom};',helpers);
const {Element,dom} = helpers.fixtureHelpers;
Object.defineProperty(Element.prototype,'classList',{get(){
  const host=this;const list=()=>new Set((host.className||'').split(/\s+/).filter(Boolean));
  return {toggle(name,force){const values=list(),on=force??!values.has(name);on?values.add(name):values.delete(name);host.className=[...values].join(' ');return on;},add(name){this.toggle(name,true);},remove(name){this.toggle(name,false);},contains(name){return list().has(name);}};
}});
const originalMatch=Element.prototype.matches;
Element.prototype.matches=function(selector){return selector.startsWith('.')?(this.className||'').split(/\s+/).includes(selector.slice(1)):originalMatch.call(this,selector);};
Element.prototype.after=function(element){const siblings=this.parentElement.children;const index=siblings.indexOf(this);element.parentElement=this.parentElement;siblings.splice(index+1,0,element);};
Element.prototype.getBoundingClientRect=()=>({left:60,width:600});
Element.prototype.click=function(){return this.onclick?.({target:this,preventDefault(){}});};
Element.prototype.play=function(){this.paused=false;return Promise.resolve();};
Element.prototype.pause=function(){this.paused=true;};
const asset={id:'a'.repeat(32),name:'Ocean <clip>.mp4',kind:'video',duration:3,width:1920,height:1080,sha256:'c'.repeat(64),bytes:123,mime_type:'video/mp4'};
const draftDoc=()=>({settings:{title:'A complete story',script:'An ocean story.\nKeep every word.',target_seconds:20,pacing_mode:'exact',style:'cinematic',transition:'fade',language:'en',reference_style:'',voice_provider:'offline',voice_gender:'female',speed:0,alignment:'native',caption_mode:'plain',voice_volume:1,music_volume:1,music:true,sfx:true},scenes:[{narration:'An ocean story.',duration:0,transition:'fade',visual:'orbit'},{narration:'Keep every word.',duration:0,transition:'fade',visual:'orbit'}]});
function fit(body,board){const sceneSeconds=body.target_seconds/board.length;return {basis:'heuristic',pacing_mode:body.pacing_mode,target_seconds:body.target_seconds,status:'within_estimate',estimated_speech_seconds:board.length,estimated_required_seconds:board.length,estimated_output_seconds:body.target_seconds,estimated_added_hold_seconds:body.target_seconds-board.length,suggested_target_seconds:null,scenes:board.map((scene,index)=>({scene:index+1,estimated_speech_seconds:1,minimum_seconds:scene.duration||0,estimated_required_seconds:1,estimated_output_seconds:sceneSeconds,estimated_added_hold_seconds:sceneSeconds-1}))};}
function fixture({viewer=false}={}){
  const document=dom('workbench.html'),calls=[],navigations=[],timers=new Map(),intervals=[],saved=new Map(),jobs=[];
  document.getElementById=id=>document.ids.get(id)||null;
  let sequence=0,failSave=false,holdSave=null,holdPrepare=null;
  const $=id=>document.getElementById(id);
  const window={StudioVideo:V,StudioWorkbench:B,studioWorkspace:{ready:Promise.resolve({id:'d'.repeat(32),name:'Private test workspace',role:viewer?'viewer':'editor',permissions:viewer?['read']:['read','content.write']})},addEventListener(){},matchMedia:()=>({matches:false})};
  const response=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>clone(data)});
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body:clone(body??null)});
    if(path==='/api/video/capabilities')return response({...V.DEFAULTS,pacing_modes:['exact','natural'],default_pacing_mode:'natural'});
    if(path==='/api/styles')return response([]);
    if(path==='/api/billing')return response({available:100});
    if(path==='/api/studio/media')return response([asset]);
    if(path==='/api/studio/drafts'&&!body)return response([...saved.values()].map(({id,title,revision})=>({id,title,revision})));
    if(path.startsWith('/api/studio/drafts/'))return response(saved.get(path.split('/').at(-1))||{error:'Missing'},saved.has(path.split('/').at(-1))?200:404);
    if(path==='/api/studio/drafts'&&body){
      if(failSave){failSave=false;return response({error:'Draft revision changed. Save a copy.'},409);}
      const id=body.id||(++sequence).toString(16).padStart(32,'0'),existing=saved.get(id);
      if(existing&&existing.revision!==body.expected_revision)return response({error:'Draft revision changed.'},409);
      const value={id,title:body.document.settings.title,revision:(existing?.revision||0)+1,document:clone(body.document)};saved.set(id,value);
      if(holdSave){const hold=holdSave;holdSave=null;await hold(value);}
      return response(value,body.id?200:201);
    }
    if(path==='/api/script/prepare'){
      const board=body.storyboard||[{narration:body.script,duration:0,transition:'fade',visual:'orbit'}],result={target_seconds:body.target_seconds,pacing_mode:body.pacing_mode,scenes:board,estimated_speech_seconds:board.length,fit_report:fit(body,board),warnings:[]};
      if(holdPrepare){const hold=holdPrepare;holdPrepare=null;return response(await hold(result));}return response(result);
    }
    if(path==='/api/projects/quote')return response({credits:body.storyboard.length,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode});
    if(path==='/api/projects'&&!body)return response(jobs);
    if(path==='/api/projects'&&body){const project={...body,id:'e'.repeat(32),scenes:body.storyboard.map(scene=>scene.narration),status:'queued'};jobs.push(project);return response(project,201);}
    throw new Error('Unexpected workbench request '+path);
  };
  const context={window,document,location:{href:'http://studio.local/studio',assign:url=>navigations.push(url)},fetch,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,crypto:webcrypto,AbortController,console,encodeURIComponent,
    setTimeout(fn,delay){const key=++sequence;timers.set(key,{fn,delay});return key;},clearTimeout(key){timers.delete(key);},setInterval(fn){intervals.push(fn);return intervals.length;}};
  for(const script of ['creator.js','workbench.js'])vm.runInNewContext(fs.readFileSync(script,'utf8'),context,{filename:script});
  return {window,document,$,calls,saved,jobs,timers,
    async settle(){for(let i=0;i<15;i++)await tick();},
    async change(id,value,type='input'){const element=$(id);element.value=value;const event={target:element,preventDefault(){}};if(element['on'+type])await element['on'+type](event);for(const listener of element.listeners[type]||[])await listener(event);await this.settle();},
    async timer(delay){const next=[...timers].find(([,item])=>item.delay===delay);if(next){timers.delete(next[0]);await next[1].fn();await this.settle();return true;}return false;},
    conflict(){failSave=true;},holdSave(fn){holdSave=fn;},holdPrepare(fn){holdPrepare=fn;}};
}
// Pure time plans never masquerade as a rendered preview.
const doc=draftDoc();
let plan=B.timeline({scenes:doc.scenes,document:doc,projects:[],prepared:false,matches:false});
assert.equal(plan.basis,'untimed');assert.equal(plan.total,null);assert.equal(plan.seekable,false);
plan=B.timeline({scenes:doc.scenes,document:doc,projects:[],prepared:true,fit:fit(doc.settings,doc.scenes),matches:false});
assert.equal(plan.basis,'estimated');assert.equal(plan.total,20);assert.equal(plan.seekable,false);
assert.equal(B.media({...asset,id:'../private'}),null);assert.equal(B.task({id:asset.id,status:'ready',progress:99}).progress,null);
assert.throws(()=>V.mediaFields({media_asset_id:asset.id,media_start:NaN}));
assert.equal(V.mediaFields({media_asset_id:asset.id}).media_fit,'cover');
assert.equal(V.scenes([{...doc.scenes[0],media_asset_id:asset.id}],20)[0].media_asset_id,asset.id);
console.log('PASS Pure timing modes, bounded media IDs and actual task state');
(async()=>{
  const ui=fixture();await ui.settle();const C=ui.window.StudioCreator,U=ui.window.StudioWorkbenchUI;
  assert.equal(ui.$('wb-import').disabled,false);assert.match(ui.$('wb-library-list').textContent,/Ocean <clip>/);
  C.restore(draftDoc());await ui.settle();
  await C.action('prepare');await ui.settle();assert.equal(ui.$('render').disabled,false);assert.match(ui.$('wb-timing-label').textContent,/Estimated/);
  C.useMedia(0,asset);await ui.settle();assert.equal(ui.$('render').disabled,true);
  C.reorder(0,1);await ui.settle();let current=C.document();assert.equal(current.scenes[1].media_asset_id,asset.id);assert.equal(current.scenes[1].narration,'An ocean story.');assert.equal(current.settings.script,'Keep every word.\nAn ocean story.');
  await C.action('prepare');await ui.settle();assert.equal(ui.$('render').disabled,false);
  const submitted=ui.calls.filter(call=>call.path==='/api/projects/quote').at(-1).body;assert.equal(submitted.storyboard[1].media_asset_id,asset.id);
  console.log('PASS Actual controller prepares, binds media and reorders narration + footage together');
  await U.saveDraft();await ui.settle();assert.equal(U.draft.revision,1);assert.match(ui.$('wb-save-state').textContent,/Saved/);
  await ui.change('t','Second title');assert.equal(await ui.timer(1800),true);assert.equal(U.draft.revision,2);assert.equal(ui.saved.get(U.draft.id).document.settings.title,'Second title');
  let finish;ui.holdSave(()=>new Promise(resolve=>{finish=resolve;}));await ui.change('t','Third title');const save=U.saveDraft();await ui.settle();await ui.change('t','Newer title during save');finish();await save;await ui.settle();assert.equal(C.document().settings.title,'Newer title during save');assert.match(ui.$('wb-save-state').textContent,/Unsaved/);await ui.timer(1800);assert.equal(ui.saved.get(U.draft.id).document.settings.title,'Newer title during save');
  console.log('PASS Revision saves/autosave keep edits made during an in-flight save');
  ui.conflict();await ui.change('t','Keep my local version');await assert.rejects(()=>U.saveDraft(),/revision changed/);await ui.settle();assert.equal(ui.$('wb-save-copy').hidden,false);assert.equal(ui.$('wb-save-draft').disabled,true);const writes=ui.calls.filter(call=>call.path==='/api/studio/drafts'&&call.body).length;await ui.timer(1800);assert.equal(ui.calls.filter(call=>call.path==='/api/studio/drafts'&&call.body).length,writes);const oldId=U.draft.id;await U.saveDraft(true);assert.notEqual(U.draft.id,oldId);assert.equal(U.draft.document.settings.title,'Keep my local version');
  console.log('PASS Conflicts stop autosave and preserve the current document in a separate copy');
  await ui.change('t','Undo me');await ui.timer(350);await ui.$('wb-undo').onclick();await ui.settle();assert.equal(C.document().settings.title,'Keep my local version');await ui.$('wb-redo').onclick();await ui.settle();assert.equal(C.document().settings.title,'Undo me');
  console.log('PASS Workbench undo/redo restores authored settings without submitting a render');
  const spec=V.projectBody(C.document().settings,C.document().scenes),ready={...spec,id:'f'.repeat(32),scenes:spec.storyboard.map(row=>row.narration),status:'ready',actual_durations:[10,10],actual_frames:600,duration:20};
  ui.jobs.push(ready);await C.refresh();C.viewProject(ready.id);await ui.settle();ui.$('v').duration=20;ui.$('v').currentTime=0;U.selectScene(1);assert.equal(ui.$('v').currentTime,10);assert.match(ui.$('wb-timing-label').textContent,/Measured/);
  await ui.change('scene-1-headline','A new headline');ui.$('v').currentTime=0;U.selectScene(1);assert.equal(ui.$('v').currentTime,0);assert.equal(ui.$('wb-playhead').hidden,true);assert.doesNotMatch(ui.$('wb-timing-label').textContent,/Measured/);
  console.log('PASS Measured seeks detach immediately when the authored scene differs from the selected render');
  const copied=fixture();await copied.settle();const CC=copied.window.StudioCreator,CU=copied.window.StudioWorkbenchUI;
  CC.restore(draftDoc());await CU.saveDraft();const originalId=CU.draft.id;
  const copiedSpec=V.projectBody(CC.document().settings,CC.document().scenes),copySource={...copiedSpec,id:'8'.repeat(32),scenes:copiedSpec.storyboard.map(row=>row.narration),status:'ready',actual_durations:[10,10],actual_frames:600,duration:20};
  copied.jobs.push(copySource);await CC.refresh();CC.viewProject(copySource.id);assert.equal(CU.draft.id,originalId,'Preview must not detach the draft');
  await copied.change('t','Unsaved original edits');await CC.viewProject(copySource.id,true);await copied.settle();
  assert.equal(copied.saved.get(originalId).document.settings.title,'Unsaved original edits');assert.equal(CU.draft,null);assert.equal(CC.document().settings.title,copySource.title);assert.equal(await copied.timer(1800),false);
  await CU.saveDraft();const identicalId=CU.draft.id;await CC.viewProject(copySource.id,true);assert.equal(CU.draft,null);assert.equal(copied.saved.get(identicalId).revision,1);
  console.log('PASS Edit copy preserves the previous draft and detaches even for identical settings and the same active render');
  await CU.saveDraft();const conflictId=CU.draft.id;await copied.change('t','Keep conflicting edits');copied.conflict();await assert.rejects(()=>CC.viewProject(copySource.id,true),/revision changed/);assert.equal(CU.draft.id,conflictId);assert.equal(CC.document().settings.title,'Keep conflicting edits');
  console.log('PASS A preservation-save conflict aborts Edit copy without replacing the current document');
  for(const operation of ['new','open','copy']){
    const race=fixture();await race.settle();const RC=race.window.StudioCreator,RU=race.window.StudioWorkbenchUI;RC.restore(draftDoc());await RU.saveDraft();const keptId=RU.draft.id;
    race.jobs.push(copySource);await RC.refresh();RC.viewProject(copySource.id);
    const destinationId='9'.repeat(32);race.saved.set(destinationId,{id:destinationId,title:'Another draft',revision:1,document:draftDoc()});
    await race.change('t','Captured before replacement');let release;race.holdSave(()=>new Promise(resolve=>{release=resolve;}));
    const pending=(operation==='new'?RU.newDraft():operation==='open'?RU.loadDraft(destinationId):RC.viewProject(copySource.id,true)).catch(()=>{});
    await race.settle();assert.equal(typeof release,'function');await race.change('t','Latest edit must remain');release();await pending;await race.settle();
    assert.equal(RC.document().settings.title,'Latest edit must remain',operation+' discarded an in-flight edit');assert.equal(RU.draft.id,keptId);assert.equal(race.saved.get(keptId).document.settings.title,'Captured before replacement');
    await race.timer(1800);assert.equal(race.saved.get(keptId).document.settings.title,'Latest edit must remain',operation+' stopped normal autosave');
  }
  console.log('PASS New/Open/Copy retain edits made during the preservation save and resume autosave');
  const viewer=fixture({viewer:true});await viewer.settle();assert.equal(viewer.$('wb-import').disabled,true);assert.equal(viewer.$('wb-save-draft').disabled,true);assert.equal(viewer.$('render').disabled,true);assert.throws(()=>viewer.window.StudioCreator.useMedia(0,asset));await assert.rejects(()=>viewer.window.StudioWorkbenchUI.saveDraft());assert.equal(viewer.calls.filter(call=>call.body&&['/api/projects','/api/studio/drafts'].includes(call.path)).length,0);
  console.log('PASS Viewer can browse actual assets but cannot author, save or queue');
  console.log('10 workbench contract groups passed. Controlled DOM/network only.');
})().catch(error=>{console.error(error);process.exitCode=1;});
