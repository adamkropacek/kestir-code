// Desktop-only guide. No provider, network exposure or example request starts on its own.
(() => {
'use strict';
if (location.protocol==='https:') return;
const app=window.kestir, get=id=>document.getElementById(id);
const names={codex:'Codex',claude:'Claude Code'};
const help={codex:'https://developers.openai.com/codex/cli/',claude:'https://code.claude.com/docs/en/setup'};
const styles=node('style');
styles.textContent=`
#starter {width:min(496px,calc(100vw - 28px)); max-height:calc(100dvh - 32px); padding:26px 28px 22px; background:var(--panel-bg,var(--bg)); border-color:var(--divider,var(--line)); font-size:14px; overflow:auto; overscroll-behavior:contain}
#starter::backdrop {background:#0007}
#starter h2 {margin:2px 30px 8px 0; font-size:23px; line-height:1.2; letter-spacing:-.65px; font-weight:600; outline:none}
#starter .g-close {position:absolute; right:12px; top:12px; padding:0}
#starter p {margin:6px 0 16px; line-height:1.48}
#starter button {min-height:34px}
#starter button:disabled {opacity:.65}
#starter a {color:var(--ink); text-underline-offset:3px; font-size:13px}
#starter .g-row {display:flex; align-items:center; gap:12px; padding:14px 0; border-top:1px solid var(--line); text-align:left; width:100%; min-width:0}
#starter .g-row>svg {width:23px;height:23px}
#starter .g-row>span {flex:1; min-width:0; font-size:14px; font-weight:550; line-height:20px}
#starter small {display:block; font-size:13px; line-height:18px; font-weight:400; color:var(--dim); overflow-wrap:anywhere}
#starter .g-ready small {color:var(--dim)}
#starter .g-row button:not(.primary),#starter .g-subtle {background:var(--hover); border-radius:9px}
#starter .g-options {display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
#starter .g-note + details {margin-top:14px}
#starter select {min-height:37px}
#starter .g-footer {display:flex; flex-wrap:wrap; align-items:center; gap:4px 8px; margin-top:14px}
#starter .g-footer>:first-child {margin-left:-9px; color:var(--dim)}
#starter .g-footer>:last-child:not(:first-child) {margin-left:auto}
#starter .g-note {color:var(--dim); font-size:13px; line-height:1.5; margin:4px 0 0}
#starter .g-error {color:var(--error); margin:9px 0; font-size:13px}
#starter .g-example {padding:13px 15px; border-radius:12px; background:var(--bg); border:1px solid var(--line); margin-bottom:13px; line-height:1.55}
#starter .g-example button {margin:10px 0 0 auto}
#starter details {border-block-start:1px solid var(--line); padding:11px 0; line-height:1.45}
#starter summary {cursor:pointer; font-weight:500; font-size:14px}
#starter details p {font-size:13px; margin:7px 0 1px}
#starter .g-form {display:flex; gap:10px}
#starter .g-form label:first-child {flex:1;min-width:0}
#starter .g-form label:last-child {width:90px}
#starter input,#starter select {border:1px solid var(--line); background:var(--bg); color:var(--ink); border-radius:8px; padding:9px; margin-top:5px; width:100%}
#starter progress {display:block; width:100%; height:5px; accent-color:var(--accent); margin:10px 0}
@media (max-width:460px) {
  #starter {padding:22px 18px 14px}
  #starter .g-row {gap:8px}
  #starter .g-row button {padding:7px 9px}
  #starter .g-row>svg {width:19px;height:19px}
}`;
document.head.append(styles);
const guide=node('dialog');
guide.id='starter';
guide.setAttribute('aria-labelledby','starter-title');
document.body.append(guide);
function button(label,fn,cls='') {
  const b=node('button',cls,label);
  b.type='button'; b.onclick=fn;
  return b;
}
function link(label,url) {
  const a=node('a','',label);
  a.href=a.dataset.open=url; a.target='_blank'; a.rel='noopener noreferrer';
  return a;
}
function foot(...items) {
  const f=node('div','g-footer'); f.append(...items);guide.append(f);
}
function tip(title,text) {
  const item=node('details');
  item.append(node('summary','',title),node('p','',text));guide.append(item);
}
let page='', generation=0, follow='', watch, state={}, choice='', first=false, pending='';
function stopWatching() {clearTimeout(watch);follow=''}
function show(view,title,description) {
  page=view;
  generation++;
  const h=node('h2','',title); h.id='starter-title';h.tabIndex=-1;
  const close=button('',()=>guide.close(),'icon g-close');
  close.setAttribute('aria-label','Close guide');close.append(icon('close'));
  guide.replaceChildren(h,close,node('p','',description));
  if (!guide.open) guide.showModal();
  guide.scrollTop=0;h.focus({preventScroll:true});
}
// The native close event can arrive after flushDrafts() and an immediate
// reload. Record the change of open state before the next browser task.
new MutationObserver(()=>{
  if (guide.open) return;
  generation++;
  stopWatching();
  if (first) {app.savePreference({welcomeSeen:true});first=false}
}).observe(guide,{attributes:true,attributeFilter:['open']});
function selectDefault(key) {
  defaultProvider=key;
  const d=drafts.get(null);
  if (d && !d.settings && !d.dirty && !d.text && !d.shots.length && !d.sending && !d.reading && !d.label) {
    d.provider=key;
    if (app.slot===null) update();
  }
}
function useProvider(key) {
  choice=key;
  selectDefault(key);
  app.savePreference({newChatProvider:key});
  basics();
}
const progress=node('div','g-note');
progress.setAttribute('role','status');
const rows=node('div');
function renderProviders(message='',errorKey='') {
  const focus=guide.contains(document.activeElement) && document.activeElement.dataset?.assistant;
  const keys=Object.keys(names);
  const activeKey=(choice && state[choice]?.state==='ready' && choice) || keys.find(k=>state[k]?.state==='ready') ||
    keys.find(k=>['signed_out','unknown'].includes(state[k]?.state)) || keys.find(k=>state[k]?.can_install);
  const next=state[activeKey]?.state;
  const hint=next==='unknown'?'Account verification failed. Choose Retry to check the same account.' :
    next==='ready'?'Choose an assistant to open the quick guide. You can switch below the message box.' :
    next==='signed_out'?'Choose Sign in and follow the instructions in the new window. Return here when you’re done.' :
    ollamaTargets.length?'Choose a model to open a new chat. Nothing is sent until you press Send.' :
    accountsEnabled?'Install an assistant or connect an API. Your provider’s usage limits and pricing apply.' :
    'Select Install next to the account you use. Your provider’s usage limits and pricing apply.';
  rows.replaceChildren();
  for (const [key,label] of Object.entries(names)) {
    const info=state[key], s=info?.state;
    const row=node('div','g-row'+(s==='ready'?' g-ready':''));
    const words=node('span','',label);
    const status={ready:selectedAccounts[key] || 'Signed in',disabled:'Choose an enabled account',api:'Subscription account required',inactive:'No active subscription',missing:info?.can_install?(key==='codex'?'ChatGPT account':'Claude account'):'Install separately',
      signed_out:key==='claude'?'Sign in with Claude':'Sign in with ChatGPT',unknown:'Sign-in not confirmed'};
    words.append(node('small','',info ? status[s] || 'Check your installation' : 'Checking…'));
    let action;
    if (['disabled','api','inactive'].includes(s)) {
      action=button('Manage accounts',()=>{guide.close();app.openAccounts()});
    } else if (follow===key && s!=='ready') {
      action=button('Waiting…',()=>{});
      action.disabled=true;
    } else if (s==='missing' && !info.can_install) action=link('Install guide',help[key]);
    else {
      const verb=s==='ready'?'Use '+(key==='claude'?'Claude':'Codex'):s==='missing'?'Install':s==='signed_out'?'Sign in':s==='unknown'?'Retry':'Checking…';
      action=button(pending===key?'Working…':verb,()=>s==='ready'?useProvider(key):s==='unknown'?check():run(key,s==='missing'?'install':'login'),
        key===activeKey?'primary':'');
      action.disabled=!!pending || !info;
      action.setAttribute('aria-label',verb.includes('Use ')?verb:verb+' '+label);
    }
    action.dataset.assistant=key;
    row.append(icon(key),words,action);rows.append(row);
    if (focus===key && !action.disabled) action.focus({preventScroll:true});
  }
  if (ollamaTargets.length && app.openOllama) {
    const row=node('div','g-row'), words=node('span','','Ollama');
    words.append(node('small','','Use a local model without an API key.'));
    const open=button('Choose model',()=>{guide.close();app.openOllama('guide')});
    open.dataset.assistant='ollama';
    open.disabled=!!pending || !!draftLoad;
    row.append(icon('ollama'),words,open);
    rows.append(row);
    if (focus==='ollama' && !open.disabled) open.focus({preventScroll:true});
  }
  if (accountsEnabled && app.openAccounts) {
    const row=node('div','g-row'), words=node('span','','Kimi or another API');
    words.append(node('small','','Chat only. No CLI installation needed.'));
    const add=button('Connect',()=>{guide.close();app.openAccounts('add')});
    add.disabled=!!pending;
    row.append(icon('custom'),words,add);
    rows.append(row);
  }
  progress.className=errorKey?'g-error':'g-note';
  progress.replaceChildren(document.createTextNode(message || hint));
  if (pending) progress.append(node('progress'));
  if (help[errorKey]) progress.append(' ',link('Open installation guide',help[errorKey]));
  const retryButton=get('setup-check');
  if (retryButton) retryButton.disabled=!!pending;
}
async function check(poll=false) {
  if (pending || !guide.open || page!=='providers') return;
  clearTimeout(watch);
  const ticket=++generation;
  try {
    const result=await app.api('providers');
    if (!guide.open || ticket!==generation) return;
    if (!result.codex || !result.claude) throw new Error();
    state=result;
    if (follow && state[follow].state==='ready') {
      const key=follow;
      choice=key;
      stopWatching();
      await app.loadModels();
      if (guide.open && ticket===generation) renderProviders('Signed in. Choose Use '+modelName(key)+' to continue.');
    } else {
      renderProviders(follow ? 'Finish signing in with '+names[follow]+'. We’ll check automatically.' : '');
      if (follow) {
        if (Date.now()<until) watch=setTimeout(()=>check(true),3000);
        else {stopWatching();renderProviders('When you finish signing in, choose Check again.')}
      } else if (!poll && Object.values(state).some(p=>p.state==='ready')) app.loadModels();
    }
  } catch {
    if (ticket===generation) {
      stopWatching();
      renderProviders('Couldn’t check your assistants. Choose Check again or reopen the app.','check');
    }
  }
}
let until=0;
async function run(key,action) {
  if (pending) return;
  stopWatching();
  const ticket=++generation, install=action==='install';
  pending=key;app.setupBusy=true;
  renderProviders(install?'Downloading and verifying '+names[key]+'. Keep the app open.':'Opening sign-in for '+names[key]+'…');
  try {
    await app.api('providers',{provider:key,action});
    if (ticket!==generation || !guide.open) return;
    if (!install) {follow=key;until=Date.now()+180000}
    pending='';await check();
  } catch (issue) {
    if (ticket!==generation || !guide.open) return;
    pending='';
    renderProviders(issue.status ? issue.message : 'The request was interrupted. Check again before retrying.',key);
  } finally {
    pending='';app.setupBusy=false;
    if (guide.open && ticket!==generation && page==='providers' && !follow && get('setup-check')?.disabled) check();
  }
}
function providersPage() {
  stopWatching();
  show('providers','Choose your assistant',ollamaTargets.length ?
    'You can switch assistants below the message box.' :
    'You only need one account. No server setup required.');
  guide.append(rows,progress);
  const retry=button('Check again',()=>check());retry.id='setup-check';
  foot(button('Quick guide',basics),retry);
  renderProviders(pending?'Setup is running. Keep the app open.':'');
  if (!pending) check();
}
window.addEventListener('focus',()=>{if (follow && !pending) check(true)});
const example='Make a checklist for this week. Draft on Monday, review on Wednesday, publish on Friday. Reply in chat only.';
const projectExample='Find the test command in this project. Show the file and command without running tests or changing files.';
function selectedProject() {
  if (app.machine!=='mac' || app.workspace==='default') return null;
  return sidebarFolders.find(folder=>folder.id===app.workspace && folder.name) || null;
}
function compose(sample,project=null) {
  if (draftLoad || pending) return;
  if (project && selectedProject()?.id!==project.id) return basics();
  guide.close();
  // Never apply tutorial settings to a saved conversation, unfinished draft or queued request.
  const key=choice || defaultProvider;
  const slot='~new:'+crypto.randomUUID();
  draftFor(slot).provider=key;
  if (project) draftFor(slot).settings={provider:key,machine:'mac',workspace_id:project.id,
    permission:'read-only',remote_enabled:false};
  app.openChat(null,true,null,slot);
  if (currentSettings().permission!=='read-only') changeSettings({permission:'read-only'});
  if (sample) {
    input.value=project?projectExample:example; input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  input.focus();
}
function basics() {
  stopWatching();
  const key=choice || defaultProvider;
  const ready=state[key]?.state==='ready';
  const project=selectedProject();
  show('basics','Your first chat',project?
    'This example opens in Read-only. You can review it before the assistant sees any files.':
    'Start in Read-only. You can ask questions without letting the assistant change files.');
  const sample=node('div','g-example',project?projectExample:example);
  if (project) sample.prepend(node('small','',project.name+' · Read-only · Phone control off'));
  const tryIt=button(ready?'Try this prompt':'Set up an assistant',ready?()=>compose(true,project):providersPage,'primary');
  tryIt.id='try-example';sample.append(tryIt);guide.append(sample);
  guide.append(node('p','g-note',ready?(project?'Your provider may receive project files. Review the new '+names[key]+' draft before sending.':'This opens a new '+names[key]+' draft. Review it and press Enter to send. Shift+Enter adds a line.'):'Connect Codex or Claude Code to try the example. Nothing is sent automatically.'));
  tip('Work with a project folder','Use Choose project above a new message or in the conversation title menu. Select a trusted folder. Try “Find the test command in this project. Show the file and command without running tests or changing files.” Choose Workspace write only when you want edits. Your provider may receive files and chat history.');
  tip('Send, plan or run','Type /plan before your task to review the plan first. Use /plan-run to plan and start work immediately.');
  tip('Find your work','Click a chat title to rename it. Pin a chat in the sidebar or drag it into a group. Open Files to preview a result. Open Agents to follow parallel tasks and Analytics to review usage.');
  if (!windowsLocal) {
    const phone=button('Connect phone',()=>{guide.close();app.openPhone()},'g-subtle');
    const actions=node('div','g-options');actions.append(phone);
    if (app.openConnection) {
      const advanced=node('details');
      advanced.append(node('summary','','Advanced connections'),node('p','','Run chats on a Windows PC or Linux server you already use over SSH.'),
        button('Add computer',()=>app.openConnection('server'),'g-subtle'));
      guide.append(advanced);
    }
    guide.append(actions);
  }
  const done=button(ready?'New chat':'Close guide',ready?()=>compose(false):()=>guide.close());
  foot(button('Choose assistant',providersPage),done);
  if (draftLoad || pending) {
    if (ready) {tryIt.disabled=true;done.disabled=true}
    guide.append(node('p','g-note',pending?'Finish setup before starting a chat.':'Wait for your drafts to load, then reopen Getting started.'));
  }
}
if (window.kestirCommunity && !windowsLocal) app.openConnection=(target)=>{
  stopWatching();
  show('connect','Add a computer','Optional. Use an existing SSH key and a computer you already trust. Local chats work without this step.');
  const form=node('form');
  const label=(title,field)=>{
    const wrapper=node('label','',title);
    wrapper.append(field);return wrapper;
  };
  const field=(id,example,max)=>{
    const f=node('input'); f.id=id; f.required=true; f.placeholder=example; f.maxLength=max;
    f.autocomplete='off'; f.autocapitalize='none'; f.spellcheck=false; return f;
  };
  const targetField=node('select');
  targetField.id='connect-target';
  targetField.append(new Option('Linux server','server'),new Option('Windows PC','pc'));
  targetField.value=target;
  const host=field('connect-host','server.example.com',253), user=field('connect-user','Your SSH username',64);
  const port=field('connect-port','22',5);port.value='22';port.type='number';port.min='1';port.max='65535';
  const fields=node('div','g-form');
  fields.append(label('Username',user),label('Port',port));
  const result=node('p','g-note','This checks SSH only. Sign in to your assistant on the other computer before using it.');
  result.setAttribute('role','status');
  const btn=node('button','primary','Test and save');btn.type='submit';
  const buttons=node('div','g-footer');
  buttons.append(link('SSH setup guide','https://github.com/adamkropacek/kestir-code/blob/main/REMOTES.md'),btn);
  form.append(label('Computer',targetField),label('Hostname or IPv4 address',host),fields,result,buttons);
  guide.append(form);
  form.onsubmit=async event=>{
    event.preventDefault();
    if (btn.disabled) return;
    const body={target:targetField.value,host:host.value.trim(),user:user.value.trim(),port:port.valueAsNumber};
    for (const f of form.elements) f.disabled=true;
    result.className='g-note'; result.textContent='Checking SSH…';
    try {
      const response=await app.api('connections',body);
      if (!response.saved) throw new Error();
      result.textContent='SSH verified. Quit and reopen KESTIR CODE, then choose '+(body.target==='pc'?'PC':'Server')+' below the message box.';
      btn.replaceWith(button('Done',()=>guide.close(),'primary'));
    } catch (issue) {
      result.className='g-error'; result.textContent=issue.status ? issue.message : 'Couldn’t confirm the connection. Reopen the app and check the computer list.';
      for (const f of form.elements) f.disabled=false;
    }
  };
};
app.openGuide=providersPage;
app.startup.then(([, , , prefs])=>{
  if (Object.hasOwn(names,prefs.newChatProvider)) selectDefault(prefs.newChatProvider);
  if ((!app.hasSetup && !accountsEnabled) || prefs.welcomeSeen || app.chats.length || listError || draftLoad || app.slot!==null ||
      document.querySelector('dialog[open]') || !get('extra-panel').hidden ||
      [...drafts.values()].some(d=>d.text || d.shots.length || d.sending || d.dirty || d.settings || d.label)) return;
  first=true;providersPage();
});
})();
