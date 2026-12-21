(() => {
  'use strict';
  const $ = id => document.getElementById(id), view = document.body.dataset.view;
  function status(text, bad = false) { $('status').textContent = text; $('status').className = 'status ' + (bad ? 'error' : 'success'); }
  async function request(path, data) {
    const response = await fetch(path, {method: data === undefined ? 'GET' : 'POST', credentials:'same-origin', cache:'no-store', headers: data === undefined ? {} : {'Content-Type':'application/json'}, body: data === undefined ? undefined : JSON.stringify(data)});
    const value = await response.json();
    if (!response.ok) { const e = new Error(value.error || 'The request could not be completed.'); e.status = response.status; throw e; }
    return value;
  }
  async function busy(form, action) {
    const buttons = [...form.querySelectorAll('button')]; buttons.forEach(b => b.disabled = true);
    try { await action(); } catch(e) { status(e.message || 'Connection failed. Please try again.', true); }
    finally { buttons.forEach(b => b.disabled = false); }
  }
  if (view === 'login') {
    let mode = 'login';
    function setMode(next) {
      mode = next; $('status').textContent = ''; const reset = mode === 'forgot';
      $('form-title').textContent = reset ? 'Reset your password' : mode === 'register' ? 'Create your account' : 'Sign in to create';
      $('form-description').textContent = reset ? 'Request a recovery link using your account email.' : mode === 'register' ? 'Start your personal studio. You can add a team later.' : 'Continue to your creative workspace.';
      $('password-field').hidden = reset; $('password').required = !reset;
      $('password').autocomplete = mode === 'register' ? 'new-password' : 'current-password';
      $('login-submit').textContent = reset ? 'Request reset link' : mode === 'register' ? 'Create account' : 'Sign in';
      $('toggle-register').textContent = mode === 'login' ? 'Create an account' : 'Back to sign in';
      $('toggle-forgot').hidden = reset;
    }
    $('toggle-register').onclick = () => setMode(mode === 'login' ? 'register' : 'login');
    $('toggle-forgot').onclick = () => setMode('forgot');
    $('login-form').onsubmit = e => {e.preventDefault(); const submittedMode = mode; busy(e.currentTarget, async () => {
      const result = await request('/auth/'+submittedMode, {email:$('email').value, password:$('password').value});
      if (submittedMode === 'forgot') { status(result.message); return; }
      location.assign(result.verification_required && !result.email_verified ? '/account.html' : '/');
    });};
  }
  if (view === 'link') {
    const reset = location.pathname.endsWith('/reset'); let token = new URLSearchParams(location.search).get('token') || '';
    history.replaceState(null, '', location.pathname);
    $('link-title').textContent = reset ? 'Choose a new password.' : 'Verify your email.';
    $('link-description').textContent = reset ? 'This will sign out all current sessions. Your new password must contain 12–128 characters.' : 'Confirm that this email address belongs to you.';
    $('new-password-field').hidden = !reset; $('new-password').required = reset;
    $('link-submit').textContent = reset ? 'Reset password' : 'Verify email';
    if (!token) {status('This link is missing its code. Open the newest link from your email.', true); $('link-submit').disabled = true;}
    $('link-form').onsubmit = e => {e.preventDefault(); busy(e.currentTarget, async () => {
      const result = await request(reset ? '/auth/reset' : '/auth/verify', {token, password:reset ? $('new-password').value : undefined});
      token = ''; $('new-password').value = ''; $('link-form').hidden = true; status(result.message);
    });};
  }
  if (view === 'account') {
    request('/api/account').then(data => {
      $('account-email').textContent = data.email; $('session-count').textContent = data.active_sessions + ' signed-in session' + (data.active_sessions === 1 ? '' : 's');
      $('verified-badge').textContent = data.email_verified ? 'Verified' : 'Verification needed'; $('verified-badge').className = 'badge '+(data.email_verified ? 'verified' : 'not_configured');
      $('resend').hidden = data.email_verified;
      $('verification-description').textContent = data.email_verified ? 'Your email is verified. You can accept team invitations sent to this address.' : data.verification_required ? 'Verify this address before you use the workspace.' : 'Verify this address to accept team invitations and secure account recovery.';
      $('mail-note').textContent = data.mail_mode === 'file' ? 'Email delivery is in development mode. The server operator can retrieve your link from the private development mailbox.' : 'Check your inbox after requesting a link. Only your newest verification link works.';
    }).catch(e => {if(e.status === 401) location.assign('/login.html'); else status(e.message, true);});
    $('resend').onclick = () => busy($('resend').parentElement, async () => status((await request('/auth/resend-verification', {})).message));
    $('change-password').onsubmit = e => {e.preventDefault(); busy(e.currentTarget, async () => {const result = await request('/auth/change-password', {current_password:$('current-password').value, password:$('new-password').value}); e.target.reset(); status(result.message); setTimeout(() => location.assign('/login.html'), 1600);});};
    $('signout').onclick = () => request('/auth/logout', {}).then(() => location.assign('/login.html')).catch(e => status(e.message,true));
  }
  if (view === 'invite') {
    const supplied = new URLSearchParams(location.search).get('token') || ''; $('invite-token').value = supplied;
    history.replaceState(null, '', location.pathname);
    $('invite-submit').disabled = true;
    request('/auth/me').then(data => { $('invite-account').textContent = data.email; $('invite-submit').disabled = !data.email_verified; if(!data.email_verified) status('Verify the invited email address, then return to this invitation.', true); }).catch(() => { $('invite-account').textContent = 'Sign in to accept this invitation.'; status('Keep your invitation link. After signing in, open it again or paste it here.'); });
    $('invite-form').onsubmit = e => {e.preventDefault(); busy(e.currentTarget, async () => {
      let token = $('invite-token').value.trim(); if (token.startsWith('http')) token = new URL(token).searchParams.get('token') || '';
      const result = await request('/api/workspaces/accept', {token});
      await request('/api/workspaces/switch', {workspace:result.id}); $('invite-token').value = ''; location.assign('/');
    });};
  }
})();
