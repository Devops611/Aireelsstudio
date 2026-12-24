/* Workspace model settings. Credentials are write only; inference is explicit. */
(() => {
  'use strict';
  const M = window.StudioModels, $ = id => document.getElementById(id);
  const node = (tag,text,cls) => { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; if (cls) value.className = cls; return value; };
  const state = {context:null,catalog:null,items:[],route:null,editing:null,editSequence:0,stale:false,busy:false,loading:true,blocked:false,tokenConnection:null,tokenRevision:null,deleteTarget:null};
  const canManage = () => !!state.context?.permissions?.includes('connections.write');
  const date = value => typeof value === 'number' && Number.isFinite(value) ? new Date(value * 1000).toLocaleString() : 'not recorded';
  function message(text,error=false) { $('status').textContent = String(text || '').slice(0,1400); $('status').className = 'status ' + (error ? 'error' : 'success'); $('status').setAttribute('role',error ? 'alert' : 'status'); }
  function clearToken() { $('worker-token').value = ''; $('worker-token').type = 'password'; $('show-token').textContent = 'Show token'; $('token-panel').hidden = true; $('token-description').textContent = ''; state.tokenConnection = null; state.tokenRevision = null; }
  function clearSecrets() { $('api-key').value = ''; $('clear-api-key').checked = false; clearToken(); }
  async function api(path,body,options={}) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(),options.timeout || 30000);
    try {
      const response = await fetch(path,{method:body === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',headers:body === undefined ? {} : {'Content-Type':'application/json'},body:body === undefined ? undefined : JSON.stringify(body),signal:controller.signal});
      let value; try { value = await response.json(); } catch (_) { throw new Error('The server returned an unreadable response. Refresh status before retrying.'); }
      if (!response.ok) {
        if (response.status === 401) { clearSecrets(); location.assign('/login.html'); }
        if (['workspace_changed','workspace_header_required'].includes(value.code)) { state.blocked = true; clearSecrets(); $('reload-notice').hidden = false; }
        throw new Error(value.error || 'The model request could not be completed.');
      }
      return value;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error(options.inference ? 'The Director test timed out. Provider inference may already have run. Refresh status before deciding whether to test again; no retry was sent.' : 'The request timed out and its outcome is uncertain. Refresh status before retrying. If a worker token was issued but not received, explicitly rotate it.');
      throw error;
    } finally { clearTimeout(timer); }
  }
  function update() {
    const unavailable = state.busy || state.loading || state.blocked || !canManage();
    $('connection-fields').disabled = unavailable;
    for (const id of ['new-connection','preset','apply-preset','route-connection','save-route','issue-token','revoke-token','bridge-hours','confirm-delete']) $(id).disabled = unavailable;
    $('save-connection').disabled = unavailable || state.stale;
    $('reload-editor').disabled = unavailable; $('reload-editor').hidden = !state.editing;
    $('refresh').disabled = state.busy || state.loading || state.blocked;
    $('cancel-delete').disabled = state.busy;
    $('revoke-token').disabled = unavailable || !state.editing?.bridge?.token_set;
    $('issue-token').disabled = unavailable || !state.editing?.enabled || state.stale;
    for (const button of $('connections').querySelectorAll('button')) button.disabled = unavailable || button.dataset.unavailable === 'true';
    if (!canManage() && state.context) $('role-note').textContent = state.context.permissions.includes('content.write') ? 'You can use the selected model. Owner or Admin manages settings.' : 'You can view safe configuration and status.';
    else if (state.context) $('role-note').textContent = 'You can manage connections, routing and worker credentials.';
    $('edit-state').textContent = state.stale ? 'Saved settings changed. Reload the complete current settings before saving again.' : state.editing ? 'Editing saved revision ' + state.editing.revision + '. Blank API key keeps the existing credential.' : 'New connection. Save first, then explicitly discover or test it.';
  }
  function formVisibility() {
    const bridge = $('transport').value === 'bridge', adapter = $('adapter').value;
    for (const option of $('adapter').options) option.disabled = bridge && !['openai','ollama'].includes(option.value);
    $('url-field').hidden = bridge; $('key-field').hidden = bridge; $('bridge-config-note').hidden = !bridge;
    $('base-url').required = !bridge;
    $('token-parameter-field').hidden = adapter !== 'openai'; $('api-version-field').hidden = adapter !== 'anthropic'; $('provider-workspace-field').hidden = adapter !== 'anthropic';
    $('adapter-help').textContent = bridge ? 'Outbound bridge supports a fixed OpenAI-compatible or Ollama runtime beside the worker.' : state.catalog?.adapters?.find(item => item.id === adapter)?.credential_hint || '';
    $('clear-key-label').hidden = !state.editing?.key_set || bridge;
    $('key-state').textContent = state.editing?.key_set ? 'A credential is saved. Its value cannot be read back.' : 'No API key is saved.';
  }
  function bridgePanel() {
    const item = state.editing && state.items.find(value => value.id === state.editing.id);
    $('bridge-panel').hidden = !item || item.transport !== 'bridge';
    if (!item || item.transport !== 'bridge') return;
    const worker = item.bridge;
    $('worker-status').textContent = item.name + '\n' + (worker.online ? 'Online · recent worker heartbeat' : 'No current worker heartbeat') + '\nLast seen: ' + date(worker.last_seen) + '\nWorker: ' + (worker.worker_id || 'not reported') + '\nReported device: ' + (worker.device || 'not reported') + '\nCredential: ' + (worker.token_set ? 'issued · expires ' + date(worker.token_expires) : 'not issued / revoked');
    $('issue-token').textContent = worker.token_set ? 'Rotate worker token' : 'Issue worker token';
  }
  function loadEditor(value,keepToken=false) {
    if (keepToken && value?.id === state.tokenConnection) { $('api-key').value = ''; $('clear-api-key').checked = false; } else clearSecrets();
    state.editing = value ? M.connection(value) : null; state.stale = false; state.editSequence++;
    $('editor-heading').textContent = value ? 'Edit ' + value.name : 'New connection';
    $('connection-name').value = value?.name || ''; $('transport').value = value?.transport || 'direct'; $('adapter').value = value?.adapter || 'openai';
    $('base-url').value = value?.base_url || ''; $('model-id').value = value?.model || '';
    $('max-output-tokens').value = value?.max_output_tokens ?? 4096; $('timeout-seconds').value = value?.timeout_seconds ?? 90;
    $('token-parameter').value = value?.token_parameter || 'max_tokens'; $('api-version').value = value?.api_version || '2026-10-21';
    $('provider-workspace').value = value?.provider_workspace || ''; $('json-mode').checked = value?.json_mode === true; $('enabled').checked = value ? value.enabled : true;
    renderModels(value); formVisibility(); bridgePanel(); update();
  }
  function renderModels(item) {
    $('discovered-models').replaceChildren();
    for (const model of item?.discovery?.models || []) { const option = node('option'); option.value = model.id; $('discovered-models').append(option); }
    $('model-help').textContent = item?.discovery?.models?.length ? item.discovery.models.length + ' discovered model IDs are available as suggestions. A Director test validates the saved model and configuration.' : 'Enter a model ID manually, or save and choose Discover models. A model list does not prove that the model can create a valid storyboard.';
  }
  function renderRoute() {
    $('route-summary').textContent = M.describe(state.route);
    $('server-default-status').textContent = state.route?.server_default_available ? 'Operator-managed server AI is configured and remains an explicit separate choice in Director.' : 'Operator-managed server AI is not configured. Offline templates remain available.';
    $('route-connection').replaceChildren(); const blank = node('option','No workspace model · clear route'); blank.value = ''; $('route-connection').append(blank);
    for (const item of state.items) { const option = node('option',item.name + ' · ' + item.model + (item.enabled ? '' : ' · disabled')); option.value = item.id; option.disabled = !item.enabled; $('route-connection').append(option); }
    const selected = state.route?.route?.connection_id || '';
    if (selected && !state.items.some(item => item.id === selected)) { const missing = node('option','Selected connection unavailable'); missing.value = selected; missing.disabled = true; $('route-connection').append(missing); }
    $('route-connection').value = selected;
  }
  function evidenceText(kind,item) {
    const value = item[kind], current = value.revision === item.revision;
    if (value.status === 'never' || !current) return kind === 'test' ? 'Director test: not tested for these settings' : 'Discovery: not run for these settings';
    return (kind === 'test' ? 'Director test' : 'Model discovery') + ': ' + value.status + ' · ' + date(value.checked_at) + (value.message ? ' · ' + value.message : '');
  }
  function renderConnections() {
    $('connections').replaceChildren(); $('connection-count').textContent = state.items.length + ' / ' + (state.catalog?.limits?.max_connections || 16) + ' saved';
    for (const item of state.items) {
      const card = node('article',undefined,'connection-card'), top = node('div',undefined,'row spread');
      top.append(node('span',item.enabled ? 'Enabled' : 'Disabled','badge ' + (item.enabled ? 'configured' : 'stale')),node('small','Saved revision ' + item.revision));
      card.append(top,node('h3',item.name),node('p',item.model + ' · ' + item.adapter + ' · ' + (item.transport === 'bridge' ? 'outbound bridge' : 'direct provider API')));
      if (item.transport === 'direct') card.append(node('p',item.base_url),node('p',item.key_set ? 'API key saved · write only' : 'No API key saved','muted'));
      else card.append(node('p',(item.bridge.online ? 'Online · recent heartbeat' : 'No current worker heartbeat') + ' · reported device: ' + (item.bridge.device || 'not reported'),'muted'));
      card.append(node('p',evidenceText('discovery',item),'muted'),node('p',evidenceText('test',item),'muted'));
      const actions = node('div',undefined,'row actions');
      for (const [label,action] of [['Edit settings',() => loadEditor(item)],...(item.transport === 'direct' ? [['Discover models',() => actionRequest(item,'discover')]] : []),['Test Director',() => actionRequest(item,'test')],...(item.enabled ? [['Disable',() => actionRequest(item,'disable')]] : []),['Delete',() => { state.deleteTarget = item; $('delete-description').textContent = 'Delete “' + item.name + '” and revoke its saved credentials. A route using it will no longer generate.'; $('delete-panel').hidden = false; update(); }]]) {
        const button = node('button',label); button.type = 'button';
        const needsActive = ['Discover models','Test Director'].includes(label), workerMissing = label === 'Test Director' && item.transport === 'bridge' && (!item.bridge?.online || !item.bridge?.token_set);
        button.dataset.unavailable = String(needsActive && !item.enabled || workerMissing);
        if (workerMissing) button.title = 'Start the worker and refresh status before testing Director.';
        button.onclick = () => { if (!state.busy && !state.blocked && canManage() && button.dataset.unavailable !== 'true') action(); }; actions.append(button);
      }
      if (item.transport === 'bridge') { const worker = node('button','Manage worker'); worker.type = 'button'; worker.onclick = () => { if (!state.busy && canManage()) loadEditor(item); }; actions.append(worker); }
      card.append(actions); $('connections').append(card);
    }
    if (!state.items.length) $('connections').append(node('p','No saved text-model connections in this workspace. An Owner or Admin can create one above.','empty'));
  }
  async function refreshData(first=false) {
    state.loading = true; update();
    try {
      const values = await Promise.all([first || !state.catalog ? api('/api/models/capabilities') : Promise.resolve(state.catalog),api('/api/models/connections'),api('/api/models/route')]);
      if (!Array.isArray(values[1].connections)) throw new Error('The server returned an unreadable connection list.');
      state.catalog = values[0]; state.items = values[1].connections.map(M.connection); state.route = M.route(values[2]);
      if (state.tokenConnection) { const tokenOwner = state.items.find(item => item.id === state.tokenConnection); if (!tokenOwner?.bridge?.token_set || tokenOwner.revision !== state.tokenRevision) clearToken(); }
      if (first) {
        $('preset').replaceChildren(); const empty = node('option','Choose a preset…'); empty.value = ''; $('preset').append(empty);
        for (const preset of state.catalog.presets || []) { const option = node('option',preset.name); option.value = preset.id; $('preset').append(option); }
      }
      if (state.editing) { const current = state.items.find(item => item.id === state.editing.id); state.stale = !current || current.revision !== state.editing.revision; if (current && !state.stale) { state.editing = current; renderModels(current); } }
      renderRoute(); renderConnections(); formVisibility(); bridgePanel();
    } finally { state.loading = false; update(); }
  }
  async function write(operation) {
    if (state.busy || state.loading || state.blocked || !canManage()) return;
    state.busy = true; update();
    try { await operation(); } catch (error) { message(error.message,true); }
    finally { state.busy = false; update(); }
  }
  function bounded(id,min,max) { const raw = $(id).value, value = Number(raw); if (raw === '' || !Number.isInteger(value) || value < min || value > max) throw new Error('Use a whole number from ' + min + ' to ' + max + ' for ' + ({'max-output-tokens':'output tokens','timeout-seconds':'the inference deadline','bridge-hours':'the worker token lifetime'}[id] || id) + '.'); return value; }
  function saveBody() {
    if (state.stale) throw new Error('Reload the current saved settings before saving this connection.');
    const name = $('connection-name').value.trim(), model = $('model-id').value.trim(), transport = $('transport').value, adapter = $('adapter').value;
    if (!name || name.length > 100 || !model || model.length > 240) throw new Error('Enter a connection name of 1–100 characters and a model ID of 1–240 characters.');
    if (!M.ADAPTERS.includes(adapter) || !['direct','bridge'].includes(transport) || transport === 'bridge' && !['openai','ollama'].includes(adapter)) throw new Error('Choose a supported protocol for this connection type.');
    const body = {name,transport,adapter,model,base_url:transport === 'bridge' ? '' : $('base-url').value.trim(),max_output_tokens:bounded('max-output-tokens',128,8192),timeout_seconds:bounded('timeout-seconds',10,120),json_mode:$('json-mode').checked,token_parameter:$('token-parameter').value,api_version:$('api-version').value,provider_workspace:$('provider-workspace').value.trim(),enabled:$('enabled').checked};
    if (transport === 'direct') {
      let url; try { url = new URL(body.base_url); } catch (_) { throw new Error('Enter the provider’s API base URL.'); }
      if (!['https:','http:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('Use an HTTP or HTTPS base URL without credentials, query parameters, or a fragment.');
      if ($('api-key').value && $('clear-api-key').checked) throw new Error('Choose either a replacement API key or removal of the saved key.');
      if ($('api-key').value) body.api_key = $('api-key').value;
      if ($('clear-api-key').checked) body.clear_api_key = true;
    }
    if (state.editing) { body.id = state.editing.id; body.expected_revision = state.editing.revision; }
    return body;
  }
  $('connection-form').onsubmit = event => { event.preventDefault(); write(async () => {
    const body = saveBody(), sequence = state.editSequence; $('api-key').value = ''; $('clear-api-key').checked = false;
    const saved = M.connection((await api('/api/models/connections',body)).connection);
    if (sequence === state.editSequence) { state.editing = saved; state.stale = true; }
    await refreshData();
    if (sequence === state.editSequence) { const latest = state.items.find(item => item.id === saved.id); if (latest) loadEditor(latest); else { loadEditor(null); throw new Error('The saved connection is no longer available. The current list has been refreshed.'); } }
    message('Saved connection. Discovery and Director testing are separate explicit actions.' + (saved.transport === 'bridge' ? ' Issue a fresh worker token after this configuration change.' : '') + ' A route already using this connection now sees its new settings. Select the route above if it has not been assigned.');
  }); };
  async function actionRequest(item,action,extra={}) {
    return write(async () => {
      const sequence = state.editSequence;
      message(action === 'test' ? 'Running one short Director request with “' + item.name + '”… This can consume provider usage.' : 'Updating “' + item.name + '”…');
      if (action === 'bridge_token' || action === 'revoke_bridge' || action === 'delete') clearToken();
      const result = await api('/api/models/action',{id:item.id,expected_revision:item.revision,action,...extra},{timeout:item.timeout_seconds * 1000 + 15000,inference:action === 'test'});
      const current = result.connection ? M.connection(result.connection) : null;
      if (action === 'bridge_token') {
        if (typeof result.worker_token !== 'string' || !result.worker_token || typeof result.expires_at !== 'number' || current?.id !== item.id) throw new Error('The worker credential was not received. Refresh status, then explicitly rotate it.');
        if (!state.blocked && sequence === state.editSequence) { state.tokenConnection = item.id; state.tokenRevision = current.revision; $('worker-token').value = result.worker_token; $('token-description').textContent = item.name + ' · expires ' + date(result.expires_at) + '. Shown only once; reusable until expiry or revocation.'; $('token-panel').hidden = false; }
      }
      if (action === 'delete') { $('delete-panel').hidden = true; state.deleteTarget = null; if (state.editing?.id === item.id) loadEditor(null); }
      await refreshData();
      if (state.editing?.id === item.id && sequence === state.editSequence && current) {
        const latest = state.items.find(value => value.id === item.id);
        if (latest && latest.revision === current.revision) {
          if (latest.revision !== state.editing.revision) loadEditor(latest,action === 'bridge_token');
          else { state.editing = latest; state.stale = false; renderModels(latest); bridgePanel(); formVisibility(); }
        }
      }
      if (action === 'test' || action === 'discover') { const evidence = current?.[action === 'test' ? 'test' : 'discovery']; message(evidence ? evidenceText(action === 'test' ? 'test' : 'discovery',current) : 'Action completed. Review the saved evidence below.',evidence?.status === 'failed'); }
      else message(action === 'bridge_token' ? 'Worker token issued. Copy it now; its value cannot be recovered from a later status request.' : action === 'revoke_bridge' ? 'Worker credential revoked. The previous token can no longer claim work.' : action === 'disable' ? 'Connection disabled. Review the workspace route before generating again.' : 'Connection deleted.');
    });
  }
  $('save-route').onclick = () => write(async () => {
    if (!state.route) throw new Error('Refresh model status before selecting a route.');
    const id = $('route-connection').value, item = state.items.find(value => value.id === id);
    if (id && (!item || !item.enabled)) throw new Error('Choose an enabled saved connection.');
    await api('/api/models/route',{connection_id:id || null,connection_revision:item?.revision ?? null,expected_revision:state.route.route.revision});
    await refreshData(); message(id ? 'Workspace Director route saved. Select Workspace text model in Director or batch planning.' : 'Workspace Director route cleared. Offline templates and any explicitly configured server AI remain separate choices.');
  });
  $('new-connection').onclick = () => { if (!state.busy && canManage()) loadEditor(null); };
  $('apply-preset').onclick = () => {
    if (state.busy || !canManage()) return; const preset = state.catalog?.presets?.find(item => item.id === $('preset').value); if (!preset) return message('Choose a preset first.',true);
    loadEditor(null); $('connection-name').value = preset.name; $('adapter').value = preset.adapter; $('base-url').value = preset.base_url || ''; $('token-parameter').value = preset.token_parameter || 'max_tokens'; $('api-version').value = preset.api_version || '2026-10-21';
    $('transport').value = ['ollama','vllm','llamacpp'].includes(preset.id) ? 'bridge' : 'direct'; state.editSequence++; formVisibility(); update(); message('Started a new connection from “' + preset.name + '”. Enter the exact model ID and credentials, if required.');
  };
  $('reload-editor').onclick = () => { if (state.busy || !state.editing) return; const item = state.items.find(value => value.id === state.editing.id); if (item) { loadEditor(item); message('Loaded the complete current saved settings.'); } else { loadEditor(null); message('The previous connection is no longer available.',true); } };
  $('connection-form').addEventListener('input',() => { state.editSequence++; update(); });
  $('connection-form').addEventListener('change',() => { state.editSequence++; formVisibility(); update(); });
  $('transport').onchange = () => { if ($('transport').value === 'bridge') { $('api-key').value = ''; $('clear-api-key').checked = false; if (!['openai','ollama'].includes($('adapter').value)) $('adapter').value = 'openai'; } formVisibility(); };
  $('refresh').onclick = () => { if (!state.busy && !state.blocked) refreshData(!state.catalog).then(() => message('Refreshed saved settings and worker heartbeats. No inference request was made.')).catch(error => message(error.message,true)); };
  $('issue-token').onclick = () => { if (!state.editing || state.stale) return; let hours; try { hours = bounded('bridge-hours',1,168); } catch (error) { return message(error.message,true); } actionRequest(state.editing,'bridge_token',{expires_hours:hours}); };
  $('revoke-token').onclick = () => { if (state.editing) actionRequest(state.editing,'revoke_bridge'); };
  $('confirm-delete').onclick = () => { if (state.deleteTarget) actionRequest(state.deleteTarget,'delete'); };
  $('cancel-delete').onclick = () => { if (!state.busy) { state.deleteTarget = null; $('delete-panel').hidden = true; } };
  $('show-token').onclick = () => { $('worker-token').type = $('worker-token').type === 'password' ? 'text' : 'password'; $('show-token').textContent = $('worker-token').type === 'password' ? 'Show token' : 'Hide token'; };
  $('copy-token').onclick = async () => { if (!$('worker-token').value || state.blocked) return; try { await navigator.clipboard.writeText($('worker-token').value); $('token-notice').textContent = 'Copied. Put this reusable token in your worker environment, then clear the displayed copy.'; } catch (_) { $('worker-token').focus(); $('worker-token').select(); $('token-notice').textContent = 'Clipboard access is unavailable. Copy the selected token manually, then clear this displayed copy.'; } };
  $('dismiss-token').onclick = clearToken;
  window.addEventListener('pagehide',() => { state.blocked = true; state.editSequence++; clearSecrets(); $('reload-notice').hidden = false; update(); });
  async function initialize() {
    try {
      if (!M) throw new Error('Model controls did not load. Reload this page.');
      state.context = await window.studioWorkspace.ready;
      $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('studio-address').value = location.origin; await refreshData(true); loadEditor(null);
    } catch (error) { message(error.message,true); }
    finally { state.loading = false; update(); }
  }
  function wireAutoDetect() {
    const btn = $('auto-detect-url');
    const urlInput = $('base-url');
    const keyInput = $('api-key');
    const modelInput = $('model-id');
    const adapterSelect = $('adapter');
    const list = $('discovered-models');
    const out = $('auto-detect-result');
    if (!btn || !urlInput) return;
    btn.addEventListener('click', async () => {
      const rawUrl = urlInput.value.trim();
      if (!rawUrl) {
        if (out) out.textContent = 'Paste a provider or tunnel URL first.';
        return;
      }
      btn.disabled = true;
      if (out) out.textContent = 'Probing URL & identifying models…';
      try {
        const res = await fetch('/api/models/auto-detect', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({
            base_url: rawUrl,
            api_key: keyInput ? keyInput.value.trim() : '',
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `Detection failed (${res.status})`);
        if (data.base_url) urlInput.value = data.base_url;
        if (data.adapter && data.adapter !== 'wan' && adapterSelect) {
          adapterSelect.value = data.adapter;
          adapterSelect.dispatchEvent(new Event('change', { bubbles: true }));
        }
        if (list && Array.isArray(data.models)) {
          list.innerHTML = '';
          data.models.forEach(id => {
            const opt = document.createElement('option');
            opt.value = id;
            list.appendChild(opt);
          });
        }
        if (data.selected_model && modelInput) {
          modelInput.value = data.selected_model;
          modelInput.dispatchEvent(new Event('input', { bubbles: true }));
        }
        if (out) out.textContent = data.message || `Detected: ${data.selected_model || ''}`;
        if (data.adapter === 'wan' && out) {
          out.textContent += ' (Use this link directly in the Studio AI Chatbox to generate videos!)';
        }
      } catch (err) {
        if (out) out.textContent = err.message || 'Auto-detect failed.';
      } finally {
        btn.disabled = false;
      }
    });
  }

  wireAutoDetect();
  initialize();
})();
