/* One authoring controller, an integrated studio workspace, real media and jobs. */
(() => {
  'use strict';
  const C = window.StudioCreator, V = window.StudioVideo, B = window.StudioWorkbench;
  const $ = id => document.getElementById(id);
  if (!C || !V || !B) { if ($('status')) $('status').textContent = 'Studio controls did not load. Reload the page.'; return; }
  const node = (tag,text,cls) => { const element = document.createElement(tag); if (text !== undefined) element.textContent = text; if (cls) element.className = cls; return element; };
  const button = (text,action,cls) => { const element = node('button',text,cls); element.type = 'button'; element.onclick = action; return element; };
  const history = B.history(60);
  let current = null, selected = 0, panel = 'library', right = 'director', assets = [], drafts = [], initialized = false;
  let historyTimer = null, historyRestoring = false, lastDocument = '', lastTimeline = '', lastActivity = '', lastLibrary = '', pendingAssets = false, importing = false;
  let currentDraft = null, savedFingerprint = null, saving = null, autosaveTimer = null, draftEpoch = 0, loadingDraft = false, conflict = false, failedSave = null;
  let liveSubscribed = false, lastPlayingSceneIdx = null;
  const editable = () => !!current?.canEdit && !current.busy && !current.blocked && !current.loading;
  const documentFingerprint = () => V.stable(C.document());
  const dirty = () => savedFingerprint !== documentFingerprint();
  function emitWindowEvent(name,detail) {
    try {
      if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return;
      const Ev = typeof CustomEvent === 'function' ? CustomEvent : window.CustomEvent;
      if (typeof Ev === 'function') window.dispatchEvent(detail !== undefined ? new Ev(name,{detail}) : new Ev(name));
    } catch (_) {}
  }
  function say(text,error=false) { C.message(text,error); }
  function all(selector) { return Array.from(document.querySelectorAll(selector)); }
  function showPanel(name,focus=false) {
    if (!['library','script','scenes','look','sound','captions'].includes(name)) return;
    panel = name;
    for (const value of ['library','script','scenes','look','sound','captions']) $('wb-panel-'+value).hidden = value !== name;
    for (const element of all('[data-panel]')) { const active = element.dataset.panel === name; element.classList.toggle('active',active); element.setAttribute('aria-pressed',String(active)); }
    if (focus) { const target = $(name === 'script' ? 's' : name === 'library' ? 'wb-library-search' : name === 'scenes' ? 'editor-scene-'+selected : name === 'look' ? 'style' : name === 'sound' ? 'voice_provider' : 'caption_mode'); target?.focus(); }
  }
  function showRight(name) {
    if (!['director','review'].includes(name)) return;
    right = name; $('wb-right-director').hidden = name !== 'director'; $('wb-right-review').hidden = name !== 'review';
    for (const element of all('[data-right-tab]')) { const active = element.dataset.rightTab === name; element.classList.toggle('active',active); element.setAttribute('aria-pressed',String(active)); }
    if (window.matchMedia?.('(max-width:1020px)').matches) $('wb-right-'+name).scrollIntoView({behavior:'smooth',block:'start'});
  }
  function libraryTab(name) {
    $('wb-library').hidden = name !== 'assets'; $('wb-projects').hidden = name !== 'projects';
    for (const element of all('[data-library-tab]')) { const active = element.dataset.libraryTab === name; element.classList.toggle('active',active); element.setAttribute('aria-selected',String(active)); element.tabIndex = active ? 0 : -1; }
  }
  function selectScene(index,{seek=true,reveal=true,focus=true}={}) {
    if (!current || !Number.isInteger(index) || index < 0 || index >= current.scenes.length) return;
    selected = index; if (reveal) showPanel('scenes');
    renderSelection(); C.selectScene(index,{seek,focus});
    const video = $('v');
    if (seek !== false && (!video || video.hidden)) window.StudioLivePreview?.seekToScene?.(index);
  }
  function renderSelection() {
    const count = current?.scenes.length || 0;
    selected = Math.max(0,Math.min(selected,count-1));
    for (let index=0;index<count;index++) { const card = $('editor-scene-'+index); if (card) card.hidden = index !== selected; }
    for (const element of $('wb-tracks').querySelectorAll('[data-scene]')) { const active = Number(element.dataset.scene) === selected; element.classList.toggle('selected',active); element.setAttribute('aria-pressed',String(active)); }
    $('wb-selected-scene').textContent = count ? 'Scene '+(selected+1)+' of '+count+' · visual + narration linked' : 'Prepare a script to add scenes.';
    $('wb-move-left').disabled = !editable() || selected <= 0 || !count;
    $('wb-move-right').disabled = !editable() || selected >= count-1 || !count;
    $('wb-remove-scene').disabled = !editable() || !count;
    renderAssets();
  }
  function commitHistory() {
    clearTimeout(historyTimer); historyTimer = null;
    if (current && !historyRestoring && !current.loading) history.record(C.document());
    renderHistory();
  }
  function renderHistory() { $('wb-undo').disabled = !editable() || !history.canUndo; $('wb-redo').disabled = !editable() || !history.canRedo; }
  function stepHistory(direction) {
    if (!editable() || loadingDraft) return;
    commitHistory(); const value = history[direction](); if (!value) return;
    historyRestoring = true;
    try { C.restore(value); } catch (error) { say(error.message,true); }
    finally { historyRestoring = false; renderHistory(); }
  }
  function moveScene(offset) {
    if (!editable() || !current?.scenes[selected] || selected+offset < 0 || selected+offset >= current.scenes.length) return;
    commitHistory(); const from = selected; selected += offset; C.reorder(from,selected); commitHistory(); renderSelection();
  }
  function drawTimeline() {
    if (!current) return;
    const plan = B.timeline(current), identity = V.stable({plan,disabled:!editable(),assets:assets.map(asset=>[asset.id,asset.name])});
    if (identity === lastTimeline) { renderSelection(); return; }
    lastTimeline = identity;
    const tracks = $('wb-tracks'), ruler = $('wb-ruler'); tracks.replaceChildren(); ruler.replaceChildren();
    $('wb-timing-label').textContent = plan.label; $('wb-timing-label').title = plan.label;
    const markers = node('div',undefined,'wb-ruler-markers');
    if (plan.total !== null) for (let tick=0;tick<=8;tick++) { const mark = node('span',B.clock(plan.total*tick/8),'wb-ruler-mark'); mark.style.left = (tick/8*100)+'%'; markers.append(mark); }
    else markers.append(node('span',plan.clips.length ? 'SCENE ORDER · NO MEASURED TIMING YET' : 'YOUR COMPOSITION STARTS HERE','wb-untimed'));
    ruler.append(markers);
    const lane = (code,label,kind) => { const row = node('div',undefined,'wb-track wb-track-'+kind), heading = node('div',undefined,'wb-track-label'); heading.append(node('strong',code),node('small',label)); const content = node('div',undefined,'wb-track-clips'); row.append(heading,content); tracks.append(row); return content; };
    const visual = lane('V1','Visuals','visual'), voice = lane('A1',plan.voiceMuted ? 'Voice · muted' : 'Voice','voice');
    for (const clip of plan.clips) {
      const scene = clip.scene, asset = assets.find(item => item.id === scene.media_asset_id);
      const title = scene.headline || scene.narration;
      const make = (track,label,kind) => {
        const item = button(undefined,() => selectScene(clip.index), 'wb-clip wb-clip-'+kind); item.dataset.scene = String(clip.index); item.style.width = (clip.width*100)+'%';
        item.title = 'Scene '+(clip.index+1)+': '+label+(clip.seconds !== null ? ' · '+clip.seconds.toFixed(2)+' seconds ('+plan.basis+')' : ' · timing not prepared');
        item.setAttribute('aria-label',item.title); item.append(node('span',label,'wb-clip-title'),node('small',clip.seconds === null ? 'Scene '+(clip.index+1) : B.clock(clip.seconds,true)+(plan.basis === 'estimated' ? ' est.' : ''),'wb-clip-time'));
        if (kind === 'visual') {
          const source = node('span',scene.media_asset_id ? asset?.name || 'Imported media' : V.VISUAL_LABELS[scene.visual_kind || scene.visual_review?.kind || 'auto'] || 'Illustration','wb-clip-source'); item.append(source);
          item.draggable = editable(); item.ondragstart = event => { if (!editable()) return event.preventDefault(); event.dataTransfer.setData('application/x-reels-scene',String(clip.index)); event.dataTransfer.effectAllowed = 'move'; };
          item.ondragover = event => { if (editable() && Array.from(event.dataTransfer.types).includes('application/x-reels-scene')) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; } };
          item.ondrop = event => { event.preventDefault(); const raw = event.dataTransfer.getData('application/x-reels-scene'); if (!editable() || !/^\d+$/.test(raw)) return; commitHistory(); C.reorder(Number(raw),clip.index); selected = clip.index; commitHistory(); renderSelection(); };
        }
        track.append(item);
      };
      make(visual,title,'visual'); make(voice,scene.narration,'voice');
    }
    if (!plan.clips.length) { visual.append(node('p','Prepare your script, then choose a visual for each scene.','wb-lane-empty')); voice.append(node('p','The complete narration stays attached to the scene.','wb-lane-empty')); }
    const music = lane('A2','Music','music'), sfx = lane('A3','Effects','sfx'), captions = lane('CC','Captions','captions');
    music.append(button(plan.music ? (plan.musicMuted ? 'Muted · ' : '')+'Generated background score' : 'Music is off · open Sound',() => showPanel('sound',true),'wb-sound-strip'+(!plan.music || plan.musicMuted ? ' muted' : '')));
    if (plan.sfx && plan.clips.length > 1) {
      for (const clip of plan.clips.slice(1)) { const mark = button('◇',() => showPanel('sound',true),'wb-sfx-marker'); mark.style.left = (clip.offset*100)+'%'; mark.title = 'Generated transition accent · scene '+(clip.index+1)+(plan.musicMuted ? ' · muted' : ''); sfx.append(mark); }
    } else sfx.append(node('p',plan.sfx ? 'Accents follow scene boundaries' : 'Scene effects are off','wb-lane-empty'));
    for (const clip of plan.clips) { const item = button(plan.captions ? clip.scene.narration : 'Off',() => { selectScene(clip.index,{reveal:false}); showPanel('captions'); },'wb-clip wb-clip-caption'+(!plan.captions ? ' muted' : '')); item.style.width = (clip.width*100)+'%'; item.title = 'Scene '+(clip.index+1)+' captions · '+(plan.captions ? 'phrase/word timing is determined by the voice engine' : 'burned captions off'); item.append(node('small',plan.captions ? 'Timing at render' : 'SRT remains available')); captions.append(item); }
    lastPlayingSceneIdx = null;
    renderSelection(); updateTransport();
  }
  function syncPlayingHighlight(liveState) {
    const tracks = $('wb-tracks');
    if (!tracks) return;
    const video = $('v'), renderBox = $('wb-live-render');
    const liveActive = (!video || video.hidden) && (!renderBox || renderBox.hidden) && !!liveState && liveState.sceneCount > 0;
    const targetIdx = liveActive && Number.isInteger(liveState.sceneIndex) && liveState.sceneIndex >= 0 ? liveState.sceneIndex : -1;
    if (targetIdx === lastPlayingSceneIdx) return;
    lastPlayingSceneIdx = targetIdx;
    for (const el of tracks.querySelectorAll('[data-scene]')) {
      const match = targetIdx >= 0 && Number(el.dataset.scene) === targetIdx;
      el.classList.toggle('playing-scene',match);
    }
  }
  function ensureLivePreviewSubscription() {
    if (liveSubscribed) return;
    const live = window.StudioLivePreview;
    if (!live || typeof live.subscribe !== 'function') return;
    liveSubscribed = true;
    try { live.subscribe(() => { updateTransport(); }); }
    catch (_) { liveSubscribed = false; }
  }
  function updateTransport() {
    ensureLivePreviewSubscription();
    const video = $('v'), renderBox = $('wb-live-render'), project = current?.projects.find(item => item.id === current.active);
    const hasReadyProject = project?.status === 'ready';
    const ready = !!(hasReadyProject && video && !video.hidden);
    const liveState = window.StudioLivePreview?.getState?.() || null;
    const liveVisible = (!video || video.hidden) && (!renderBox || renderBox.hidden) && !!liveState && liveState.sceneCount > 0;
    const modeToggle = $('wb-preview-mode-toggle');
    if (modeToggle) {
      if (ready) {
        modeToggle.hidden = false;
        if (modeToggle.textContent !== 'Live Canvas Preview') modeToggle.textContent = 'Live Canvas Preview';
        modeToggle.title = 'Switch to Live Canvas Preview';
        modeToggle.setAttribute('aria-label','Switch to Live Canvas Preview');
      } else if (liveVisible && hasReadyProject) {
        modeToggle.hidden = false;
        if (modeToggle.textContent !== 'Rendered Video') modeToggle.textContent = 'Rendered Video';
        modeToggle.title = 'Switch to Rendered Video';
        modeToggle.setAttribute('aria-label','Switch to Rendered Video');
      } else {
        modeToggle.hidden = true;
      }
    }
    if ($('wb-preview-empty')) $('wb-preview-empty').hidden = !!(ready || liveVisible || (renderBox && !renderBox.hidden));
    const playBtn = $('wb-play'), timeEl = $('wb-time'), playhead = $('wb-playhead');
    const plan = current && B.timeline(current);
    if (ready) {
      playBtn.disabled = false;
      playBtn.setAttribute('aria-label',video.paused ? 'Play completed render' : 'Pause completed render');
      playBtn.classList.toggle('playing',!video.paused);
      const duration = Number.isFinite(video.duration) ? video.duration : project?.duration;
      const nextTime = B.clock(video.currentTime || 0,true)+' / '+B.clock(duration,true);
      if (timeEl.textContent !== nextTime) timeEl.textContent = nextTime;
      playhead.hidden = !(plan?.seekable && plan.total > 0);
      if (!playhead.hidden) {
        const f = Math.max(0,Math.min(1,(video.currentTime || 0)/plan.total));
        const nextLeft = 'calc(var(--wb-track-label, 60px) + (100% - var(--wb-track-label, 60px)) * '+f.toFixed(4)+')';
        if (playhead.style.left !== nextLeft) playhead.style.left = nextLeft;
      }
    } else if (liveVisible) {
      playBtn.disabled = false;
      playBtn.setAttribute('aria-label',liveState.playing ? 'Pause live preview' : 'Play live preview');
      playBtn.classList.toggle('playing',!!liveState.playing);
      const elapsed = Number.isFinite(liveState.elapsed) ? liveState.elapsed : 0;
      const totalDuration = Number.isFinite(liveState.totalDuration) ? liveState.totalDuration : 0;
      const nextTime = B.clock(elapsed,true)+' / '+B.clock(totalDuration,true);
      if (timeEl.textContent !== nextTime) timeEl.textContent = nextTime;
      let f = 0;
      if (plan && (plan.basis === 'measured' || plan.basis === 'estimated') && plan.total > 0) {
        f = Math.max(0,Math.min(1,elapsed/Math.max(0.001,plan.total)));
      } else if (plan && plan.clips && plan.clips.length) {
        const idx = Math.max(0,Math.min(liveState.sceneIndex || 0,plan.clips.length-1));
        const pClip = plan.clips[idx];
        const lClip = Array.isArray(liveState.clips) ? liveState.clips[idx] : null;
        const localT = lClip ? Math.max(0,Math.min(1,(elapsed-lClip.start)/Math.max(0.001,lClip.duration))) : 0;
        f = pClip ? Math.max(0,Math.min(1,pClip.offset+localT*pClip.width)) : 0;
      } else if (totalDuration > 0) {
        f = Math.max(0,Math.min(1,elapsed/Math.max(0.001,totalDuration)));
      }
      playhead.hidden = false;
      const nextLeft = 'calc(var(--wb-track-label, 60px) + (100% - var(--wb-track-label, 60px)) * '+f.toFixed(4)+')';
      if (playhead.style.left !== nextLeft) playhead.style.left = nextLeft;
    } else {
      playBtn.disabled = true;
      playBtn.setAttribute('aria-label','Play completed render');
      playBtn.classList.remove('playing');
      if (timeEl.textContent !== '0:00.0 / —') timeEl.textContent = '0:00.0 / —';
      playhead.hidden = true;
    }
    syncPlayingHighlight(liveState);
  }
  function renderAssets() {
    const query = $('wb-library-search').value.trim().toLocaleLowerCase(), kind = $('wb-library-filter').value;
    const filtered = assets.filter(asset => (kind === 'all' || asset.kind === kind) && asset.name.toLocaleLowerCase().includes(query));
    const fingerprint = V.stable({assets:filtered,selected,canUse:editable() && !!current?.scenes[selected],pending:pendingAssets,importing});
    if (fingerprint === lastLibrary) return; lastLibrary = fingerprint;
    const host = $('wb-library-list'); host.replaceChildren();
    for (const asset of filtered) {
      const card = node('article',undefined,'wb-asset-card'), preview = node(asset.kind === 'image' ? 'img' : 'video');
      preview.src = asset.url; if (asset.kind === 'image') { preview.alt = asset.name; preview.loading = 'lazy'; }
      else { preview.muted = true; preview.playsInline = true; preview.preload = 'metadata'; preview.setAttribute('aria-label','Source preview: '+asset.name); }
      card.append(preview,node('h3',asset.name),node('p',asset.width+' × '+asset.height+' · '+(asset.kind === 'video' ? B.clock(asset.duration) : 'Still image')));
      const use = button(current?.scenes.length ? 'Use in scene '+(selected+1) : 'Prepare scenes first',() => { try { commitHistory(); C.useMedia(selected,asset); commitHistory(); showPanel('scenes'); } catch (error) { say(error.message,true); } }); use.disabled = !editable() || !current.scenes[selected];
      const open = node('a','Preview source ↗'); open.href = asset.url; open.target = '_blank'; open.rel = 'noopener'; open.className = 'wb-asset-source';
      card.append(use,open); host.append(card);
    }
    if (!filtered.length) { const empty = node('div',undefined,'wb-empty'); empty.append(node('h3',pendingAssets ? 'Loading your media…' : assets.length ? 'No media matches this search.' : 'Your media, in one place.'),node('p',assets.length ? 'Try a different name or media type.' : 'Import a PNG, JPEG, MP4, MOV or WebM, then place it in a scene.')); host.append(empty); }
    if (!importing) $('wb-assets-status').textContent = pendingAssets ? 'Loading workspace media…' : assets.length+' imported '+(assets.length === 1 ? 'asset' : 'assets')+' · source audio stays muted';
  }
  async function refreshAssets() {
    if (pendingAssets || current?.blocked) return;
    pendingAssets = true; renderAssets();
    try { const result = await C.api('/api/studio/media'); if (!Array.isArray(result)) throw new Error('Media library could not be read.'); assets = result.map(B.media).filter(Boolean); }
    catch (error) { say(error.message,true); }
    finally { pendingAssets = false; lastLibrary = ''; renderAssets(); lastTimeline = ''; drawTimeline(); emitWindowEvent('studio:assets-changed'); }
  }
  async function importMedia() {
    const file = $('wb-upload').files[0]; if (!file || !editable() || importing) return;
    if (file.size > 100*1024*1024 || !file.size) { say('Choose a non-empty media file of up to 100 MiB.',true); $('wb-upload').value = ''; return; }
    importing = true; $('wb-import').disabled = true; $('wb-assets-status').textContent = 'Importing and checking '+file.name+'…';
    try {
      const result = await C.api('/api/studio/media',file,{raw:true,timeout:90000,headers:{'X-File-Name':encodeURIComponent(file.name),'X-Media-Kind':'auto','Content-Type':file.type || 'application/octet-stream'}});
      const asset = B.media(result); if (!asset) throw new Error('The server returned unsupported media metadata. Refresh the library before importing again.');
      assets.unshift(asset); showPanel('library'); libraryTab('assets'); emitWindowEvent('studio:assets-changed'); say('Imported “'+asset.name+'”. Choose Use in scene to place it in the composition.');
    } catch (error) { say(error.message+' Refresh the media library before repeating an import.',true); }
    finally { importing = false; $('wb-upload').value = ''; $('wb-import').disabled = !editable(); lastLibrary = ''; renderAssets(); }
  }
  function renderLiveOverlay(tasks) {
    const box = $('wb-live-render');
    if (!box) return;
    const active = tasks.find(t => ['queued', 'rendering', 'running'].includes(t.status));
    if (!active) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    $('wb-preview-empty').hidden = true;
    const pct = typeof active.progress === 'number' && Number.isFinite(active.progress)
      ? Math.max(0, Math.min(100, Math.round(active.progress))) : 0;
    const stageText = active.status === 'queued'
      ? 'QUEUED FOR WORKER'
      : pct < 40 ? 'SYNTHESIZING VOICE' : pct < 85 ? 'RENDERING SCENES' : 'MIXING AUDIO & FINALIZING';
    $('wb-live-stage-label').textContent = stageText;
    $('wb-live-title').textContent = active.title || 'Rendering video…';
    $('wb-live-pct').textContent = active.status === 'queued' ? 'Queued' : pct + '%';
    $('wb-live-bar-fill').style.width = (active.status === 'queued' ? 8 : Math.max(6, pct)) + '%';
    $('wb-live-detail').textContent = active.label || 'Processing on studio worker…';
    const cancelBtn = $('wb-live-cancel');
    if (cancelBtn) {
      cancelBtn.hidden = !active.cancel;
      cancelBtn.disabled = !editable();
      cancelBtn.onclick = () => C.jobAction(active.id, 'cancel');
    }
    const qBtn = $('wb-live-queue');
    if (qBtn) qBtn.onclick = () => { showPanel('library'); libraryTab('projects'); };
  }
  function updateFrameLabel() {
    const map = {'9:16':'1080 × 1920','16:9':'1920 × 1080','21:9':'1920 × 820','1:1':'1080 × 1080','4:5':'1080 × 1350'};
    const ratio = $('aspect_ratio')?.value || current?.document?.settings?.aspect_ratio || '9:16';
    const dims = map[ratio] || '1080 × 1920';
    if ($('wb-preview-spec')) $('wb-preview-spec').textContent = ratio + ' · ' + dims.replace(/\s+/g, '');
    if ($('wb-render-dims')) $('wb-render-dims').textContent = dims;
  }
  function renderActivity() {
    const tasks = (current?.projects || []).map(B.task).filter(Boolean).slice(0,8);
    const identity = V.stable({tasks,canEdit:editable()}); if (identity === lastActivity) return; lastActivity = identity;
    renderLiveOverlay(tasks);
    const host = $('wb-activity'); host.replaceChildren();
    for (const task of tasks) {
      const item = node('article',undefined,'wb-job '+task.status); item.append(node('h4',task.title),node('p',task.label));
      if (task.progress !== null) { const bar = node('progress'); bar.value = task.progress; bar.max = 100; bar.setAttribute('aria-label','Actual render progress for '+task.title); item.append(bar); }
      const controls = node('div',undefined,'row'), open = button(task.status === 'ready' ? 'Preview' : 'Details',() => { C.viewProject(task.id); if (task.status !== 'ready') { showPanel('library'); libraryTab('projects'); } }); controls.append(open);
      for (const [enabled,action,label] of [[task.cancel,'cancel','Cancel'],[task.retry,'retry','Retry render']]) if (enabled) { const control = button(label,() => C.jobAction(task.id,action)); control.disabled = !editable(); controls.append(control); }
      item.append(controls); host.append(item);
    }
    if (!tasks.length) host.append(node('p','Your render queue is empty. Prepare scenes, then use Review & export to start a render.','muted-note'));
  }
  function renderDraftStatus() {
    const text = loadingDraft ? 'Opening draft…' : saving ? 'Saving…' : conflict ? 'Save conflict · copy available' : failedSave === documentFingerprint() ? 'Save needs attention' : currentDraft ? dirty() ? 'Unsaved changes' : 'Saved · revision '+currentDraft.revision : 'Unsaved draft';
    $('wb-save-state').textContent = text; $('wb-save-state').title = text;
    $('wb-save-draft').disabled = !editable() || !!saving || loadingDraft || conflict;
    $('wb-save-draft').title = currentDraft ? 'Save this draft. Later changes save automatically.' : 'Save a new workspace draft and enable autosave.';
    if ($('wb-new-draft')) $('wb-new-draft').disabled = !editable() || !!saving || loadingDraft;
    if ($('wb-save-copy')) { $('wb-save-copy').hidden = !conflict; $('wb-save-copy').disabled = !editable() || !!saving || loadingDraft; }
    $('wb-drafts').disabled = !!saving || loadingDraft || !!current?.busy || !!current?.blocked;
  }
  function renderDrafts() {
    const select = $('wb-drafts'); select.replaceChildren(); const blank = node('option','Choose a saved draft…'); blank.value = ''; select.append(blank);
    for (const draft of drafts) { const option = node('option',(draft.title || 'Untitled project')+' · v'+draft.revision); option.value = draft.id; select.append(option); }
    select.value = currentDraft?.id || ''; renderDraftStatus();
  }
  async function refreshDrafts() {
    try { const result = await C.api('/api/studio/drafts'); if (!Array.isArray(result)) throw new Error('Draft list could not be read.'); drafts = result.filter(value => B.id(value.id) && Number.isInteger(value.revision) && value.revision > 0); renderDrafts(); }
    catch (error) { say(error.message,true); }
  }
  function scheduleAutosave() {
    clearTimeout(autosaveTimer);
    if (!currentDraft || !dirty() || conflict || saving || loadingDraft || !editable() || failedSave === documentFingerprint()) return;
    autosaveTimer = setTimeout(() => { saveDraft(false,true).catch(error => say(error.message,true)); },1800);
  }
  async function saveDraft(asCopy=false,automatic=false) {
    if (saving) return saving;
    if (!editable() || loadingDraft || conflict && !asCopy) { if (!automatic) throw new Error(conflict ? 'This draft changed in another tab. Save a copy to preserve your edits.' : 'Wait for the current operation before saving.'); return null; }
    clearTimeout(autosaveTimer); commitHistory();
    const document = C.document(), fingerprint = V.stable(document), epoch = draftEpoch, previous = asCopy ? null : currentDraft;
    const body = {document,...(previous ? {id:previous.id,expected_revision:previous.revision} : {})};
    if (previous && savedFingerprint === fingerprint) return previous;
    saving = C.api('/api/studio/drafts',body).then(result => {
      if (!B.id(result.id) || !Number.isInteger(result.revision) || result.revision !== (previous ? previous.revision+1 : 1) || previous && result.id !== previous.id) throw new Error('The save response is inconsistent. Keep this page open and check saved drafts.');
      if (epoch !== draftEpoch) return result;
      currentDraft = result; savedFingerprint = fingerprint; conflict = false; failedSave = null;
      const summary = {id:result.id,title:result.title,revision:result.revision,updated_at:result.updated_at}; drafts = [summary,...drafts.filter(value => value.id !== result.id)];
      renderDrafts(); if (!automatic) say('Draft saved in your workspace. Further edits will save automatically.'); return result;
    }).catch(error => {
      failedSave = fingerprint;
      if (/changed|revision|conflict/i.test(error.message) && !current?.blocked) conflict = true;
      throw error;
    }).finally(() => { saving = null; renderDraftStatus(); scheduleAutosave(); });
    renderDraftStatus(); return saving;
  }
  async function loadDraft(id) {
    if (!B.id(id) || loadingDraft || current?.busy || current?.blocked) return;
    try {
      clearTimeout(autosaveTimer);
      await preserveBeforeReplace();
      const epoch = ++draftEpoch, fingerprint = documentFingerprint(); loadingDraft = true; renderDraftStatus();
      const result = await C.api('/api/studio/drafts/'+id);
      if (epoch !== draftEpoch || current?.blocked || fingerprint !== documentFingerprint()) throw new Error('The editor changed while the draft was opening. Your current edits were kept.');
      if (result.id !== id || !Number.isInteger(result.revision) || result.revision < 1) throw new Error('The draft response is inconsistent.');
      historyRestoring = true; C.restore(result.document,!current.canEdit); historyRestoring = false;
      currentDraft = result; savedFingerprint = documentFingerprint(); conflict = false; selected = 0;
      history.reset(C.document()); renderDrafts(); renderHistory(); showPanel('script'); say('Opened “'+result.title+'”. Prepare scenes when you are ready to render.');
    } catch (error) { say(error.message,true); }
    finally { historyRestoring = false; loadingDraft = false; $('wb-drafts').value = currentDraft?.id || ''; renderDraftStatus(); }
  }
  async function newDraft() {
    if (!editable() || loadingDraft) return;
    try {
      await preserveBeforeReplace();
      clearTimeout(autosaveTimer); draftEpoch++; currentDraft = null; savedFingerprint = null; conflict = false;
      const document = C.document(); document.settings.title = 'Untitled story'; document.settings.script = ''; document.scenes = [];
      historyRestoring = true; C.restore(document); historyRestoring = false; history.reset(C.document()); selected = 0; renderDrafts(); renderHistory(); showPanel('script',true);
    } catch (error) { historyRestoring = false; say(error.message,true); }
  }
  async function preserveBeforeReplace() {
    if (saving) await saving;
    if (current?.canEdit && dirty() && lastDocument) await saveDraft();
    if (current?.canEdit && dirty()) throw new Error('Your edits changed while saving. They remain in the editor. Save them, then open the draft or copy again.');
  }
  function receive(snapshot) {
    const previous = current; current = snapshot;
    $('wb-project-title').textContent = snapshot.document.settings.title || 'Untitled story';
    $('wb-director-controls').disabled = !editable();
    $('wb-import').disabled = !editable() || importing; $('wb-upload').disabled = !editable() || importing;
    const fingerprint = V.stable(snapshot.document);
    if (previous && previous.projectEditEpoch !== snapshot.projectEditEpoch) {
      clearTimeout(autosaveTimer); draftEpoch++; currentDraft = null; savedFingerprint = null; conflict = false; failedSave = null; selected = 0;
      history.reset(snapshot.document); renderDrafts();
    }
    if (!snapshot.loading && fingerprint !== lastDocument) {
      if (!lastDocument) history.reset(snapshot.document);
      else if (!historyRestoring) { clearTimeout(historyTimer); historyTimer = setTimeout(commitHistory,350); }
      lastDocument = fingerprint;
    }
    if (!previous?.scenes.length && snapshot.scenes.length && panel === 'script') showPanel('scenes');
    updateFrameLabel(); drawTimeline(); renderActivity(); updateTransport(); renderDraftStatus(); renderHistory(); scheduleAutosave();
    if (!initialized && !snapshot.loading && snapshot.context) { initialized = true; refreshAssets(); refreshDrafts(); }
  }
  for (const element of all('[data-panel]')) element.addEventListener('click',() => showPanel(element.dataset.panel));
  for (const element of all('[data-right-tab]')) element.addEventListener('click',() => showRight(element.dataset.rightTab));
  for (const element of all('[data-library-tab]')) {
    element.addEventListener('click',() => libraryTab(element.dataset.libraryTab));
    element.addEventListener('keydown',event => { if (!['ArrowLeft','ArrowRight'].includes(event.key)) return; event.preventDefault(); libraryTab(element.dataset.libraryTab === 'assets' ? 'projects' : 'assets'); (element.dataset.libraryTab === 'assets' ? $('wb-projects-tab') : $('wb-assets-tab')).focus(); });
  }
  $('wb-export').onclick = () => showRight('review');
  $('wb-import').onclick = () => { if (editable()) $('wb-upload').click(); };
  $('aspect_ratio')?.addEventListener('change', updateFrameLabel);
  updateFrameLabel();
  $('wb-upload').onchange = importMedia;
  $('wb-library-search').oninput = renderAssets; $('wb-library-filter').onchange = renderAssets;
  const refreshMedia = button('Refresh library',refreshAssets,'wb-text-button'); refreshMedia.id = 'wb-refresh-assets'; $('wb-assets-status').after(refreshMedia);
  $('wb-undo').onclick = () => stepHistory('undo'); $('wb-redo').onclick = () => stepHistory('redo');
  $('wb-move-left').onclick = () => moveScene(-1); $('wb-move-right').onclick = () => moveScene(1);
  $('wb-remove-scene').onclick = () => { if (!editable()) return; commitHistory(); C.removeScene(selected); commitHistory(); renderSelection(); };
  $('wb-zoom').oninput = () => { const zoom = Number($('wb-zoom').value); if (Number.isFinite(zoom) && zoom >= 1 && zoom <= 4) $('wb-timeline-content').style.width = (zoom*100)+'%'; };
  $('wb-play').onclick = async () => {
    const btn = $('wb-play'), video = $('v'), renderBox = $('wb-live-render');
    if (btn.disabled) return;
    if ((!video || video.hidden) && (!renderBox || renderBox.hidden) && window.StudioLivePreview?.togglePlay) {
      window.StudioLivePreview.togglePlay();
      updateTransport();
      return;
    }
    try { if (video.paused) await video.play(); else video.pause(); } catch (_) { say('Use the video player to start playback.'); }
    updateTransport();
  };
  for (const event of ['loadedmetadata','durationchange','timeupdate','play','pause','ended','emptied']) $('v').addEventListener(event,updateTransport);
  if ($('wb-preview-mode-toggle')) {
    $('wb-preview-mode-toggle').onclick = () => {
      const live = window.StudioLivePreview;
      if (!live?.setMode) return;
      const video = $('v');
      const mode = live.getState?.()?.mode || (video && !video.hidden ? 'render' : 'live');
      live.setMode(mode === 'live' ? 'render' : 'live');
      updateTransport();
    };
  }
  function scrubRulerAt(clientX) {
    const markers = $('wb-ruler')?.querySelector('.wb-ruler-markers') || $('wb-ruler');
    if (!markers) return;
    const bounds = markers.getBoundingClientRect();
    if (!bounds || !bounds.width) return;
    const u = Math.max(0,Math.min(1,(clientX-bounds.left)/bounds.width));
    const video = $('v'), renderBox = $('wb-live-render');
    const plan = current && B.timeline(current);
    const project = current?.projects.find(item => item.id === current.active);
    const renderedVisible = project?.status === 'ready' && video && !video.hidden;
    if (renderedVisible) {
      if (!plan?.seekable || !Number.isFinite(video.duration)) return;
      video.currentTime = u*Math.min(plan.total,video.duration);
      return;
    }
    if (renderBox && !renderBox.hidden) return;
    const liveState = window.StudioLivePreview?.getState?.();
    if (!liveState || !liveState.sceneCount || !window.StudioLivePreview?.seekToTime) return;
    let targetSec = 0, targetScene = 0;
    if (plan?.basis === 'untimed' && plan.clips?.length && Array.isArray(liveState.clips) && liveState.clips.length) {
      const pClip = plan.clips.find(c => u >= c.offset && u <= c.offset + c.width) || plan.clips[plan.clips.length-1];
      const lClip = liveState.clips[pClip.index] || liveState.clips[liveState.clips.length-1];
      const localT = Math.max(0,Math.min(1,(u-pClip.offset)/Math.max(1e-6,pClip.width)));
      targetSec = (lClip?.start || 0)+localT*(lClip?.duration || 0);
      targetScene = pClip.index;
    } else {
      const total = (plan && (plan.basis === 'measured' || plan.basis === 'estimated') && plan.total > 0) ? plan.total : (liveState.totalDuration || 0);
      targetSec = u*total;
      if (Array.isArray(liveState.clips) && liveState.clips.length) {
        const found = liveState.clips.findIndex(c => targetSec >= c.start && targetSec < (c.end ?? (c.start+c.duration)));
        targetScene = found >= 0 ? found : liveState.clips.length-1;
      }
    }
    window.StudioLivePreview.seekToTime(targetSec);
    const updatedState = window.StudioLivePreview.getState?.();
    if (updatedState && Number.isInteger(updatedState.sceneIndex)) targetScene = updatedState.sceneIndex;
    if (current?.scenes?.length && targetScene >= 0 && targetScene < current.scenes.length) selectScene(targetScene,{seek:false,reveal:false,focus:false});
    updateTransport();
  }
  const rulerEl = $('wb-ruler');
  if (rulerEl) {
    let draggingRuler = false, activePointerId = null;
    rulerEl.addEventListener('pointerdown',event => {
      if (event.button !== undefined && event.button !== 0) return;
      draggingRuler = true; activePointerId = event.pointerId;
      try { rulerEl.setPointerCapture?.(event.pointerId); } catch (_) {}
      scrubRulerAt(event.clientX);
    });
    rulerEl.addEventListener('pointermove',event => {
      if (!draggingRuler) return;
      if (activePointerId !== null && event.pointerId !== undefined && event.pointerId !== activePointerId) return;
      scrubRulerAt(event.clientX);
    });
    const stopRulerDrag = () => {
      if (!draggingRuler) return;
      draggingRuler = false;
      try { if (activePointerId !== null && rulerEl.hasPointerCapture?.(activePointerId)) rulerEl.releasePointerCapture?.(activePointerId); } catch (_) {}
      activePointerId = null;
    };
    rulerEl.addEventListener('pointerup',stopRulerDrag);
    rulerEl.addEventListener('pointercancel',stopRulerDrag);
    rulerEl.onclick = event => { scrubRulerAt(event.clientX); };
  }
  $('wb-save-draft').onclick = () => saveDraft().catch(error => say(error.message,true));
  $('wb-drafts').onchange = () => loadDraft($('wb-drafts').value);
  if ($('wb-new-draft')) $('wb-new-draft').onclick = newDraft;
  if ($('wb-save-copy')) $('wb-save-copy').onclick = () => saveDraft(true).catch(error => say(error.message,true));
  document.addEventListener('click',event => {
    const link = event.target.closest?.('a[href^="#"]'); if (!link) return;
    const name = {'#script-heading':'script','#timeline-heading':'scenes','#visual-heading':'look','#voice-heading':'sound'}[link.getAttribute('href')];
    if (name) { event.preventDefault(); showPanel(name,true); }
  });
  document.addEventListener('keydown',event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); saveDraft().catch(error => say(error.message,true)); return; }
    if (['INPUT','TEXTAREA','SELECT'].includes(event.target.tagName) || event.target.isContentEditable) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); stepHistory(event.shiftKey ? 'redo' : 'undo'); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') { event.preventDefault(); stepHistory('redo'); }
    else if (event.code === 'Space' && !event.ctrlKey && !event.metaKey && !event.altKey && !['BUTTON','A'].includes(event.target.tagName)) { event.preventDefault(); $('wb-play').click(); }
  });
  function installPanelResizers() {
    const KEY = 'studio_panel_sizes_v1';
    const root = document.documentElement;
    if (!root?.style?.setProperty || !document.createElement) return;
    const apply = (sizes) => {
      if (!sizes) return;
      if (sizes.left) root.style.setProperty('--wb-left', sizes.left + 'px');
      if (sizes.right) root.style.setProperty('--wb-right', sizes.right + 'px');
      if (sizes.timeline) root.style.setProperty('--wb-timeline', sizes.timeline + 'px');
    };
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; apply(saved); } catch (_) {}
    const save = () => { try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (_) {} };
    const attach = (host, cls, title, onDrag, onReset) => {
      if (!host) return;
      const handle = document.createElement('div');
      handle.className = 'wb-resizer ' + cls;
      handle.title = title + ' (drag to resize · double-click to reset)';
      handle.setAttribute('aria-hidden', 'true');
      host.appendChild(handle);
      handle.addEventListener('dblclick', () => { onReset(); save(); });
      handle.addEventListener('pointerdown', (startEvent) => {
        if (window.innerWidth <= 1020) return;
        startEvent.preventDefault();
        handle.classList.add('dragging');
        handle.setPointerCapture?.(startEvent.pointerId);
        const startX = startEvent.clientX, startY = startEvent.clientY;
        const rect = host.getBoundingClientRect();
        const move = (ev) => onDrag(ev.clientX - startX, ev.clientY - startY, rect);
        const up = () => {
          handle.classList.remove('dragging');
          window.removeEventListener('pointermove', move);
          window.removeEventListener('pointerup', up);
          save();
        };
        window.addEventListener('pointermove', move);
        window.addEventListener('pointerup', up);
      });
    };
    const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, Math.round(v)));
    // Left panels share grid column 2 — attach handle to each left panel
    for (const panel of all('.wb-left-panel')) {
      attach(panel, 'wb-resizer-left', 'Resize left panel', (dx, _dy, rect) => {
        const w = clamp(rect.width + dx, 200, Math.min(520, window.innerWidth * 0.42));
        saved.left = w; root.style.setProperty('--wb-left', w + 'px');
      }, () => { delete saved.left; root.style.removeProperty('--wb-left'); });
    }
    for (const panel of all('.wb-right-panel')) {
      attach(panel, 'wb-resizer-right', 'Resize AI panel', (dx, _dy, rect) => {
        const w = clamp(rect.width - dx, 230, Math.min(520, window.innerWidth * 0.44));
        saved.right = w; root.style.setProperty('--wb-right', w + 'px');
      }, () => { delete saved.right; root.style.removeProperty('--wb-right'); });
    }
    attach($('wb-timeline'), 'wb-resizer-timeline', 'Resize timeline', (_dx, dy, rect) => {
      const h = clamp(rect.height - dy, 110, Math.min(440, window.innerHeight * 0.55));
      saved.timeline = h; root.style.setProperty('--wb-timeline', h + 'px');
    }, () => { delete saved.timeline; root.style.removeProperty('--wb-timeline'); });
  }
  installPanelResizers();
  if (typeof MutationObserver === 'function') {
    const visibilityObserver = new MutationObserver(() => { updateTransport(); });
    if ($('v')) visibilityObserver.observe($('v'),{attributes:true,attributeFilter:['hidden']});
    if ($('wb-live-render')) visibilityObserver.observe($('wb-live-render'),{attributes:true,attributeFilter:['hidden']});
  }
  document.addEventListener('DOMContentLoaded',() => {
    ensureLivePreviewSubscription();
    updateTransport();
    if (!liveSubscribed) setTimeout(() => { if (!liveSubscribed) { ensureLivePreviewSubscription(); if (liveSubscribed) updateTransport(); } },0);
  });
  window.addEventListener('beforeunload',event => { if (current?.canEdit && initialized && dirty() && (currentDraft || history.canUndo)) { event.preventDefault(); event.returnValue = ''; } });
  // Exported only for controlled integration tests and support diagnostics.
  window.StudioWorkbenchUI = Object.freeze({showPanel,showRight,selectScene,refreshAssets,saveDraft,loadDraft,newDraft,get selected(){return selected;},get draft(){return currentDraft ? {...currentDraft} : null;},get assets(){return assets.map(item => ({...item}));}});
  ensureLivePreviewSubscription();
  C.beforeProjectEdit(preserveBeforeReplace);
  C.subscribe(receive);
})();
