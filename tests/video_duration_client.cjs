'use strict';
// Actual production browser scripts + minimal DOM double. This checks request and
// state contracts; it does not claim browser rendering or real voice synthesis.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const V = require('../video-duration.js');
const {batchInput} = require('../production.js');
const tick = () => new Promise(resolve => setImmediate(resolve));
const response = (data,status=200) => ({ok:status>=200&&status<300,status,json:async()=>data});
const clone = value => JSON.parse(JSON.stringify(value));
let groups=0;
function passed(name){groups++;console.log('PASS '+name);}

class Element {
  constructor(tag,document){Object.assign(this,{tagName:tag.toUpperCase(),document,children:[],listeners:{},dataset:{},attributes:{},style:{},_text:'',_value:'',checked:false,disabled:false,hidden:false,parentElement:null,files:[]});}
  set id(value){this._id=String(value);this.document.ids.set(this._id,this);}
  get id(){return this._id||'';}
  set value(value){this._value=String(value??'');}
  get value(){return this._value;}
  set textContent(value){this.children=[];this._text=String(value??'');}
  get textContent(){return this._text+this.children.map(child=>child.textContent).join('');}
  set innerHTML(_){throw new Error('Dynamic innerHTML is not allowed in these UI contracts');}
  set src(value){this.attributes.src=String(value);}
  get src(){return this.attributes.src||'';}
  append(...children){for(const child of children){child.parentElement=this;this.children.push(child);if(this.tagName==='SELECT'&&this.options.length===1)this.value=child.value;}}
  replaceChildren(...children){this.children=[];this._text='';this.append(...children);}
  get options(){return this.children.filter(child=>child.tagName==='OPTION');}
  setAttribute(key,value){this.attributes[key]=String(value);if(key==='id')this.id=value;if(key.startsWith('data-'))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,x)=>x.toUpperCase())]=String(value);}
  getAttribute(key){return this.attributes[key]??null;}
  hasAttribute(key){return Object.hasOwn(this.attributes,key);}
  removeAttribute(key){delete this.attributes[key];}
  addEventListener(type,fn){(this.listeners[type]||=[]).push(fn);}
  matches(selector){return selector.startsWith('[')?this.hasAttribute(selector.slice(1,-1)):this.tagName.toLowerCase()===selector;}
  querySelectorAll(selector){const result=[];for(const child of this.children){if(child.matches(selector))result.push(child);result.push(...child.querySelectorAll(selector));}return result;}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  reset(){for(const child of this.querySelectorAll('input').concat(this.querySelectorAll('textarea'),this.querySelectorAll('select'))){child.value=child.defaultValue??'';child.checked=child.defaultChecked??false;}}
  pause(){}
  load(){}
  scrollIntoView(){}
  focus(){}
}
function dom(filename){
  const document={ids:new Map(),hidden:false,createElement(tag){return new Element(tag,this);},getElementById(id){const result=this.ids.get(id);if(!result)throw new Error('Missing DOM element '+id);return result;},addEventListener(){}};
  const root=new Element('document',document),stack=[root],voids=new Set(['meta','link','input','br','hr','img']);
  for(const match of fs.readFileSync(filename,'utf8').matchAll(/<(\/?)([A-Za-z][\w-]*)([^>]*)>|([^<]+)/g)){
    if(match[4]!==undefined){const current=stack.at(-1);current._text+=match[4];if(current.tagName==='TEXTAREA')current.value+=match[4];continue;}
    const closing=match[1],tag=match[2].toLowerCase();
    if(closing){while(stack.length>1){const item=stack.pop();if(item.tagName.toLowerCase()===tag)break;}continue;}
    const element=document.createElement(tag),attrs={};
    for(const attr of match[3].matchAll(/([\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g))attrs[attr[1]]=attr[2]??attr[3]??attr[4]??'';
    for(const [key,value] of Object.entries(attrs))element.setAttribute(key,value);
    if('value'in attrs)element.value=attrs.value;
    for(const key of ['disabled','hidden','checked'])if(key in attrs)element[key]=true;
    if(attrs.type)element.type=attrs.type;
    stack.at(-1).append(element);
    if(tag==='option'&&'selected'in attrs)element.parentElement.value=element.value;
    if(tag==='body')document.body=element;
    if(!voids.has(tag))stack.push(element);
  }
  document.root=root;document.querySelectorAll=selector=>root.querySelectorAll(selector);
  for(const element of document.ids.values()){element.defaultValue=element.value;element.defaultChecked=element.checked;}
  return document;
}
function environment(script,html,fetch,permissions=['read','content.write']){
  const document=dom(html),navigations=[];
  const window={StudioVideo:V,studioWorkspace:{ready:Promise.resolve({id:'d'.repeat(32),name:'Fixture workspace',role:permissions.includes('content.write')?'editor':'viewer',permissions})}};
  const context={window,document,location:{assign:url=>navigations.push(url)},fetch,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,crypto:webcrypto,AbortController,setTimeout,clearTimeout,setInterval:()=>0,console};
  vm.runInNewContext(fs.readFileSync(script,'utf8'),context,{filename:script});
  return {context,document,window,navigations,$:id=>document.getElementById(id),async settle(){for(let i=0;i<12;i++)await tick();},async emit(id,type){const target=document.getElementById(id),event={target,preventDefault(){}};for(let current=target;current;current=current.parentElement){if(typeof current['on'+type]==='function')await current['on'+type](event);for(const listener of current.listeners[type]||[])await listener(event);}},async change(id,value,type='input'){const item=document.getElementById(id);if(typeof value==='boolean')item.checked=value;else item.value=value;await this.emit(id,type);}};
}
function preparation(body){
  const board=body.storyboard?clone(body.storyboard):[];
  if(!board.length){let line='';for(const word of body.script.trim().split(/\s+/u)){if(V.characters(line+' '+word)>220){board.push({narration:line,duration:0,transition:body.transition||'fade',visual:'orbit'});line='';}line+=(line?' ':'')+word;}if(line)board.push({narration:line,duration:0,transition:body.transition||'fade',visual:'orbit'});}
  return {target_seconds:body.target_seconds,scenes:board,estimated_speech_seconds:100/(1+(body.speed||0)/100),warnings:['Approximate fixture estimate; actual voice determines fit.']};
}
function creatorFixture({permissions,projects=[]}={}){
  const calls=[],jobs=clone(projects);let heldPrepare=null,heldQuote=null,failQueue=false;
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body,headers:options.headers});
    if(path==='/api/video/capabilities')return response(V.DEFAULTS);
    if(path==='/api/styles')return response([]);
    if(path==='/api/billing')return response({available:100000});
    if(path==='/api/projects'&&!body)return response(clone(jobs));
    if(path==='/api/script/prepare'){const result=response(preparation(body));if(heldPrepare){const hold=heldPrepare;heldPrepare=null;return hold(result);}return result;}
    if(path==='/api/projects/quote'){const result=response({credits:body.storyboard.length,target_seconds:body.target_seconds,scenes:body.storyboard.length});if(heldQuote){const hold=heldQuote;heldQuote=null;return hold(result);}return result;}
    if(path==='/api/plan')return response({target_seconds:body.duration,source:'template',scenes:[{narration:'A complete Director story.',duration:0,transition:'fade',visual:'cube3d'}]});
    if(path==='/api/projects'&&body){let project=jobs.find(item=>item.key===options.headers['Idempotency-Key']);if(!project){project={...body,id:(jobs.length+1).toString(16).padStart(32,'0'),scenes:body.storyboard.map(scene=>scene.narration),status:'queued',key:options.headers['Idempotency-Key']};jobs.push(project);}if(failQueue){failQueue=false;throw new Error('Controlled lost render response');}return response(project,201);}
    throw new Error('Unexpected creator request '+path);
  };
  return {...environment('creator.js','index.html',fetch,permissions),calls,jobs,holdPrepare(fn){heldPrepare=fn;},holdQuote(fn){heldQuote=fn;},failQueue(){failQueue=true;}};
}
function dashboardFixture(){
  const document=dom('studio.html'),$=id=>document.getElementById(id),calls=[],notices=[];
  const state={videoCapabilities:clone(V.DEFAULTS),videoCapsPending:null,quote:null,quoteBody:'',quoteRenderBody:null,quoteSequence:0,submitting:false,renderFingerprint:'',renderKey:''};
  let holdPrepare=null,holdQuote=null;
  const post=async(path,body,headers)=>{
    calls.push({path,body:clone(body),headers});
    if(path==='/api/script/prepare'){const result=preparation(body);if(holdPrepare){const hold=holdPrepare;holdPrepare=null;return hold(result);}return result;}
    if(path==='/api/projects/quote'){const result={credits:body.storyboard.length,target_seconds:body.target_seconds};if(holdQuote){const hold=holdQuote;holdQuote=null;return hold(result);}return result;}
    if(path==='/api/projects')return {id:'a'.repeat(32),cost:body.storyboard.length};
    throw new Error('Unexpected dashboard request '+path);
  };
  const context={document,$,state,V,post,api:async()=>clone(V.DEFAULTS),can:()=>true,notify:message=>notices.push(message),account:()=>({available:100000}),count:value=>Number(value).toLocaleString(),number:value=>Number.isFinite(Number(value))?Number(value):null,setText:(id,value)=>{$(id).textContent=value;},quoteTimer:null,crypto:webcrypto,Uint8Array,JSON,Number,Array,Object,Promise,Math,Error,setTimeout:()=>1,clearTimeout:()=>{},openPanel:()=>{},refresh:async()=>{}};
  const source=fs.readFileSync('studio.js','utf8');
  vm.runInNewContext(source.slice(source.indexOf('  function renderBody() {'),source.indexOf('  function openPreview(project) {')),context,{filename:'studio.js:create-dialog'});
  return {context,state,calls,notices,$,holdPrepare(fn){holdPrepare=fn;},holdQuote(fn){holdQuote=fn;},async submit(){for(const listener of $('create-form').listeners.submit)await listener({preventDefault(){}});}};
}

(async()=>{
  for(const value of [1,17,137,240,'1','240'])assert.equal(typeof V.target(value),'number');
  for(const value of ['',0,241,-1,1.5,'1.5','30seconds',true,null,Infinity,NaN])assert.throws(()=>V.target(value));
  assert.equal(V.target('137'),137);assert.equal(V.durationLabel(240),'4 min');
  assert.throws(()=>V.capabilities({...V.DEFAULTS,max_duration_seconds:241}));
  const long='A complete story keeps every chosen word. '.repeat(50).trim();
  assert.ok(long.length>1200);assert.equal(V.script(long),long);
  assert.equal(V.characters('😀'.repeat(12000)),12000);assert.equal(V.script('😀'.repeat(12000)).length,24000);
  const oversized='x'.repeat(12001);assert.throws(()=>V.script(oversized),/no text will be removed/);assert.equal(oversized.length,12001);
  assert.throws(()=>V.script('script\0hidden'),/null character/);
  passed('Strict custom duration endpoints and full-script boundaries');

  const forty=Array.from({length:40},(_,i)=>({narration:String(i)+' '+'.'.repeat(290),duration:0,transition:'fade',visual:'cube3d'}));
  assert.equal(V.scenes(forty,240).length,40);assert.throws(()=>V.scenes([...forty,forty[0]],240));
  assert.throws(()=>V.scenes([{narration:'x'.repeat(301),duration:0}],240));
  assert.equal(V.scenes([{narration:'All words.',duration:240}],240)[0].duration,240);
  for(const duration of [-1,241,'1',true,NaN,Infinity])assert.throws(()=>V.scenes([{narration:'Keep words.',duration}],240));
  assert.throws(()=>V.scenes([{narration:'First.',duration:10},{narration:'Second.',duration:8}],17),/above your selected/);
  const board=[{narration:'Every word stays.',duration:0},{narration:'Across scene lines.',duration:2}];
  const project=V.projectBody({script:'Every   word stays.\n\nAcross scene lines.',target_seconds:17},board);
  assert.equal(project.script,'Every word stays.\nAcross scene lines.');assert.equal(project.target_seconds,17);
  assert.throws(()=>V.projectBody({script:'Missing original words.',target_seconds:17},board),/Prepare its scenes again/);
  assert.equal(V.preparationBody('Brand new words.',17,board).storyboard,undefined);
  assert.equal(V.legacyDuration({target_seconds:137}).seconds,137);
  assert.equal(V.legacyDuration({actual_durations:[2.2,3.2]}).seconds,6);
  assert.equal(V.legacyDuration({}).seconds,null);assert.equal(V.legacyDuration({duration:241}).seconds,null);
  assert.equal(V.legacyDuration({target_seconds:300,duration:20}).seconds,null);
  passed('Scene alignment, no truncation, minima, and legacy target selection');

  const gate=V.requestState(),before={script:'Current story',target_seconds:17},ticket=gate.begin(before);
  assert.equal(gate.accept(ticket,{...before,target_seconds:18},{credits:1}),false);
  const next=gate.begin(before);gate.invalidate();assert.equal(gate.accept(next,before,{credits:1}),false);
  const good=gate.begin(before);assert.equal(gate.accept(good,before,{credits:1}),true);assert.equal(gate.read(before).credits,1);assert.equal(gate.read({...before,script:'Changed'}),null);
  const batch=batchInput({topic:'A custom length story',audience:'New creators',count:'3',language:'en',provider:'template',style:'auto',target_seconds:'137'});
  assert.equal(batch.duration,137);assert.equal(batch.target_seconds,137);assert.equal(batch.count,3);
  for(const seconds of [0,241,1.5,''])assert.throws(()=>batchInput({...batch,target_seconds:seconds}));
  for(const count of [0,9,1.5,''])assert.throws(()=>batchInput({...batch,count}));
  passed('Stale request state and numeric batch/Director targets');

  const ui=creatorFixture();await ui.settle();assert.equal(ui.$('editing-controls').disabled,false);
  await ui.change('s',long);await ui.change('target-seconds','137');await ui.change('speed','30');
  assert.equal(ui.$('duration-preset').value,'custom');assert.equal(ui.$('render').disabled,true);
  await ui.emit('prepare','click');await ui.settle();
  const prep=ui.calls.find(call=>call.path==='/api/script/prepare');assert.equal(prep.body.script,long);assert.equal(prep.body.target_seconds,137);assert.equal(prep.body.speed,30);assert.equal(prep.body.language,'en');
  let quote=ui.calls.filter(call=>call.path==='/api/projects/quote').at(-1);
  assert.equal(quote.body.target_seconds,137);assert.ok(quote.body.storyboard.length>1);assert.equal(V.words(quote.body.script),V.words(long));assert.equal(quote.body.script,quote.body.storyboard.map(scene=>scene.narration).join('\n'));
  assert.equal(ui.$('render').disabled,false);assert.match(ui.$('speech-estimate').textContent,/≈/);
  await ui.change('speed','-30');assert.equal(ui.$('speech-estimate').textContent,'Not estimated');assert.equal(ui.$('render').disabled,true);
  await ui.emit('quote','click');await ui.settle();assert.equal(ui.calls.filter(call=>call.path==='/api/script/prepare').at(-1).body.speed,-30);
  assert.match(ui.$('speech-estimate').textContent,/2 min/);
  await ui.change('target-seconds','17');assert.equal(ui.$('render').disabled,true);assert.equal(ui.$('speech-estimate').textContent,'Not estimated');
  await ui.emit('prepare','click');await ui.settle();
  await ui.change('scene-0-duration','18');assert.equal(ui.$('scene-0-duration').value,'18');assert.equal(ui.$('render').disabled,true);assert.match(ui.$('render-gate').textContent,/above your selected 17-second video/);
  const requestsBefore=ui.calls.length;await ui.emit('prepare','click');assert.equal(ui.calls.length,requestsBefore,'Impossible scene minima fail before any request');
  await ui.change('scene-0-duration','0');await ui.change('scene-0-visual','torus3d','change');await ui.emit('prepare','click');await ui.settle();
  ui.failQueue();await ui.emit('creator-form','submit');await ui.settle();assert.match(ui.$('status').textContent,/Controlled lost render response/);
  await ui.emit('creator-form','submit');await ui.settle();
  const queued=ui.calls.filter(call=>call.path==='/api/projects'&&call.body);assert.equal(queued.length,2);assert.equal(queued[0].headers['Idempotency-Key'],queued[1].headers['Idempotency-Key']);assert.equal(ui.jobs.length,1);
  assert.equal(queued[1].body.target_seconds,17);assert.equal(V.words(queued[1].body.script),V.words(long));assert.equal(queued[1].body.storyboard[0].visual,'torus3d');
  passed('Creator full script, custom duration, speed estimate, scene edits, and idempotent queue');

  const stale=creatorFixture();await stale.settle();await stale.change('s','Original words remain here.');await stale.change('target-seconds','17');
  let releasePrepare;stale.holdPrepare(result=>new Promise(resolve=>{releasePrepare=()=>resolve(result);}));
  const pending=stale.emit('prepare','click');await stale.settle();await stale.change('s','Newer complete script survives.');await stale.change('target-seconds','19');releasePrepare();await pending;await stale.settle();
  assert.equal(stale.$('s').value,'Newer complete script survives.');assert.equal(stale.$('target-seconds').value,'19');assert.equal(stale.$('render').disabled,true);assert.match(stale.$('status').textContent,/changed during preparation/);assert.equal(stale.calls.filter(call=>call.path==='/api/projects/quote').length,0);
  await stale.emit('prepare','click');await stale.settle();let releaseQuote;stale.holdQuote(result=>new Promise(resolve=>{releaseQuote=()=>resolve(result);}));
  const quoting=stale.emit('quote','click');await stale.settle();await stale.change('target-seconds','20');releaseQuote();await quoting;await stale.settle();assert.equal(stale.$('render').disabled,true);assert.match(stale.$('status').textContent,/Settings changed/);
  await stale.change('target-seconds','240');await stale.emit('generate','click');await stale.settle();
  assert.equal(stale.calls.filter(call=>call.path==='/api/plan').at(-1).body.duration,240);assert.equal(stale.calls.filter(call=>call.path==='/api/projects/quote').at(-1).body.target_seconds,240);
  passed('Creator rejects late preparation/quote replies and propagates Director duration');

  const legacy=creatorFixture({projects:[{id:'a'.repeat(32),title:'Legacy video',status:'ready',scenes:['Keep this old narration.'],storyboard:[{visual:'cube3d',transition:'slide',duration:0}],actual_durations:[16.4],speed:20,caption_mode:'plain',voice_volume:1.2}]});await legacy.settle();
  const edit=legacy.$('list').querySelectorAll('button').find(button=>button.textContent==='Edit copy');await edit.onclick();
  assert.equal(legacy.$('target-seconds').value,'17');assert.equal(legacy.$('s').value,'Keep this old narration.');assert.equal(legacy.$('scene-0-visual').value,'cube3d');assert.equal(legacy.$('speed').value,'20');assert.equal(legacy.$('caption_mode').value,'plain');assert.match(legacy.$('legacy-note').textContent,/previous measured duration/);
  const viewer=creatorFixture({permissions:['read']});await viewer.settle();assert.equal(viewer.$('editing-controls').disabled,true);await viewer.emit('prepare','click');assert.equal(viewer.calls.filter(call=>call.path==='/api/script/prepare').length,0);
  passed('Creator preserves editable legacy settings and respects Viewer permissions');

  const dashboard=dashboardFixture();dashboard.$('reel-title').value='Custom dashboard video';dashboard.$('reel-script').value=long;dashboard.$('reel-duration').value='137';
  await dashboard.context.getQuote();assert.equal(dashboard.state.quoteRenderBody.target_seconds,137);assert.equal(V.words(dashboard.state.quoteRenderBody.script),V.words(long));assert.equal(dashboard.$('submit-render').disabled,false);
  dashboard.$('reel-duration').value='138';dashboard.context.scheduleQuote();assert.equal(dashboard.state.quote,null);assert.equal(dashboard.state.quoteRenderBody,null);assert.equal(dashboard.$('submit-render').disabled,true);
  let releaseDashboard;dashboard.holdPrepare(result=>new Promise(resolve=>{releaseDashboard=()=>resolve(result);}));const preparing=dashboard.context.getQuote();await tick();dashboard.$('reel-duration').value='139';dashboard.context.scheduleQuote();releaseDashboard();await preparing;assert.equal(dashboard.state.quote,null);
  await dashboard.context.getQuote();let releaseDashboardQuote;dashboard.holdQuote(result=>new Promise(resolve=>{releaseDashboardQuote=()=>resolve(result);}));const calculating=dashboard.context.getQuote();await tick();dashboard.$('reel-duration').value='140';dashboard.context.scheduleQuote();releaseDashboardQuote();await calculating;assert.equal(dashboard.state.quote,null);
  await dashboard.context.getQuote();await dashboard.submit();const dashboardRender=dashboard.calls.find(call=>call.path==='/api/projects');assert.equal(dashboardRender.body.target_seconds,140);assert.equal(V.words(dashboardRender.body.script),V.words(long));assert.equal(dashboardRender.body.script,dashboardRender.body.storyboard.map(scene=>scene.narration).join('\n'));assert.ok(dashboardRender.headers['Idempotency-Key']);
  dashboard.$('reel-script').value='A new complete story.';dashboard.$('reel-duration').value='241';dashboard.context.scheduleQuote();assert.equal(dashboard.$('submit-render').disabled,true);assert.match(dashboard.$('create-error').textContent,/4 minutes/);
  passed('Dashboard canonical quote/render payloads and stale duration guards');

  const batchCalls=[];const production=environment('production.js','production.html',async(path,options={})=>{const body=options.body?JSON.parse(options.body):undefined;batchCalls.push({path,body});if(path==='/api/video/capabilities')return response(V.DEFAULTS);if(path==='/api/styles'||path==='/api/projects')return response([]);if(path==='/api/batch')return response({jobs:[{id:'a'.repeat(32)},{id:'b'.repeat(32)}]});throw new Error('Unexpected batch request '+path);});await production.settle();await production.change('target-seconds','137');await production.change('count','2');await production.change('topic','One custom duration for every variation');assert.equal(production.$('queue-batch').disabled,false);await production.emit('form','submit');await production.settle();const batchCall=batchCalls.find(call=>call.path==='/api/batch');assert.equal(batchCall.body.duration,137);assert.equal(batchCall.body.target_seconds,137);assert.equal(batchCall.body.count,2);assert.match(production.$('status').textContent,/137-second target/);
  await production.change('target-seconds','241');assert.equal(production.$('queue-batch').disabled,true);const batchCount=batchCalls.length;await production.emit('form','submit');await production.settle();assert.equal(batchCalls.length,batchCount);
  passed('Production UI sends numeric per-video duration and blocks invalid lengths');
  console.log(groups+' v2.2 UI contract groups passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
