'use strict';
// Executes the actual browser scripts against an intentionally small DOM double.
// This verifies state and request contracts; it is not a rendered-browser test.
process.env.TZ = 'Asia/Dhaka';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto, createHash} = require('node:crypto');
const publishing = require('../publishing.js');
const connections = require('../connections.js');
const tick = () => new Promise(resolve => setImmediate(resolve));
const PROJECT = 'a'.repeat(32), TARGET = 'b'.repeat(32), JOB = 'c'.repeat(32), WORKSPACE = 'd'.repeat(32);
const meta = () => ({title:'Reviewed video',description:'A reviewed description.',hashtags:'#Studio',visibility:'private',made_for_kids:false,contains_synthetic_media:true});
const response = (data,status=200) => ({ok:status>=200&&status<300,status,json:async()=>data});

class Storage {
  constructor(){this.values=new Map();}
  getItem(key){return this.values.get(key)||null;}
  setItem(key,value){this.values.set(key,String(value));}
}
class Element {
  constructor(tag,document){this.tagName=tag.toUpperCase();this.document=document;this.children=[];this.listeners={};this.dataset={};this.attributes={};this._text='';this._value='';this.checked=false;this.disabled=false;this.hidden=false;this.parentElement=null;}
  set id(value){this._id=value;this.document.ids.set(value,this);}
  get id(){return this._id||'';}
  set value(value){this._value=String(value??'');}
  get value(){return this._value;}
  set textContent(value){this.children=[];this._text=String(value??'');}
  get textContent(){return this._text+this.children.map(child=>child.textContent).join('');}
  set innerHTML(_){throw new Error('Dynamic innerHTML is forbidden by this test');}
  append(...children){for(const child of children){child.parentElement=this;this.children.push(child);if(this.tagName==='SELECT'&&this.options.length===1)this.value=child.value;}}
  replaceChildren(...children){this.children=[];this._text='';this.append(...children);}
  get options(){return this.children.filter(child=>child.tagName==='OPTION');}
  setAttribute(key,value){this.attributes[key]=String(value);if(key==='id')this.id=value;}
  removeAttribute(key){delete this.attributes[key];if(key==='src')delete this.src;}
  addEventListener(type,fn){(this.listeners[type]||=[]).push(fn);}
  querySelectorAll(selector){const result=[];for(const child of this.children){if(child.tagName.toLowerCase()===selector)result.push(child);result.push(...child.querySelectorAll(selector));}return result;}
  pause(){}
  scrollIntoView(){}
  focus(){}
}
function dom(filename){
  const document={ids:new Map(),hidden:false,createElement(tag){return new Element(tag,this);},getElementById(id){const result=this.ids.get(id);if(!result)throw new Error('Missing DOM element '+id);return result;}};
  const root=new Element('document',document),stack=[root],voids=new Set(['meta','link','input','br','hr','img']);
  for(const match of fs.readFileSync(filename,'utf8').matchAll(/<(\/?)([A-Za-z][\w-]*)([^>]*)>/g)){
    const closing=match[1],tag=match[2].toLowerCase();
    if(closing){while(stack.length>1){const item=stack.pop();if(item.tagName.toLowerCase()===tag)break;}continue;}
    const element=document.createElement(tag),attrs={};
    for(const attr of match[3].matchAll(/([\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g))attrs[attr[1]]=attr[2]??attr[3]??attr[4]??'';
    if(attrs.id)element.id=attrs.id;
    if('value'in attrs)element.value=attrs.value;
    if('disabled'in attrs)element.disabled=true;
    if('hidden'in attrs)element.hidden=true;
    if(attrs.type)element.type=attrs.type;
    stack.at(-1).append(element);
    if(tag==='body')document.body=element;
    if(!voids.has(tag))stack.push(element);
  }
  document.root=root;return document;
}
function environment(script,html,fetch,permissions=['read','content.write','publish.write','connections.write']){
  const document=dom(html),navigations=[],storage=new Storage();
  const window={studioWorkspace:{ready:Promise.resolve({id:WORKSPACE,name:'Fixture workspace',role:permissions.includes('publish.write')?'owner':'editor',permissions})},sessionStorage:storage,fetch};
  const location={href:'https://studio.example/'+html,origin:'https://studio.example',assign:url=>navigations.push(url)};
  vm.runInNewContext(fs.readFileSync(script,'utf8'),{window,document,location,fetch,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,TextEncoder,crypto:webcrypto,AbortController,setTimeout,clearTimeout,setInterval:()=>0,console},{filename:script});
  return {document,window,navigations,$:id=>document.getElementById(id),async settle(){for(let i=0;i<8;i++)await tick();},change(id,value,{checked=false}={}){const target=document.getElementById(id);if(checked)target.checked=value;else target.value=value;for(const fn of document.getElementById('publisher').listeners.input||[])fn({target});for(const fn of document.getElementById('publisher').listeners.change||[])fn({target});}};
}
function publisherFixture({permissions,initialJobs=[]}={}){
  const calls=[],jobs=initialJobs.map(job=>({...job}));let failCreate=false,holdPreflight=null,afterDraftSave=null;
  const caps=[{provider:'youtube',name:'YouTube',adapter_available:true,live_enabled:true,visibilities:['private','unlisted','public'],note:'Upload adapter'}];
  const fetch=async(path,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;calls.push({path,body,headers:options.headers});
    if(path==='/api/publish/providers')return response(caps);
    if(path==='/api/projects')return response([{id:PROJECT,title:'Ready fixture',status:'ready'}]);
    if(path==='/api/social/targets')return response([{id:TARGET,provider:'youtube',external_id:'UC'+'p'.repeat(22),label:'Chosen channel',current:true,generation:'generation'}]);
    if(path==='/api/publish/preflight'){
      const value=body.metadata.youtube,ready=!!body.targets.youtube&&value.visibility==='private'&&typeof value.made_for_kids==='boolean'&&typeof value.contains_synthetic_media==='boolean';
      const result=response({ready,media:{width:1080,height:1920,duration:8,size:100000},platforms:[{provider:'youtube',ready,issues:ready?[]:['Choose an audience and answer disclosures.'],target:{label:'Chosen channel'},normalized_metadata:value}]});
      if(holdPreflight)return holdPreflight(result);return result;
    }
    if(path==='/api/publish'&&!body)return response(jobs.map(job=>({...job})));
    if(path==='/api/publish'&&body){
      let job=jobs.find(item=>item.requestKey===options.headers['Idempotency-Key']);
      if(!job){job={id:(jobs.length+1).toString(16).padStart(32,'0'),project:PROJECT,provider:'youtube',metadata:JSON.stringify(body.metadata.youtube),target_id:TARGET,target_label:'Chosen channel',status:body.mode==='draft'?'draft':'queued',due:Math.floor(Date.now()/1000),revision:'revision-'+jobs.length,requestKey:options.headers['Idempotency-Key']};jobs.push(job);}
      if(failCreate){failCreate=false;throw new TypeError('Controlled lost response');}
      return response({ids:[job.id]},201);
    }
    if(path==='/api/publish/action'){const job=jobs.find(item=>item.id===body.id);job.status='queued';job.revision='after-submit';return response({ok:true});}
    if(path==='/api/publish/draft'){const job=jobs.find(item=>item.id===body.id);job.metadata=JSON.stringify(body.metadata);job.target_id=body.target_id;job.revision='after-edit';if(afterDraftSave){const callback=afterDraftSave;afterDraftSave=null;callback(job);}return response({ok:true});}
    throw new Error('Unexpected fixture request '+path);
  };
  const env=environment('publishing.js','publish.html',fetch,permissions);
  return {...env,calls,jobs,failNextCreate(){failCreate=true;},holdNextPreflight(fn){holdPreflight=fn;},releasePreflight(){holdPreflight=null;},afterNextDraftSave(fn){afterDraftSave=fn;}};
}
function chooseVideo(env){
  env.change('project',PROJECT);env.change('youtube-on',true,{checked:true});
  env.change('youtube-target',TARGET);env.change('youtube-title','Reviewed video');env.change('youtube-description','A reviewed description.');env.change('youtube-hashtags','#Studio');
  env.change('youtube-visibility','private');env.change('youtube-made_for_kids','no');env.change('youtube-contains_synthetic_media','yes');
}

(async()=>{
  let now=1000;const gate=publishing.approvalGate(()=>now),settings=publishing.stable({title:'A',target:'one'});
  gate.accept(settings,{ready:true,platforms:[{ready:true}]});assert.equal(gate.ready(settings),true);
  assert.equal(gate.ready(publishing.stable({title:'B',target:'one'})),false,'Changed caption invalidates approval');
  now+=300000;assert.equal(gate.ready(settings),false,'Old review expires');
  gate.accept(settings,{ready:true,platforms:[{ready:false}]});assert.equal(gate.ready(settings),false,'Partial preflight cannot approve');
  gate.accept(settings,{ready:true,platforms:[{ready:true}]});gate.invalidate();assert.equal(gate.ready(settings),false);
  assert.equal(publishing.audienceBoolean(''),undefined);assert.equal(publishing.audienceBoolean('no'),false);assert.equal(publishing.audienceBoolean('yes'),true);
  const baseline=Date.UTC(2026,11,14,0,0);
  assert.equal(publishing.scheduledTimestamp('2026-12-15T09:45',baseline),Date.UTC(2026,11,15,3,45)/1000);
  for(const input of ['', '2026-12-13T09:45','2027-02-30T09:45','2027-12-15T09:45'])assert.throws(()=>publishing.scheduledTimestamp(input,baseline));
  assert.ok(publishing.safeReviewUrl('youtube','https://www.youtube.com/watch?v=SimVideo001'));
  assert.ok(publishing.safeReviewUrl('linkedin','https://www.linkedin.com/feed/update/urn:li:ugcPost:123/'));
  for(const url of ['javascript:alert(1)','https://www.youtube.com.evil.invalid/watch?v=SimVideo001','https://secret@www.youtube.com/watch?v=SimVideo001','https://www.youtube.com:444/watch?v=SimVideo001','https://www.youtube.com/redirect?q=evil','https://www.youtube.com/watch?v=SimVideo001#x'])assert.equal(publishing.safeReviewUrl('youtube',url),null);
  for(const provider of ['facebook','instagram'])assert.ok(connections.authorizationUrl(provider,'https://www.facebook.com/v27.0/dialog/oauth?client_id=fixture'));
  assert.ok(connections.authorizationUrl('linkedin','https://www.linkedin.com/oauth/v2/authorization?state=fixture'));
  assert.equal(connections.authorizationUrl('instagram','https://api.instagram.com/oauth/authorize'),null,'Only the configured Facebook Login flow is accepted');
  for(const url of ['http://www.facebook.com/v27.0/dialog/oauth','https://www.facebook.com.evil.invalid/v27.0/dialog/oauth','https://www.facebook.com/evil','https://token@www.facebook.com/v27.0/dialog/oauth'])assert.equal(connections.authorizationUrl('instagram',url),null);
  let next=0;const storage=new Storage(),digest=async text=>createHash('sha256').update(text).digest('hex');
  const keys=publishing.requestKeys(()=>`request-key-${++next}`,digest,storage);
  const payload={project:PROJECT,title:'A'};const first=await keys(payload);
  assert.equal(await keys({title:'A',project:PROJECT}),first,'Reordered equivalent payload reuses its key');
  const reloaded=publishing.requestKeys(()=>`request-key-${++next}`,digest,storage);
  assert.equal(await reloaded(payload),first,'Unconfirmed request key survives a page reload');
  assert.notEqual(await keys({...payload,title:'B'}),first);
  await keys.forget(payload);const deliberate=await keys(payload);assert.notEqual(deliberate,first,'Confirmed completion permits a deliberate identical new release');
  assert.equal(await keys(payload),deliberate,'A new unconfirmed release still reuses its own key');

  const ui=publisherFixture();await ui.settle();
  assert.equal(ui.$('youtube-visibility').value,'','Audience has no automatic default');
  assert.equal(ui.$('youtube-made_for_kids').value,'');assert.equal(ui.$('youtube-contains_synthetic_media').value,'');
  assert.equal(ui.$('approve').disabled,true);
  chooseVideo(ui);await ui.$('preflight').onclick();assert.equal(ui.$('approve').disabled,true,'Preflight alone never approves');
  ui.change('consent',true,{checked:true});assert.equal(ui.$('approve').disabled,false);
  ui.change('youtube-description','Edited after review');assert.equal(ui.$('consent').checked,false);assert.equal(ui.$('approve').disabled,true);
  let resolveReview;ui.holdNextPreflight(result=>new Promise(resolve=>{resolveReview=()=>resolve(result);}));
  const pending=ui.$('preflight').onclick();await tick();ui.change('youtube-title','Changed while checking');resolveReview();await pending;ui.releasePreflight();
  assert.equal(ui.$('approve').disabled,true);assert.match(ui.$('status').textContent,/changed during preflight/i);
  chooseVideo(ui);await ui.$('preflight').onclick();ui.change('consent',true,{checked:true});ui.failNextCreate();await ui.$('approve').onclick();
  assert.match(ui.$('status').textContent,/lost response/i);assert.equal(ui.$('project').value,PROJECT,'Unconfirmed action preserves form inputs');
  await ui.$('approve').onclick();
  let creates=ui.calls.filter(call=>call.path==='/api/publish'&&call.body);
  assert.equal(creates.length,2);assert.equal(creates[0].headers['Idempotency-Key'],creates[1].headers['Idempotency-Key'],'Retry after uncertain response retains the key');
  assert.equal(ui.jobs.length,1);assert.equal(ui.$('project').value,'','Confirmed completion clears approval form');
  chooseVideo(ui);await ui.$('preflight').onclick();ui.change('consent',true,{checked:true});await ui.$('approve').onclick();
  creates=ui.calls.filter(call=>call.path==='/api/publish'&&call.body);
  assert.notEqual(creates[2].headers['Idempotency-Key'],creates[1].headers['Idempotency-Key'],'Deliberate new identical release gets a fresh key after confirmation');
  assert.equal(ui.jobs.length,2);

  const editor=publisherFixture({permissions:['read','content.write']});await editor.settle();chooseVideo(editor);await editor.$('preflight').onclick();editor.change('consent',true,{checked:true});
  assert.equal(editor.$('approve').disabled,true);assert.equal(editor.$('save-draft').disabled,false);
  await editor.$('approve').onclick();assert.equal(editor.calls.filter(call=>call.path==='/api/publish'&&call.body).length,0,'Direct invocation cannot bypass client role gate');
  const draft={id:JOB,project:PROJECT,provider:'youtube',metadata:JSON.stringify(meta()),target_id:TARGET,target_label:'Chosen channel',status:'draft',due:Date.now()/1000,revision:'loaded-revision'};
  const review=publisherFixture({initialJobs:[draft]});await review.settle();
  review.$('history').querySelectorAll('button').find(button=>button.textContent==='Review draft').onclick();
  assert.equal(review.$('project').disabled,true);assert.equal(review.$('youtube-on').disabled,true);
  await review.$('preflight').onclick();review.change('consent',true,{checked:true});await review.$('approve').onclick();
  const submitted=review.calls.find(call=>call.path==='/api/publish/action');assert.equal(submitted.body.revision,'loaded-revision');assert.equal(submitted.body.action,'submit');

  const racing=publisherFixture({initialJobs:[draft]});await racing.settle();
  racing.$('history').querySelectorAll('button').find(button=>button.textContent==='Review draft').onclick();
  racing.change('youtube-title','My just-saved edit');
  const newerTarget='e'.repeat(32);
  racing.afterNextDraftSave(job=>{job.metadata=JSON.stringify({...meta(),title:'Another editor’s newer title',description:'Their complete new caption'});job.target_id=newerTarget;job.revision='concurrent-revision';});
  await racing.$('save-draft').onclick();
  assert.equal(racing.$('youtube-title').value,'Another editor’s newer title','History revision is loaded together with its matching title');
  assert.equal(racing.$('youtube-description').value,'Their complete new caption');
  assert.equal(racing.$('youtube-target').value,newerTarget,'History revision is loaded together with its matching destination');
  assert.equal(racing.$('consent').checked,false);assert.equal(racing.$('approve').disabled,true);
  await racing.$('save-draft').onclick();
  const saves=racing.calls.filter(call=>call.path==='/api/publish/draft');
  assert.equal(saves[1].body.revision,'concurrent-revision');
  assert.equal(saves[1].body.metadata.title,'Another editor’s newer title','A subsequent save cannot pair the new revision with stale values');
  assert.equal(saves[1].body.target_id,newerTarget);
  racing.afterNextDraftSave(job=>{job.status='queued';job.revision='approved-by-another-editor';});
  await racing.$('save-draft').onclick();
  assert.equal(racing.$('project').value,'','A job that is no longer a draft leaves editing mode');
  assert.match(racing.$('status').textContent,/job has since changed/i);

  let targets=[{id:TARGET,provider:'instagram',label:'Known account',external_id:'700',kind:'instagram',verified_at:Date.now()/1000,current:true}],oauth='https://evil.invalid/authorize';
  let resolveDiscovery,discoveryCalls=0;
  const socialFetch=async(path,options={})=>{
    if(path==='/api/social')return response([{provider:'instagram',configured:true,authorized:true}]);
    if(path==='/api/social/targets')return response(targets);
    if(path==='/api/publish/providers')return response([{provider:'instagram',adapter_available:true,live_enabled:true,note:'Facebook Login'}]);
    if(path==='/api/social/connect')return response({url:oauth});
    if(path==='/api/social/discover'){discoveryCalls++;return new Promise(resolve=>{resolveDiscovery=()=>{targets=[];resolve(response({error:'No eligible destination'},400));};});}
    throw new Error('Unexpected social fixture '+path);
  };
  const social=environment('connections.js','social.html',socialFetch);await social.settle();
  const findButton=text=>social.$('connections').querySelectorAll('button').find(button=>button.textContent===text);
  const discovering=findButton('Discover destinations').onclick();await tick();await findButton('Discover destinations').onclick();assert.equal(discoveryCalls,1,'A second action cannot overlap provider discovery');
  resolveDiscovery();await discovering;assert.equal(social.$('destination-count').textContent,'0','Failed empty discovery refreshes revoked destinations');assert.match(social.$('status').textContent,/No eligible destination/);
  await findButton('Reconnect').onclick();assert.equal(social.navigations.length,0,'Unsupported authorization URL never navigates');
  oauth='https://www.facebook.com/v27.0/dialog/oauth?client_id=fixture';await findButton('Reconnect').onclick();assert.equal(social.navigations[0],oauth);
  console.log('Publishing UI state checks passed: explicit choices, fresh review, race rejection, role gates, idempotent retries/new intent, draft revision, schedule conversion, safe links, and discovery refresh. No rendered-browser claim.');
})().catch(error=>{console.error(error);process.exitCode=1;});
