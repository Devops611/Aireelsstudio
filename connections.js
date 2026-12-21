/* Official authorization and server-discovered destinations, scoped to a workspace. */
(() => {
  'use strict';
  function authorizationUrl(provider, value) {
    if (typeof value !== 'string' || value.length > 16000 || /[\x00-\x20\x7f\\]/.test(value)) return null;
    try {
      const url = new URL(value);
      if (url.protocol !== 'https:' || url.username || url.password || (url.port && url.port !== '443') || url.hash) return null;
      const allowed = provider === 'youtube' ? url.hostname === 'accounts.google.com' && /^\/o\/oauth2\/(?:v2\/)?auth$/.test(url.pathname)
        : provider === 'facebook' || provider === 'instagram' ? url.hostname === 'www.facebook.com' && /^\/(?:v\d+\.\d+\/)?dialog\/oauth$/.test(url.pathname)
        : provider === 'linkedin' ? url.hostname === 'www.linkedin.com' && url.pathname === '/oauth/v2/authorization'
        : provider === 'tiktok' ? url.hostname === 'www.tiktok.com' && url.pathname === '/v2/auth/authorize/'
        : provider === 'twitter' ? ['twitter.com','x.com'].includes(url.hostname) && url.pathname === '/i/oauth2/authorize'
        : false;
      return allowed ? url.href : null;
    } catch (_) { return null; }
  }
  const core = {authorizationUrl};
  if (typeof module !== 'undefined' && module.exports) module.exports = core;
  if (typeof document === 'undefined') return;

  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
  const names = {youtube:'YouTube',facebook:'Facebook',instagram:'Instagram',linkedin:'LinkedIn',tiktok:'TikTok',twitter:'X / Twitter'};
  const icons = {youtube:'▶',facebook:'f',instagram:'◎',linkedin:'in',tiktok:'♪',twitter:'𝕏'};
  const state = {context:null,items:[],targets:[],capabilities:[],busy:false,blocked:false};
  const canManage = () => !!state.context?.permissions?.includes('connections.write');
  const when = timestamp => new Date(Number(timestamp) * 1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
  function status(message, error = false) {
    $('status').textContent = String(message || '').slice(0,1000);
    $('status').className = 'status ' + (error ? 'error' : 'success');
    $('status').setAttribute('role',error ? 'alert' : 'status');
  }
  async function api(path, data) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(),60000);
    try {
      const response = await fetch(path,{method:data === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',
        headers:data === undefined ? {} : {'Content-Type':'application/json'},body:data === undefined ? undefined : JSON.stringify(data),signal:controller.signal});
      const result = await response.json();
      if (!response.ok) {
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; $('reload-notice').hidden = false; }
        if (response.status === 401) location.assign('/login.html');
        throw new Error(result.error || 'The connection request could not be completed.');
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The provider request timed out. Refresh connections to inspect the saved state before trying again.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  function controls() {
    $('refresh-connections').disabled = state.busy || state.blocked;
    for (const button of $('connections').querySelectorAll('button')) button.disabled = state.busy || state.blocked || button.dataset.available !== 'true';
  }
  function button(label, available, operation, cls = '') {
    const control = node('button',label,cls); control.type = 'button'; control.dataset.available = String(available);
    control.onclick = () => perform(operation); return control;
  }
  function render() {
    $('connections').replaceChildren();
    $('authorized-count').textContent = String(state.items.filter(item => item.authorized).length);
    $('destination-count').textContent = String(state.targets.filter(item => item.current).length);
    $('adapter-count').textContent = String(state.capabilities.filter(item => item.adapter_available).length);
    const live = state.capabilities.some(item => item.adapter_available && item.live_enabled);
    $('availability').replaceChildren(node('p',live
      ? 'Publishing is enabled for supported platforms. Authorization and destination discovery prepare an account; each video still needs explicit release approval.'
      : 'Live publishing is disabled by the server operator. You can manage authorizations, discover destinations and prepare drafts.'));
    for (const item of state.items) {
      const provider = item.provider, capability = state.capabilities.find(cap => cap.provider === provider);
      const destinations = state.targets.filter(target => target.provider === provider);
      const card = node('article',undefined,'card connection-card'), heading = node('div',undefined,'connection-heading');
      const icon = node('span',icons[provider] || '↗','platform-icon'); icon.setAttribute('aria-hidden','true');
      const title = node('div'); title.append(node('h2',names[provider] || provider),node('small',capability?.adapter_available ? 'Publishing adapter available' : 'Authorization & draft preparation'));
      heading.append(icon,title,node('span',item.authorized ? 'Authorization saved' : item.configured ? 'Ready to authorize' : 'Needs configuration','badge ' + (item.authorized ? 'configured' : item.configured ? 'not_tested' : 'not_configured'))); card.append(heading);
      card.append(node('p',item.authorized ? 'Your credentials are saved for this workspace.' : item.configured ? 'Continue to the platform’s official authorization page.' : 'The server operator must configure this platform’s application credentials.','connection-state'));
      card.append(node('p',capability?.note || item.note || 'Review account access before preparing publishing.'));
      if (provider === 'instagram') card.append(node('p','Instagram uses Facebook Login with a professional account linked to a Facebook Page. Reconnect older authorizations that used another login flow.','eligibility'));
      if (provider === 'linkedin') card.append(node('p','The discovered destination is the authenticated LinkedIn member. Organization posting is not available in this release.','eligibility'));
      if (provider === 'facebook') card.append(node('p','Choose a Facebook Page where the account has content creation or management permissions. Personal profiles are not destinations.','eligibility'));
      const actions = node('div',undefined,'connection-actions');
      actions.append(button(item.authorized ? 'Reconnect' : 'Authorize account',canManage() && item.configured,async () => {
        const result = await api('/api/social/connect',{provider});
        const url = authorizationUrl(provider,result.url);
        if (!url) throw new Error('The server returned an unsupported authorization URL. Ask the server operator to check this provider configuration.');
        location.assign(url);
        return {message:'Opening the platform’s official authorization page…',navigation:true};
      },item.authorized ? '' : 'primary'));
      if (capability?.adapter_available) actions.append(button('Discover destinations',canManage() && item.authorized,async () => {
        const result = await api('/api/social/discover',{provider});
        return {message:result.length + ' destination' + (result.length === 1 ? '' : 's') + ' discovered from ' + names[provider] + '. Uploading remains a separate publishing check.'};
      },item.authorized ? 'primary' : ''));
      if (item.authorized) actions.append(button('Disconnect',canManage(),async () => {
        await api('/api/social/disconnect',{provider});
        return {message:names[provider] + ' disconnected from this workspace. Its saved destinations were removed.'};
      },'danger'));
      card.append(actions);
      if (destinations.length) {
        const list = node('ul',undefined,'destination-list');
        for (const target of destinations) {
          const entry = node('li',undefined,'destination'), row = node('div',undefined,'row spread');
          row.append(node('strong',target.label),node('span',target.current ? 'Current destination' : 'Rediscover needed','badge ' + (target.current ? 'configured' : 'stale')));
          entry.append(row,node('small',(target.kind || 'account') + ' · ' + target.external_id,'destination-id'));
          entry.append(node('small','Last provider read: ' + when(target.verified_at)));
          entry.append(node('small','Scope: destination access read; publishing has not been tested by this check.')); list.append(entry);
        }
        card.append(list);
      } else card.append(node('div',item.authorized && capability?.adapter_available ? 'Authorization is saved. Discover destinations to see the accounts available for publishing.' : capability?.adapter_available ? 'Authorize this platform to discover a publishing destination.' : 'Upload and destination discovery are pending for this platform. You can still prepare drafts.','empty-destination'));
      if (item.authorized) card.append(node('p','Reconnecting changes authorization. Disconnecting removes saved destinations. Approved jobs are rechecked before dispatch.','card-footer'));
      if (!canManage()) card.append(node('p','Only a workspace Owner or Admin can change connections or discover destinations.','card-footer'));
      $('connections').append(card);
    }
    controls();
  }
  async function refresh() {
    const [items,targets,capabilities] = await Promise.all([api('/api/social'),api('/api/social/targets'),api('/api/publish/providers')]);
    state.items = items; state.targets = targets; state.capabilities = capabilities; render();
  }
  async function perform(operation) {
    if (state.busy || state.blocked) return;
    state.busy = true; controls();
    let result = null, failure = null;
    try { result = await operation(); } catch (error) { failure = error; }
    try {
      // Even an empty discovery can remove stale destinations on the server.
      if (!result?.navigation && !state.blocked) await refresh();
    } catch (error) { if (!failure) failure = error; }
    state.busy = false; controls();
    if (failure) status(failure.message,true);
    else if (result?.message) status(result.message);
  }
  async function initialize() {
    state.busy = true; controls();
    try {
      if (!window.studioWorkspace) throw new Error('Open this page through the studio gateway to load its workspace.');
      state.context = await window.studioWorkspace.ready;
      $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('role-note').textContent = canManage() ? 'You can manage this workspace’s social connections.' : 'You can view connections. An Owner or Admin manages authorization.';
      await refresh();
    } catch (error) { status(error.message,true); }
    finally { state.busy = false; controls(); }
  }
  $('refresh-connections').onclick = () => perform(async () => { if (!state.context) await initialize(); return {message:'Connection status refreshed.'}; });
  initialize();
})();
