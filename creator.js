/* Complete-script creator: explicit pacing, 1–240 s targets and real quotes. */
(() => {
  'use strict';
  const V = window.StudioVideo, M = window.StudioModels, L = window.StudioStyleLibrary, $ = id => document.getElementById(id), optional$ = id => { try { return $(id); } catch (_) { return null; } };
  if (!V) { const statusEl = optional$('status'); if (statusEl) statusEl.textContent = 'The video controls could not be loaded. Reload this page.'; return; }
  const node = (tag,text,cls) => { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; if (cls) value.className = cls; return value; };
  const state = {context:null,caps:null,scenes:[],projects:[],styles:[],active:null,busy:false,loading:true,refreshing:false,blocked:false,balance:null,
    modelRoute:null,modelLoading:false,modelError:'',modelSource:null,modelScript:'',preparationFingerprint:'',estimate:null,fit:null,warnings:[],prepareRequests:V.requestState(),quotes:V.requestState(),renderKey:'',renderFingerprint:'',timelineVersion:0,styleCatalogs:[],projectEditEpoch:0};
  const subscribers = new Set(), previousProjectStatuses = new Map();
  let projectEditGuard = null, projectEditPending = false;
  const draftSettings = ['title','script','target_seconds','pacing_mode','style','transition','language','reference_style','voice_provider','voice_gender','speed','alignment','caption_mode','voice_volume','music_volume','music','sfx'];
  const optionalDraftDefaults = {voice_name:'',aspect_ratio:'9:16',music_mood:'cinematic'};
  const authoredSceneKeys = ['narration','duration','transition','visual','visual_kind','headline','style_recipe_id','style_recipe_mode','media_asset_id','media_fit','media_start'];
  const copy = value => JSON.parse(JSON.stringify(value));
  const setText = (id,text) => { const el = optional$(id); if (el) el.textContent = text; };
  function emitScenesMutated(detail) {
    if (typeof CustomEvent === 'function' && typeof window?.dispatchEvent === 'function') {
      window.dispatchEvent(new CustomEvent('studio:scenes-mutated', {detail}));
    }
  }
  function emitStyleRecipeLoaded(recipe) {
    if (!recipe || !Number.isInteger(recipe.id) || !Array.isArray(recipe.palette) || !recipe.palette.length) return;
    if (typeof CustomEvent === 'function' && typeof window?.dispatchEvent === 'function') {
      window.dispatchEvent(new CustomEvent('studio:style-recipe-loaded', {detail: {id: recipe.id, recipe: copy(recipe)}}));
    }
  }
  function draftDocument() {
    const settings = {};
    for (const key of draftSettings) {
      const control = optional$(({title:'t',script:'s',reference_style:'refstyle',target_seconds:'target-seconds',pacing_mode:'pacing-mode'})[key] || key);
      settings[key] = !control ? (['music','sfx'].includes(key) ? false : '') : ['music','sfx'].includes(key) ? control.checked : ['target_seconds','speed','voice_volume','music_volume'].includes(key) ? (control.value === '' ? null : Number(control.value)) : control.value;
    }
    for (const [key, fallback] of Object.entries(optionalDraftDefaults)) {
      const control = optional$(key);
      settings[key] = control ? (control.value || fallback) : fallback;
    }
    return {settings,scenes:state.scenes.map(scene => Object.fromEntries(authoredSceneKeys.filter(key => scene[key] !== undefined).map(key => [key,scene[key]])))};
  }
  function snapshot() {
    return copy({context:state.context,busy:state.busy,loading:state.loading,blocked:state.blocked,canEdit:canEdit(),
      prepared:prepared(),document:draftDocument(),scenes:state.scenes,projects:state.projects,active:state.active,
      fit:prepared() ? state.fit : null,matches:previewMatchesEditor(),balance:state.balance,timelineVersion:state.timelineVersion,projectEditEpoch:state.projectEditEpoch});
  }
  function broadcast() {
    if (!subscribers.size) return;
    const current = snapshot();
    for (const listener of subscribers) { try { listener(copy(current)); } catch (error) { console.error('Studio workspace update failed.',error); } }
  }
  const canEdit = () => !!state.context?.permissions?.includes('content.write');
  function message(text,error=false) { const el = optional$('status'); if (!el) return; el.textContent = String(text || '').slice(0,1400); el.className = 'status ' + (error ? 'error' : 'success'); el.setAttribute('role',error ? 'alert' : 'status'); }
  async function api(path,data,options={}) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(),options.timeout || 30000);
    try {
      const response = await fetch(path,{method:data === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',
        headers:{...(data === undefined || options.raw ? {} : {'Content-Type':'application/json'}),...(options.headers || {})},
        body:data === undefined ? undefined : options.raw ? data : JSON.stringify(data),signal:controller.signal});
      const result = await response.json();
      if (!response.ok) {
        if (response.status === 401) location.assign('/login.html');
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; state.prepareRequests.invalidate(); state.quotes.invalidate(); state.preparationFingerprint = ''; const notice = optional$('reload-notice'); if (notice) notice.hidden = false; update(); }
        throw new Error(result.error || 'The request could not be completed.');
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error(options.inference ? 'Director timed out. Provider inference may already have run or consumed usage. Your current script is unchanged; no automatic retry was sent.' : 'The request timed out. Check the project list before retrying a render; an identical retry keeps its request key.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  function limits() { if (!state.caps) throw new Error('Wait for the server’s video capabilities to load.'); return state.caps; }
  function preparationInput() {
    const speed = Number(optional$('speed')?.value ?? 0);
    if (!Number.isInteger(speed) || speed < -30 || speed > 30) throw new Error('Speaking speed must be a whole percentage from −30 to 30.');
    const mode = V.pacingMode(optional$('pacing-mode')?.value ?? 'exact');
    if (!limits().pacing_modes.includes(mode)) throw new Error('This server does not support the selected pacing mode. Reload the page.');
    return {...V.preparationBody(optional$('s')?.value ?? '',optional$('target-seconds')?.value ?? '',state.scenes,optional$('transition')?.value ?? 'fade',limits(),mode),speed,language:optional$('language')?.value ?? 'en',voice_provider:optional$('voice_provider')?.value ?? 'offline',voice_gender:optional$('voice_gender')?.value ?? 'female'};
  }
  function prepared() {
    try { return !!state.preparationFingerprint && state.preparationFingerprint === V.stable(preparationInput()); }
    catch (_) { return false; }
  }
  function requiresSceneRebuild() { return state.scenes.some(scene => scene.style_recipe_id !== undefined || scene.media_asset_id !== undefined) && !V.aligned(optional$('s')?.value ?? '',state.scenes); }
  function rebuildLabel() { return state.scenes.some(scene => scene.media_asset_id) ? 'Rebuild scenes & clear media / recipes' : 'Rebuild scenes & clear recipes'; }
  function settings() {
    const title = (optional$('t')?.value ?? '').trim();
    if (!title || V.characters(title) > 100) throw new Error('Use a project name with 1–100 characters.');
    const speed = Number(optional$('speed')?.value ?? 0), voice = Number(optional$('voice_volume')?.value ?? 1), music = Number(optional$('music_volume')?.value ?? 1);
    if (!Number.isInteger(speed) || speed < -30 || speed > 30) throw new Error('Speaking speed must be a whole percentage from −30 to 30.');
    if (![voice,music].every(value => Number.isFinite(value) && value >= 0 && value <= 2)) throw new Error('Volume must be between 0 and 2.');
    return {title,script:V.script(optional$('s')?.value ?? '',limits()),target_seconds:V.target(optional$('target-seconds')?.value ?? '',limits()),pacing_mode:V.pacingMode(optional$('pacing-mode')?.value ?? 'exact'),
      style:optional$('style')?.value ?? 'cinematic',transition:optional$('transition')?.value ?? 'fade',language:optional$('language')?.value ?? 'en',
      reference_style:optional$('refstyle')?.value ?? '',voice_provider:optional$('voice_provider')?.value ?? 'offline',voice_gender:optional$('voice_gender')?.value ?? 'female',
      voice_name:optional$('voice_name')?.value || '',aspect_ratio:optional$('aspect_ratio')?.value || '9:16',music_mood:optional$('music_mood')?.value || 'cinematic',
      speed,alignment:optional$('alignment')?.value ?? 'native',caption_mode:optional$('caption_mode')?.value ?? 'karaoke',voice_volume:voice,music_volume:music,
      music:Boolean(optional$('music')?.checked),sfx:Boolean(optional$('sfx')?.checked)};
  }
  function renderSpec() {
    const body = V.projectBody(settings(),state.scenes,limits());
    if (state.modelSource && state.modelScript === (optional$('s')?.value ?? '')) body.model_source = {...state.modelSource};
    return body;
  }
  function invalidate() {
    state.prepareRequests.invalidate(); state.quotes.invalidate();
    state.preparationFingerprint = ''; state.fit = null;
    setText('quote-cost','Quote needs refresh'); setText('quote-detail','Prepare or quote these updated settings before queuing.');
    update();
  }
  function renderTiming(id, view) {
    const box = optional$(id); if (!box) return;
    const fingerprint = V.stable(view);
    if (box.dataset.timing === fingerprint) return;
    const open = box.querySelector('details')?.open;
    box.dataset.timing = fingerprint; box.replaceChildren();
    if (!view) { box.hidden = true; return; }
    box.hidden = false; box.className = 'pacing-panel' + (['likely_overflow','substantial_holds'].includes(view.status) ? ' warning' : '');
    box.append(node('h3',view.title));
    if (view.lead) box.append(node('p',view.lead));
    const rows = node('dl'); for (const [label,value] of view.rows) rows.append(node('dt',label),node('dd',value)); box.append(rows);
    if (view.scenes.length) { const details = node('details'), list = node('ul'); details.open = !!open; details.append(node('summary',view.scene_label || 'Timing by scene')); for (const scene of view.scenes) list.append(node('li',scene)); details.append(list); box.append(details); }
    box.append(node('p',view.note,'timing-note'));
  }
  function modelSelection() {
    const provider = optional$('provider')?.value ?? 'template';
    if (M) return M.selection(state.modelRoute,provider);
    if (provider !== 'template') throw new Error('Model controls did not load. Reload, or choose Offline template.');
    return {provider:'template',payload:{provider:'template'},timeout_seconds:30,label:'Offline template'};
  }
  function previewMatchesEditor() {
    try { return V.renderMatches(state.projects.find(item => item.id === state.active),renderSpec()); }
    catch (_) { return false; }
  }
  function updateStudioReview(current,gate) {
    const view = V.productionReview({current,ready:!optional$('render')?.disabled,scenes:state.scenes,fit:state.fit,message:gate,
      settings:{voice_provider:optional$('voice_provider')?.value ?? 'offline',alignment:optional$('alignment')?.value ?? 'native',caption_mode:optional$('caption_mode')?.value ?? 'karaoke',
        voice_volume:Number(optional$('voice_volume')?.value ?? 1),music_volume:Number(optional$('music_volume')?.value ?? 1),music:Boolean(optional$('music')?.checked),sfx:Boolean(optional$('sfx')?.checked)}});
    const fingerprint = V.stable(view), box = optional$('studio-checks');
    if (box && box.dataset.review !== fingerprint) {
      box.dataset.review = fingerprint; box.replaceChildren();
      setText('studio-review-state',view.title);
      const reviewStateEl = optional$('studio-review-state');
      if (reviewStateEl) reviewStateEl.className = 'badge '+(view.status === 'ready' ? 'passed' : 'stale');
      for (const check of view.checks) {
        const item = node('li',undefined,'studio-check '+check.level), link = node('a',check.label);
        link.href = check.anchor; item.append(link,node('p',check.detail)); box.append(item);
      }
      setText('studio-review-note',view.note);
    }
    const matches = previewMatchesEditor(), project = state.projects.find(item => item.id === state.active);
    const previewBindingEl = optional$('preview-binding');
    if (previewBindingEl) {
      previewBindingEl.hidden = !project || project.status !== 'ready';
      previewBindingEl.textContent = matches ? 'This completed render matches the current media settings. Scene links can seek its measured timeline.' : 'Viewing a completed version. Current editor changes are not shown in this video; queue a new render to see them. Rendered-scene buttons below always belong to this selected video.';
      previewBindingEl.className = 'preview-binding '+(matches ? 'matched' : 'changed');
    }
    setText('scene-map-note',matches ? 'Measured scene map · scene buttons open the editor card and seek this matching render.' : current ? 'Planning scene map · widths use estimated timing. Open a scene to review it; seeking starts only for a matching completed render.' : 'Planning scene map · timing needs preparation. Open a scene to review its narration and visual direction.');
    const actual = matches ? project.actual_durations : null;
    for (const button of optional$('timeline-tracks')?.querySelectorAll('button') || []) {
      const index = Number(button.dataset.scene), seconds = actual?.[index] ?? (current ? state.fit?.scenes?.[index]?.estimated_output_seconds : null);
      button.style.flex = String(Math.max(.2,Number(seconds) || 1));
      button.textContent = String(index+1)+(Number.isFinite(seconds) ? ' · '+Number(seconds.toFixed(1))+'s'+(matches ? '' : ' est.') : ' · Review');
      button.title = 'Open scene '+(index+1)+(matches ? ' and seek its measured render position' : ' in the storyboard');
    }
  }
  function modelStatus() {
    if (!M) { setText('model-route-status','Offline template is available. Reload this page to load workspace model controls.'); return; }
    for (const option of optional$('provider')?.options || []) {
      if (option.value === 'connection') option.disabled = !!M.connectionIssue(state.modelRoute);
      if (option.value === 'ai') { option.disabled = !state.modelRoute?.server_default_available; option.hidden = option.disabled; }
    }
    setText('model-route-status',state.modelLoading ? 'Refreshing saved model settings…' : state.modelError || M.describe(state.modelRoute));
    const refreshModelsBtn = optional$('refresh-models');
    if (refreshModelsBtn) refreshModelsBtn.disabled = state.busy || state.modelLoading || state.blocked;
  }
  async function refreshModels() {
    if (!M || state.modelLoading || state.blocked) return;
    state.modelLoading = true; modelStatus();
    try { state.modelRoute = M.route(await api('/api/models/route')); state.modelError = ''; }
    catch (error) { state.modelRoute = null; state.modelError = error.message + ' Offline template is still available.'; }
    finally { state.modelLoading = false; modelStatus(); update(); }
  }
  function update() {
    const unavailable = state.busy || state.loading || state.blocked || !canEdit() || !state.caps;
    const setDisabled = (id, val) => { const el = optional$(id); if (el) el.disabled = val; };
    setDisabled('editing-controls',unavailable);
    for (const catalog of state.styleCatalogs) catalog.update();
    setDisabled('prepare',unavailable);
    setDisabled('reprepare',unavailable);
    setDisabled('generate',unavailable);
    const rebuild = requiresSceneRebuild();
    const styleResetEl = optional$('style-reset-note');
    if (styleResetEl) styleResetEl.hidden = !rebuild;
    const resetLabel = rebuildLabel();
    setText('prepare',rebuild ? resetLabel : 'Prepare scenes & quote');
    setText('reprepare',rebuild ? resetLabel : 'Prepare updated script');
    if (rebuild && state.scenes.some(scene => scene.media_asset_id)) setText('style-reset-note','The full script changed. Edit narration in its scene cards to keep selected media and styles. Rebuild creates new scenes and clears those choices.');
    try { modelSelection(); } catch (_) { setDisabled('generate',true); }
    modelStatus();
    setDisabled('analyze',unavailable);
    setDisabled('addscene',unavailable || state.scenes.length >= (state.caps?.max_scenes || 40));
    setDisabled('quote',unavailable);
    setDisabled('refresh-projects',state.busy || state.refreshing || state.blocked);
    for (const button of optional$('list')?.querySelectorAll('button') || []) button.disabled = state.busy || state.blocked || button.dataset.edit === 'true' && !canEdit();
    const count = V.characters(optional$('s')?.value ?? ''), cap = state.caps?.max_script_characters || 12000;
    setText('script-count',count.toLocaleString() + ' / ' + cap.toLocaleString() + ' characters');
    const scriptCountEl = optional$('script-count');
    if (scriptCountEl) scriptCountEl.className = 'counter' + (count > cap ? ' danger' : '');
    setText('scene-count',state.scenes.length + ' / ' + (state.caps?.max_scenes || 40));
    setText('voice-volume-label',Number(optional$('voice_volume')?.value ?? 1).toFixed(1) + '×');
    setText('music-volume-label',Number(optional$('music_volume')?.value ?? 1).toFixed(1) + '×');
    const mode = V.pacingMode(optional$('pacing-mode')?.value ?? 'exact');
    setText('target-label',V.targetLabel(mode)); setText('target-summary-label',mode === 'natural' ? 'Maximum video length' : 'Exact video length');
    setText('pacing-help',V.pacingHelp(mode));
    let error = '', seconds = null;
    try { seconds = V.target(optional$('target-seconds')?.value ?? '',state.caps || V.DEFAULTS); }
    catch (problem) { error = problem.message; }
    setText('duration-label',seconds === null ? 'Choose 1–240 seconds' : V.durationLabel(seconds));
    setText('target-summary',seconds === null ? 'Not chosen' : V.durationLabel(seconds));
    const minima = state.scenes.reduce((sum,scene) => sum + (typeof scene.duration === 'number' && Number.isFinite(scene.duration) ? scene.duration : 0),0);
    setText('minimum-summary','Scene minima: ' + Number(minima.toFixed(3)) + ' seconds' + (seconds !== null ? ' inside your ' + seconds + '-second target.' : '.') + ' Zero means automatic timing.');
    if (state.scenes.length && seconds !== null) { try { V.scenes(state.scenes,seconds,state.caps || V.DEFAULTS); } catch (problem) { error = problem.message; } }
    const current = prepared();
    renderTiming('fit-summary',V.fitDisplay(current ? state.fit : null));
    setText('preparation-state',current ? 'Prepared · current script' : state.scenes.length ? 'Preparation needs refresh' : 'Prepare your script');
    const prepStateEl = optional$('preparation-state');
    if (prepStateEl) prepStateEl.className = 'badge ' + (current ? 'passed' : 'stale');
    setText('speech-estimate',current && Number.isFinite(state.estimate) ? '≈ ' + V.durationLabel(Number(state.estimate.toFixed(1))) : 'Not estimated');
    const prepWarningsEl = optional$('preparation-warnings');
    if (prepWarningsEl) {
      prepWarningsEl.replaceChildren();
      if (current) for (const warning of state.warnings) prepWarningsEl.append(node('li',warning));
    }
    let quote = null;
    try { if (current) quote = state.quotes.read(renderSpec()); } catch (problem) { error = problem.message; }
    const insufficient = quote && Number.isFinite(state.balance) && quote.credits > state.balance;
    setDisabled('render',unavailable || !current || !quote || !!error || !!insufficient);
    if (quote) {
      setText('quote-cost',quote.credits.toLocaleString() + (quote.credits === 1 ? ' credit' : ' credits'));
      setText('quote-detail',state.scenes.length + ' scenes · ' + (quote.three_d_scenes ?? state.scenes.filter(scene => (!scene.visual_kind || scene.visual_kind === 'auto') && ['cube3d','torus3d'].includes(scene.visual)).length) + ' 3D scenes · ' + seconds + '-second ' + (mode === 'natural' ? 'maximum.' : 'exact target.'));
    }
    let gate = error || (quote ? 'This quote matches the current script, timeline and pacing. Actual voice measurement determines fit.' : 'Prepare the current script and refresh the server quote before rendering.');
    if (insufficient) gate = 'Your available credit balance is below this quote. Review Usage & billing on the dashboard.';
    if (!canEdit() && state.context) gate = 'Your Viewer role can preview and download projects. An Editor, Admin or Owner can prepare and render videos.';
    if (state.loading) gate = 'Loading video capabilities…';
    if (state.busy) gate = 'Completing the current request…';
    if (state.blocked) gate = 'This page belongs to a different workspace selection. Reload before continuing.';
    setText('render-gate',gate);
    setText('balance',Number.isFinite(state.balance) ? state.balance.toLocaleString() + ' credits currently available.' : 'The server checks available credits when the render is queued.');
    updateStudioReview(current,gate);
    broadcast();
  }
  function syncPreset() { const preset = optional$('duration-preset'), target = optional$('target-seconds'); if (!preset || !target) return; const value = target.value; preset.value = ['15','30','60','120','180','240'].includes(value) ? value : 'custom'; }
  function syncScript() {
    const text = state.scenes.map(scene => scene.narration).join('\n');
    const sEl = optional$('s');
    if (sEl) sEl.value = text;
    if (text !== state.modelScript) { state.modelSource = null; state.modelScript = ''; }
  }
  function seekScene(index) {
    const video = optional$('v'), project = state.projects.find(item => item.id === state.active), actual = project?.actual_durations;
    if (!video || !previewMatchesEditor() || !Array.isArray(actual) || !Number.isFinite(video.duration)) return;
    video.currentTime = Math.min(actual.slice(0,index).reduce((a,b) => a + b,0),video.duration);
  }
  function reorder(from,to) {
    if (state.busy || state.blocked || !canEdit() || !Number.isInteger(from) || !Number.isInteger(to) || from < 0 || to < 0 || from >= state.scenes.length || to >= state.scenes.length) return;
    state.scenes.splice(to,0,state.scenes.splice(from,1)[0]); syncScript(); emitScenesMutated({type:'reorder',from,to}); invalidate(); drawTimeline();
  }
  function removeScene(index) {
    if (state.busy || state.blocked || !canEdit() || !Number.isInteger(index) || index < 0 || index >= state.scenes.length) return;
    state.scenes.splice(index,1); syncScript(); emitScenesMutated({type:'remove',index}); invalidate(); drawTimeline();
  }
  function sceneStyle(scene,index,version) {
    const panel = node('details',undefined,'scene-style'); panel.id = 'scene-' + index + '-style';
    const summary = node('summary','Style recipe · optional'); panel.append(summary);
    if (!L) { panel.append(node('p','Style Library controls could not be loaded. Reload this page to choose a reference.','recipe-help')); return {element:panel,refresh(){}}; }
    const prefix = 'scene-' + index + '-style', active = () => version === state.timelineVersion && state.scenes.includes(scene) && !state.blocked;
    const editable = () => active() && canEdit() && !state.busy && !state.loading;
    const selection = node('div',undefined,'scene-style-selection'), modeBox = node('div',undefined,'scene-style-mode'), modeLabel = node('label','Use on this scene'), mode = node('select');
    mode.id = prefix + '-mode'; modeLabel.htmlFor = mode.id;
    for (const [value,label] of [['reference','Reference only · keep current colors'],['palette','Apply palette colors to this illustration']]) { const option = node('option',label); option.value = value; mode.append(option); }
    modeBox.append(modeLabel,mode);
    const status = node('p',undefined,'recipe-help'); status.id = prefix + '-selection'; status.setAttribute('role','status'); status.setAttribute('aria-live','polite');
    const actions = node('div',undefined,'row scene-style-actions'), browse = node('button','Browse recipes'), clear = node('button','Clear recipe'); browse.type = clear.type = 'button'; browse.id = prefix + '-browse'; clear.id = prefix + '-clear'; actions.append(browse,clear);
    const sourceDetails = node('details',undefined,'scene-style-source'), sourceSummary = node('summary','Review source directions'), sourceHost = node('div'); sourceDetails.append(sourceSummary,sourceHost);
    const catalogHost = node('div',undefined,'scene-style-catalog'); catalogHost.hidden = true; catalogHost.id = prefix + '-catalog';
    panel.append(node('p',L.SCOPE,'recipe-scope'),selection,modeBox,status,actions,sourceDetails,catalogHost);
    let browser = null, selectionRevision = 0;
    function selectedDetail() {
      const receipt = L.review(scene.style_review,scene); if (receipt) return receipt;
      if (scene.style_detail?.id === scene.style_recipe_id) { try { return L.detail(scene.style_detail); } catch (_) { /* Fetch it again when needed. */ } }
      return null;
    }
    function refresh() {
      const selected = scene.style_recipe_id !== undefined, recipe = selectedDetail(), selectedMode = scene.style_recipe_mode || 'reference';
      summary.textContent = selected ? 'Style recipe ' + scene.style_recipe_id + ' · ' + (selectedMode === 'palette' ? 'Palette colors selected' : 'Reference only') : 'Style recipe · optional';
      selection.replaceChildren();
      if (selected) {
        selection.append(node('strong','#' + scene.style_recipe_id + (recipe ? ' · ' + recipe.title : ' · Recipe selected')));
        if (recipe) selection.append(L.palette(document,recipe.palette));
      } else selection.append(node('p','No recipe selected. Choose a reference for this scene after reviewing its narration.'));
      mode.value = selectedMode; mode.disabled = !selected; clear.disabled = !selected;
      status.textContent = !selected ? 'Selection keeps your narration, visual subject and short headline.' : (L.review(scene.style_review,scene) && prepared() ? 'Prepared reference · review the source directions. ' : 'Prepare this scene again to review the selected reference. ') + (selectedMode === 'palette' ? 'Only palette colors will apply to the existing illustration. Contrast may adjust the foreground.' : 'Reference only keeps the scene’s current colors.');
      sourceDetails.hidden = !selected; sourceHost.replaceChildren();
      if (recipe) sourceHost.append(L.recipeDetail(document,recipe,{narration:scene.narration,heading:'h4'}));
      else if (selected) sourceHost.append(node('p','Recipe details have not loaded. Use Browse recipes to look up this number again.','recipe-help'));
    }
    function changed() { selectionRevision++; delete scene.style_review; invalidate(); refresh(); }
    mode.onchange = () => {
      if (!editable() || scene.style_recipe_id === undefined) { refresh(); return; }
      if (!['reference','palette'].includes(mode.value)) { refresh(); return; }
      if ((scene.style_recipe_mode || 'reference') !== mode.value) {
        scene.style_recipe_mode = mode.value;
        const currentDetail = selectedDetail();
        if (currentDetail?.palette) emitStyleRecipeLoaded(currentDetail);
        changed();
      }
    };
    clear.onclick = () => {
      if (!editable() || scene.style_recipe_id === undefined) return;
      delete scene.style_recipe_id; delete scene.style_recipe_mode; delete scene.style_detail; changed();
    };
    browse.onclick = () => {
      if (!active()) return;
      catalogHost.hidden = !catalogHost.hidden; browse.textContent = catalogHost.hidden ? 'Browse recipes' : 'Hide recipe browser'; browse.setAttribute('aria-expanded',String(!catalogHost.hidden));
      if (!catalogHost.hidden && !browser) {
        browser = L.catalog({document,host:catalogHost,prefix,api,isActive:active,canSelect:editable,narration:()=>scene.narration,onSelect:recipe => {
          if (!editable()) return;
          scene.style_recipe_id = recipe.id; scene.style_recipe_mode = 'reference'; scene.style_detail = recipe; emitStyleRecipeLoaded(recipe); changed();
          catalogHost.hidden = true; browse.textContent = 'Browse recipes'; browse.setAttribute('aria-expanded','false');
          status.textContent = 'Recipe ' + recipe.id + ' selected as a reference. Prepare again before rendering. Apply palette colors is a separate choice.';
        }});
        state.styleCatalogs.push(browser); browser.search();
      }
    };
    browse.setAttribute('aria-expanded','false'); browse.setAttribute('aria-controls',catalogHost.id);
    refresh();
    const initialDetail = selectedDetail();
    if (initialDetail?.palette) emitStyleRecipeLoaded(initialDetail);
    if (scene.style_recipe_id !== undefined && !initialDetail) {
      const expected = scene.style_recipe_id, revision = selectionRevision;
      let valid = false; try { L.recipeId(expected); valid = true; } catch (_) { status.textContent = 'This saved recipe is invalid. Clear it and choose a recipe from 1 to 630.'; }
      if (valid) api('/api/style-library/' + expected).then(value => {
        if (!active() || scene.style_recipe_id !== expected || revision !== selectionRevision) return;
        const recipe = L.detail(value); if (recipe.id !== expected) throw new Error('The server returned a different recipe.');
        scene.style_detail = recipe; emitStyleRecipeLoaded(recipe); refresh();
      }).catch(error => { if (active() && scene.style_recipe_id === expected && revision === selectionRevision) status.textContent = error.message + ' Clear the recipe or look it up again before preparing.'; });
    }
    return {element:panel,refresh};
  }
  function drawTimeline() {
    for (const catalog of state.styleCatalogs) catalog.dispose(); state.styleCatalogs = [];
    const version = ++state.timelineVersion;
    const timelineEl = optional$('timeline'), tracksEl = optional$('timeline-tracks');
    if (timelineEl) timelineEl.replaceChildren();
    if (tracksEl) tracksEl.replaceChildren();
    if (!state.scenes.length) { if (timelineEl) timelineEl.append(node('p','Prepare your script to edit its narration, scene timing and visuals.','scene-empty')); update(); return; }
    if (tracksEl) {
      for (const title of ['Scenes']) {
        const row = node('div',undefined,'timeline-track'); row.append(node('span',title,'track-label'));
        state.scenes.forEach((scene,index) => {
          const button = node('button',title === 'Scenes' ? (index + 1) + ' · ' + (scene.duration || 'Auto') : String(index + 1),'track-segment');
          button.type = 'button'; button.dataset.scene = String(index);
          button.onclick = () => { const card = optional$('editor-scene-'+index); card?.scrollIntoView?.({behavior:'smooth',block:'start'}); card?.focus?.(); seekScene(index); }; row.append(button);
        });
        tracksEl.append(row);
      }
    }
    if (!timelineEl) { update(); return; }
    state.scenes.forEach((scene,index) => {
      let stylePanel;
      const card = node('article',undefined,'scene-card'); card.draggable = true; card.id = 'editor-scene-'+index; card.setAttribute('tabindex','-1');
      card.ondragstart = event => { if (state.busy) return event.preventDefault(); event.dataTransfer.setData('text/plain',String(index)); };
      card.ondragover = event => event.preventDefault();
      card.ondrop = event => { event.preventDefault(); reorder(Number(event.dataTransfer.getData('text/plain')),index); };
      const heading = node('div',undefined,'row spread'), counter = node('span',V.characters(scene.narration) + ' / ' + limits().max_scene_characters,'scene-counter');
      heading.append(node('h3','Scene ' + (index + 1)),counter); card.append(heading);
      const review = node('p',V.visualReviewText(scene.visual_review),'scene-visual-review');
      const clearVisualReview = () => { delete scene.visual_review; review.textContent = 'Visual direction changed. Prepare this scene again to review the current suggestion.'; };
      const narration = node('textarea'); narration.value = scene.narration; narration.rows = 3; narration.setAttribute('aria-label','Narration for scene ' + (index + 1));
      narration.oninput = () => { scene.narration = narration.value; counter.textContent = V.characters(narration.value) + ' / ' + limits().max_scene_characters; counter.className = 'scene-counter' + (V.characters(narration.value) > limits().max_scene_characters ? ' danger' : ''); clearVisualReview(); syncScript(); invalidate(); stylePanel?.refresh(); };
      card.append(narration);
      const direction = node('div',undefined,'scene-direction'), subjectBox = node('div'), subjectLabel = node('label','Visual subject'), subject = node('select');
      subject.id = 'scene-' + index + '-visual-kind'; subjectLabel.htmlFor = subject.id;
      for (const kind of V.VISUAL_KINDS) { const option = node('option',V.VISUAL_LABELS[kind]); option.value = kind; subject.append(option); }
      subject.value = scene.visual_kind || 'auto'; subject.onchange = () => { scene.visual_kind = subject.value; clearVisualReview(); invalidate(); };
      subjectBox.append(subjectLabel,subject); direction.append(subjectBox);
      const headlineBox = node('div'), headlineLabel = node('label','Short headline · optional'), headline = node('input');
      headline.id = 'scene-' + index + '-headline'; headlineLabel.htmlFor = headline.id; headline.type = 'text'; headline.maxLength = 72; headline.value = scene.headline || ''; headline.placeholder = 'Auto headline from narration';
      headline.oninput = () => { scene.headline = headline.value; clearVisualReview(); invalidate(); };
      headlineBox.append(headlineLabel,headline); direction.append(headlineBox); card.append(direction,review);
      if (scene.media_asset_id) {
        const mediaBox = node('div',undefined,'scene-media'), mediaHeading = node('p','Imported media · '+scene.media_asset_id.slice(0,8),'scene-media-title');
        mediaBox.append(mediaHeading,node('p','Source audio is muted. Narration sets the scene length; a short clip holds its final frame. Palette choices affect the overlay and letterbox, not the footage.','muted-note'));
        const fitLabel = node('label','Framing'), fit = node('select'); fit.id = 'scene-'+index+'-media-fit'; fitLabel.htmlFor = fit.id;
        for (const [value,label] of [['cover','Fill frame · crop edges'],['contain','Fit inside · keep entire picture']]) { const option = node('option',label); option.value = value; fit.append(option); }
        fit.value = scene.media_fit || 'cover'; fit.onchange = () => { scene.media_fit = fit.value; invalidate(); };
        const startLabel = node('label','Source start · seconds'), start = node('input'); start.type = 'number'; start.min = 0; start.max = 240; start.step = '0.1'; start.id = 'scene-'+index+'-media-start'; startLabel.htmlFor = start.id; start.value = scene.media_start || 0;
        start.oninput = () => { scene.media_start = start.value === '' ? 0 : Number(start.value); invalidate(); };
        const remove = node('button','Remove media'); remove.type = 'button'; remove.onclick = () => { if (state.busy || state.blocked || !canEdit()) return; for (const key of ['media_asset_id','media_fit','media_start']) delete scene[key]; clearVisualReview(); invalidate(); drawTimeline(); };
        mediaBox.append(fitLabel,fit,startLabel,start,remove); card.append(mediaBox);
      }
      stylePanel = sceneStyle(scene,index,version); card.append(stylePanel.element);
      const grid = node('div',undefined,'scene-options');
      const durationBox = node('div'), durationLabel = node('label','Minimum seconds · 0 = auto'), duration = node('input'); duration.id = 'scene-' + index + '-duration'; durationLabel.htmlFor = duration.id;
      duration.type = 'number'; duration.min = 0; duration.max = limits().max_duration_seconds; duration.step = '0.1'; duration.value = scene.duration ?? 0;
      duration.oninput = () => { scene.duration = duration.value === '' ? '' : Number(duration.value); invalidate(); };
      durationBox.append(durationLabel,duration); grid.append(durationBox);
      for (const [key,options] of [['transition',V.TRANSITIONS],['visual',V.VISUALS]]) {
        const box = node('div'), label = node('label',key === 'transition' ? 'Accent transition' : 'Legacy motion / abstract 3D'), select = node('select'); select.id = 'scene-' + index + '-' + key; label.htmlFor = select.id;
        for (const choice of options) { const option = node('option',choice === 'cube3d' ? 'Abstract 3D cube' : choice === 'torus3d' ? 'Abstract 3D torus' : choice.charAt(0).toUpperCase() + choice.slice(1)); option.value = choice; select.append(option); }
        select.value = scene[key] || options[0]; select.onchange = () => { scene[key] = select.value; clearVisualReview(); invalidate(); }; box.append(label,select); grid.append(box);
      }
      card.append(grid); const actions = node('div',undefined,'row scene-actions');
      for (const [label,offset] of [['Move up',-1],['Move down',1],['Delete',0]]) {
        const button = node('button',label); button.type = 'button'; button.disabled = offset < 0 && index === 0 || offset > 0 && index === state.scenes.length - 1;
        button.onclick = () => { if (state.busy || state.blocked || !canEdit()) return; if (offset) reorder(index,index + offset); else removeScene(index); }; actions.append(button);
      }
      card.append(actions); timelineEl.append(card);
    });
    update();
  }
  async function prepareScenes(withQuote=true,allowStyleReset=false) {
    if (requiresSceneRebuild() && !allowStyleReset) throw new Error('The complete script no longer matches scenes with media or style choices. Choose “'+rebuildLabel()+'”, or edit narration in the scene cards to keep those choices.');
    const body = preparationInput(), ticket = state.prepareRequests.begin(body);
    state.quotes.invalidate(); state.fit = null; message('Preparing the complete script with a ' + body.target_seconds + '-second ' + (body.pacing_mode === 'natural' ? 'maximum' : 'exact target') + '…');
    const result = await api('/api/script/prepare',body);
    if (result.target_seconds !== body.target_seconds) throw new Error('The server returned a different video target. Review your selected duration and try again.');
    if (V.pacingMode(result.pacing_mode) !== body.pacing_mode) throw new Error('The server returned a different pacing mode. Prepare the current settings again.');
    const scenes = V.scenes(result.scenes,body.target_seconds,limits());
    if (!V.aligned(body.script,scenes)) throw new Error('Preparation did not preserve the complete script. Your text is still in the editor; review it before continuing.');
    if (body.storyboard?.some(scene => scene.style_recipe_id !== undefined) && (scenes.length !== body.storyboard.length || scenes.some((scene,index) => V.stable(V.styleRecipeFields(scene)) !== V.stable(V.styleRecipeFields(body.storyboard[index]))))) throw new Error('Preparation did not preserve your scene style choices. Your current timeline has been kept; prepare again before rendering.');
    if (body.storyboard?.some(scene => scene.media_asset_id !== undefined) && (scenes.length !== body.storyboard.length || scenes.some((scene,index) => V.stable(V.mediaFields(scene)) !== V.stable(V.mediaFields(body.storyboard[index]))))) throw new Error('Preparation did not preserve your imported media. Your current timeline has been kept; prepare again before rendering.');
    const fit = V.fitReport(result.fit_report,body,scenes.length);
    if (body.pacing_mode === 'natural' && !fit) throw new Error('Natural narration needs a current server pacing estimate. Prepare the script again.');
    if (!state.prepareRequests.accept(ticket,preparationInput(),result)) throw new Error('The script or duration changed during preparation. Prepare the current text again.');
    state.scenes = scenes.map((scene,index) => {
      const styleReview = scene.style_recipe_id !== undefined && L ? L.review(result.scenes[index]?.style_review,scene) : undefined;
      if (styleReview?.palette) emitStyleRecipeLoaded(styleReview);
      else if (result.scenes[index]?.style_review?.palette) emitStyleRecipeLoaded({id:result.scenes[index].style_review.id ?? scene.style_recipe_id,...result.scenes[index].style_review});
      return {...scene,visual_review:V.visualReview(result.scenes[index]?.visual_review),...(styleReview !== undefined ? {style_review:styleReview} : {})};
    }); state.preparationFingerprint = V.stable(preparationInput());
    state.fit = fit;
    state.estimate = typeof result.estimated_speech_seconds === 'number' && Number.isFinite(result.estimated_speech_seconds) ? result.estimated_speech_seconds : null;
    state.warnings = Array.isArray(result.warnings) ? result.warnings.map(String) : [];
    if (!body.storyboard) emitScenesMutated({type:'reset'});
    drawTimeline();
    message('Prepared ' + scenes.length + ' scenes with ' + V.pacingLabel(body.pacing_mode).toLowerCase() + '. Review the estimated timing beside Queue; actual voice synthesis determines fit.');
    if (withQuote) await quoteRender(false);
  }
  async function quoteRender(ensurePreparation=true) {
    if (ensurePreparation && !prepared()) await prepareScenes(false);
    const body = renderSpec(), ticket = state.quotes.begin(body);
    setText('quote-cost','Calculating…'); setText('quote-detail','Waiting for the server’s scene-based credit quote.');
    const result = await api('/api/projects/quote',body), credits = Number(result.credits ?? result.cost);
    if (!Number.isFinite(credits) || credits < 0) throw new Error('The server did not return a valid render credit quote.');
    if (result.target_seconds !== undefined && result.target_seconds !== body.target_seconds) throw new Error('The quote used a different video length. Refresh it before rendering.');
    if (V.pacingMode(result.pacing_mode) !== body.pacing_mode) throw new Error('The quote used a different pacing mode. Refresh it before rendering.');
    if (!state.quotes.accept(ticket,renderSpec(),{...result,credits})) throw new Error('Settings changed while the quote was calculated. Request a new quote.');
    update();
  }
  function planInput() {
    return {topic:optional$('topic')?.value ?? '',audience:optional$('audience')?.value ?? '',language:optional$('language')?.value ?? 'en',duration:V.target(optional$('target-seconds')?.value ?? '',limits()),pacing_mode:V.pacingMode(optional$('pacing-mode')?.value ?? 'exact'),speed:Number(optional$('speed')?.value ?? 0),...modelSelection().payload,voice_provider:optional$('voice_provider')?.value ?? 'offline',voice_gender:optional$('voice_gender')?.value ?? 'female'};
  }
  async function generatePlan() {
    const selected = modelSelection(), body = planInput();
    const snapshot = V.stable(body), originalScript = optional$('s')?.value ?? '';
    setText('planstatus','Generating with ' + selected.label + ' for ' + body.duration + ' seconds…');
    const result = await api('/api/plan',body,{timeout:M ? M.timeoutMs(selected) : 45000,inference:selected.provider !== 'template'});
    const current = planInput();
    if (snapshot !== V.stable(current) || originalScript !== (optional$('s')?.value ?? '')) throw new Error('The prompt, script, voice, model route or duration changed while Director was planning. Your current script is unchanged. Generate again for the current settings.');
    if (M && !M.matchesSource(result,selected)) throw new Error('Director returned a different model snapshot. Your current script is unchanged. Refresh model settings before trying again.');
    if (result.target_seconds !== body.duration) throw new Error('Director returned a different target. Your current script has been kept.');
    if (V.pacingMode(result.pacing_mode) !== body.pacing_mode) throw new Error('Director returned a different pacing mode. Your current script has been kept.');
    const scenes = V.scenes(result.scenes,body.duration,limits()), text = scenes.map(scene => scene.narration).join('\n'); V.script(text,limits());
    state.scenes = scenes; const sEl = optional$('s'); if (sEl) sEl.value = text;
    state.modelSource = selected.provider === 'connection' ? Object.fromEntries(['connection_id','connection_revision','route_revision','adapter','model','transport'].map(key => [key,result.model_source[key]])) : null;
    state.modelScript = text; emitScenesMutated({type:'reset'}); invalidate(); drawTimeline();
    setText('planstatus',(M ? M.sourceLabel(result) : 'Offline template') + ' storyboard · ' + V.pacingLabel(body.pacing_mode) + ' · ' + body.duration + ' seconds selected. Review the complete script and each scene.');
    await prepareScenes(true);
  }
  async function run(operation) {
    if (state.busy || state.blocked || !canEdit()) return;
    state.busy = true; update();
    try { await operation(); } catch (error) { message(error.message,true); }
    finally { state.busy = false; update(); }
  }
  function requestKey() { return crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(20)),value => value.toString(16).padStart(2,'0')).join(''); }
  async function queueRender() {
    const body = renderSpec(), quote = state.quotes.read(body);
    if (!prepared() || !quote) throw new Error('Prepare and quote this exact script, timeline and duration before rendering.');
    if (Number.isFinite(state.balance) && quote.credits > state.balance) throw new Error('There are not enough available credits for this render.');
    const fingerprint = V.stable(body);
    if (state.renderFingerprint !== fingerprint) { state.renderFingerprint = fingerprint; state.renderKey = requestKey(); }
    const project = await api('/api/projects',body,{headers:{'Idempotency-Key':state.renderKey}});
    state.active = project.id; if (project.id && project.status) previousProjectStatuses.set(project.id,project.status);
    state.renderKey = ''; state.renderFingerprint = ''; state.quotes.invalidate();
    await refreshProjects({force:true});
    try { const balance = await api('/api/billing'); state.balance = Number.isFinite(Number(balance.available)) ? Number(balance.available) : null; } catch (_) { state.balance = null; }
    setText('quote-cost','Render queued'); setText('quote-detail','Get a fresh quote if you want to queue another version.');
    message('Queued “' + body.title + '” with a ' + body.target_seconds + '-second ' + (body.pacing_mode === 'natural' ? 'maximum and natural narration.' : 'exact target.') + ' Progress below comes from the render worker.');
  }
  function showReference() {
    const paletteEl = optional$('palette'); if (!paletteEl) return;
    paletteEl.replaceChildren(); const ref = state.styles.find(item => item.id === optional$('refstyle')?.value);
    if (!ref) return;
    for (const color of ref.palette || []) if (/^[A-Fa-f0-9]{6}$/.test(String(color))) { const swatch = node('span',undefined,'swatch'); swatch.style.backgroundColor = '#' + color; swatch.title = '#' + color; paletteEl.append(swatch); }
    if (/^[a-f0-9]{32}$/.test(ref.id)) { const link = node('a','Download style JSON'); link.href = '/styles/' + ref.id + '.json'; link.download = 'style.json'; paletteEl.append(link); }
    const cuts = Array.isArray(ref.cut_candidates) ? ref.cut_candidates.length : 0;
    paletteEl.append(node('small','Estimated cuts: ' + cuts + ' · Motion: ' + (ref.motion_score ?? 'not measured')));
  }
  async function loadStyles() {
    state.styles = await api('/api/styles'); const select = optional$('refstyle'); if (!select) return;
    const previous = select.value; select.replaceChildren();
    const blank = node('option','Built-in style'); blank.value = ''; select.append(blank);
    for (const style of state.styles) { const option = node('option',style.name); option.value = style.id; select.append(option); }
    if (previous && !state.styles.some(item => item.id === previous)) { const missing = node('option','Saved reference unavailable — choose another'); missing.value = previous; select.append(missing); }
    select.value = previous; showReference();
  }
  async function analyzeReference() {
    const file = optional$('reference')?.files?.[0], name = (optional$('refname')?.value ?? '').trim();
    if (!file) throw new Error('Choose a reference video first.');
    if (!file.size || file.size > 100 * 1024 * 1024) throw new Error('Choose a reference video up to 100 MiB.');
    if (!name || name.length > 100 || /[^\x20-\x7e]/.test(name)) throw new Error('Use a style name of 1–100 plain ASCII characters for the upload header.');
    setText('refstatus','Analyzing the reference video…');
    try {
      const result = await api('/api/styles',file,{raw:true,headers:{'X-Style-Name':name},timeout:90000});
      await loadStyles(); const refstyleEl = optional$('refstyle'); if (refstyleEl) refstyleEl.value = result.id; showReference(); invalidate(); setText('refstatus','Reference style saved and selected.');
    } catch (error) { setText('refstatus',error.message); throw error; }
  }
  function updatePreview(resetLiveMode=false) {
    if (resetLiveMode) window.StudioLivePreview?.setMode?.('render');
    const project = state.projects.find(item => item.id === state.active);
    const chaptersEl = optional$('render-chapters');
    if (chaptersEl) chaptersEl.replaceChildren();
    if (!project) { renderTiming('measured-summary',null); renderTiming('visual-summary',null); return; }
    setText('selected',project.title || 'Untitled project');
    const progress = typeof project.progress === 'number' && Number.isFinite(project.progress) ? ' · ' + project.progress + '%' : '';
    setText('preview-state',project.error || project.status + (['rendering','running'].includes(project.status) ? progress : '') + (project.target_seconds ? ' · ' + (project.pacing_mode === 'natural' ? 'Maximum ' : 'Target ') + project.target_seconds + ' sec' : ''));
    renderTiming('measured-summary',V.measuredDisplay(project));
    renderTiming('visual-summary',V.visualSyncDisplay(project));
    const ready = project.status === 'ready' && /^[a-f0-9]{32}$/.test(project.id);
    const liveOverride = !resetLiveMode && window.StudioLivePreview?.getState?.().mode === 'live';
    const video = optional$('v'), dlEl = optional$('download'), subsEl = optional$('subs'), sceneJsonEl = optional$('scene-json');
    if (video) video.hidden = !ready || liveOverride;
    if (dlEl) dlEl.hidden = !ready;
    if (subsEl) subsEl.hidden = !ready;
    if (sceneJsonEl) sceneJsonEl.hidden = !ready;
    if (ready) {
      const base = '/projects/' + project.id + '/';
      if (video && video.getAttribute('src') !== base + 'video.mp4') video.src = base + 'video.mp4';
      if (dlEl) dlEl.href = base + 'video.mp4';
      if (subsEl) subsEl.href = base + 'captions.srt';
      if (sceneJsonEl) sceneJsonEl.href = base + 'scene-manifest.json';
      const chapters = V.renderChapters(project);
      if (chapters.length && chaptersEl) {
        chaptersEl.append(node('p','Navigate this rendered video','muted-note'));
        for (const chapter of chapters) {
          const button = node('button','Scene '+chapter.scene+' · '+Number(chapter.start.toFixed(2))+'s'); button.type = 'button';
          button.onclick = () => { if (state.active === project.id && video && Number.isFinite(video.duration)) video.currentTime = Math.min(chapter.start,video.duration); };
          chaptersEl.append(button);
        }
      }
    } else if (video && video.hasAttribute('src')) { video.pause(); video.removeAttribute('src'); video.load(); }
  }
  function renderProjects(resetLiveMode=false) {
    const list = optional$('list');
    if (list) {
      list.replaceChildren();
      for (const project of state.projects) {
        const card = node('article',undefined,'project-card'), heading = node('div',undefined,'row spread');
        heading.append(node('span',project.status,'badge ' + project.status),node('small',project.target_seconds ? V.durationLabel(project.target_seconds) + (project.pacing_mode === 'natural' ? ' maximum · Natural narration' : ' · Exact length') : 'Legacy / automatic duration'));
        card.append(heading,node('h3',project.title || 'Untitled project'),node('small',(project.scenes?.length || 0) + ' scenes · ' + (project.style || 'custom') + ' style'));
        if (['queued','rendering','running'].includes(project.status) && typeof project.progress === 'number' && Number.isFinite(project.progress)) { const progress = node('progress'); progress.max = 100; progress.value = project.progress; progress.setAttribute('aria-label','Worker progress for ' + (project.title || 'project')); card.append(progress); }
        if (project.error) card.append(node('p',project.error,'project-error'));
        const measured = V.measuredText(project); if (measured) card.append(node('p',measured,'preview-note'));
        const actions = node('div',undefined,'row actions'), view = node('button',project.status === 'ready' ? 'Preview' : 'View status'); view.type = 'button'; view.onclick = () => { state.active = project.id; updatePreview(true); drawTimeline(); }; actions.append(view);
        const edit = node('button','Edit copy'); edit.type = 'button'; edit.dataset.edit = 'true'; edit.disabled = !canEdit(); edit.onclick = () => requestProjectEdit(project).catch(error => message(error.message,true)); actions.append(edit); card.append(actions); list.append(card);
      }
      if (!state.projects.length) list.append(node('p','Your queued and completed videos will appear here.','scene-empty'));
    }
    updatePreview(resetLiveMode);
  }
  let refreshPromise = null, refreshTrailing = false;
  async function refreshProjects(options={}) {
    const force = Boolean(options && options.force);
    if (refreshPromise) {
      if (force) refreshTrailing = true;
      try { await refreshPromise; return; }
      catch (error) { if (!force) throw error; }
      if (refreshPromise) return refreshPromise;
    }
    const runLoop = async () => {
      state.refreshing = true;
      try {
        do {
          refreshTrailing = false;
          const nextProjects = await api('/api/projects');
          const activePrev = state.active ? previousProjectStatuses.get(state.active) : null;
          state.projects = nextProjects;
          const activeNext = state.active ? nextProjects.find(item => item.id === state.active) : null;
          const transitionedToReady = Boolean(activeNext && activeNext.status === 'ready' && ['queued','rendering','running'].includes(activePrev));
          for (const item of nextProjects) if (item?.id && item?.status) previousProjectStatuses.set(item.id,item.status);
          renderProjects(transitionedToReady);
        } while (refreshTrailing);
      }
      finally { refreshTrailing = false; state.refreshing = false; refreshPromise = null; update(); }
    };
    refreshPromise = runLoop();
    return refreshPromise;
  }
  async function requestProjectEdit(project) {
    if (projectEditPending || state.busy || state.blocked || !canEdit()) return false;
    projectEditPending = true;
    try {
      if (projectEditGuard && !state.loading) await projectEditGuard();
      if (state.busy || state.blocked || !canEdit()) throw new Error('The workspace changed while saving. Your current draft was kept.');
      loadProject(project);
      return true;
    } finally { projectEditPending = false; }
  }
  function loadProject(project) {
    state.projectEditEpoch++;
    state.modelSource = null; state.modelScript = '';
    const mode = V.copyPacing(project), defaults = {style:'cinematic',transition:'fade',language:'en',voice_provider:'offline',voice_gender:'female',voice_name:'',aspect_ratio:'9:16',music_mood:'cinematic',speed:0,alignment:'native',caption_mode:'karaoke',voice_volume:1,music_volume:1};
    for (const [key,value] of Object.entries(defaults)) { const el = optional$(key); if (el) el.value = project[key] ?? value; }
    const pacingEl = optional$('pacing-mode'); if (pacingEl) pacingEl.value = mode;
    const titleEl = optional$('t'); if (titleEl) titleEl.value = project.title || 'Edited video';
    const musicEl = optional$('music'); if (musicEl) musicEl.checked = project.music !== false;
    const sfxEl = optional$('sfx'); if (sfxEl) sfxEl.checked = project.sfx !== false;
    const reference = typeof project.reference_style === 'string' ? project.reference_style : project.reference_style?.id || '';
    const refEl = optional$('refstyle');
    if (reference && refEl && !Array.from(refEl.options).some(option => option.value === reference)) { const missing = node('option','Original reference style unavailable'); missing.value = reference; refEl.append(missing); }
    if (refEl) refEl.value = reference; showReference();
    const narration = Array.isArray(project.scenes) ? project.scenes : [];
    state.scenes = narration.map((text,index) => ({transition:project.transition || 'fade',visual:'orbit',duration:0,...(project.storyboard?.[index] || {}),narration:typeof text === 'string' ? text : text.narration || ''}));
    syncScript();
    const duration = V.legacyDuration(project,limits()), targetEl = optional$('target-seconds'); if (targetEl) targetEl.value = duration.seconds === null ? '' : duration.seconds; syncPreset();
    const legacyNoteEl = optional$('legacy-note');
    if (legacyNoteEl) { legacyNoteEl.hidden = false; legacyNoteEl.textContent = 'Editing a copy of “' + (project.title || 'Untitled project') + '”. ' + V.pacingLabel(mode) + '. ' + (duration.message || 'Using its saved ' + duration.seconds + '-second ' + (mode === 'natural' ? 'maximum.' : 'target.') + ' Review the script and timeline before queuing a new render.'); }
    state.active = project.id; state.preparationFingerprint = ''; state.estimate = null; state.fit = null; state.warnings = []; emitScenesMutated({type:'reset'}); invalidate(); drawTimeline(); updatePreview(true);
    optional$('creator-form')?.scrollIntoView?.({behavior:'smooth',block:'start'}); message('Project settings loaded as an editable copy. Prepare and quote the complete script before rendering.');
  }
  function restoreDocument(value,readOnly=false) {
    if (state.busy || state.blocked || !canEdit() && !readOnly || state.loading) throw new Error('Wait for the current request before loading this draft.');
    if (!value || !value.settings || !Array.isArray(value.scenes) || value.scenes.length > 40 || draftSettings.some(key => !Object.prototype.hasOwnProperty.call(value.settings,key))) throw new Error('This draft is incomplete or unsupported.');
    const document = copy(value);
    for (const key of draftSettings) {
      const control = optional$(({title:'t',script:'s',reference_style:'refstyle',target_seconds:'target-seconds',pacing_mode:'pacing-mode'})[key] || key);
      if (!control) continue;
      if (key === 'reference_style' && document.settings[key] && !Array.from(control.options).some(option => option.value === document.settings[key])) { const missing = node('option','Saved reference unavailable'); missing.value = document.settings[key]; control.append(missing); }
      if (['music','sfx'].includes(key)) control.checked = document.settings[key];
      else control.value = document.settings[key] ?? '';
    }
    for (const [key, fallback] of Object.entries(optionalDraftDefaults)) {
      const control = optional$(key);
      if (control) control.value = document.settings[key] ?? fallback;
    }
    for (const scene of document.scenes) {
      if (scene?.style_review?.palette) emitStyleRecipeLoaded({id:scene.style_review.id ?? scene.style_recipe_id,...scene.style_review});
      if (scene?.style_detail?.palette) emitStyleRecipeLoaded({id:scene.style_detail.id ?? scene.style_recipe_id,...scene.style_detail});
    }
    state.scenes = document.scenes.map(scene => Object.fromEntries(authoredSceneKeys.filter(key => scene[key] !== undefined).map(key => [key,scene[key]])));
    state.modelSource = null; state.modelScript = ''; state.estimate = null; state.warnings = [];
    const legacyNoteEl = optional$('legacy-note'); if (legacyNoteEl) legacyNoteEl.hidden = true; syncPreset(); showReference(); emitScenesMutated({type:'reset'}); invalidate(); drawTimeline();
    message('Draft restored. Prepare and quote the current settings before rendering.');
  }
  // The workbench reuses this controller, including its role checks, stale-result
  // guards and immutable render submission. No second rendering implementation.
  window.StudioCreator = Object.freeze({
    snapshot,
    styles:() => copy(state.styles || []),
    subscribe(listener) { if (typeof listener !== 'function') throw new Error('Invalid workspace listener'); subscribers.add(listener); listener(snapshot()); return () => subscribers.delete(listener); },
    document:() => copy(draftDocument()),
    beforeProjectEdit(handler) { if (typeof handler !== 'function') throw new Error('Invalid draft preservation handler.'); projectEditGuard = handler; },
    restore:restoreDocument,
    refresh:refreshProjects,
    message,
    api,
    reorder,
    selectScene(index,seekOrOpts=true) {
      if (!Number.isInteger(index) || index < 0 || index >= state.scenes.length) return;
      const isObj = !!seekOrOpts && typeof seekOrOpts === 'object';
      const seek = isObj ? seekOrOpts.seek !== false : Boolean(seekOrOpts);
      const focus = isObj ? seekOrOpts.focus !== false : true;
      if (seek) seekScene(index);
      if (focus) { const card = optional$('editor-scene-'+index); card?.focus?.(); }
    },
    removeScene,
    useMedia(index,asset) {
      if (state.busy || state.blocked || !canEdit() || !Number.isInteger(index) || !state.scenes[index]) throw new Error('Prepare and select a scene before adding media.');
      if (!asset || !['image','video'].includes(asset.kind)) throw new Error('Choose an imported image or video.');
      const fields = V.mediaFields({media_asset_id:asset.id,media_fit:'cover',media_start:0});
      Object.assign(state.scenes[index],fields); delete state.scenes[index].visual_review;
      invalidate(); drawTimeline(); message('Media added to scene '+(index+1)+'. Prepare and render to see the full composition.');
    },
    viewProject(id,edit=false) {
      const project = state.projects.find(item => item.id === id); if (!project || state.busy || state.blocked) return;
      if (edit) return requestProjectEdit(project);
      else { state.active = project.id; updatePreview(true); drawTimeline(); }
    },
    jobAction(id,action) {
      if (!['retry','cancel'].includes(action) || !state.projects.some(item => item.id === id)) return;
      return run(async () => { await api('/api/jobs/action',{id,action}); await refreshProjects({force:true}); message(action === 'cancel' ? 'Render cancelled.' : 'Render retry queued.'); });
    },
    action(action) {
      const actions = {prepare:() => prepareScenes(true,true),quote:() => quoteRender(true),render:queueRender,director:generatePlan};
      if (!actions[action]) throw new Error('Unknown studio action.');
      return run(actions[action]);
    }
  });
  async function initialize() {
    try {
      state.context = await window.studioWorkspace.ready; setText('workspace-name',state.context.name); setText('role-badge',state.context.role);
      setText('role-note',canEdit() ? 'You can create and render in this workspace.' : 'You can view and download existing projects.');
      state.caps = V.capabilities(await api('/api/video/capabilities'));
      const pacingEl = optional$('pacing-mode');
      if (pacingEl) {
        pacingEl.value = state.caps.default_pacing_mode;
        for (const option of pacingEl.options) option.disabled = !state.caps.pacing_modes.includes(option.value);
      }
      const targetEl = optional$('target-seconds');
      if (targetEl) {
        targetEl.min = state.caps.min_duration_seconds; targetEl.max = state.caps.max_duration_seconds; targetEl.value = state.caps.default_duration_seconds;
      }
      syncPreset();
      setText('script-help','Up to ' + state.caps.max_script_characters.toLocaleString() + ' characters. Preparation supports up to ' + state.caps.max_scenes + ' scenes of ' + state.caps.max_scene_characters + ' characters each. Long narration is never silently shortened.');
      const results = await Promise.allSettled([loadStyles(),refreshProjects(),api('/api/billing'),M ? refreshModels() : Promise.resolve()]);
      if (results[0].status === 'rejected') setText('refstatus',results[0].reason.message);
      if (results[1].status === 'rejected') message(results[1].reason.message,true);
      if (results[2].status === 'fulfilled') { const available = results[2].value.available; state.balance = available !== null && available !== undefined && Number.isFinite(Number(available)) ? Number(available) : null; }
      const requested = new URL(location.href || 'http://studio.local/creator').searchParams.get('edit');
      if (requested) {
        const project = /^[a-f0-9]{32}$/.test(requested) ? state.projects.find(item => item.id === requested) : null;
        if (!project) message('That project is unavailable in this workspace. Choose a project below to edit a copy.',true);
        else if (!canEdit()) { state.active = project.id; updatePreview(true); message('Your role can preview this project. An Editor, Admin or Owner can edit a copy.'); }
        else await requestProjectEdit(project);
      }
    } catch (error) { message(error.message,true); }
    finally { state.loading = false; update(); }
  }
  const onControl = (id, fn) => { const el = optional$(id); if (el) fn(el); };
  onControl('duration-preset', el => { el.onchange = () => { const targetEl = optional$('target-seconds'); if (el.value !== 'custom') { if (targetEl) targetEl.value = el.value; } else targetEl?.focus(); invalidate(); }; });
  onControl('target-seconds', el => { el.addEventListener('input',() => { syncPreset(); invalidate(); }); });
  onControl('pacing-mode', el => { el.addEventListener('change',invalidate); });
  onControl('s', el => { el.addEventListener('input',() => { state.modelSource = null; state.modelScript = ''; invalidate(); }); });
  for (const id of ['t','style','transition','language','voice_provider','voice_gender','voice_name','aspect_ratio','music_mood','speed','alignment','caption_mode','voice_volume','music_volume','music','sfx']) onControl(id, el => el.addEventListener(['t','speed','voice_volume','music_volume'].includes(id) ? 'input' : 'change',invalidate));
  onControl('refstyle', el => { el.onchange = () => { showReference(); invalidate(); }; });
  onControl('prepare', el => { el.onclick = () => run(() => prepareScenes(true,true)); });
  onControl('reprepare', el => { el.onclick = () => run(() => prepareScenes(true,true)); });
  onControl('quote', el => { el.onclick = () => run(() => quoteRender(true)); });
  onControl('generate', el => { el.onclick = () => run(generatePlan); });
  onControl('analyze', el => { el.onclick = () => run(analyzeReference); });
  onControl('provider', el => { el.addEventListener('change',update); });
  onControl('refresh-models', el => { el.onclick = () => { if (!state.busy) refreshModels(); }; });
  onControl('addscene', el => { el.onclick = () => { if (state.busy || !canEdit() || state.scenes.length >= limits().max_scenes) return; state.scenes.push({narration:'New scene',duration:0,transition:optional$('transition')?.value ?? 'fade',visual:'orbit'}); syncScript(); invalidate(); drawTimeline(); }; });
  onControl('clear-script', el => { el.onclick = () => { if (state.busy) return; const sEl = optional$('s'); if (sEl) sEl.value = ''; state.scenes = []; state.modelSource = null; state.modelScript = ''; state.preparationFingerprint = ''; emitScenesMutated({type:'reset'}); invalidate(); drawTimeline(); message('Script cleared. Write the complete narration for your next video.'); }; });
  onControl('creator-form', el => { el.onsubmit = event => { event.preventDefault(); run(queueRender); }; });
  onControl('refresh-projects', el => { el.onclick = () => refreshProjects().catch(error => message(error.message,true)); });
  onControl('logout', el => { el.onclick = async () => { el.disabled = true; try { await api('/auth/logout',{}); location.assign('/'); } catch (error) { el.disabled = false; message(error.message,true); } }; });
  setInterval(() => { if (!document.hidden && !state.busy && !state.loading && !state.blocked) refreshProjects().catch(error => message(error.message,true)); },5000);
  initialize();
})();
