'use strict';
// Execute production UI scripts against a controlled DOM and fetch boundary.
// This checks UI behavior and request contracts, not browser pixels or C++ films.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const {execFileSync} = require('node:child_process');
const V = require('../video-duration.js');
const L = require('../style-library-client.js');
const harness = fs.readFileSync('tests/video_duration_client.cjs','utf8').split('\n(async()=>{')[0];
const harnessContext = {require,console,process,setImmediate,setTimeout,clearTimeout,AbortController,URL};
vm.runInNewContext(harness + '\nglobalThis.styleHarness = {dom};',harnessContext,{filename:'style-library-dom-harness'});
const {dom} = harnessContext.styleHarness;
const copy = value => JSON.parse(JSON.stringify(value));
const tick = () => new Promise(resolve => setImmediate(resolve));
const response = (data,status=200) => ({ok:status >= 200 && status < 300,status,json:async()=>copy(data)});
const actual = JSON.parse(execFileSync(process.env.PYTHON || 'python3',['-c',
  'import json,style_catalog as s; print(json.dumps({"details":[s.get_style(i) for i in range(1,631)],"first":s.search(),"last":s.search(page=53),"receipts":[s.scene_reference({"style_recipe_id":i,"style_recipe_mode":m},"101020","E0E0E0") for i,m in [(1,"reference"),(630,"palette")]]}))'],{encoding:'utf8',maxBuffer:8*1024*1024}));
const recipes = new Map(actual.details.map(item => [item.id,item]));
const CAPS = {...V.DEFAULTS,pacing_modes:['exact','natural'],default_pacing_mode:'natural'};
let groups = 0;
function passed(name) { groups++; console.log('PASS ' + name); }

function environment(script,html,fetch,permissions=['read','content.write'],href='https://studio.example/creator') {
  const document = dom(html), navigations = [];
  const window = {StudioVideo:V,StudioStyleLibrary:L,studioWorkspace:{ready:Promise.resolve({id:'d'.repeat(32),name:'Style fixture workspace',role:permissions.includes('content.write') ? 'editor' : 'viewer',permissions})}};
  const context = {window,document,location:{href,assign:url=>navigations.push(url)},fetch,URL,Promise,Map,Set,Date,Intl,JSON,Array,Object,String,Number,RegExp,Error,Math,Uint8Array,crypto:webcrypto,AbortController,setTimeout,clearTimeout,setInterval:()=>0,console};
  vm.runInNewContext(fs.readFileSync(script,'utf8'),context,{filename:script});
  return {window,document,context,navigations,$:id=>document.getElementById(id),async settle(){for(let i=0;i<14;i++)await tick();},async emit(id,type,extra={}){
    const target=document.getElementById(id),event={target,preventDefault(){},...extra};
    for(let current=target;current;current=current.parentElement){if(typeof current['on'+type]==='function')await current['on'+type](event);for(const listener of current.listeners[type]||[])await listener(event);}
  },async change(id,value,type='input'){const target=document.getElementById(id);target.value=value;await this.emit(id,type);}};
}
function listing(url) {
  const q = url.searchParams.get('q') || '', family = url.searchParams.get('family') || '', page = Number(url.searchParams.get('page') || 1), limit = Number(url.searchParams.get('limit') || 12);
  const matches = actual.details.filter(recipe => (!family || recipe.family === family) && (!q || (recipe.title + ' ' + recipe.signature + ' ' + recipe.family).toLowerCase().includes(q.toLowerCase())));
  return {...copy(actual.first),items:matches.slice((page-1)*limit,page*limit),total:matches.length,page,limit,has_more:page*limit<matches.length};
}
function preparation(body) {
  const scenes = body.storyboard ? copy(body.storyboard) : body.script.split(/\n+/).filter(Boolean).map(narration=>({narration,duration:0,transition:body.transition,visual:'orbit',visual_kind:'auto',headline:''}));
  for (const scene of scenes) {
    scene.visual_review = {kind:!scene.visual_kind || scene.visual_kind==='auto'?'typography':scene.visual_kind,headline:scene.headline || 'A short headline',source:!scene.visual_kind || scene.visual_kind==='auto'?'fallback':'storyboard',needs_review:true};
    if (scene.style_recipe_id !== undefined) scene.style_review = {...copy(recipes.get(scene.style_recipe_id)),mode:scene.style_recipe_mode,review_required:true,geometry_applied:false,narration:scene.narration};
  }
  const narration = 2*scenes.length, output = body.pacing_mode==='natural' ? Math.max(3*scenes.length,...scenes.map(scene=>scene.duration)) : body.target_seconds;
  return {target_seconds:body.target_seconds,pacing_mode:body.pacing_mode,scenes,estimated_speech_seconds:narration,warnings:[],fit_report:{basis:'heuristic',pacing_mode:body.pacing_mode,target_seconds:body.target_seconds,status:'within_estimate',estimated_speech_seconds:narration,estimated_required_seconds:3*scenes.length,estimated_output_seconds:output,estimated_added_hold_seconds:output-narration,suggested_target_seconds:Math.ceil(output),scenes:scenes.map((scene,index)=>({scene:index+1,estimated_speech_seconds:2,minimum_seconds:scene.duration,estimated_required_seconds:3,estimated_output_seconds:output/scenes.length,estimated_added_hold_seconds:output/scenes.length-2}))}};
}
function fixture({page='creator',permissions,projects=[],href}={}) {
  const calls=[], jobs=copy(projects), held=[], faults=[];
  const fetch = async(path,options={}) => {
    const body = options.body ? JSON.parse(options.body) : null, url = new URL(path,'https://studio.example');
    const call = {path,body,options}; calls.push(call);
    const fault = faults.find(item=>item.matches(call));
    if (fault) { faults.splice(faults.indexOf(fault),1); return response(fault.data,fault.status); }
    let result;
    if (url.pathname === '/api/style-library') result = listing(url);
    else if (/^\/api\/style-library\/\d+$/.test(url.pathname)) result = recipes.get(Number(url.pathname.split('/').at(-1)));
    else if (path === '/api/video/capabilities') result = CAPS;
    else if (path === '/api/styles') result = [];
    else if (path === '/api/billing') result = {available:10000};
    else if (path === '/api/projects' && !body) result = copy(jobs);
    else if (path === '/api/script/prepare') result = preparation(body);
    else if (path === '/api/projects/quote') result = {credits:body.storyboard.length,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode};
    else if (path === '/api/projects' && body) { result = {...copy(body),id:(jobs.length+1).toString(16).padStart(32,'0'),scenes:body.storyboard.map(scene=>scene.narration),status:'queued'}; jobs.push(result); }
    else if (path === '/auth/logout') result = {ok:true};
    else throw new Error('Unexpected style UI request ' + path);
    const wait = held.find(item=>item.matches(call));
    if (wait) { held.splice(held.indexOf(wait),1); return new Promise(resolve=>{wait.release=(replacement)=>resolve(response(replacement === undefined ? result : replacement));}); }
    return response(result);
  };
  return {...environment(page==='creator'?'creator.js':'style-library.js',page==='creator'?'index.html':'style-library.html',fetch,permissions,href || ('https://studio.example/'+(page==='creator'?'creator':'style-library'))),calls,jobs,
    hold(matches){const wait={matches};held.push(wait);return wait;},fail(matches,status,data){faults.push({matches,status,data});}};
}
async function choose(ui,index,id) {
  await ui.emit('scene-'+index+'-style-browse','click'); await ui.settle();
  await ui.change('scene-'+index+'-style-id',String(id)); await ui.emit('scene-'+index+'-style-open','click'); await ui.settle();
  await ui.emit('scene-'+index+'-style-use','click');
}
const lastBody = (ui,path) => ui.calls.filter(call=>call.path===path).at(-1)?.body;

(async()=>{
  for (const recipe of actual.details) assert.equal(L.detail(recipe).id,recipe.id);
  assert.equal(L.listing(actual.first,{page:1,limit:12}).total,630);
  assert.equal(L.listing(actual.last,{page:53,limit:12}).items.at(-1).id,630);
  assert.equal(L.sourceUrl(actual.details[0].source_url),actual.details[0].source_url);
  for (const url of ['javascript:alert(1)','data:text/html,hi','https://github.com.evil.example/petergpt/cpp-3d-styles','https://user:secret@github.com/petergpt/cpp-3d-styles','https://github.com/petergpt/cpp-3d-styles/blob/main/unknown','https://untrusted.example/a']) assert.equal(L.sourceUrl(url),'');
  assert.throws(()=>L.detail({...actual.details[0],palette:['red; background:url(https://untrusted.example)']}),/palette/);
  assert.throws(()=>L.listing({...actual.first,page:2},{page:1,limit:12}),/inconsistent/);
  for (const value of ['',0,631,true,1.1,null,'12']) assert.throws(()=>L.recipeId(value));
  for (const value of ['0','631','1.2','1e2','0x12']) assert.throws(()=>L.inputId(value));
  assert.equal(L.inputId('630'),630);
  passed('All 630 real API-shaped recipes, bounded pages, strict IDs and source URL allowlisting');

  const authored={narration:'Keep the complete narration.',duration:0,transition:'fade',visual:'orbit',visual_kind:'nature',headline:'Your own headline'};
  assert.deepEqual(V.scenes([authored],17)[0],authored);
  assert.deepEqual(V.styleRecipeFields({...authored,style_recipe_id:630}),{style_recipe_id:630,style_recipe_mode:'reference'});
  for (const id of [null,true,false,0,631,1.1,'1',NaN,Infinity]) assert.throws(()=>V.scenes([{...authored,style_recipe_id:id}],17));
  for (const mode of [null,true,'','geometry','render','Palette']) assert.throws(()=>V.scenes([{...authored,style_recipe_id:1,style_recipe_mode:mode}],17));
  assert.throws(()=>V.scenes([{...authored,style_recipe_mode:'reference'}],17));
  const selected={...authored,style_recipe_id:1,style_recipe_mode:'palette',style_review:{geometry_applied:true},style_detail:actual.details[0],palette:['#FFFFFF'],source_url:'javascript:alert(1)'};
  const prep=V.preparationBody(authored.narration,17,[selected]), body=V.projectBody({script:authored.narration,target_seconds:17},prep.storyboard);
  assert.deepEqual(body.storyboard[0],{...authored,style_recipe_id:1,style_recipe_mode:'palette'});
  const quoteGate=V.requestState(),ticket=quoteGate.begin(body);
  assert.equal(quoteGate.accept(ticket,body,{credits:1}),true);
  assert.equal(quoteGate.read({...body,storyboard:[{...body.storyboard[0],style_recipe_mode:'reference'}]}),null);
  assert.equal(quoteGate.read({...body,storyboard:[authored]}),null);
  passed('Strict optional recipe serialization preserves old scenes and excludes forged detail/geometry data');

  const library=fixture({page:'library'}); await library.settle();
  assert.equal(library.$('library-results').querySelectorAll('article').length,12);
  assert.match(library.$('library-status').textContent,/630 matching recipes/);
  assert.equal(library.$('library-previous').disabled,true);
  assert.equal(library.$('library-next').disabled,false);
  await library.emit('library-next','click'); assert.match(library.$('library-page').textContent,/Page 2 of 53/);
  assert.equal(library.$('library-results').querySelectorAll('button')[0].dataset.recipeId,'13');
  await library.change('library-family','Paper','change'); await library.emit('library-find','click');
  assert.ok(library.$('library-results').textContent.includes('Paper'));
  assert.ok(library.calls.at(-1).path.includes('family=Paper&page=1&limit=12'));
  await library.change('library-search','no-such-recipe'); await library.emit('library-find','click');
  assert.match(library.$('library-results').textContent,/No recipes match/);
  await library.change('library-id','630'); await library.emit('library-open','click');
  assert.match(library.$('library-detail').textContent,/Liquid motion graphics/);
  assert.match(library.$('library-detail').textContent,/Original subject in the source film/);
  assert.match(library.$('library-detail').textContent,/Material \/ surface reference/);
  assert.match(library.$('library-detail').textContent,/recipe geometry is not generated/);
  assert.equal(library.$('library-detail').querySelectorAll('video').length,0);
  assert.equal(library.$('library-detail').querySelectorAll('button').length,0,'Read-only library does not mutate a project');
  const queryCount=library.calls.length; await library.change('library-id','631'); await library.emit('library-open','click'); assert.equal(library.calls.length,queryCount);
  await library.change('library-search','x'.repeat(121)); await library.emit('library-find','click'); assert.equal(library.calls.length,queryCount);
  assert.match(library.$('library-status').textContent,/120/);
  assert.ok(library.calls.every(call=>call.options.credentials==='same-origin' && call.options.cache==='no-store'));
  passed('Authenticated catalog browsing, pagination, family search, empty results and actual recipe details');

  const stale=fixture({page:'library'}); await stale.settle();
  const older=stale.hold(call=>new URL(call.path,'https://studio.example').searchParams.get('q')==='brass');
  await stale.change('library-search','brass'); const searching=stale.emit('library-find','click'); await stale.settle();
  await stale.change('library-search','paper'); await stale.emit('library-find','click'); const latest=stale.$('library-results').textContent;
  older.release(); await searching; assert.equal(stale.$('library-results').textContent,latest);
  const oldDetail=stale.hold(call=>call.path==='/api/style-library/1'); await stale.change('library-id','1'); const opening=stale.emit('library-open','click'); await stale.settle();
  await stale.change('library-id','630'); await stale.emit('library-open','click'); oldDetail.release(); await opening;
  assert.match(stale.$('library-detail').textContent,/Liquid motion graphics/); assert.doesNotMatch(stale.$('library-detail').textContent,/Chased brass marquetry/);
  const changedFilter=stale.hold(call=>call.path==='/api/style-library/2'); await stale.change('library-id','2'); const pendingDetail=stale.emit('library-open','click'); await stale.settle();
  await stale.change('library-search','new filter'); changedFilter.release(); await pendingDetail; assert.equal(stale.$('library-detail').hidden,true);
  passed('Late search/detail responses cannot replace newer results or changed filters');

  const ui=fixture(); await ui.settle();
  const narration='Keep my story about the ocean.\nEnd with a hopeful thought.';
  await ui.change('s',narration); await ui.change('target-seconds','17'); await ui.emit('prepare','click'); await ui.settle();
  assert.equal(ui.$('render').disabled,false);
  await ui.change('scene-0-visual-kind','nature','change'); await ui.change('scene-0-headline','A calmer ocean');
  await choose(ui,0,630);
  assert.equal(ui.$('scene-0-style-mode').value,'reference'); assert.equal(ui.$('render').disabled,true);
  assert.equal(ui.$('s').value,narration); assert.equal(ui.$('scene-0-visual-kind').value,'nature'); assert.equal(ui.$('scene-0-headline').value,'A calmer ocean');
  assert.ok(ui.$('scene-0-style').textContent.includes('Your current scene narration'));
  assert.ok(ui.$('scene-0-style').textContent.includes('Keep my story about the ocean.'));
  assert.ok(ui.$('scene-0-style').textContent.includes(recipes.get(630).original_subject));
  await ui.emit('prepare','click'); await ui.settle();
  let submitted=lastBody(ui,'/api/projects/quote');
  assert.equal(submitted.storyboard[0].style_recipe_id,630); assert.equal(submitted.storyboard[0].style_recipe_mode,'reference');
  assert.equal(submitted.storyboard[0].headline,'A calmer ocean'); assert.equal(submitted.storyboard[0].style_review,undefined);
  assert.equal(submitted.storyboard[1].style_recipe_id,undefined); assert.equal(submitted.storyboard[1].style_recipe_mode,undefined);
  assert.match(ui.$('scene-0-style-selection').textContent,/Prepared reference/);
  await ui.change('scene-0-style-mode','palette','change'); assert.equal(ui.$('render').disabled,true);
  await ui.emit('prepare','click'); await ui.settle(); submitted=lastBody(ui,'/api/projects/quote');
  assert.equal(submitted.storyboard[0].style_recipe_mode,'palette'); assert.equal(submitted.pacing_mode,'natural'); assert.equal(submitted.target_seconds,17);
  assert.equal(submitted.script,narration); assert.equal(submitted.caption_mode,'karaoke'); assert.equal(submitted.voice_provider,'offline');
  passed('Per-scene reference default, explicit palette mode, preserved narration/subject/headline and quote invalidation');

  const firstCard=ui.$('timeline').querySelectorAll('article').find(card=>card.className==='scene-card');
  const oldUse=ui.$('scene-0-style-use');
  await firstCard.querySelectorAll('button').find(button=>button.textContent==='Move down').onclick(); await ui.settle();
  assert.equal(ui.$('render').disabled,true); assert.equal(ui.$('scene-1-style-mode').value,'palette'); assert.equal(ui.$('scene-1-headline').value,'A calmer ocean');
  const preserved=ui.$('timeline').textContent; await oldUse.onclick(); assert.equal(ui.$('timeline').textContent,preserved,'Detached picker callbacks cannot change a reordered scene');
  await ui.emit('prepare','click'); await ui.settle(); submitted=lastBody(ui,'/api/projects/quote');
  assert.equal(submitted.storyboard[0].style_recipe_id,undefined); assert.equal(submitted.storyboard[1].style_recipe_id,630); assert.equal(submitted.storyboard[1].narration,'Keep my story about the ocean.');
  await ui.emit('creator-form','submit'); await ui.settle();
  const rendered=ui.calls.find(call=>call.path==='/api/projects'&&call.body).body;
  assert.equal(rendered.storyboard[1].style_recipe_mode,'palette');
  await ui.$('list').querySelectorAll('button').find(button=>button.textContent==='Edit copy').onclick(); await ui.settle();
  assert.equal(ui.$('scene-1-style-mode').value,'palette'); assert.equal(ui.$('scene-1-headline').value,'A calmer ocean');
  assert.equal(ui.$('scene-1-visual-kind').value,'nature'); assert.equal(ui.$('target-seconds').value,'17');
  await ui.emit('prepare','click'); await ui.settle(); assert.equal(lastBody(ui,'/api/script/prepare').storyboard[1].style_recipe_id,630);
  await ui.emit('scene-1-style-clear','click'); assert.equal(ui.$('render').disabled,true); assert.equal(ui.$('scene-1-style-clear').disabled,true);
  await ui.emit('prepare','click'); await ui.settle(); submitted=lastBody(ui,'/api/projects/quote');
  assert.equal(submitted.storyboard[1].style_recipe_id,undefined); assert.equal(submitted.storyboard[1].style_recipe_mode,undefined);
  assert.equal(submitted.storyboard[1].narration,'Keep my story about the ocean.'); assert.equal(submitted.storyboard[1].headline,'A calmer ocean');
  passed('Style choices follow scene reordering and Edit copy; clearing removes both fields without changing narration');

  const reading=fixture(); await reading.settle(); await reading.change('s','An opening sentence to preserve.'); await reading.emit('prepare','click'); await reading.settle();
  await reading.emit('scene-0-style-browse','click'); await reading.settle(); let focused=0; reading.$('scene-0-style-detail').focus=()=>focused++;
  await reading.change('scene-0-style-id','1'); await reading.emit('scene-0-style-open','click'); assert.equal(focused,1,'Current successful details receive focus for keyboard and mobile discovery');
  const narrationInput=reading.$('timeline').querySelector('textarea'); narrationInput.value='The narration changed while choosing a recipe.'; narrationInput.oninput();
  assert.ok(reading.$('scene-0-style-detail').textContent.includes(narrationInput.value)); assert.ok(!reading.$('scene-0-style-detail').textContent.includes('An opening sentence to preserve.'));
  await reading.emit('scene-0-style-use','click'); await reading.emit('prepare','click'); await reading.settle();
  await reading.change('s','An entirely new complete script needs fresh scenes.');
  assert.equal(reading.$('style-reset-note').hidden,false); assert.equal(reading.$('prepare').textContent,'Rebuild scenes & clear recipes');
  const beforeRebuild=reading.calls.length; await reading.emit('quote','click'); assert.equal(reading.calls.length,beforeRebuild,'Automatic quoting cannot silently discard style selections');
  assert.match(reading.$('status').textContent,/Rebuild scenes & clear recipes/); assert.equal(reading.$('scene-0-style-mode').value,'reference');
  await reading.emit('prepare','click'); await reading.settle(); assert.equal(lastBody(reading,'/api/script/prepare').storyboard,undefined);
  assert.equal(lastBody(reading,'/api/projects/quote').storyboard[0].style_recipe_id,undefined); assert.equal(reading.$('style-reset-note').hidden,true);
  await choose(reading,0,1);
  const broken=reading.hold(call=>call.path==='/api/script/prepare'), expectedQuoteCount=reading.calls.filter(call=>call.path==='/api/projects/quote').length;
  const preparing=reading.emit('prepare','click'); await reading.settle(); const lost=preparation(lastBody(reading,'/api/script/prepare')); delete lost.scenes[0].style_recipe_id; delete lost.scenes[0].style_recipe_mode; broken.release(lost); await preparing;
  assert.match(reading.$('status').textContent,/did not preserve your scene style choices/); assert.equal(reading.$('scene-0-style-mode').value,'reference');
  assert.equal(reading.calls.filter(call=>call.path==='/api/projects/quote').length,expectedQuoteCount); assert.equal(reading.$('render').disabled,true);
  passed('Open details track current narration; scene rebuilds are explicit and lost server selections block quoting');

  const hostile='<img src=x onerror=alert(1)>', unsafe={...copy(recipes.get(1)),title:hostile,original_subject:hostile,construction:hostile,signature:hostile,source_url:'javascript:alert(1)'};
  const safe=fixture({page:'library'}); await safe.settle(); const injection=safe.hold(call=>call.path==='/api/style-library/1');
  await safe.change('library-id','1'); const loading=safe.emit('library-open','click'); await safe.settle(); injection.release(unsafe); await loading;
  assert.ok(safe.$('library-detail').textContent.includes(hostile)); assert.equal(safe.$('library-detail').querySelectorAll('img').length,0); assert.equal(safe.$('library-detail').querySelectorAll('a').length,0);
  const report={schema:'ai-reels-studio.visual-sync.v1',scene_count:2,hold_ratio:.2,warnings:[],scenes:[0,1].map((index)=>({scene:index+1,start_frame:index*120,end_frame:(index+1)*120,kind:'nature',headline:'A real scene',source:'storyboard',needs_review:false,caption_mode:'plain',timing_source:'estimated_duration',timing_precision:'estimated',style_reference:actual.receipts[index]}))};
  const receipt=V.visualSyncDisplay({status:'ready',visual_sync:report});
  assert.match(receipt.scenes[0],/Reference only; palette colors were not applied/); assert.match(receipt.scenes[1],/Palette colors applied/); assert.match(receipt.scenes[1],/recipe geometry was not applied/);
  assert.ok(receipt.scenes[1].includes('#'+actual.receipts[1].background)); assert.equal(V.visualSyncDisplay({status:'queued',visual_sync:report}),null);
  for (const changed of [{geometry_applied:true},{palette_applied:1},{mode:'reference',palette_applied:true},{mode:'palette',palette_applied:false},{mode:'reference',palette_applied:false,contrast_adjusted:true},{background:123456},{direction_status:'rendered_geometry'},{id:'630'}]) assert.equal(V.styleReference({...actual.receipts[1],...changed}),null);
  const bad=V.visualSyncDisplay({status:'ready',visual_sync:{...report,scenes:[{...report.scenes[0],style_reference:{...actual.receipts[0],geometry_applied:true}},report.scenes[1]]}});
  assert.match(bad.scenes[0],/receipt is unavailable or inconsistent/);
  passed('Untrusted text stays text; completed receipt shows actual palette evidence without invented geometry');

  const viewer=fixture({page:'library',permissions:['read']}); await viewer.settle(); await viewer.change('library-id','1'); await viewer.emit('library-open','click');
  assert.match(viewer.$('role-note').textContent,/Viewer role can browse/); assert.match(viewer.$('library-detail').textContent,/Chased brass marquetry/);
  assert.equal(viewer.calls.filter(call=>call.body).length,0);
  const readOnly=fixture({permissions:['read'],projects:ui.jobs}); await readOnly.settle(); await readOnly.emit('prepare','click');
  await readOnly.$('list').querySelectorAll('button').find(button=>button.textContent==='Edit copy').onclick();
  assert.equal(readOnly.$('editing-controls').disabled,true); assert.equal(readOnly.calls.filter(call=>call.path==='/api/script/prepare').length,0);
  const workspace=fixture({page:'library'}); await workspace.settle();
  const pending=workspace.hold(call=>call.path==='/api/style-library/1'); await workspace.change('library-id','1'); const openingOld=workspace.emit('library-open','click'); await workspace.settle();
  workspace.fail(call=>call.path.startsWith('/api/style-library?'),409,{code:'workspace_changed',error:'Workspace selection changed.'});
  await workspace.emit('library-find','click'); pending.release(); await openingOld;
  assert.equal(workspace.$('reload-notice').hidden,false); assert.equal(workspace.$('library-find').disabled,true); assert.equal(workspace.$('library-open').disabled,true);
  const requests=workspace.calls.length; await workspace.emit('library-open','click'); await workspace.emit('library-find','click'); assert.equal(workspace.calls.length,requests);
  ui.fail(call=>call.path.startsWith('/api/style-library?'),409,{code:'workspace_changed',error:'Workspace selection changed.'}); await ui.emit('scene-0-style-browse','click'); await ui.settle();
  assert.equal(ui.$('reload-notice').hidden,false); assert.equal(ui.$('editing-controls').disabled,true); assert.equal(ui.$('render').disabled,true);
  const prior=ui.calls.length; await ui.emit('prepare','click'); assert.equal(ui.calls.length,prior);
  const signedOut=fixture({page:'library'}); await signedOut.settle(); signedOut.fail(call=>call.path==='/api/style-library/1',401,{error:'Sign in required.'}); await signedOut.change('library-id','1'); await signedOut.emit('library-open','click'); assert.equal(signedOut.navigations.at(-1),'/login.html');
  passed('Viewers can browse, editing remains permission-bound, and stale workspaces / expired sessions stop requests');

  for (const filename of ['index.html','studio.html']) {
    const source=fs.readFileSync(filename,'utf8'); assert.match(source,/<a[^>]*href="\/style-library"/); assert.doesNotMatch(source,/<a[^>]*href="\/style-library"[^>]*target=/);
  }
  console.log(groups + ' Style Library UI contract groups passed. No browser rendering or external media execution was used.');
})().catch(error=>{console.error(error);process.exitCode=1;});
