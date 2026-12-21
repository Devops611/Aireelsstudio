'use strict';
// Actual production browser scripts + minimal DOM double. This checks request and
// state contracts; it does not claim browser rendering or real voice synthesis.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const {execFileSync} = require('node:child_process');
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
  append(...children){for(let child of children){if(typeof child==='string'){const text=new Element('text',this.document);text.textContent=child;child=text;}child.parentElement=this;this.children.push(child);if(this.tagName==='SELECT'&&this.options.length===1)this.value=child.value;const name=child.attributes.name;if(name){for(let parent=this;parent;parent=parent.parentElement)if(parent.tagName==='FORM'){parent[name]=child;break;}}}}
  replaceChildren(...children){this.children=[];this._text='';this.append(...children);}
  get options(){return this.children.filter(child=>child.tagName==='OPTION');}
  setAttribute(key,value){this.attributes[key]=String(value);if(key==='id')this.id=value;if(key.startsWith('data-'))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,x)=>x.toUpperCase())]=String(value);}
  getAttribute(key){return this.attributes[key]??null;}
  hasAttribute(key){return Object.hasOwn(this.attributes,key);}
  removeAttribute(key){delete this.attributes[key];}
  addEventListener(type,fn){(this.listeners[type]||=[]).push(fn);}
  matches(selector){return selector===':checked'?this.checked:selector.startsWith('[')?this.hasAttribute(selector.slice(1,-1)):this.tagName.toLowerCase()===selector;}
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
    for(const key of ['disabled','hidden','checked','selected','multiple'])if(key in attrs)element[key]=true;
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
function environment(script,html,fetch,permissions=['read','content.write'],href='https://studio.example/creator'){
  const document=dom(html),navigations=[];
  const window={StudioVideo:V,studioWorkspace:{ready:Promise.resolve({id:'d'.repeat(32),name:'Fixture workspace',role:permissions.includes('content.write')?'editor':'viewer',permissions})}};
  const context={window,document,location:{href,assign:url=>navigations.push(url)},fetch,FormData:FormDataDouble,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,crypto:webcrypto,AbortController,setTimeout,clearTimeout,setInterval:()=>0,console};
  const source=script ? fs.readFileSync(script,'utf8') : [...fs.readFileSync(html,'utf8').matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map(match=>match[1]).join('\n');
  vm.runInNewContext(source,context,{filename:script||html});
  return {context,document,window,navigations,$:id=>document.getElementById(id),async settle(){for(let i=0;i<12;i++)await tick();},async emit(id,type){const target=document.getElementById(id),event={target,preventDefault(){}};for(let current=target;current;current=current.parentElement){if(typeof current['on'+type]==='function')await current['on'+type](event);for(const listener of current.listeners[type]||[])await listener(event);}},async change(id,value,type='input'){const item=document.getElementById(id);if(typeof value==='boolean')item.checked=value;else item.value=value;await this.emit(id,type);}};
}

class FormDataDouble {
  constructor(form){this.items=[];for(const control of form.querySelectorAll('input').concat(form.querySelectorAll('select'),form.querySelectorAll('textarea'))){const name=control.getAttribute('name');if(!name||control.disabled||control.type==='checkbox'&&!control.checked)continue;if(control.tagName==='SELECT'&&control.multiple){for(const option of control.options)if(option.selected)this.items.push([name,option.value||option.textContent]);}else this.items.push([name,control.value]);}}
  [Symbol.iterator](){return this.items[Symbol.iterator]();}
  getAll(name){return this.items.filter(item=>item[0]===name).map(item=>item[1]);}
}
const CAPS={...V.DEFAULTS,pacing_modes:['exact','natural'],default_pacing_mode:'exact'};
const pythonCache=new Map();
function prepared(body){
  const key=V.stable(body);if(!pythonCache.has(key)){
    const text=execFileSync('python',['-c','import json,sys; from projects import prepare_script; print(json.dumps(prepare_script(json.load(sys.stdin))))'],{input:JSON.stringify(body),encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},timeout:10000});
    pythonCache.set(key,JSON.parse(text));
  }
  return clone(pythonCache.get(key));
}
function creatorFixture({permissions,projects=[],href}={}){
  const calls=[],jobs=clone(projects);let heldPrepare=null,heldQuote=null,failQueue=false;
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body,headers:options.headers});
    if(path==='/api/video/capabilities')return response(CAPS);
    if(path==='/api/styles')return response([]);
    if(path==='/api/billing')return response({available:100000});
    if(path==='/api/projects'&&!body)return response(clone(jobs));
    if(path==='/api/script/prepare'){const result=response(prepared(body));if(heldPrepare){const hold=heldPrepare;heldPrepare=null;return hold(result);}return result;}
    if(path==='/api/projects/quote'){const result=response({credits:body.storyboard.length,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode,scenes:body.storyboard.length});if(heldQuote){const hold=heldQuote;heldQuote=null;return hold(result);}return result;}
    if(path==='/api/plan')return response({...prepared({script:'A complete Director story.',target_seconds:body.duration,pacing_mode:body.pacing_mode,speed:body.speed}),source:'template'});
    if(path==='/api/projects'&&body){let project=jobs.find(item=>item.key===options.headers['Idempotency-Key']);if(!project){project={...body,id:(jobs.length+1).toString(16).padStart(32,'0'),scenes:body.storyboard.map(scene=>scene.narration),status:'queued',key:options.headers['Idempotency-Key']};jobs.push(project);}if(failQueue){failQueue=false;throw new Error('Controlled lost render response');}return response(project,201);}
    throw new Error('Unexpected creator request '+path);
  };
  return {...environment('creator.js','index.html',fetch,permissions,href),calls,jobs,holdPrepare(fn){heldPrepare=fn;},holdQuote(fn){heldQuote=fn;},failQueue(){failQueue=true;}};
}
function dashboardFixture(){
  const document=dom('studio.html'),$=id=>document.getElementById(id),calls=[],notices=[];
  const state={videoCapabilities:clone(CAPS),videoCapsPending:null,quote:null,quoteBody:'',quoteRenderBody:null,quoteSequence:0,submitting:false,renderFingerprint:'',renderKey:''};
  let holdPrepare=null,holdQuote=null;
  const post=async(path,body,headers)=>{
    calls.push({path,body:clone(body),headers});
    if(path==='/api/script/prepare'){const result=prepared(body);if(holdPrepare){const hold=holdPrepare;holdPrepare=null;return hold(result);}return result;}
    if(path==='/api/projects/quote'){const result={credits:body.storyboard.length,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode};if(holdQuote){const hold=holdQuote;holdQuote=null;return hold(result);}return result;}
    if(path==='/api/projects')return {id:'a'.repeat(32),cost:body.storyboard.length};
    throw new Error('Unexpected dashboard request '+path);
  };
  const context={document,$,state,V,post,api:async()=>clone(CAPS),can:()=>true,notify:message=>notices.push(message),account:()=>({available:100000}),count:value=>Number(value).toLocaleString(),number:value=>Number.isFinite(Number(value))?Number(value):null,setText:(id,value)=>{$(id).textContent=value;},quoteTimer:null,crypto:webcrypto,Uint8Array,JSON,Number,Array,Object,Promise,Math,Error,setTimeout:()=>1,clearTimeout:()=>{},openPanel:()=>{},refresh:async()=>{}};
  const source=fs.readFileSync('studio.js','utf8');
  vm.runInNewContext(source.slice(source.indexOf('  function renderBody() {'),source.indexOf('  function openPreview(project) {')),context,{filename:'studio.js:create-dialog'});
  return {context,state,calls,notices,$,holdPrepare(fn){holdPrepare=fn;},holdQuote(fn){holdQuote=fn;},async submit(){for(const listener of $('create-form').listeners.submit)await listener({preventDefault(){}});}};
}
function editButton(env,title){const card=env.$('list').children.find(item=>item.querySelector('h3')?.textContent===title);return card.querySelectorAll('button').find(button=>button.textContent==='Edit copy');}

(async()=>{
  assert.equal(V.pacingMode(),'exact');assert.equal(V.copyPacing({}),'exact');assert.equal(V.copyPacing({pacing_mode:'natural'}),'natural');
  for(const value of [null,'auto','faster','',true,1])assert.throws(()=>V.pacingMode(value));
  assert.equal(V.targetLabel('natural'),'Maximum video length · seconds');assert.equal(V.targetLabel('exact'),'Exact video length · seconds');
  assert.deepEqual(V.capabilities(CAPS).pacing_modes,['exact','natural']);assert.throws(()=>V.capabilities({...CAPS,default_pacing_mode:'faster'}));
  assert.equal(V.projectBody({script:'Keep every word.',target_seconds:60,pacing_mode:'natural'},[{narration:'Keep every word.',duration:0}]).pacing_mode,'natural');
  const exact=prepared({script:'Every word stays.',target_seconds:60,pacing_mode:'exact'}),natural=prepared({script:'Every word stays.',target_seconds:60,pacing_mode:'natural'});
  assert.equal(exact.fit_report.estimated_output_seconds,60);assert.ok(natural.fit_report.estimated_output_seconds<60);assert.equal(exact.scenes[0].narration,natural.scenes[0].narration);
  assert.ok(V.fitReport(exact.fit_report,{target_seconds:60,pacing_mode:'exact'},1));
  assert.throws(()=>V.fitReport(exact.fit_report,{target_seconds:60,pacing_mode:'natural'},1),/does not match/);
  assert.throws(()=>V.fitReport(exact.fit_report,{target_seconds:61,pacing_mode:'exact'},1),/does not match/);
  assert.throws(()=>V.fitReport(exact.fit_report,{target_seconds:60,pacing_mode:'exact'},2),/incomplete/);
  assert.match(V.fitDisplay(exact.fit_report).lead,/substantial/);assert.match(V.fitDisplay(natural.fit_report).lead,/finish before/);
  assert.equal(V.fitDisplay(null).rows.length,0,'No invented numbers when a report is absent');
  passed('Pacing values and real backend fit-report compatibility');

  const longFirst='word '.repeat(25).trim()+'.',minimaBody={script:longFirst+'\nDone.',target_seconds:20,pacing_mode:'exact',storyboard:[{narration:longFirst,duration:0},{narration:'Done.',duration:15}]};
  const minima=prepared(minimaBody);assert.ok(minima.estimated_speech_seconds<20);assert.ok(minima.fit_report.estimated_required_seconds>20);assert.equal(minima.fit_report.status,'likely_overflow');
  const overflow=V.fitReport(minima.fit_report,minimaBody,2);assert.match(V.fitDisplay(overflow).lead,/scene minimums/);assert.equal(overflow.estimated_output_seconds,null);assert.equal(overflow.estimated_added_hold_seconds,null);
  const overCap=prepared({...minimaBody,target_seconds:240,storyboard:[{narration:longFirst,duration:0},{narration:'Done.',duration:239}]});assert.equal(overCap.fit_report.suggested_target_seconds,null);assert.match(V.fitDisplay(overCap.fit_report).lead,/exceeds the 240-second cap/);assert.doesNotMatch(V.fitDisplay(overCap.fit_report).lead,/Try at least 240/);
  const naturalMin=prepared({script:'Keep all words.',target_seconds:30,pacing_mode:'natural',storyboard:[{narration:'Keep all words.',duration:20}]});assert.equal(naturalMin.fit_report.estimated_output_seconds,20);assert.equal(naturalMin.fit_report.status,'substantial_holds');assert.match(V.fitDisplay(naturalMin.fit_report).scenes[0],/your minimum 20 sec/);
  const measured={id:'a'.repeat(32),title:'Finished natural',status:'ready',pacing_mode:'natural',target_seconds:60,duration:6,narration_seconds:5,added_hold_seconds:1,unused_target_seconds:54,actual_durations:[6],scene_timing:[{scene:1,frames:180,duration:6,narration_seconds:5,added_hold_seconds:1}],scenes:['Every word stays.'],storyboard:[{duration:0,visual:'orbit',transition:'fade'}],speed:20};
  assert.match(V.measuredText(measured),/added visual hold 1 sec/);assert.match(V.measuredText(measured),/unused maximum 54 sec/);assert.equal(V.measuredDisplay({...measured,status:'queued'}),null);assert.equal(V.measuredDisplay({...measured,added_hold_seconds:2}),null);
  passed('Combined minimum guidance, above-cap overflow, and measured-versus-estimated labels');

  const ui=creatorFixture();await ui.settle();await ui.change('s','Every word stays.');await ui.change('target-seconds','60');await ui.emit('prepare','click');await ui.settle();
  assert.match(ui.$('fit-summary').textContent,/Estimated narration/);assert.match(ui.$('fit-summary').textContent,/Added visual hold/);assert.match(ui.$('fit-summary').textContent,/Heuristic only/);assert.match(ui.$('fit-summary').textContent,/substantial part/);assert.equal(ui.$('render').disabled,false);
  await ui.change('pacing-mode','natural','change');assert.equal(ui.$('target-label').textContent,'Maximum video length · seconds');assert.equal(ui.$('render').disabled,true);assert.doesNotMatch(ui.$('fit-summary').textContent,/≈/);
  await ui.emit('prepare','click');await ui.settle();assert.match(ui.$('fit-summary').textContent,/finish before your maximum/);assert.equal(ui.$('render').disabled,false);
  const naturalPrep=ui.calls.filter(call=>call.path==='/api/script/prepare').at(-1);assert.equal(naturalPrep.body.pacing_mode,'natural');assert.equal(naturalPrep.body.target_seconds,60);assert.equal(naturalPrep.body.voice_provider,'offline');
  ui.failQueue();await ui.emit('creator-form','submit');await ui.settle();await ui.emit('creator-form','submit');await ui.settle();
  let submissions=ui.calls.filter(call=>call.path==='/api/projects'&&call.body);assert.equal(submissions.length,2);assert.equal(submissions[0].headers['Idempotency-Key'],submissions[1].headers['Idempotency-Key']);assert.equal(ui.jobs.length,1);assert.equal(submissions[1].body.pacing_mode,'natural');assert.equal(submissions[1].body.script,'Every word stays.');
  await ui.change('pacing-mode','exact','change');await ui.emit('prepare','click');await ui.settle();await ui.emit('creator-form','submit');await ui.settle();submissions=ui.calls.filter(call=>call.path==='/api/projects'&&call.body);assert.notEqual(submissions[2].headers['Idempotency-Key'],submissions[1].headers['Idempotency-Key']);assert.equal(submissions[2].body.pacing_mode,'exact');assert.equal(ui.jobs.length,2);
  passed('Creator natural/exact payloads, quantified holds, and idempotency after mode changes');

  const stale=creatorFixture();await stale.settle();await stale.change('s','The complete story survives every settings change.');
  let release;stale.holdPrepare(result=>new Promise(resolve=>{release=()=>resolve(result);}));const preparing=stale.emit('prepare','click');await stale.settle();await stale.change('pacing-mode','natural','change');release();await preparing;await stale.settle();assert.equal(stale.$('render').disabled,true);assert.doesNotMatch(stale.$('fit-summary').textContent,/≈/);assert.equal(stale.calls.filter(call=>call.path==='/api/projects/quote').length,0);
  await stale.emit('prepare','click');await stale.settle();stale.holdPrepare(result=>new Promise(resolve=>{release=()=>resolve(result);}));const voicePreparing=stale.emit('prepare','click');await stale.settle();await stale.change('voice_provider','edge','change');release();await voicePreparing;await stale.settle();assert.equal(stale.$('render').disabled,true);assert.doesNotMatch(stale.$('fit-summary').textContent,/≈/);
  await stale.emit('prepare','click');await stale.settle();const voiceRequest=stale.calls.filter(call=>call.path==='/api/script/prepare').at(-1);assert.equal(voiceRequest.body.voice_provider,'edge');
  stale.holdQuote(result=>new Promise(resolve=>{release=()=>resolve(result);}));const quoting=stale.emit('quote','click');await stale.settle();await stale.change('pacing-mode','exact','change');release();await quoting;await stale.settle();assert.equal(stale.$('render').disabled,true);assert.match(stale.$('status').textContent,/Settings changed/);
  await stale.change('pacing-mode','natural','change');await stale.change('speed','30');await stale.emit('generate','click');await stale.settle();const plan=stale.calls.find(call=>call.path==='/api/plan');assert.equal(plan.body.pacing_mode,'natural');assert.equal(plan.body.speed,30);assert.equal(stale.calls.filter(call=>call.path==='/api/projects/quote').at(-1).body.pacing_mode,'natural');
  passed('Late mode and voice responses cannot restore stale pacing reports or quotes');

  const legacy={id:'b'.repeat(32),title:'Legacy exact',status:'ready',target_seconds:30,duration:30,narration_seconds:4,actual_durations:[30],scenes:['Legacy words remain.'],storyboard:[{duration:0,visual:'cube3d',transition:'slide'}]};
  const copy=creatorFixture({projects:[measured,legacy],href:'https://studio.example/creator?edit='+measured.id});await copy.settle();assert.equal(copy.$('pacing-mode').value,'natural');assert.equal(copy.$('target-seconds').value,'60');assert.equal(copy.$('s').value,'Every word stays.');assert.match(copy.$('measured-summary').textContent,/this completed render/);assert.match(copy.$('measured-summary').textContent,/Unused maximum/);assert.doesNotMatch(copy.$('fit-summary').textContent,/Measured/);
  await copy.change('s','Edited narration is a separate new copy.');assert.doesNotMatch(copy.$('fit-summary').textContent,/≈/);assert.match(copy.$('measured-summary').textContent,/this completed render/);
  await editButton(copy,'Legacy exact').onclick();assert.equal(copy.$('pacing-mode').value,'exact');assert.equal(copy.$('speed').value,'0','Legacy copies cannot inherit the previously edited voice speed');assert.equal(copy.$('s').value,'Legacy words remain.');assert.equal(copy.$('scene-0-visual').value,'cube3d');assert.equal(copy.$('render').disabled,true);
  await editButton(copy,'Finished natural').onclick();assert.equal(copy.$('pacing-mode').value,'natural');assert.equal(copy.$('speed').value,'20');
  const missing=creatorFixture({projects:[measured],href:'https://studio.example/creator?edit='+'c'.repeat(32)});await missing.settle();assert.match(missing.$('status').textContent,/unavailable in this workspace/);assert.equal(missing.$('pacing-mode').value,'exact');
  const viewer=creatorFixture({projects:[measured],permissions:['read'],href:'https://studio.example/creator?edit='+measured.id});await viewer.settle();assert.equal(viewer.$('editing-controls').disabled,true);assert.equal(viewer.$('pacing-mode').value,'exact');assert.match(viewer.$('status').textContent,/can preview/);
  passed('Natural and legacy copies, scoped recovery links, and measured timing separation');

  const dashboard=dashboardFixture();dashboard.$('reel-title').value='Natural dashboard video';dashboard.$('reel-script').value='Keep every word in the dashboard.';dashboard.$('reel-duration').value='60';dashboard.$('reel-pacing-mode').value='natural';dashboard.context.scheduleQuote();assert.equal(dashboard.$('reel-duration-label').textContent,'Maximum video length · seconds');await dashboard.context.getQuote();assert.equal(dashboard.state.quoteRenderBody.pacing_mode,'natural');assert.match(dashboard.$('reel-fit').textContent,/Projected video/);assert.match(dashboard.$('quote-value').textContent,/60 sec maximum/);
  dashboard.holdPrepare(result=>new Promise(resolve=>{release=()=>resolve(result);}));const pendingDashboard=dashboard.context.getQuote();await tick();dashboard.$('reel-pacing-mode').value='exact';dashboard.context.scheduleQuote();release();await pendingDashboard;assert.equal(dashboard.state.quote,null);assert.equal(dashboard.$('submit-render').disabled,true);assert.doesNotMatch(dashboard.$('reel-fit').textContent,/≈/);
  await dashboard.context.getQuote();dashboard.holdQuote(result=>new Promise(resolve=>{release=()=>resolve(result);}));const dashboardQuote=dashboard.context.getQuote();await tick();dashboard.$('reel-pacing-mode').value='natural';dashboard.context.scheduleQuote();release();await dashboardQuote;assert.equal(dashboard.state.quote,null);
  await dashboard.context.getQuote();await dashboard.submit();const created=dashboard.calls.find(call=>call.path==='/api/projects');assert.equal(created.body.pacing_mode,'natural');assert.equal(created.body.target_seconds,60);assert.equal(created.body.script,created.body.storyboard.map(scene=>scene.narration).join('\n'));assert.ok(created.headers['Idempotency-Key']);
  passed('Dashboard mode-aware preparation, late replies, and canonical render submission');

  const failed={id:'c'.repeat(32),title:'Needs a longer maximum',status:'failed',batch_id:'d'.repeat(32),pacing_mode:'natural',target_seconds:17,error:'Narration cannot fit.'};
  const batchCalls=[];const production=environment('production.js','production.html',async(path,options={})=>{const body=options.body?JSON.parse(options.body):undefined;batchCalls.push({path,body});if(path==='/api/video/capabilities')return response(CAPS);if(path==='/api/styles')return response([]);if(path==='/api/projects')return response([failed,{...measured,batch_id:'d'.repeat(32)}]);if(path==='/api/batch')return response({jobs:[{id:'e'.repeat(32)}]});throw new Error('Unexpected batch request '+path);});await production.settle();await production.change('pacing-mode','natural','change');await production.change('target-seconds','137');await production.change('count','1');assert.equal(production.$('target-label').textContent,'Maximum video length · seconds');assert.match(production.$('batch-summary').textContent,/137|2 min 17 sec maximum/);assert.match(production.$('batch-timing-note').textContent,/unavailable until Director/);await production.emit('form','submit');await production.settle();const batchRequest=batchCalls.find(call=>call.path==='/api/batch');assert.equal(batchRequest.body.pacing_mode,'natural');assert.equal(batchRequest.body.duration,137);assert.equal(batchRequest.body.target_seconds,137);assert.match(production.$('status').textContent,/maximum with natural narration/);
  const editLinks=production.$('jobs').querySelectorAll('a').filter(link=>link.textContent==='Edit copy');assert.ok(editLinks.some(link=>link.href==='/creator?edit='+failed.id));assert.match(production.$('jobs').textContent,/Retry keeps the original script, pacing and limit/);assert.match(production.$('jobs').textContent,/Measured: rendered video 6 sec/);
  passed('Batch propagation, honest pre-planning guidance, and Edit copy recovery');

  for(const [html,endpoint,form] of [['strategy.html','/api/strategy','form'],['agent.html','/api/agent','f'],['campaign.html','/api/campaign','f']]){
    const calls=[];const page=environment(null,html,async(path,options={})=>{const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body});if(body)return response(html==='strategy.html'?{recommendation:'Fixture plan',evidence:[],items:[]}:{});return response([]);});await page.settle();await page.change('pacing-mode','natural','change');await page.change('duration','137');assert.equal(page.$('duration-label').textContent,'Maximum video length · seconds');await page.emit(form,'submit');await page.settle();const request=calls.find(call=>call.path===endpoint&&call.body);assert.ok(request,html+' submits');assert.equal(request.body.pacing_mode,'natural');assert.equal(request.body.duration,137);
  }
  passed('Strategy, Agent, and Campaign forms submit canonical pacing selections');
  console.log(groups+' v2.3 pacing UI contract groups passed. No browser rendering or external provider calls were used.');
})().catch(error=>{console.error(error);process.exitCode=1;});
