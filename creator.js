/* Complete-script creator: explicit pacing, 1–240 s targets and real quotes. */
(() => {
  'use strict';
  const V = window.StudioVideo, M = window.StudioModels, L = window.StudioStyleLibrary, $ = id => document.getElementById(id);
  if (!V) { $('status').textContent = 'The video controls could not be loaded. Reload this page.'; return; }
  const node = (tag,text,cls) => { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; if (cls) value.className = cls; return value; };
  const state = {context:null,caps:null,scenes:[],projects:[],styles:[],active:null,busy:false,loading:true,refreshing:false,blocked:false,balance:null,
    modelRoute:null,modelLoading:false,modelError:'',modelSource:null,modelScript:'',preparationFingerprint:'',estimate:null,fit:null,warnings:[],prepareRequests:V.requestState(),quotes:V.requestState(),renderKey:'',renderFingerprint:'',timelineVersion:0,styleCatalogs:[],projectEditEpoch:0};
  const subscribers = new Set();
  let projectEditGuard = null, projectEditPending = false;
  const draftSettings = ['title','script','target_seconds','pacing_mode','style','transition','language','reference_style','voice_provider','voice_gender','speed','alignment','caption_mode','voice_volume','music_volume','music','sfx'];
  const optionalDraftDefaults = {voice_name:'',aspect_ratio:'9:16',music_mood:'cinematic'};
  const authoredSceneKeys = ['narration','duration','transition','visual','visual_kind','headline','style_recipe_id','style_recipe_mode','media_asset_id','media_fit','media_start'];
  const copy = value => JSON.parse(JSON.stringify(value));
  function draftDocument() {
    const settings = {};
    for (const key of draftSettings) {
      const control = $(({title:'t',script:'s',reference_style:'refstyle',target_seconds:'target-seconds',pacing_mode:'pacing-mode'})[key] || key);
      settings[key] = ['music','sfx'].includes(key) ? control.checked : ['target_seconds','speed','voice_volume','music_volume'].includes(key) ? (control.value === '' ? null : Number(control.value)) : control.value;
    }
    for (const [key, fallback] of Object.entries(optionalDraftDefaults)) {
      const control = $(key);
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
  function message(text,error=false) { $('status').textContent = String(text || '').slice(0,1400); $('status').className = 'status ' + (error ? 'error' : 'success'); $('status').setAttribute('role',error ? 'alert' : 'status'); }
  async function api(path,data,options={}) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(),options.timeout || 30000);
    try {
      const response = await fetch(path,{method:data === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',
        headers:{...(data === undefined || options.raw ? {} : {'Content-Type':'application/json'}),...(options.headers || {})},
        body:data === undefined ? undefined : options.raw ? data : JSON.stringify(data),signal:controller.signal});
      const result = await response.json();
      if (!response.ok) {
        if (response.status === 401) location.assign('/login.html');
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; state.prepareRequests.invalidate(); state.quotes.invalidate(); state.preparationFingerprint = ''; $('reload-notice').hidden = false; update(); }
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
    const speed = Number($('speed').value);
    if (!Number.isInteger(speed) || speed < -30 || speed > 30) throw new Error('Speaking speed must be a whole percentage from −30 to 30.');
    const mode = V.pacingMode($('pacing-mode').value);
    if (!limits().pacing_modes.includes(mode)) throw new Error('This server does not support the selected pacing mode. Reload the page.');
    return {...V.preparationBody($('s').value,$('target-seconds').value,state.scenes,$('transition').value,limits(),mode),speed,language:$('language').value,voice_provider:$('voice_provider').value,voice_gender:$('voice_gender').value};
  }
  function prepared() {
    try { return !!state.preparationFingerprint && state.preparationFingerprint === V.stable(preparationInput()); }
    catch (_) { return false; }
  }
  function requiresSceneRebuild() { return state.scenes.some(scene => scene.style_recipe_id !== undefined || scene.media_asset_id !== undefined) && !V.aligned($('s').value,state.scenes); }
  function rebuildLabel() { return state.scenes.some(scene => scene.media_asset_id) ? 'Rebuild scenes & clear media / recipes' : 'Rebuild scenes & clear recipes'; }
  function settings() {
    const title = $('t').value.trim();
    if (!title || V.characters(title) > 100) throw new Error('Use a project name with 1–100 characters.');
    const speed = Number($('speed').value), voice = Number($('voice_volume').value), music = Number($('music_volume').value);
    if (!Number.isInteger(speed) || speed < -30 || speed > 30) throw new Error('Speaking speed must be a whole percentage from −30 to 30.');
    if (![voice,music].every(value => Number.isFinite(value) && value >= 0 && value <= 2)) throw new Error('Volume must be between 0 and 2.');
    return {title,script:V.script($('s').value,limits()),target_seconds:V.target($('target-seconds').value,limits()),pacing_mode:V.pacingMode($('pacing-mode').value),
      style:$('style').value,transition:$('transition').value,language:$('language').value,
      reference_style:$('refstyle').value,voice_provider:$('voice_provider').value,voice_gender:$('voice_gender').value,
      voice_name:$('voice_name')?.value || '',aspect_ratio:$('aspect_ratio')?.value || '9:16',music_mood:$('music_mood')?.value || 'cinematic',
      speed,alignment:$('alignment').value,caption_mode:$('caption_mode').value,voice_volume:voice,music_volume:music,
      music:$('music').checked,sfx:$('sfx').checked};
  }
  function renderSpec() {
    const body = V.projectBody(settings(),state.scenes,limits());
    if (state.modelSource && state.modelScript === $('s').value) body.model_source = {...state.modelSource};
    return body;
  }
  function invalidate() {
    state.prepareRequests.invalidate(); state.quotes.invalidate();
    state.preparationFingerprint = ''; state.fit = null;
    $('quote-cost').textContent = 'Quote needs refresh'; $('quote-detail').textContent = 'Prepare or quote these updated settings before queuing.';
    update();
  }
  function renderTiming(id, view) {
    const box = $(id), fingerprint = V.stable(view);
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
    if (M) return M.selection(state.modelRoute,$('provider').value);
    if ($('provider').value !== 'template') throw new Error('Model controls did not load. Reload, or choose Offline template.');
    return {provider:'template',payload:{provider:'template'},timeout_seconds:30,label:'Offline template'};
  }
  function previewMatchesEditor() {
    try { return V.renderMatches(state.projects.find(item => item.id === state.active),renderSpec()); }
    catch (_) { return false; }
  }
  function updateStudioReview(current,gate) {
    const view = V.productionReview({current,ready:!$('render').disabled,scenes:state.scenes,fit:state.fit,message:gate,
      settings:{voice_provider:$('voice_provider').value,alignment:$('alignment').value,caption_mode:$('caption_mode').value,
        voice_volume:Number($('voice_volume').value),music_volume:Number($('music_volume').value),music:$('music').checked,sfx:$('sfx').checked}});
    const fingerprint = V.stable(view), box = $('studio-checks');
    if (box.dataset.review !== fingerprint) {
      box.dataset.review = fingerprint; box.replaceChildren();
      $('studio-review-state').textContent = view.title;
      $('studio-review-state').className = 'badge '+(view.status === 'ready' ? 'passed' : 'stale');
      for (const check of view.checks) {
        const item = node('li',undefined,'studio-check '+check.level), link = node('a',check.label);
        link.href = check.anchor; item.append(link,node('p',check.detail)); box.append(item);
      }
      $('studio-review-note').textContent = view.note;
    }
    const matches = previewMatchesEditor(), project = state.projects.find(item => item.id === state.active);
    $('preview-binding').hidden = !project || project.status !== 'ready';
    $('preview-binding').textContent = matches ? 'This completed render matches the current media settings. Scene links can seek its measured timeline.' : 'Viewing a completed version. Current editor changes are not shown in this video; queue a new render to see them. Rendered-scene buttons below always belong to this selected video.';
    $('preview-binding').className = 'preview-binding '+(matches ? 'matched' : 'changed');
    $('scene-map-note').textContent = matches ? 'Measured scene map · scene buttons open the editor card and seek this matching render.' : current ? 'Planning scene map · widths use estimated timing. Open a scene to review it; seeking starts only for a matching completed render.' : 'Planning scene map · timing needs preparation. Open a scene to review its narration and visual direction.';
    const actual = matches ? project.actual_durations : null;
    for (const button of $('timeline-tracks').querySelectorAll('button')) {
      const index = Number(button.dataset.scene), seconds = actual?.[index] ?? (current ? state.fit?.scenes?.[index]?.estimated_output_seconds : null);
      button.style.flex = String(Math.max(.2,Number(seconds) || 1));
      button.textContent = String(index+1)+(Number.isFinite(seconds) ? ' · '+Number(seconds.toFixed(1))+'s'+(matches ? '' : ' est.') : ' · Review');
      button.title = 'Open scene '+(index+1)+(matches ? ' and seek its measured render position' : ' in the storyboard');
    }
  }
  function modelStatus() {
    if (!M) { $('model-route-status').textContent = 'Offline template is available. Reload this page to load workspace model controls.'; return; }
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
  function update() {
    const unavailable = state.busy || state.loading || state.blocked || !canEdit() || !state.caps;
    $('editing-controls').disabled = unavailable;
    for (const catalog of state.styleCatalogs) catalog.update();
    $('prepare').disabled = unavailable; $('reprepare').disabled = unavailable; $('generate').disabled = unavailable;
    const rebuild = requiresSceneRebuild();
    $('style-reset-note').hidden = !rebuild;
    const resetLabel = rebuildLabel();
    $('prepare').textContent = rebuild ? resetLabel : 'Prepare scenes & quote';
    $('reprepare').textContent = rebuild ? resetLabel : 'Prepare updated script';
    if (rebuild && state.scenes.some(scene => scene.media_asset_id)) $('style-reset-note').textContent = 'The full script changed. Edit narration in its scene cards to keep selected media and styles. Rebuild creates new scenes and clears those choices.';
    try { modelSelection(); } catch (_) { $('generate').disabled = true; }
    modelStatus();
    $('analyze').disabled = unavailable; $('addscene').disabled = unavailable || state.scenes.length >= (state.caps?.max_scenes || 40);
    $('quote').disabled = unavailable; $('refresh-projects').disabled = state.busy || state.refreshing || state.blocked;
    for (const button of $('list').querySelectorAll('button')) button.disabled = state.busy || state.blocked || button.dataset.edit === 'true' && !canEdit();
    const count = V.characters($('s').value), cap = state.caps?.max_script_characters || 12000;
    $('script-count').textContent = count.toLocaleString() + ' / ' + cap.toLocaleString() + ' characters';
    $('script-count').className = 'counter' + (count > cap ? ' danger' : '');
    $('scene-count').textContent = state.scenes.length + ' / ' + (state.caps?.max_scenes || 40);
    $('voice-volume-label').textContent = Number($('voice_volume').value).toFixed(1) + '×';
    $('music-volume-label').textContent = Number($('music_volume').value).toFixed(1) + '×';
    const mode = V.pacingMode($('pacing-mode').value);
    $('target-label').textContent = V.targetLabel(mode); $('target-summary-label').textContent = mode === 'natural' ? 'Maximum video length' : 'Exact video length';
    $('pacing-help').textContent = V.pacingHelp(mode);
    let error = '', seconds = null;
    try { seconds = V.target($('target-seconds').value,state.caps || V.DEFAULTS); }
    catch (problem) { error = problem.message; }
    $('duration-label').textContent = seconds === null ? 'Choose 1–240 seconds' : V.durationLabel(seconds);
    $('target-summary').textContent = seconds === null ? 'Not chosen' : V.durationLabel(seconds);
    const minima = state.scenes.reduce((sum,scene) => sum + (typeof scene.duration === 'number' && Number.isFinite(scene.duration) ? scene.duration : 0),0);
    $('minimum-summary').textContent = 'Scene minima: ' + Number(minima.toFixed(3)) + ' seconds' + (seconds !== null ? ' inside your ' + seconds + '-second target.' : '.') + ' Zero means automatic timing.';
    if (state.scenes.length && seconds !== null) { try { V.scenes(state.scenes,seconds,state.caps || V.DEFAULTS); } catch (problem) { error = problem.message; } }
    const current = prepared();
    renderTiming('fit-summary',V.fitDisplay(current ? state.fit : null));
    $('preparation-state').textContent = current ? 'Prepared · current script' : state.scenes.length ? 'Preparation needs refresh' : 'Prepare your script';
    $('preparation-state').className = 'badge ' + (current ? 'passed' : 'stale');
    $('speech-estimate').textContent = current && Number.isFinite(state.estimate) ? '≈ ' + V.durationLabel(Number(state.estimate.toFixed(1))) : 'Not estimated';
    $('preparation-warnings').replaceChildren();
    if (current) for (const warning of state.warnings) $('preparation-warnings').append(node('li',warning));
    let quote = null;
    try { if (current) quote = state.quotes.read(renderSpec()); } catch (problem) { error = problem.message; }
    const insufficient = quote && Number.isFinite(state.balance) && quote.credits > state.balance;
    $('render').disabled = unavailable || !current || !quote || !!error || !!insufficient;
    if (quote) {
      $('quote-cost').textContent = quote.credits.toLocaleString() + (quote.credits === 1 ? ' credit' : ' credits');
      $('quote-detail').textContent = state.scenes.length + ' scenes · ' + (quote.three_d_scenes ?? state.scenes.filter(scene => (!scene.visual_kind || scene.visual_kind === 'auto') && ['cube3d','torus3d'].includes(scene.visual)).length) + ' 3D scenes · ' + seconds + '-second ' + (mode === 'natural' ? 'maximum.' : 'exact target.');
    }
    let gate = error || (quote ? 'This quote matches the current script, timeline and pacing. Actual voice measurement determines fit.' : 'Prepare the current script and refresh the server quote before rendering.');
    if (insufficient) gate = 'Your available credit balance is below this quote. Review Usage & billing on the dashboard.';
    if (!canEdit() && state.context) gate = 'Your Viewer role can preview and download projects. An Editor, Admin or Owner can prepare and render videos.';
    if (state.loading) gate = 'Loading video capabilities…';
    if (state.busy) gate = 'Completing the current request…';
    if (state.blocked) gate = 'This page belongs to a different workspace selection. Reload before continuing.';
    $('render-gate').textContent = gate;
    $('balance').textContent = Number.isFinite(state.balance) ? state.balance.toLocaleString() + ' credits currently available.' : 'The server checks available credits when the render is queued.';
    updateStudioReview(current,gate);
    broadcast();
  }
  function syncPreset() { const value = $('target-seconds').value; $('duration-preset').value = ['15','30','60','120','180','240'].includes(value) ? value : 'custom'; }
  function syncScript() {
    $('s').value = state.scenes.map(scene => scene.narration).join('\n');
    if ($('s').value !== state.modelScript) { state.modelSource = null; state.modelScript = ''; }
  }
  function seekScene(index) {
    const project = state.projects.find(item => item.id === state.active), actual = project?.actual_durations;
    if (!previewMatchesEditor() || !Array.isArray(actual) || !Number.isFinite($('v').duration)) return;
    $('v').currentTime = Math.min(actual.slice(0,index).reduce((a,b) => a + b,0),$('v').duration);
  }
  function reorder(from,to) {
    if (state.busy || state.blocked || !canEdit() || !Number.isInteger(from) || !Number.isInteger(to) || from < 0 || to < 0 || from >= state.scenes.length || to >= state.scenes.length) return;
    state.scenes.splice(to,0,state.scenes.splice(from,1)[0]); syncScript(); invalidate(); drawTimeline();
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
      if ((scene.style_recipe_mode || 'reference') !== mode.value) { scene.style_recipe_mode = mode.value; changed(); }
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
          scene.style_recipe_id = recipe.id; scene.style_recipe_mode = 'reference'; scene.style_detail = recipe; changed();
          catalogHost.hidden = true; browse.textContent = 'Browse recipes'; browse.setAttribute('aria-expanded','false');
          status.textContent = 'Recipe ' + recipe.id + ' selected as a reference. Prepare again before rendering. Apply palette colors is a separate choice.';
        }});
        state.styleCatalogs.push(browser); browser.search();
      }
    };
    browse.setAttribute('aria-expanded','false'); browse.setAttribute('aria-controls',catalogHost.id);
    refresh();
    if (scene.style_recipe_id !== undefined && !selectedDetail()) {
      const expected = scene.style_recipe_id, revision = selectionRevision;
      let valid = false; try { L.recipeId(expected); valid = true; } catch (_) { status.textContent = 'This saved recipe is invalid. Clear it and choose a recipe from 1 to 630.'; }
      if (valid) api('/api/style-library/' + expected).then(value => {
        if (!active() || scene.style_recipe_id !== expected || revision !== selectionRevision) return;
        const recipe = L.detail(value); if (recipe.id !== expected) throw new Error('The server returned a different recipe.');
        scene.style_detail = recipe; refresh();
      }).catch(error => { if (active() && scene.style_recipe_id === expected && revision === selectionRevision) status.textContent = error.message + ' Clear the recipe or look it up again before preparing.'; });
    }
    return {element:panel,refresh};
  }
  function drawTimeline() {
    for (const catalog of state.styleCatalogs) catalog.dispose(); state.styleCatalogs = [];
    const version = ++state.timelineVersion;
    $('timeline').replaceChildren(); $('timeline-tracks').replaceChildren();
    if (!state.scenes.length) { $('timeline').append(node('p','Prepare your script to edit its narration, scene timing and visuals.','scene-empty')); update(); return; }
    for (const title of ['Scenes']) {
      const row = node('div',undefined,'timeline-track'); row.append(node('span',title,'track-label'));
      state.scenes.forEach((scene,index) => {
        const button = node('button',title === 'Scenes' ? (index + 1) + ' · ' + (scene.duration || 'Auto') : String(index + 1),'track-segment');
        button.type = 'button'; button.dataset.scene = String(index);
        button.onclick = () => { const card = $('editor-scene-'+index); card.scrollIntoView({behavior:'smooth',block:'start'}); card.focus(); seekScene(index); }; row.append(button);
      });
      $('timeline-tracks').append(row);
    }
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
        button.onclick = () => { if (state.busy || state.blocked || !canEdit()) return; if (offset) reorder(index,index + offset); else { state.scenes.splice(index,1); syncScript(); invalidate(); drawTimeline(); } }; actions.append(button);
      }
      card.append(actions); $('timeline').append(card);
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
    state.scenes = scenes.map((scene,index) => ({...scene,visual_review:V.visualReview(result.scenes[index]?.visual_review),...(scene.style_recipe_id !== undefined && L ? {style_review:L.review(result.scenes[index]?.style_review,scene)} : {})})); state.preparationFingerprint = V.stable(preparationInput());
    state.fit = fit;
    state.estimate = typeof result.estimated_speech_seconds === 'number' && Number.isFinite(result.estimated_speech_seconds) ? result.estimated_speech_seconds : null;
    state.warnings = Array.isArray(result.warnings) ? result.warnings.map(String) : [];
    drawTimeline();
    message('Prepared ' + scenes.length + ' scenes with ' + V.pacingLabel(body.pacing_mode).toLowerCase() + '. Review the estimated timing beside Queue; actual voice synthesis determines fit.');
    if (withQuote) await quoteRender(false);
  }
  async function quoteRender(ensurePreparation=true) {
    if (ensurePreparation && !prepared()) await prepareScenes(false);
    const body = renderSpec(), ticket = state.quotes.begin(body);
    $('quote-cost').textContent = 'Calculating…'; $('quote-detail').textContent = 'Waiting for the server’s scene-based credit quote.';
    const result = await api('/api/projects/quote',body), credits = Number(result.credits ?? result.cost);
    if (!Number.isFinite(credits) || credits < 0) throw new Error('The server did not return a valid render credit quote.');
    if (result.target_seconds !== undefined && result.target_seconds !== body.target_seconds) throw new Error('The quote used a different video length. Refresh it before rendering.');
    if (V.pacingMode(result.pacing_mode) !== body.pacing_mode) throw new Error('The quote used a different pacing mode. Refresh it before rendering.');
    if (!state.quotes.accept(ticket,renderSpec(),{...result,credits})) throw new Error('Settings changed while the quote was calculated. Request a new quote.');
    update();
  }
  function planInput() {
    return {topic:$('topic').value,audience:$('audience').value,language:$('language').value,duration:V.target($('target-seconds').value,limits()),pacing_mode:V.pacingMode($('pacing-mode').value),speed:Number($('speed').value),...modelSelection().payload,voice_provider:$('voice_provider').value,voice_gender:$('voice_gender').value};
  }
  async function generatePlan() {
    const selected = modelSelection(), body = planInput();
    const snapshot = V.stable(body), originalScript = $('s').value;
    $('planstatus').textContent = 'Generating with ' + selected.label + ' for ' + body.duration + ' seconds…';
    const result = await api('/api/plan',body,{timeout:M ? M.timeoutMs(selected) : 45000,inference:selected.provider !== 'template'});
    const current = planInput();
    if (snapshot !== V.stable(current) || originalScript !== $('s').value) throw new Error('The prompt, script, voice, model route or duration changed while Director was planning. Your current script is unchanged. Generate again for the current settings.');
    if (M && !M.matchesSource(result,selected)) throw new Error('Director returned a different model snapshot. Your current script is unchanged. Refresh model settings before trying again.');
    if (result.target_seconds !== body.duration) throw new Error('Director returned a different target. Your current script has been kept.');
    if (V.pacingMode(result.pacing_mode) !== body.pacing_mode) throw new Error('Director returned a different pacing mode. Your current script has been kept.');
    const scenes = V.scenes(result.scenes,body.duration,limits()), text = scenes.map(scene => scene.narration).join('\n'); V.script(text,limits());
    state.scenes = scenes; $('s').value = text;
    state.modelSource = selected.provider === 'connection' ? Object.fromEntries(['connection_id','connection_revision','route_revision','adapter','model','transport'].map(key => [key,result.model_source[key]])) : null;
    state.modelScript = text; invalidate(); drawTimeline();
    $('planstatus').textContent = (M ? M.sourceLabel(result) : 'Offline template') + ' storyboard · ' + V.pacingLabel(body.pacing_mode) + ' · ' + body.duration + ' seconds selected. Review the complete script and each scene.';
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
    state.active = project.id; state.renderKey = ''; state.renderFingerprint = ''; state.quotes.invalidate();
    await refreshProjects();
    try { const balance = await api('/api/billing'); state.balance = Number.isFinite(Number(balance.available)) ? Number(balance.available) : null; } catch (_) { state.balance = null; }
    $('quote-cost').textContent = 'Render queued'; $('quote-detail').textContent = 'Get a fresh quote if you want to queue another version.';
    message('Queued “' + body.title + '” with a ' + body.target_seconds + '-second ' + (body.pacing_mode === 'natural' ? 'maximum and natural narration.' : 'exact target.') + ' Progress below comes from the render worker.');
  }
  function showReference() {
    $('palette').replaceChildren(); const ref = state.styles.find(item => item.id === $('refstyle').value);
    if (!ref) return;
    for (const color of ref.palette || []) if (/^[A-Fa-f0-9]{6}$/.test(String(color))) { const swatch = node('span',undefined,'swatch'); swatch.style.backgroundColor = '#' + color; swatch.title = '#' + color; $('palette').append(swatch); }
    if (/^[a-f0-9]{32}$/.test(ref.id)) { const link = node('a','Download style JSON'); link.href = '/styles/' + ref.id + '.json'; link.download = 'style.json'; $('palette').append(link); }
    const cuts = Array.isArray(ref.cut_candidates) ? ref.cut_candidates.length : 0;
    $('palette').append(node('small','Estimated cuts: ' + cuts + ' · Motion: ' + (ref.motion_score ?? 'not measured')));
  }
  async function loadStyles() {
    state.styles = await api('/api/styles'); const previous = $('refstyle').value; $('refstyle').replaceChildren();
    const blank = node('option','Built-in style'); blank.value = ''; $('refstyle').append(blank);
    for (const style of state.styles) { const option = node('option',style.name); option.value = style.id; $('refstyle').append(option); }
    if (previous && !state.styles.some(item => item.id === previous)) { const missing = node('option','Saved reference unavailable — choose another'); missing.value = previous; $('refstyle').append(missing); }
    $('refstyle').value = previous; showReference();
  }
  async function analyzeReference() {
    const file = $('reference').files[0], name = $('refname').value.trim();
    if (!file) throw new Error('Choose a reference video first.');
    if (!file.size || file.size > 100 * 1024 * 1024) throw new Error('Choose a reference video up to 100 MiB.');
    if (!name || name.length > 100 || /[^\x20-\x7e]/.test(name)) throw new Error('Use a style name of 1–100 plain ASCII characters for the upload header.');
    $('refstatus').textContent = 'Analyzing the reference video…';
    try {
      const result = await api('/api/styles',file,{raw:true,headers:{'X-Style-Name':name},timeout:90000});
      await loadStyles(); $('refstyle').value = result.id; showReference(); invalidate(); $('refstatus').textContent = 'Reference style saved and selected.';
    } catch (error) { $('refstatus').textContent = error.message; throw error; }
  }
  function updatePreview() {
    const project = state.projects.find(item => item.id === state.active);
    $('render-chapters').replaceChildren();
    if (!project) { renderTiming('measured-summary',null); renderTiming('visual-summary',null); return; }
    $('selected').textContent = project.title || 'Untitled project';
    const progress = typeof project.progress === 'number' && Number.isFinite(project.progress) ? ' · ' + project.progress + '%' : '';
    $('preview-state').textContent = project.error || project.status + (['rendering','running'].includes(project.status) ? progress : '') + (project.target_seconds ? ' · ' + (project.pacing_mode === 'natural' ? 'Maximum ' : 'Target ') + project.target_seconds + ' sec' : '');
    renderTiming('measured-summary',V.measuredDisplay(project));
    renderTiming('visual-summary',V.visualSyncDisplay(project));
    const ready = project.status === 'ready' && /^[a-f0-9]{32}$/.test(project.id);
    $('v').hidden = !ready; $('download').hidden = !ready; $('subs').hidden = !ready; $('scene-json').hidden = !ready;
    if (ready) {
      const base = '/projects/' + project.id + '/';
      if ($('v').getAttribute('src') !== base + 'video.mp4') $('v').src = base + 'video.mp4';
      $('download').href = base + 'video.mp4'; $('subs').href = base + 'captions.srt'; $('scene-json').href = base + 'scene-manifest.json';
      const chapters = V.renderChapters(project);
      if (chapters.length) {
        $('render-chapters').append(node('p','Navigate this rendered video','muted-note'));
        for (const chapter of chapters) {
          const button = node('button','Scene '+chapter.scene+' · '+Number(chapter.start.toFixed(2))+'s'); button.type = 'button';
          button.onclick = () => { if (state.active === project.id && Number.isFinite($('v').duration)) $('v').currentTime = Math.min(chapter.start,$('v').duration); };
          $('render-chapters').append(button);
        }
      }
    } else if ($('v').hasAttribute('src')) { $('v').pause(); $('v').removeAttribute('src'); $('v').load(); }
  }
  function renderProjects() {
    $('list').replaceChildren();
    for (const project of state.projects) {
      const card = node('article',undefined,'project-card'), heading = node('div',undefined,'row spread');
      heading.append(node('span',project.status,'badge ' + project.status),node('small',project.target_seconds ? V.durationLabel(project.target_seconds) + (project.pacing_mode === 'natural' ? ' maximum · Natural narration' : ' · Exact length') : 'Legacy / automatic duration'));
      card.append(heading,node('h3',project.title || 'Untitled project'),node('small',(project.scenes?.length || 0) + ' scenes · ' + (project.style || 'custom') + ' style'));
      if (['queued','rendering','running'].includes(project.status) && typeof project.progress === 'number' && Number.isFinite(project.progress)) { const progress = node('progress'); progress.max = 100; progress.value = project.progress; progress.setAttribute('aria-label','Worker progress for ' + (project.title || 'project')); card.append(progress); }
      if (project.error) card.append(node('p',project.error,'project-error'));
      const measured = V.measuredText(project); if (measured) card.append(node('p',measured,'preview-note'));
      const actions = node('div',undefined,'row actions'), view = node('button',project.status === 'ready' ? 'Preview' : 'View status'); view.type = 'button'; view.onclick = () => { state.active = project.id; updatePreview(); drawTimeline(); }; actions.append(view);
      const edit = node('button','Edit copy'); edit.type = 'button'; edit.dataset.edit = 'true'; edit.disabled = !canEdit(); edit.onclick = () => requestProjectEdit(project).catch(error => message(error.message,true)); actions.append(edit); card.append(actions); $('list').append(card);
    }
    if (!state.projects.length) $('list').append(node('p','Your queued and completed videos will appear here.','scene-empty'));
    updatePreview();
  }
  async function refreshProjects() {
    if (state.refreshing) return;
    state.refreshing = true;
    try { state.projects = await api('/api/projects'); renderProjects(); }
    finally { state.refreshing = false; update(); }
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
    for (const [key,value] of Object.entries(defaults)) if ($(key)) $(key).value = project[key] ?? value;
    $('pacing-mode').value = mode;
    $('t').value = project.title || 'Edited video';
    $('music').checked = project.music !== false; $('sfx').checked = project.sfx !== false;
    const reference = typeof project.reference_style === 'string' ? project.reference_style : project.reference_style?.id || '';
    if (reference && !Array.from($('refstyle').options).some(option => option.value === reference)) { const missing = node('option','Original reference style unavailable'); missing.value = reference; $('refstyle').append(missing); }
    $('refstyle').value = reference; showReference();
    const narration = Array.isArray(project.scenes) ? project.scenes : [];
    state.scenes = narration.map((text,index) => ({transition:project.transition || 'fade',visual:'orbit',duration:0,...(project.storyboard?.[index] || {}),narration:typeof text === 'string' ? text : text.narration || ''}));
    syncScript();
    const duration = V.legacyDuration(project,limits()); $('target-seconds').value = duration.seconds === null ? '' : duration.seconds; syncPreset();
    $('legacy-note').hidden = false; $('legacy-note').textContent = 'Editing a copy of “' + (project.title || 'Untitled project') + '”. ' + V.pacingLabel(mode) + '. ' + (duration.message || 'Using its saved ' + duration.seconds + '-second ' + (mode === 'natural' ? 'maximum.' : 'target.') + ' Review the script and timeline before queuing a new render.');
    state.active = project.id; state.preparationFingerprint = ''; state.estimate = null; state.fit = null; state.warnings = []; invalidate(); drawTimeline(); updatePreview();
    $('creator-form').scrollIntoView({behavior:'smooth',block:'start'}); message('Project settings loaded as an editable copy. Prepare and quote the complete script before rendering.');
  }
  function restoreDocument(value,readOnly=false) {
    if (state.busy || state.blocked || !canEdit() && !readOnly || state.loading) throw new Error('Wait for the current request before loading this draft.');
    if (!value || !value.settings || !Array.isArray(value.scenes) || value.scenes.length > 40 || draftSettings.some(key => !Object.prototype.hasOwnProperty.call(value.settings,key))) throw new Error('This draft is incomplete or unsupported.');
    const document = copy(value);
    for (const key of draftSettings) {
      const control = $(({title:'t',script:'s',reference_style:'refstyle',target_seconds:'target-seconds',pacing_mode:'pacing-mode'})[key] || key);
      if (key === 'reference_style' && document.settings[key] && !Array.from(control.options).some(option => option.value === document.settings[key])) { const missing = node('option','Saved reference unavailable'); missing.value = document.settings[key]; control.append(missing); }
      if (['music','sfx'].includes(key)) control.checked = document.settings[key];
      else control.value = document.settings[key] ?? '';
    }
    for (const [key, fallback] of Object.entries(optionalDraftDefaults)) {
      const control = $(key);
      if (control) control.value = document.settings[key] ?? fallback;
    }
    state.scenes = document.scenes.map(scene => Object.fromEntries(authoredSceneKeys.filter(key => scene[key] !== undefined).map(key => [key,scene[key]])));
    state.modelSource = null; state.modelScript = ''; state.estimate = null; state.warnings = [];
    $('legacy-note').hidden = true; syncPreset(); showReference(); invalidate(); drawTimeline();
    message('Draft restored. Prepare and quote the current settings before rendering.');
  }
  // The workbench reuses this controller, including its role checks, stale-result
  // guards and immutable render submission. No second rendering implementation.
  window.StudioCreator = Object.freeze({
    snapshot,
    subscribe(listener) { if (typeof listener !== 'function') throw new Error('Invalid workspace listener'); subscribers.add(listener); listener(snapshot()); return () => subscribers.delete(listener); },
    document:() => copy(draftDocument()),
    beforeProjectEdit(handler) { if (typeof handler !== 'function') throw new Error('Invalid draft preservation handler.'); projectEditGuard = handler; },
    restore:restoreDocument,
    refresh:refreshProjects,
    message,
    api,
    reorder,
    selectScene(index,seek=true) {
      if (!Number.isInteger(index) || index < 0 || index >= state.scenes.length) return;
      if (seek) seekScene(index);
      const card = $('editor-scene-'+index); card?.focus();
    },
    removeScene(index) {
      if (state.busy || state.blocked || !canEdit() || !Number.isInteger(index) || index < 0 || index >= state.scenes.length) return;
      state.scenes.splice(index,1); syncScript(); invalidate(); drawTimeline();
    },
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
      else { state.active = project.id; updatePreview(); drawTimeline(); }
    },
    jobAction(id,action) {
      if (!['retry','cancel'].includes(action) || !state.projects.some(item => item.id === id)) return;
      return run(async () => { await api('/api/jobs/action',{id,action}); await refreshProjects(); message(action === 'cancel' ? 'Render cancelled.' : 'Render retry queued.'); });
    },
    action(action) {
      const actions = {prepare:() => prepareScenes(true,true),quote:() => quoteRender(true),render:queueRender,director:generatePlan};
      if (!actions[action]) throw new Error('Unknown studio action.');
      return run(actions[action]);
    }
  });
  async function initialize() {
    try {
      state.context = await window.studioWorkspace.ready; $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('role-note').textContent = canEdit() ? 'You can create and render in this workspace.' : 'You can view and download existing projects.';
      state.caps = V.capabilities(await api('/api/video/capabilities'));
      $('pacing-mode').value = state.caps.default_pacing_mode;
      for (const option of $('pacing-mode').options) option.disabled = !state.caps.pacing_modes.includes(option.value);
      $('target-seconds').min = state.caps.min_duration_seconds; $('target-seconds').max = state.caps.max_duration_seconds; $('target-seconds').value = state.caps.default_duration_seconds; syncPreset();
      $('script-help').textContent = 'Up to ' + state.caps.max_script_characters.toLocaleString() + ' characters. Preparation supports up to ' + state.caps.max_scenes + ' scenes of ' + state.caps.max_scene_characters + ' characters each. Long narration is never silently shortened.';
      const results = await Promise.allSettled([loadStyles(),refreshProjects(),api('/api/billing'),M ? refreshModels() : Promise.resolve()]);
      if (results[0].status === 'rejected') $('refstatus').textContent = results[0].reason.message;
      if (results[1].status === 'rejected') message(results[1].reason.message,true);
      if (results[2].status === 'fulfilled') { const available = results[2].value.available; state.balance = available !== null && available !== undefined && Number.isFinite(Number(available)) ? Number(available) : null; }
      const requested = new URL(location.href || 'http://studio.local/creator').searchParams.get('edit');
      if (requested) {
        const project = /^[a-f0-9]{32}$/.test(requested) ? state.projects.find(item => item.id === requested) : null;
        if (!project) message('That project is unavailable in this workspace. Choose a project below to edit a copy.',true);
        else if (!canEdit()) { state.active = project.id; updatePreview(); message('Your role can preview this project. An Editor, Admin or Owner can edit a copy.'); }
        else await requestProjectEdit(project);
      }
    } catch (error) { message(error.message,true); }
    finally { state.loading = false; update(); }
  }
  $('duration-preset').onchange = () => { if ($('duration-preset').value !== 'custom') $('target-seconds').value = $('duration-preset').value; else $('target-seconds').focus(); invalidate(); };
  $('target-seconds').addEventListener('input',() => { syncPreset(); invalidate(); });
  $('pacing-mode').addEventListener('change',invalidate);
  $('s').addEventListener('input',() => { state.modelSource = null; state.modelScript = ''; invalidate(); });
  for (const id of ['t','style','transition','language','voice_provider','voice_gender','voice_name','aspect_ratio','music_mood','speed','alignment','caption_mode','voice_volume','music_volume','music','sfx']) if ($(id)) $(id).addEventListener(['t','speed','voice_volume','music_volume'].includes(id) ? 'input' : 'change',invalidate);
  $('refstyle').onchange = () => { showReference(); invalidate(); };
  $('prepare').onclick = () => run(() => prepareScenes(true,true)); $('reprepare').onclick = () => run(() => prepareScenes(true,true)); $('quote').onclick = () => run(() => quoteRender(true));
  $('generate').onclick = () => run(generatePlan); $('analyze').onclick = () => run(analyzeReference);
  $('provider').addEventListener('change',update);
  $('refresh-models').onclick = () => { if (!state.busy) refreshModels(); };
  $('addscene').onclick = () => { if (state.busy || !canEdit() || state.scenes.length >= limits().max_scenes) return; state.scenes.push({narration:'New scene',duration:0,transition:$('transition').value,visual:'orbit'}); syncScript(); invalidate(); drawTimeline(); };
  $('clear-script').onclick = () => { if (state.busy) return; $('s').value = ''; state.scenes = []; state.modelSource = null; state.modelScript = ''; state.preparationFingerprint = ''; invalidate(); drawTimeline(); message('Script cleared. Write the complete narration for your next video.'); };
  $('creator-form').onsubmit = event => { event.preventDefault(); run(queueRender); };
  $('refresh-projects').onclick = () => refreshProjects().catch(error => message(error.message,true));
  $('logout').onclick = async () => { $('logout').disabled = true; try { await api('/auth/logout',{}); location.assign('/'); } catch (error) { $('logout').disabled = false; message(error.message,true); } };
  setInterval(() => { if (!document.hidden && !state.busy && !state.loading && !state.blocked) refreshProjects().catch(error => message(error.message,true)); },5000);
  initialize();
})();
