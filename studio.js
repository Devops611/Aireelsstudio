'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const V = window.StudioVideo, M = window.StudioModels;
  const state = { overview: null, panel: 'overview', filter: 'all', refreshBusy: false, quote: null, quoteBody: '', quoteRenderBody: null, quoteSequence: 0, videoCapabilities: null, videoCapsPending: null, submitting: false, renderKey: '', renderFingerprint: '', admin: null, adminLoadedAt: 0 };
  const number = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)) ? Number(value) : null;
  const count = value => number(value) === null ? '—' : new Intl.NumberFormat().format(Number(value));
  const titleCase = value => String(value || '').replace(/_/g, ' ').replace(/\b\w/g, letter => letter.toUpperCase());
  const icons = { ready: 'video', queued: 'clock', rendering: 'layers', running: 'layers', failed: 'refresh', cancelled: 'close' };
  let toastTimer, quoteTimer;
  const renderSignatures = new Map();
  function changed(key, value) { const signature = JSON.stringify(value); if (renderSignatures.get(key) === signature) return false; renderSignatures.set(key, signature); return true; }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-' + name); svg.append(use); return svg;
  }
  function actionButton(label, className, action, iconName) {
    const button = node('button', className); button.type = 'button';
    if (iconName) button.append(icon(iconName));
    button.append(document.createTextNode(label)); button.addEventListener('click', action); return button;
  }
  function notify(message, error = false) {
    clearTimeout(toastTimer); $('toast').textContent = message; $('toast').classList.toggle('error', error); $('toast').hidden = false;
    toastTimer = setTimeout(() => { $('toast').hidden = true; }, error ? 8000 : 4500);
  }
  function timestamp(value) {
    if (!value) return null;
    const n = Number(value); const date = Number.isFinite(n) ? new Date(n < 1e12 ? n * 1000 : n) : new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  function dateLabel(value, withTime = true) {
    const date = timestamp(value); if (!date) return 'Not recorded';
    const zone = state.overview?.capabilities?.timezone || 'Asia/Dhaka';
    const options = withTime ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' } : { year: 'numeric', month: 'short', day: 'numeric' };
    try { return date.toLocaleString(undefined, { ...options, timeZone: zone }); }
    catch (_) { return date.toLocaleString(undefined, { ...options, timeZone: 'Asia/Dhaka' }); }
  }
  async function api(path, options = {}) {
    const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 25000);
    try {
      const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...options, signal: controller.signal });
      let data; try { data = await response.json(); } catch (_) { throw new Error('The server returned an unreadable response. Please refresh.'); }
      if (response.status === 401) { location.assign('/'); throw new Error('Please sign in to continue.'); }
      if (!response.ok) { if (data.code === 'verification_required') location.assign('/account.html'); throw new Error(data.error || data.message || 'The request could not be completed.'); }
      return data;
    } catch (error) {
      if (error.code === 'verification_required') location.assign('/account.html');
      if (error.name === 'AbortError') throw new Error('The request timed out. Its result may still be processing; refresh before retrying.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  const post = (path, body, extraHeaders = {}) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...extraHeaders }, body: JSON.stringify(body) });
  function can(permission) { return state.overview?.workspace?.permissions?.includes(permission) ?? false; }
  $('workspace-picker').addEventListener('change', async event => { event.target.disabled = true; try { await post('/api/workspaces/switch', {workspace:event.target.value}); location.reload(); } catch(error) { notify(error.message,true); event.target.disabled = false; } });
  function account() { return state.overview?.billing || {}; }
  function projects() { return Array.isArray(state.overview?.projects) ? state.overview.projects : []; }
  function activeJobs(p) { return ['queued', 'running', 'rendering', 'retrying', 'cancel_requested'].includes(p.status); }
  function setText(id, value) { $(id).textContent = value; }

  function openPanel(name, updateHash = true) {
    if (!['overview', 'jobs', 'billing', 'admin'].includes(name) || name === 'admin' && !state.overview?.user?.is_admin) name = 'overview';
    state.panel = name;
    for (const panel of document.querySelectorAll('.page-panel')) panel.hidden = panel.id !== 'panel-' + name;
    for (const button of document.querySelectorAll('[data-panel]')) {
      const selected = button.dataset.panel === name; button.classList.toggle('active', selected);
      if (selected) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
    }
    setText('breadcrumb-current', { overview: 'Overview', jobs: 'Render queue', billing: 'Usage & billing', admin: 'Operations' }[name]);
    closeNav(); if (updateHash) history.replaceState(null, '', name === 'overview' ? '/' : '/#' + name);
    if (name === 'admin') loadAdmin();
  }
  function closeNav() { $('sidebar').classList.remove('open'); $('nav-backdrop').hidden = true; $('menu-toggle').setAttribute('aria-expanded', 'false'); }
  document.querySelectorAll('[data-panel]').forEach(button => button.addEventListener('click', () => openPanel(button.dataset.panel)));
  document.querySelectorAll('[data-open-panel]').forEach(button => button.addEventListener('click', () => openPanel(button.dataset.openPanel)));
  $('menu-toggle').addEventListener('click', () => { const show = !$('sidebar').classList.contains('open'); $('sidebar').classList.toggle('open', show); $('nav-backdrop').hidden = !show; $('menu-toggle').setAttribute('aria-expanded', String(show)); });
  $('nav-backdrop').addEventListener('click', closeNav);
  document.addEventListener('keydown', event => { if (event.key === 'Escape') closeNav(); });
  window.addEventListener('hashchange', () => openPanel(location.hash.slice(1), false));
  document.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => {
    state.filter = button.dataset.filter;
    document.querySelectorAll('[data-filter]').forEach(other => { const selected = other === button; other.classList.toggle('active', selected); other.setAttribute('aria-pressed', String(selected)); });
    renderJobs();
  }));

  function renderOverview(data) {
    const bill = data.billing || {}, queue = data.queue || {}, user = data.user || {};
    const planId = typeof bill.plan === 'object' ? bill.plan.id : bill.plan || 'free';
    const email = user.email || '', name = email ? email.split('@')[0] : 'Your account';
    setText('user-name', name); setText('user-email', email || 'Signed in'); setText('user-avatar', name.slice(0, 2).toUpperCase());
    const context = data.workspace || {};
    setText('workspace-name', context.name || 'Workspace'); setText('workspace-role', titleCase(context.role || 'Owner') + (context.kind === 'team' ? ' · shared owner credits' : ' · private workspace'));
    $('verification-note').hidden = Boolean(user.email_verified);
    if (changed('workspace-options', [data.workspaces, context.id])) { $('workspace-picker').replaceChildren(); for (const workspace of data.workspaces || []) { const option=node('option','',workspace.name); option.value=workspace.id; option.selected=workspace.id===context.id; $('workspace-picker').append(option); } }
    document.querySelectorAll('[data-create]').forEach(button => { button.disabled = !can('content.write'); button.title = can('content.write') ? '' : 'Your Viewer role can view and download projects.'; });
    setText('workspace-plan', titleCase(planId) + ' plan'); setText('sidebar-credits', count(bill.available));
    const queued = number(queue.queued), running = number(queue.running ?? queue.rendering), ready = number(queue.ready);
    setText('stat-available', count(bill.available)); setText('stat-reserved', count(bill.reserved) + ' credits reserved for renders');
    setText('stat-active', queued !== null && running !== null ? count(queued + running) : '—');
    setText('stat-active-detail', count(queued) + ' queued · ' + count(running) + ' rendering');
    setText('stat-ready', count(ready)); setText('stat-used', count(bill.used));
    const total = number(bill.balance), available = number(bill.available);
    $('credit-meter').style.width = total && available !== null ? Math.max(0, Math.min(100, available / total * 100)) + '%' : '0%';
    const waiting = (queued ?? 0) + (running ?? 0); setText('nav-job-count', count(waiting)); $('nav-job-count').hidden = !waiting;
    $('admin-nav').hidden = !user.is_admin;
    const mode = bill.mode || 'disabled';
    $('environment-note').hidden = mode === 'disabled';
    setText('environment-tag', mode === 'sandbox' ? 'SANDBOX BILLING' : 'STRIPE TEST MODE');
    setText('environment-description', mode === 'sandbox' ? 'Try plans with simulated credits. No payment is collected.' : 'Checkout uses Stripe test payments. No real money is collected.');
    renderRecent(); renderJobs(); renderBilling(); renderRuntime();
    if (state.panel === 'admin' && user.is_admin && Date.now() - state.adminLoadedAt > 20000) loadAdmin();
  }
  function statusBadge(status) {
    const known = ['ready', 'queued', 'running', 'rendering', 'failed', 'cancelled', 'cancel_requested'];
    return node('span', 'status-badge ' + (known.includes(status) ? status : ''), status === 'running' ? 'Rendering' : titleCase(status || 'Unknown'));
  }
  function progressBar(value) {
    const bar = node('div', 'project-progress'); const progress = Math.min(100, Math.max(0, number(value) ?? 0));
    bar.setAttribute('role', 'progressbar'); bar.setAttribute('aria-valuenow', String(progress)); bar.setAttribute('aria-valuemin', '0'); bar.setAttribute('aria-valuemax', '100'); bar.setAttribute('aria-label', 'Render progress');
    const fill = node('span'); fill.style.width = progress + '%'; bar.append(fill); return bar;
  }
  function emptyState(title, text, create = false) {
    const container = node('div', 'empty-state'); const emblem = node('div', 'empty-icon'); emblem.append(icon('video'));
    container.append(emblem, node('h3', '', title), node('p', '', text));
    if (create) container.append(actionButton('Create your first reel', 'button button-primary button-small', openCreate, 'plus'));
    return container;
  }
  function projectCost(p) { const value = p.cost ?? p.credits ?? p.credit_cost; return number(value) === null ? 'Cost not recorded' : count(value) + (Number(value) === 1 ? ' credit' : ' credits'); }
  function renderRecent() {
    const recent = projects().slice(0, 4);
    if (!changed('recent', recent)) return;
    const container = $('recent-projects'); container.replaceChildren();
    if (!recent.length) { container.append(emptyState('Your next idea belongs here.', 'Write one complete script, choose a custom length up to 4 minutes, and queue your first 1080p video.', true)); return; }
    for (const p of recent) {
      const card = node('article', 'project-card');
      const thumbnail = node('div', 'project-image ' + (['minimal', 'bold', 'neon'].includes(p.style) ? 'style-' + p.style : ''));
      const glyph = node('div', 'reel-glyph'); glyph.append(icon(icons[p.status] || 'video')); thumbnail.append(glyph, statusBadge(p.status), node('span', 'project-format', '9:16 · 1080p'));
      if (p.status === 'ready') {
        const open = actionButton('', 'project-open', () => openPreview(p)); open.setAttribute('aria-label', 'Preview ' + (p.title || 'reel'));
        const play = node('span', 'play-circle'); play.append(icon('play')); open.append(play); thumbnail.append(open);
      }
      const content = node('div', 'project-info'), title = node('h3', '', p.title || 'Untitled reel'); title.title = p.title || 'Untitled reel';
      const meta = node('div', 'project-meta'); meta.append(node('span', '', projectCost(p)), node('span', '', dateLabel(p.created || p.created_at, false)));
      content.append(title, meta);
      const measured = V?.measuredText(p); if (measured) content.append(node('p','muted',measured));
      if (activeJobs(p)) content.append(progressBar(p.progress));
      if (p.error && p.status === 'failed') content.append(node('p', 'project-error', String(p.error).slice(0, 180)));
      const controls = projectActions(p, 'project-actions'); if (controls.childElementCount) content.append(controls);
      card.append(thumbnail, content); container.append(card);
    }
  }
  function projectActions(p, className) {
    const container = node('div', className);
    if (p.status === 'ready' && className === 'job-actions') container.append(actionButton('Preview', 'button button-small button-quiet', () => openPreview(p), 'play'));
    if (can('content.write') && ['failed', 'cancelled'].includes(p.status)) container.append(actionButton('Retry render', className === 'job-actions' ? 'button button-small button-quiet' : 'text-button', event => jobAction(p.id, 'retry', event.currentTarget), 'refresh'));
    if (can('content.write') && ['failed','cancelled'].includes(p.status) && /^[a-f0-9]{32}$/.test(p.id)) { const edit = node('a',className === 'job-actions' ? 'button button-small button-quiet' : 'text-button','Edit copy'); edit.href = '/creator?edit=' + p.id; container.append(edit); }
    if (can('content.write') && ['queued', 'running', 'rendering'].includes(p.status)) container.append(actionButton('Cancel', className === 'job-actions' ? 'button button-small button-quiet' : 'text-button', event => jobAction(p.id, 'cancel', event.currentTarget)));
    return container;
  }
  function renderJobs() {
    const all = projects(); if (!changed('jobs', [all, state.filter])) return; const filtered = all.filter(p => state.filter === 'all' || state.filter === 'active' && activeJobs(p) || state.filter === 'ready' && p.status === 'ready' || state.filter === 'failed' && p.status === 'failed');
    setText('jobs-count', count(filtered.length) + (filtered.length === 1 ? ' render' : ' renders'));
    $('jobs-list').replaceChildren();
    if (!filtered.length) { $('jobs-list').append(emptyState(state.filter === 'all' ? 'Nothing in the queue yet.' : 'No renders in this view.', state.filter === 'all' ? 'Create a reel to start production. Its status and progress will appear here.' : 'Try another filter, or create something new.', state.filter === 'all')); return; }
    for (const p of filtered) {
      const row = node('article', 'job-row'), emblem = node('div', 'job-icon'); emblem.append(icon(icons[p.status] || 'video'));
      const info = node('div', 'job-name'); info.append(node('h3', '', p.title || 'Untitled reel'), node('small', '', dateLabel(p.created || p.created_at) + ' · ' + titleCase(p.style || 'Cinematic')));
      if (p.error && p.status === 'failed') info.append(node('p', 'project-error', p.error));
      const measured = V?.measuredText(p); if (measured) info.append(node('small','',measured));
      const progress = node('div', 'job-progress'); progress.append(statusBadge(p.status)); if (activeJobs(p)) progress.append(progressBar(p.progress));
      row.append(emblem, info, progress, node('div', 'job-cost', projectCost(p)), projectActions(p, 'job-actions')); $('jobs-list').append(row);
    }
  }
  async function jobAction(id, action, button) {
    button.disabled = true;
    try { const result = await post('/api/jobs/action', { id, action }); notify(action === 'retry' ? 'Render queued again. Credits have been reserved.' : result.status === 'cancel_requested' ? 'Cancellation requested. Credits release when the worker stops.' : 'Render cancellation accepted. Check the queue for its current status.'); await refresh(true); }
    catch (error) { notify(error.message, true); button.disabled = false; }
  }
  function runtimeItem(label, value, warning = false) {
    const item = node('div', 'runtime-item'); item.append(node('span', '', label), node('strong', warning ? 'warning' : '', value)); return item;
  }
  function workerList() {
    const workers = state.overview?.queue?.workers || state.overview?.workers;
    return Array.isArray(workers) ? workers : null;
  }
  function workerAlive(worker) {
    if (typeof worker.alive === 'boolean') return worker.alive;
    if (typeof worker.online === 'boolean') return worker.online;
    if (typeof worker.healthy === 'boolean') return worker.healthy;
    if (worker.status) return ['online', 'idle', 'busy', 'running', 'active'].includes(worker.status);
    const last = timestamp(worker.last_seen || worker.heartbeat_at || worker.updated);
    return last ? Date.now() - last.getTime() < 90000 : false;
  }
  function renderRuntime() {
    const data = state.overview, workers = workerList(), online = workers?.filter(workerAlive).length;
    const dbType = typeof data.database === 'object' ? data.database.driver : data.database;
    const storage = data.storage?.driver || data.storage?.backend || 'local';
    const root = $('runtime-status'); root.replaceChildren(runtimeItem('Render workers', workers ? count(online) + ' online' : 'Not reported', online === 0), runtimeItem('Database', dbType === 'postgres' || dbType === 'postgresql' ? 'PostgreSQL' : dbType === 'sqlite' ? 'SQLite' : dbType || 'Not reported'), runtimeItem('Asset storage', storage === 's3' ? 'S3 compatible' : 'Local storage'), runtimeItem('Output', '1080p · H.264 / AAC'));
    setText('runtime-note', workers && !online ? 'No active worker heartbeat. New renders stay queued until a render worker starts.' : workers ? 'Workers pick up queued renders automatically. Credits settle after a successful render.' : 'Worker health has not been reported yet. Refresh to check the latest status.');
  }

  function renderBilling() {
    const bill = account(), mode = bill.mode || 'disabled', plan = typeof bill.plan === 'object' ? bill.plan.id : bill.plan || 'free';
    if (!changed('billing', [bill, state.overview?.plans])) return;
    $('billing-portal').hidden = !can('billing.manage') || mode !== 'stripe_test' || !bill.portal_ready;
    setText('billing-mode', mode === 'sandbox' ? 'Sandbox · no payments' : mode === 'stripe_test' ? 'Stripe test payments' : 'Billing disabled');
    setText('billing-plan', titleCase(plan));
    const renewal = bill.renewal_at || bill.period_end;
    setText('billing-period', renewal ? 'Current period ends ' + dateLabel(renewal, false) : plan === 'free' ? 'One-time starter allowance' : mode === 'sandbox' ? 'Simulated plan · no paid subscription' : titleCase(bill.subscription_status || 'No active subscription'));
    setText('billing-available', count(bill.available)); setText('billing-reserved', count(bill.reserved)); setText('billing-used', count(bill.used));
    setText('plans-description', mode === 'sandbox' ? 'Explore allowances with sandbox credits. Paid-plan grants are limited to once per plan per UTC calendar month.' : mode === 'stripe_test' ? 'Choose a configured plan to open Stripe test checkout. These are simulated payments.' : 'Credit allowances are shown below. Checkout is not enabled on this deployment.');
    const catalog = state.overview?.plans || bill.catalog || [];
    $('plans-grid').replaceChildren();
    for (const offer of catalog) {
      const id = offer.id, isCurrent = id === plan, card = node('article', 'plan-card' + (isCurrent ? ' current' : ''));
      card.append(node('span', 'current-label', isCurrent ? 'YOUR CURRENT PLAN' : mode === 'sandbox' ? 'SANDBOX ALLOWANCE' : 'CREDIT ALLOWANCE'), node('h3', '', offer.name || titleCase(id)), node('strong', 'plan-credits', count(offer.credits)), node('p', 'plan-allowance', id === 'free' ? 'one-time starter credits' : 'credits per billing period'));
      const list = node('ul'); const lines = ['1080p portrait renders', 'Voice, music & captions'];
      const limit = offer.active_jobs ?? offer.max_active_jobs;
      if (limit !== undefined) lines.push(count(limit) + ' active jobs at once');
      for (const line of lines) { const li = node('li'); li.append(icon('check'), document.createTextNode(line)); list.append(li); } card.append(list);
      const canCheckout = offer.checkout_configured ?? (bill.checkout_ready && id !== 'free');
      const label = isCurrent ? 'Current plan' : mode === 'sandbox' ? 'Try ' + (offer.name || titleCase(id)) : mode === 'stripe_test' && id !== 'free' && canCheckout ? 'Test checkout' : id === 'free' ? 'Starter allowance' : 'Checkout unavailable';
      const button = actionButton(label, 'button ' + (isCurrent ? 'button-quiet' : 'button-primary'), event => changePlan(id, event.currentTarget));
      button.disabled = !can('billing.manage') || isCurrent || mode === 'disabled' || mode !== 'sandbox' && (!canCheckout || id === 'free');
      card.append(button); $('plans-grid').append(card);
    }
    if (!catalog.length) $('plans-grid').append(node('p', 'muted', 'Plan configuration has not been reported by the server.'));
    const ledger = Array.isArray(bill.ledger) ? bill.ledger : []; $('ledger-body').replaceChildren();
    if (!ledger.length) { emptyTable($('ledger-body'), 4, can('billing.manage') ? 'No credit activity yet. Grants and render reservations appear here.' : 'Only the workspace owner can view billing history. Your workspace uses their shared credit pool.'); return; }
    for (const entry of ledger) {
      const row = node('tr'), kind = entry.kind || entry.type || 'activity';
      const delta = number(entry.balance_delta ?? entry.amount ?? entry.credits);
      const reserved = number(entry.reserved_delta);
      const amount = delta === 0 && reserved !== null && reserved !== 0 ? (reserved > 0 ? count(reserved) + ' reserved' : count(-reserved) + ' released') : delta === null ? '—' : (delta > 0 ? '+' : '') + count(delta);
      row.append(node('td', '', entry.description || titleCase(kind)), node('td', '', dateLabel(entry.created || entry.created_at)), node('td', delta > 0 ? 'credit-positive' : delta < 0 ? 'credit-negative' : '', amount));
      const reference = String(entry.reference || entry.job_id || entry.id || '—'); const ref = node('td', 'reference', reference.length > 25 ? reference.slice(0, 22) + '…' : reference); ref.title = reference; row.append(ref); $('ledger-body').append(row);
    }
  }
  $('billing-portal').addEventListener('click', async () => {
    $('billing-portal').disabled = true;
    try {
      const result = await post('/api/billing/portal', {}); const url = new URL(result.url);
      if (url.protocol !== 'https:' || url.hostname !== 'billing.stripe.com') throw new Error('The server did not return a valid Stripe billing link.');
      location.assign(url.href);
    } catch (error) { notify(error.message, true); $('billing-portal').disabled = false; }
  });
  function emptyTable(body, columns, message) { const row = node('tr'), cell = node('td', 'table-empty', message); cell.colSpan = columns; row.append(cell); body.append(row); }
  async function changePlan(plan, button) {
    button.disabled = true;
    try {
      const mode = account().mode;
      if (mode === 'sandbox') { await post('/api/billing/sandbox', { plan }); notify('Sandbox plan updated. No payment was collected.'); await refresh(true); }
      else if (mode === 'stripe_test') {
        const result = await post('/api/billing/checkout', { plan });
        const url = new URL(result.url);
        if (url.protocol !== 'https:' || !['checkout.stripe.com', 'billing.stripe.com'].includes(url.hostname)) throw new Error('The server did not return a valid Stripe checkout link.');
        location.assign(url.href);
      } else throw new Error('Checkout is not enabled for this workspace.');
    } catch (error) { notify(error.message, true); button.disabled = false; }
  }

  async function loadAdmin() {
    if (!state.overview?.user?.is_admin) return;
    try { const result = await api('/api/admin'); state.admin = result; state.adminLoadedAt = Date.now(); renderAdmin(result); $('admin-error').textContent = ''; }
    catch (error) { $('admin-error').textContent = error.message; }
  }
  function renderAdmin(result) {
    const billing = result.billing || result, workers = result.workers || result.queue?.workers || workerList() || [];
    const stats = [ ['Accounts', billing.accounts_count ?? result.users_count, 'Registered studio accounts'], ['Credits available', number(billing.balance) !== null && number(billing.reserved) !== null ? billing.balance - billing.reserved : billing.available, 'Combined account balances'], ['Reserved credits', billing.reserved, 'Pending render settlement'], ['Credits used', billing.used, 'Successful render charges'] ];
    $('admin-stats').replaceChildren();
    for (const [label, value, detail] of stats) { const card = node('article', 'stat-card'); card.append(node('div', 'stat-top', label), node('strong', '', count(value)), node('small', '', detail)); $('admin-stats').append(card); }
    const health = $('admin-health'); health.replaceChildren(runtimeItem('Workers reporting', count(workers.length)), runtimeItem('Online workers', count(workers.filter(workerAlive).length)), runtimeItem('Billing mode', titleCase(billing.mode || account().mode)), runtimeItem('Processed webhooks', count(billing.processed_webhooks)));
    for (const worker of workers) {
      const name = worker.id || worker.worker_id || worker.name || 'Worker';
      health.append(runtimeItem(name, workerAlive(worker) ? (worker.status || (worker.job_id ? 'Rendering' : 'Online')) : 'Offline', !workerAlive(worker)));
    }
    const revenues = billing.test_revenue || [];
    for (const item of revenues) {
      const currency = String(item.currency || '').toUpperCase(), minor = number(item.amount_minor_units);
      health.append(runtimeItem('Test payments · ' + currency, minor === null ? 'Not reported' : count(minor) + ' minor units · ' + count(item.invoices) + ' invoices'));
    }
    health.append(runtimeItem('Real revenue', 'Not collected in this release'));
    const users = billing.accounts || result.accounts || []; $('admin-accounts').replaceChildren();
    if (!users.length) emptyTable($('admin-accounts'), 5, 'No account usage is available.');
    for (const user of users) {
      const row = node('tr'); const availability = user.available ?? (number(user.balance) !== null && number(user.reserved) !== null ? user.balance - user.reserved : null);
      const accountName = user.email || user.id || user.uid || 'Unknown account';
      const label = node('td', '', accountName); if (!user.email) label.classList.add('reference');
      row.append(label, node('td', '', titleCase(user.plan)), node('td', '', count(availability)), node('td', '', count(user.reserved)), node('td', '', count(user.used))); $('admin-accounts').append(row);
    }
  }

  function renderBody() {
    return { title: $('reel-title').value.trim(), script: $('reel-script').value, target_seconds: Number($('reel-duration').value), pacing_mode:$('reel-pacing-mode').value, style: $('reel-style').value, language: $('reel-language').value, music: $('reel-music').checked, sfx: $('reel-sfx').checked, voice_provider: 'offline', voice_gender: 'female', caption_mode: 'plain', transition: 'fade', alignment: 'native', storyboard: [] };
  }
  function renderTiming(id, view) {
    const box = $(id), fingerprint = V.stable(view);
    if (box.dataset.timing === fingerprint) return;
    const open = box.querySelector('details')?.open, make = (tag,text) => { const element = document.createElement(tag); if (text !== undefined) element.textContent = text; return element; };
    box.dataset.timing = fingerprint; box.replaceChildren();
    if (!view) { box.hidden = true; return; }
    box.hidden = false; box.className = 'pacing-panel' + (['likely_overflow','substantial_holds'].includes(view.status) ? ' warning' : '');
    box.append(make('h3',view.title)); if (view.lead) box.append(make('p',view.lead));
    const rows = make('dl'); for (const [label,value] of view.rows) rows.append(make('dt',label),make('dd',value)); box.append(rows);
    if (view.scenes.length) { const details = make('details'), list = make('ul'); details.open = !!open; details.append(make('summary',view.scene_label || 'Timing by scene')); for (const scene of view.scenes) list.append(make('li',scene)); details.append(list); box.append(details); }
    const note = make('p',view.note); note.className = 'timing-note'; box.append(note);
  }
  function validateScript(body) {
    if (!V || !state.videoCapabilities) return 'Wait for the server’s video limits to load.';
    try { V.script(body.script,state.videoCapabilities); V.target(body.target_seconds,state.videoCapabilities); V.pacingMode(body.pacing_mode); if (!(state.videoCapabilities.pacing_modes || ['exact']).includes(body.pacing_mode)) throw new Error('This pacing mode is unavailable on the server. Reload the studio.'); }
    catch (error) { return error.message; }
    return '';
  }
  async function loadVideoCapabilities() {
    if (state.videoCapabilities) return state.videoCapabilities;
    if (!state.videoCapsPending) state.videoCapsPending = api('/api/video/capabilities').then(data => {
      if (!V) throw new Error('The video controls could not be loaded. Reload the studio.');
      state.videoCapabilities = V.capabilities(data);
      $('reel-duration').min = state.videoCapabilities.min_duration_seconds;
      $('reel-duration').max = state.videoCapabilities.max_duration_seconds;
      $('reel-pacing-mode').value = state.videoCapabilities.default_pacing_mode;
      for (const option of $('reel-pacing-mode').options) {
        option.disabled = !state.videoCapabilities.pacing_modes.includes(option.value);
        option.defaultSelected = option.value === state.videoCapabilities.default_pacing_mode;
      }
      setText('script-hint','Up to ' + state.videoCapabilities.max_script_characters.toLocaleString() + ' characters, prepared into at most ' + state.videoCapabilities.max_scenes + ' scenes of ' + state.videoCapabilities.max_scene_characters + ' characters each. Your narration is never silently shortened.');
      return state.videoCapabilities;
    }).finally(() => { state.videoCapsPending = null; });
    return state.videoCapsPending;
  }
  async function openCreate() {
    if (!can('content.write')) { notify('Your role cannot create or render content in this workspace.', true); return; }
    $('create-error').textContent = ''; $('create-dialog').showModal();
    setText('quote-balance', count(account().available) + ' credits available'); $('submit-render').disabled = true;
    try { await loadVideoCapabilities(); scheduleQuote(); $('reel-title').focus(); }
    catch (error) { $('create-error').textContent = error.message; }
  }
  document.querySelectorAll('[data-create]').forEach(button => button.addEventListener('click', openCreate));
  document.querySelectorAll('[data-close-dialog]').forEach(button => button.addEventListener('click', () => $(button.dataset.closeDialog).close()));
  function scheduleQuote() {
    clearTimeout(quoteTimer); state.quote = null; state.quoteBody = ''; state.quoteRenderBody = null; $('submit-render').disabled = true;
    setText('script-count', (V ? V.characters($('reel-script').value) : Array.from($('reel-script').value).length).toLocaleString() + ' / ' + (state.videoCapabilities?.max_script_characters || 12000).toLocaleString());
    setText('reel-preparation','');
    if (V) { setText('reel-duration-label',V.targetLabel($('reel-pacing-mode').value)); setText('reel-pacing-help',V.pacingHelp($('reel-pacing-mode').value)); renderTiming('reel-fit',V.fitDisplay(null)); }
    const body = renderBody(), validation = validateScript(body); ++state.quoteSequence;
    if (validation) { setText('quote-value', body.script ? 'Check script & duration' : 'Add your script'); $('create-error').textContent = body.script || body.target_seconds < 1 || body.target_seconds > 240 ? validation : ''; return; }
    setText('quote-value', 'Calculating…'); $('create-error').textContent = ''; quoteTimer = setTimeout(() => getQuote(), 400);
  }
  async function getQuote() {
    const body = renderBody(), serialized = JSON.stringify(body), sequence = ++state.quoteSequence;
    try {
      const validation = validateScript(body); if (validation) throw new Error(validation);
      const prepared = await post('/api/script/prepare',{script:body.script,target_seconds:body.target_seconds,pacing_mode:body.pacing_mode,transition:body.transition,speed:0,language:body.language,voice_provider:body.voice_provider,voice_gender:body.voice_gender});
      if (sequence !== state.quoteSequence || serialized !== JSON.stringify(renderBody())) return null;
      if (prepared.target_seconds !== body.target_seconds) throw new Error('Script preparation used a different video target. Refresh the quote.');
      if (V.pacingMode(prepared.pacing_mode) !== body.pacing_mode) throw new Error('Script preparation used a different pacing mode. Refresh the quote.');
      const preparedBody = V.projectBody(body,prepared.scenes,state.videoCapabilities);
      const fit = V.fitReport(prepared.fit_report,body,prepared.scenes.length);
      if (body.pacing_mode === 'natural' && !fit) throw new Error('Natural narration needs a current server pacing estimate. Refresh the quote.');
      const quote = await post('/api/projects/quote', preparedBody);
      if (sequence !== state.quoteSequence || serialized !== JSON.stringify(renderBody())) return null;
      const credits = number(quote.credits ?? quote.cost); if (credits === null) throw new Error('The server did not return a credit estimate.');
      if (quote.target_seconds !== undefined && quote.target_seconds !== body.target_seconds) throw new Error('The quote used a different video length. Refresh it before rendering.');
      if (V.pacingMode(quote.pacing_mode) !== body.pacing_mode) throw new Error('The quote used a different pacing mode. Refresh it before rendering.');
      state.quote = { ...quote, credits }; state.quoteBody = serialized; state.quoteRenderBody = preparedBody;
      const scenes = quote.scenes ?? prepared.scenes.length;
      setText('quote-value', count(credits) + (credits === 1 ? ' credit' : ' credits') + ' · ' + count(scenes) + (Number(scenes) === 1 ? ' scene' : ' scenes') + ' · ' + body.target_seconds + (body.pacing_mode === 'natural' ? ' sec maximum' : ' sec exact'));
      const estimate = typeof prepared.estimated_speech_seconds === 'number' && Number.isFinite(prepared.estimated_speech_seconds) ? ' Approximate narration: ' + prepared.estimated_speech_seconds.toFixed(1) + ' seconds.' : '';
      const warnings = Array.isArray(prepared.warnings) ? prepared.warnings.map(String) : [];
      const directions = prepared.scenes.map((scene,index) => V.visualReview(scene.visual_review) ? 'Scene ' + (index + 1) + ': ' + V.visualReviewText(scene.visual_review) : '').filter(Boolean);
      setText('reel-preparation',prepared.scenes.length + ' scenes prepared with ' + V.pacingLabel(body.pacing_mode).toLowerCase() + '.' + estimate + ' Actual synthesized voice determines whether narration fits.' + (warnings.length ? '\n' + warnings.join('\n') : '') + (directions.length ? '\n\nVisual directions to review:\n' + directions.slice(0,6).join('\n') + (directions.length > 6 ? '\nOpen the full creator to review all ' + directions.length + ' scenes.' : '') : ''));
      $('reel-preparation').className = 'prepared-summary' + (warnings.length ? ' warning' : '');
      renderTiming('reel-fit',V.fitDisplay(fit));
      const insufficient = number(account().available) !== null && credits > Number(account().available);
      $('create-error').textContent = insufficient ? 'Your available balance is too low for this render. Manage your plan in Usage & billing.' : '';
      $('submit-render').disabled = insufficient || state.submitting; return state.quote;
    } catch (error) {
      if (sequence !== state.quoteSequence) return null;
      $('create-error').textContent = error.message; setText('quote-value', 'Estimate unavailable'); $('submit-render').disabled = true; return null;
    }
  }
  ['reel-title', 'reel-script', 'reel-style', 'reel-language', 'reel-music', 'reel-sfx', 'reel-pacing-mode'].forEach(id => $(id).addEventListener(id === 'reel-title' || id === 'reel-script' ? 'input' : 'change', scheduleQuote));
  $('reel-duration').addEventListener('input',() => { const value = $('reel-duration').value; $('reel-duration-preset').value = ['15','30','60','120','180','240'].includes(value) ? value : 'custom'; scheduleQuote(); });
  $('reel-duration-preset').addEventListener('change',() => { if ($('reel-duration-preset').value !== 'custom') $('reel-duration').value = $('reel-duration-preset').value; else $('reel-duration').focus(); scheduleQuote(); });
  function newRequestKey() {
    if (crypto.randomUUID) return crypto.randomUUID();
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, '0')).join('');
  }
  $('create-form').addEventListener('submit', async event => {
    event.preventDefault(); if (state.submitting) return;
    const input = renderBody(), serialized = JSON.stringify(input), validation = validateScript(input);
    if (!input.title || validation) { $('create-error').textContent = validation || 'Give your reel a project name.'; return; }
    if (state.quoteBody !== serialized || !state.quote) { const result = await getQuote(); if (!result || state.quoteBody !== serialized) return; }
    if (serialized !== JSON.stringify(renderBody()) || !state.quoteRenderBody) return;
    const body = state.quoteRenderBody, fingerprint = JSON.stringify(body);
    state.submitting = true; $('submit-render').disabled = true; $('create-fields').disabled = true; $('create-error').textContent = '';
    if (state.renderFingerprint !== fingerprint) { state.renderKey = newRequestKey(); state.renderFingerprint = fingerprint; }
    const submitLabel = $('submit-render').querySelector('span'); submitLabel.textContent = 'Queuing…';
    try {
      const quotedCredits = state.quote.credits;
      const result = await post('/api/projects', body, { 'Idempotency-Key': state.renderKey });
      state.renderKey = ''; state.renderFingerprint = ''; $('create-dialog').close(); $('create-form').reset();
      $('reel-pacing-mode').value = state.videoCapabilities?.default_pacing_mode || 'exact'; scheduleQuote();
      notify('Reel queued. ' + count(result.cost ?? result.credits ?? quotedCredits) + ' credits reserved.');
      openPanel('jobs'); await refresh(true);
    } catch (error) { $('create-error').textContent = error.message; }
    finally { state.submitting = false; $('create-fields').disabled = false; submitLabel.textContent = 'Queue render'; $('submit-render').disabled = !state.quote || state.quoteBody !== JSON.stringify(renderBody()) || number(account().available) !== null && state.quote.credits > Number(account().available); }
  });
  function openPreview(project) {
    if (!/^[a-f0-9]{32}$/.test(project.id)) { notify('This project has an invalid video reference.', true); return; }
    const base = '/projects/' + encodeURIComponent(project.id) + '/';
    renderTiming('preview-timing',V.measuredDisplay(project));
    renderTiming('preview-visual-sync',V.visualSyncDisplay(project));
    setText('preview-title', project.title || 'Untitled reel'); $('preview-video').src = base + 'video.mp4'; $('preview-download').href = base + 'video.mp4'; $('preview-captions').href = base + 'captions.srt'; $('preview-dialog').showModal();
  }
  $('preview-dialog').addEventListener('close', () => { $('preview-video').pause(); $('preview-video').removeAttribute('src'); $('preview-video').load(); });
  $('preview-video').addEventListener('error', () => { if ($('preview-dialog').open && $('preview-video').hasAttribute('src')) notify('The preview could not be loaded. Try downloading the MP4.', true); });

  async function refresh(force = false) {
    if (state.refreshBusy || document.hidden && !force) return;
    state.refreshBusy = true; $('refresh').disabled = true;
    try {
      const data = await api('/api/overview'); if (!data || !data.billing || !Array.isArray(data.projects)) throw new Error('Workspace data is incomplete. Please try refreshing.');
      const firstLoad = !state.overview; state.overview = data; renderOverview(data);
      if (M && (firstLoad || force)) {
        try { setText('model-route-summary',M.describe(M.route(await api('/api/models/route')))); }
        catch (error) { setText('model-route-summary','Saved model status is unavailable. Open Model Connections to refresh.'); }
      }
      $('load-error').hidden = true; $('connection').className = 'connection connected'; setText('connection-text', 'Workspace connected');
      const timezone = data.capabilities?.timezone || 'Asia/Dhaka';
      let updateTime;
      try { updateTime = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: timezone }); }
      catch (_) { updateTime = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Dhaka' }); }
      setText('last-updated', 'Updated ' + updateTime + ' · ' + timezone);
      if (firstLoad) openPanel(location.hash.slice(1) || 'overview', false);
      if ($('create-dialog').open) {
        setText('quote-balance', count(account().available) + ' credits available');
        if (state.quote) $('submit-render').disabled = state.submitting || !state.quoteRenderBody || state.quoteBody !== JSON.stringify(renderBody()) || number(account().available) !== null && state.quote.credits > Number(account().available);
      }
    } catch (error) {
      $('load-error').hidden = false; $('load-error').textContent = error.message + (state.overview ? ' Showing the last successful update.' : ' Open Account security to verify your email, or Team & workspaces to select an accessible workspace.');
      $('connection').className = 'connection error'; setText('connection-text', 'Connection unavailable');
      if (!state.overview) { $('recent-projects').replaceChildren(emptyState('Your workspace is unavailable.', 'Use Refresh to reconnect. Your projects and credits have not been changed.')); }
    } finally { state.refreshBusy = false; $('refresh').disabled = false; }
  }
  $('refresh').addEventListener('click', () => refresh(true));
  $('logout').addEventListener('click', async () => { $('logout').disabled = true; try { await post('/auth/logout', {}); location.assign('/'); } catch (error) { notify(error.message, true); $('logout').disabled = false; } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  setInterval(() => refresh(), 5000);
  refresh();
})();
