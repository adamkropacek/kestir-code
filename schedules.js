(() => {
'use strict';
const mounts = new WeakMap();
const localHost = window.kestirWindows ? 'This PC' : 'This Mac';
function node(tag, cls, text) {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text != null) item.textContent = text;
  return item;
}
const note = text => node('div', 'x-note', text);
function button(label, action, cls='x-link') {
  const item = node('button', cls, label);
  item.type = 'button';
  item.onclick = action;
  return item;
}
function select(items) {
  const el = node('select');
  for (const [id,label] of items) el.append(new Option(label,id));
  return el;
}
function field(name, input) {
  const label = node('label', '', name);
  input.setAttribute('aria-label',name);
  label.append(input);
  return label;
}
const stamp = time => new Date(time).toLocaleString('en-GB', {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
const agent = key => key==='claude' ? 'Claude' : 'Codex';
const state = {done:'Completed', running:'Running', queued:'Queued', error:'Failed', stopped:'Stopped',
  interrupted:'Interrupted', busy:'Skipped (busy)', missed:'Skipped (asleep)'};
function cadence(loop) {
  if (loop.kind==='daily') return 'Daily at '+loop.at;
  return loop.kind==='interval' ? 'Every '+loop.minutes+' min' : 'Manual';
}

function mount(parent, app, refresh) {
  if (mounts.has(parent) && parent.querySelector('.local-schedules')) return mounts.get(parent)();
  const style = node('style');
  style.textContent = `
  #panel-content .local-schedules form {margin:5px 4px 12px}
  #panel-content .local-schedules label {display:block;font-size:12px;color:var(--dim);margin:9px 0}
  #panel-content .local-schedules :is(input,textarea,select) {display:block;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:7px;padding:7px 8px;width:100%;margin-top:4px;font-size:13px}
  #panel-content .local-schedules textarea {min-height:84px;resize:vertical;line-height:1.45}
  #panel-content .local-schedules .ls-primary {background:var(--ink);color:var(--bg);padding:7px 12px}
  #panel-content .local-schedules button:disabled {opacity:.55}
  #panel-content .local-schedules .ls-head {margin-right:auto;min-width:0}
  #panel-content .local-schedules .ls-prompt {white-space:pre-wrap;max-height:150px;overflow:auto;user-select:text}
  #panel-content .local-schedules .ls-filter {flex:1;min-width:100px;margin:0}
  #panel-content .local-schedules .ls-order {width:auto;margin:0}
  #panel-content .local-schedules .ls-row {justify-content:space-between;align-items:flex-start}
  #panel-content .local-schedules .ls-row small {flex:none;text-align:right;white-space:pre-line}
  `;
  const root=node('div','local-schedules'), bar=node('div','x-cluster'), draft=node('div');
  const message=node('div','x-err'), list=node('div'), history=node('details'), results=node('div');
  message.setAttribute('role','alert');
  const create=button('New loop', edit, 'ls-primary');
  bar.append(node('strong','ls-head',localHost),create);
  const filters=node('div','x-cluster'), query=node('input','ls-filter');
  query.type='search'; query.placeholder='Search loops'; query.setAttribute('aria-label',window.kestirWindows?'Search PC loops':'Search Mac loops');
  const sort=select([['next','Next run'],['name','Name']]);
  sort.className='ls-order'; sort.setAttribute('aria-label',window.kestirWindows?'Sort PC loops by':'Sort Mac loops by');
  filters.append(query,sort);
  const errors=button('Errors',()=>{onlyErrors=!onlyErrors; drawRuns()});
  history.append(node('summary','','Recent runs'),errors,results);
  root.append(style,bar,draft,message,filters,list,history);
  parent.replaceChildren(root);

  let data={loops:[],runs:[]}, working=false, version=0, onlyErrors=false, confirming=null;
  let folders=[], machine=localHost, timer, loadFailed=false;
  function showError(err) {message.textContent=err.message || 'Could not load loops.'}
  function edit() {
    if (working) return;
    create.hidden=true;
    const id=crypto.randomUUID(), form=node('form'), name=node('input'), prompt=node('textarea');
    name.required=prompt.required=true; name.maxLength=120; prompt.maxLength=32000;
    const folder=select(folders.map(w=>[w.id,w.id==='default' ? 'Default workspace' : w.path]));
    if (folders.some(w=>w.id===app.workspace)) folder.value=app.workspace;
    const provider=select([['codex','Codex'],['claude','Claude']]);
    const kind=select([['manual','Manual'],['interval','Interval'],['daily','Daily']]);
    const minutes=node('input'), at=node('input');
    minutes.type='number'; minutes.min='1'; minutes.max='525600'; minutes.value='60';
    at.type='time'; at.value='09:00';
    const every=field('Every (minutes)',minutes), time=field('Time on '+(window.kestirWindows?'this PC':'this Mac'),at);
    const save=node('button','ls-primary','Save loop'), buttons=node('div','x-cluster');
    save.type='submit';
    buttons.append(save,button('Cancel',()=>{if(!working) reset()}));
    function reset() {draft.replaceChildren(); create.hidden=false; message.textContent=''; create.focus()}
    form.append(field('Name',name),field('Folder',folder),field('Agent',provider),field('Prompt',prompt),
      field('Schedule',kind),every,time,note('Each run starts a new read-only chat. Scheduled runs require this app to be open and idle.'),buttons);
    kind.onchange=()=>{
      every.hidden=minutes.disabled=kind.value!=='interval';
      time.hidden=at.disabled=kind.value!=='daily';
      minutes.required=!minutes.disabled; at.required=!at.disabled;
      save.textContent=kind.value==='manual' ? 'Save loop' : 'Save and enable';
    };
    kind.onchange();
    form.onsubmit=async e=>{
      e.preventDefault();
      if (working) return;
      const body={action:'create',id,name:name.value.trim(),prompt:prompt.value.trim(),provider:provider.value,
        workspace_id:folder.value,kind:kind.value,minutes:minutes.disabled ? null : minutes.valueAsNumber,at:at.disabled ? null : at.value};
      for (const item of form.elements) item.disabled=true;
      if (await change(body)) reset();
      else {for (const item of form.elements) item.disabled=false; kind.onchange()}
    };
    draft.replaceChildren(form); name.focus();
  }
  function drawRuns() {
    const bad=run=>['error','interrupted'].includes(run.status);
    errors.hidden=!data.runs.some(bad);
    if(errors.hidden) onlyErrors=false;
    errors.setAttribute('aria-pressed',String(onlyErrors));
    errors.textContent=onlyErrors ? 'Show all' : 'Errors';
    results.replaceChildren();
    if (!data.runs.length) results.append(note('No runs yet.'));
    for (const run of data.runs) {
      if (onlyErrors && !bad(run)) continue;
      const row=run.chat_id ? button(run.name,()=>{
        if (matchMedia('(max-width:1060px)').matches) document.getElementById('close-panel')?.click();
        app.openChat(run.chat_id);
      },'x-row ls-row') : node('div','x-row ls-row',run.name);
      row.append(node('small','',(state[run.status] || run.status)+'\n'+stamp(run.stamp)));
      results.append(row);
    }
  }
  function draw() {
    const q=query.value.trim().toLowerCase();
    const expanded=new Set(Array.from(list.querySelectorAll('details[open]'),el=>el.dataset.id));
    const rows=data.loops.filter(item=>(item.name+' '+localHost+' '+machine).toLowerCase().includes(q));
    if (sort.value==='name') rows.sort((a,b)=>a.name.localeCompare(b.name));
    filters.hidden=!data.loops.length;
    list.replaceChildren();
    if (!rows.length) list.append(note(q ? 'No matching loops.' : 'Create a loop to run a prompt on '+(window.kestirWindows?'this PC':'this Mac')+'.'));
    for (const item of rows) {
      const row=node('div','x-loop'), line=node('div','x-cluster'), details=node('details');
      details.dataset.id=item.id; details.open=expanded.has(item.id);
      const w=folders.find(w=>w.id===item.workspace_id);
      line.append(node('strong','',item.name),node('span','small',item.enabled ? cadence(item) : 'Paused'));
      const location=agent(item.provider)+' · '+(w?.name || 'Unavailable folder');
      details.append(node('summary','',location),note(w?.path || 'Choose a registered folder.'),node('div','x-note ls-prompt',item.prompt));
      row.append(line,details);
      if (item.next_run) row.append(note('Next run '+stamp(item.next_run)));
      if (!item.enabled) row.append(note(cadence(item)));
      const actions=node('div','x-cluster');
      if (confirming?.id===item.id) {
        row.append(note('Start a new read-only chat with '+agent(item.provider)+' now?'));
        actions.append(button('Confirm run',async()=>{
          if (await change(confirming)) {history.open=true; app.reload?.()}
        },'ls-primary'),button('Cancel',()=>{if(!working){confirming=null;draw()}}));
      } else {
        actions.append(button('Run now',()=>{
          if (working) return;
          confirming={action:'run',id:item.id,request_id:crypto.randomUUID(),confirmed:true}; draw();
          list.querySelector('.ls-primary')?.focus();
        }),button(item.enabled?'Pause':'Resume',()=>change({action:item.enabled?'pause':'resume',id:item.id})));
      }
      row.append(actions); list.append(row);
    }
    drawRuns();
  }
  query.oninput=sort.onchange=draw;
  function poll() {
    clearTimeout(timer);
    timer=setTimeout(()=>{
      if (!root.isConnected) return;
      if (document.hidden || working || confirming || list.contains(document.activeElement)) {poll(); return}
      load();
    },data.runs.some(r=>['queued','running'].includes(r.status)) ? 2500 : 30000);
  }
  async function change(body) {
    if (working || !body) return false;
    working=true; ++version; message.textContent='';
    for (const control of list.querySelectorAll('button')) control.disabled=true;
    try {
      data=await app.api('schedules',body);
      confirming=null; draw(); refresh?.();
      return true;
    } catch (error) {showError(error); return false}
    finally {
      working=false;
      for (const control of list.querySelectorAll('button')) control.disabled=false;
      poll();
    }
  }
  async function load() {
    if (working) return;
    const ticket=++version;
    try {
      const [snapshot,work]=await Promise.all([app.api('schedules'),app.api('workspaces')]);
      if (ticket!==version) return;
      data=snapshot; folders=work.workspaces; machine=work.machine_label || localHost;
      if (loadFailed) {message.textContent=''; loadFailed=false}
      create.disabled=!folders.length; draw();
    } catch (error) {if (ticket===version) {loadFailed=true; showError(error)}}
    finally {if (ticket===version) poll()}
  }
  create.disabled=true;
  mounts.set(parent,load);
  return load();
}
window.kestirSchedules={mount,count:async app=>(await app.api('schedules')).active};
})();
