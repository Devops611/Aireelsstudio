/* Safe model-route metadata and request snapshots. No secrets or network effects. */
(() => {
  'use strict';
  const ADAPTERS = Object.freeze(['openai','anthropic','gemini','ollama']);
  const integer = (value,min,max,message) => {
    if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max) throw new Error(message);
    return value;
  };
  const text = value => typeof value === 'string' ? value : '';
  const stamp = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
  function evidence(value,discovery=false) {
    const result = {status:['never','passed','failed'].includes(value?.status) ? value.status : 'never',checked_at:stamp(value?.checked_at),revision:stamp(value?.revision),code:text(value?.code),message:text(value?.message).slice(0,1000)};
    if (discovery) result.models = Array.isArray(value?.models) ? value.models.filter(item => typeof item?.id === 'string' && item.id.trim()).map(item => ({id:item.id})).slice(0,500) : [];
    return result;
  }
  function connection(value) {
    if (!value || typeof value.id !== 'string' || !value.id || !['direct','bridge'].includes(value.transport) || !ADAPTERS.includes(value.adapter) || typeof value.model !== 'string' || !value.model.trim()) throw new Error('The server returned an incomplete model connection. Refresh the page.');
    const result = {
      id:value.id,name:text(value.name) || value.model,transport:value.transport,adapter:value.adapter,
      base_url:value.transport === 'bridge' ? '' : text(value.base_url),model:value.model,
      revision:integer(value.revision,1,Number.MAX_SAFE_INTEGER,'The model connection revision is invalid.'),
      enabled:value.enabled === true,key_set:value.key_set === true,
      max_output_tokens:integer(value.max_output_tokens ?? 4096,128,8192,'The model output limit is invalid.'),
      timeout_seconds:integer(value.timeout_seconds ?? 90,10,120,'The model deadline is invalid.'),
      json_mode:value.json_mode === true,token_parameter:value.token_parameter === 'max_completion_tokens' ? 'max_completion_tokens' : 'max_tokens',
      api_version:text(value.api_version) || '2026-10-21',provider_workspace:text(value.provider_workspace),
      test:evidence(value.test),discovery:evidence(value.discovery,true),bridge:null
    };
    if (value.transport === 'bridge') result.bridge = {online:value.bridge?.online === true,last_seen:stamp(value.bridge?.last_seen),worker_id:text(value.bridge?.worker_id),device:text(value.bridge?.device),token_set:value.bridge?.token_set === true,token_expires:stamp(value.bridge?.token_expires)};
    return result;
  }
  function route(value) {
    if (!value || !value.route || typeof value.server_default_available !== 'boolean') throw new Error('Model route status is unavailable. Refresh model settings.');
    const record = value.route;
    const result = {revision:integer(record.revision,0,Number.MAX_SAFE_INTEGER,'The workspace model route revision is invalid.'),connection_id:record.connection_id ?? null,connection_revision:record.connection_revision ?? null,connection:record.connection ? connection(record.connection) : null};
    if (result.connection_id !== null && (typeof result.connection_id !== 'string' || !result.connection_id || !Number.isInteger(result.connection_revision) || result.connection_revision < 1)) throw new Error('The workspace model route is incomplete. Ask an Owner or Admin to save it again.');
    return {route:result,server_default_available:value.server_default_available};
  }
  function connectionIssue(value) {
    const current = value?.route?.connection;
    if (!value) return 'Model settings have not loaded. Refresh model settings, or choose Offline template.';
    if (!value.route.connection_id) return 'No workspace text model is selected. An Owner or Admin can choose one in Model Connections.';
    if (!current || current.id !== value.route.connection_id) return 'The selected connection is unavailable. An Owner or Admin can update the workspace route.';
    if (!current.enabled) return 'The selected model connection is disabled.';
    if (current.revision !== value.route.connection_revision) return 'The connection changed after the route was selected. An Owner or Admin must review and save the route again.';
    if (current.transport === 'bridge' && !current.bridge?.token_set) return 'The GPU bridge needs a worker token. Ask an Owner or Admin to issue one.';
    if (current.transport === 'bridge' && !current.bridge?.online) return 'The bridge has no current worker heartbeat. Start the worker and refresh model settings.';
    return '';
  }
  function selection(value,provider) {
    if (provider === 'template') return {provider,payload:{provider},timeout_seconds:30,label:'Offline template'};
    if (provider === 'ai') {
      if (!value?.server_default_available) throw new Error('The operator-managed server AI is not configured. Choose a workspace model or Offline template.');
      return {provider,payload:{provider},timeout_seconds:90,label:'Server default AI · operator managed'};
    }
    if (provider !== 'connection') throw new Error('Choose Offline template, Workspace text model, or an available Server default AI.');
    const issue = connectionIssue(value); if (issue) throw new Error(issue);
    const current = value.route.connection;
    return {provider,payload:{provider,model_route_revision:value.route.revision,model_connection_revision:current.revision},
      timeout_seconds:current.timeout_seconds,label:current.name + ' · ' + current.model,
      connection_id:current.id,connection_revision:current.revision,route_revision:value.route.revision,
      adapter:current.adapter,model:current.model,transport:current.transport};
  }
  function timeoutMs(snapshot,count=1) {
    integer(count,1,8,'A planning request must contain 1–8 videos.');
    integer(snapshot.timeout_seconds,10,120,'The model deadline is invalid.');
    return snapshot.timeout_seconds * count * 1000 + 15000;
  }
  function matchesSource(value,snapshot) {
    if (snapshot.provider !== 'connection') return true;
    const source = value?.model_source;
    return !!source && ['connection_id','connection_revision','route_revision','adapter','model','transport'].every(key => source[key] === snapshot[key]);
  }
  function sourceLabel(value) {
    if (value?.source === 'template') return 'Offline template';
    const source = value?.model_source;
    if (source && typeof source.model === 'string' && ADAPTERS.includes(source.adapter) && ['direct','bridge'].includes(source.transport)) return source.model + ' · ' + source.adapter + (source.transport === 'bridge' ? ' · GPU bridge' : ' · provider API');
    return value?.source === 'ai' ? 'Server default AI · operator managed' : 'Workspace text model';
  }
  function describe(value) {
    const issue = connectionIssue(value);
    if (issue) return issue;
    const current = value.route.connection, tested = current.test.status === 'passed' && current.test.revision === current.revision;
    return current.name + ' · ' + current.model + ' · ' + (current.transport === 'bridge' ? 'worker heartbeat current' : 'provider API') + ' · ' + (tested ? 'Director test passed' : 'Director test not current') + '. Text planning only; provider usage is separate from render credits.';
  }
  const api = {ADAPTERS,connection,route,evidence,connectionIssue,selection,timeoutMs,matchesSource,sourceLabel,describe};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.StudioModels = api;
})();
