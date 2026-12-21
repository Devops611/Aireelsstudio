/* Bind scoped APIs to the workspace this page first resolves successfully. */
(() => {
  'use strict';
  if (window.studioWorkspace) return;
  const original = window.fetch.bind(window);
  const globals = new Set(['/api/workspaces', '/api/workspaces/current', '/api/workspaces/create', '/api/workspaces/switch', '/api/workspaces/accept', '/api/account']);
  let pinned = null, pending = null;
  function getContext() {
    if (pinned) return Promise.resolve(pinned);
    if (pending) return pending;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    pending = original('/api/workspaces/current', {credentials:'same-origin', cache:'no-store', signal:controller.signal})
      .then(async response => {
        const data = await response.json();
        if (!response.ok) { const error = new Error(data.error || 'Choose a workspace to continue.'); error.code = data.code; throw error; }
        pinned = data; return data;
      }).catch(error => { pending = null; throw error; }).finally(() => clearTimeout(timeout));
    return pending;
  }
  function withAbort(promise, signal) {
    if (!signal) return promise;
    if (signal.aborted) return Promise.reject(new DOMException('Request aborted', 'AbortError'));
    return new Promise((resolve,reject) => {
      const abort = () => reject(new DOMException('Request aborted', 'AbortError'));
      signal.addEventListener('abort',abort,{once:true});
      promise.then(resolve,reject).finally(() => signal.removeEventListener('abort',abort));
    });
  }
  window.studioWorkspace = {get ready() {return getContext();}};
  // Failed bootstraps can be retried by Refresh. Once successful, the context
  // stays pinned: changing a different tab's selection cannot retarget writes.
  getContext().catch(() => {});
  window.fetch = async (resource, options = {}) => {
    const isRequest = resource instanceof Request;
    const url = new URL(isRequest ? resource.url : resource, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/') || globals.has(url.pathname) || url.pathname.startsWith('/api/admin')) return original(resource, options);
    const context = await withAbort(getContext(), options.signal || (isRequest ? resource.signal : undefined));
    const headers = new Headers(isRequest ? resource.headers : undefined);
    new Headers(options.headers).forEach((value, key) => headers.set(key, value));
    headers.set('X-Workspace-ID', context.id);
    return original(resource, {...options, headers});
  };
})();
