// Desktop Analytics. Only opening Machines starts the read-only device checks.
'use strict';
window.kestirMachines=function({app,el,svg,button,body,close}) {
const style=el('style');
style.textContent=`
.machine-page {--warn:#925309; --critical:var(--error); --track:var(--divider); --card:var(--side)}
:root[data-theme=dark] .machine-page {--warn:#edb673; --track:#383838; --card:#141414}
.machine-page .metric-heading {margin:8px 0 22px}
.machine-page .metric-heading h2 {margin-bottom:4px}
.machine-page .metric-range button {min-width:44px}
.machine-actions,.device-top,.device-meta,.device-net,.device-jobs,.device-status,.device-gauge>span,.trend-label,.machine-detail-heading {
  display:flex; align-items:center; gap:8px
}
.machine-actions {flex-wrap:wrap; gap:12px}
.machine-actions .x-link {font-size:13px}
.device-grid {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr)); gap:14px; align-items:stretch}
.device {display:flex; flex-direction:column; justify-content:start; align-items:stretch; gap:13px; padding:17px 18px 15px;
  min-width:0; width:100%; text-align:left; border-radius:14px; background:var(--card); --mark:var(--mac-mark)}
.device[data-kind=windows] {--mark:var(--pc-mark)}
.device[data-kind=linux] {--mark:var(--cloud-mark)}
.device[aria-pressed=true] {box-shadow:inset 0 0 0 1.5px color-mix(in srgb,var(--ink) 66%,transparent)}
.device:focus-visible {outline-offset:2px}
.device-top strong {font-size:16px; font-weight:550; letter-spacing:-.25px}
.device-top svg {color:var(--mark); width:20px; height:20px}
.device-status {gap:5px; font-size:12px; color:var(--dim); margin-left:auto; flex:none; white-space:nowrap}
.device-status:before {content:''; width:7px; height:7px; border-radius:50%; background:currentColor}
.device-status.is-online {color:var(--pc-mark)}
.device-status.is-offline,.machine-page .critical {color:var(--critical)}
.machine-page .warn {color:var(--warn)}
.device-meta,.device-jobs,.device-net,.trend-label {justify-content:space-between; color:var(--dim); font-size:12px}
.device-meta {margin-top:-7px; flex-wrap:wrap; gap:3px 6px}
.device-jobs {background:var(--bg); padding:7px 11px; border-radius:7px; gap:5px}
.device-jobs span:first-child {color:var(--ink)}
.device-jobs>svg {width:13px; height:13px; margin-left:auto}
.device-gauge {display:grid; gap:6px; font-size:13px}
.device-gauge>span {justify-content:space-between; align-items:baseline; gap:4px; flex-wrap:wrap}
.device-gauge small {font-size:11.5px; color:var(--dim); font-weight:400; margin-left:auto}
.device-gauge b {min-width:48px; text-align:right; font-weight:550}
.device-track {display:block; height:5px; background:var(--track); border-radius:5px; overflow:hidden}
.device-track i {display:block; height:100%; background:var(--mark); border-radius:inherit}
.device-gauge.warn .device-track i,.device-gauge.critical .device-track i {background:currentColor}
.device-net {border-top:1px solid var(--divider); padding-top:11px; flex-wrap:wrap; gap:4px}
.device-net>span:last-child {color:var(--ink)}
.device-message {min-height:75px; font-size:13px; color:var(--dim); line-height:1.55; margin-block:auto; display:grid; gap:4px; align-content:center}
.device-message b {color:var(--ink); font-weight:500}
.device-trend {display:grid; margin-top:auto; gap:6px}
.trend-label {font-size:11.5px; flex-wrap:wrap; gap:4px}
.machine-trace {display:block; width:100%; height:43px; color:var(--mark); overflow:visible}
.machine-trace path {vector-effect:non-scaling-stroke; stroke-width:1.6px}
.machine-trace path.area {fill:currentColor; fill-opacity:.12; stroke:none}
.machine-trace .dot {stroke-width:5px; stroke-linecap:round}
.device-grid:has(.device:only-child) {grid-template-columns:1fr}
.device:only-child {display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:17px 26px; align-items:center}
.device:only-child :is(.device-top,.device-meta,.device-message,.device-net) {grid-column:1/-1}
.device:only-child .device-meta {justify-content:start; gap:14px}
.device:only-child .device-jobs {grid-area:1/3/3/4}
.device:only-child :is(.device-top,.device-meta) {grid-column:1/3}
.device:only-child .device-net {justify-content:start; gap:16px}
.device:only-child .device-trend {display:none}
.machine-detail {margin-top:26px; --mark:var(--ink)}
.machine-detail-heading {justify-content:space-between; flex-wrap:wrap; margin-bottom:12px}
.machine-detail h3,.machine-work h3 {font-weight:550; font-size:15px; letter-spacing:-.2px; overflow-wrap:anywhere}
.machine-detail .metric-range {flex-wrap:wrap}
.machine-detail .metric-range button {padding:0 10px; min-width:0}
.machine-chart {position:relative; margin:21px 9px 31px 43px; height:clamp(100px,16vh,180px); isolation:isolate}
.machine-chart .machine-trace {height:100%}
.machine-ticks {display:flex; justify-content:space-between; margin-top:8px; color:var(--dim); font-size:11px}
.machine-work {margin-top:25px; padding:17px 0; border-top:1px solid var(--line)}
.machine-work .metric-hint {margin-top:7px}
.machine-work .metric-chat small {color:var(--dim)}
.machine-work .metric-chat small.active {color:var(--pc-mark)}
.machine-chart .metric-guide span {font-size:10.5px}
.machine-last {margin-top:22px; color:var(--dim); font-size:12px; line-height:1.6}
.machine-page .chart-value {font-size:12px; line-height:1.5; color:var(--dim); min-height:18px}
.machine-chart .cursor {position:absolute; inset-block:0; width:1px; background:var(--dim); pointer-events:none}
.machine-chart .cursor:after {content:''; position:absolute; width:7px; height:7px; border-radius:50%; background:var(--mark); top:var(--y); transform:translate(-3px,-50%)}
.machine-alerts {display:flex; align-items:center; gap:4px 12px; flex-wrap:wrap}
.machine-alerts button {gap:6px; font-size:12px; padding:3px 4px; max-width:100%}
.machine-alerts svg {height:14px; width:14px}
.machine-alerts .truncate {max-width:250px}
.machine-page .device-issue {font-size:13px; margin-bottom:8px}
@container analytics (max-width:825px) {
  .device-grid:has(.device:nth-child(3)) {display:flex; overflow-x:auto; scroll-snap-type:x mandatory; padding:3px 3px 9px; margin:-3px; gap:10px; scrollbar-width:thin}
  .device-grid:has(.device:nth-child(3)) .device {flex:0 0 clamp(248px,45%,310px); scroll-snap-align:center}
}
@container analytics (max-width:620px) {
  .device-grid:has(.device:nth-child(2)) {display:flex; overflow-x:auto; scroll-snap-type:x mandatory; padding:3px 3px 9px; margin:-3px; gap:10px; scrollbar-width:thin}
  .device-grid:has(.device:nth-child(2)) .device {flex:0 0 min(87%,320px); scroll-snap-align:center}
  .device,.device:only-child {display:flex; align-items:stretch; gap:13px; padding:15px}
  .device:only-child .device-meta,.device:only-child .device-net {justify-content:space-between; gap:4px}
  .machine-page .metric-heading {margin-bottom:16px}
  .machine-detail {margin-top:17px}
  .machine-detail .metric-range button {padding:0 7px}
  .device-gauge small {font-size:11px}
}
`;
document.head.append(style);

const page=el('div','metrics machine-page');
const ranges={'1h':'1 hour','24h':'24 hours','7d':'7 days','30d':'30 days'};
const measures={cpu:'CPU',memory:'Memory',disk:'Disk',rx:'Received',tx:'Sent'};
const samples=new Map();
let visible=false, generation=0, jobTicket=0, timer, period='1h', measure='cpu', selected='', rows=[], jobKey='';
const pct=n=>Number.isFinite(n) ? n.toFixed(1).replace(/\.0$/,'')+'%' : 'N/A';
function bytes(n) {
  if (!Number.isFinite(n)) return 'N/A';
  const unit=Math.max(0,Math.min(5,Math.floor(Math.log(n||1)/Math.log(1000))));
  return Number((n/1000**unit).toFixed(unit && n<100*1000**unit ? 1:0))+' '+['B','kB','MB','GB','TB','PB'][unit];
}
const rate=n=>Number.isFinite(n) ? bytes(n)+'/s' : 'N/A';
const duration=n=>n>=86400 ? Math.floor(n/86400)+'d '+Math.floor(n/3600%24)+'h' :
  n>=3600 ? Math.floor(n/3600)+'h '+Math.floor(n/60%60)+'m' : Math.floor(n/60)+'m';
const clock=t=>new Date(t*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});
const date=t=>new Date(t*1000).toLocaleString([],{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
const hostName=(row,data)=>data?.metrics?.name || (row.id==='mac' ? row.system==='Windows'?'This PC':'This Mac' :
  row.id==='pc' ? 'Windows PC' : 'Linux server');
const color=row=>row.system==='Windows'?'var(--pc-mark)':row.system==='Linux'?'var(--cloud-mark)':'var(--mac-mark)';
function group(label,choices,active,choose) {
  const box=el('div','metric-range');
  box.setAttribute('role','group');box.setAttribute('aria-label',label);
  for (const [id,title] of Object.entries(choices)) {
    const item=button(title,()=>choose(id));
    item.dataset.control=id;
    item.setAttribute('aria-pressed',String(id===active));
    box.append(item);
  }
  return box;
}

function gauge(key,data) {
  const n=data[key], limit=key==='disk'?85:90;
  const level=n>=(key==='disk'?95:key==='memory'?97:101)?'critical':n>=limit?'warn':'';
  const row=el('span','device-gauge '+level), top=el('span'), track=el('span','device-track'), bar=el('i');
  const sub=key==='cpu' ? data.cores ? data.cores+' logical cores' : '' :
    Number.isFinite(n) ? bytes(data[key+'_used'])+' / '+bytes(data[key+'_total']) : '';
  top.append(el('span','',measures[key]),el('small','',sub),el('b','',pct(n)));
  bar.style.width=(n||0)+'%';
  track.append(bar);
  row.append(top,track);
  return row;
}
function trace(data,key,high=100) {
  const graphic=svg('activity');
  graphic.replaceChildren();
  graphic.setAttribute('class','machine-trace');
  graphic.setAttribute('viewBox','0 0 600 100');
  graphic.setAttribute('preserveAspectRatio','none');
  const paths={area:'',line:'',dot:''};
  let run=[], last;
  function flush() {
    if (run.length===1) paths.dot+='M'+run[0]+'h0';
    if (run.length>1) {
      const curve='M'+run.join('L');
      paths.line+=curve;
      paths.area+=curve+'L'+run.at(-1)[0]+',100L'+run[0][0]+',100Z';
    }
    run=[];
  }
  for (const point of data.series) {
    if (!Number.isFinite(point[key])) {flush(); continue}
    if (last && point.start-last>Math.max(45,data.step*1.5)) flush();
    last=point.end;
    const x=600*(1-(data.checked-point.end)/data.span), y=100*(1-point[key]/high);
    run.push([x.toFixed(2),y.toFixed(2)]);
  }
  flush();
  for (const [cls,d] of Object.entries(paths)) if (d) {
    const path=document.createElementNS(graphic.namespaceURI,'path');
    path.setAttribute('d',d);path.setAttribute('class',cls);graphic.append(path);
  }
  return graphic;
}
function summary(data,key) {
  const values=data.series.filter(p=>Number.isFinite(p[key]));
  if (!values.length) return 'No samples';
  const format=key==='rx'||key==='tx'?rate:pct;
  const weight=p=>p[key+'_count']??p.samples;
  const total=values.reduce((sum,p)=>sum+p[key]*weight(p),0);
  const count=values.reduce((sum,p)=>sum+weight(p),0);
  const peak=Math.max(...values.map(p=>key==='cpu'?p.peak:p[key+'_peak']??p[key]));
  return count===1 ? 'First sample '+format(total) : 'Avg '+format(total/count)+' · Peak '+format(peak);
}

function card(row) {
  const d=samples.get(row.id), m=d?.metrics||{}, name=hostName(row,d);
  const card=el('button','device');
  card.type='button';
  card.dataset.kind=row.system.toLowerCase();
  card.dataset.control=row.id;
  card.setAttribute('aria-pressed',String(selected===row.id));
  card.setAttribute('aria-controls','machine-detail');
  card.onclick=()=>{
    selected=row.id;
    draw();
    page.querySelector('#machine-detail')?.scrollIntoView({block:'nearest'});
  };
  const top=el('span','device-top'), icon=svg('activity');
  const use=document.createElementNS(icon.namespaceURI,'use');
  use.setAttribute('href',row.system==='Linux'?'#cloud':row.system==='Windows'?'#windows-pc':'#pc');
  icon.replaceChildren(use);
  const status=!d?'Checking':d.error?'Unavailable':d.online?'Online':'Offline';
  const state=el('span','device-status is-'+status.toLowerCase(),status);
  top.append(icon,el('strong','truncate',name),state);
  const meta=el('span','device-meta');
  const role=row.id==='mac'?'This computer':row.id==='pc'?'Remote PC':'Server';
  meta.append(el('span','',role+' · '+row.system));
  if (Number.isFinite(m.uptime)) meta.append(el('span','','Up '+duration(m.uptime)));
  const jobs=el('span','device-jobs');
  jobs.append(el('span','',row.running.length+' running'),el('span','','· '+row.queued.length+' queued'),svg('right'));
  card.append(top,meta,jobs);
  if (d?.online) {
    for (const key of ['cpu','memory','disk']) card.append(gauge(key,m));
    const net=el('span','device-net');
    const network=m.rx==null && m.tx==null ? (d.network_pending?'Measuring...':'N/A') : 'In '+rate(m.rx)+' · Out '+rate(m.tx);
    net.append(el('span','','Network'),el('span','',network));
    card.append(net);
  } else {
    const message=el('span','device-message');
    if (!d) message.append('Checking connection...');
    else if (d.error) message.append('Could not read this computer. Use Refresh to try again.');
    else {
      message.append(el('b','',d.last_seen?'Last online '+date(d.last_seen):'No connection'));
      message.append('Check the network and SSH access, then refresh.');
    }
    card.append(message);
  }
  if (d?.series?.filter(p=>p.cpu!=null).length>1) {
    const trend=el('span','device-trend'), label=el('span','trend-label');
    label.append(el('span','','CPU · '+period),el('span','',summary(d,'cpu')));
    trend.append(label,trace(d,'cpu'));
    card.append(trend);
  }
  return card;
}

function chart(data,field) {
  const since=data.series.length>1 ? ' · Since '+date(data.series[0].start):'';
  const headline=measures[field]+' · '+summary(data,field)+since;
  const total=el('div','chart-value',headline), plot=el('div','machine-chart');
  const points=data.series.filter(p=>Number.isFinite(p[field]));
  const network=field==='rx'||field==='tx';
  const format=network ? rate : pct;
  const high=network ? Math.max(1,...points.map(p=>p[field]))*1.1 : 100;
  const info=el('div');
  if (!points.length) {
    const text=data.history_unavailable?'History unavailable. Live readings are still shown.':
      network && data.network_pending ? 'Measuring network speed. The next reading is due in 30 seconds.' : 'No samples in this period.';
    info.append(el('p','metric-hint',text));
    return info;
  }
  if (points.length===1) {
    total.textContent+=' · '+date(points[0].end);
    info.append(total);
    return info;
  }
  for (const percent of [0,50,100]) {
    const guide=el('div','metric-guide');
    guide.style.bottom=percent+'%';
    guide.append(el('span','',network?bytes(high*percent/100):pct(percent)));
    plot.append(guide);
  }
  const ticks=el('div','machine-ticks');
  const cursor=el('div','cursor');cursor.hidden=true;
  const label=t=>data.span<180?clock(t):new Date(t*1000).toLocaleString([],data.span<=86400 ?
      {hour:'2-digit',minute:'2-digit'} : {month:'short',day:'numeric'});
  for (const fraction of [1,.5,0]) ticks.append(el('span','',fraction?label(data.checked-fraction*data.span):'Now'));
  plot.append(trace(data,field,high),ticks,cursor);
  let index=points.length-1;
  function showPoint(i) {
    index=Math.max(0,Math.min(points.length-1,i));
    const p=points[index];
    cursor.hidden=false;
    cursor.style.left=(100*(1-(data.checked-p.end)/data.span))+'%';
    cursor.style.setProperty('--y',100*(1-p[field]/high)+'%');
    total.textContent=(data.span<3600?clock(p.end):date(p.end))+' · '+measures[field]+' '+format(p[field]);
  }
  plot.tabIndex=0;
  plot.dataset.control='chart';
  plot.setAttribute('role','group');
  plot.setAttribute('aria-label',measures[field]+' history. Use the arrow keys to inspect samples.');
  plot.onpointermove=event=>{
    const rect=plot.getBoundingClientRect();
    const t=data.checked-data.span*(1-(event.clientX-rect.x)/rect.width);
    let best=0;
    for (let i=1;i<points.length;i++) if (Math.abs(t-points[i].end)<Math.abs(t-points[best].end)) best=i;
    showPoint(best);
  };
  plot.onkeydown=event=>{
    if (event.key!=='ArrowLeft' && event.key!=='ArrowRight') return;
    event.preventDefault();
    showPoint(index+(event.key==='ArrowLeft'?-1:1));
  };
  plot.onfocus=()=>showPoint(index);
  plot.onpointerleave=plot.onblur=()=>{cursor.hidden=true; total.textContent=headline};
  info.append(total,plot);
  return info;
}

function detail(row) {
  const d=samples.get(row.id), section=el('section','machine-detail');
  section.id='machine-detail';
  section.style.setProperty('--mark',color(row));
  const top=el('div','machine-detail-heading');
  top.append(el('h3','',hostName(row,d)),group('Resource history',measures,measure,id=>{measure=id;draw()}));
  section.append(top);
  if (d?.series) {
    const m=d.metrics;
    if (m.disk>=85 || m.memory>=90) {
      const alert=[m.disk>=85?'Disk '+pct(m.disk)+' full':'',m.memory>=90?'Memory '+pct(m.memory)+' in use':''].filter(Boolean).join(' · ');
      section.append(el('p','device-issue '+(m.disk>=95||m.memory>=97?'critical':'warn'),alert));
    }
    section.append(chart(d,measure));
  }
  const work=el('section','machine-work');
  work.append(el('h3','','Conversations'));
  const all=[...new Set([...row.running,...row.queued])];
  for (const id of all) {
    const title=app.chats.find(c=>c.id===id)?.title || 'Untitled conversation';
    const item=button(title,()=>{close();app.openChat(id)},null,'metric-chat');
    const active=row.running.includes(id), count=row.queued.filter(c=>c===id).length;
    const label=[active?'Running':'',count?count+' queued':''].filter(Boolean).join(' · ');
    item.setAttribute('aria-label',title+', '+label);
    item.dataset.control='chat-'+id;
    item.append(el('small',active?'active':'',label),svg('right'));
    work.append(item);
  }
  if (!all.length) work.append(el('p','metric-hint','No conversations running or queued on this machine.'));
  section.append(work);
  return section;
}

function draw() {
  const focus=page.contains(document.activeElement)?document.activeElement.dataset.control:null;
  const scroll=body.scrollTop, offset=page.querySelector('.device-grid')?.scrollLeft||0;
  const heading=el('div','metric-heading'), title=el('div'), actions=el('div','machine-actions');
  const values=rows.map(r=>samples.get(r.id)).filter(Boolean);
  const online=values.filter(d=>d.online).length;
  const waiting=rows.length-values.length;
  const note=waiting?'Checking '+waiting+(values.length?' more...':'...'):values.length?'Checked '+clock(Math.max(...values.map(d=>d.checked))):'';
  const status=el('h2','',online+' of '+rows.length+' online');
  status.setAttribute('role','status');
  const alerts=el('div','machine-alerts');
  alerts.append(el('span','metric-hint',note));
  for (const row of rows) {
    const data=samples.get(row.id);
    for (const [field,warning,critical] of [['disk',85,95],['memory',90,97]]) {
      const n=data?.metrics?.[field];
      if (!(n>=warning)) continue;
      const label=hostName(row,data)+' · '+measures[field]+' '+pct(n);
      const alert=button(label,()=>{
        selected=row.id;
        measure=field;
        draw();
        const target=page.querySelector('.device[aria-pressed=true]');
        target.scrollIntoView({block:'nearest',inline:'center'});
        target.focus({preventScroll:true});
      },null,n>=critical?'critical':'warn');
      const icon=svg('activity');
      icon.firstChild.setAttribute('d','M12 3 2 21H22L12 3ZM12 9v5M12 17v.2');
      alert.prepend(icon);
      alert.dataset.control='issue-'+row.id+'-'+field;
      alerts.append(alert);
    }
  }
  title.append(status,alerts);
  if (app.openConnection && rows.length<3)
    actions.append(button('Add computer',()=>app.openConnection(rows.some(r=>r.id==='server')?'pc':'server'),'add'));
  actions.append(group('History range',ranges,period,id=>{
    if (id===period) return;
    period=id;samples.clear();draw();load();
  }));
  heading.append(title,actions);
  const grid=el('div','device-grid');
  grid.setAttribute('role','group');
  grid.setAttribute('aria-label','Machines');
  const active=rows.find(row=>row.id===selected)||rows[0];
  selected=active.id;
  for (const row of rows) grid.append(card(row));
  const footer=el('p','machine-last','Measurements update every 30 seconds while this view is open. Gaps indicate missing samples.');
  page.replaceChildren(heading,grid,detail(active),footer);
  grid.scrollLeft=offset;
  if (focus) Array.from(page.querySelectorAll('[data-control]')).find(e=>e.dataset.control===focus)?.focus({preventScroll:true});
  body.scrollTop=scroll;
}

async function load() {
  clearTimeout(timer);
  if (!visible || document.hidden) return;
  const ticket=++generation;
  ++jobTicket;
  timer=setTimeout(load,30000);
  try {
    const list=await app.api('machines');
    if (ticket!==generation) return;
    if (!list?.machines?.length) throw new Error();
    rows=list.machines;
    for (const [id,d] of samples) if (Date.now()/1000-d.checked>45) samples.delete(id);
    draw();
    for (const row of rows) read(row.id,ticket);
  } catch {
    if (ticket!==generation) return;
    samples.clear();
    page.replaceChildren(el('p','x-err','Machines unavailable. Use Refresh to try again.'));
  }
}
async function read(id,ticket) {
  let data;
  try {
    data=await app.api('machines/'+id+'/'+period);
    if (!Array.isArray(data?.series) || !data.metrics || !Number.isFinite(data.checked)) throw new Error();
  } catch {
    data={error:true,checked:Date.now()/1000};
  }
  if (ticket!==generation) return;
  // Show the observed part of a range at startup instead of compressing
  // a few readings into the rightmost pixels of a day or month.
  if (data.series?.length>1) {
    const observed=data.checked-data.series[0].start;
    if (observed>0 && observed<data.span*.9) data.span=observed;
  }
  samples.set(id,data);
  draw();
}
async function updateJobs() {
  if (!visible || document.hidden || !rows.length || !page.querySelector('.device-grid')) return;
  const key=JSON.stringify(app.chats.filter(c=>c.status==='running'||c.status==='queued'||c.queued_count)
    .map(c=>[c.id,c.status,c.title,c.active_machine,c.active_request_id,c.queued_count]));
  if (jobKey===key) return;
  jobKey=key;
  const ticket=++jobTicket;
  try {
    const result=await app.api('machines');
    if (ticket===jobTicket && result?.machines?.length) {rows=result.machines;draw()}
  } catch {if(ticket===jobTicket) jobKey=''}
}
function suspend() {
  clearTimeout(timer);
  ++generation;
  ++jobTicket;
}
function stop() {
  visible=false;
  suspend();
  rows=[];samples.clear();jobKey='';
  page.replaceChildren();
}
function show() {
  visible=true;
  if (!page.firstChild) page.append(el('p','x-note','Checking machines...'));
  if (!page.isConnected) body.replaceChildren(page);
  return load();
}
document.addEventListener('visibilitychange',()=>{
  if (!visible) return;
  if (document.hidden) suspend();
  else load();
});
window.addEventListener('pagehide',suspend);
window.addEventListener('pageshow',()=>{if (visible) load()});
return {show,stop,updateJobs};
};
