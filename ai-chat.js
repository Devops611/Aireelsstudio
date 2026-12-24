/* AI Reels Studio — Interactive AI Chatbox & Auto-Detect Custom Link Connector */
(() => {
  'use strict';

  const STORAGE_KEY = 'studio_ai_chat_conn_v1';
  const $ = (id) => document.getElementById(id);

  let state = {
    base_url: '',
    adapter: 'openai',
    kind: 'llm',
    model: '',
    models: [],
    api_key: '',
    connected: false,
    messages: [],
  };

  function loadSaved() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      if (saved && typeof saved.base_url === 'string' && saved.base_url) {
        state.base_url = saved.base_url;
        state.adapter = saved.adapter || 'openai';
        state.kind = saved.kind || 'llm';
        state.model = saved.model || '';
        state.models = Array.isArray(saved.models) ? saved.models : (state.model ? [state.model] : []);
        state.connected = Boolean(state.base_url && state.model);
      }
    } catch (_) {
      // ignore invalid storage
    }
  }

  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({
        base_url: state.base_url,
        adapter: state.adapter,
        kind: state.kind,
        model: state.model,
        models: state.models.slice(0, 50),
      }));
    } catch (_) {
      // ignore storage errors
    }
  }

  function setStatus(text, cls) {
    const el = $('ai-detect-status');
    if (!el) return;
    el.textContent = text;
    el.className = 'ai-detect-status' + (cls ? ' ' + cls : '');
  }

  function updateBadge() {
    const badge = $('ai-conn-badge');
    if (badge) {
      if (state.connected && state.model) {
        badge.textContent = (state.kind === 'video' ? 'Wan: ' : 'LLM: ') + state.model;
        badge.className = 'ai-conn-badge ' + (state.kind === 'video' ? 'video' : 'connected');
        badge.title = `${state.adapter} · ${state.base_url}`;
      } else {
        badge.textContent = 'Not connected';
        badge.className = 'ai-conn-badge';
      }
    }
    const hint = $('ai-mode-hint');
    if (hint) {
      if (state.connected && state.kind === 'video') {
        hint.className = 'ai-mode-hint video';
        hint.textContent = 'VIDEO MODE (Wan 2.2): Type a visual camera prompt here. To write scripts/edit scenes, connect a Text LLM or click Apply Recipe.';
      } else if (state.connected) {
        hint.className = 'ai-mode-hint';
        hint.textContent = 'SCRIPT & EDIT MODE (LLM): Ask AI to write scripts, translate, or edit scenes, then click Apply edits to Studio.';
      } else {
        hint.className = 'ai-mode-hint';
        hint.textContent = 'Connect OpenRouter/Gemini/Groq to write scripts, OR connect Wan 2.2 URL to render video clips.';
      }
    }
  }

  function renderModelSelect() {
    const sel = $('ai-model-select');
    if (!sel) return;
    sel.innerHTML = '';
    if (!state.models.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Paste link & click Auto-Detect';
      sel.appendChild(opt);
      sel.disabled = true;
      return;
    }
    state.models.forEach((m) => {
      const opt = document.createElement('option');
      opt.value = m;
      opt.textContent = m;
      if (m === state.model) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.disabled = false;
  }

  function currentProjectContext() {
    const ctx = {};
    const titleEl = $('t');
    const scriptEl = $('s');
    const styleEl = $('style');
    const langEl = $('language');
    const durEl = $('target-seconds');
    const catEl = $('ai-category-select');
    if (titleEl && titleEl.value) ctx.title = titleEl.value;
    if (scriptEl && scriptEl.value) ctx.script = scriptEl.value.slice(0, 3000);
    if (styleEl && styleEl.value) ctx.style = styleEl.value;
    if (langEl && langEl.value) ctx.language = langEl.value;
    if (durEl && durEl.value) ctx.duration = Number(durEl.value) || 30;
    if (catEl && catEl.value) ctx.category = catEl.value;
    return ctx;
  }

  function applyEdits(edits) {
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
    if (typeof edits.voice_provider === 'string') setVal('voice-provider', edits.voice_provider);
    if (typeof edits.voice_gender === 'string') setVal('voice-gender', edits.voice_gender);
    if (typeof edits.captions === 'string') setVal('caption-mode', edits.captions);
    if (typeof edits.music === 'boolean' && $('music')) { $('music').checked = edits.music; fire($('music')); }
    if (typeof edits.sfx === 'boolean' && $('sfx')) { $('sfx').checked = edits.sfx; fire($('sfx')); }
    appendMessage('system', 'Applied pro edits to Studio project.');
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
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'ai-apply-btn';
      btn.textContent = 'Apply edits to Studio';
      btn.addEventListener('click', () => applyEdits(extra.edits));
      actions.appendChild(btn);
      if (Array.isArray(extra.edits.wan_prompts) && extra.edits.wan_prompts.length) {
        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'ai-apply-btn';
        copyBtn.textContent = `Copy ${extra.edits.wan_prompts.length} Wan Prompts`;
        copyBtn.addEventListener('click', async () => {
          const text = extra.edits.wan_prompts.join('\n');
          try { await navigator.clipboard.writeText(text); copyBtn.textContent = 'Copied!'; }
          catch (_) { appendMessage('system', text); }
        });
        actions.appendChild(copyBtn);
      }
      box.appendChild(actions);
    }
    if (extra && extra.video_job && extra.video_job.server_url) {
      const liveBox = document.createElement('div');
      liveBox.className = 'ai-job-live';
      const label = document.createElement('div');
      label.textContent = `⏳ Queued: ${extra.video_job.filename} — checking Kaggle GPU…`;
      liveBox.appendChild(label);
      const actions = document.createElement('div');
      actions.className = 'ai-edit-actions';
      const link = document.createElement('a');
      link.href = extra.video_job.server_url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.className = 'ai-apply-btn';
      link.style.textDecoration = 'none';
      link.textContent = 'Open Wan 2.2 Queue & Download ↗';
      actions.appendChild(link);
      liveBox.appendChild(actions);
      box.appendChild(liveBox);
      pollWanJob(extra.video_job.server_url, extra.video_job.filename, label, liveBox);
    }
    log.appendChild(box);
    log.scrollTop = log.scrollHeight;
  }

  function pollWanJob(serverUrl, filename, labelEl, containerEl) {
    let attempts = 0;
    const tick = async () => {
      attempts += 1;
      if (attempts > 180) return;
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
          labelEl.textContent = `✅ Ready: ${filename}`;
          const vid = document.createElement('video');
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
          return;
        }
        if (job.status === 'error') {
          labelEl.style.color = '#fca5a5';
          labelEl.textContent = `❌ Failed (${filename}): ${job.error || 'Unknown error'}`;
          return;
        }
        labelEl.textContent = job.status === 'running'
          ? `🎬 Rendering ${filename} on Kaggle GPU…`
          : `⏳ Queued ${filename} — waiting on GPU…`;
        setTimeout(tick, 5000);
      } catch (_) {
        setTimeout(tick, 6000);
      }
    };
    setTimeout(tick, 2500);
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      credentials: 'same-origin',
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  async function handleAutoDetect() {
    const urlInput = $('ai-custom-url');
    const keyInput = $('ai-custom-key');
    const btn = $('ai-detect-btn');
    const rawUrl = (urlInput ? urlInput.value : '').trim();
    const apiKey = (keyInput ? keyInput.value : '').trim();
    if (!rawUrl) {
      setStatus('Paste a model or Cloudflare tunnel URL first.', 'err');
      return;
    }
    btn.disabled = true;
    setStatus('Detecting model automatically…', '');
    try {
      const info = await postJson('/api/models/auto-detect', {
        base_url: rawUrl,
        api_key: apiKey,
      });
      state.base_url = info.base_url;
      state.adapter = info.adapter;
      state.kind = info.kind;
      state.models = info.models || [];
      state.model = info.selected_model || state.models[0] || '';
      state.api_key = apiKey;
      state.connected = Boolean(state.model);
      renderModelSelect();
      updateBadge();
      persist();
      setStatus(info.message || `Connected: ${state.model}`, 'ok');
      appendMessage('system', `Connected to ${state.model} (${state.adapter}). Ready to chat & edit!`);
    } catch (err) {
      setStatus(err.message || 'Auto-detect failed.', 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function handleSend() {
    const input = $('ai-chat-input');
    const btn = $('ai-chat-send');
    const text = (input ? input.value : '').trim();
    if (!text) return;
    // Allow direct manual URL + Model ID even if /models discovery was skipped/blocked
    const manualUrl = ($('ai-custom-url')?.value || '').trim();
    const manualKey = ($('ai-custom-key')?.value || '').trim();
    const manualModel = ($('ai-model-manual')?.value || '').trim();
    if (manualUrl) state.base_url = manualUrl;
    if (manualKey) state.api_key = manualKey;
    if (manualModel) {
      state.model = manualModel;
      state.connected = Boolean(state.base_url && state.model);
      updateBadge();
      persist();
    }
    if (!state.connected || !state.base_url || !state.model) {
      setStatus('Paste a model URL and click Auto-Detect (or type a Model ID manually).', 'err');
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
        base_url: state.base_url,
        model: state.model,
        adapter: state.adapter,
        api_key: state.api_key,
      });
      const reply = res.reply || 'Done.';
      state.messages.push({ role: 'assistant', content: reply });
      appendMessage('assistant', reply, { edits: res.edits, video_job: res.video_job });
    } catch (err) {
      appendMessage('assistant', 'Error: ' + (err.message || 'Could not reach model.'));
    } finally {
      btn.disabled = false;
      input.focus();
    }
  }

  function init() {
    if (!$('ai-chat-card')) return;
    loadSaved();
    if ($('ai-custom-url') && state.base_url) {
      $('ai-custom-url').value = state.base_url;
    }
    renderModelSelect();
    updateBadge();

    $('ai-detect-btn')?.addEventListener('click', handleAutoDetect);
    $('ai-model-select')?.addEventListener('change', (e) => {
      state.model = e.target.value;
      state.connected = Boolean(state.base_url && state.model);
      updateBadge();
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

  let creatorRecipes = [];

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
        if ($('ai-category-select') && r.category) {
          $('ai-category-select').value = r.category;
        }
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

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
