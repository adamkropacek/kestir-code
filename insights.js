// Desktop-only views. The paired phone does not receive this script or either endpoint.
'use strict';
window.kestirInsights = function({app, el, svg, button, get, body, panel, heading, dismiss, refresh, bar,
                                 stamp, jumpTo, close, current}) {
const skin=el('style');
skin.textContent=`
/* A conversation and its live agents share a split view. */
.agents-open>#extra-tools {display:none}
body.agents-open #extra-panel {width:max(45vw,calc((100vw - var(--side-width,25vw)) * .61)); position:static; border-left:1px solid var(--divider); box-shadow:none; container:agents / inline-size}
body.agents-open:not(.agents-zoom):has(#sidebar[hidden]) #extra-panel {width:66vw}
body.agents-open #main {min-width:350px}
body.agents-open #sidebar {flex-shrink:1; max-width:calc(55vw - 306px)}
body.agents-open #extra-panel .x-bar {height:63px; border-bottom:1px solid var(--divider); padding:0 12px 0 9px; gap:5px}
.agent-tab {background:var(--selection); border-radius:9px; height:32px; display:flex; align-items:center; gap:8px; padding-left:12px; width:min(240px,55%); min-width:0}
.agents-open #refresh-panel {margin-left:auto}
#new-subsession {color:var(--ink)}
.agent-tab #panel-heading {font-size:14px; font-weight:500; text-overflow:ellipsis; overflow:hidden; white-space:nowrap; min-width:0}
.agent-tab #close-panel {height:28px; width:28px; margin-right:3px}
.agent-tab #close-panel svg {width:15px; height:15px}
#extra-panel .x-bar button[aria-pressed=true] {background:var(--selection); color:var(--ink)}
.agents-open #panel-content {padding:20px clamp(17px,8cqw,100px) 36px}
.agents-open #panel-content>div {max-width:760px; margin-inline:auto}
.agent-inline {margin:8px -6px 12px; padding:6px; gap:9px; color:var(--ink); font-size:13px; max-width:100%; white-space:nowrap}
.agent-inline svg.agent-mark {width:17px; height:17px}
.agent-inline .result-total {color:var(--dim); margin-left:6px}
.agent-inline svg:last-child {width:13px; height:13px; color:var(--dim)}
.agents-open #status[data-matches] .active-settings {display:none}
.agent-group {margin-bottom:26px}
.agent-group h3 {font-weight:450; color:var(--dim); margin:0 0 12px; font-size:14px; line-height:22px}
.agent-card {margin:0 -10px 6px; border-radius:10px}
.agent-card:hover,.agent-card[open] {background:var(--soft)}
#extra-panel .agent-card>summary {display:grid; grid-template-columns:24px minmax(0,1fr) auto; align-items:center; column-gap:12px; row-gap:4px; list-style:none; padding:10px; font-size:14px; line-height:19px; border-radius:10px}
.agent-card summary::-webkit-details-marker {display:none}
.agent-card>summary[draggable=true] {cursor:grab; -webkit-user-drag:element; user-select:none}
.agent-card>summary[data-drag-source] {opacity:.5; cursor:grabbing}
.agent-card[data-insert=before] {box-shadow:0 -2px var(--mac-mark)}
.agent-card[data-insert=after] {box-shadow:0 2px var(--mac-mark)}
body:has(.sidebar-agent[aria-current=true]) #chats .chat[aria-current=true]:not(:hover) {background:transparent}
.agent-card summary strong {min-width:0; font-weight:500}
.agent-card summary time {color:var(--dim); font-size:12px; font-variant-numeric:tabular-nums; white-space:nowrap}
.agent-card summary .agent-result {color:var(--dim); grid-column:2/-1; font-size:13px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.agent-card[open] summary :is(.agent-result,strong) {white-space:normal; overflow-wrap:anywhere}
.agent-card[data-state=error] .agent-result {color:var(--error)}
.agent-info {padding:1px 10px 12px 46px; color:var(--dim); font-size:12px; line-height:1.55}
#extra-panel .agent-info .x-link {margin:5px 0 -3px -6px; font-size:12px; padding:5px 6px}
.agent-mark {grid-row:1/3; height:23px; width:23px; color:var(--mac-mark); stroke-width:1.05; stroke:var(--bg); fill:currentColor}
.agent-mark.bloom {color:#58b74e}
.agent-mark.orbit {color:#54c9a3}
.agent-mark.gem {color:#ad8ad0}
.agent-mark.rays {color:#d19a56}
/* Keep the underlying thread mounted and scrolled, but hidden from read receipts and input. */
#main.inspecting-agent {visibility:hidden}
.sidebar-agent[aria-current=true] {background:var(--selection); color:var(--ink)}
#agent-preview {visibility:visible; position:absolute; inset:0; display:flex; flex-direction:column; background:var(--bg)}
.agent-return {display:flex; align-items:center; gap:12px; min-height:63px; border-bottom:1px solid var(--line); padding:0 16px}
.agent-return .truncate {color:var(--dim); font-size:13px}
#agent-preview button {font-size:13px; font-weight:500; padding:8px 10px; gap:6px}
.agent-thread {overflow:auto; overscroll-behavior:contain; flex:1; padding:clamp(22px,6cqw,58px) 20px}
.agent-thread article {max-width:804px; margin:auto; overflow-wrap:anywhere}
.agent-thread .agent-log {padding:0; margin:17px 0; color:var(--dim); font-size:14px}
.agent-thread .agent-log:empty {display:none}
.agent-thread .agent-log .agent-note {white-space:pre-wrap; color:var(--ink); font-size:var(--text-size,15px); line-height:1.6; padding:9px 0}
.agent-thread .agent-log .tool-line {max-width:100%}
.agent-thread .agent-log .tool-target {min-width:0}
.agent-thread .agent-answer.agent-empty {color:var(--dim); font-size:14px; margin-top:16px}
.agent-thread .agent-times {align-items:center}
#agent-preview .agent-times button {color:var(--accent); padding:3px 0}
.agent-thread .work-plan {margin:20px 0 0}
.agent-thread .agent-context {margin:0 0 24px auto; max-height:30vh; overflow:auto; white-space:pre-wrap}
.agent-thread h2 {display:flex; align-items:center; gap:11px; font-size:19px; line-height:1.35; letter-spacing:-.3px; margin:0 0 9px}
.agent-times {display:flex; flex-wrap:wrap; gap:4px 16px; font-size:12px; line-height:1.55; color:var(--dim)}
.agent-times strong {font-weight:550; color:var(--ink)}
.agent-times[data-state=error] strong {color:var(--error)}
.agent-context::before {content:'Parent message'; display:block; font-size:12px; color:var(--dim); margin-bottom:3px}
.agent-thread h3 {margin:24px 0 7px; font-size:13px; font-weight:550; color:var(--dim)}
.agent-thread .agent-answer {margin:0 0 24px; font-size:var(--text-size,15px); line-height:1.65; overflow-wrap:anywhere}
.agent-thread footer {border-top:1px solid var(--line); padding-top:14px; display:flex; flex-wrap:wrap; align-items:center; gap:10px 24px; color:var(--dim); font-size:12px; line-height:1.5}
.agent-thread footer button {margin-left:auto; background:var(--soft); color:var(--ink)}
@container (max-width:480px) {
  .agent-return {padding:0 6px; gap:4px}
  .agent-thread footer button {margin-left:0}
}
:root:not([data-theme=dark]) .agent-mark {stroke:color-mix(in srgb,currentColor 40%,#28202d)}
@media (prefers-reduced-motion:no-preference) {
 .agent-mark.live {animation:agent-turn 7s linear infinite}
}
@keyframes agent-turn {to {transform:rotate(360deg)}}
.agents-open #main:not(.home) #header-agents {display:flex}
#main:not(.home) #header-agents.has-agents {
  display:flex; width:auto; height:34px; padding:0 7px; gap:6px; border-radius:9px;
  background:var(--soft); color:var(--ink); white-space:nowrap; font-size:12px;
  font-variant-numeric:tabular-nums; line-height:16px
}
#main:not(.home) #header-agents.has-agents:is(:hover,[aria-pressed=true]) {background:var(--hover)}
#header-agents .agent-mark {width:16px; height:16px; stroke:var(--soft); stroke-width:.7}
#header-agents .agent-total+.agent-total {color:var(--dim)}
#show-agents {position:relative}
#show-agents[data-active]::after {content:attr(data-active); position:absolute; border:2px solid var(--bg); top:2px; left:53%; border-radius:12px; background:var(--mac-mark); color:var(--bg); font-size:10px; font-weight:650; line-height:15px; min-width:15px}
/* Keep both labels beside the title even when an open panel narrows the chat. */
@container (max-width:480px) {
  #main:not(.home) #header-agents.has-agents {padding-inline:6px; column-gap:5px}
  #main:not(.home) #header-agents.has-agents:has(.agent-total+.agent-total) {
    display:grid; grid-template-columns:auto auto; justify-items:start; row-gap:0;
    height:38px; padding-block:4px; line-height:15px
  }
}
@container agents (max-width:480px) {
  .agents-open #panel-content {padding:18px 19px}
  #extra-panel .agent-card>summary {column-gap:9px; font-size:13px}
  .agent-info {padding-left:43px}
}
@media (max-width:1060px) {
  #show-agents[data-active]::after {position:static; margin-left:auto}
}
@media (max-width:1100px) {
  body.agents-open #main {min-width:0}
  body.agents-open #extra-panel {width:43vw}
}
@media (max-width:950px) {
  body.agents-open #sidebar {max-width:none}
  body.agents-open #extra-panel {position:fixed; z-index:6; inset:0; width:100vw!important; border:0}
  .agents-open #main,.agents-open #sidebar {visibility:hidden}
  #expand-agents {display:none}
}
body.agents-open.agents-zoom #extra-panel {position:fixed; z-index:6; inset:0; width:100vw; border:0}
.agents-zoom #main,.agents-zoom #sidebar {visibility:hidden}
#extra-panel .insight-empty {display:flex; flex-direction:column; gap:8px; padding:22px 0; color:var(--dim); font-size:13px; line-height:1.55}
#extra-panel .insight-empty strong {color:var(--ink); font-size:16px; font-weight:550}
/* Analytics uses the same workspace geometry and back action as Loops. */
body.analytics-open #extra-panel {container:analytics / inline-size}
.analytics-open #panel-heading {margin-right:10px}
.analytics-modes {display:flex; gap:3px; margin-right:auto}
.analytics-modes button {padding:8px 13px; font-size:13px; color:var(--dim); font-weight:500}
@container analytics (max-width:560px) {
  .analytics-open #extra-panel .x-bar {height:auto; flex-wrap:wrap; padding-block:12px 9px; gap:7px}
  .analytics-open #panel-heading {margin-right:auto; font-size:18px}
  .analytics-modes {order:4; flex-basis:100%}
}
.analytics-open #panel-content {padding:14px var(--gutter) 40px}
.metrics {max-width:980px; margin:auto; font-variant-numeric:tabular-nums; --series-a:var(--mac-mark); --series-b:var(--pc-mark)}
.metrics h2,.metrics h3,.metrics p {margin:0}
.metric-heading,.metric-line,.metric-range,.metric-legend,.metric-outcomes div,.metric-selection {display:flex; align-items:center}
.metric-heading,.metric-line,.metric-selection,.metric-outcomes div {justify-content:space-between}
.metric-heading {gap:12px 20px; flex-wrap:wrap; margin-bottom:30px}
.metric-heading h2 {font-size:17px; font-weight:550; letter-spacing:-.3px}
.metric-range {gap:3px; padding:3px; background:var(--soft); border-radius:9px}
.metric-range button {height:29px; font-size:12px; color:var(--dim); padding-inline:13px; border-radius:7px}
.metric-range button[aria-pressed=true] {background:var(--bg); box-shadow:0 0 0 1px var(--line),0 1px 3px #0001; color:var(--ink); font-weight:550}
:root[data-theme=dark] .metric-range button[aria-pressed=true] {background:#363636; box-shadow:none}
.metric-totals {display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px}
.metric-totals button {flex-direction:column; align-items:start; gap:5px; padding:9px 6px 12px; border-bottom:2px solid var(--line); border-radius:5px 5px 0 0; color:var(--dim); font-size:13px}
.metric-totals button[aria-pressed=true] {border-color:var(--ink); color:var(--ink)}
.metric-totals strong {font-size:clamp(20px,3cqw,30px); line-height:1.2; letter-spacing:-.7px; color:var(--ink); font-weight:550}
.metric-totals strong.unreported {color:var(--dim)}
.metric-line {align-items:baseline; gap:8px 18px; flex-wrap:wrap; margin:15px 0 24px}
.metric-models {padding:20px 0; border-top:1px solid var(--line)}
.metric-models h3 {font-size:15px; font-weight:550; margin-bottom:9px}
.metric-models table {width:100%; border-collapse:collapse; text-align:right; font-size:13px}
.metric-models th,.metric-models td {padding:9px 0 9px 16px; font-weight:400; white-space:nowrap; border-bottom:1px solid var(--line)}
.metric-models tr:last-child td,.metric-models tbody tr:last-child th {border-bottom:none}
.metric-models thead th {font-size:12px; color:var(--dim)}
.metric-models th:first-child {text-align:left; padding-left:0; width:40%; white-space:normal}
.metric-models td:last-child {font-weight:550}
.metric-models .provider {display:flex; align-items:center; gap:5px; color:var(--dim); font-size:12px; margin-top:3px}
.metric-models .metric-hint {margin-top:8px}
.metric-models .compact-usage {display:none}
.metric-legend {gap:16px; color:var(--dim); font-size:12px; flex-wrap:wrap}
.metric-legend span,.metric-selection span {display:flex; align-items:center; gap:6px}
.metrics .swatch {width:9px; height:9px; border-radius:3px; background:var(--series-a)}
.metrics .swatch.claude {background:var(--series-b)}
.metric-plot {position:relative; margin:0 12px 0 47px; height:clamp(155px,24vh,240px); isolation:isolate}
.metric-guide {position:absolute; left:0; right:0; height:1px; border-top:1px dashed var(--line); pointer-events:none; z-index:-1}
.metric-guide:first-child {border-top-style:solid}
.metric-guide span {position:absolute; right:calc(100% + 10px); white-space:nowrap; transform:translateY(-55%); font-size:11px; color:var(--dim)}
.metric-bars {display:flex; height:100%; align-items:stretch}
.metric-bars .bucket {display:flex; flex:1 1 0; flex-direction:column-reverse; justify-content:flex-start; position:relative; gap:0; border-radius:5px 5px 0 0}
.metric-bars .bucket:hover,.metric-bars .bucket:focus-visible {background:color-mix(in srgb,var(--hover) 75%,transparent)}
.metric-bars .bucket[aria-pressed=true] {background:var(--selection)}
.bucket .unreported {width:min(68%,48px); height:5px}
.bucket .zero {font-size:11px; color:var(--dim); padding-bottom:3px}
.bucket .unreported,.metrics .swatch.unreported {background:repeating-linear-gradient(120deg,var(--dim) 0 1px,transparent 1px 3px)}
.bucket .segment {width:min(68%,48px); background:var(--series-a); flex:none}
.bucket .segment.claude {background:var(--series-b)}
.bucket .segment.cap {border-radius:4px 4px 0 0}
.metrics:has(.bucket[aria-pressed=true]) .bucket[aria-pressed=false] .segment {opacity:.52}
.bucket .tick {font-size:11px; position:absolute; top:calc(100% + 9px); white-space:nowrap; color:var(--dim)}
.bucket:first-child .tick {left:0}
.bucket:last-child .tick {right:0}
@container analytics (min-width:661px) {
  .metric-bars.short-range .tick {left:50%; right:auto; transform:translateX(-50%)}
}
.metric-selection {min-height:44px; margin:35px 0 17px; color:var(--dim); font-size:12px; gap:10px; flex-wrap:wrap}
.metric-selection button {color:var(--ink); padding:6px 9px; font-size:12px; background:var(--soft)}
.metric-selection button svg {width:13px; height:13px}
.metric-bottom {display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.3fr); gap:40px; padding:23px 0; border-top:1px solid var(--line)}
.metric-bottom h3 {font-weight:550; font-size:15px; letter-spacing:-.15px; margin-bottom:15px}
.metric-track {display:flex; gap:2px; height:8px; border-radius:4px; overflow:hidden; margin-block:20px 14px}
.metric-key {display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:8px}
.metric-track span,.metric-key {background:var(--dim)}
.metrics .completed {background:var(--pc-mark)}
.metrics .errors {background:var(--error)}
.metrics .pending {background:var(--mac-mark)}
.metric-outcomes div {color:var(--dim); padding:7px 0; gap:14px}
.metric-outcomes div>span:last-child {color:var(--ink)}
.metric-chat {display:grid; grid-template-columns:1fr auto 14px; align-items:center; gap:12px; width:calc(100% + 16px); margin-inline:-8px; padding:9px 8px; text-align:left}
.metric-chat small {font-size:12px; color:var(--dim); text-align:right}
.metric-chat svg {width:14px; height:14px; color:var(--dim)}
.metric-chat .truncate {font-size:13px}
.metrics .metric-hint {font-size:12px; color:var(--dim); line-height:1.6}
@container analytics (max-width:660px) {
  .metric-bottom {grid-template-columns:1fr; gap:24px}
  .metric-heading {margin-bottom:18px}
  .metric-plot {margin-right:2px; margin-left:40px}
  .metric-totals {grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px 10px}
  .metric-models .token-detail {display:none}
  .metric-models .compact-usage {display:block; font-size:11px; color:var(--dim); font-weight:400; white-space:normal; margin-top:3px}
  .metric-models th,.metric-models td {padding-left:7px; font-size:12px; white-space:normal}
  .metric-models th:first-child {width:36%}
  .bucket .tick:not(.major) {display:none}
  .metric-line {flex-direction:column}
  .metric-selection {min-height:50px}
  .metric-range button {padding-inline:10px}
}
`;
document.head.append(skin);

const agentTab=el('div','agent-tab'), groups=el('div'), head=get('header-agents');
const expand=button('Expand panel',()=>zoom(!document.body.classList.contains('agents-zoom')),'expand','icon');
expand.id='expand-agents';
const tree=button('Conversation branches',()=>{
  tree.setAttribute('aria-pressed',String(tree.getAttribute('aria-pressed')!=='true'));
  showAgents();
},'git','icon');
tree.id='agent-branches';
const headerIcon=svg('robot');
agentTab.append(headerIcon);
const plus=button('New parallel sub-session',()=>{close();app.composeParallel()},'add','icon');
plus.id='new-subsession';
bar.prepend(agentTab,plus);
bar.append(tree,expand);
function zoom(on) {
  document.body.classList.toggle('agents-zoom',on);
  expand.title=on ? 'Restore split view' : 'Expand panel';
  expand.setAttribute('aria-label',expand.title);
  expand.replaceChildren(svg(on?'shrink':'expand'));
  if (!on) app.readVisibleReply();
}
const machines=window.kestirMachines({app,el,svg,button,body,close});
const modes=el('div','analytics-modes');
modes.setAttribute('role','group');
modes.setAttribute('aria-label','Analytics view');
let showMachines=false;
for (const label of ['Usage','Machines']) {
  const item=button(label,()=>{
    if (showMachines===(label==='Machines')) return;
    showMachines=label==='Machines';
    if (!showMachines) machines.stop();
    body.scrollTop=0;
    analytics();
  });
  item.dataset.view=label.toLowerCase();
  modes.append(item);
}
function layout(next) {
  modes.remove();
  if (next!=='analytics') {
    machines.stop();
    showMachines=false;
  }
  if (next) dismissAgent(false);
  const agent=next==='agents';
  document.body.classList.toggle('agents-open',agent);
  document.body.classList.toggle('analytics-open',next==='analytics');
  agentTab.hidden=tree.hidden=expand.hidden=!agent;
  plus.hidden=!agent || !app.active;
  if (agent) {
    agentTab.append(heading,dismiss);
    tree.setAttribute('aria-pressed','false');
    heading.textContent='Subagents';
  } else {
    bar.insertBefore(heading,refresh);
    if (next==='analytics') heading.after(modes);
    refresh.after(dismiss);
  }
  if (document.body.classList.contains('agents-zoom')) zoom(false);
}
layout('');
function empty(title,description) {
  const box=el('div','insight-empty');
  box.append(el('strong','',title),el('span','',description));
  return box;
}
// Small original glyphs: one stable shape per agent, independent of status changes.
function mark(index,live=false) {
  const type=['bloom','gem','orbit','rays'][Math.abs(index)%4];
  const icon=svg('agents');
  icon.classList.add('agent-mark',type);
  if (live) icon.classList.add('live');
  icon.replaceChildren();
  const part=(kind,attrs)=>{
    const shape=document.createElementNS(icon.namespaceURI,kind);
    for(const [key,value] of Object.entries(attrs)) shape.setAttribute(key,value);
    icon.append(shape);
  };
  if (type==='orbit') {
    for(const r of [10.5,8,5.5]) part('circle',{cx:12,cy:22.5-r,r});
  } else {
    const n=type==='gem'?4:8;
    const d={bloom:'M12 12Q7 6 13 1Q17 5 12 12Z',gem:'M12 12 3 10Q4 4 11 2Z',rays:'M12 12 9 2 14 2Z'}[type];
    for(let i=0;i<n;i++) part('path',{d,transform:'rotate('+(360*i/n)+' 12 12)'});
  }
  return icon;
}
const statusLabel={queued:'Waiting in queue',running:'Working',done:'Completed',error:'Failed',stopped:'Stopped',unknown:'Status unknown',reply:'Reply received'};
let agents=[],owner=null,agentKey='',agentTicket=0,agentTimer,agentError=false;
function countsFor(rows) {
  return [['running','running'],['done','done'],['queued','queued'],['error','failed'],['stopped','stopped'],['reply','replies'],['unknown','unknown']]
    .map(([state,label])=>{
      const n=rows.filter(a=>a.status===state).length;
      return [n,state==='reply' && n===1?'reply':label];
    }).filter(([n])=>n);
}
function labelAgentButton(item) {
  const rows=agents.filter(a=>a.request_id===item.dataset.run && !a.chat_id), counts=countsFor(rows);
  const title=counts.map(c=>c.join(' ')).join(' · ');
  item.replaceChildren(mark(0,rows.some(a=>a.status==='running')),el('span','','Subagents'));
  if (title) item.append(el('span','result-total truncate',title));
  item.append(svg('right'));
  item.setAttribute('aria-label','Subagents'+(title?', '+title:''));
}
window.kestirAgentButton=rid=>{
  const item=el('button','agent-inline');
  item.type='button';
  item.dataset.run=rid;
  item.setAttribute('aria-controls','extra-panel');
  item.onclick=()=>head.click();
  labelAgentButton(item);
  return item;
};
function updateHeader() {
  const live=agents.filter(a=>a.status==='running').length;
  const counts=countsFor(agents);
  for (const item of document.querySelectorAll('.agent-inline')) labelAgentButton(item);
  head.classList.toggle('has-agents',!!counts.length);
  head.title='Subagents'+(counts.length?' · '+counts.map(c=>c.join(' ')).join(' · '):'');
  head.setAttribute('aria-label',head.title);
  head.replaceChildren(counts.length ? mark(0,!!live) : svg('robot'));
  for (const [n,label] of counts.slice(0,2)) {
    head.append(el('span','agent-total',n+' '+label));
  }
  const rail=get('show-agents');
  if (live) rail.dataset.active=live; else delete rail.dataset.active;
  rail.title=head.title;
  rail.setAttribute('aria-label',head.title);
  document.dispatchEvent(new Event('kestir:agents'));
}
function agentSummary() {
  const rows=app.active===owner ? agents : [];
  const text=countsFor(rows).map(pair=>pair.join(' ')).join(' · ');
  const icons=rows.slice(0,3).map((agent,index)=>mark(index,agent.status==='running'));
  return {icons,text:agentError ? 'Refresh subagents' : text || (app.active ? 'No subagents' : 'Open Subagents')};
}
// Reorder cards within one status. A drop must never change execution state.
// The public IDs are transient and scoped to their original conversation.
const cardOrders=new Map();
let cardDrag=null;
function prepareAgentDrag(top,agent) {
  top.draggable=true;
  top.dataset.ownerId=owner;
  top.dataset.agentId=agent.id;
  if (agent.chat_id) top.dataset.chatId=agent.chat_id;
  top.title='Drag to organize in the sidebar or reorder within this section';
  top.addEventListener('dragstart',event=>{
    if (event.defaultPrevented) return;
    cardDrag={owner,status:agent.status,id:agent.id};
    event.dataTransfer.setData('application/x-kestir-agent-card',agent.id);
    top.addEventListener('dragend',endAgentDrag,{once:true});
  });
}
function endAgentDrag() {
  cardDrag=null;
  groups.querySelector('[data-insert]')?.removeAttribute('data-insert');
}
function cardTarget(event) {
  const row=event.target.closest('.agent-card');
  if (!cardDrag || owner!==cardDrag.owner || !row || row.dataset.agent===cardDrag.id ||
      row.dataset.state!==cardDrag.status) return null;
  return row;
}
groups.addEventListener('dragover',event=>{
  const row=cardTarget(event);
  const old=groups.querySelector('[data-insert]');
  if (old!==row) old?.removeAttribute('data-insert');
  if (!row) return;
  event.preventDefault();
  event.dataTransfer.dropEffect='move';
  const bounds=row.getBoundingClientRect();
  row.dataset.insert=event.clientY<bounds.top+bounds.height/2?'before':'after';
});
groups.addEventListener('dragleave',event=>{
  if (!groups.contains(event.relatedTarget)) groups.querySelector('[data-insert]')?.removeAttribute('data-insert');
});
groups.addEventListener('drop',event=>{
  const target=cardTarget(event);
  if (!target) return;
  event.preventDefault();
  const ids=Array.from(target.parentElement.querySelectorAll('.agent-card'),r=>r.dataset.agent);
  if (!ids.includes(cardDrag.id)) {endAgentDrag();return}
  ids.splice(ids.indexOf(cardDrag.id),1);
  ids.splice(ids.indexOf(target.dataset.agent)+(target.dataset.insert==='after'?1:0),0,cardDrag.id);
  const key=owner+':'+cardDrag.status;
  cardOrders.delete(key);
  cardOrders.set(key,ids);
  if (cardOrders.size>60) cardOrders.delete(cardOrders.keys().next().value);
  endAgentDrag();
  showAgents();
});
function showAgents() {
  if (current()!=='agents') return;
  plus.hidden=!app.active;
  plus.disabled=!app.chat || app.sending;
  const list=get('panel-content'), scroll=list.scrollTop;
  const opened=new Set(Array.from(groups.querySelectorAll('details[open]'),item=>item.dataset.agent));
  const focus=document.activeElement.closest('details')?.dataset.agent;
  if (!groups.isConnected) list.replaceChildren(groups);
  groups.replaceChildren();
  if (tree.getAttribute('aria-pressed')==='true') {
    const branches=app.chats.filter(c=>c.parent_id && !c.is_subsession);
    const ids=new Set(branches.flatMap(c=>[c.id,c.parent_id]));
    const all=app.chats.filter(c=>ids.has(c.id));
    groups.append(el('p','x-note','Branch copies the conversation up to a completed reply. Continue in the new chat without changing the original messages. Both chats use the same files.'));
    if (!all.length) groups.append(empty('No conversation branches','Select Branch under a reply to start one.'));
    else {
      groups.append(el('h3','','Conversation branches'));
      const shown=new Set();
      function visit(c,depth) {
        if (shown.has(c.id)) return;
        shown.add(c.id);
        const row=button(c.title,()=>{close();app.openChat(c.id)},depth?'git':'agents','x-row');
        row.style.paddingLeft=7+Math.min(depth,6)*14+'px';
        row.classList.toggle('current',c.id===app.active);
        row.append(el('small','',['waiting','incomplete'].includes(c.status) ? 'Reply received' : c.status));
        groups.append(row);
        for (const child of branches) if (child.parent_id===c.id) visit(child,depth+1);
      }
      for (const root of all) if (!ids.has(root.parent_id)) visit(root,0);
    }
    return;
  }
  if (agentError) groups.append(empty('Could not refresh subagents','Use Refresh to try again.'));
  if (!agents.length && !agentError) {
    if (!owner) groups.append(empty('No conversation selected','Open a conversation to see its subagents.'));
    else if (!agentKey) groups.append(el('p','x-note','Loading…'));
    else groups.append(empty('No subagents in this conversation','Use + to start an independent task. Delegated agents also appear here.'));
  }
  for(const [status,label] of [['running','Active'],['queued','Queued'],['done','Done'],['error','Failed'],['stopped','Stopped'],['reply','Replies'],['unknown','Status unknown']]) {
    const rows=agents.filter(a=>a.status===status);
    if (!rows.length) continue;
    if (status!=='running') rows.sort((a,b)=>(b.finished_at||b.created_at)-(a.finished_at||a.created_at));
    const order=cardOrders.get(owner+':'+status);
    if (order) {
      const ranks=new Map(order.map((id,i)=>[id,i]));
      rows.sort((a,b)=>(ranks.get(a.id) ?? -1)-(ranks.get(b.id) ?? -1));
    }
    const section=el('section','agent-group');
    section.dataset.group=status;
    section.append(el('h3','',label+' · '+rows.length));
    for (const a of rows) {
      const row=el('details','agent-card'), top=el('summary'), clock=app.agentClock(a,statusLabel[status]), live=status==='running';
      row.dataset.agent=a.id;
      prepareAgentDrag(top,a);
      row.dataset.state=status;
      row.open=opened.has(a.id);
      const name=agentName(a);
      const desc=a.summary?.slice(0,240) || a.latest || statusLabel[status];
      top.append(mark(agents.indexOf(a),live),el('strong','truncate',name),clock,el('span','agent-result',desc));
      const info=el('div','agent-info');
      info.append(el('div','',statusLabel[status]+(status==='queued'?' · Queued ':' · Started ')+stamp(a.created_at)+(a.finished_at?' · Finished '+stamp(a.finished_at):'')));
      info.append(button(a.chat_id?'Open sub-session':live?'Follow live':'View details',()=>{
        if (a.chat_id) {close();jumpTo(a.chat_id,a.request_id)}
        else document.dispatchEvent(new CustomEvent('kestir:inspectagent',{detail:{chatId:owner,agentId:a.id}}));
      },'right'));
      row.append(top,info);
      section.append(row);
    }
    groups.append(section);
  }
  if (focus) Array.from(groups.querySelectorAll('details')).find(d=>d.dataset.agent===focus)?.firstChild.focus({preventScroll:true});
  list.scrollTop=scroll;
}
function agentName(a,rows=agents) {
  if (a.chat_id) return a.name;
  const name=a.name.replace(/[_-]+/g,' ').trim()
    .replace(/\bmacos\b/gi,'macOS').replace(/\bwindows\b/gi,'Windows')
    .replace(/\bgithub\b/gi,'GitHub').replace(/\bcodex\b/gi,'Codex');
  const fallback=['Codex subagent','Claude subagent'].includes(name);
  if (a.summary && (fallback || !name.includes(' '))) {
    // Prefer a concrete public result to an opaque nickname. Never use tool arguments.
    const line=a.summary.split(/[.!?]\s|\n/)[0].replace(/^[#* -]+|[*]+$/g,'').trim();
    if (line.length>=12 && line.split(/\s+/).length>=3) {
      return line.length<=64 ? line : line.slice(0,64).replace(/\s+\S*$/,'')+'…';
    }
  }
  if (fallback) return name+' '+(rows.indexOf(a)+1);
  return name.startsWith('macOS') ? name : name.charAt(0).toUpperCase()+name.slice(1);
}
// A child can finish while another chat is open. Refresh only owners with
// unfinished sidebar rows. Never let a background request update the preview.
const background=new Map();
function syncSidebar(cid,rows) {
  // Earlier attempts remain inspectable in Subagents, not as duplicate
  // unresolved tasks under a newer delegation. The API sorts by run.
  const latest=rows.find(a=>!a.chat_id)?.request_id;
  const temporary=rows.filter(a=>!a.chat_id && (a.status!=='unknown' || a.request_id===latest));
  app.setSidebarAgents?.(cid,temporary.map(a=>({id:a.id,name:agentName(a,rows),status:a.status,
    hasReport:!!a.summary,created_at:a.created_at,finished_at:a.finished_at})));
  if (temporary.some(a=>['running','queued'].includes(a.status))) background.set(cid,0);
  else background.delete(cid);
}
async function refreshInactive() {
  if (document.hidden) return;
  for (const [cid,pending] of background) {
    if (pending || cid===app.active) continue;
    if (!app.chats.some(c=>c.id===cid)) {background.delete(cid);continue}
    const request=app.api('subagents/'+encodeURIComponent(cid));
    background.set(cid,request);
    request.then(data=>{
      if (cid!==app.active && background.get(cid)===request) syncSidebar(cid,data.agents||[]);
    }).catch(()=>{}).finally(()=>{
      if (background.get(cid)===request) background.set(cid,0);
    });
  }
}
setInterval(refreshInactive,2500);
let inspected=null;
function selectedAgentRow() {
  return Array.from(get('chats').querySelectorAll('.sidebar-agent')).find(b=>
    b.dataset.ownerId===inspected.chatId && b.dataset.agentId===inspected.agentId);
}
// Sidebar refreshes rebuild the buttons while the preview stays open.
const selection=new MutationObserver(()=>selectedAgentRow()?.setAttribute('aria-current','true'));
function dismissAgent(restore=true) {
  if (!inspected) return false;
  selection.disconnect();
  const row=selectedAgentRow();
  row?.removeAttribute('aria-current');
  inspected=null;
  get('agent-preview').remove();
  get('main').classList.remove('inspecting-agent');
  if (restore) {
    (row?.getClientRects().length ? row : get('messages')).focus({preventScroll:true});
    app.readVisibleReply();
  }
  return true;
}
window.kestirDismissAgent=()=>dismissAgent();
document.addEventListener('kestir:navigate',()=>dismissAgent(false));
get('composer').addEventListener('submit',event=>{
  if (inspected) {event.preventDefault(); event.stopImmediatePropagation()}
},true);
function renderActivity(view,a,running) {
  const {activity,steps,log}=view;
  const {entries=[],plan=[],truncated}=activity || {};
  const planKey=JSON.stringify(plan);
  steps.toggleAttribute('data-running',running);
  if (steps.key!==planKey) {
    steps.key=planKey;
    steps.hidden=!plan.length;
    const list=app.planList(plan,steps.querySelector('ol') || undefined);
    if (!list.parentNode) steps.append(list);
  }
  const last=entries.at(-1);
  // A Claude text block can also be the structured result. Display it once.
  const visible=a.summary && last?.note===a.summary ? entries.slice(0,-1) : entries;
  const items=truncated ? [{older:true},...visible] : visible;
  let index=0;
  for (const entry of items) {
    const key=JSON.stringify([entry,entry.fact?.status==='running' && running]);
    const old=log.children[index++];
    if (old?.key===key) continue;
    let item;
    if (entry.fact) {
      const fact=entry.fact, status=!running && fact.status==='running'?'unknown':fact.status;
      item=app.toolRow({name:fact.title,fact,status,t:entry,count:1});
    } else {
      item=el('li',entry.older?'small':'agent-note',entry.older?'Showing the latest steps.':entry.note);
    }
    item.key=key;
    if (old) old.replaceWith(item); else log.append(item);
  }
  while (log.children.length>index) log.lastChild.remove();
  return !!(index || plan.length);
}
function refreshPreview() {
  if (!inspected) return;
  if (inspected.chatId!==app.active) {dismissAgent(false); return}
  const {chatId,agentId,title,times,summary,caption,context,original,thread,steps,log,retry}=inspected;
  const a=owner===app.active && agents.find(row=>!row.chat_id && row.id===agentId);
  retry.hidden=!agentError;
  if (!a) {
    title.textContent='Subagent';
    caption.hidden=context.hidden=steps.hidden=original.hidden=true;
    times.replaceChildren();
    log.replaceChildren();
    summary.hidden=false;
    summary.textContent=agentError?'Could not load this agent.':!agentKey?'Loading…':'This agent is no longer available.';
    return;
  }
  const running=['running','queued'].includes(a.status);
  const follow=thread.scrollHeight-thread.scrollTop-thread.clientHeight<48;
  const label=statusLabel[a.status] || statusLabel.unknown;
  title.replaceChildren(mark(agents.indexOf(a),a.status==='running'),el('span','',agentName(a)));
  times.dataset.state=a.status;
  times.replaceChildren(app.agentClock(a,label));
  if (a.finished_at || a.status==='running') times.append(el('strong','',label));
  if (a.created_at && !a.finished_at) times.append(el('span','',(a.status==='queued'?'Queued ':'Started ')+stamp(a.created_at)));
  if (a.finished_at) times.append(el('span','','Finished '+stamp(a.finished_at)));
  if (agentError) times.append(el('span','','Could not refresh activity.'));
  const parent=app.chat?.id===chatId && app.chat.messages.find(m=>m.request_id===a.request_id);
  const text=parent?.text || inspected.parentText || '';
  context.hidden=!text;
  if (context.textContent!==text) context.textContent=text;
  steps.parentElement.dataset.status=a.status;
  const hasActivity=renderActivity(inspected,a,running);
  caption.hidden=!a.summary;
  caption.textContent=a.summary_kind==='answer'?'Result':'Summary';
  summary.hidden=running && hasActivity && !a.summary;
  summary.classList.toggle('agent-empty',!a.summary);
  if (a.summary) app.renderReply(summary,a.summary);
  else summary.textContent=running ? 'Waiting for the first update. Results will appear here.' :
    a.status==='done' && a.summary_kind==='withheld' ? 'Answer received. Preview hidden for privacy.' :
    a.status==='done' ? 'The provider reported completion without a separate answer. See the parent conversation for the report.' :
    a.status==='stopped' ? (hasActivity?'Stopped before a final answer.':'Stopped. No activity was saved for this run.') :
    a.status==='unknown' ? 'No separate answer was saved for this agent.' :
    'The provider did not return a result. See the parent conversation for details.';
  original.hidden=!a.request_id;
  original.onclick=()=>{dismissAgent(false); jumpTo(chatId,a.request_id)};
  if (a.summary && hasActivity && summary.getBoundingClientRect().top+thread.scrollTop>thread.getBoundingClientRect().bottom) {
    const jump=button('Jump to result',()=>{caption.scrollIntoView({block:'start'}); summary.focus({preventScroll:true})},'down');
    times.append(jump);
  }
  if (follow && (running || inspected.wasRunning)) thread.scrollTop=thread.scrollHeight;
  // Refresh the existing sidebar timers and the newly mounted clock on the same tick.
  if (running) app.tickDurations();
  inspected.wasRunning=running;
}
document.addEventListener('kestir:inspectagent',event=>{
  const {chatId,agentId}=event.detail || {};
  if (!agentId || !app.chats.some(c=>c.id===chatId)) return;
  dismissAgent(false);
  if (chatId!==app.active) app.openChat(chatId);
  const preview=el('section'), top=el('div','agent-return'), thread=el('div','agent-thread');
  const back=button('Back to chat',()=>dismissAgent(),'back'), article=el('article','turn');
  const title=el('h2'), times=el('div','agent-times'), summary=el('div','reply agent-answer'), footer=el('footer');
  const caption=el('h3'), context=el('div','user agent-context');
  const log=el('ol','tool-list agent-log'), steps=el('section','work-plan');
  log.setAttribute('aria-label','Agent activity');
  const retry=button('Retry',()=>syncAgents(true),'refresh');
  retry.hidden=steps.hidden=true;
  context.setAttribute('aria-label','Parent message');
  const original=button('View original message',null,'open');
  preview.id='agent-preview';
  preview.setAttribute('aria-label','Subagent details');
  thread.tabIndex=0;
  log.setAttribute('aria-live','polite');
  summary.setAttribute('aria-live','polite');
  summary.tabIndex=-1;
  top.append(back,el('span','truncate',app.chats.find(c=>c.id===chatId)?.title));
  footer.append(retry,original);
  article.append(context,title,times,steps,log,caption,summary,footer);
  thread.append(article);
  preview.append(top,thread);
  inspected={chatId,agentId,title,times,summary,caption,context,original,steps,log,thread,retry};
  selectedAgentRow()?.setAttribute('aria-current','true');
  selection.observe(get('chats'),{childList:true,subtree:true});
  get('main').classList.add('inspecting-agent');
  get('main').append(preview);
  if (current()) close();
  if (!get('scrim').hidden) app.sidebar(false);
  refreshPreview();
  syncAgents();
  back.focus({preventScroll:true});
});
async function syncAgents(force=false) {
  const cid=app.active, ticket=++agentTicket;
  clearTimeout(agentTimer);
  if (inspected && inspected.chatId!==cid) dismissAgent(false);
  if (owner!==cid) {
    owner=cid; agents=[]; agentKey=''; agentError=false;
    updateHeader();
    showAgents();
  }
  if (!cid || document.hidden) return;
  try {
    const view=inspected;
    const data=await app.api('subagents/'+encodeURIComponent(cid)+(view?'/'+encodeURIComponent(view.agentId):''));
    if (ticket!==agentTicket || cid!==app.active) return;
    const next=data.agents||[], key=JSON.stringify(next);
    const changed=key!==agentKey || agentError || force;
    if (changed) {
      agents=next.map(a=>a.chat_id && ['waiting','incomplete'].includes(a.status) ? {...a,status:'reply'} : a);
      agentKey=key; agentError=false;
      syncSidebar(cid,agents);
      updateHeader(); showAgents();
    }
    if (view && view===inspected) {
      const signature=JSON.stringify([data.activity,data.parent_text]);
      if (changed || view.signature!==signature) {
        view.activity=data.activity;
        view.parentText=data.parent_text;
        view.signature=signature;
        refreshPreview();
      }
    }
  } catch {
    if (ticket!==agentTicket || cid!==app.active) return;
    agentError=true;
    refreshPreview();
    updateHeader();
    showAgents();
  }
  if (ticket===agentTicket && ((inspected && agentError) || app.chat?.status==='running' || agents.some(a=>['running','queued'].includes(a.status))))
    agentTimer=setTimeout(syncAgents,1300);
}
document.addEventListener('visibilitychange',()=>syncAgents());
document.addEventListener('kestir:chat',()=>{
  if (current()==='agents') {plus.disabled=!app.chat || app.sending;plus.hidden=!app.active}
  syncAgents();
});
document.addEventListener('kestir:workspace',()=>{plus.disabled=!app.chat || app.sending});
updateHeader();

const display=n=>n.toLocaleString();
const dateLabel=(date,opts)=>date.toLocaleDateString(undefined,opts);
const iso=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
const calendar=s=>new Date(s+'T12:00:00');
const units=(n,unit)=>display(n)+' '+unit+(n===1?'':'s');
const measures={total:'Prompts',tokens:'Total tokens',input_tokens:'Input tokens',output_tokens:'Output tokens'};
const providerNames={codex:'Codex',claude:'Claude'};
let measure='total';
const amount=n=>n==null ? 'N/A' : display(n);
function sum(records) {
  const values={total:0,completed:0,errors:0,stopped:0,measured:0,characters:0,input_tokens:null,output_tokens:null};
  for (const r of records) {
    for(const key of ['total','completed','errors','stopped','measured','characters']) values[key]+=r[key]||0;
    for(const key of ['input_tokens','output_tokens']) if (r[key]!=null) values[key]=(values[key]??0)+r[key];
  }
  values.tokens=values.input_tokens==null || values.output_tokens==null ? null : values.input_tokens+values.output_tokens;
  values.pending=values.total-values.completed-values.errors-values.stopped;
  return values;
}
function byProvider(records) {
  return Object.fromEntries(Object.keys(providerNames).map(id=>[id,sum(records.filter(r=>r.provider===id))[measure]]));
}
function groupedUsage(rows,key) {
  const groups=new Map();
  for (const row of rows) {
    const id=key(row);
    if (!groups.has(id)) groups.set(id,[]);
    groups.get(id).push(row);
  }
  return Array.from(groups.values(),group=>({...group[0],...sum(group)}))
    .sort((a,b)=>(b[measure]??-1)-(a[measure]??-1) || b.total-a.total);
}
function modelTable(rows,stats,bucket) {
  const section=el('section','metric-models'), table=el('table'), head=table.createTHead().insertRow();
  section.append(el('h3','',bucket ? 'Models · '+bucket.label : 'Models'));
  for(const [key,label] of [['model','Model'],['total','Prompts'],['input_tokens','Input'],['output_tokens','Output'],['tokens','Total tokens']]) {
    const cell=el('th',key.endsWith('_tokens')?'token-detail':'',label);
    cell.scope='col';
    head.append(cell);
  }
  const models=groupedUsage(rows,row=>row.provider+'/'+(row.model||''));
  const tbody=table.createTBody();
  for(const model of models) {
    const row=tbody.insertRow(), name=el('th','',model.model||'Provider default');
    name.scope='row';
    const provider=el('span','provider');
    provider.append(el('i','swatch '+model.provider),providerNames[model.provider]);
    name.append(provider);
    row.append(name,el('td','',display(model.total)),el('td','token-detail',amount(model.input_tokens)),
      el('td','token-detail',amount(model.output_tokens)),el('td','',amount(model.tokens)));
    if (model.tokens!=null) row.lastChild.append(el('span','compact-usage',display(model.input_tokens)+' in / '+display(model.output_tokens)+' out'));
  }
  if (rows.length) {
    section.append(table,el('p','metric-hint',stats.measured ?
      'Token counts include only runs with reported usage. One run can include several prompts.' :
      'No token usage was reported for these prompts.'));
  } else section.append(el('p','metric-hint','No prompts on this date.'));
  return section;
}
function series(records,span) {
  const today=new Date(), start=calendar(iso(today)), end=iso(today);
  start.setDate(start.getDate()-(span||7)+1);
  const from=span ? iso(start) : records[0]?.day||iso(start);
  const to=span ? end : records.at(-1)?.day>end ? records.at(-1).day : end;
  const first=calendar(from), last=calendar(to);
  const months=(last.getFullYear()-first.getFullYear())*12+last.getMonth()-first.getMonth();
  const level=months>=30 ? 4 : (last-first)>31.1*86400000 ? 7 : 10;
  const map=new Map();
  if (level<=7) first.setDate(1);
  if (level===4) first.setMonth(0);
  for (let d=first;iso(d).slice(0,level)<=to.slice(0,level);) {
    const key=iso(d).slice(0,level), year=d.getFullYear();
    const label=level===4 ? String(year) : level===7 ? dateLabel(d,{month:'short',year:'numeric'}) :
      dateLabel(d,{month:'short',day:'numeric',year:'numeric'});
    const tick=level===4 ? String(year) : level===7 ? dateLabel(d,{month:'short',year:'2-digit'}) :
      dateLabel(d,{month:'short',day:'numeric'});
    map.set(key,{key,label,tick,rows:[]});
    if (level===4) d.setFullYear(year+1);
    else if (level===7) d.setMonth(d.getMonth()+1);
    else d.setDate(d.getDate()+1);
  }
  for(const record of records) if (record.day>=from && record.day<=to)
    map.get(record.day.slice(0,level))?.rows.push(record);
  const buckets=Array.from(map.values());
  for(const b of buckets) {b.stats=sum(b.rows);b.split=byProvider(b.rows)}
  return buckets;
}
let span=30, selected='', report, reportTicket=0, shownChats=8, lastFilter;
const metrics=el('div','metrics');
function drawStats() {
  const focused=document.activeElement, key=focused.dataset.metric, scroll=body.scrollTop;
  const days=series(report.days,span), rows=days.flatMap(b=>b.rows), totals=sum(rows);
  const bucket=days.find(b=>b.key===selected);
  if (!bucket) selected='';
  const block=el('div','metric-heading'), ranges=el('div','metric-range');
  ranges.setAttribute('role','group'); ranges.setAttribute('aria-label','Date range');
  for(const [size,label] of [[7,'7 days'],[30,'30 days'],[0,'All time']]) {
    const item=button(label,()=>{span=size;selected='';drawStats()});
    item.dataset.metric='range-'+size;
    item.setAttribute('aria-pressed',String(span===size));
    ranges.append(item);
  }
  block.append(el('h2','','All conversations'),ranges);
  metrics.replaceChildren(block);
  if (!body.contains(metrics)) body.replaceChildren(metrics);
  if (totals.total) {
    const choices=el('div','metric-totals'), line=el('div','metric-line'), legend=el('div','metric-legend');
    choices.setAttribute('role','group');
    choices.setAttribute('aria-label','Chart metric');
    for (const [id,label] of Object.entries(measures)) {
      const choice=button(label,()=>{measure=id;drawStats()},null,id==='total'?'metric-meta':'');
      choice.dataset.metric='measure-'+id;
      choice.setAttribute('aria-pressed',String(measure===id));
      choice.setAttribute('aria-label',label+', '+amount(totals[id]));
      choice.title='Chart '+label.toLowerCase();
      choice.append(el('strong',totals[id]==null?'unreported':'',amount(totals[id])));
      choices.append(choice);
    }
    const split=byProvider(rows);
    for (const [provider,label] of Object.entries(providerNames)) {
      const row=el('span');
      row.append(el('i','swatch '+provider),label+' '+amount(split[provider]));
      legend.append(row);
    }
    if (days.some(b=>b.stats.total && b.stats[measure]==null)) {
      const row=el('span');
      row.append(el('i','swatch unreported'),'No token data');
      legend.append(row);
    }
    const note=totals.measured ? units(totals.measured,'measured run') : 'No token usage reported';
    line.append(legend,el('p','metric-hint',units(totals.characters,'prompt character')+' · '+note));
    const plot=el('div','metric-plot'), bars=el('div','metric-bars');
    bars.setAttribute('role','group');
    bars.setAttribute('aria-label',measures[measure]+' by date. Select a bar to see conversations.');
    const peak=Math.max(1,...days.map(b=>b.stats[measure]??0));
    const base=10**Math.floor(Math.log10(peak));
    const step=Math.max(1,Math.ceil(peak/base*2.5)*base/10);
    const interval=Math.ceil(step), high=interval*Math.ceil(peak/interval);
    for(let n=0;n<=high;n+=interval) {
      const guide=el('div','metric-guide');
      guide.style.bottom=(n/high*100)+'%';
      guide.append(el('span','',n.toLocaleString(undefined,{notation:'compact'})));
      plot.append(guide);
    }
    const selection=el('div','metric-selection'), hint=el('span');
    const rangeText=days[0].label+(days.length===1 ? '' : ' - '+days.at(-1).label);
    const metricText=n=>n==null ? 'N/A' : units(n,measures[measure].toLowerCase().slice(0,-1));
    const describe=b=>{
      if (!b.stats.total) return b.label+' · No prompts';
      if (b.stats[measure]==null) return b.label+' · '+units(b.stats.total,'prompt')+' · No token usage reported';
      return b.label+' · '+metricText(b.stats[measure])+' · Codex '+amount(b.split.codex)+' · Claude '+amount(b.split.claude);
    };
    const show=b=>{hint.textContent=b ? describe(b) : rangeText};
    show(bucket);
    selection.append(hint);
    if (bucket) {
      const clear=button('Clear selection',()=>{selected='';drawStats();metrics.querySelector('[aria-pressed=true]')?.focus()},'close');
      selection.append(clear);
    }
    if (days.length<=7) bars.classList.add('short-range');
    const ticks=days.length>7 ? 4 : Math.max(1,days.length-1);
    const marks=new Map(Array.from({length:ticks+1},(_,i)=>[Math.round(i*(days.length-1)/ticks),i]));
    days.forEach((b,i)=>{
      const item=el('button','bucket');
      item.type='button';
      item.dataset.metric=b.key;
      item.title=describe(b);
      item.setAttribute('aria-label',item.title);
      item.setAttribute('aria-pressed',String(b===bucket));
      item.onmouseenter=item.onfocus=()=>{if (!bucket) show(b)};
      item.onmouseleave=item.onblur=()=>show(bucket);
      item.onclick=()=>{selected=b===bucket?'':b.key;drawStats()};
      if (b.stats.total && b.stats[measure]==null) item.append(el('span','unreported'));
      else if (b.stats.total && b.stats[measure]===0) item.append(el('span','zero','0'));
      for(const [provider,n] of Object.entries(b.split)) {
        if (!n) continue;
        const segment=el('span','segment '+provider);
        segment.style.height=(100*n/high)+'%';
        item.append(segment);
      }
      item.lastElementChild?.classList.add('cap');
      if (marks.has(i)) {
        const major=i===0 || i===Math.round((days.length-1)/2) || i===days.length-1;
        item.append(el('span','tick'+(major?' major':''),b.tick));
      }
      bars.append(item);
    });
    plot.append(bars);
    const bottom=el('div','metric-bottom'), outcomes=el('section'), chats=el('section');
    const filtered=bucket?bucket.rows:rows, stats=bucket?bucket.stats:totals;
    const track=el('div','metric-track'), list=el('div','metric-outcomes');
    for (const [id,label] of [['completed','Completed'],['errors','Errors or interruptions'],['stopped','Stopped'],['pending','In progress or queued']]) {
      const n=stats[id];
      if (n) {
        const part=el('span',id);
        part.style.flex=String(n);
        track.append(part);
      }
      const row=el('div'), labelCell=el('span');
      labelCell.append(el('i','metric-key '+id),label);
      row.append(labelCell,el('span','',display(n)));
      list.append(row);
    }
    const ranked=groupedUsage(filtered,row=>row.chat_id);
    outcomes.append(el('h3','','Prompt status'),track,list);
    chats.append(el('h3','','Conversations · '+display(ranked.length)));
    if (!ranked.length) chats.append(el('p','metric-hint','No messages on this date.'));
    const more=button('Show more',()=>fill(), 'down');
    const filter=span+'|'+selected+'|'+measure;
    if (filter!==lastFilter) shownChats=8;
    lastFilter=filter;
    let index=0;
    function fill(limit=index+8) {
      more.remove();
      for(const chat of ranked.slice(index,limit)) {
        const id=chat.chat_id, value=measure==='total' ? units(chat.total,'message') : metricText(chat[measure]);
        const title=report.titles[id]||'Untitled conversation';
        const row=button(title,()=>{close();app.openChat(id)},null,'metric-chat');
        row.dataset.metric='chat-'+id;
        row.setAttribute('aria-label',title+', '+value);
        row.append(el('small','',value),svg('right'));
        chats.append(row);
      }
      shownChats=index=limit;
      if (index<ranked.length) chats.append(more);
    }
    fill(shownChats);
    bottom.append(outcomes,chats);
    metrics.append(choices,line,plot,selection,modelTable(filtered,stats,bucket),bottom);
  } else metrics.append(empty('No messages yet',report.days.length ? 'Try another date range to see earlier conversations.' :
    'Send a message to see activity by date and provider.'));
  metrics.append(el('p','metric-hint','Includes archived chats and imported history. Copies inherited by branches are excluded.'));
  if (key) Array.from(metrics.querySelectorAll('[data-metric]')).find(el=>el.dataset.metric===key)?.focus({preventScroll:true});
  body.scrollTop=scroll;
}
async function analytics() {
  const ticket=++reportTicket;
  for (const item of modes.children)
    item.setAttribute('aria-pressed',String((item.dataset.view==='machines')===showMachines));
  if (showMachines) return machines.show();
  if (!metrics.isConnected) body.replaceChildren(el('p','x-note','Loading…'));
  try {
    const data=await app.api('analytics');
    if (ticket!==reportTicket || current()!=='analytics') return;
    if (metrics.isConnected && JSON.stringify(report)===JSON.stringify(data)) return;
    report=data;
    drawStats();
  } catch {
    if (ticket!==reportTicket || current()!=='analytics') return;
    body.replaceChildren(empty('Analytics unavailable','Use Refresh to try again.'));
  }
}
document.addEventListener('kestir:list',()=>{
  if (current()==='analytics') {
    if (showMachines) machines.updateJobs();
    else analytics();
  }
  // Removing the final parallel chat must also clear its count.
  if (app.active && (agents.some(a=>a.chat_id) || app.chats.some(c=>c.is_subsession && c.parent_id===app.active))) syncAgents();
  if (current()==='agents' && tree.getAttribute('aria-pressed')==='true') showAgents();
});
return {layout, analytics, agentSummary, openAgents(){showAgents();syncAgents(true)}};
};
