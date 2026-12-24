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
    if (!badge) return;
    if (state.connected && state.model) {
      badge.textContent = (state.kind === 'video' ? 'Wan: ' : '') + state.model;
      badge.className = 'ai-conn-badge ' + (state.kind === 'video' ? 'video' : 'connected');
      badge.title = `${state.adapter} · ${state.base_url}`;
    } else {
      badge.textContent = 'Not connected';
      badge.className = 'ai-conn-badge';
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
    if (titleEl && titleEl.value) ctx.title = titleEl.value;
    if (scriptEl && scriptEl.value) ctx.script = scriptEl.value.slice(0, 3000);
    if (styleEl && styleEl.value) ctx.style = styleEl.value;
    if (langEl && langEl.value) ctx.language = langEl.value;
    if (durEl && durEl.value) ctx.duration = Number(durEl.value) || 30;
    return ctx;
  }

  function applyEdits(edits) {
    if (!edits || typeof edits !== 'object') return;
    const fire = (el) => {
      if (!el) return;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    if (typeof edits.title === 'string' && $('t')) {
      $('t').value = edits.title;
      fire($('t'));
    }
    if (typeof edits.script === 'string' && $('s')) {
      $('s').value = edits.script;
      fire($('s'));
    }
    if (typeof edits.style === 'string' && $('style')) {
      $('style').value = edits.style;
      fire($('style'));
    }
    if (typeof edits.language === 'string' && $('language')) {
      $('language').value = edits.language;
      fire($('language'));
    }
    if (Number.isInteger(edits.duration) && $('target-seconds')) {
      $('target-seconds').value = String(edits.duration);
      fire($('target-seconds'));
    }
    appendMessage('system', 'Applied edits to Studio project.');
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
      box.appendChild(actions);
    }
    if (extra && extra.video_job && extra.video_job.server_url) {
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
      box.appendChild(actions);
    }
    log.appendChild(box);
    log.scrollTop = log.scrollHeight;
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
    if (!state.connected || !state.base_url || !state.model) {
      setStatus('Paste a model URL and click Auto-Detect first.', 'err');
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
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
