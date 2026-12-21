'use strict';
// Real UI scripts with the existing small DOM double. This verifies metadata,
// invalidation and text rendering; it does not claim browser layout inspection.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const V = require('../video-duration.js');
const harnessSource = fs.readFileSync('tests/video_duration_client.cjs','utf8').split('\n(async()=>{')[0];
const harnessContext = {require,console,process,setImmediate,setTimeout,clearTimeout,AbortController,URL};
vm.runInNewContext(harnessSource + '\nglobalThis.visualHarness = {environment,dom};',harnessContext,{filename:'visual-client-harness'});
const {environment} = harnessContext.visualHarness;
const copy = value => JSON.parse(JSON.stringify(value));
const response = data => ({ok:true,status:200,json:async()=>data});
const CAPS = {...V.DEFAULTS,pacing_modes:['exact','natural'],default_pacing_mode:'natural'};

function preparation(body) {
  const scenes = body.storyboard?.length ? copy(body.storyboard) : [{narration:body.script,duration:0,transition:'fade',visual:'orbit',visual_kind:'auto',headline:''}];
  for (const scene of scenes) scene.visual_review = {kind:scene.visual_kind === 'auto' ? 'model' : scene.visual_kind,headline:scene.headline || 'Choose your model',source:scene.visual_kind === 'auto' ? 'keyword' : 'storyboard',matched_terms:['model'],needs_review:scene.visual_kind === 'auto'};
  const output = body.pacing_mode === 'natural' ? 4 : body.target_seconds;
  return {target_seconds:body.target_seconds,pacing_mode:body.pacing_mode,scenes,estimated_speech_seconds:3,warnings:['Visual suggestions need review.'],fit_report:{basis:'heuristic',pacing_mode:body.pacing_mode,target_seconds:body.target_seconds,status:body.pacing_mode === 'natural' ? 'within_estimate' : 'substantial_holds',estimated_speech_seconds:3,estimated_required_seconds:4,estimated_output_seconds:output,estimated_added_hold_seconds:output-3,suggested_target_seconds:4,scenes:[{scene:1,estimated_speech_seconds:3,minimum_seconds:0,estimated_required_seconds:4,estimated_output_seconds:output,estimated_added_hold_seconds:output-3}]}};
}

function fixture() {
  const calls = [], jobs = [];
  let delayedQuote;
  const ui = environment('creator.js','index.html',async(path,options={}) => {
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({path,body,headers:options.headers});
    if (path === '/api/video/capabilities') return response(CAPS);
    if (path === '/api/styles') return response([]);
    if (path === '/api/billing') return response({available:1000});
    if (path === '/api/projects' && !body) return response(copy(jobs));
    if (path === '/api/script/prepare') return response(preparation(body));
    if (path === '/api/projects/quote') {
      const result = response({credits:body.storyboard.length,scenes:body.storyboard.length,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode});
      if (delayedQuote) { const wait=delayedQuote; delayedQuote=null; return wait(result); }
      return result;
    }
    if (path === '/api/projects' && body) {
      const project = {...copy(body),id:'e'.repeat(32),scenes:body.storyboard.map(scene=>scene.narration),status:'queued'};
      jobs.push(project); return response(project);
    }
    throw new Error('Unexpected visual test request '+path);
  });
  return {...ui,calls,jobs,holdQuote(fn){delayedQuote=fn;}};
}

(async()=>{
  const authored = [{narration:'Choose a model for your story.',duration:0,transition:'fade',visual:'orbit',visual_kind:'model',headline:'Your model, your story',visual_review:{kind:'video',source:'keyword',needs_review:true}}];
  const prepared = V.preparationBody(authored[0].narration,17,authored,'fade',V.DEFAULTS,'natural');
  const project = V.projectBody({script:authored[0].narration,target_seconds:17,pacing_mode:'natural'},prepared.storyboard);
  assert.equal(project.storyboard[0].visual_kind,'model');
  assert.equal(project.storyboard[0].headline,'Your model, your story');
  assert.equal(project.storyboard[0].visual_review,undefined,'A suggestion receipt is not sent back as authority');
  assert.throws(()=>V.scenes([{...authored[0],headline:'x'.repeat(73)}],17),/72/);
  assert.throws(()=>V.scenes([{...authored[0],headline:'line\nline'}],17),/control/);
  assert.throws(()=>V.scenes([{...authored[0],visual_kind:'photorealistic-anything'}],17),/supported visual subject/);
  assert.match(V.visualReviewText({kind:'cube3d',headline:'Model choices',source:'legacy3d',needs_review:true}),/Legacy geometry is selected/);
  const gate=V.requestState(),ticket=gate.begin(project);
  assert.equal(gate.accept(ticket,{...project,storyboard:[{...project.storyboard[0],headline:'Changed heading'}]},{credits:1}),false);
  assert.equal(gate.accept(ticket,project,{credits:1}),true);
  assert.equal(gate.read({...project,storyboard:[{...project.storyboard[0],visual_kind:'nature'}]}),null);
  console.log('PASS Visual metadata survives canonical preparation/project payloads and changes invalidate quotes');

  const ui=fixture();await ui.settle();
  assert.equal(ui.$('pacing-mode').value,'natural','A new Creator uses the server’s recommended natural default');
  await ui.change('s','Choose a model for your story.');await ui.change('target-seconds','17');await ui.emit('prepare','click');await ui.settle();
  assert.equal(ui.$('scene-0-visual-kind').value,'auto');
  assert.match(ui.$('timeline').textContent,/Keyword suggestion/);
  await ui.change('scene-0-visual-kind','model','change');await ui.change('scene-0-headline','Your model, your story');
  assert.equal(ui.$('render').disabled,true);assert.match(ui.$('timeline').textContent,/Prepare this scene again/);
  await ui.emit('prepare','click');await ui.settle();
  let quote=ui.calls.filter(call=>call.path==='/api/projects/quote').at(-1);
  assert.equal(quote.body.storyboard[0].visual_kind,'model');assert.equal(quote.body.storyboard[0].headline,'Your model, your story');
  assert.equal(quote.body.storyboard[0].visual_review,undefined);assert.match(ui.$('timeline').textContent,/Selected in storyboard/);
  let release;ui.holdQuote(value=>new Promise(resolve=>{release=()=>resolve(value);}));
  const pending=ui.emit('quote','click');await ui.settle();await ui.change('scene-0-headline','A newer headline');release();await pending;await ui.settle();
  assert.equal(ui.$('render').disabled,true);assert.match(ui.$('status').textContent,/Settings changed/);
  await ui.emit('prepare','click');await ui.settle();await ui.emit('creator-form','submit');await ui.settle();
  const submitted=ui.calls.find(call=>call.path==='/api/projects'&&call.body);
  assert.equal(submitted.body.storyboard[0].headline,'A newer headline');assert.equal(submitted.body.storyboard[0].visual_kind,'model');
  assert.equal(submitted.body.script,'Choose a model for your story.');
  console.log('PASS Creator edits, pending-quote rejection, and actual render submission preserve visual direction');

  const payload='<img src=x onerror=alert(1)>';
  const report={schema:'ai-reels-studio.visual-sync.v1',scene_count:1,hold_ratio:.2,warnings:[payload],scenes:[{scene:1,start_frame:0,end_frame:120,narration_start_frame:0,narration_end_frame:96,kind:'model',headline:payload,source:'keyword',needs_review:true,caption_mode:'plain',timing_source:'estimated_duration',timing_precision:'estimated',caption_segments:[{start:0,end:3.2,text:'Choose a model for your story.'}]}]};
  Object.assign(ui.jobs[0],{status:'ready',duration:4,narration_seconds:3.2,added_hold_seconds:.8,actual_durations:[4],scene_timing:[{scene:1,duration:4,narration_seconds:3.2,added_hold_seconds:.8}],visual_sync:report});
  await ui.emit('refresh-projects','click');await ui.settle();
  assert.equal(ui.$('visual-summary').hidden,false);assert.match(ui.$('visual-summary').textContent,/estimated phrase timing/);assert.match(ui.$('visual-summary').textContent,/Plain captions/);
  assert.ok(ui.$('visual-summary').textContent.includes(payload));assert.equal(ui.$('visual-summary').querySelectorAll('img').length,0);
  const edit=ui.$('list').querySelectorAll('button').find(button=>button.textContent==='Edit copy');await edit.onclick();
  assert.equal(ui.$('scene-0-headline').value,'A newer headline');assert.equal(ui.$('scene-0-visual-kind').value,'model');assert.equal(ui.$('pacing-mode').value,'natural');
  assert.equal(V.visualSyncDisplay({status:'ready',visual_sync:{...report,hold_ratio:NaN}}),null);
  assert.equal(V.visualSyncDisplay({status:'queued',visual_sync:report}),null);
  const exact=V.visualSyncDisplay({status:'ready',visual_sync:{...report,scenes:[{...report.scenes[0],caption_mode:'karaoke',timing_source:'edge_word_boundary',timing_precision:'word'}]}});
  assert.match(exact.scenes[0],/word timestamps/);assert.doesNotMatch(exact.scenes[0],/estimated phrase timing/);
  console.log('PASS Completed preview reports distinguish timing precision, keep copied metadata, and render untrusted text without HTML');
  console.log('3 v2.5 visual UI contract groups passed. No browser rendering or external provider calls were used.');
})().catch(error=>{console.error(error);process.exitCode=1;});
