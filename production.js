/* Batch duration controls. The server creates and reserves every actual job. */
(() => {
  'use strict';
  const V = typeof module !== 'undefined' && module.exports ? require('./video-duration.js') : window.StudioVideo;
  const M = typeof module !== 'undefined' && module.exports ? require('./model-route.js') : window.StudioModels;
  function batchInput(raw,limits = V.DEFAULTS) {
    const duration = V.target(raw.target_seconds,limits), count = Number(raw.count);
    if (raw.count === '' || !Number.isInteger(count) || count < 1 || count > 8) throw new Error('Choose between 1 and 8 video variations.');
    const topic = String(raw.topic || '').trim(), audience = String(raw.audience || '').trim();
    if (!topic || V.characters(topic) > 150) throw new Error('Use a topic of 1–150 characters.');
    if (V.characters(audience) > 100) throw new Error('Describe the audience in 100 characters or fewer.');
    if (!['en','bn'].includes(raw.language) || !['template','ai','connection'].includes(raw.provider) || !['auto','cinematic','minimal','neon','bold'].includes(raw.style)) throw new Error('Choose supported Director, language and style settings.');
    const result = {topic,audience,count,language:raw.language,provider:raw.provider,style:raw.style,pacing_mode:V.pacingMode(raw.pacing_mode),
      reference_style:raw.reference_style || '',duration,target_seconds:duration};
    if (raw.provider === 'connection') {
      for (const key of ['model_route_revision','model_connection_revision']) {
        if (typeof raw[key] !== 'number' || !Number.isSafeInteger(raw[key]) || raw[key] < 1) throw new Error('Refresh workspace model settings before planning a batch.');
        result[key] = raw[key];
      }
    }
    return result;
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {batchInput};
  if (typeof document === 'undefined') return;
  const $ = id => document.getElementById(id), node = (tag,text,cls) => { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; if (cls) value.className = cls; return value; };
  const state = {context:null,caps:null,busy:false,refreshing:false,blocked:false,jobs:[],modelRoute:null,modelLoading:false,modelError:''};
  const canEdit = () => !!state.context?.permissions?.includes('content.write');
  function status(text,error=false) { $('status').textContent = String(text || '').slice(0,1000); $('status').className = 'status ' + (error ? 'error' : 'success'); $('status').setAttribute('role',error ? 'alert' : 'status'); }
  async function api(path,body,timeoutMs=30000) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(),timeoutMs);
    try {
      const response = await fetch(path,{method:body === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',headers:body === undefined ? {} : {'Content-Type':'application/json'},body:body === undefined ? undefined : JSON.stringify(body),signal:controller.signal});
      const result = await response.json();
      if (!response.ok) {
        if (response.status === 401) location.assign('/login.html');
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; $('reload-notice').hidden = false; }
        throw new Error(result.error || 'The production request could not be completed.');
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('Batch planning timed out. Provider inference may already have run or consumed usage, and the original request may still finish. Refresh the job list before deciding to submit another batch; no automatic retry was sent.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  function modelSelection() {
    if (M) return M.selection(state.modelRoute,$('provider').value);
    if ($('provider').value !== 'template') throw new Error('Model controls did not load. Reload, or choose Offline template.');
    return {provider:'template',payload:{provider:'template'},timeout_seconds:30,label:'Offline template'};
  }
  function modelStatus() {
    if (!M) { $('model-route-status').textContent = 'Offline template is available. Reload to load workspace model controls.'; return; }
    for (const option of $('provider').options) {
      if (option.value === 'connection') option.disabled = !!M.connectionIssue(state.modelRoute);
      if (option.value === 'ai') { option.disabled = !state.modelRoute?.server_default_available; option.hidden = option.disabled; }
    }
    $('model-route-status').textContent = state.modelLoading ? 'Refreshing saved model settings…' : state.modelError || M.describe(state.modelRoute);
    $('refresh-models').disabled = state.busy || state.modelLoading || state.blocked;
  }
  async function refreshModels() {
    if (!M || state.modelLoading || state.blocked) return;
    state.modelLoading = true; modelStatus();
    try { state.modelRoute = M.route(await api('/api/models/route')); state.modelError = ''; }
    catch (error) { state.modelRoute = null; state.modelError = error.message + ' Offline template is still available.'; }
    finally { state.modelLoading = false; modelStatus(); update(); }
  }
  function input() {
    if (!state.caps) throw new Error('Wait for the server video capabilities to load.');
    const result = batchInput({topic:$('topic').value,audience:$('audience').value,count:$('count').value,language:$('language').value,...modelSelection().payload,style:$('style').value,reference_style:$('ref').value,target_seconds:$('target-seconds').value,pacing_mode:$('pacing-mode').value},state.caps);
    if (!state.caps.pacing_modes.includes(result.pacing_mode)) throw new Error('This server does not support the selected pacing mode. Reload production.');
    return result;
  }
  function update() {
    let value = null,error = '';
    try { value = input(); } catch (problem) { error = problem.message; }
    const unavailable = state.busy || state.blocked || !state.caps || !canEdit();
    $('batch-fields').disabled = unavailable; $('queue-batch').disabled = unavailable || !value;
    $('refresh-jobs').disabled = state.busy || state.refreshing || state.blocked;
    const mode = V.pacingMode($('pacing-mode').value);
    $('target-label').textContent = V.targetLabel(mode); $('pacing-help').textContent = V.pacingHelp(mode);
    $('batch-summary').textContent = value ? value.count + ' video' + (value.count === 1 ? '' : 's') + ' · ' + V.durationLabel(value.target_seconds) + (mode === 'natural' ? ' maximum each' : ' exactly each') : 'Choose valid batch settings';
    $('batch-gate').textContent = state.busy ? 'The server is planning or updating this batch. Please wait…' : state.blocked ? 'Reload to use the newly selected workspace.' : !canEdit() && state.context ? 'Your role can view batch jobs. An Editor, Admin or Owner can queue production.' : error || (mode === 'natural' ? 'Each variation can finish earlier than the selected ' + value.target_seconds + '-second maximum. Complete narration and scene minimums are preserved.' : 'Every generated render fills the selected ' + value.target_seconds + '-second target. Short narration leaves added visual holds.');
    for (const button of $('jobs').querySelectorAll('button')) button.disabled = unavailable;
    modelStatus();
  }
  function renderJobs() {
    $('jobs').replaceChildren();
    for (const project of state.jobs.filter(item => item.batch_id)) {
      const card = node('article',undefined,'job-card'), heading = node('div',undefined,'row spread');
      heading.append(node('span',project.status,'badge ' + project.status),node('small','Batch ' + String(project.batch_id).slice(0,8)));
      card.append(heading,node('h3',project.title || 'Untitled variation'),node('small',project.target_seconds ? V.durationLabel(project.target_seconds) + (project.pacing_mode === 'natural' ? ' maximum · Natural narration' : ' · Exact length') : 'Legacy / automatic duration'));
      if (typeof project.progress === 'number' && Number.isFinite(project.progress)) { const progress = node('progress'); progress.max = 100; progress.value = project.progress; progress.setAttribute('aria-label','Worker progress for ' + (project.title || 'variation')); card.append(progress); }
      if (project.error) card.append(node('p',project.error,'danger'));
      const measured = V.measuredText(project); if (measured) card.append(node('p',measured,'mini-note'));
      if (M && project.model_source) card.append(node('p','Planned with ' + M.sourceLabel(project),'mini-note'));
      const actions = node('div',undefined,'row actions');
      if (project.status === 'ready' && /^[a-f0-9]{32}$/.test(project.id)) {
        for (const [file,label] of [['video.mp4','Download MP4'],['captions.srt','Captions SRT'],['scene-manifest.json','Scene JSON'],['project.json','Metadata JSON']]) { const link = node('a',label,'btn'); link.href = '/projects/' + project.id + '/' + file; link.download = file; actions.append(link); }
        const publishing = project.publishing || {}, tags = Array.isArray(publishing.hashtags) ? publishing.hashtags.join(' ') : typeof publishing.hashtags === 'string' ? publishing.hashtags : '';
        if (publishing.description || tags) card.append(node('p',[publishing.description || '',tags].filter(Boolean).join('\n'),'caption'));
      }
      if (project.status === 'failed' && canEdit()) {
        const retry = node('button','Retry render'); retry.type = 'button'; retry.onclick = () => run(async () => { await api('/api/retry',{id:project.id}); await refreshJobs(); status('Render retry queued with its saved video target.'); }); actions.append(retry);
        card.append(node('p','Retry keeps the original script, pacing and limit. To change a narration-fit failure, edit a copy.','mini-note'));
      }
      if (canEdit() && /^[a-f0-9]{32}$/.test(project.id)) { const edit = node('a','Edit copy','btn'); edit.href = '/creator?edit=' + project.id; actions.append(edit); }
      card.append(actions); $('jobs').append(card);
    }
    if (!state.jobs.some(project => project.batch_id)) $('jobs').append(node('p','Your batch jobs will appear here after planning and reservation succeed. Progress comes from the render worker.','batch-empty'));
    update();
  }
  async function refreshJobs() {
    if (state.refreshing) return;
    state.refreshing = true;
    try { state.jobs = await api('/api/projects'); renderJobs(); }
    finally { state.refreshing = false; update(); }
  }
  async function run(operation) {
    if (state.busy || state.blocked || !canEdit()) return;
    state.busy = true; update();
    try { await operation(); } catch (error) { status(error.message,true); }
    finally { state.busy = false; update(); }
  }
  async function initialize() {
    try {
      if (!V) throw new Error('The video controls did not load. Reload this page.');
      state.context = await window.studioWorkspace.ready;
      $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('role-note').textContent = canEdit() ? 'You can plan and render batches.' : 'You can view and download batch outputs.';
      state.caps = V.capabilities(await api('/api/video/capabilities'));
      $('pacing-mode').value = state.caps.default_pacing_mode;
      for (const option of $('pacing-mode').options) option.disabled = !state.caps.pacing_modes.includes(option.value);
      $('target-seconds').min = state.caps.min_duration_seconds; $('target-seconds').max = state.caps.max_duration_seconds;
      $('target-seconds').value = state.caps.default_duration_seconds; $('duration-preset').value = String(state.caps.default_duration_seconds);
      const results = await Promise.allSettled([api('/api/styles'),refreshJobs(),M ? refreshModels() : Promise.resolve()]);
      if (results[0].status === 'fulfilled') for (const style of results[0].value) { const option = node('option',style.name); option.value = style.id; $('ref').append(option); }
      else $('style-note').textContent = 'Saved reference styles could not be loaded: ' + results[0].reason.message;
      if (results[1].status === 'rejected') status(results[1].reason.message,true);
    } catch (error) { status(error.message,true); }
    finally { update(); }
  }
  $('form').addEventListener('input',update);
  $('form').addEventListener('change',update);
  $('target-seconds').addEventListener('input',() => { const value = $('target-seconds').value; $('duration-preset').value = ['15','30','60','120','180','240'].includes(value) ? value : 'custom'; update(); });
  $('duration-preset').onchange = () => { if ($('duration-preset').value !== 'custom') $('target-seconds').value = $('duration-preset').value; else $('target-seconds').focus(); update(); };
  $('form').onsubmit = event => { event.preventDefault(); run(async () => {
    const selected = modelSelection(), body = input(); status('Planning ' + body.count + ' video variations with ' + selected.label + ' at ' + body.target_seconds + ' seconds each…');
    const result = await api('/api/batch',body,M ? M.timeoutMs(selected,body.count) : body.count * 30000 + 15000); await refreshJobs();
    status('Queued ' + result.jobs.length + ' videos. Each render carries the selected ' + body.target_seconds + '-second ' + (body.pacing_mode === 'natural' ? 'maximum with natural narration.' : 'target with exact length.') + ' Planning used the model snapshot selected when this batch started.');
  }); };
  $('refresh-models').onclick = () => { if (!state.busy) refreshModels(); };
  $('refresh-jobs').onclick = () => { if (!state.caps) initialize(); else refreshJobs().catch(error => status(error.message,true)); };
  setInterval(() => { if (!document.hidden && !state.busy && !state.blocked && state.caps) refreshJobs().catch(error => status(error.message,true)); },5000);
  initialize();
})();
