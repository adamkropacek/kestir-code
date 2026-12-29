// Desktop only. The server owns credentials, profile isolation and routing.
(() => {
'use strict';
if (!desktop) return;
const app=window.kestir;
const formats={chat:'Chat Completions',messages:'Messages',responses:'Responses'};
const style=node('style');
style.textContent=`
#account-manage {margin-right:auto; padding-inline:5px; color:var(--accent)}
#accounts {width:min(664px,100vw - 28px); padding:22px 24px; max-height:calc(100dvh - 32px); overflow:auto;
  overscroll-behavior:contain; font-size:13px; font-variant-numeric:tabular-nums; background:var(--panel-bg,var(--bg))}
#accounts[data-form] {width:min(456px,100vw - 28px)}
#accounts h2 {margin:0; font-size:20px; font-weight:600; letter-spacing:-.4px; outline:0}
#accounts .account-head,#accounts .account-actions {display:flex; align-items:center; gap:4px; flex-wrap:wrap}
#accounts .account-head {gap:8px; margin-bottom:10px}
#accounts .account-head h2 {margin-right:auto}
#accounts .account-head .icon {padding:0; margin-right:-6px}
#accounts .account-head .icon svg {width:18px;height:18px}
#accounts p {margin:6px 0 14px; overflow-wrap:anywhere; line-height:1.45}
#accounts .account-feedback:empty {display:none}
#accounts .account-feedback {color:var(--ink); margin:10px 0}
#accounts .account-intro {max-width:54ch}
#accounts .account-actions {justify-content:flex-end}
#accounts .login-check,#accounts .account-actions button.use-account {background:var(--hover); color:var(--ink)}
#accounts .login-check:hover,#accounts .account-actions button.use-account:hover {background:var(--selection)}
#accounts .account-actions button:not(.primary,.use-account,.account-remove) {color:var(--dim)}
#accounts .account-actions button:enabled:hover {color:var(--ink)}
#accounts .account-actions .primary:enabled:hover {color:var(--bg)}
#accounts .account-actions .account-remove {color:var(--dim)}
#accounts .account-actions .account-remove:enabled:hover {color:var(--error)}
#accounts .account-title {display:flex; align-items:baseline; gap:4px 10px; flex-wrap:wrap}
#accounts .account-title .account-state {margin:0; color:var(--dim)}
#accounts .account-title .selected {color:var(--ink)}
#accounts .account-title .selected::before {content:"✓"; margin-right:4px}
#accounts .login-profile {display:flex; gap:10px; align-items:center; font-size:15px; font-weight:550; margin:20px 0 12px; overflow-wrap:anywhere}
#accounts .login-profile svg {width:22px; height:22px}
#accounts .login-status {display:flex; align-items:center; gap:9px; color:var(--dim); min-height:20px; margin:16px 0}
#accounts .login-status[data-wait]::before {content:""; width:12px; height:12px; flex:none; border:1.5px solid var(--line); border-top-color:var(--ink); border-radius:50%}
@media (prefers-reduced-motion:no-preference) {
  #accounts .login-status[data-wait]::before {animation:account-spin .85s linear infinite}
}
@keyframes account-spin {to {transform:rotate(1turn)}}
#accounts .buttons {flex-wrap:wrap}
#accounts .buttons button {min-height:34px}
#accounts[data-form] .account-head {margin-bottom:20px}
#accounts[data-form] label {margin-bottom:16px}
#accounts input:focus-visible,#accounts select:focus-visible {outline:1px solid var(--dim);outline-offset:-1px}
:root[data-pointer] #accounts :is(input,select):focus-visible {outline:none; border-color:var(--dim)}
#accounts .account-feedback[role=alert],#accounts .account-remove {color:var(--error)}
#accounts .account-row {display:grid; grid-template-columns:20px minmax(130px,1fr) fit-content(59%); gap:8px 10px; align-items:center;
  border-top:1px solid var(--line); padding:16px 0}
#accounts .account-row:last-child {padding-bottom:0}
#accounts .account-row>svg {align-self:start; margin-top:1px; width:19px; height:19px}
#accounts .account-title {font-weight:600; font-size:14px; line-height:19px; overflow-wrap:anywhere}
#accounts .account-state {font-size:12px; font-weight:500; color:var(--dim); margin-left:9px}

#accounts small {display:block; font-size:12px; line-height:17px; color:var(--dim); overflow-wrap:anywhere}
#accounts .account-actions button {padding:6px 8px; font-size:12px; min-height:30px}
#accounts button:disabled {opacity:.55}
#accounts .account-usage {grid-column:2/-1; display:grid; grid-template-columns:repeat(auto-fit,minmax(min(158px,100%),1fr)); gap:10px 22px}
#accounts .account-period {display:flex; flex-wrap:wrap; justify-content:space-between; gap:3px 6px; font-size:12px}
#accounts .quota-track {margin:5px 0; height:4px}
#accounts .at-limit .quota-track::before {background:var(--error)}
#accounts .at-limit .account-period {color:var(--error)}
#accounts .account-row[data-disabled] .account-title {color:var(--dim)}
#accounts label {font-weight:500; color:var(--ink); margin:0 0 11px}
#accounts input,#accounts select {display:block; border:1px solid var(--line); background:var(--bg); width:100%;
  margin:4px 0 0; border-radius:8px; padding:8px 10px; min-height:36px; font-weight:400; font-size:14px}
#accounts select {appearance:auto}
#accounts form small {margin-top:5px; font-weight:400}
#accounts form p {font-size:12px}
#ollama-targets {display:flex; gap:3px; padding:3px; background:var(--hover); border-radius:10px}
#ollama-targets button {flex:1; min-height:34px; padding:5px; gap:6px; color:var(--dim)}
#ollama-targets button[aria-pressed=true] {background:var(--panel-bg,var(--bg)); color:var(--ink); box-shadow:0 1px 3px #0001}
#accounts .ollama-toolbar {display:flex; align-items:center; gap:8px; margin:12px -8px 6px 0}
#accounts #ollama-status {margin:0 auto 0 0; color:var(--dim)}
#accounts #ollama-refresh {font-size:12px; padding:7px 8px}
#accounts .ollama-model {width:100%; min-height:44px; padding:10px 8px; font-size:14px; text-align:left}
#accounts .ollama-model span {flex:1; overflow-wrap:anywhere; font-weight:500}
#accounts .ollama-model small {white-space:nowrap}
#accounts .ollama-model svg {color:var(--dim); width:14px; height:14px; transform:rotate(-90deg)}
#accounts .ollama-model[aria-current=true] svg {transform:none; color:var(--accent)}
#ollama-models {border-top:1px solid var(--line); padding-top:5px}
#ollama-models:empty {display:none}
#accounts .ollama-hint {margin:12px 0 0; color:var(--dim); font-size:12px}
@media (max-width:560px) {
  #accounts {padding:16px}
  #accounts .account-head {gap:2px}
  #accounts .account-head h2 {font-size:18px}
  #accounts:not([data-form]) .account-head {display:grid; grid-template-columns:1fr auto auto; row-gap:6px}
  #accounts:not([data-form]) .account-head h2 {grid-column:1/3}
  #accounts:not([data-form]) .account-head .icon {grid-area:1/3}
  #accounts:not([data-form]) .account-head button:nth-child(2) {justify-self:start; margin-left:-8px}
  #accounts:not([data-form]) .account-head .primary {grid-column:2/4}
  #accounts .account-head button {padding:7px 8px}
  #accounts .account-row {grid-template-columns:18px minmax(0,1fr); gap:8px}
  #accounts .account-actions {grid-area:2/2; margin-left:-8px; justify-content:flex-start}
  #accounts .account-usage {grid-template-columns:1fr}
}`;
document.head.append(style);
const panel=node('dialog'), title=node('h2'), head=node('div','account-head');
const feedback=node('p','account-feedback'), body=node('div');
panel.id='accounts';title.id='accounts-title';title.tabIndex=-1;
panel.setAttribute('aria-labelledby',title.id);
panel.append(head,body);
document.body.append(panel);
let pending=false, state, signingIn, revision=0, recovery;
function rememberSelection(result) {
  selectedAccounts=Object.fromEntries(result.accounts.filter(a=>a.selected && a.provider!=='custom')
    .map(a=>[a.provider,a.name]));
}
function stopLogin() {
  clearTimeout(signingIn?.timer);
  signingIn=null;
}
function loginPage(account,activate,alreadySignedIn) {
  const {name,provider,id}=account;
  show('Sign in to '+modelName(provider));
  const attempt=signingIn={until:Date.now()+180000};
  const profile=node('div','login-profile');
  profile.append(icon(provider),node('span','',name));
  const info=node('p','',alreadySignedIn ?
    'Finish signing in, then return here to check this account.' :
    'Finish signing in through your browser. If it didn’t open, follow the link in the terminal window.');
  const progress=node('p','login-status');
  progress.setAttribute('role','status');
  const controls=node('div','buttons');
  const check=button(alreadySignedIn?'Check account':'Check now',()=>verify(true),alreadySignedIn?'primary':'login-check');
  controls.append(button('Back to accounts',()=>{list();checkAccounts(true)}),check);
  body.replaceChildren(profile,info,progress,feedback,controls);
  const current=()=>panel.open && signingIn===attempt;
  function wait(text) {
    progress.textContent=text;
    const auto=Date.now()<attempt.until;
    progress.toggleAttribute('data-wait',auto);
    if (auto) attempt.timer=setTimeout(()=>verify(false),2500);
    else progress.textContent='Automatic checks paused. Choose Check now when you finish.';
  }
  async function verify(manual) {
    if (!current() || check.disabled) return;
    clearTimeout(attempt.timer);
    check.disabled=true;
    progress.toggleAttribute('data-wait',true);
    progress.textContent='Checking this account…';
    say();
    try {
      const result=await app.api('accounts',{action:'verify',id});
      if (!current()) return;
      const row=result.accounts.find(a=>a.id===id && a.provider===provider);
      if (!row?.enabled) throw new Error();
      state=result;
      const access=row.access?.state;
      if (row.ready && ['local','live'].includes(access)) {
        stopLogin();
        if (activate && !row.selected) {
          list('',row);
          return request({action:'select',id});
        }
        rememberSelection(result);
        list(row.selected?name+' is selected for new '+modelName(provider)+' messages.':
          'Signed in to '+name+'. Choose Use this account to switch.',row);
        app.loadModels();
        loadUsage(true);
        return;
      }
      if (['inactive','missing','api'].includes(access)) {
        progress.removeAttribute('data-wait');
        progress.textContent=accountAccess(provider,access).detail;
      } else if (access==='unknown') {
        wait('Couldn’t verify this account yet. Retrying…');
      } else {
        wait(manual?'Still waiting for sign-in. We’ll check again automatically.':'Waiting for sign-in…');
      }
    } catch {
      if (current()) {
        progress.removeAttribute('data-wait');
        progress.textContent='Couldn’t check this account. Try again or return to Accounts.';
      }
    } finally {check.disabled=false}
  }
  // An existing CLI login may still be visible until the new browser flow finishes.
  if (!alreadySignedIn) {
    attempt.check=()=>verify(false);
    wait('Waiting for sign-in. We’ll check automatically.');
  }
}
window.addEventListener('focus',()=>signingIn?.check?.());
function button(label,fn,cls='') {
  const b=node('button',cls,label);
  b.type='button'; b.onclick=fn;
  return b;
}
const close=button('',()=>panel.close(),'icon');
close.setAttribute('aria-label','Close accounts');close.append(icon('close'));
const manage=button('Manage accounts',()=>{
  $('account-details').close();
  app.openAccounts();
});
manage.id='account-manage';
manage.hidden=true;
$('account-close').before(manage);
app.startup.then(()=>{manage.hidden=!accountsEnabled});
function say(message='',error=false) {
  feedback.setAttribute('role',error?'alert':'status');
  feedback.textContent=message;
}
function show(caption,...buttons) {
  stopLogin();
  title.textContent=caption;
  head.replaceChildren(title,...buttons,close);
  body.replaceChildren(feedback);
  say();
  panel.toggleAttribute('data-form',!buttons.length);
  if (!panel.open) panel.showModal();
  panel.scrollTop=0;
  title.focus({preventScroll:true});
}
function clearKey() {
  const key=$('account-key');
  if (key) key.value='';
}
panel.oncancel=event=>{if (pending) event.preventDefault()};
panel.onclose=()=>{if (!panel.open) {stopLogin();clearKey();body.replaceChildren()}};
window.addEventListener('pagehide',clearKey);
let nextCheck=0, nextCatalog=0, checking=false, knownModels;
const notice=button('',()=>{notice.hidden=true;app.openAccounts()});
notice.hidden=true;
notice.setAttribute('aria-live','polite');
notice.style.cssText='position:fixed;bottom:72px;right:16px;z-index:99;max-width:min(360px,90vw);white-space:normal;background:var(--bg);border:1px solid var(--line);padding:10px';
document.body.append(notice);
const limits=a=>Object.entries(a).filter(([k,v])=>v && (['session','weekly','other'].includes(k)||/^(model|limit):/.test(k)));
function observe(result,catalog) {
  const messages=[], now=Date.now();
  nextCheck=now+300000;
  for (const a of result.accounts) {
    if (!a.enabled || !a.ready) continue;
    for (const [,v] of limits(a)) {
      if (v.resetAtMs>now) nextCheck=Math.min(nextCheck,v.resetAtMs);
    }
  }
  const ids=new Set([...macModels,...claudeModels].map(m=>m.id));
  if (knownModels) for (const id of ids) if (!knownModels.has(id)) messages.push('New model · '+id);
  knownModels=ids;
  if (catalog) nextCatalog=now+21600000;
  if (messages.length) {
    notice.textContent=messages.slice(0,3).join(' / ');
    notice.hidden=false;
  }
}
async function checkAccounts(force=false) {
  if (!accountsEnabled || checking || pending || signingIn || (!force && Date.now()<nextCheck)) return;
  const ticket=revision;
  checking=true;
  const catalog=force || Date.now()>=nextCatalog;
  try {
    const result=await app.api('accounts',{action:catalog?'catalog':'sync'});
    if (pending || ticket!==revision || signingIn) return;
    rememberSelection(result);
    await app.loadModels();
    if (pending || ticket!==revision || signingIn) return;
    observe(result,catalog);
    loadUsage(true);
    if (!pending && panel.open && title.textContent==='Accounts and models') {
      state=result;
      for (const a of result.accounts) {
        const row=[...body.querySelectorAll('.account-row')].find(r=>r.dataset.account===a.id);
        if (row && (!row.contains(document.activeElement) || force))
          row.replaceWith(accountRow(a));
      }
    }
  } catch {nextCheck=Date.now()+60000}
  finally {checking=false}
}
app.startup.then(()=>checkAccounts());
setInterval(()=>{
  if (!document.hidden) checkAccounts();
  if (panel.open) for (const t of body.querySelectorAll('time[data-reset]')) {
    const ms=Number(t.dataset.reset)-Date.now();
    t.textContent=ms>0?resetDate.format(Number(t.dataset.reset))+' · '+remaining(ms):'Awaiting new reading';
  }
},10000);
document.addEventListener('visibilitychange',()=>{if (!document.hidden) checkAccounts()});

function showWindow(account,key,label) {
  const area=node('div'), head=node('div','account-period'), now=Date.now();
  const limit=account[key], reset=limit?.resetAtMs, pct=limit?.usedPct;
  const value=used(limit,0,Infinity,now);
  head.append(node('span','',label),node('span','',value==='-'?'Usage unknown':value+' used · '+ +(100-pct).toFixed(1)+'% left'));
  const detail=node('small','','Reset time unavailable');
  if (Number.isFinite(reset) && reset>now && reset<=8640000000000000) {
    const time=node('time','',resetDate.format(reset));
    time.dateTime=new Date(reset).toISOString();
    time.dataset.reset=reset;
    time.textContent+=' · '+remaining(reset-now);
    time.title=remaining(reset-now);
    detail.replaceChildren('Resets ',time);
  }
  if (value!=='-' && pct>=100) area.className='at-limit';
  const observed=limit?.observedAtMs ?? account.observedAtMs;
  if (limit && Number.isFinite(observed) && observed>0 && observed<=now)
    detail.append(node('small','','Measured '+measuredDate(observed)));
  area.append(head,usageBar(account.name+' '+label,value,pct),detail);
  return area;
}
function newChat(model) {
  if (!customModels.some(m=>m.id===model)) return say('Refresh accounts to check this model.',true);
  panel.close();
  // Leave the active draft and its attachments alone.
  app.openChat(null,true,null,'~new:'+crypto.randomUUID());
  changeSettings({provider:'custom',machine:'mac',model});
}
function modelSize(bytes) {
  if (!Number.isFinite(bytes) || bytes<=0) return 'Size unknown';
  const unit=Math.min(4,Math.floor(Math.log10(bytes)/3));
  return Number((bytes/1000**unit).toFixed(1))+' '+['B','KB','MB','GB','TB'][unit];
}
app.openOllama=(source='composer')=>{
  if (!accountsEnabled || !ollamaTargets.length || pending) return;
  const fresh=source==='guide', slot=app.slot;
  show('Ollama models');
  const targets=node('div'), toolbar=node('div','ollama-toolbar'), status=node('p'), models=node('div');
  const refresh=button('Refresh',()=>scan(target));
  targets.id='ollama-targets';
  targets.setAttribute('role','group');
  targets.setAttribute('aria-label','Run Ollama on');
  refresh.id='ollama-refresh';
  status.id='ollama-status';
  status.setAttribute('role','status');
  models.id='ollama-models';
  toolbar.append(status,refresh);
  const hint=node('p','ollama-hint');
  body.append(targets,toolbar,models,hint);
  if (source==='accounts') {
    const back=node('div','buttons');
    back.append(button('Back to accounts',()=>list()));
    body.append(back);
  }
  let target, generation=0;
  for (const id of ollamaTargets) {
    const tab=button(id==='pc'?'Windows PC':'This computer',()=>{if (target!==id) scan(id)});
    tab.dataset.ollamaTarget=id;
    tab.prepend(icon(hostSymbol(id)));
    targets.append(tab);
  }
  targets.hidden=targets.childElementCount===1;
  function choose(model) {
    if (!customModels.some(m=>m.id===model.id && m.ollama===target)) {
      say('This model is no longer available. Choose Refresh.',true);
      return;
    }
    if (fresh) app.openChat(null,true,null,'~new:'+crypto.randomUUID());
    else if (slot!==app.slot || provider.disabled) {
      say('The current chat changed or is busy. Reopen Ollama to choose a model.',true);
      return;
    }
    if (!chooseProvider('custom',model.id)) return say('Wait for your draft to load, then try again.',true);
    panel.close();
    input.focus();
  }
  async function scan(id,action='list') {
    target=id;
    const ticket=++generation, pc=id==='pc', device=pc?'the Windows PC':'this computer';
    const current=()=>panel.open && status.isConnected && ticket===generation;
    for (const tab of targets.children) tab.setAttribute('aria-pressed',String(tab.dataset.ollamaTarget===id));
    refresh.disabled=true;
    say();
    status.textContent=action==='start'?'Starting Ollama…':'Checking '+device+'…';
    models.replaceChildren();
    hint.textContent=pc?'Chat history and attachments go to the PC over SSH. No API key needed.':
      'Models run on this computer. No API key needed.';
    try {
      const result=await app.api('ollama',{target:id,action});
      if (!current()) return;
      if (result.target!==id || !Array.isArray(result.models) || !Array.isArray(result.custom)) throw new Error();
      customModels=result.custom;
      update();
      if (result.state==='stopped') {
        status.textContent='Ollama is stopped on '+device+'.';
        const start=button('Start Ollama',()=>scan(id,'start'),'primary');
        start.id='ollama-start';
        models.append(start);
      } else if (result.state==='offline') {
        status.textContent=pc?'Windows PC offline. Check its power and SSH connection, then choose Refresh.':
          'Cannot reach Ollama. Open it on this computer, then choose Refresh.';
      } else if (result.state==='missing') {
        status.textContent='Install and open Ollama on '+device+', then choose Refresh.';
      } else if (result.state==='ready') {
        const available=result.models.filter(m=>m.ollama===id);
        status.textContent=available.length ? (fresh?'Choose a model for a new chat':'Choose a model for this chat') :
          'No local models found. Download a chat model in Ollama on '+device+', then choose Refresh.';
        const selected=fresh?null:currentSettings().model;
        for (const m of available) {
          const row=button('',()=>choose(m),'ollama-model');
          row.dataset.ollamaModel=m.id;
          row.setAttribute('aria-current',String(m.id===selected));
          row.append(node('span','',m.model),node('small','',modelSize(m.size)),icon(m.id===selected?'ollama-check':'down'));
          models.append(row);
        }
      } else throw new Error();
    } catch {
      if (current()) status.textContent='Could not check Ollama on '+device+'. Open Ollama there, then choose Refresh.';
    } finally {
      if (current()) refresh.disabled=false;
    }
  }
  // An SSH check is only made after the user explicitly selects the PC.
  scan('mac');
};
function accountRow(account) {
  const {name,id,enabled,ready,selected,provider:key}=account, api=key==='custom';
  const row=node('section','account-row'), identity=node('div'), label=node('div','account-title',name);
  row.dataset.account=id;
  row.toggleAttribute('data-disabled',!enabled);
  const full=['session','weekly','other'].some(k=>account[k]?.usedPct===100);
  const access=account.access || {};
  const reason=accountAccess(key,access.state==='inactive' && access.plan==='free'?'free':access.state);
  const status=!enabled?'Disabled':!ready?reason?.label || 'Sign-in needed':full?'At limit':
    api?'Configured':reason?.label || 'Signed in';
  if (selected && enabled && ready) label.append(node('span','account-state selected','Selected'));
  const subtitle=api ? account.model+' · '+formats[account.protocol]+' · '+account.url :
    (key==='claude'?'Claude Code':'Codex')+' · '+status;
  const detail=node('small','',subtitle);
  if (reason) detail.title=reason.detail;
  identity.append(label,detail);
  if (api) identity.append(node('small','',enabled?'Separately billed API':'Disabled'));
  else if (enabled && reason && !['local','signed_out'].includes(access.state)) {
    identity.append(node('small','',reason.detail));
  }
  const actions=node('div','account-actions');
  if (enabled && ready && !selected)
    actions.append(button('Use this account',()=>request({action:'select',id}),'use-account'));
  if (!api && enabled) {
    if (access.state==='missing') actions.append(button('Set up',()=>{panel.close();app.openGuide()}));
    else actions.append(button(ready?'Sign in again':'Sign in',()=>request({action:'login',id}),ready?'':'primary'));
    if (!ready || access.state==='unknown') actions.append(button('Check',()=>request({action:'verify',id})));
  } else if (api) {
    if (selected && enabled && ready) actions.append(button('New chat',()=>newChat(account.model_id)));
    actions.append(button('Add key',()=>addForm(account)));
  }
  actions.append(button(enabled?'Disable':'Enable',()=>request({action:'enable',id,enabled:!enabled})));
  if (!account.default) actions.append(button('Remove',()=>confirmRemove(account),'account-remove'));
  const meters=node('div','account-usage');
  if (enabled && ready) {
    for (const [period,label] of [['session','Session'],['weekly','Weekly'],['other','Other limit']]) {
      if (account[period]) meters.append(showWindow(account,period,label));
    }
    for (const [k] of limits(account)) if (/^(model|limit):/.test(k))
      meters.append(showWindow(account,k,limitName(k)));
    if (api && !meters.childElementCount) meters.append(node('small','','This API has not reported its limits.'));
  }
  row.append(icon(key),identity,actions);
  if (meters.childElementCount) row.append(meters);
  return row;
}
function list(message='',recent) {
  show('Accounts and models',button('Refresh',()=>checkAccounts(true)),button('Add account',()=>addForm(),'primary'));
  if (recovery && !message) {
    const affected=state?.accounts.find(a=>a.id===(recovery.failed || recovery.provider));
    if (affected) {
      recent=affected;
      message='Check '+affected.name+' or select another '+modelName(affected.provider)+' account for new messages.';
    }
  }
  if (!message) body.append(node('p','account-intro','Selected accounts are used for new messages. Queued messages keep their original account.'));
  const groups=new Map();
  for (const account of [recent,...(state?.accounts || []).filter(a=>a!==recent)]) {
    if (!account) continue;
    const group=account.model_id || account.provider;
    if (!groups.has(group)) groups.set(group,[]);
    groups.get(group).push(account);
  }
  for (const rows of groups.values()) {
    for (const row of rows) body.append(accountRow(row));
  }
  if (ollamaTargets.length) {
    const row=node('section','account-row'), identity=node('div'), actions=node('div','account-actions');
    identity.append(node('div','account-title','Local models'),node('small','','Use an installed model without an API key.'));
    actions.append(button('Ollama…',()=>app.openOllama('accounts')));
    row.append(icon('ollama'),identity,actions);
    body.append(row);
  }
  say(message);
}
function confirmRemove(account) {
  show('Remove '+account.name+'?');
  const controls=node('div','buttons');
  controls.append(button('Cancel',()=>list()),button('Remove account',()=>request({action:'remove',id:account.id}),'primary'));
  body.append(node('p','',account.provider==='custom' ?
    'This disconnects the API account. Other accounts for the same model stay connected.' :
    'This disconnects the CLI profile from the app. Its files stay on this computer.'),controls);
}
function addForm(existing,initial=recovery?.provider || currentSettings().provider) {
  show(existing?'Add another API key':'Add account');
  const form=node('form'), options=node('div');
  form.autocomplete='off';
  function field(parent,id,label,choices) {
    const wrap=node('label','',label), control=node(choices?'select':'input');
    control.id='account-'+id;
    control.required=true;
    if (choices) {
      for (const [value,name] of Object.entries(choices)) control.add(new Option(name,value));
    } else {
      control.autocomplete='off';control.spellcheck=false;control.autocapitalize='none';
    }
    wrap.append(control);parent.append(wrap);
    return control;
  }
  const type=field(form,'type','Provider',{codex:'Codex',claude:'Claude Code',kimi:'Kimi (Moonshot AI)',custom:'Custom API'});
  type.value=['codex','claude','custom','kimi'].includes(initial)?initial:'codex';
  const name=field(form,'name','Account name');
  name.placeholder='For example, Personal or Work';
  name.maxLength=64;
  const protocol=field(options,'protocol','API format',formats);
  const endpoint=field(options,'url','Base URL');
  endpoint.type='url';endpoint.maxLength=1024;endpoint.placeholder='https://api.example.com/v1';
  const model=field(options,'model','Model ID');
  const key=field(options,'key','API key');
  model.maxLength=256;key.maxLength=2048;
  key.type='password';key.autocomplete='new-password';
  key.after(node('small','','Optional for localhost. Use a separate account for each key.'));
  const explanation=node('p');
  const actions=node('div','buttons'), submit=node('button','primary');
  actions.append(button('Cancel',()=>{clearKey();if (state) list(); else panel.close()}),submit);
  form.append(options,explanation,feedback,actions);
  body.append(form);
  function localEndpoint() {
    try {return ['localhost','127.0.0.1','[::1]'].includes(new URL(endpoint.value).hostname)}
    catch {return false}
  }
  endpoint.oninput=()=>{clearKey();key.required=!localEndpoint()};
  function selectProvider() {
    const kimi=type.value==='kimi', api=kimi || type.value==='custom';
    options.hidden=!api;
    for (const control of options.querySelectorAll('input,select')) control.disabled=!api;
    clearKey();
    protocol.value=existing?.protocol || 'chat';
    endpoint.value=existing?.url || (kimi?'https://api.moonshot.ai/v1':'');
    key.required=!localEndpoint();
    model.value=existing?.model || (kimi?'kimi-k3.1-pro':'');
    submit.textContent=api?'Add account':'Sign in and use';
    explanation.textContent=api ?
      'Chat history and attachments go to this endpoint. Choose a key in Accounts.' :
      'After sign-in, new '+modelName(type.value)+' messages will use this account. Queued messages won’t change.';
    say();
  }
  if (existing) {type.value='custom';type.disabled=true}
  type.onchange=selectProvider;
  selectProvider();
  form.onsubmit=event=>{
    event.preventDefault();
    if (pending) return;
    if (!name.value.trim()) {say('Enter an account name.',true);name.focus();return}
    const data={action:'add',name:name.value.trim(),provider:options.hidden?type.value:'custom'};
    if (!options.hidden) {
      if (!model.value.trim()) {say('Enter a model ID.',true);model.focus();return}
      if (!localEndpoint() && !key.value.trim()) {say('Enter an API key.',true);key.focus();return}
      Object.assign(data,{protocol:protocol.value,url:endpoint.value.trim(),model:model.value.trim(),key:key.value.trim()});
    }
    request(data);
  };
  name.focus();
}
async function request(payload) {
  if (pending || !accountsEnabled) return;
  pending=true;
  revision++;
  const fields=[...panel.querySelectorAll('input:enabled,select:enabled,button:enabled')];
  for (const field of fields) field.disabled=true;
  say(payload?'Updating account…':'Checking accounts…');
  const {action,provider,id}=payload || {};
  const prior=state?.accounts.find(a=>a.id===id);
  clearKey();
  try {
    const result=await app.api('accounts',payload);
    if (!Array.isArray(result.accounts) || !Array.isArray(result.custom)) throw new Error();
    state=result;
    rememberSelection(result);
    customModels=state.custom;
    accountNames=Object.fromEntries(state.accounts.map(a=>[a.id,a.name]));
    update();
    if (payload) {loadUsage(true);nextCatalog=nextCheck=0}
    if (!panel.open) return;
    const added=action==='add' && state.accounts.find(a=>a.provider===provider && a.name===payload.name);
    const target=added || state.accounts.find(a=>a.id===id);
    if (action==='login' || (action==='add' && provider!=='custom')) {
      if (!target) throw new Error();
      loginPage(target,action==='add',!!prior?.ready);
      return;
    }
    let status='';
    if (action==='verify') {
      status=target?.ready && ['local','live'].includes(target.access?.state)?
        (target.selected?'Signed in.':'Signed in. Choose Use this account to switch.') :
        'Sign-in not confirmed. Check this account again after signing in.';
    } else if (action==='add') status='Account added. Choose New chat to use the model.';
    else if (action==='select' && target?.selected) {
      status=target.name+' is selected for new '+modelName(target.provider)+' messages.';
      recovery=null;
    }
    const recent=added?.model_id ? state.accounts.find(a=>a.model_id===added.model_id && a.selected) || added : target;
    list(status,recent);
  } catch (issue) {
    // Account errors are fixed messages from the local service. Never echo the submitted key.
    const message=issue.status && !(payload?.key && issue.message.includes(payload.key)) ? issue.message :
      'Could not update accounts. Check your connection and try again.';
    if (panel.open) say(message,true);
  } finally {
    pending=false;
    for (const field of fields) field.disabled=false;
    if (payload && !signingIn) checkAccounts(true);
  }
}
app.openAccounts=view=>{
  if (!accountsEnabled || pending) return;
  state=null;
  recovery=view?.provider?view:null;
  if (view==='add') addForm(null,'kimi');
  else {list();request().then(()=>checkAccounts())}
};
})();
