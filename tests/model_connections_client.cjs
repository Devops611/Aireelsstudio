'use strict';
// Actual production browser scripts + minimal DOM double. This checks request and
// state contracts; it does not claim browser rendering or real voice synthesis.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const {execFileSync} = require('node:child_process');
const V = require('../video-duration.js');
const M = require('../model-route.js');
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
  select(){}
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
function environment(script,html,fetch,permissions=['read','content.write','connections.write'],href='https://studio.example/creator'){
  const document=dom(html),navigations=[],copied=[],windowEvents={},timeouts=[];
  const window={StudioVideo:V,StudioModels:M,addEventListener(type,fn){(windowEvents[type]||=[]).push(fn);},studioWorkspace:{ready:Promise.resolve({id:'d'.repeat(32),name:'Fixture workspace',role:permissions.includes('connections.write')?'owner':permissions.includes('content.write')?'editor':'viewer',permissions})}};
  const forbiddenStorage={getItem(){throw new Error('Secrets must not use browser storage');},setItem(){throw new Error('Secrets must not use browser storage');}};window.localStorage=forbiddenStorage;window.sessionStorage=forbiddenStorage;
  const context={window,document,navigator:{clipboard:{writeText:async value=>copied.push(value)}},localStorage:forbiddenStorage,sessionStorage:forbiddenStorage,location:{href,origin:new URL(href).origin,assign:url=>navigations.push(url)},fetch,FormData:FormDataDouble,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,crypto:webcrypto,AbortController,setTimeout:(fn,ms)=>{timeouts.push(ms);return setTimeout(fn,ms);},clearTimeout,setInterval:()=>0,console};
  const source=script ? fs.readFileSync(script,'utf8') : [...fs.readFileSync(html,'utf8').matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map(match=>match[1]).join('\n');
  vm.runInNewContext(source,context,{filename:script||html});
  return {context,document,window,navigations,copied,timeouts,pagehide(){for(const fn of windowEvents.pagehide||[])fn();},$:id=>document.getElementById(id),async settle(){for(let i=0;i<12;i++)await tick();},async emit(id,type){const target=document.getElementById(id),event={target,preventDefault(){}};for(let current=target;current;current=current.parentElement){if(typeof current['on'+type]==='function')await current['on'+type](event);for(const listener of current.listeners[type]||[])await listener(event);}},async change(id,value,type='input'){const item=document.getElementById(id);if(typeof value==='boolean')item.checked=value;else item.value=value;await this.emit(id,type);}};
}

class FormDataDouble {
  constructor(form){this.items=[];for(const control of form.querySelectorAll('input').concat(form.querySelectorAll('select'),form.querySelectorAll('textarea'))){const name=control.getAttribute('name');if(!name||control.disabled||control.type==='checkbox'&&!control.checked)continue;if(control.tagName==='SELECT'&&control.multiple){for(const option of control.options)if(option.selected)this.items.push([name,option.value||option.textContent]);}else this.items.push([name,control.value]);}}
  [Symbol.iterator](){return this.items[Symbol.iterator]();}
  getAll(name){return this.items.filter(item=>item[0]===name).map(item=>item[1]);}
}
const CAPS={...V.DEFAULTS,pacing_modes:['exact','natural'],default_pacing_mode:'exact'};
const CATALOG=JSON.parse(execFileSync('python',['-c','import json,model_providers; print(json.dumps(model_providers.catalog()))'],{encoding:'utf8'}));
const ID='a'.repeat(32),SECOND='b'.repeat(32),NOW=1900000000;
const never=()=>({status:'never',checked_at:null,revision:null,code:null,message:''});
function record(extra={}){return {id:ID,name:'Writing model',transport:'direct',adapter:'openai',base_url:'https://provider.example/v1',model:'writer-model',max_output_tokens:4096,timeout_seconds:120,json_mode:false,token_parameter:'max_tokens',api_version:'2026-10-21',provider_workspace:'',revision:1,enabled:true,key_set:true,test:never(),discovery:{...never(),models:[]},bridge:null,...extra};}
function routeValue(item=record(),revision=1,defaultAvailable=false){return {route:{revision,connection_id:item?.id??null,connection_revision:item?.revision??null,connection:item},server_default_available:defaultAvailable};}
function modelsFixture({permissions,records=[record()],routeID=records[0]?.id??null}={}){
  let items=clone(records),routeId=routeID,routeRevision=1,afterSave=null,holdAction=null;
  const calls=[];
  const getRoute=()=>routeValue(items.find(item=>item.id===routeId)||null,routeRevision);
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body,options});
    if(path==='/api/models/capabilities')return response(CATALOG);
    if(path==='/api/models/connections'&&!body)return response({connections:items.map(item=>({...clone(item),api_key:'SHOULD_NEVER_RENDER',worker_token:'SHOULD_NEVER_RENDER'}))});
    if(path==='/api/models/route'&&!body)return response(getRoute());
    if(path==='/api/models/connections'&&body){
      const previous=items.find(item=>item.id===body.id);
      if(previous&&previous.revision!==body.expected_revision)return response({error:'Connection changed; refresh settings.',code:'connection_changed'},409);
      const id=body.id||SECOND;
      const next=record({...body,id,revision:(previous?.revision||0)+1,key_set:body.transport==='bridge'?false:body.api_key?true:body.clear_api_key?false:previous?.key_set||false,bridge:body.transport==='bridge'?{online:false,last_seen:null,worker_id:null,device:null,token_set:false,token_expires:null}:null,test:never(),discovery:{...never(),models:[]}});
      delete next.api_key;delete next.clear_api_key;delete next.expected_revision;
      items=items.filter(item=>item.id!==id).concat(next);const saved=clone(next);if(afterSave){const fn=afterSave;afterSave=null;fn(next);}return response({connection:saved},201);
    }
    if(path==='/api/models/route'&&body){
      assert.equal(body.expected_revision,routeRevision);if(body.connection_id){const item=items.find(value=>value.id===body.connection_id);assert.equal(body.connection_revision,item.revision);}
      routeId=body.connection_id;routeRevision++;return response({route:getRoute().route});
    }
    if(path==='/api/models/action'){
      if(holdAction){const fn=holdAction;holdAction=null;await fn();}
      const item=items.find(value=>value.id===body.id);
      if(!item||item.revision!==body.expected_revision)return response({error:'Connection changed; refresh settings.',code:'connection_changed'},409);
      if(['bridge_token','revoke_bridge','disable'].includes(body.action)){item.revision++;item.test=never();item.discovery={...never(),models:[]};}
      if(body.action==='bridge_token'){item.bridge={online:false,last_seen:null,worker_id:null,device:null,token_set:true,token_expires:NOW+body.expires_hours*3600};return response({connection:clone(item),worker_token:'mbr_PRIVATE_DISPLAY_ONLY',expires_at:item.bridge.token_expires});}
      if(body.action==='revoke_bridge')item.bridge={...item.bridge,online:false,token_set:false,token_expires:null};
      if(body.action==='disable')item.enabled=false;
      if(body.action==='delete'){items=items.filter(value=>value.id!==item.id);return response({deleted:true,id:item.id});}
      if(body.action==='test')item.test={status:'passed',checked_at:NOW,revision:item.revision,code:null,message:'A small valid storyboard was returned.'};
      if(body.action==='discover')item.discovery={status:'passed',checked_at:NOW,revision:item.revision,code:null,message:'Model list read succeeded; generation is not verified.',models:[{id:'writer-model'},{id:'another-model'}]};
      return response({connection:clone(item)});
    }
    throw new Error('Unexpected Models request '+path);
  };
  return {...environment('models.js','models.html',fetch,permissions,'https://studio.example/models'),calls,get items(){return items;},afterSave(fn){afterSave=fn;},holdAction(fn){holdAction=fn;}};
}
function card(env,name){return env.$('connections').children.find(item=>item.querySelector('h3')?.textContent===name);}
async function cardAction(env,name,label){const button=card(env,name).querySelectorAll('button').find(item=>item.textContent===label);assert.ok(button,label+' exists');await button.onclick();await env.settle();}
const pythonCache=new Map();
function prepared(body){const key=V.stable(body);if(!pythonCache.has(key)){pythonCache.set(key,JSON.parse(execFileSync('python',['-c','import json,sys; from projects import prepare_script; print(json.dumps(prepare_script(json.load(sys.stdin))))'],{input:JSON.stringify(body),encoding:'utf8',timeout:10000})));}return clone(pythonCache.get(key));}
function creatorFixture(){
  const calls=[];let currentRoute=routeValue(),holdPlan=null,wrongSource=false;
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body,options});
    if(path==='/api/video/capabilities')return response(CAPS);
    if(path==='/api/models/route')return response(clone(currentRoute));
    if(path==='/api/styles'||path==='/api/projects'&&!body)return response([]);
    if(path==='/api/billing')return response({available:100000});
    if(path==='/api/script/prepare')return response(prepared(body));
    if(path==='/api/projects/quote')return response({credits:1,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode});
    if(path==='/api/projects'&&body)return response({...body,id:'c'.repeat(32),status:'queued'});
    if(path==='/api/plan'){
      const selected=M.selection(currentRoute,body.provider);
      const result={...prepared({script:'Every generated word stays in the finished story.',target_seconds:body.duration,pacing_mode:body.pacing_mode,speed:body.speed}),source:body.provider==='template'?'template':'connection',model_source:body.provider==='connection'?Object.fromEntries(['connection_id','connection_revision','route_revision','adapter','model','transport'].map(key=>[key,selected[key]])):undefined};
      if(wrongSource){wrongSource=false;result.model_source.model='wrong-model';}
      if(holdPlan){const hold=holdPlan;holdPlan=null;await hold();}return response(result);
    }
    throw new Error('Unexpected Creator request '+path);
  };
  return {...environment('creator.js','index.html',fetch),calls,setRoute(value){currentRoute=clone(value);},holdPlan(fn){holdPlan=fn;},wrongSource(){wrongSource=true;}};
}
(async()=>{
  const safe=M.connection({...record(),api_key:'SECRET',worker_token:'SECRET'});assert.ok(!JSON.stringify(safe).includes('SECRET'));
  const picked=M.selection(M.route(routeValue()),'connection');assert.deepEqual(picked.payload,{provider:'connection',model_route_revision:1,model_connection_revision:1});assert.equal(M.timeoutMs(picked,8),975000);
  for(const count of [0,9,1.5])assert.throws(()=>M.timeoutMs(picked,count));
  assert.throws(()=>M.selection(routeValue(null),'connection'),/No workspace/);assert.throws(()=>M.selection(routeValue(record({enabled:false})),'connection'),/disabled/);assert.throws(()=>M.selection({...routeValue(),route:{...routeValue().route,connection_revision:2}},'connection'),/changed/);assert.throws(()=>M.selection(routeValue(),'ai'),/not configured/);
  assert.equal(M.selection(routeValue(record(),1,true),'ai').provider,'ai');assert.equal(M.selection(null,'template').provider,'template');
  const source=Object.fromEntries(['connection_id','connection_revision','route_revision','adapter','model','transport'].map(key=>[key,picked[key]]));assert.ok(M.matchesSource({model_source:source},picked));assert.ok(!M.matchesSource({model_source:{...source,connection_revision:2}},picked));
  passed('Safe route snapshots, explicit fallback choices, provenance checks and bounded deadlines');

  const ui=modelsFixture();await ui.settle();assert.equal(ui.calls.filter(call=>call.body).length,0,'Page load never infers');assert.equal(ui.$('connection-fields').disabled,false);assert.doesNotMatch(ui.document.body.textContent,/SHOULD_NEVER_RENDER/);
  await cardAction(ui,'Writing model','Edit settings');assert.equal(ui.$('api-key').value,'');assert.match(ui.$('key-state').textContent,/cannot be read back/);
  await ui.change('connection-name','My saved model');await ui.change('api-key','PRIVATE_NEW_API_KEY');await ui.emit('connection-form','submit');await ui.settle();let saved=ui.calls.filter(call=>call.path==='/api/models/connections'&&call.body).at(-1);assert.equal(saved.body.api_key,'PRIVATE_NEW_API_KEY');assert.equal(saved.body.expected_revision,1);assert.equal(ui.$('api-key').value,'');assert.doesNotMatch(ui.document.body.textContent,/PRIVATE_NEW_API_KEY/);
  await ui.emit('connection-form','submit');await ui.settle();saved=ui.calls.filter(call=>call.path==='/api/models/connections'&&call.body).at(-1);assert.ok(!Object.hasOwn(saved.body,'api_key'));assert.ok(!saved.body.clear_api_key);
  await ui.change('clear-api-key',true,'change');await ui.emit('connection-form','submit');await ui.settle();saved=ui.calls.filter(call=>call.path==='/api/models/connections'&&call.body).at(-1);assert.equal(saved.body.clear_api_key,true);assert.equal(ui.items[0].key_set,false);assert.equal(ui.$('clear-api-key').checked,false);
  passed('Actual settings UI keeps credentials write only and removal explicit');

  ui.afterSave(item=>{item.revision++;item.model='concurrent-model';item.base_url='https://other.example/v1';item.name='Concurrent editor';});await ui.change('connection-name','My save');await ui.emit('connection-form','submit');await ui.settle();assert.equal(ui.$('connection-name').value,'Concurrent editor');assert.equal(ui.$('model-id').value,'concurrent-model');assert.equal(ui.$('base-url').value,'https://other.example/v1');assert.match(ui.$('edit-state').textContent,new RegExp('revision '+ui.items[0].revision));
  ui.items[0].revision++;ui.items[0].model='newer-model';await ui.emit('refresh','click');await ui.settle();assert.equal(ui.$('save-connection').disabled,true);assert.equal(ui.$('model-id').value,'concurrent-model','Refresh cannot silently adopt a new revision behind old form fields');await ui.emit('reload-editor','click');assert.equal(ui.$('model-id').value,'newer-model');assert.equal(ui.$('save-connection').disabled,false);
  passed('Intervening edits reload complete snapshots and stale forms cannot overwrite');

  await cardAction(ui,'Concurrent editor','Discover models');assert.equal(ui.$('discovered-models').children.length,2);assert.match(ui.$('connections').textContent,/generation is not verified/);assert.match(ui.$('connections').textContent,/Director test: not tested/);
  await cardAction(ui,'Concurrent editor','Test Director');assert.match(ui.$('connections').textContent,/Director test: passed/);assert.ok(ui.timeouts.includes(135000));
  await ui.change('route-connection',ID,'change');await ui.emit('save-route','click');await ui.settle();const routed=ui.calls.filter(call=>call.path==='/api/models/route'&&call.body).at(-1);assert.equal(routed.body.connection_revision,ui.items[0].revision);assert.equal(routed.body.expected_revision,1);
  await ui.change('route-connection','','change');await ui.emit('save-route','click');await ui.settle();assert.equal(ui.calls.filter(call=>call.path==='/api/models/route'&&call.body).at(-1).body.connection_id,null);assert.match(ui.$('route-summary').textContent,/No workspace text model/);
  passed('Discovery, actual-test evidence and revision-bound route changes remain distinct');

  for(const permissions of [['read','content.write'],['read']]){const reader=modelsFixture({permissions});await reader.settle();assert.equal(reader.$('connection-fields').disabled,true);assert.equal(reader.$('save-route').disabled,true);assert.equal(reader.$('issue-token').disabled,true);assert.ok(reader.$('connections').querySelectorAll('button').every(button=>button.disabled));await reader.emit('connection-form','submit');await reader.emit('save-route','click');await cardAction(reader,'Writing model','Test Director');assert.equal(reader.calls.filter(call=>call.body).length,0);}
  passed('Editor and Viewer can read safe status without settings or test mutations');

  const gpu=record({name:'Local GPU',transport:'bridge',base_url:'',key_set:false,bridge:{online:false,last_seen:null,worker_id:null,device:null,token_set:false,token_expires:null}});
  const bridge=modelsFixture({records:[gpu]});await bridge.settle();await cardAction(bridge,'Local GPU','Manage worker');assert.equal(bridge.$('bridge-panel').hidden,false);assert.equal(bridge.$('key-field').hidden,true);assert.ok(!card(bridge,'Local GPU').querySelectorAll('button').some(button=>button.textContent==='Discover models'));assert.throws(()=>M.selection(routeValue(gpu),'connection'),/worker token/);
  await bridge.change('bridge-hours','24');await bridge.emit('issue-token','click');await bridge.settle();assert.equal(bridge.$('worker-token').value,'mbr_PRIVATE_DISPLAY_ONLY');assert.equal(bridge.$('token-panel').hidden,false);assert.match(bridge.$('token-description').textContent,/reusable/);assert.equal(bridge.copied.length,0);assert.equal(bridge.calls.find(call=>call.body?.action==='bridge_token').body.expires_hours,24);
  await bridge.emit('copy-token','click');assert.deepEqual(bridge.copied,['mbr_PRIVATE_DISPLAY_ONLY']);await bridge.emit('dismiss-token','click');assert.equal(bridge.$('worker-token').value,'');await bridge.emit('refresh','click');await bridge.settle();assert.equal(bridge.$('worker-token').value,'','GET never recovers a credential');
  await bridge.emit('issue-token','click');await bridge.settle();assert.equal(bridge.$('token-panel').hidden,false);
  await bridge.emit('revoke-token','click');await bridge.settle();assert.equal(bridge.$('worker-token').value,'');assert.equal(bridge.items[0].bridge.token_set,false);assert.equal(bridge.$('revoke-token').disabled,true);assert.equal(bridge.$('studio-address').value,'https://studio.example');
  bridge.holdAction(()=>new Promise(resolve=>{releaseBridge=resolve;}));let releaseBridge;await bridge.emit('issue-token','click');await bridge.settle();bridge.pagehide();releaseBridge();await bridge.settle();assert.equal(bridge.$('worker-token').value,'');assert.equal(bridge.$('api-key').value,'');assert.equal(bridge.$('issue-token').disabled,true,'A late issuance response cannot reveal a credential after page exit');
  passed('Bridge issuance, explicit copy, expiry, revocation and page-exit secret clearing');

  const stale=modelsFixture();await stale.settle();await cardAction(stale,'Writing model','Edit settings');let release;stale.holdAction(()=>new Promise(resolve=>{release=resolve;}));const testing=cardAction(stale,'Writing model','Test Director');await stale.settle();stale.items[0].revision++;stale.items[0].model='replacement-model';release();await testing;assert.match(stale.$('status').textContent,/Connection changed/);assert.doesNotMatch(stale.$('connections').textContent,/Director test: passed/);await stale.emit('refresh','click');await stale.settle();assert.equal(stale.$('save-connection').disabled,true);
  passed('Late tests cannot validate a different configuration or silently advance form revisions');

  const creator=creatorFixture();await creator.settle();await creator.change('provider','connection','change');await creator.change('s','Original complete narration.');await creator.emit('generate','click');await creator.settle();const plan=creator.calls.find(call=>call.path==='/api/plan');assert.equal(plan.body.provider,'connection');assert.equal(plan.body.model_route_revision,1);assert.equal(plan.body.model_connection_revision,1);assert.ok(creator.timeouts.includes(135000));assert.match(creator.$('planstatus').textContent,/writer-model/);
  let quote=creator.calls.filter(call=>call.path==='/api/projects/quote').at(-1);assert.deepEqual(quote.body.model_source,source);await creator.emit('creator-form','submit');await creator.settle();let render=creator.calls.find(call=>call.path==='/api/projects'&&call.body);assert.deepEqual(render.body.model_source,source);assert.ok(!JSON.stringify(render.body).includes('api_key'));
  await creator.change('s','Manual complete narration.');await creator.emit('prepare','click');await creator.settle();quote=creator.calls.filter(call=>call.path==='/api/projects/quote').at(-1);assert.ok(!Object.hasOwn(quote.body,'model_source'));
  passed('Creator sends revision snapshots and preserves only actual safe model provenance');

  for(const setting of ['topic','voice_gender','s']){const late=creatorFixture();await late.settle();await late.change('provider','connection','change');await late.change('s','Keep this existing narration.');late.holdPlan(()=>new Promise(resolve=>{release=resolve;}));const generating=late.emit('generate','click');await late.settle();await late.change(setting,setting==='voice_gender'?'male':'Changed while pending',setting==='voice_gender'?'change':'input');release();await generating;await late.settle();assert.equal(late.$('s').value,setting==='s'?'Changed while pending':'Keep this existing narration.');assert.match(late.$('status').textContent,/changed while Director/);assert.equal(late.calls.filter(call=>call.path==='/api/projects/quote').length,0);}
  const mismatch=creatorFixture();await mismatch.settle();await mismatch.change('provider','connection','change');await mismatch.change('s','Keep current words.');mismatch.wrongSource();await mismatch.emit('generate','click');await mismatch.settle();assert.equal(mismatch.$('s').value,'Keep current words.');assert.match(mismatch.$('status').textContent,/different model snapshot/);
  mismatch.setRoute(routeValue(record({revision:2}),2));await mismatch.emit('refresh-models','click');await mismatch.settle();await mismatch.emit('generate','click');await mismatch.settle();const refreshed=mismatch.calls.filter(call=>call.path==='/api/plan').at(-1);assert.equal(refreshed.body.model_route_revision,2);assert.equal(refreshed.body.model_connection_revision,2);
  passed('Late prompt, script or voice changes and mismatched model replies never replace the editor');

  const calls=[];const batch=environment('production.js','production.html',async(path,options={})=>{const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body});if(path==='/api/video/capabilities')return response(CAPS);if(path==='/api/models/route')return response(routeValue());if(path==='/api/styles'||path==='/api/projects')return response([]);if(path==='/api/batch')return response({jobs:[{id:'c'.repeat(32)}]});throw new Error(path);});await batch.settle();await batch.change('provider','connection','change');await batch.change('count','8');await batch.change('pacing-mode','natural','change');await batch.change('target-seconds','137');await batch.emit('form','submit');await batch.settle();const batchCall=calls.find(call=>call.path==='/api/batch');assert.equal(batchCall.body.model_route_revision,1);assert.equal(batchCall.body.model_connection_revision,1);assert.equal(batchCall.body.provider,'connection');assert.equal(batchCall.body.pacing_mode,'natural');assert.equal(batchCall.body.target_seconds,137);assert.ok(batch.timeouts.includes(975000));assert.match(batch.$('status').textContent,/snapshot selected when this batch started/);assert.throws(()=>batchInput({...batchCall.body,model_route_revision:'1'}),/Refresh workspace/);
  passed('Batch carries one model snapshot, preserves pacing and allows its bounded total deadline');
  console.log(groups+' v2.4 Model Connections UI contract groups passed. Controlled DOM/network doubles only; no browser rendering or live inference claimed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
