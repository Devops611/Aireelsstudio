/* Authenticated, workspace-bound browsing of the pinned recipe catalog. */
(() => {
  'use strict';
  const L = window.StudioStyleLibrary, $ = id => document.getElementById(id);
  const state = {context:null,blocked:false,catalog:null};
  function message(value,error=false) { $('status').textContent = String(value || '').slice(0,1400); $('status').className = 'status ' + (error ? 'error' : 'success'); $('status').setAttribute('role',error ? 'alert' : 'status'); }
  async function api(path,data) {
    if (state.blocked && path.startsWith('/api/')) throw new Error('Workspace selection changed. Reload Style Library to continue.');
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(),30000);
    try {
      const response = await fetch(path,{method:data === undefined ? 'GET' : 'POST',credentials:'same-origin',cache:'no-store',headers:data === undefined ? {} : {'Content-Type':'application/json'},body:data === undefined ? undefined : JSON.stringify(data),signal:controller.signal});
      let result; try { result = await response.json(); } catch (_) { throw new Error('The server returned an unreadable response. Reload Style Library.'); }
      if (!response.ok) {
        if (response.status === 401) { state.blocked = true; state.catalog?.update(); location.assign('/login.html'); }
        if (result.code === 'workspace_changed' || result.code === 'workspace_header_required') { state.blocked = true; $('reload-notice').hidden = false; state.catalog?.update(); message('Workspace selection changed. Reload Style Library before continuing.',true); }
        throw new Error(result.error || 'The Style Library request could not be completed.');
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The Style Library request timed out. Search or open the recipe again.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  async function initialize() {
    try {
      if (!L) throw new Error('Style Library controls could not be loaded. Reload this page.');
      if (!window.studioWorkspace) throw new Error('Open Style Library through the Studio gateway to load your workspace.');
      state.context = await window.studioWorkspace.ready;
      $('workspace-name').textContent = state.context.name; $('role-badge').textContent = state.context.role;
      $('role-note').textContent = state.context.permissions?.includes('content.write') ? 'Browse here. Select a recipe for a prepared scene in Video Creator.' : 'Your Viewer role can browse all recipes. An Editor, Admin or Owner can select one in Video Creator.';
      state.catalog = L.catalog({document,host:$('library-browser'),prefix:'library',api,isActive:()=>!!state.context && !state.blocked});
      await state.catalog.search();
      const requested = new URL(location.href || 'http://studio.local/style-library').searchParams.get('recipe');
      if (requested !== null && !state.blocked) await state.catalog.view(L.inputId(requested));
    } catch (error) { message(error.message,true); }
  }
  $('logout').onclick = async () => { $('logout').disabled = true; try { await api('/auth/logout',{}); state.blocked = true; state.catalog?.dispose(); location.assign('/'); } catch (error) { $('logout').disabled = false; message(error.message,true); } };
  initialize();
})();
