/* Publishing composition, fresh preflight approval and revision-checked drafts. */
(() => {
  'use strict';
  function stable(value) {
    if (Array.isArray(value)) return '[' + value.map(stable).join(',') + ']';
    if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + stable(value[key])).join(',') + '}';
    return JSON.stringify(value);
  }
  function approvalGate(now = () => Date.now()) {
    let review = null;
    return {
      invalidate() { review = null; },
      accept(fingerprint, report) {
        review = {fingerprint, time: now(), ready: report?.ready === true && Array.isArray(report.platforms) && report.platforms.length > 0 && report.platforms.every(item => item.ready === true)};
      },
      ready(fingerprint) { return !!(review?.ready && review.fingerprint === fingerprint && now() - review.time < 300000); },
      reviewed(fingerprint) { return !!(review && review.fingerprint === fingerprint); }
    };
  }
  function audienceBoolean(value) {
    if (value === 'yes') return true;
    if (value === 'no') return false;
    return undefined;
  }
  function scheduledTimestamp(value, now = Date.now()) {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value || '')) throw new Error('Choose a complete local date and time.');
    const parts = value.split(/[-T:]/).map(Number);
    const date = new Date(parts[0], parts[1] - 1, parts[2], parts[3], parts[4]);
    if (date.getFullYear() !== parts[0] || date.getMonth() !== parts[1] - 1 || date.getDate() !== parts[2] || date.getHours() !== parts[3] || date.getMinutes() !== parts[4]) throw new Error('This local time does not exist. Choose another time.');
    const seconds = Math.floor(date.getTime() / 1000);
    if (!Number.isFinite(seconds) || seconds <= Math.floor(now / 1000) || seconds > Math.floor(now / 1000) + 90 * 86400) throw new Error('Schedule a future time within the next 90 days.');
    return seconds;
  }
  function safeReviewUrl(provider, value) {
    if (typeof value !== 'string' || value.length > 2048 || /[\x00-\x20\x7f\\]/.test(value)) return null;
    try {
      const url = new URL(value);
      const hosts = {youtube: ['www.youtube.com'], facebook: ['www.facebook.com', 'facebook.com'], instagram: ['www.instagram.com', 'instagram.com'], linkedin: ['www.linkedin.com']};
      if (url.protocol !== 'https:' || url.username || url.password || (url.port && url.port !== '443') || url.hash || !hosts[provider]?.includes(url.hostname)) return null;
      const valid = provider === 'youtube' ? url.pathname === '/watch' && /^[A-Za-z0-9_-]{11}$/.test(url.searchParams.get('v') || '')
        : provider === 'facebook' ? /^\/reel\/\d+\/?$/.test(url.pathname)
        : provider === 'instagram' ? /^\/(?:reel|p|tv)\/[A-Za-z0-9_-]+\/?$/.test(url.pathname)
        : /^\/feed\/update\/urn:li:(?:ugcPost|share):\d+\/?$/.test(url.pathname);
      return valid ? url.href : null;
    } catch (_) { return null; }
  }
  function requestKeys(random, digest, storage = null, storageName = 'studio-publish-requests') {
    const memory = new Map();
    const forgotten = new Set();
    const get = async payload => {
      const fingerprint = stable(payload);
      if (memory.has(fingerprint)) return memory.get(fingerprint);
      let records = {}, hashed = null;
      try {
        if (storage && digest) { hashed = await digest(fingerprint); records = JSON.parse(storage.getItem(storageName) || '{}'); if (!records || typeof records !== 'object' || Array.isArray(records)) records = {}; }
      } catch (_) { records = {}; }
      const previous = !forgotten.has(fingerprint) && hashed && records[hashed];
      const key = typeof previous === 'string' && /^[A-Za-z0-9_.:-]{8,160}$/.test(previous) ? previous : random();
      memory.set(fingerprint, key);
      if (hashed) {
        records[hashed] = key;
        const entries = Object.entries(records).slice(-30);
        try { storage.setItem(storageName, JSON.stringify(Object.fromEntries(entries))); } catch (_) { /* Memory still protects retries in this tab. */ }
      }
      return key;
    };
    get.forget = async payload => {
      const fingerprint = stable(payload); memory.delete(fingerprint); forgotten.add(fingerprint);
      try {
        if (storage && digest) {
          const hashed = await digest(fingerprint), records = JSON.parse(storage.getItem(storageName) || '{}');
          if (records && typeof records === 'object' && !Array.isArray(records)) { delete records[hashed]; storage.setItem(storageName,JSON.stringify(records)); }
        }
      } catch (_) { /* A confirmed request can still start anew in this tab. */ }
    };
    return get;
  }
  const core = {stable, approvalGate, audienceBoolean, scheduledTimestamp, safeReviewUrl, requestKeys};
  if (typeof module !== 'undefined' && module.exports) module.exports = core;
  if (typeof document === 'undefined') return;

  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
  const names = {youtube:'YouTube',facebook:'Facebook Reels',instagram:'Instagram Reels',linkedin:'LinkedIn',tiktok:'TikTok',twitter:'X / Twitter'};
  const statuses = {draft:'Draft',queued:'Queued',uploading:'Uploading',processing:'Processing',published:'Published',uploaded_private:'Uploaded · private',failed:'Failed',review:'Needs review',cancelled:'Cancelled'};
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'your browser timezone';
  const formatTime = value => new Date(Number(value) * 1000).toLocaleString(undefined, {dateStyle:'medium',timeStyle:'short'}) + ' · ' + zone;
  const state = {context:null, capabilities:[], projects:[], targets:[], jobs:[], refs:new Map(), busy:false, historyBusy:false, loading:true, blocked:false, editing:null};
  const gate = approvalGate();
  let keyFor = null;
  const can = permission => !!state.context?.permissions?.includes(permission);
  function status(message, error = false) {
    $('status').textContent = String(message || '').slice(0, 1000);
    $('status').className = 'status ' + (error ? 'error' : 'success');
    $('status').setAttribute('role', error ? 'alert' : 'status');
  }
  async function api(path, data, extraHeaders = {}) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(path, {method:data === undefined ? 'GET' : 'POST', credentials:'same-origin', cache:'no-store',
        headers:{...(data === undefined ? {} : {'Content-Type':'application/json'}), ...extraHeaders}, body:data === undefined ? undefined : JSON.stringify(data), signal:controller.signal});
      const result = await response.json();
      if (!response.ok) {
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; $('reload-notice').hidden = false; }
        if (response.status === 401) location.assign('/login.html');
        throw new Error(result.error || 'The request could not be completed.');
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The request timed out. Refresh history before retrying. Identical create requests keep the same request key.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  function selected() { return state.capabilities.filter(cap => state.refs.get(cap.provider)?.on.checked).map(cap => cap.provider); }
  function rawMetadata(provider) {
    const refs = state.refs.get(provider), result = {title:refs.title.value, description:refs.description.value, hashtags:refs.hashtags.value, visibility:refs.visibility.value};
    if (provider === 'youtube') {
      for (const key of ['made_for_kids','contains_synthetic_media']) { const value = audienceBoolean(refs[key].value); if (value !== undefined) result[key] = value; }
    }
    if (provider === 'facebook' || provider === 'instagram') result.is_ai_generated = refs.is_ai_generated.checked;
    if (provider === 'instagram') result.share_to_feed = refs.share_to_feed.checked;
    return result;
  }
  function formPayload(mode = $('mode').value) {
    const project = $('project').value, providers = selected();
    if (!project) throw new Error('Choose a completed video first.');
    if (!providers.length) throw new Error('Choose at least one platform.');
    const metadata = {}, targets = {};
    for (const provider of providers) { metadata[provider] = rawMetadata(provider); const target = state.refs.get(provider).target.value; if (target) targets[provider] = target; }
    return {project,providers,metadata,targets,mode,due:mode === 'schedule' ? scheduledTimestamp($('due').value) : 0};
  }
  function fingerprint(payload) { return stable({payload,editing:state.editing ? {id:state.editing.id,revision:state.editing.revision,status:state.editing.status} : null}); }
  function invalidate(message = 'Settings changed. Run preflight again before approval.') {
    gate.invalidate(); $('consent').checked = false; $('preflight-results').replaceChildren();
    $('review-state').textContent = message; $('review-state').className = 'badge stale'; update();
  }
  function update() {
    const providers = selected(), supported = providers.every(p => state.capabilities.find(cap => cap.provider === p)?.adapter_available);
    const enabled = providers.every(p => state.capabilities.find(cap => cap.provider === p)?.live_enabled);
    const disabled = state.busy || state.loading || state.blocked;
    $('composer-fields').disabled = disabled || !can('content.write');
    $('approval-fields').disabled = disabled || !can('publish.write');
    $('project').disabled = !!state.editing || disabled || !can('content.write');
    for (const [provider, refs] of state.refs) { refs.on.disabled = !!state.editing || disabled || !can('content.write'); refs.card.hidden = !refs.on.checked; }
    $('schedule-field').hidden = $('mode').value !== 'schedule';
    $('timezone-note').textContent = 'Your browser timezone: ' + zone + '. The server stores this schedule in UTC.';
    let payload = null, formError = '';
    try { payload = formPayload(); } catch (error) { formError = error.message; }
    if ($('mode').value === 'schedule' && $('due').value) {
      try { $('utc-note').textContent = 'UTC: ' + new Date(scheduledTimestamp($('due').value) * 1000).toISOString().replace('T',' ').replace('.000Z',' UTC'); }
      catch (error) { $('utc-note').textContent = error.message; }
    } else $('utc-note').textContent = '';
    const reviewed = payload && gate.ready(fingerprint(payload));
    $('preflight').disabled = disabled || !can('content.write') || !payload;
    $('save-draft').disabled = disabled || !can('content.write') || !$('project').value || !providers.length || state.editing?.status === 'failed';
    $('save-draft').textContent = state.editing?.status === 'draft' ? 'Save draft changes' : 'Save as draft';
    $('save-draft').hidden = state.editing?.status === 'failed';
    $('approve').disabled = disabled || !can('publish.write') || !supported || !enabled || !reviewed || !$('consent').checked;
    $('approve').textContent = state.editing?.status === 'failed' ? 'Approve safe retry' : $('mode').value === 'schedule' ? 'Approve scheduled publishing' : 'Approve publishing';
    $('refresh-history').disabled = disabled || state.historyBusy;
    $('new-request').disabled = disabled;
    for (const button of $('history').querySelectorAll('button')) button.disabled = disabled;
    let note = formError || 'Run preflight, inspect the caption previews, then confirm your approval.';
    if (!can('content.write') && state.context) note = 'Your Viewer role can read publishing history. An Editor can prepare drafts; an Owner or Admin approves publishing.';
    else if (!can('publish.write') && state.context) note = 'You can prepare and save drafts. An Owner or Admin must review and approve publishing.';
    else if (!supported && providers.length) note = 'TikTok and X are draft only in this release. Deselect them to approve supported platforms.';
    else if (!enabled && providers.length) note = 'The server operator has disabled live publishing. You can still prepare drafts.';
    else if (reviewed) note = $('consent').checked ? 'This approval applies to the displayed video, destinations and exact settings.' : 'Preflight passed. Review each caption and check the approval box to continue.';
    if (state.blocked) note = 'The selected workspace changed. Reload before continuing.';
    if (state.busy) note = 'Completing this request. Please wait…';
    $('gate-note').textContent = note;
    $('review-summary').replaceChildren();
    for (const provider of providers) {
      const refs = state.refs.get(provider), target = state.targets.find(t => t.id === refs.target.value && t.provider === provider);
      $('review-summary').append(node('li', names[provider] + ' → ' + (target?.label || 'Choose a destination') + ' · ' + (refs.visibility.value || 'Choose an audience')));
    }
    if (reviewed) { $('review-state').textContent = 'Preflight passed · current settings'; $('review-state').className = 'badge passed'; }
    else if (!providers.length || !$('project').value) { $('review-state').textContent = 'Choose a video & platforms'; $('review-state').className = 'badge'; }
  }
  function field(refs, grid, provider, key, label, kind = 'input', options = null, wide = false) {
    const wrapper = node('div', undefined, 'field' + (wide ? ' wide' : '')), id = provider + '-' + key;
    const caption = node('label', label); caption.htmlFor = id;
    const input = node(kind); input.id = id;
    if (kind === 'select') for (const [value, text] of options || []) { const option = node('option', text); option.value = value; input.append(option); }
    else { input.maxLength = key === 'title' ? (provider === 'youtube' ? 100 : provider === 'linkedin' ? 200 : 255) : 6000; if (kind === 'textarea') input.rows = 4; }
    wrapper.append(caption,input); grid.append(wrapper); refs[key] = input; return input;
  }
  function check(refs, grid, provider, key, label, checked) {
    const wrapper = node('label', undefined, 'check-line wide'), input = node('input'); input.type = 'checkbox'; input.id = provider + '-' + key; input.checked = checked;
    wrapper.append(input,node('span',label)); refs[key] = input; grid.append(wrapper);
  }
  function renderPlatforms() {
    $('platform-choices').replaceChildren(); $('platform-fields').replaceChildren(); state.refs.clear();
    for (const cap of state.capabilities) {
      const provider = cap.provider, refs = {}, label = node('label', undefined, 'platform-choice'), on = node('input');
      on.type = 'checkbox'; on.id = provider + '-on'; refs.on = on;
      const text = node('span', names[provider] || cap.name); text.append(node('small',cap.adapter_available ? 'Upload adapter' : 'Draft only'));
      label.append(on,text); $('platform-choices').append(label);
      const card = node('section', undefined, 'platform-card'); card.hidden = true; card.setAttribute('aria-label', (names[provider] || cap.name) + ' publishing settings'); refs.card = card;
      const heading = node('div', undefined, 'row spread'); heading.append(node('h3',names[provider] || cap.name),node('span',cap.adapter_available ? 'Review required' : 'Draft only','badge'));
      card.append(heading,node('p',cap.note,'platform-note')); const grid = node('div', undefined, 'field-grid'); card.append(grid);
      field(refs,grid,provider,'target','Publishing destination','select',[['','Choose a discovered destination']],true);
      const targetNote = node('small'); refs.targetNote = targetNote; targetNote.className = 'wide'; grid.append(targetNote);
      field(refs,grid,provider,'title','Title','input',null,true);
      field(refs,grid,provider,'description',provider === 'instagram' ? 'Description / caption' : 'Description','textarea',null,true);
      field(refs,grid,provider,'hashtags','Hashtags','input',null,true);
      const audiences = [['','Choose an audience (required)'],...(cap.visibilities || []).map(value => [value,value === 'CONNECTIONS' ? 'Connections' : value.charAt(0).toUpperCase() + value.slice(1).toLowerCase()])];
      field(refs,grid,provider,'visibility','Audience','select',audiences,true);
      if (!cap.adapter_available) { refs.visibility.disabled = true; refs.target.disabled = true; }
      if (provider === 'youtube') {
        const options = [['','Choose yes or no'],['yes','Yes'],['no','No']];
        field(refs,grid,provider,'made_for_kids','Made for children? (required)','select',options);
        field(refs,grid,provider,'contains_synthetic_media','Realistic altered / synthetic media? (required)','select',options);
      }
      if (provider === 'facebook' || provider === 'instagram') check(refs,grid,provider,'is_ai_generated','This video includes AI-generated content.',true);
      if (provider === 'instagram') check(refs,grid,provider,'share_to_feed','Also share this Reel to the Instagram feed.',false);
      const connections = node('a','Manage or discover destinations'); connections.href = '/social.html'; connections.className = 'wide tiny'; grid.append(connections);
      state.refs.set(provider,refs); $('platform-fields').append(card);
    }
    renderTargets();
  }
  function renderTargets() {
    for (const [provider,refs] of state.refs) {
      const previous = refs.target.value; refs.target.replaceChildren(); const blank = node('option','Choose a discovered destination'); blank.value = ''; refs.target.append(blank);
      const available = state.targets.filter(target => target.provider === provider && target.current);
      for (const target of available) { const option = node('option',target.label + ' · ' + target.external_id); option.value = target.id; refs.target.append(option); }
      if (previous && !available.some(target => target.id === previous)) { const missing = node('option','Previous destination unavailable — rediscover accounts'); missing.value = previous; missing.disabled = true; refs.target.append(missing); }
      refs.target.value = previous;
      refs.targetNote.textContent = available.length ? available.length + ' current destination' + (available.length === 1 ? '' : 's') + ' discovered for this workspace.' : 'No current destination. An Owner or Admin can discover accounts in Connections.';
    }
  }
  function renderProjects() {
    const previous = $('project').value; $('project').replaceChildren(); const blank = node('option','Choose a rendered video'); blank.value = ''; $('project').append(blank);
    for (const project of state.projects) { const option = node('option',project.title || 'Untitled video'); option.value = project.id; $('project').append(option); }
    if (previous && !state.projects.some(project => project.id === previous)) { const missing = node('option','Original project is unavailable'); missing.value = previous; $('project').append(missing); }
    $('project').value = previous;
    $('ready-count').textContent = String(state.projects.length);
    $('project-note').textContent = state.projects.length ? 'Preview the selected render before approving it for any account.' : 'No completed videos yet. Create and finish a render to prepare publishing.';
  }
  function preview() {
    const id = $('project').value;
    if (id && /^[a-f0-9]{32}$/.test(id)) { $('preview').src = '/projects/' + id + '/video.mp4'; $('preview').hidden = false; }
    else { $('preview').pause(); $('preview').removeAttribute('src'); $('preview').hidden = true; }
  }
  function renderReport(report) {
    $('preflight-results').replaceChildren();
    $('preflight-results').append(node('p',report.media.width + ' × ' + report.media.height + ' · ' + Number(report.media.duration).toFixed(1) + ' s · ' + (report.media.size / 1048576).toFixed(2) + ' MB','mini-note'));
    for (const item of report.platforms) {
      const card = node('article',undefined,'preflight-result'); const heading = node('div',undefined,'row spread');
      heading.append(node('h3',names[item.provider] || item.provider),node('span',item.ready ? 'Passed' : 'Needs attention','badge ' + (item.ready ? 'passed' : 'stale'))); card.append(heading);
      if (item.target) card.append(node('p','Destination: ' + item.target.label,'mini-note'));
      if (item.issues?.length) { const issues = node('ul'); for (const issue of item.issues) issues.append(node('li',issue)); card.append(issues); }
      if (item.normalized_metadata) {
        const details = node('details'), normalized = item.normalized_metadata; details.open = true;
        details.append(node('summary','Caption preview · ' + (normalized.visibility || 'audience not set')));
        details.append(node('pre',normalized.caption || normalized.commentary || normalized.formatted_description || normalized.description || normalized.title || 'Empty caption','caption-preview'));
        if (item.provider === 'youtube') details.append(node('small','Made for children: ' + (normalized.made_for_kids ? 'Yes' : 'No') + ' · Altered / synthetic media: ' + (normalized.contains_synthetic_media ? 'Yes' : 'No')));
        card.append(details);
      }
      $('preflight-results').append(card);
    }
    if (!report.ready) { $('review-state').textContent = 'Resolve the preflight findings'; $('review-state').className = 'badge stale'; }
  }
  async function run(operation) {
    if (state.busy || state.blocked) return;
    state.busy = true; update();
    try { await operation(); } catch (error) { status(error.message,true); }
    finally { state.busy = false; update(); }
  }
  async function preflight() {
    const payload = formPayload(), before = fingerprint(payload); gate.invalidate(); $('consent').checked = false;
    const report = await api('/api/publish/preflight',payload);
    if (fingerprint(formPayload()) !== before) { invalidate(); throw new Error('Settings changed during preflight. Review them again.'); }
    gate.accept(before,report); renderReport(report); status(report.ready ? 'Preflight passed. Review the previews and explicitly approve publishing when ready.' : 'Preflight found items that need your attention. You can still save a draft.',!report.ready);
  }
  async function refreshHistory() {
    if (state.historyBusy) return;
    state.historyBusy = true;
    try { state.jobs = await api('/api/publish'); renderHistory(); }
    finally { state.historyBusy = false; update(); }
  }
  function renderHistory() {
    $('history').replaceChildren(); $('pending-count').textContent = String(state.jobs.filter(job => ['queued','uploading','processing'].includes(job.status)).length);
    const filter = $('history-filter').value;
    const jobs = state.jobs.filter(job => filter === 'all' || filter === 'active' && ['queued','uploading','processing'].includes(job.status) || filter === 'done' && ['published','uploaded_private','cancelled'].includes(job.status) || filter === 'review' && ['review','failed'].includes(job.status) || filter === job.status);
    for (const job of jobs) {
      let metadata = {}; try { metadata = typeof job.metadata === 'string' ? JSON.parse(job.metadata) : job.metadata || {}; } catch (_) { /* Legacy rows may have no readable metadata. */ }
      const card = node('article',undefined,'history-item'), heading = node('div',undefined,'row spread');
      heading.append(node('strong',names[job.provider] || job.provider),node('span',statuses[job.status] || job.status,'badge ' + job.status));
      card.append(heading,node('h3',metadata.title || 'Untitled publishing job'),node('small',(job.target_label || 'Destination not approved') + ' · ' + (metadata.visibility || 'Audience not chosen')));
      card.append(node('small',(job.status === 'queued' ? 'Scheduled / queued: ' : 'Job time: ') + formatTime(job.due)));
      if (job.detail) card.append(node('p',job.detail));
      if (job.remote_id) card.append(node('p','Remote ID: ' + job.remote_id,'remote-id'));
      if (job.status === 'review') card.append(node('p','A remote action may already exist. Check the platform before creating another upload. This job will not retry automatically.','danger'));
      const actions = node('div',undefined,'row actions');
      const url = safeReviewUrl(job.provider,job.url);
      if (url && ['published','uploaded_private'].includes(job.status)) { const link = node('a','Open on ' + (names[job.provider] || job.provider),'btn'); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer'; actions.append(link); }
      if (job.status === 'draft' && can('content.write') || job.status === 'failed' && job.safe_retry && can('publish.write')) {
        const button = node('button',job.status === 'failed' ? 'Review safe retry' : can('publish.write') ? 'Review draft' : 'Edit draft'); button.type = 'button'; button.onclick = () => { if (!state.busy) loadJob(job); }; actions.append(button);
      }
      if (['draft','queued'].includes(job.status) && can('publish.write')) {
        const cancel = node('button','Cancel','danger'); cancel.type = 'button'; cancel.onclick = () => run(async () => { await api('/api/publish/action',{id:job.id,action:'cancel'}); if (state.editing?.id === job.id) clearComposer(); await refreshHistory(); status('Publishing job cancelled before dispatch.'); }); actions.append(cancel);
      }
      card.append(actions); $('history').append(card);
    }
    if (!jobs.length) $('history').append(node('p',filter === 'all' ? 'Your drafts, scheduled releases and provider results will appear here.' : 'No publishing jobs match this filter.','history-empty'));
  }
  function fillMetadata(provider, metadata, target) {
    const refs = state.refs.get(provider);
    for (const key of ['title','description','hashtags','visibility']) refs[key].value = typeof metadata[key] === 'string' ? metadata[key] : '';
    for (const key of ['made_for_kids','contains_synthetic_media']) if (refs[key]) refs[key].value = typeof metadata[key] === 'boolean' ? metadata[key] ? 'yes' : 'no' : '';
    if (refs.is_ai_generated) refs.is_ai_generated.checked = typeof metadata.is_ai_generated === 'boolean' ? metadata.is_ai_generated : true;
    if (refs.share_to_feed) refs.share_to_feed.checked = metadata.share_to_feed === true;
    if (target && !Array.from(refs.target.options).some(option => option.value === target)) { const stale = node('option','Previous destination unavailable — choose another'); stale.value = target; stale.disabled = true; refs.target.append(stale); }
    refs.target.value = target || '';
  }
  function loadJob(job) {
    if (!state.refs.has(job.provider)) return status('This platform is not available in the current composer.',true);
    let metadata; try { metadata = typeof job.metadata === 'string' ? JSON.parse(job.metadata) : job.metadata; } catch (_) { return status('This legacy job has unreadable metadata. Create a new draft.',true); }
    state.editing = {id:job.id,provider:job.provider,revision:job.revision,status:job.status};
    for (const [provider,refs] of state.refs) refs.on.checked = provider === job.provider;
    if (!Array.from($('project').options).some(option => option.value === job.project)) { const missing = node('option','Original rendered project'); missing.value = job.project; $('project').append(missing); }
    $('project').value = job.project; fillMetadata(job.provider,metadata || {},job.target_id); $('mode').value = 'now'; $('due').value = '';
    $('editing-banner').hidden = false; $('editing-title').textContent = job.status === 'failed' ? 'Reviewing a safe retry · ' + names[job.provider] : 'Editing a saved draft · ' + names[job.provider];
    $('editing-note').textContent = job.status === 'failed' ? 'The server confirmed that no remote write occurred. Run fresh preflight and approve the exact retry settings.' : 'This draft keeps its original project and platform. Saving checks the draft revision; approval requires a fresh review.';
    preview(); invalidate('Loaded saved settings. Run fresh preflight.'); $('publisher').scrollIntoView({behavior:'smooth',block:'start'});
  }
  function clearComposer() {
    state.editing = null; $('editing-banner').hidden = true; $('project').value = ''; $('mode').value = 'now'; $('due').value = '';
    for (const [provider,refs] of state.refs) { refs.on.checked = false; fillMetadata(provider,{},''); }
    preview(); invalidate();
  }
  async function saveDraft() {
    const payload = formPayload('draft');
    if (state.editing) {
      if (state.editing.status !== 'draft') throw new Error('Only a saved draft can be edited.');
      const provider = state.editing.provider;
      await api('/api/publish/draft',{id:state.editing.id,revision:state.editing.revision,metadata:payload.metadata[provider],target_id:payload.targets[provider] || null});
      await refreshHistory(); const updated = state.jobs.find(job => job.id === state.editing.id);
      if (!updated || updated.status !== 'draft') {
        clearComposer(); status('The draft save completed, but the job has since changed. Check its current state in publishing history.');
        return;
      }
      // Load one complete snapshot: a newer revision must never be paired with
      // the old form values if another editor changed the draft after our save.
      loadJob(updated);
      status('Draft changes saved. The latest draft settings are loaded; review them before approval.');
    } else {
      const body = {...payload,consent:false}, key = await keyFor(body);
      const result = await api('/api/publish',body,{'Idempotency-Key':key}); await refreshHistory();
      await keyFor.forget(body);
      if (result.ids.length === 1) { const job = state.jobs.find(item => item.id === result.ids[0]); if (job) loadJob(job); }
      else clearComposer();
      status(result.ids.length + ' draft' + (result.ids.length === 1 ? '' : 's') + ' saved. Open a draft from history to review it.');
    }
  }
  async function approve() {
    const payload = formPayload(), before = fingerprint(payload);
    let confirmedBody = null;
    if (!can('publish.write') || !gate.ready(before) || !$('consent').checked) throw new Error('Run preflight for these exact settings and explicitly approve them first.');
    const unsupported = payload.providers.some(provider => { const cap = state.capabilities.find(item => item.provider === provider); return !cap?.adapter_available || !cap?.live_enabled; });
    if (unsupported) throw new Error('Publishing is unavailable for one or more selected platforms.');
    if (state.editing) {
      const editing = {...state.editing}, current = await api('/api/publish');
      const saved = current.find(job => job.id === editing.id);
      if (!saved || saved.revision !== editing.revision || saved.status !== editing.status) { invalidate(); throw new Error('This job changed. Reload it from history before approving.'); }
      if (fingerprint(formPayload()) !== before) throw new Error('Settings changed during approval. Run preflight again.');
      const options = {id:editing.id,action:editing.status === 'failed' ? 'retry' : 'submit',revision:editing.revision,metadata:payload.metadata[editing.provider],target_id:payload.targets[editing.provider],consent:true};
      if (payload.mode === 'schedule') options.due = payload.due;
      await api('/api/publish/action',options);
    } else {
      const body = {...payload,consent:true}, key = await keyFor(body);
      if (fingerprint(formPayload()) !== before) throw new Error('Settings changed during approval. Run preflight again.');
      await api('/api/publish',body,{'Idempotency-Key':key});
      confirmedBody = body;
    }
    await refreshHistory();
    if (confirmedBody) await keyFor.forget(confirmedBody);
    clearComposer(); status(payload.mode === 'schedule' ? 'Approved publishing is scheduled. Track provider results in the history below.' : 'Publishing approved and queued. Track processing and provider results below.');
  }
  async function initialize() {
    state.loading = true; update();
    try {
      if (!window.studioWorkspace) throw new Error('Open this page through the studio gateway to load its workspace.');
      state.context = await window.studioWorkspace.ready;
      $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('role-note').textContent = can('publish.write') ? 'You can approve publishing in this workspace.' : can('content.write') ? 'You can prepare drafts for an Owner or Admin.' : 'You have read-only publishing access.';
      const [capabilities,projects,targets,jobs] = await Promise.all([api('/api/publish/providers'),api('/api/projects'),api('/api/social/targets'),api('/api/publish')]);
      state.capabilities = capabilities; state.projects = projects.filter(project => project.status === 'ready'); state.targets = targets; state.jobs = jobs;
      const random = () => 'publish-' + (crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(20)),byte => byte.toString(16).padStart(2,'0')).join(''));
      const digest = crypto.subtle ? async text => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text))),byte => byte.toString(16).padStart(2,'0')).join('') : null;
      let storage = null; try { storage = window.sessionStorage; } catch (_) { /* Storage restrictions still allow in-tab retries. */ }
      keyFor = requestKeys(random,digest,storage,'studio-publish-requests:' + state.context.id);
      renderPlatforms(); renderProjects(); renderHistory();
      $('target-count').textContent = String(targets.filter(target => target.current).length);
      $('live-note').replaceChildren(node('p',capabilities.some(cap => cap.adapter_available && cap.live_enabled) ? 'Publishing is enabled for supported platforms. Every release needs a discovered destination, explicit audience choices and approval.' : 'Live publishing is disabled by the server operator. You can prepare, review and save drafts.'));
    } catch (error) { status(error.message,true); }
    finally { state.loading = false; update(); }
  }
  $('publisher').onsubmit = event => event.preventDefault();
  $('publisher').addEventListener('input',event => { if (event.target.id === 'consent') update(); else invalidate(); });
  $('publisher').addEventListener('change',event => { if (event.target.id === 'project') preview(); if (event.target.id === 'consent') update(); else invalidate(); });
  $('preflight').onclick = () => run(preflight);
  $('save-draft').onclick = () => run(saveDraft);
  $('approve').onclick = () => run(approve);
  $('new-request').onclick = () => { if (!state.busy) { clearComposer(); status('Started a new publishing request.'); } };
  $('history-filter').onchange = renderHistory;
  $('refresh-history').onclick = () => run(async () => { if (!state.context || !state.capabilities.length) await initialize(); else { await refreshHistory(); status('Publishing history refreshed.'); } });
  setInterval(() => { if (!document.hidden && !state.busy && !state.loading && !state.blocked && state.context) refreshHistory().catch(error => status(error.message,true)); },15000);
  initialize();
})();
