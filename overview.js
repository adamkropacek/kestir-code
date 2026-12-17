// Desktop conversation overview. Nothing is sent to a provider by this view.
'use strict';
window.kestirOverview = function({app,el,svg,button,get,stamp,jumpTo,localHost,agents,machineLabel,
                                   localFolder,openPanel,showOutput}) {
const skin=el('style');
skin.textContent=`
#show-overview {border-radius:50%;width:32px;height:32px}
#show-overview[aria-expanded=true] {background:var(--selection);color:var(--ink)}
#show-overview svg {width:19px;height:19px}
#work-overview,#output-menu {
  --surface:#fff; --edge:#00000018; --rule:#00000017; --muted:#636363; --over:#f1f1f1;
  background:var(--surface); color:var(--ink); font-size:13px; line-height:18px;
  position:fixed; z-index:12; border:1px solid var(--edge); border-radius:17px;
  box-shadow:0 6px 26px #00000014,0 1px 5px #00000008;
  overflow:auto; overscroll-behavior:contain; scrollbar-width:thin;
}
:root[data-theme=dark] :is(#work-overview,#output-menu) {
  --surface:#2c2c2c; --edge:#ffffff12; --rule:#ffffff18; --muted:#b6b6b6; --over:#414141;
  box-shadow:0 8px 26px #0002;
}
#work-overview {width:min(310px,100vw - 16px); padding:0 19px}
#work-overview section {padding:10px 0 9px}
#work-overview section+section {border-top:1px solid var(--rule)}
#work-overview h3 {display:flex; align-items:center; justify-content:space-between; margin:0 0 3px;
  font:inherit; font-weight:400; color:var(--muted); min-height:26px; gap:5px}
#work-overview button,#work-overview summary,#output-menu button {border-radius:8px; text-align:left; font:inherit}
#work-overview :is(button:enabled,summary):hover,#output-menu button:hover,
#work-overview #new-output[aria-expanded=true] {background:var(--over); color:var(--ink)}
#work-overview .ov-row,#work-overview summary,#work-overview .ov-note,#work-overview .ov-more {
  display:flex; align-items:center; min-height:30px; gap:12px; width:calc(100% + 16px); margin-inline:-8px;
  padding:4px 8px; justify-content:flex-start; overflow-wrap:anywhere;
}
#work-overview .ov-note,#work-overview .ov-more,#work-overview #create-output,#work-overview #overview-agents {color:var(--muted)}
#work-overview .ov-note {font-size:12px; line-height:17px}
#work-overview .ov-more {min-height:24px; padding-block:2px}
#work-overview #overview-agents {gap:6px; flex-wrap:wrap}
#overview-agents .agent-mark {width:15px; height:15px; stroke:var(--surface)}
#overview-agents .agent-mark+span {margin-left:1px}
#work-overview .ov-heading {gap:6px; margin-left:-7px; padding:4px 7px; color:inherit}
#work-overview .ov-heading svg {width:13px; height:13px; transition:transform .12s}
#work-overview .ov-heading[aria-expanded=false] svg {transform:rotate(-90deg)}
#new-output {width:26px; height:26px; margin-right:-7px; color:var(--muted)}
#new-output svg {width:19px; height:19px}
#work-overview summary {list-style:none; cursor:pointer}
#work-overview summary::-webkit-details-marker {display:none}
#work-overview .ov-command {white-space:nowrap; overflow:hidden; min-width:0; flex:1; text-align:left}
#work-overview .ov-command.clipped {mask-image:linear-gradient(to right,#000 calc(100% - 24px),transparent)}
#work-overview [open] summary {background:var(--over)}
#work-overview [open] .ov-command {white-space:pre-wrap; overflow-wrap:anywhere; mask-image:none;
  user-select:text; -webkit-user-select:text}
#work-overview .ov-terminal {position:relative; flex:none; height:18px; width:18px; display:grid; place-items:center}
#work-overview .ov-terminal svg {width:17px;height:17px}
#work-overview [data-state=running] .ov-terminal::after,
#work-overview [data-state=error] .ov-terminal::after {
  content:""; position:absolute; bottom:-1px; right:-1px; border-radius:8px; background:var(--mac-mark);
  width:6px; height:6px; box-shadow:0 0 0 1.5px var(--surface)
}
#work-overview [data-state=error] .ov-terminal::after {background:var(--error)}
#work-overview [data-state=unknown] .ov-terminal,#work-overview [data-state=stopped] .ov-terminal {color:var(--muted)}
#work-overview .ov-live {color:var(--mac-mark); font-size:12px; white-space:nowrap; font-variant-numeric:tabular-nums}
#work-overview .ov-info {padding:7px 0 8px 29px; font-size:12px; color:var(--muted); overflow-wrap:anywhere}
#work-overview .ov-info button {margin:3px 0 0 -7px; padding:3px 7px; gap:3px; color:var(--ink)}
#work-overview .ov-info svg {width:12px; height:12px}
#work-overview .ov-file {gap:9px}
#overview-device svg {color:var(--mac-mark)}
#overview-device[data-machine=pc] svg {color:#b76832}
:root[data-theme=dark] #overview-device[data-machine=pc] svg {color:#e6a16e}
#overview-device[data-machine=server] svg {color:var(--cloud-mark)}
#output-menu {z-index:13; width:min(190px,100vw - 24px); padding:6px; border-radius:15px}
:root[data-theme=dark] #output-menu {border-color:#ffffff26; box-shadow:0 8px 28px #0003}
#output-menu button {min-height:30px; width:100%; justify-content:flex-start; padding:5px 9px; gap:7px}
#output-menu svg,#work-overview .ov-file svg {width:16px; height:16px}
#output-editor {width:min(466px,100vw - 24px); max-height:calc(100dvh - 24px); overflow:auto; padding:22px}
#output-editor h2 {display:flex; align-items:center; gap:9px; font-size:17px; font-weight:550}
#output-editor h2 svg {width:20px; height:20px}
#output-editor :is(input,textarea) {width:100%; margin-top:7px; background:var(--soft); border:1px solid var(--line);
  padding:10px 12px; border-radius:10px; font-size:14px; color:var(--ink); display:block}
#output-editor textarea {min-height:68px; height:clamp(90px,22dvh,230px); resize:vertical; line-height:1.55}
#output-editor .ov-hint {font-size:12px; color:var(--dim); margin:12px 0 0; overflow-wrap:anywhere}
#output-editor .ov-hint span {display:inline-block; max-width:100%; vertical-align:bottom}
#output-editor .ov-hint:empty {display:none}
#output-editor .ov-error {margin:10px 0 0; color:var(--error); font-size:13px}
#output-editor .ov-label {display:flex; align-items:center; justify-content:space-between; min-height:24px}
#output-editor .ov-label label {margin:0}
#output-editor .ov-label button {padding:3px 7px; margin-right:-7px; font-weight:450; color:var(--ink); font-size:12px}
#output-editor label {margin-bottom:13px}
#output-editor .buttons button {padding:8px 15px; border-radius:18px}
@media (pointer:coarse) {
  #work-overview :is(.ov-row,summary,.ov-more),#output-menu button {min-height:39px}
  #new-output {width:34px; height:34px}
}
@media (prefers-reduced-motion:reduce) {
  #work-overview .ov-heading svg {transition:none}
}
`;
document.head.append(skin);

const shapes={
  overview:'M8.5 6.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8.5 17.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M13 6.5h8.5M13 17.5h8.5',
  command:'M6 2.5h12A3.5 3.5 0 0 1 21.5 6v12a3.5 3.5 0 0 1-3.5 3.5H6A3.5 3.5 0 0 1 2.5 18V6A3.5 3.5 0 0 1 6 2.5Zm1 7 3 3-3 3m6 0h3.5',
  page:'M7 2.5h10a3.5 3.5 0 0 1 3.5 3.5v12a3.5 3.5 0 0 1-3.5 3.5H7A3.5 3.5 0 0 1 3.5 18V6A3.5 3.5 0 0 1 7 2.5ZM8.5 10h7m-7 4h4',
  document:'M7 2.5h7.5L20 8v10a3.5 3.5 0 0 1-3.5 3.5H7a3.5 3.5 0 0 1-3.5-3.5V6A3.5 3.5 0 0 1 7 2.5Zm7 0v4a2 2 0 0 0 2 2h4M8 12h4m-4 4h8',
  presentation:'M5 3h14M5 6.5h14A3.5 3.5 0 0 1 22.5 10v7A3.5 3.5 0 0 1 19 20.5H5A3.5 3.5 0 0 1 1.5 17v-7A3.5 3.5 0 0 1 5 6.5Z',
  spreadsheet:'M5.5 3h13A3.5 3.5 0 0 1 22 6.5v11a3.5 3.5 0 0 1-3.5 3.5h-13A3.5 3.5 0 0 1 2 17.5v-11A3.5 3.5 0 0 1 5.5 3ZM2 10h20M9 3v18',
  site:'M4 2h5v9H2V4a2 2 0 0 1 2-2Zm11 0h5a2 2 0 0 1 2 2v3h-7ZM2 16h7v6H4a2 2 0 0 1-2-2Zm13-4h7v8a2 2 0 0 1-2 2h-7Z'
};
const formats={
  page:['.md','Write a page in Markdown.'],
  document:['.docx','Write or paste the document text.'],
  presentation:['.pptx','Separate slides with a blank line. The title goes on the first slide.'],
  spreadsheet:['.xlsx','Paste cells from a spreadsheet. Tabs separate columns.'],
  site:['.html','Write the page text. This site stays on your computer.']
};
function icon(kind) {
  const shape=svg('file');
  shape.firstChild.setAttribute('d',shapes[kind]);
  return shape;
}
function make(tag,id,text) {
  const node=el(tag,'',text);
  node.id=id;
  return node;
}
function action(id,label,fn,cls='ov-row',glyph) {
  const b=button(label,fn,glyph,cls);
  b.id=id;
  return b;
}
function toggle(b,on) {b.setAttribute('aria-expanded',String(on))}
const launch=action('show-overview','Outputs and background processes',()=>box.hidden ? show() : hide(true),'icon');
launch.append(icon('overview'));
launch.setAttribute('aria-haspopup','dialog');
launch.setAttribute('aria-controls','work-overview');
toggle(launch,false);
get('quick-new').before(launch);
const box=make('div','work-overview'), menu=make('div','output-menu');
box.setAttribute('role','dialog');
box.setAttribute('aria-label','Conversation overview');
menu.setAttribute('role','menu');
menu.setAttribute('aria-label','Create an output');
menu.hidden=box.hidden=true;
document.body.append(box,menu);
function group(id,label) {
  const section=make('section',id), heading=el('h3','',label);
  section.append(heading);
  box.append(section);
  return [section,heading];
}
const [outputSection,outputHeading]=group('overview-outputs','');
const create=action('new-output','Create an output',event=>choices(event.currentTarget),'icon','add');
const allOutputs=action('toggle-outputs','Outputs',()=>{
  outputList.hidden=!outputList.hidden;
  toggle(allOutputs,!outputList.hidden);
},'ov-heading');
const outputList=make('div','output-list');
allOutputs.append(svg('down'));
allOutputs.setAttribute('aria-controls',outputList.id);
toggle(allOutputs,true);
outputHeading.append(allOutputs,create);
outputSection.append(outputList);
const emptyCreate=action('create-output','Create an output',event=>choices(event.currentTarget));
for (const b of [create,emptyCreate]) {
  b.setAttribute('aria-haspopup','menu');
  b.setAttribute('aria-controls',menu.id);
  toggle(b,false);
}
const [agentSection]=group('overview-agent-group','Subagents');
const agentButton=action('overview-agents','Open Subagents',()=>goPanel('agents'));
agentSection.append(agentButton);
const [processSection,processHeading]=group('overview-process-group','Background processes');
const running=el('span','ov-live'), processList=make('div','overview-processes');
processHeading.append(running);
const more=action('more-processes','Show more',()=>{
  expanded=!expanded;
  renderProcesses();
  const firstExtra=processList.children[6]?.querySelector('summary');
  if (expanded && firstExtra) firstExtra.focus({preventScroll:true});
  (firstExtra || more).scrollIntoView({block:'nearest'});
},'ov-more');
more.setAttribute('aria-controls',processList.id);
processSection.append(processList,more);
const [deviceSection,deviceHeading]=group('overview-device-group','Device');
const device=action('overview-device','Choose computer',()=>goPanel('machine'));
deviceSection.append(device);

let generation=0, scope, processTimer, expanded=false, rows=[], menuSource=null, outputTicket=0;
function goPanel(name) {
  hide(true);
  openPanel(name,launch);
}
function refreshAgents() {
  if (box.hidden) return;
  const {icons,text}=agents();
  agentButton.replaceChildren(...icons,el('span','',text));
  agentButton.setAttribute('aria-label','Open Subagents, '+text);
  agentButton.title='Open Subagents';
}
const machineName=kind=>kind==='server' ? app.serverName :
  kind==='pc' ? app.pcInfo?.machine_label || 'PC' : machineLabel() || localHost;
function refreshDevice() {
  if (box.hidden) return;
  const target=app.chat?.active_machine || app.machine;
  const local=target==='mac', name=machineName(target);
  deviceHeading.textContent=local?'Local device':'Remote device';
  device.dataset.machine=local && window.kestirWindows ? 'pc' : target;
  const mark=svg('file'), use=document.createElementNS(mark.namespaceURI,'use');
  use.setAttribute('href',target==='server' ? '#cloud' : device.dataset.machine==='pc' ? '#windows-pc' : '#pc');
  mark.replaceChildren(use);
  device.replaceChildren(mark,el('span','truncate',name));
  device.title=name+' · Choose computer';
  device.setAttribute('aria-label',device.title);
}
function position() {
  if (box.hidden) return;
  const rect=launch.getBoundingClientRect();
  const top=Math.max(8,Math.min(innerHeight-100,Math.round(rect.bottom+9)));
  box.style.top=top+'px';
  box.style.right=Math.max(8,Math.round(innerWidth-rect.right-36))+'px';
  box.style.maxHeight=Math.max(80,innerHeight-top-9)+'px';
  if (box.getBoundingClientRect().left<8) box.style.right='8px';
  if (!menu.hidden) {
    const a=create.getBoundingClientRect();
    menu.style.maxHeight=Math.max(72,innerHeight-20)+'px';
    menu.style.top=Math.max(10,Math.min(Math.round(a.bottom+4),innerHeight-menu.offsetHeight-10))+'px';
    menu.style.right=Math.max(10,Math.min(Math.round(innerWidth-a.right),innerWidth-menu.offsetWidth-10))+'px';
  }
}
function hideMenu(focus=false) {
  if (menu.hidden) return;
  menu.hidden=true;
  toggle(create,false); toggle(emptyCreate,false);
  if (focus) (menuSource?.isConnected ? menuSource : create).focus({preventScroll:true});
  menuSource=null;
}
function hide(focus=false) {
  if (box.hidden) return;
  hideMenu();
  generation++;
  clearTimeout(processTimer);
  box.hidden=true;
  toggle(launch,false);
  if (focus) launch.focus({preventScroll:true});
}
function choices(source) {
  if (!menu.hidden) {hideMenu(true); return}
  menuSource=source;
  menu.hidden=false;
  toggle(create,true);
  toggle(emptyCreate,source===emptyCreate);
  position();
  menu.firstChild.focus({preventScroll:true});
}
for (const kind of Object.keys(formats)) {
  const item=button('Create '+kind,()=>edit(kind),null,'ov-option');
  item.prepend(icon(kind));
  item.dataset.kind=kind;
  item.setAttribute('role','menuitem');
  item.tabIndex=-1;
  menu.append(item);
}
menu.addEventListener('keydown',event=>{
  const n=menu.childElementCount, i=Array.from(menu.children).indexOf(document.activeElement);
  if (event.key==='Tab') {event.preventDefault(); hideMenu(true);return}
  const index={ArrowUp:(i+n-1)%n, ArrowDown:(i+1)%n, Home:0, End:n-1}[event.key];
  if (Number.isInteger(index)) {event.preventDefault(); menu.children[index].focus()}
});
window.kestirDismissOverview=()=>{
  if (dialog.open && busy) return true;
  if (box.hidden) return false;
  if (!menu.hidden) hideMenu(true); else hide(true);
  return true;
};
document.addEventListener('pointerdown',event=>{
  const t=event.target;
  if (box.hidden || launch.contains(t) || menu.contains(t)) return;
  if (!box.contains(t)) hide();
  else if (!create.contains(t) && !emptyCreate.contains(t)) hideMenu();
},true);
document.addEventListener('focusin',event=>{
  if (!box.hidden && ![launch,menu,box].some(root=>root.contains(event.target))) hide();
});
document.addEventListener('kestir:navigate',()=>hide());
document.addEventListener('kestir:sidebar',()=>hide());
document.addEventListener('kestir:agents',refreshAgents);
document.addEventListener('kestir:remote',refreshDevice);
window.addEventListener('resize',position);
new ResizeObserver(position).observe(get('main'));
box.addEventListener('scroll',()=>{if (!menu.hidden) position()});

const stateLabels={running:'Running',done:'Completed',error:'Failed',stopped:'Stopped',unknown:'Outcome unavailable'};
const note=text=>el('div','ov-note',text);
function processItem(row) {
  const d=el('details'), summary=el('summary'), mark=el('span','ov-terminal');
  d.dataset.process=row.id;
  d.dataset.state=row.status;
  const fallback=row.title==='Run command' ? 'Shell · '+stamp(row.created_at) : row.title;
  const text=row.command || [fallback,row.target].filter(Boolean).join(' ') || 'Shell';
  const label=stateLabels[row.status] || stateLabels.unknown;
  mark.append(icon('command'));
  summary.append(mark,el('span','ov-command',text));
  summary.title=label+' · '+text;
  summary.setAttribute('aria-label',summary.title);
  const info=el('div','ov-info');
  const facts=[label,machineName(row.machine)];
  if (Number.isInteger(row.exit_code)) facts.push('Exit '+row.exit_code);
  if (!row.completion_only && row.finished_at) {
    const ms=Math.max(0,row.finished_at-row.created_at);
    facts.push(ms<1000 ? ms+' ms' : Math.round(ms/100)/10+' s');
  }
  info.append(el('div','',facts.join(' · ')),el('div','',stamp(row.created_at)));
  if (!row.command) info.append(el('div','','Command preview unavailable.'));
  info.append(button('View message',()=>{
    const cid=app.active;
    hide(true);
    jumpTo(cid,row.request_id);
  },'right','ov-jump'));
  d.append(summary,info);
  return d;
}
function renderProcesses(updating=false) {
  const scroll=box.scrollTop;
  const live=rows.filter(r=>r.status==='running').length;
  running.textContent=live ? live+' running' : '';
  const open=new Set(Array.from(processList.querySelectorAll('details[open]'),d=>d.dataset.process));
  // A long-running command can finish below the fold while its details are being read.
  if (updating && !expanded && open.size && rows.slice(6).some(row=>open.has(row.id))) expanded=true;
  const shown=expanded ? rows : rows.slice(0,6);
  const focus=document.activeElement, selected=focus.closest('details')?.dataset.process;
  const list=shown.map(row=>{
    const d=processItem(row);
    d.open=open.has(row.id);
    return d;
  });
  processList.replaceChildren(...list);
  if (!rows.length) processList.append(note('No recent commands in this chat.'));
  for (const command of processList.querySelectorAll('.ov-command'))
    command.classList.toggle('clipped',command.scrollWidth>command.clientWidth);
  more.hidden=rows.length<=6;
  toggle(more,expanded);
  const label=more.hidden?'Show more':expanded?'Show less':'Show '+(rows.length-6)+' more';
  more.lastChild.textContent=more.title=label;
  more.setAttribute('aria-label',label);
  const d=list.find(node=>node.dataset.process===selected);
  if (selected) (d?.querySelector(focus.matches('summary')?'summary':'button') ||
    (!more.hidden?more:create)).focus({preventScroll:true});
  box.scrollTop=scroll;
}
let processKey='', inFlight=false;
const valid=ticket=>ticket===generation && !box.hidden;
async function syncProcesses() {
  clearTimeout(processTimer);
  if (box.hidden || document.hidden || !app.active || inFlight) return;
  const ticket=generation, cid=app.active;
  inFlight=true;
  let retry=false;
  try {
    const data=await app.api('processes/'+encodeURIComponent(cid));
    if (!valid(ticket) || cid!==app.active) return;
    const next=data.processes||[], key=JSON.stringify(next);
    if (key!==processKey) {
      rows=next;
      processKey=key;
      renderProcesses(true);
    }
  } catch {
    if (!valid(ticket)) return;
    retry=true;
    processKey='';
    running.textContent='';
    more.hidden=true;
    processList.replaceChildren(button('Retry loading processes',syncProcesses,'refresh','ov-row'));
  } finally {
    if (valid(ticket)) {
      inFlight=false;
      if (!document.hidden && (app.chat?.status==='running' || rows.some(r=>r.status==='running') || retry))
        processTimer=setTimeout(syncProcesses,retry ? 4000 : 1100);
    }
  }
}
function drawOutputs(items,createdId) {
  const fragment=document.createDocumentFragment();
  for (const item of items) {
    const name=item.path.split('/').at(-1);
    const row=button(name,()=>{
      if (!localFolder(item.workspace_id)) {loadOutputs();return}
      hide(true);
      showOutput(item,launch);
    },null,'ov-row ov-file');
    row.dataset.kind=item.kind;
    row.title=item.path;
    row.prepend(icon(item.kind));
    fragment.append(row);
  }
  outputList.replaceChildren(items.length?fragment:emptyCreate);
  if (createdId) {
    const index=items.findIndex(o=>o.id===createdId);
    if (index>=0) outputList.children[index].focus({preventScroll:true});
  }
}
async function loadOutputs(created) {
  const ticket=++outputTicket;
  try {
    const result=await app.api('outputs',{...scope,action:'list'});
    if (box.hidden || ticket!==outputTicket) return;
    drawOutputs(result.outputs||[],created?.id);
  } catch {
    if (box.hidden || ticket!==outputTicket) return;
    if (created) drawOutputs([created],created.id);
    else outputList.replaceChildren(emptyCreate);
    outputList.append(button('Retry loading outputs',()=>loadOutputs(),'refresh','ov-row'));
  }
}
function show(created) {
  generation++;
  inFlight=false;
  box.hidden=false;
  box.scrollTop=0;
  toggle(launch,true);
  scope=app.outputScope;
  outputList.hidden=false;
  toggle(allOutputs,true);
  if (created) drawOutputs([created],created.id);
  else outputList.replaceChildren(emptyCreate);
  expanded=false;
  processKey='';
  rows=[];
  more.hidden=true;
  running.textContent='';
  processList.replaceChildren(note(app.active?'Loading…':'No recent commands.'));
  refreshAgents();
  refreshDevice();
  position();
  if (!created) create.focus({preventScroll:true});
  loadOutputs(created);
  syncProcesses();
}
function changed() {
  if (box.hidden) return;
  if (JSON.stringify(app.outputScope)!==JSON.stringify(scope)) {hide(true);return}
  refreshDevice();
  syncProcesses();
}
document.addEventListener('kestir:chat',changed);
document.addEventListener('kestir:workspace',changed);
document.addEventListener('visibilitychange',()=>{
  if (document.hidden) clearTimeout(processTimer);
  else if (!box.hidden) {changed(); loadOutputs()}
});

// This editor never touches the chat composer. Each submission keeps its ID across a lost response.
const dialog=make('dialog','output-editor'), form=el('form'), caption=make('h2','output-caption');
dialog.setAttribute('aria-labelledby',caption.id);
dialog.append(form);
document.body.append(dialog);
const title=make('input','output-title'), content=make('textarea','output-content');
title.required=true;
title.maxLength=120;
title.autocomplete='off';
title.autofocus=true;
content.maxLength=200000;
const titleLabel=el('label','','Title'), copyLabel=el('label','','Content (optional)');
titleLabel.htmlFor=title.id;
titleLabel.append(title);
copyLabel.htmlFor=content.id;
const copyHeader=el('div','ov-label');
function asText(markdown) {
  const parsed=el('div');
  window.kestirMarkdown(parsed,markdown);
  for (const br of parsed.querySelectorAll('br')) br.replaceWith('\n');
  for (const block of parsed.querySelectorAll('.md-code')) block.replaceWith(block.querySelector('pre').textContent);
  for (const row of parsed.querySelectorAll('tr')) row.replaceWith(Array.from(row.cells,c=>c.textContent).join('\t')+'\n');
  for (const list of parsed.querySelectorAll('ol,ul')) {
    let start=list.start;
    for (const li of list.children) {
      li.prepend(list.tagName==='OL' ? (start++)+'. ' : '- ');
      li.append('\n');
    }
  }
  return Array.from(parsed.childNodes,node=>node.textContent.trimEnd()).join('\n\n');
}
function lastTable(markdown) {
  const parsed=el('div');
  window.kestirMarkdown(parsed,markdown);
  const table=Array.from(parsed.querySelectorAll('table')).at(-1);
  if (!table) return '';
  const field=value=>/["\t\r\n]/.test(value)?'"'+value.replaceAll('"','""')+'"':value;
  return Array.from(table.rows,row=>Array.from(row.cells,cell=>field(cell.textContent)).join('\t')).join('\n');
}
const useReply=action('output-use-reply','Use last reply',()=>{
  content.value=['page','spreadsheet'].includes(kind) ? reply : asText(reply);
  requestId=null;
  updateEditor();
  content.focus();
  content.setSelectionRange(0,0);
  content.scrollTop=0;
},'ov-use');
copyHeader.append(copyLabel,useReply);
const destination=el('p','ov-hint'), issue=el('p','ov-error'), buttons=el('div','buttons');
issue.setAttribute('role','alert');
const cancel=action('output-cancel','Cancel',()=>dialog.close(),'ov-cancel');
const save=make('button','save-output','Create');
save.className='primary';
save.type='submit';
buttons.append(cancel,save);
form.append(caption,titleLabel,copyHeader,content,destination,issue,buttons);
let kind, editorScope, requestId, reply='', busy=false;
function updateEditor() {
  const name=title.value.trim(), ext=formats[kind][0];
  const folder=localFolder(editorScope.workspace_id);
  const file=!name || name.toLowerCase().endsWith(ext)?name:name+ext;
  const sep=window.kestirWindows?'\\':'/';
  destination.title=folder ? [folder.path,'Outputs',file].join(sep) : '';
  if (folder) {
    destination.replaceChildren(localHost+' · '+folder.name+sep+'Outputs'+sep,el('span','',file));
  } else destination.textContent='Select an available local folder before creating an output.';
  save.disabled=busy || !folder || !name;
  title.readOnly=content.readOnly=cancel.disabled=busy;
  save.textContent=busy?'Creating…':'Create';
  useReply.hidden=!reply || !!content.value || busy;
}
function edit(selected) {
  editorScope=scope;
  hide(true);
  kind=selected;
  caption.replaceChildren(icon(kind),'Create '+kind);
  title.value=content.value='';
  title.placeholder='Untitled '+kind;
  content.placeholder=formats[kind][1];
  reply=app.chat?.messages?.slice().reverse().find(item=>item.status==='done' && item.reply)?.reply || '';
  const label=kind==='spreadsheet'?'Use last table':'Use last reply';
  useReply.lastChild.textContent=useReply.title=label;
  useReply.setAttribute('aria-label',label);
  if (reply && kind==='spreadsheet' && reply.length<=content.maxLength) reply=lastTable(reply);
  if (reply.length>content.maxLength) reply='';
  issue.hidden=true;
  requestId=null;
  updateEditor();
  dialog.showModal();
  title.focus();
}
dialog.addEventListener('cancel',event=>{if (busy) event.preventDefault()});
form.addEventListener('input',()=>{
  requestId=null;
  issue.hidden=true;
  updateEditor();
});
form.onsubmit=async event=>{
  event.preventDefault();
  if (busy || save.disabled) return;
  if (JSON.stringify(editorScope)!==JSON.stringify(app.outputScope)) {
    issue.textContent='The chat or folder changed. Reopen Outputs and try again.';
    issue.hidden=false;
    return;
  }
  busy=true;
  issue.hidden=true;
  requestId ||= crypto.randomUUID();
  updateEditor();
  try {
    const {output}=await app.api('outputs',{...editorScope,action:'create',kind,title:title.value.trim(),
      content:content.value,request_id:requestId});
    dialog.close();
    if (JSON.stringify(editorScope)===JSON.stringify(app.outputScope)) show(output);
  } catch (error) {
    issue.textContent=error.status ? error.message : 'Could not confirm the save. Retry to check the same file.';
    issue.hidden=false;
  } finally {
    busy=false;
    updateEditor();
  }
};
};
