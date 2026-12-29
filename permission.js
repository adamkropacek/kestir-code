(() => {
'use strict';
// The paired phone keeps its platform pickers. Desktop selects remain the source
// of truth for forms, preferences and accessibility, even after enhancement.
if (location.protocol === 'https:') return;

const permissions = {
  'read-only': ['Review without changing files.', 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0'],
  'workspace-write': ['Edit files in the workspace.', 'M14 5l5 5M4 20l5-1 12-12a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15Z'],
  bypass: ['Run commands and change files outside the workspace without asking.', 'M12 2 4 5v6c0 5 4 9 8 11 4-2 8-6 8-11V5Z M12 7v6 M12 16v.2']
};
const style = document.createElement('style');
style.textContent = `
.choice-trigger {position:relative; display:inline-flex; min-width:0; max-width:100%; vertical-align:middle; color:var(--dim); border-radius:7px; overflow:clip}
.choice-trigger.picker {padding:0}
.choice-trigger.picker>.chevron {display:none}
.choice-trigger>select[aria-haspopup=menu] {
  position:absolute; inset:0; width:100%!important; max-width:100%!important; height:100%!important;
  margin:0!important; padding:0!important; appearance:none; opacity:0!important; z-index:1; touch-action:manipulation
}
.choice-face {display:flex; align-items:center; min-width:0; width:100%; height:34px; gap:6px; border-radius:inherit; padding:0 6px; white-space:nowrap; pointer-events:none}
.choice-face svg,.choice-menu svg {width:16px; height:16px; color:inherit}
.choice-face .choice-arrow {width:12px; height:12px; stroke-width:2.2; margin-left:auto; color:var(--dim)}
.choice-trigger select:enabled:hover + .choice-face,.choice-trigger select[aria-expanded=true] + .choice-face {color:var(--ink); background:var(--hover)}
:root:not([data-pointer]) .choice-trigger select:focus-visible[aria-expanded=false] + .choice-face {outline:2px solid var(--dim); outline-offset:-2px}
.choice-trigger select:disabled + .choice-face .choice-arrow {display:none}
.choice-trigger select:disabled + .choice-face {opacity:.72}
.choices {gap:6px; min-width:0; max-width:100%; flex-wrap:nowrap; font-size:13px}
.choices .choice-trigger {flex:none}
.choices #model-trigger {flex:0 1 auto}
#provider-face {font-weight:500; color:var(--ink)}
#speed[data-fast] + .choice-face {color:var(--focus); font-weight:550}
#speed-menu {min-width:222px}
#provider-menu .share-note {max-width:247px; margin:4px 9px 5px; padding-top:9px; border-top:1px solid var(--line); font-size:12px; line-height:17px; color:var(--dim)}
#provider-menu .choice-text {white-space:nowrap}
#permission[data-elevated] + .choice-face {color:var(--ink); font-weight:600}
.meta .choice-face {height:26px; padding:0 4px; gap:5px}
.meta #extra-meta {min-width:0; max-width:60%; gap:2px}
#workspace-trigger {flex:1}
#extra-meta:has(#choose-folder:not([hidden])) #workspace-face .choice-mark {display:none}
#pc-state {white-space:nowrap}
#machine-trigger {flex-shrink:0; max-width:47%}
#font-size-trigger {margin-left:auto}
#font-size-face {height:32px}
#extra-panel .choice-trigger {color:var(--ink); border:1px solid var(--line); background:var(--bg); font-size:13px}
#extra-panel .choice-face {height:31px; padding:0 9px; gap:10px}
#extra-panel label .choice-trigger {display:flex; width:100%; margin-top:4px}
#extra-panel #accent-trigger {margin:0 5px; min-width:132px}
#extra-panel .x-cluster .choice-trigger {min-width:98px}
.choice-swatch {width:13px; height:13px; margin:0 1.5px; border-radius:50%; flex:none}
.choice-menu {
  position:fixed; z-index:20; padding:5px; margin:0; width:max-content; min-width:166px; max-width:min(360px,100vw - 20px);
  background:var(--bg); color:var(--ink); border:1px solid var(--line); border-radius:13px;
  box-shadow:0 2px 6px #0001,0 10px 32px #0002; overflow:auto; overscroll-behavior:contain; scrollbar-width:thin;
  -webkit-tap-highlight-color:transparent
}
:root[data-theme=dark] .choice-menu {background:var(--soft); border-color:#333; box-shadow:0 2px 5px #0003,0 10px 32px #0006}
.choice-menu button {width:100%; min-height:34px; padding:8px 10px; align-items:flex-start; text-align:left; font-size:13px; font-weight:500; line-height:18px; gap:9px}
.choice-menu button:enabled:hover,.choice-menu button:focus-visible {background:color-mix(in srgb,var(--ink) 7%,transparent)}
.choice-menu button:focus-visible {outline:1px solid var(--dim); outline-offset:-1px}
.choice-menu button:disabled {opacity:.48}
.choice-menu button>svg {margin-top:1px; color:var(--dim)}
.choice-menu .choice-swatch {margin-top:2.5px}
.choice-menu .choice-text {min-width:0; flex:1; overflow-wrap:anywhere}
.choice-menu small {display:block; font-size:12px; line-height:16px; font-weight:400; margin-top:2px; color:var(--dim)}
.choice-menu button>.choice-check {color:var(--ink); stroke-width:2.2}
.choice-menu button:not([aria-checked=true]) .choice-check {visibility:hidden}
.choice-menu .choice-command {border-top:1px solid var(--line); margin:4px 3px; height:0}
#machine-menu {width:min(265px,100vw - 20px);border-radius:16px;padding:6px}
#machine-menu button {font-weight:400;align-items:center;gap:7px;min-height:30px;padding:6px 9px}
#machine-menu small {display:inline;margin-left:6px;font-size:inherit;overflow-wrap:anywhere}
#machine-menu .choice-text {display:flex;align-items:baseline;flex-wrap:wrap}
.machine-search,.machine-empty {display:flex;align-items:center;gap:8px;padding:6px 3px 9px;margin:0 8px 4px;color:var(--dim);font-size:13px}
.machine-search {border-bottom:1px solid var(--divider)}
.machine-search input {width:100%;height:20px;outline:none}
.machine-search:focus-within {border-color:var(--dim)}
.machine-search svg {width:14px;height:14px}
.machine-search input::placeholder {color:var(--dim);opacity:1}
#permission-menu {width:min(308px,100vw - 20px)}
#workspace-menu {width:min(336px,100vw - 20px)}
#model-menu {min-width:192px}
#effort-menu .choice-mark,#effort-face .choice-mark {stroke-width:2.5}
@container (max-width:855px) {
  .choices {gap:3px; font-size:12px}
  .choices .choice-face {padding-inline:4px; gap:4px}
}
@container (max-width:775px) {
  .choices {order:-1; width:100%}
}
@container (max-width:645px) {
  #permission-face span {display:none}
}
@container (max-width:525px) {
  .choices {flex-wrap:wrap; gap:0 6px}
  .choices:has(#model-trigger:not([hidden])) #model-trigger {flex:1 1 calc(100% - 112px)}
  #model-face {width:max-content; max-width:100%}
  #permission-trigger {margin-left:auto}
  .choices:has(#speed-trigger[hidden]) #permission-face span {display:block}
}
@container (max-width:370px) {
  .choices {column-gap:2px}
  .choices #permission-face span {display:none!important}
}
@container (max-width:305px) {
  .choices .choice-face {padding-inline:2px; gap:2px}
  #provider-face .choice-arrow {display:none}
}
@media (pointer:coarse) {
  .choice-menu button {min-height:40px; padding-block:11px}
}
`;
document.head.append(style);

function graphic(path, cls='choice-mark') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.classList.add(cls);
  const line = document.createElementNS(svg.namespaceURI,'path');
  line.setAttribute('d',path);
  svg.append(line);
  return svg;
}
function mark(select, option, onFace=false) {
  const value=select.id==='provider' && option.value==='__api' ? 'custom' : option.value;
  if (select.id==='provider' && value==='__ollama') return icon('ollama');
  if (select.id==='speed') return graphic(value==='standard'
    ? 'M3 17a10 10 0 1 1 18 0H3Z M12 14l4-5'
    : 'M14 2 4 14h7l-1 8 10-13h-7z');
  if (select.id==='permission') return graphic(permissions[value]?.[1] || '');
  if (select.id==='effort') {
    const level=['low','medium','high','xhigh','max','ultra'].indexOf(value)+1;
    const count=Math.max(4,select.options.length);
    const bars=Array.from({length:count},(_,i)=>'M'+(3+18*i/(count-1))+' 20v-'+(4+13*i/(count-1)));
    const meter=graphic(bars.slice(0,level).join(' '));
    if (level<count) {
      const rest=meter.firstChild.cloneNode();
      rest.setAttribute('d',bars.slice(level).join(' '));
      rest.setAttribute('opacity','.27');
      meter.append(rest);
    }
    return meter;
  }
  if (select.id==='machine' && value==='server')
    return graphic(document.querySelector('#cloud path').getAttribute('d'));
  if (select.id==='machine') return graphic(value==='pc' || (window.kestirWindows && value==='mac')
    ? 'M4 4h16a1 1 0 0 1 1 1v11H3V5a1 1 0 0 1 1-1ZM12 16v4m-4 0h8'
    : 'M4 17V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v11M4 17h16l2 3H2z');
  if (select.id==='workspace') return graphic(value==='__choose'
    ? 'M5 12h14M12 5v14' : 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18');
  if (select.id==='accent') {
    const swatch=document.createElement('span');
    swatch.className='choice-swatch';
    swatch.style.background={green:'#478264',slate:'#6d798d',indigo:'#6268ad',sand:'#ad7950'}[value];
    return swatch;
  }
  if (select.id==='provider' && value==='__choose') return graphic('M5 12h14M12 5v14');
  if (value==='claude' || value==='codex' || value==='custom') {
    const logo=document.getElementById('model-icon').parentNode;
    if (onFace && select.id==='provider') return logo;
    const copy=logo.cloneNode(true), use=copy.querySelector('use');
    use.removeAttribute('id');
    use.setAttribute('href','#'+value);
    copy.setAttribute('aria-hidden','true');
    return copy;
  }
}

const controls=new WeakMap();
let current=null, sequence=0;
function close(restoreFocus=false) {
  if (!current) return false;
  const {anchor,menu}=current;
  current=null;
  resize.disconnect();
  menu.remove();
  anchor.setAttribute('aria-expanded','false');
  anchor.removeAttribute('aria-controls');
  if (restoreFocus && anchor.isConnected) anchor.focus({preventScroll:true});
  return true;
}
function position() {
  if (!current) return;
  const {select,menu,anchor}=current, rect=anchor.getBoundingClientRect();
  if (!rect.width || rect.bottom<=0 || rect.top>=innerHeight) return close();
  const top=rect.top-16, bottom=innerHeight-rect.bottom-16;
  menu.style.minWidth=Math.min(innerWidth-20, Math.max(rect.width,select.id==='model'?192:166))+'px';
  const height=menu.scrollHeight+2;
  const above=anchor.closest('#dock,.foot') ? top>=height || top>bottom : bottom<height && top>bottom;
  menu.style.maxHeight=Math.max(0,above?top:bottom)+'px';
  menu.style.left=Math.max(10,Math.min(rect.left,innerWidth-menu.offsetWidth-10))+'px';
  menu.style.top=(above ? rect.top-menu.offsetHeight-6 : rect.bottom+6)+'px';
}
const resize=new ResizeObserver(position);

function row(select, option) {
  const item=document.createElement('button'), text=document.createElement('span');
  const ollama=select.id==='provider' && option.value==='__ollama';
  const command=option.value==='__choose';
  item.type='button';
  item.tabIndex=-1;
  item.disabled=option.matches(':disabled');
  item.setAttribute('aria-label',option.label);
  item.setAttribute('role',command?'menuitem':'menuitemradio');
  if (!command) item.setAttribute('aria-checked',String(ollama ? select.selectedOptions[0]?.hidden===true : option.selected));
  const symbol=mark(select,option);
  if (symbol) item.append(symbol);
  text.className='choice-text';
  const providerLabels={codex:'ChatGPT (Codex)',claude:'Claude Code',custom:'API model',__api:'API model'};
  text.textContent=select.id==='provider' ? providerLabels[option.value] || option.label : option.label;
  if (select.id==='machine' && option.value==='mac') text.textContent='This computer';
  const detail=option.title || (select.id==='permission' && permissions[option.value]?.[0]);
  if (detail && detail!==option.label) {
    const note=document.createElement('small');
    note.id=current.menu.id+'-note-'+option.index;
    note.textContent=detail;
    item.setAttribute('aria-describedby',note.id);
    text.append(note);
  }
  item.append(text,graphic('m5 12 5 5 9-10','choice-check'));
  item.onclick=()=>{
    close(true);
    if (select.disabled || option.matches(':disabled') || option.selected || !select.contains(option)) return;
    select.selectedIndex=option.index;
    select.dispatchEvent(new Event('input',{bubbles:true}));
    select.dispatchEvent(new Event('change',{bubbles:true}));
  };
  return item;
}

function machineFilter(menu) {
  const box=document.createElement('label'), search=document.createElement('input');
  box.className='machine-search';
  search.type='search';
  search.placeholder='Work in';
  search.setAttribute('aria-label','Search computers');
  search.autocomplete='off';
  box.append(graphic('M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M16 16l6 6','search-icon'),search);
  const empty=document.createElement('div');
  empty.className='machine-empty';
  empty.textContent='No matching computers';
  empty.hidden=true;
  menu.prepend(box);
  menu.append(empty);
  search.oninput=()=>{
    const query=search.value.trim().toLowerCase();
    for (const item of menu.querySelectorAll('button'))
      item.hidden=!(item.getAttribute('aria-label')+' '+item.textContent).toLowerCase().includes(query);
    empty.hidden=!!menu.querySelector('button:not([hidden])');
    position();
  };
  search.onkeydown=event=>{
    if (event.key==='Home' || event.key==='End') event.stopPropagation();
    if (event.key==='Enter' && !event.isComposing) {
      event.preventDefault();
      menu.querySelector('button:enabled:not([hidden])')?.click();
    }
  };
}
function move(key) {
  const {menu}=current;
  const items=Array.from(menu.querySelectorAll('button:enabled:not([hidden])'));
  if (!items.length) return;
  const i=items.indexOf(document.activeElement);
  const index={Home:0,End:items.length-1,ArrowDown:(i+1)%items.length,
               ArrowUp:i<0?items.length-1:(i+items.length-1)%items.length}[key];
  const target=items[index] || menu.querySelector('[aria-checked=true]:enabled') || items[0];
  target.focus({preventScroll:true});
  target.scrollIntoView({block:'nearest'});
}
function draw(keyboard) {
  const {menu,select}=current;
  const list=document.createDocumentFragment();
  for (const option of select.options) {
    if (option.hidden) continue;
    if (option.value==='__choose' && list.childElementCount) {
      const divider=document.createElement('div');
      divider.className='choice-command';
      divider.setAttribute('role','separator');
      list.append(divider);
    }
    list.append(row(select,option));
  }
  if (select.id==='provider' && window.kestir?.active) {
    const note=document.createElement('p');
    note.className='share-note';
    note.textContent='Your next message includes recent chat history for the selected provider.';
    list.append(note);
  }
  if (!list.childElementCount) return close();
  menu.replaceChildren(list);
  if (select.id==='machine') machineFilter(menu);
  position();
  if (current && keyboard) move();
  else menu.querySelector('[aria-checked=true]')?.scrollIntoView({block:'nearest'});
}
function toggle(select, keyboard=false, anchor=select) {
  if (current?.anchor===anchor) return close(true);
  if (select.disabled || select.hidden) return;
  close();
  anchor.focus({preventScroll:true});
  const menu=document.createElement('div');
  menu.id=controls.get(select).id+'-menu';
  menu.className='choice-menu';
  menu.setAttribute('role','menu');
  menu.setAttribute('aria-label',select.getAttribute('aria-label') || select.title);
  anchor.setAttribute('aria-controls',menu.id);
  anchor.setAttribute('aria-expanded','true');
  // Mounted outside labels and scrolling panels so a long menu never gets clipped.
  document.body.append(menu);
  current={select,menu,anchor};
  resize.observe(anchor);
  resize.observe(document.getElementById('composer'));
  draw(keyboard);
}
function keydown(event) {
  const key=event.key, select=event.target;
  const nav=['ArrowUp','ArrowDown','Home','End'].includes(key);
  if (current && key==='Tab') return void close(true);
  if (current?.menu.contains(select)) {
    if (nav) {event.preventDefault(); move(key)}
    return;
  }
  if (!controls.has(select) || (!nav && key!=='Enter' && key!==' ')) return;
  event.preventDefault();
  if (current?.select!==select) toggle(select,true);
  else move();
  if (current && (key==='End' || key==='Home')) move(key);
}

function sync(select, optionsChanged=false) {
  const control=controls.get(select);
  if (!control) return;
  const {face,trigger}=control;
  if (trigger.hidden!==select.hidden) trigger.hidden=select.hidden;
  if (current?.select===select && (select.disabled || select.hidden)) close();
  const option=select.selectedOptions[0];
  if (!optionsChanged && control.option===option && control.label===option?.label) return;
  control.option=option;
  control.label=option?.label;
  const label=document.createElement('span');
  label.className='truncate';
  label.textContent=select.id==='machine' && option?.value==='mac' ? 'This computer' :
    select.id==='workspace' && option?.value==='default' && window.kestir?.machine==='mac' ? 'Choose project' : option?.label || '';
  const symbol=option && mark(select,option,true);
  face.replaceChildren(label,graphic('m5 9 7 7 7-7','choice-arrow'));
  if (symbol) face.prepend(symbol);
  if (select.id==='permission' || select.id==='effort') {
    select.title=(select.id==='permission' ? 'Permission for this chat: ' : 'Effort for the next message: ')+label.textContent;
  }
  if (current?.select===select) draw(current.menu.contains(document.activeElement));
}
function attach(select) {
  if (controls.has(select) || select.multiple || select.size>1) return;
  const id=select.id || 'choice-'+(++sequence);
  const face=document.createElement('span');
  const trigger=select.closest('.picker') || document.createElement('span');
  if (!trigger.isConnected) {select.before(trigger); trigger.append(select)}
  trigger.id=id+'-trigger';
  trigger.classList.add('choice-trigger');
  face.className='choice-face';
  face.id=id+'-face';
  face.setAttribute('aria-hidden','true');
  select.after(face);
  controls.set(select,{id,trigger,face});
  select.setAttribute('aria-expanded','false');
  select.setAttribute('aria-haspopup','menu');
  select.addEventListener('mousedown',event=>event.preventDefault());
  select.addEventListener('touchend',event=>{event.preventDefault(); toggle(select)}, {passive:false});
  select.addEventListener('click',event=>{event.preventDefault(); toggle(select)});
  select.addEventListener('change',()=>sync(select));
  new MutationObserver(records=>{
    const changed=records.some(r=>r.type!=='attributes' ||
      (r.target!==select && r.oldValue!==r.target.getAttribute(r.attributeName)));
    sync(select,changed);
  }).observe(select,{childList:true,subtree:true,characterData:true,attributeOldValue:true,
    attributeFilter:['disabled','hidden','label','selected','value','title']});
  sync(select,true);
}
function dismissOutside(event) {
  if (current && !current.anchor.contains(event.target) && !current.menu.contains(event.target)) close();
}
document.addEventListener('pointerdown',dismissOutside);
document.addEventListener('focusin',dismissOutside);
document.addEventListener('keydown',keydown);
document.addEventListener('scroll',event=>{if (current && !current.menu.contains(event.target)) position()},true);
window.addEventListener('resize',position);
window.addEventListener('blur',()=>close());
// The panel and composer share one workspace selection and one keyboard menu.
window.kestirWorkspaceMenu=anchor=>toggle(document.getElementById('workspace'),true,anchor);
window.kestirDismissPermission=()=>close(true);
window.kestirSyncPermission=()=>document.querySelectorAll('select').forEach(select=>sync(select));
document.querySelectorAll('select').forEach(attach);

// The tool panel creates new form fields every time a view opens.
const additions=new MutationObserver(records=>{
  if (current && !current.select.isConnected) close();
  for (const record of records) for (const node of record.addedNodes) {
    if (node.nodeType!==1 || !node.isConnected) continue;
    if (node.matches('select')) attach(node);
    else node.querySelectorAll('select').forEach(attach);
  }
});
for (const root of document.querySelectorAll('.choices,.meta,.foot,#extra-panel'))
  additions.observe(root,{childList:true,subtree:true});
})();
