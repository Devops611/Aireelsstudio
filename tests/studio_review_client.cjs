'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const V = require('../video-duration.js');
const clone = value => JSON.parse(JSON.stringify(value));
const source = fs.readFileSync('tests/video_duration_client.cjs','utf8').split('\n(async()=>{')[0];
const context = {require,console,process,setImmediate,setTimeout,clearTimeout,AbortController,URL};
vm.runInNewContext(source+'\nglobalThis.reviewHarness={creatorFixture};',context,{filename:'studio-review-harness'});
const {creatorFixture} = context.reviewHarness;
const project = {id:'e'.repeat(32),title:'Complete story',status:'ready',target_seconds:17,pacing_mode:'exact',
  style:'cinematic',scenes:['Choose your model.','Listen to your story.'],
  storyboard:[{visual_kind:'model',headline:'Your model',style_recipe_id:603,style_recipe_mode:'reference'},
              {visual_kind:'voice',headline:'Your story'}],actual_durations:[1,1.5],actual_frames:75};
const board = project.scenes.map((narration,index)=>({...project.storyboard[index],narration}));
const body = V.projectBody({title:project.title,script:project.scenes.join('\n'),style:'cinematic',target_seconds:17,pacing_mode:'exact'},board,V.DEFAULTS);
assert.equal(V.renderMatches(project,body),true);
assert.equal(V.renderMatches(project,{...body,title:'Only a new title'}),true);
for (const mutate of [
  copy=>{copy.storyboard[0].narration='Another model.';copy.script=copy.storyboard.map(scene=>scene.narration).join('\n');},
  copy=>{copy.storyboard[0].headline='Changed direction';},
  copy=>{copy.storyboard[0].visual_kind='nature';},
  copy=>{copy.storyboard[0].style_recipe_mode='palette';},
  copy=>{copy.storyboard[0].duration=1;},
  copy=>{copy.speed=10;}, copy=>{copy.music=false;}, copy=>{copy.voice_volume=0;},
  copy=>{copy.caption_mode='off';}, copy=>{copy.target_seconds=30;},
  copy=>{copy.pacing_mode='natural';}, copy=>{copy.reference_style='a'.repeat(32);},
]) {const changed=clone(body);mutate(changed);assert.equal(V.renderMatches(project,changed),false,JSON.stringify(changed));}
assert.equal(V.renderMatches({...project,scenes:[...project.scenes].reverse()},body),false);
assert.equal(V.renderMatches({...project,status:'rendering'},body),false);
assert.deepEqual(V.renderChapters(project),[{scene:1,start:0,seconds:1},{scene:2,start:1,seconds:1.5}]);
for(const patch of [{actual_durations:[1,NaN]},{actual_durations:[1,.01]},{actual_durations:[120,121]},
  {actual_frames:74},{actual_frames:true},{actual_durations:[1]},{actual_durations:[0,1]}]) assert.deepEqual(V.renderChapters({...project,...patch}),[]);
console.log('PASS Completed preview binding compares media settings and strict measured frame chapters');

const settings={voice_provider:'offline',alignment:'native',caption_mode:'karaoke',voice_volume:0,music_volume:0,music:true,sfx:true};
let review=V.productionReview({current:true,ready:true,scenes:board,fit:{status:'likely_overflow'},settings,message:'Current quote'});
assert.match(review.checks.find(row=>row.key==='voice').detail,/All output sound is muted/);
assert.match(review.checks.find(row=>row.key==='captions').detail,/plain captions/);
assert.match(review.checks.find(row=>row.key==='timing').detail,/exceeds/);
assert.match(review.checks.find(row=>row.key==='styles').detail,/1 reference-only/);
assert.match(review.note,/do not certify/);
review=V.productionReview({current:false,ready:false,scenes:board,fit:{status:'likely_overflow'},settings:{...settings,voice_volume:1,caption_mode:'off'}});
assert.equal(review.status,'action');assert.doesNotMatch(review.checks.find(row=>row.key==='timing').detail,/exceeds/);
assert.match(review.checks.find(row=>row.key==='captions').detail,/SRT remains available/);
console.log('PASS Production checks identify mute, estimates, caption fallback and reference scope without a quality score');

(async()=>{
  const ui=creatorFixture({projects:[project]});await ui.settle();
  const edit=ui.$('list').querySelectorAll('button').find(button=>button.textContent==='Edit copy');
  edit.onclick();await ui.settle();
  ui.$('v').duration=2.5;ui.$('v').currentTime=0;
  assert.match(ui.$('preview-binding').textContent,/matches the current media settings/);
  const links=ui.$('timeline-tracks').querySelectorAll('button');assert.equal(links.length,2);
  links[1].onclick();assert.equal(ui.$('v').currentTime,1);
  await ui.change('scene-0-visual-kind','nature','change');
  assert.match(ui.$('preview-binding').textContent,/changes are not shown/);
  ui.$('v').currentTime=0;links[1].onclick();assert.equal(ui.$('v').currentTime,0);
  ui.$('render-chapters').querySelectorAll('button')[1].onclick();assert.equal(ui.$('v').currentTime,1);
  await ui.change('voice_volume',0);await ui.change('music_volume',0);
  assert.match(ui.$('studio-checks').textContent,/All output sound is muted/);
  assert.equal(ui.$('render').disabled,true);
  assert.match(ui.$('studio-review-state').textContent,/preparation/);
  assert.equal(ui.calls.filter(call=>call.path==='/api/projects' && call.body).length,0);
  console.log('PASS Actual Creator script separates edited planning map from immutable rendered-video chapters');
  const viewer=creatorFixture({permissions:['read'],projects:[project]});await viewer.settle();
  assert.equal(viewer.$('editing-controls').disabled,true);assert.equal(viewer.$('render').disabled,true);
  assert.doesNotMatch(viewer.$('studio-review-state').textContent,/Ready to queue/);
  console.log('PASS Production checks preserve Viewer restrictions and never queue a render');
  console.log('4 professional studio review groups passed. Controlled DOM, not browser pixel QA.');
})().catch(error=>{console.error(error);process.exitCode=1;});
