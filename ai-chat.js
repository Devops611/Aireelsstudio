/* AI Reels Studio — Dual-Slot AI Chatbox (Brain LLM + Wan 2.2 Video Engine) */
(() => {
  'use strict';

  const LLM_KEY = 'studio_ai_llm_conn_v2';
  const LLM_SESSION_KEY = 'studio_ai_llm_key_v2';
  const WAN_KEY = 'studio_ai_wan_conn_v2';
  const $ = (id) => document.getElementById(id);

  const state = {
    llm: {
      base_url: '',
      adapter: 'openai',
      model: '',
      models: [],
      api_key: '',
      connected: false,
    },
    wan: {
      base_url: '',
      model: '',
      gpus: 0,
      ready: false,
      connected: false,
    },
    messages: [],
  };

  let creatorRecipes = [];
  let pendingPrepare = null;

  function loadSaved() {
    try {
      const llm = JSON.parse(localStorage.getItem(LLM_KEY) || 'null');
      if (llm && typeof llm.base_url === 'string' && llm.base_url) {
        state.llm.base_url = llm.base_url;
        state.llm.adapter = llm.adapter || 'openai';
        state.llm.model = llm.model || '';
        state.llm.models = Array.isArray(llm.models) ? llm.models : (state.llm.model ? [state.llm.model] : []);
        state.llm.api_key = sessionStorage.getItem(LLM_SESSION_KEY) || '';
        state.llm.connected = Boolean(state.llm.base_url && state.llm.model);
      }
      const wan = JSON.parse(localStorage.getItem(WAN_KEY) || 'null');
      if (wan && typeof wan.base_url === 'string' && wan.base_url) {
        state.wan.base_url = wan.base_url;
        state.wan.model = wan.model || 'Wan 2.2';
        state.wan.gpus = Number(wan.gpus) || 0;
        state.wan.ready = Boolean(wan.ready);
        state.wan.connected = true;
      }
    } catch (_) {
      // ignore invalid storage
    }
  }

  function persist() {
    try {
      localStorage.setItem(LLM_KEY, JSON.stringify({
        base_url: state.llm.base_url,
        adapter: state.llm.adapter,
        model: state.llm.model,
        models: state.llm.models.slice(0, 50),
      }));
      if (state.llm.api_key) {
        sessionStorage.setItem(LLM_SESSION_KEY, state.llm.api_key);
      }
      localStorage.setItem(WAN_KEY, JSON.stringify({
        base_url: state.wan.base_url,
        model: state.wan.model,
        gpus: state.wan.gpus,
        ready: state.wan.ready,
      }));
    } catch (_) {
      // ignore storage errors
    }
  }

  function setStatus(id, text, cls) {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.className = 'ai-detect-status' + (cls ? ' ' + cls : '');
  }

  function updateBadges() {
    const llmBadge = $('ai-conn-badge');
    if (llmBadge) {
      if (state.llm.connected && state.llm.model) {
        llmBadge.textContent = 'LLM: ' + state.llm.model;
        llmBadge.className = 'ai-conn-badge connected';
        llmBadge.title = `${state.llm.adapter} · ${state.llm.base_url}`;
      } else {
        llmBadge.textContent = 'No LLM';
        llmBadge.className = 'ai-conn-badge';
      }
    }

    const wanBadge = $('ai-wan-badge');
    if (wanBadge) {
      if (state.wan.connected && state.wan.base_url) {
        wanBadge.textContent = state.wan.ready
          ? `GPU Ready (${state.wan.gpus || 1})`
          : `GPU Loading (${state.wan.gpus || 1})`;
        wanBadge.className = 'ai-conn-badge video';
        wanBadge.title = `${state.wan.model} · ${state.wan.base_url}`;
      } else {
        wanBadge.textContent = 'No GPU';
        wanBadge.className = 'ai-conn-badge';
      }
    }

    const hint = $('ai-mode-hint');
    if (hint) {
      if (state.llm.connected && state.wan.connected) {
        hint.className = 'ai-mode-hint';
        hint.textContent = 'FULL STUDIO READY: Chat writes scripts & edits; Wan 2.2 renders cinematic clips.';
      } else if (state.llm.connected) {
        hint.className = 'ai-mode-hint';
        hint.textContent = 'SCRIPT & EDIT MODE: Chat to write scripts, translate, or edit scenes, then click Apply edits to Studio.';
      } else if (state.wan.connected) {
        hint.className = 'ai-mode-hint video';
        hint.textContent = 'WAN 2.2 CONNECTED: Use Apply Recipe or connect a Script LLM above, then click Render on Wan 2.2.';
      } else {
        hint.className = 'ai-mode-hint';
        hint.textContent = 'Step 1: Connect a Script LLM (or Apply Recipe). Step 2: Connect Wan 2.2 for AI video clips.';
      }
    }
  }

  function renderModelSelect() {
    const sel = $('ai-model-select');
    if (!sel) return;
    sel.innerHTML = '';
    if (!state.llm.models.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Auto-detected model';
      sel.appendChild(opt);
      sel.disabled = true;
      return;
    }
    state.llm.models.forEach((m) => {
      const opt = document.createElement('option');
      opt.value = m;
      opt.textContent = m;
      if (m === state.llm.model) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.disabled = false;
  }

  function currentProjectContext() {
    const ctx = {};
    const fields = {
      title: 't',
      script: 's',
      style: 'style',
      language: 'language',
      category: 'ai-category-select',
    };
    Object.entries(fields).forEach(([k, id]) => {
      const el = $(id);
      if (el && el.value) ctx[k] = k === 'script' ? el.value.slice(0, 3000) : el.value;
    });
    const durEl = $('target-seconds');
    if (durEl && durEl.value) ctx.duration = Number(durEl.value) || 30;
    return ctx;
  }

  async function syncPreparedStoryboard() {
    if (pendingPrepare) {
      try { await pendingPrepare; } catch (_) {}
    }
    const creator = window.StudioCreator;
    if (!creator || typeof creator.action !== 'function') return null;
    const snap = creator.snapshot?.();
    if (!snap?.canEdit || snap?.blocked || snap?.loading || snap?.busy) return null;
    if (!String($('s')?.value || '').trim()) return null;
    const task = Promise.resolve().then(() => creator.action('prepare')).catch(() => null);
    pendingPrepare = task;
    try {
      return await task;
    } finally {
      if (pendingPrepare === task) pendingPrepare = null;
    }
  }

  function applyEdits(edits, options = {}) {
    if (!edits || typeof edits !== 'object') return;
    const fire = (el) => {
      if (!el) return;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const setVal = (id, val) => {
      const el = $(id);
      if (!el || val === undefined || val === null) return;
      el.value = String(val);
      fire(el);
    };
    if (typeof edits.title === 'string') setVal('t', edits.title);
    if (typeof edits.script === 'string') setVal('s', edits.script);
    if (typeof edits.style === 'string') setVal('style', edits.style);
    if (typeof edits.language === 'string') setVal('language', edits.language);
    if (Number.isInteger(edits.duration)) setVal('target-seconds', edits.duration);
    if (Number.isInteger(edits.speed)) setVal('speed', edits.speed);
    if (typeof edits.voice_provider === 'string') setVal('voice_provider', edits.voice_provider);
    if (typeof edits.voice_gender === 'string') setVal('voice_gender', edits.voice_gender);
    if (typeof edits.voice_name === 'string') setVal('voice_name', edits.voice_name);
    if (typeof edits.aspect_ratio === 'string') setVal('aspect_ratio', edits.aspect_ratio);
    if (typeof edits.music_mood === 'string') setVal('music_mood', edits.music_mood);
    if (typeof edits.captions === 'string') {
      const mapped = edits.captions === 'phrase' ? 'plain' : edits.captions;
      setVal('caption_mode', mapped);
    }
    if (typeof edits.music === 'boolean' && $('music')) { $('music').checked = edits.music; fire($('music')); }
    if (typeof edits.sfx === 'boolean' && $('sfx')) { $('sfx').checked = edits.sfx; fire($('sfx')); }
    appendMessage('system', 'Applied pro edits to Studio project.');
    if (!options.skipPrepare) {
      syncPreparedStoryboard();
    }
  }

  async function triggerRealRender(edits, btn) {
    const cleanEdits = edits && typeof edits === 'object' ? edits : {};
    btn.disabled = true;
    try {
      if (pendingPrepare) {
        try { await pendingPrepare; } catch (_) {}
      }
      applyEdits(cleanEdits, { skipPrepare: true });
      const lines = String(cleanEdits.script || $('s')?.value || '')
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
      if (!lines.length) {
        appendMessage('assistant', 'Cannot render: script is empty.');
        return;
      }
      const wordCount = lines.join(' ').split(/\s+/).filter(Boolean).length;
      const requestedDur = Number.isInteger(cleanEdits.duration) ? cleanEdits.duration : (Number($('target-seconds')?.value) || 30);
      const speed = Number.isInteger(cleanEdits.speed) ? cleanEdits.speed : (Number($('speed')?.value) || 0);
      const wps = 2.15 * (1 + speed / 100);
      const minSafeDur = Math.max(5, Math.min(240, Math.ceil(wordCount / Math.max(1.2, wps) + lines.length * 0.9 + 4)));
      const targetSeconds = Math.min(240, Math.max(requestedDur, minSafeDur));
      if (targetSeconds > requestedDur) {
        if ($('target-seconds')) {
          $('target-seconds').value = String(targetSeconds);
          $('target-seconds').dispatchEvent(new Event('input', { bubbles: true }));
          $('target-seconds').dispatchEvent(new Event('change', { bubbles: true }));
        }
        appendMessage('system', `Auto-adjusted max duration from ${requestedDur}s to ${targetSeconds}s so complete narration fits without cutting.`);
      }
      await syncPreparedStoryboard();
      const snap = window.StudioCreator?.snapshot?.();
      const settings = snap?.document?.settings || {};
      const rawScript = lines.join('\n');
      const hasAlignedPrepared = Boolean(
        snap?.prepared &&
        Array.isArray(snap.scenes) &&
        snap.scenes.length > 0 &&
        (!window.StudioVideo?.aligned || window.StudioVideo.aligned(rawScript, snap.scenes))
      );
      const storyboard = hasAlignedPrepared
        ? snap.scenes.map((scene) => ({
            narration: scene.narration,
            transition: scene.transition || settings.transition || $('transition')?.value || 'fade',
            visual: scene.visual || 'orbit',
            duration: Number.isFinite(Number(scene.duration)) ? Number(scene.duration) : 0,
            ...(scene.visual_kind !== undefined ? { visual_kind: scene.visual_kind } : {}),
            ...(scene.headline !== undefined ? { headline: scene.headline } : {}),
            ...(scene.style_recipe_id !== undefined ? {
              style_recipe_id: scene.style_recipe_id,
              style_recipe_mode: scene.style_recipe_mode || 'reference',
            } : {}),
            ...(scene.media_asset_id !== undefined ? {
              media_asset_id: scene.media_asset_id,
              media_fit: scene.media_fit || 'cover',
              media_start: Number.isFinite(Number(scene.media_start)) ? Number(scene.media_start) : 0,
            } : {}),
          }))
        : lines.map((narration) => ({
            narration,
            transition: settings.transition || $('transition')?.value || 'fade',
            visual: 'orbit',
            duration: 0,
          }));
      const voiceVol = Number(settings.voice_volume ?? $('voice_volume')?.value ?? 1);
      const musicVol = Number(settings.music_volume ?? $('music_volume')?.value ?? 1);
      const spec = {
        title: String(cleanEdits.title || settings.title || $('t')?.value || 'AI Studio Video').slice(0, 100),
        script: storyboard.map((scene) => scene.narration).join('\n'),
        style: cleanEdits.style || settings.style || $('style')?.value || 'cinematic',
        transition: settings.transition || $('transition')?.value || 'fade',
        language: cleanEdits.language || settings.language || $('language')?.value || 'en',
        reference_style: settings.reference_style ?? ($('refstyle')?.value || ''),
        target_seconds: targetSeconds,
        pacing_mode: settings.pacing_mode || $('pacing-mode')?.value || 'natural',
        speed,
        voice_provider: cleanEdits.voice_provider || settings.voice_provider || $('voice_provider')?.value || 'edge',
        voice_gender: cleanEdits.voice_gender || settings.voice_gender || $('voice_gender')?.value || 'female',
        voice_name: cleanEdits.voice_name || settings.voice_name || $('voice_name')?.value || '',
        alignment: settings.alignment || $('alignment')?.value || 'native',
        caption_mode: (cleanEdits.captions === 'phrase' ? 'plain' : cleanEdits.captions) || settings.caption_mode || $('caption_mode')?.value || 'karaoke',
        aspect_ratio: cleanEdits.aspect_ratio || settings.aspect_ratio || $('aspect_ratio')?.value || '9:16',
        music_mood: cleanEdits.music_mood || settings.music_mood || $('music_mood')?.value || 'cinematic',
        voice_volume: Number.isFinite(voiceVol) ? voiceVol : 1,
        music_volume: Number.isFinite(musicVol) ? musicVol : 1,
        music: typeof cleanEdits.music === 'boolean' ? cleanEdits.music : (typeof settings.music === 'boolean' ? settings.music : ($('music')?.checked !== false)),
        sfx: typeof cleanEdits.sfx === 'boolean' ? cleanEdits.sfx : (typeof settings.sfx === 'boolean' ? settings.sfx : ($('sfx')?.checked !== false)),
        scenes: storyboard.map((scene) => scene.narration),
        storyboard,
      };
      const res = await postJson('/api/director/create-video', spec);
      const jobId = typeof res.job?.id === 'string' ? res.job.id : '';
      appendMessage('system', `Video render queued (${jobId.slice(0, 8)}). Watch live % progress in the center Composition screen!`);
      await window.StudioCreator?.refresh?.({ force: true });
      if (/^[a-f0-9]{32}$/.test(jobId)) {
        window.StudioCreator?.viewProject?.(jobId);
      }
    } catch (err) {
      appendMessage('assistant', 'Render error: ' + (err.message || 'Could not queue render.'));
    } finally {
      btn.disabled = false;
    }
  }

  async function triggerYouTubeSchedule(edits, btn) {
    const snap = window.StudioCreator?.snapshot?.();
    const readyProjects = (snap?.projects || []).filter((p) => p.status === 'ready');
    const latest = readyProjects[0];
    if (!latest) {
      appendMessage('assistant', 'No finished video ready yet. Click "Render Video Now" first, wait until it reaches 100%, then click "Schedule YouTube".');
      return;
    }
    btn.disabled = true;
    try {
      const res = await postJson('/api/director/schedule-youtube', {
        project: latest.id,
        title: edits.title || latest.title || 'AI Reels Studio Video',
        youtube: edits.youtube || {},
        consent: false,
      });
      appendMessage('system', `${res.message} (Project: ${latest.title || latest.id.slice(0, 8)})`);
    } catch (err) {
      appendMessage('assistant', 'YouTube schedule error: ' + (err.message || 'Failed.'));
    } finally {
      btn.disabled = false;
    }
  }

  async function runSystemCheck() {
    const out = $('ai-system-status');
    const btn = $('ai-system-check-btn');
    if (btn) btn.disabled = true;
    if (out) out.textContent = 'Checking real system status…';
    try {
      const res = await fetch('/api/director/system-status', { credentials: 'same-origin' });
      const d = await res.json();
      const t = d.tools || {};
      const yt = d.youtube || {};
      const lines = [
        `Render: ${d.render_ready ? 'READY' : 'MISSING TOOLS'} (ffmpeg=${t.ffmpeg ? 'OK' : 'NO'}, ffprobe=${t.ffprobe ? 'OK' : 'NO'}, edge_tts=${t.edge_tts ? 'OK' : 'NO'}, espeak=${t.espeak ? 'OK' : 'NO'})`,
        `Worker: ${d.render_worker?.online ? 'ONLINE' : 'OFFLINE'} (${d.render_worker?.count || 0})`,
        `YouTube: ${yt.live_ready ? 'LIVE READY' : yt.connected ? 'Connected (need ENABLE_LIVE_PUBLISH=1)' : 'Not connected (/social.html)'}`,
        `Env Keys: ${(d.llm_env_keys || []).join(', ') || 'none'}`,
      ];
      if (out) {
        out.className = 'ai-detect-status ' + (d.render_ready ? 'ok' : 'err');
        out.textContent = lines.join(' | ');
      }
      appendMessage('system', lines.join('\n'));
    } catch (err) {
      if (out) {
        out.className = 'ai-detect-status err';
        out.textContent = 'System check failed: ' + err.message;
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      credentials: 'same-origin',
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function resolveTargetSceneIndex(rawIndex) {
    const lpCount = window.StudioLivePreview?.getState?.()?.sceneCount;
    const creatorCount = window.StudioCreator?.snapshot?.()?.scenes?.length;
    const count = Number.isInteger(lpCount) && lpCount > 0
      ? lpCount
      : (Number.isInteger(creatorCount) && creatorCount > 0 ? creatorCount : 0);
    const idx = Number.isInteger(rawIndex) ? rawIndex : 0;
    if (count > 0) return Math.max(0, Math.min(idx, count - 1));
    return Math.max(0, idx);
  }

  function attachClipToPreview(sceneIdx, dlUrl, clipLabel) {
    const resolvedIdx = resolveTargetSceneIndex(sceneIdx);
    if (typeof window.StudioLivePreview?.attachWanClip === 'function') {
      window.StudioLivePreview.attachWanClip(resolvedIdx, dlUrl, clipLabel);
    }
    if (typeof CustomEvent === 'function' && typeof window?.dispatchEvent === 'function') {
      window.dispatchEvent(new CustomEvent('studio:wan-clip-attached', {
        detail: { sceneIndex: resolvedIdx, url: dlUrl, label: clipLabel },
      }));
    }
    return resolvedIdx;
  }

  function pollWanJob(serverUrl, filename, labelEl, containerEl, targetSceneIdx = 0, clipLabel = '') {
    let attempts = 0;
    const tick = async () => {
      attempts += 1;
      if (attempts > 240) return;
      try {
        const res = await fetch('/api/wan/status?url=' + encodeURIComponent(serverUrl), { credentials: 'same-origin' });
        const data = await res.json();
        const job = (data.jobs || []).find((j) => j.filename === filename);
        if (!job) {
          labelEl.textContent = data.ready
            ? `Waiting for ${filename} in queue…`
            : `Loading Wan 2.2 model on GPU (${data.gpus || 0} GPUs)…`;
          setTimeout(tick, 5000);
          return;
        }
        if (job.status === 'done' && job.url) {
          const dlUrl = serverUrl.replace(/\/$/, '') + job.url;
          const label = clipLabel || filename;
          const attachedIdx = attachClipToPreview(targetSceneIdx, dlUrl, label);
          labelEl.textContent = `Ready: ${filename} (Scene ${attachedIdx + 1})`;
          const vid = document.createElement('video');
          try {
            const parsed = new URL(dlUrl, window.location?.href || 'http://localhost');
            if (parsed.origin !== (window.location?.origin || '')) {
              vid.crossOrigin = 'anonymous';
            }
          } catch (_) {}
          vid.src = dlUrl;
          vid.controls = true;
          containerEl.appendChild(vid);
          const dl = document.createElement('a');
          dl.href = dlUrl;
          dl.download = filename;
          dl.className = 'ai-apply-btn';
          dl.style.cssText = 'display:inline-block;margin-top:6px;text-decoration:none';
          dl.textContent = 'Download MP4 ↓';
          containerEl.appendChild(dl);
          const previewBtn = document.createElement('button');
          previewBtn.type = 'button';
          previewBtn.className = 'ai-apply-btn';
          previewBtn.style.cssText = 'margin-top:6px;margin-left:6px';
          previewBtn.textContent = 'Preview in Scene';
          previewBtn.addEventListener('click', () => {
            const currentSelected = window.StudioWorkbenchUI?.selected ?? targetSceneIdx;
            const idx = attachClipToPreview(currentSelected, dlUrl, label);
            labelEl.textContent = `Ready: ${filename} (Scene ${idx + 1})`;
          });
          containerEl.appendChild(previewBtn);
          return;
        }
        if (job.status === 'error') {
          labelEl.style.color = '#fca5a5';
          labelEl.textContent = `Failed (${filename}): ${job.error || 'Unknown error'}`;
          return;
        }
        labelEl.textContent = job.status === 'running'
          ? `Rendering ${filename} on Kaggle GPU…`
          : `Queued ${filename} — waiting on GPU…`;
        setTimeout(tick, 5000);
      } catch (_) {
        setTimeout(tick, 6000);
      }
    };
    setTimeout(tick, 2500);
  }

  async function queueWanPrompts(prompts) {
    if (!state.wan.connected || !state.wan.base_url) {
      setStatus('ai-wan-status', 'Connect your Wan 2.2 Cloudflare URL in slot 2 first.', 'err');
      return;
    }
    const list = prompts.filter((p) => typeof p === 'string' && p.trim());
    if (!list.length) return;
    const isMulti = list.length > 1;
    const selectedScene = Number.isInteger(window.StudioWorkbenchUI?.selected)
      ? window.StudioWorkbenchUI.selected
      : 0;
    for (let i = 0; i < list.length; i++) {
      const prompt = list[i];
      const targetSceneIdx = isMulti ? i : selectedScene;
      try {
        const res = await postJson('/api/director/chat', {
          messages: [{ role: 'user', content: prompt }],
          base_url: state.wan.base_url,
          model: state.wan.model,
          adapter: 'wan',
        });
        appendMessage('assistant', `Queued Wan 2.2 clip: "${prompt.slice(0, 72)}…"`, {
          video_job: res.video_job,
          targetSceneIdx,
          wanLabel: prompt.slice(0, 72),
        });
      } catch (err) {
        appendMessage('assistant', 'Wan 2.2 error: ' + (err.message || 'Could not queue clip.'));
      }
    }
  }

  function appendMessage(role, text, extra) {
    const log = $('ai-chat-log');
    if (!log) return;
    const box = document.createElement('div');
    box.className = 'ai-msg ' + role;
    box.textContent = text;

    if (extra && extra.edits) {
      const actions = document.createElement('div');
      actions.className = 'ai-edit-actions';
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button';
      applyBtn.className = 'ai-apply-btn';
      applyBtn.textContent = 'Apply edits';
      applyBtn.addEventListener('click', () => applyEdits(extra.edits));
      actions.appendChild(applyBtn);

      if (typeof extra.edits.script === 'string' && extra.edits.script.trim()) {
        const renderNowBtn = document.createElement('button');
        renderNowBtn.type = 'button';
        renderNowBtn.className = 'ai-apply-btn ai-btn-render';
        renderNowBtn.textContent = 'Render Now';
        renderNowBtn.addEventListener('click', () => triggerRealRender(extra.edits, renderNowBtn));
        actions.appendChild(renderNowBtn);
      }

      if (extra.edits.youtube || (typeof extra.edits.script === 'string' && extra.edits.script.trim())) {
        const ytBtn = document.createElement('button');
        ytBtn.type = 'button';
        ytBtn.className = 'ai-apply-btn ai-btn-yt';
        ytBtn.textContent = 'YouTube';
        ytBtn.addEventListener('click', () => triggerYouTubeSchedule(extra.edits, ytBtn));
        actions.appendChild(ytBtn);
      }

      if (Array.isArray(extra.edits.wan_prompts) && extra.edits.wan_prompts.length) {
        const renderBtn = document.createElement('button');
        renderBtn.type = 'button';
        renderBtn.className = 'ai-apply-btn';
        renderBtn.textContent = `Wan (${extra.edits.wan_prompts.length})`;
        renderBtn.title = `Render ${extra.edits.wan_prompts.length} clip(s) on Wan 2.2`;
        renderBtn.addEventListener('click', () => queueWanPrompts(extra.edits.wan_prompts));
        actions.appendChild(renderBtn);

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'ai-apply-btn';
        copyBtn.textContent = 'Copy Prompts';
        copyBtn.addEventListener('click', async () => {
          const raw = extra.edits.wan_prompts.join('\n');
          try { await navigator.clipboard.writeText(raw); copyBtn.textContent = 'Copied!'; }
          catch (_) { appendMessage('system', raw); }
        });
        actions.appendChild(copyBtn);
      }
      box.appendChild(actions);
    }

    if (extra && extra.video_job && extra.video_job.server_url) {
      const liveBox = document.createElement('div');
      liveBox.className = 'ai-job-live';
      const label = document.createElement('div');
      label.textContent = `Queued: ${extra.video_job.filename} — checking Kaggle GPU…`;
      liveBox.appendChild(label);
      const actions = document.createElement('div');
      actions.className = 'ai-edit-actions';
      const link = document.createElement('a');
      link.href = extra.video_job.server_url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.className = 'ai-apply-btn';
      link.style.textDecoration = 'none';
      link.textContent = 'Open Wan 2.2 Queue ↗';
      actions.appendChild(link);
      liveBox.appendChild(actions);
      box.appendChild(liveBox);
      const fallbackSelected = Number.isInteger(window.StudioWorkbenchUI?.selected)
        ? window.StudioWorkbenchUI.selected
        : 0;
      const targetSceneIdx = Number.isInteger(extra.targetSceneIdx) ? extra.targetSceneIdx : fallbackSelected;
      const wanLabel = extra.wanLabel || extra.video_job.filename || 'Wan 2.2 clip';
      pollWanJob(extra.video_job.server_url, extra.video_job.filename, label, liveBox, targetSceneIdx, wanLabel);
    }

    log.appendChild(box);
    log.scrollTop = log.scrollHeight;
  }

  function saveWanConnection(info) {
    state.wan.base_url = info.base_url;
    state.wan.model = info.selected_model || 'Wan 2.2';
    state.wan.gpus = Number(info.gpus) || 0;
    state.wan.ready = Boolean(info.ready);
    state.wan.connected = true;
    if ($('ai-wan-url')) $('ai-wan-url').value = info.base_url;
    updateBadges();
    persist();
    setStatus(
      'ai-wan-status',
      `${state.wan.model} · ${state.wan.gpus} GPU(s) · ${state.wan.ready ? 'Ready!' : 'Loading model…'}`,
      'ok'
    );
  }

  async function handleAutoDetectLlm() {
    const rawUrl = ($('ai-custom-url')?.value || '').trim();
    const apiKey = ($('ai-custom-key')?.value || '').trim();
    const btn = $('ai-detect-btn');
    if (!rawUrl) {
      setStatus('ai-detect-status', 'Paste a Script LLM URL first.', 'err');
      return;
    }
    btn.disabled = true;
    setStatus('ai-detect-status', 'Detecting models automatically…', '');
    try {
      const info = await postJson('/api/models/auto-detect', { base_url: rawUrl, api_key: apiKey });
      if (info.kind === 'video') {
        // Smart routing: keep Script LLM untouched and place Wan 2.2 in slot 2!
        saveWanConnection(info);
        setStatus('ai-detect-status', 'That URL is a Wan 2.2 Video Server — saved to slot 2 below!', 'ok');
        appendMessage('system', `Connected Wan 2.2 to Video Engine slot (${info.selected_model}). Your Script LLM slot stays separate.`);
        return;
      }
      state.llm.base_url = info.base_url;
      state.llm.adapter = info.adapter;
      state.llm.models = info.models || [];
      state.llm.model = info.selected_model || state.llm.models[0] || '';
      state.llm.api_key = apiKey;
      state.llm.connected = Boolean(state.llm.model);
      renderModelSelect();
      updateBadges();
      persist();
      setStatus('ai-detect-status', info.message || `Connected: ${state.llm.model}`, 'ok');
      appendMessage('system', `Script LLM connected: ${state.llm.model} (${state.llm.adapter}). Ready to write & edit!`);
    } catch (err) {
      setStatus('ai-detect-status', err.message || 'Auto-detect failed.', 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function handleConnectWan() {
    const rawUrl = ($('ai-wan-url')?.value || '').trim();
    const btn = $('ai-wan-connect-btn');
    if (!rawUrl) {
      setStatus('ai-wan-status', 'Paste your Kaggle Wan 2.2 Cloudflare URL first.', 'err');
      return;
    }
    btn.disabled = true;
    setStatus('ai-wan-status', 'Checking Wan 2.2 GPU server…', '');
    try {
      const info = await postJson('/api/models/auto-detect', { base_url: rawUrl });
      if (info.kind !== 'video') {
        setStatus('ai-wan-status', 'This does not look like a Wan 2.2 server (/health). Use slot 1 for LLMs.', 'err');
        return;
      }
      saveWanConnection(info);
      appendMessage('system', `Wan 2.2 connected (${info.gpus} GPUs). Use "Render Clips on Wan 2.2" on any recipe or AI plan!`);
    } catch (err) {
      setStatus('ai-wan-status', err.message || 'Could not reach Wan 2.2 server.', 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function handleSend() {
    const input = $('ai-chat-input');
    const btn = $('ai-chat-send');
    const text = (input ? input.value : '').trim();
    if (!text) return;

    const manualUrl = ($('ai-custom-url')?.value || '').trim();
    const manualKey = ($('ai-custom-key')?.value || '').trim();
    const manualModel = ($('ai-model-manual')?.value || '').trim();
    if (manualUrl) state.llm.base_url = manualUrl;
    if (manualKey) state.llm.api_key = manualKey;
    if (manualModel) {
      state.llm.model = manualModel;
      state.llm.connected = Boolean(state.llm.base_url && state.llm.model);
      updateBadges();
      persist();
    }

    if (!state.llm.connected || !state.llm.base_url || !state.llm.model) {
      if (state.wan.connected) {
        // Fallback: if only Wan 2.2 is connected, queue the prompt as a video clip clearly
        input.value = '';
        appendMessage('user', text);
        await queueWanPrompts([text]);
        return;
      }
      setStatus('ai-detect-status', 'Connect a Script LLM in slot 1 (or Wan 2.2 in slot 2) first.', 'err');
      return;
    }

    input.value = '';
    state.messages.push({ role: 'user', content: text });
    appendMessage('user', text);
    btn.disabled = true;
    try {
      const res = await postJson('/api/director/chat', {
        messages: state.messages.slice(-12),
        context: currentProjectContext(),
        base_url: state.llm.base_url,
        model: state.llm.model,
        adapter: state.llm.adapter,
        api_key: state.llm.api_key,
      });
      const reply = res.reply || 'Done.';
      state.messages.push({ role: 'assistant', content: reply });
      appendMessage('assistant', reply, { edits: res.edits, video_job: res.video_job });
    } catch (err) {
      const msg = err.message || 'Could not reach LLM.';
      if (msg.includes('401') || /authentication/i.test(msg)) {
        const drawer = $('ai-settings-drawer');
        const toggle = $('ai-settings-toggle');
        if (drawer) drawer.hidden = false;
        if (toggle) toggle.setAttribute('aria-expanded', 'true');
        $('ai-custom-key')?.focus();
        setStatus('ai-detect-status', 'Missing API key — paste your API key above and click Send again.', 'err');
      }
      appendMessage('assistant', 'Error: ' + msg);
    } finally {
      btn.disabled = false;
      input.focus();
    }
  }

  async function loadCreatorLibrary() {
    const sel = $('ai-recipe-select');
    const note = $('ai-recipe-note');
    const btn = $('ai-apply-recipe-btn');
    if (!sel || !btn) return;
    try {
      const res = await fetch('/api/creator/library', { credentials: 'same-origin' });
      const data = await res.json();
      creatorRecipes = Array.isArray(data.recipes) ? data.recipes : [];
      sel.innerHTML = '';
      if (!creatorRecipes.length) {
        sel.innerHTML = '<option value="">No recipes available</option>';
        return;
      }
      creatorRecipes.forEach((r) => {
        const opt = document.createElement('option');
        opt.value = r.id;
        opt.textContent = r.title;
        sel.appendChild(opt);
      });
      const updateNote = () => {
        const r = creatorRecipes.find((x) => x.id === sel.value);
        if (r && note) {
          note.textContent = `${r.look?.title || r.edits?.style} · ${r.sound?.title || ''} · ${r.caption?.title || ''}`;
        }
      };
      sel.addEventListener('change', updateNote);
      updateNote();
      btn.addEventListener('click', () => {
        const r = creatorRecipes.find((x) => x.id === sel.value);
        if (!r || !r.edits) return;
        applyEdits(r.edits);
        if ($('ai-category-select') && r.category) $('ai-category-select').value = r.category;
        appendMessage(
          'assistant',
          `Loaded "${r.title}" (${r.look?.title} + ${r.sound?.title} + ${r.caption?.title}).`,
          { edits: r.edits }
        );
      });
    } catch (_) {
      sel.innerHTML = '<option value="">Creator Library unavailable</option>';
    }
  }

  function init() {
    if (!$('ai-chat-card')) return;
    loadSaved();
    if ($('ai-custom-url') && state.llm.base_url) $('ai-custom-url').value = state.llm.base_url;
    if ($('ai-custom-key') && state.llm.api_key) $('ai-custom-key').value = state.llm.api_key;
    if ($('ai-wan-url') && state.wan.base_url) $('ai-wan-url').value = state.wan.base_url;
    renderModelSelect();
    updateBadges();

    $('ai-detect-btn')?.addEventListener('click', handleAutoDetectLlm);
    $('ai-wan-connect-btn')?.addEventListener('click', handleConnectWan);
    $('ai-system-check-btn')?.addEventListener('click', runSystemCheck);
    $('ai-settings-toggle')?.addEventListener('click', () => {
      const drawer = $('ai-settings-drawer');
      const toggle = $('ai-settings-toggle');
      if (!drawer || !toggle) return;
      const open = drawer.hidden;
      drawer.hidden = !open;
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    $('ai-model-select')?.addEventListener('change', (e) => {
      state.llm.model = e.target.value;
      state.llm.connected = Boolean(state.llm.base_url && state.llm.model);
      updateBadges();
      persist();
    });
    $('ai-chat-send')?.addEventListener('click', handleSend);
    $('ai-chat-clear')?.addEventListener('click', () => {
      state.messages = [];
      const log = $('ai-chat-log');
      if (log) log.innerHTML = '';
      appendMessage('system', 'Chat cleared. Ask AI to draft or edit your video.');
    });
    $('ai-chat-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend();
      }
    });
    document.querySelectorAll('.ai-chip[data-ai-prompt]').forEach((chip) => {
      chip.addEventListener('click', () => {
        const input = $('ai-chat-input');
        if (!input) return;
        input.value = chip.getAttribute('data-ai-prompt') || '';
        input.focus();
      });
    });

    loadCreatorLibrary();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
