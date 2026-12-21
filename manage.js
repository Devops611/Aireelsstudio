(() => {
  'use strict';
  const $ = id => document.getElementById(id), view = document.body.dataset.view;
  const element = (tag,text,cls) => { const e=document.createElement(tag); if(text !== undefined) e.textContent=text; if(cls) e.className=cls; return e; };
  const when = value => value ? new Date(Number(value)*1000).toLocaleString(undefined,{timeZone:'Asia/Dhaka',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})+' (Dhaka)' : 'Not recorded';
  const title = text => String(text || '').replaceAll('_',' ').replaceAll('.',' ');
  function status(text, bad=false) {$('status').textContent=text; $('status').className='status '+(bad?'error':'success');}
  async function api(path,data) {
    const r=await fetch(path,{method:data===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
    const result=await r.json(); if(!r.ok){if(r.status===401) location.assign('/login.html'); if(result.code==='verification_required') location.assign('/account.html'); throw new Error(result.error || 'Request could not be completed.');} return result;
  }
  async function action(button,fn){button.disabled=true;try{await fn();}catch(e){status(e.message,true);}finally{button.disabled=false;}}
  function blank(tbody,columns,text){const tr=element('tr'),td=element('td',text,'empty');td.colSpan=columns;tr.append(td);tbody.append(tr);}
  if(view==='team') {
    let current=null;
    async function refresh() {
      const data=await api('/api/workspaces'); current=data.current; const select=$('workspace-select');select.replaceChildren();
      for(const workspace of data.items){const option=element('option',workspace.name+' · '+title(workspace.role));option.value=workspace.id;option.selected=workspace.id===current?.id;select.append(option);}
      $('role-badge').textContent=current ? title(current.role) : 'Select workspace';
      $('workspace-description').textContent=current ? current.name+' · '+(current.kind==='team'?'Team workspace. Renders use the owner’s shared credit balance.':'Your private workspace. Only you can access its projects.') : data.selection_error || 'Choose an available workspace to continue.';
      const manage=current?.permissions.includes('members.manage');
      for(const id of ['members-card','invitations-card','audit-card']) $(id).hidden=!manage;
      $('invite-card').hidden=!manage || current?.kind!=='team';
      $('invite-role').querySelector('[value="admin"]').disabled=current?.role!=='owner';
      if(manage) await members();
    }
    async function members() {
      const data=await api('/api/workspaces/members');
      const tbody=$('members');tbody.replaceChildren();
      for(const person of data.members){
        const tr=element('tr'),actions=element('td');tr.append(element('td',person.email),element('td',title(person.role)),actions);
        const mutable=person.role!=='owner' && (current.role==='owner' || person.role!=='admin');
        if(mutable){const row=element('div',undefined,'row'),select=element('select');select.setAttribute('aria-label','Role for '+person.email);
          for(const role of current.role==='owner'?['admin','editor','viewer']:['editor','viewer']){const o=element('option',title(role));o.value=role;o.selected=role===person.role;select.append(o);}
          const save=element('button','Save');save.onclick=()=>action(save,async()=>{await api('/api/workspaces/member',{member:person.id,role:select.value});status('Member role updated.');await members();});
          const remove=element('button','Remove','danger');remove.onclick=()=>action(remove,async()=>{if(!confirm('Remove '+person.email+' from this workspace? Their access will end immediately.'))return;await api('/api/workspaces/member',{member:person.id,role:'remove'});status('Member removed.');await members();});row.append(select,save,remove);actions.append(row);
        }else actions.textContent=person.role==='owner'?'Workspace owner':'Owner managed';tbody.append(tr);
      }
      const invites=$('invitations');invites.replaceChildren();
      for(const invitation of data.invites){const tr=element('tr');tr.append(element('td',invitation.email),element('td',title(invitation.role)),element('td',title(invitation.status)),element('td',when(invitation.expires)));const cell=element('td');if(invitation.status==='pending'&&(current.role==='owner'||invitation.role!=='admin')){const revoke=element('button','Revoke');revoke.onclick=()=>action(revoke,async()=>{await api('/api/workspaces/revoke-invite',{id:invitation.id});status('Invitation revoked.');await members();});cell.append(revoke);}tr.append(cell);invites.append(tr);}if(!data.invites.length)blank(invites,5,'No invitations yet.');
      const entries=await api('/api/workspaces/audit');$('audit').replaceChildren();
      const emails=new Map(data.members.map(p=>[p.id,p.email]));for(const item of entries){const tr=element('tr');tr.append(element('td',title(item.action)),element('td',emails.get(item.actor)||item.actor.slice(0,10)+'…'),element('td',when(item.created)));$('audit').append(tr);}if(!entries.length)blank($('audit'),3,'Workspace actions will appear here.');
    }
    $('switch-workspace').onclick=()=>action($('switch-workspace'),async()=>{await api('/api/workspaces/switch',{workspace:$('workspace-select').value});location.reload();});
    $('create-workspace').onsubmit=e=>{e.preventDefault();action(e.target.querySelector('button'),async()=>{const result=await api('/api/workspaces/create',{name:$('workspace-name').value});await api('/api/workspaces/switch',{workspace:result.id});location.reload();});};
    $('invite-member').onsubmit=e=>{e.preventDefault();action(e.target.querySelector('button'),async()=>{const result=await api('/api/workspaces/invite',{email:$('invite-email').value,role:$('invite-role').value});$('invite-url').value=result.url;$('invite-result').hidden=false;status('Invitation created. Copy the link and share it with the invited person.');await members();});};
    $('copy-invite').onclick=()=>action($('copy-invite'),async()=>{try{await navigator.clipboard.writeText($('invite-url').value);status('Invitation link copied.');}catch(e){$('invite-url').focus();$('invite-url').select();status('The link is selected. Use your browser’s Copy action.');}});
    $('refresh-members').onclick=()=>action($('refresh-members'),members);
    refresh().catch(e=>status(e.message,true));
  }
  if(view==='diagnostics') {
    async function refresh(){const data=await api('/api/admin/readiness');$('local-ready').textContent=data.local_pilot_ready?'Checks passed':'Needs attention';$('production-ready').textContent=data.production_config_valid?'Configuration valid':'Needs configuration';
      $('checks').replaceChildren();
      for(const item of data.checks){const card=element('article',undefined,'check'),heading=element('div',undefined,'row spread');heading.append(element('h3',item.name||title(item.id)),element('span',title(item.status),'badge '+item.status));card.append(heading,element('p',item.detail),element('small','Scope: '+title(item.scope)),element('small',item.verified_at?'Verified: '+when(item.verified_at):'No passing verification recorded'));
        if(item.cached)card.append(element('small','Saved result · recheck after changing configuration'));
        const button=element('button','Run check');button.onclick=()=>run(button,item.id);card.append(button);$('checks').append(card);}
      $('config-findings').replaceChildren();for(const issue of data.configuration_issues||[])$('config-findings').append(element('li',issue.message));if(!data.configuration_issues?.length)$('config-findings').append(element('li','Required production settings are present. Complete external end-to-end testing before launch.'));
      $('check-history').replaceChildren();for(const run of data.last_runs||[]){const row=element('tr');row.append(element('td',title(run.probe)),element('td',when(run.checked_at)),element('td',(run.checks||[]).map(c=>c.name+': '+title(c.status)).join(' · ')));$('check-history').append(row);}if(!data.last_runs?.length)blank($('check-history'),3,'No checks have been run from this console yet.');
    }
    async function run(button,probe){return action(button,async()=>{status('Running checks. Provider reads can take a few seconds.');await api('/api/admin/readiness/run',{probe});await refresh();status('Checks completed. Review each result and its verification scope.');});}
    $('run-all').onclick=()=>run($('run-all'),'all');refresh().catch(e=>{status(e.message,true);$('run-all').disabled=true;});
  }
})();
