(() => {
'use strict';
const app = window.kestir, get = id=>document.getElementById(id);
const localHost = window.kestirWindows ? 'This PC' : 'This Mac';
if (location.protocol==='https:') {
  // The paired phone has no panels, so controls that only open them stay out of the way.
  for(const name of ['extra-tools','panel-entry','extra-nav','extra-meta','extra-panel','footer-settings','footer-machine',
    'footer-analytics','header-agents']) {const item=get(name); if(item) item.hidden=true}
  return;
}
const panel = get('extra-panel'), tools = get('extra-tools'), nav = get('extra-nav'), meta = get('extra-meta');
const style = document.createElement('style');
style.textContent = `
/* The desktop session title and panel switches sit directly on the conversation. */
#main > header {height:42px; min-height:42px; border:0; padding:0 10px 0 15px; gap:5px; background:transparent}
#main > header :is(.header-model,#panel-toggle svg,#panel-menu svg) {width:16px;height:16px}
#main > header .header-model {display:none}
#main > header :is(#panel-toggle,#panel-menu,#show-overview,#open-sidebar) {width:29px;height:29px;border-radius:8px}
#main > header #show-overview svg,#sidebar #close-sidebar svg,#main #open-sidebar svg {width:16px;height:16px}
#main.home > header .chat-heading {display:flex}
#main #session-options {min-width:0;max-width:100%; align-self:flex-start; font-size:13px; font-weight:500; height:30px; gap:6px; margin-left:-5px;padding:0 5px}
#session-options svg {width:12px;height:12px;color:var(--dim)}
#session-options[aria-expanded=true] {background:var(--hover)}
#main #session-options #title {font:inherit;letter-spacing:normal;display:block;white-space:nowrap;line-height:20px}
#main.home #session-options #title:empty::after {content:"New chat"}
#main .heading-copy:has(#title-form:not([hidden])) #session-options {display:none}
#main > header:has(#title-error:not([hidden])) {height:auto;padding-block:5px}
#session-actions {position:fixed; z-index:15; padding:5px; width:min(268px,100vw - 20px); overflow:auto;
  color:var(--ink); background:var(--bg); border:1px solid var(--line);border-radius:14px;box-shadow:0 5px 24px #0002}
:root[data-theme=dark] #session-actions {background:var(--soft);box-shadow:0 6px 26px #0005}
#main #session-actions :is(.session-action,#chat-phone,#rename-title,#header-machine) {
  display:flex;align-items:center;justify-content:flex-start;gap:9px;padding:0 10px;height:33px;width:100%;margin:0;
  color:inherit;font-size:13px;border-radius:8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#main.home #session-actions :is(#rename-title,#branch,#edit-chat,#header-machine,#session-project) {display:none}
#session-actions button svg {width:16px;height:16px;color:var(--dim)}
#main #session-actions #title-path:not([hidden]) {display:flex;max-width:100%;padding:6px 9px;flex-wrap:wrap}
#main #session-actions #title-path .step {display:flex;max-width:100%}
#main #session-actions #title-path .more,#session-actions .step:last-child .sep {display:none}
#session-actions .relations {height:auto;padding:0}
#session-actions #relatives {display:block;max-height:160px;overflow:auto;border-top:1px solid var(--line);padding-top:4px}
#session-actions #relatives button {width:100%;justify-content:flex-start;background:none;border:none;border-radius:7px}
#session-actions #relatives button:is(:hover,[aria-current=true]) {background:var(--selection)}
#main:not(.home) #session-actions #header-agents.has-agents {width:100%;justify-content:flex-start;display:flex}
#main #session-actions #header-phone:not([hidden]) {display:flex}
#main #session-actions button:enabled:hover {background:var(--hover)}
#main #session-actions button:disabled {opacity:.55}
#main #session-actions #chat-phone[aria-pressed=true] svg {color:var(--accent)}
#session-actions #header-machine::before {content:"Work in";color:var(--dim)}
#session-actions #session-project {border-bottom:1px solid var(--line);border-radius:0}
#main:not(.home) #dock:not([data-expanded]) .meta:not(:has(#machine option:not([value=mac]):checked,#workspace option:not([value=default]):checked)) {display:none}
#dock[data-api] .meta {display:none}
#dock .meta {background:var(--side);margin:0 13px -17px; padding:5px 7px 22px;gap:6px 9px;min-height:0;
  border-radius:17px 17px 0 0;flex-wrap:wrap;font-size:13px}
#dock .meta #machine-trigger {order:-1;color:var(--ink)}
#dock .meta .choice-trigger {border-radius:18px}
#dock .meta .choice-face {height:29px;gap:7px;padding:0 9px}
#dock .meta .choice-arrow {display:none}
#dock .meta #extra-meta {min-width:0;max-width:55%;margin:0;gap:0}
#dock #workspace:not(:has(option[value=default]:checked)) + .choice-face {color:var(--ink)}
#dock #choose-folder {width:25px;border-radius:12px}
#dock #choose-folder:not([hidden]) + #workspace-trigger .choice-face {padding-left:3px}
#dock #server-identity {font-size:11px}
#dock #composer {border-radius:21px;padding:11px 11px 8px}
#dock #message {padding-left:2px;min-height:35px}
#dock .tools {margin:4px 0 0 -3px}
#dock .actions {gap:7px}
#dock :is(#dictate,#send,#attach) {height:34px;width:34px}
#dock #dictate:not([aria-pressed=true]):not(:hover) {background:transparent}
#dock #send[data-action]:enabled {width:auto}
#dock #send svg {width:18px;height:18px}
#dock .choices .choice-arrow {display:none}
#dock #model-face {color:var(--ink)}
@container (min-width:776px) {
  #dock .tools {flex-wrap:nowrap;gap:4px}
  #dock .choices {flex:1;gap:2px}
  #dock #permission-trigger {order:-1;margin-right:auto}
  #dock #permission-face {font-weight:500}
  #dock :is(#effort-face,#permission-face) .choice-mark,#dock #provider-face span {display:none}
  #dock #speed:not([data-fast]) + #speed-face span {display:none}
  #dock #provider-face {padding:0 5px}
  #dock .actions {margin-left:3px}
}
@container (max-width:540px) {
  #dock .meta {margin-inline:6px;column-gap:3px;padding-inline:4px;font-size:12px}
  #dock .meta .choice-face {padding-inline:6px;gap:5px}
  #dock .meta #extra-meta {max-width:50%}
  #main > header {padding-inline:6px}
}
@container (max-width:775px) {
  #main #dock #composer .tools {display:grid;grid-template-columns:34px minmax(0,1fr) auto;gap:0 4px;align-items:center}
  #main #dock #composer .choices {display:contents}
  #main #dock #composer #attach {grid-area:2/1}
  #main #dock #composer #permission-trigger {grid-area:2/2;justify-self:start;margin:0}
  #main #dock #composer #permission-face span {display:block!important}
  #main #dock #composer .actions {grid-area:2/3;justify-self:end}
  #main #dock #composer #provider-trigger {grid-area:1/1}
  #main #dock #composer #provider-face span,#main #dock #composer #speed-face span {display:none}
  #main #dock #composer #model-trigger {grid-area:1/2;justify-self:start;max-width:calc(100% - 34px)}
  #main #dock #composer #speed-trigger {grid-area:1/2;justify-self:end}
  #main #dock #composer #effort-trigger {grid-area:1/3;justify-self:end}
  #main #dock #composer .choice-face {font-size:12px}
  #main #dock #composer #model-face {width:100%}
}
@container (max-width:370px) {
  #main #dock #composer :is(#permission-face,#effort-face) svg {display:none}
}

#extra-nav {padding-bottom:7px; margin-top:-7px}
#extra-nav button {height:37px; width:100%; justify-content:flex-start; padding:0 12px; gap:11px; font-weight:500}
#extra-nav small {margin-left:auto; color:var(--dim); font-size:11px; font-weight:400; white-space:nowrap}
#extra-nav .x-go {margin-left:auto; width:13px; height:13px; color:var(--dim)}
:where(#panel-entry) {margin-left:auto; flex:none}
#extra-tools {display:block; flex:0 0 68px; width:68px; height:100dvh; margin:0; padding-top:63px; background:var(--side); overflow:hidden auto; scrollbar-width:none}
#extra-buttons {display:flex; flex-direction:column; min-height:100%}
#extra-buttons button {flex-direction:column; width:100%; height:58px; gap:4px; border-radius:0; color:var(--dim); font-size:11px}
#extra-buttons svg {width:19px; height:19px}
#show-outline {margin-top:auto}
#panel-menu {display:none}
#extra-nav button[aria-pressed=true],#extra-buttons button[aria-pressed=true],[aria-controls=extra-panel][aria-pressed=true] {background:var(--hover); color:var(--ink)}
#extra-meta {display:flex; align-items:center; gap:4px; max-width:48%}
#extra-meta select {color:var(--dim); appearance:none; padding:4px 15px 4px 2px; min-width:0; max-width:100%; text-overflow:ellipsis; white-space:nowrap; border-radius:4px}
#extra-meta select:enabled:hover {background:var(--hover)}
#choose-folder {height:26px; width:26px; border-radius:6px}
#choose-folder:enabled:hover {background:var(--selection); color:var(--ink)}
#extra-panel .host-switch {display:flex; gap:4px; padding:4px; background:var(--side); border-radius:10px}
#extra-panel .host-switch button {flex:1; padding:7px; color:var(--dim)}
#extra-panel .host-switch [aria-pressed=true] {color:var(--ink); background:var(--selection)}
@media (min-width:1061px) {
  #extra-buttons button[aria-pressed=true] {background:var(--selection); box-shadow:inset 3px 0 var(--mac-mark)}
}
#extra-panel {width:clamp(314px,30vw,550px); flex:none; --panel-bg:var(--side); background:var(--panel-bg); display:flex; flex-direction:column; color:var(--ink); font-size:13px}
#extra-panel .x-bar {display:flex; align-items:center; gap:5px; height:63px; border-bottom:1px solid var(--divider); flex:none; padding:0 10px 0 18px}
#panel-environment {flex:none; padding:13px 18px 14px; border-bottom:1px solid var(--line); max-height:35dvh; overflow:auto; scrollbar-width:thin}
.env-label {display:flex; align-items:center; gap:6px; color:var(--dim); font-size:12px; line-height:18px}
.env-label svg {margin-left:auto; width:15px; height:15px; color:var(--mac-mark)}
.env-label[data-target=pc] svg {color:var(--pc-mark)}
.env-label[data-target=server] svg {color:var(--cloud-mark)}
#panel-folder {margin:3px 0 2px -6px; padding:5px 6px; max-width:100%; gap:7px; font-size:14px; font-weight:550; border-radius:6px}
#panel-folder[aria-expanded=true] {background:var(--hover)}
#panel-folder svg:last-child {width:13px; height:13px; color:var(--dim)}
#panel-folder:disabled svg:last-child {display:none}
.env-path,.env-active {overflow-wrap:anywhere; color:var(--dim); font-size:12px; line-height:17px; user-select:text; cursor:text}
.env-active {margin-bottom:10px; padding-bottom:10px; border-bottom:1px solid var(--line)}
.env-active strong {display:block; color:var(--ink); margin-bottom:3px; font-size:13px; font-weight:600}
@media(max-height:500px) {
  #extra-panel .x-bar {height:44px}
  #panel-environment {padding-block:7px}
}
.x-bar strong {font-size:14px; font-weight:600; margin-right:auto}
#panel-content {flex:1; min-height:0; overflow:auto; overflow-wrap:anywhere; scrollbar-width:thin; padding:11px 12px; overscroll-behavior:contain}
#extra-panel .x-note {font-size:12px; line-height:1.55; color:var(--dim); margin:7px 5px}
#extra-panel .x-link {font-size:13px; font-weight:500; color:var(--ink); padding:7px 9px; gap:7px; text-align:left}
#extra-panel .x-row {display:flex; align-items:center; justify-content:flex-start; min-height:33px; padding:5px 7px; gap:8px; width:100%; min-width:0; text-align:left}
#extra-panel .x-row svg {color:var(--dim); width:15px; height:15px}
#extra-panel .x-row .truncate {flex:1}
#extra-panel .x-row small {margin-left:auto; color:var(--dim); font-size:11px}
#extra-panel .x-row.current {background:var(--hover)}
#extra-panel .x-cluster {display:flex; align-items:center; gap:7px; padding:4px; flex-wrap:wrap}
.x-cluster .truncate {flex:1}
#extra-panel .x-section {border:0; border-top:1px solid var(--line); padding:14px 0 8px; margin:9px 5px 1px; font-weight:600; font-size:13px}
#extra-panel .x-section:first-child {margin-top:0; padding-top:6px; border:0}
#extra-panel .x-err {color:var(--error); margin:7px 5px; font-size:13px; line-height:1.5}
#extra-panel .x-code {white-space:pre-wrap; overflow-wrap:anywhere; font:12px/1.6 ui-monospace,Menlo,monospace; padding:4px 6px; margin:0}
#extra-panel .x-image {display:block; max-width:100%; height:auto; margin:12px auto}
#extra-panel .x-frame {display:block; width:100%; height:calc(100% - 88px); min-height:180px; background:white; border:1px solid var(--line); border-radius:7px}
#loop-filter input,#loop-filter select {background:var(--side); border:1px solid var(--line); padding:7px; border-radius:7px; font-size:12px}
#loop-filter input {flex:1}
#extra-panel .x-loop {border-bottom:1px solid var(--line); padding:8px 0}
#extra-panel .x-loop:last-child {border:0}
#extra-panel .x-loop strong {flex:1}
#extra-panel .x-loop label {display:flex; align-items:center; gap:5px; color:var(--dim); font-size:12px}
#extra-panel .x-loop input:focus-visible {outline-offset:2px}
#extra-panel .x-loop .x-link,#extra-panel .x-action {background:var(--hover)}
#extra-panel [data-server-loop] .x-note {margin:3px 5px}
#extra-panel [data-server-loop] .x-cluster {padding:2px 5px}
#extra-panel .x-pill {padding:1px 8px; border-radius:9px; background:var(--hover); color:var(--dim); font-size:11px; line-height:17px; white-space:nowrap}
#extra-panel .x-pill.on {color:var(--accent)}
#extra-panel .x-pill.bad {color:var(--error); font-weight:600}
#extra-panel .x-action {margin:8px 4px}
#licenses {width:min(720px,calc(100vw - 32px)); padding:20px; max-height:85dvh}
#licenses pre {max-height:55dvh; overflow:auto; padding:16px; background:var(--side); border-radius:9px; white-space:pre-wrap; overflow-wrap:anywhere; font:12px/1.6 ui-monospace,monospace}
#licenses summary {cursor:pointer; padding:8px 0; color:var(--dim)}
#licenses summary:hover {color:var(--ink)}
.file-heading {border-bottom:1px solid var(--line)}
.file-actions {display:flex; align-items:center; gap:3px; padding-right:6px; border-right:1px solid var(--divider)}
.file-actions:empty {display:none}
#extra-panel .file-heading strong {white-space:normal; overflow-wrap:anywhere; line-height:1.45; flex:1}
#extra-panel .file-heading small {white-space:normal; overflow-wrap:anywhere; line-height:1.45}
#extra-panel .file-heading .icon {width:28px; height:28px; margin-left:-6px}
#extra-panel .x-video {display:block; width:100%; max-height:calc(100dvh - 315px); min-height:144px; background:#000; border-radius:8px; object-fit:contain}
#extra-panel .video-info {display:flex; justify-content:space-between; margin:9px 3px; font-size:12px; color:var(--dim)}
#extra-panel .x-row[aria-current=true] {color:var(--ink); background:var(--selection)}
#extra-panel .x-row[aria-current=true] svg {color:var(--mac-mark)}
#extra-panel .x-row[aria-current=true] {cursor:default}
#extra-panel .file-fallback {margin:6px 7px 14px; color:var(--dim); line-height:1.5}
#extra-panel .x-markdown {padding:6px 8px 20px; font-size:14px; white-space:normal; overflow-wrap:anywhere}
#extra-panel .file-heading .x-cluster {padding-inline:8px}
#phone.phone-guide {padding:5px 3px}
#phone .phone-title {margin:9px 5px 12px;font-size:18px;line-height:1.26;letter-spacing:-.4px;font-weight:600}
#phone.phone-guide .x-note {font-size:13px;margin-block:10px}
#phone.phone-guide .x-section {margin-top:22px}
#phone .phone-primary {display:flex;justify-content:center;color:var(--bg);background:var(--ink);width:calc(100% - 10px);min-height:37px;margin:17px 5px 11px;border-radius:10px;font-weight:600}
#phone .phone-primary:enabled:hover {opacity:.85}
#phone a.phone-primary {color:var(--bg); text-decoration:none; align-items:center; display:flex; margin:16px 5px 10px}
#phone a.phone-primary:hover {opacity:.85}
#phone .phone-link {display:inline-block;margin:5px;color:var(--ink);text-underline-offset:3px}
#phone-qr {display:block;width:min(204px,100%);height:auto;image-rendering:pixelated;margin:17px auto 10px;border-radius:8px}
#phone-code,#phone-verify {display:block;font:600 26px/1.3 ui-monospace,Menlo,monospace;letter-spacing:.14em;padding:3px 5px 0}
#phone .phone-url {font-size:12px;color:var(--ink);margin:7px 5px 17px;overflow-wrap:anywhere;user-select:all;-webkit-user-select:all}
#phone:has(#phone-qr) .phone-url {text-align:center;color:var(--dim)}
#phone .x-cluster {padding:6px 0;gap:3px}
#phone #phone-paired {color:var(--accent)}
#extra-panel .x-section+dl {display:grid; grid-template-columns:1fr auto; margin:4px 5px; gap:9px}
#extra-panel dt {color:var(--dim)}
#extra-panel dd {font-variant-numeric:tabular-nums; margin:0; text-align:right}
#extra-panel summary {cursor:pointer; padding:8px 4px}
#extra-panel .x-file {border-bottom:1px solid var(--line)}
#extra-panel .x-file summary {display:flex; align-items:center; gap:8px; min-height:37px; list-style:none; border-radius:6px}
#extra-panel .x-file summary::-webkit-details-marker {display:none}
#extra-panel .x-file summary:hover {background:var(--hover)}
#extra-panel .x-file summary svg {width:12px; height:12px; color:var(--dim); transform:rotate(-90deg)}
#extra-panel .x-file[open] summary svg {transform:none}
#extra-panel .x-file .truncate {flex:1}
#extra-panel .x-file small {color:var(--dim); font-size:11px; white-space:nowrap; font-variant-numeric:tabular-nums}
#extra-panel .x-diff {margin:2px 0 8px; padding:0; border:1px solid var(--line); border-radius:7px; overflow:hidden}
#extra-panel .x-diff span {display:block; padding:0 8px}
#extra-panel .x-diff .add {background:#2f9e5b26}
#extra-panel .x-diff .del {background:#d6453826}
#extra-panel .x-diff .hunk {color:var(--dim); background:var(--side)}
@container (max-width:680px) {
  #extra-meta {max-width:43%}
}
@media (max-width:1060px) {
  #extra-tools {position:relative; flex:none; width:auto; height:auto; margin:0; padding:0; border:0; background:none; overflow:visible}
  #panel-menu {display:flex}
  #extra-buttons {display:none; position:absolute; z-index:8; top:39px; right:0; width:172px; min-height:0; max-height:calc(100dvh - 64px); overflow:auto; padding:5px; border-radius:12px; background:var(--bg); box-shadow:0 8px 32px #0002; border:1px solid var(--line)}
  #panel-menu[aria-expanded=true]+#extra-buttons {display:block}
  #extra-buttons button {flex-direction:row; justify-content:flex-start; height:38px; padding:0 10px; gap:11px; border-radius:8px; color:var(--ink); font-size:13px}
  #extra-buttons svg {width:17px; height:17px}
  #show-outline {margin-top:0}
}
/* Reserve real columns for both panes. At phone widths the tool temporarily
   takes the chat's place so the hidden composer cannot receive focus. */
@media (min-width:951px) {
  body.tool-open #sidebar {max-width:calc(100vw - clamp(314px,30vw,550px) - 420px)}
}
@media (max-width:950px) {
  body.tool-open {display:grid; grid-template-columns:auto minmax(0,1fr); grid-template-rows:minmax(0,1fr)}
  .tool-open #sidebar {grid-area:1/1}
  .tool-open #main {grid-area:1/2; visibility:hidden; z-index:1}
  .tool-open #extra-panel {grid-area:1/2; width:auto; min-height:0; border:0}
  .tool-open #open-sidebar {visibility:visible}
  .tool-open:has(#open-sidebar:not([hidden])) #extra-panel .x-bar {padding-left:56px; height:63px}
}
@media (min-width:761px) and (max-width:950px) {
  .tool-open #sidebar {width:min(var(--side-width,clamp(240px,25vw,480px)),42vw)}
}

/* Loops occupies the conversation and tool columns. Keep the thread laid out at
    its original width, so background updates and the composer retain their geometry. */
body.loops-open {display:grid; grid-template-columns:auto minmax(0,1fr) auto; grid-template-rows:minmax(0,1fr)}
@media (min-width:761px) {
  .loops-open #sidebar {grid-area:1/1; width:min(var(--side-width,clamp(240px,25vw,480px)),42vw)}
}
.loops-open #main {grid-area:1/2; visibility:hidden}
.loops-open>#extra-tools {grid-area:1/3; visibility:hidden}
.loops-open #sidebar :is(.chat,.draft-open)[aria-current=true]:not(:hover) {background:transparent}
body.loops-open #extra-panel {
  grid-area:1/2/2/-1; min-height:0; background:var(--bg); position:static; z-index:auto; width:auto; border:0; box-shadow:none;
  container:loops / inline-size; --gutter:clamp(16px,3vw,48px)
}
.loops-open #extra-panel .x-bar {height:63px; padding-inline:var(--gutter); gap:12px}
.loops-open #panel-heading {font-size:20px; letter-spacing:-.4px}
.loops-open #extra-panel #close-panel {color:var(--ink); background:var(--soft); min-height:34px}
.loops-open #extra-panel #close-panel:hover {background:var(--hover)}
.loops-open #panel-content {padding:20px var(--gutter) 40px}
.loops-open #extra-panel :is(.ls-head,.x-section) {font-size:16px; font-weight:600; letter-spacing:-.2px; margin:0; padding:0; border:0}
.loops-open #extra-panel .ls-head {margin-right:auto}
.loops-open #extra-panel .x-cluster {padding:0}
.loops-open #extra-panel .x-note {margin:4px 0}
.loops-open #extra-panel .x-loop {padding:13px 0; line-height:1.45}
.loops-open #extra-panel .x-loop strong {min-width:0; font-size:14px; font-weight:550}
.loops-open #extra-panel .x-loop .x-link {background:var(--soft); padding:6px 12px}
.loops-open #extra-panel .x-loop .x-link:hover {background:var(--hover)}
.loops-open #extra-panel .x-loop summary {padding:4px 0; color:var(--dim); font-size:12px}
.loops-open #extra-panel .x-loop>.x-cluster:last-child {margin-top:7px}
.loops-open #extra-panel .x-section {border-top:1px solid var(--line); margin-top:22px; padding:20px 0 9px}
.loops-open #extra-panel .loop-heading {display:flex; align-items:center; flex-wrap:wrap; gap:12px; border-top:1px solid var(--line); margin:22px 0 6px; padding-top:20px}
.loops-open #extra-panel .loop-heading .x-section {border:0; margin:0 auto 0 0; padding:0}
.loops-open #extra-panel .loop-heading:first-child {margin-top:0; padding-top:0; border:0}
.loops-open #extra-panel :is(#loop-filter,.local-schedules>.x-cluster:has(.ls-filter)) {width:min(100%,390px); flex-wrap:nowrap}
.loops-open #extra-panel .local-schedules>.x-cluster:has(.ls-filter) {margin:12px 0 4px}
.loops-open #extra-panel :is(#loop-filter input,.ls-filter) {min-width:0; height:33px; border:1px solid var(--line); background:var(--bg); font-size:13px; padding-inline:10px}
.loops-open #extra-panel :is(.local-schedules form,.local-schedules label) {min-width:0; margin-inline:0}
.loops-open #extra-panel .local-schedules>details {margin-top:5px}
.loops-open #extra-panel .local-schedules>details summary {padding-left:0; font-weight:500}
.loops-open #extra-panel [data-server-loop] .x-note {margin:0}
.loops-open #extra-panel [data-server-loop] {display:grid; gap:5px; align-items:center}
.loops-open #extra-panel [data-server-loop]>.x-cluster {align-content:center}
.loops-open #extra-panel .loop-times {font-variant-numeric:tabular-nums}
@container loops (min-width:650px) {
  .loops-open #extra-panel [data-server-loop] {grid-template-columns:minmax(0,1.3fr) minmax(0,1fr) minmax(0,1.25fr); gap:20px}
  .loops-open #extra-panel .loop-times {text-align:right}
  .loops-open #extra-panel .local-schedules {display:grid; grid-template-columns:minmax(0,1fr) minmax(0,390px) auto; column-gap:12px; align-items:center}
  .loops-open #extra-panel .local-schedules>* {grid-column:1/-1; min-width:0}
  .loops-open #extra-panel .local-schedules>.x-cluster:has(.ls-head) {display:contents}
  .loops-open #extra-panel .ls-head {grid-area:1/1}
  .loops-open #extra-panel .local-schedules>.x-cluster:has(.ls-filter) {grid-area:1/2; margin:0}
  .loops-open #extra-panel .local-schedules>.x-cluster>.ls-primary {grid-area:1/3; min-height:33px}
  .loops-open #extra-panel .local-schedules form {display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:0 16px}
  .loops-open #extra-panel .local-schedules form>:is(label:has(textarea),.x-note,.x-cluster) {grid-column:1/-1}
  .loops-open #extra-panel .local-schedules .x-loop {display:grid; grid-template-columns:minmax(0,1fr) auto; column-gap:22px}
  .loops-open #extra-panel .local-schedules .x-loop>* {grid-column:1}
  .loops-open #extra-panel .local-schedules .x-loop>.x-cluster:last-child {grid-column:2; grid-row:1/4; align-self:center; margin:0}
  .loops-open #extra-panel [data-loop] .x-cluster {gap:18px}
}

/* Only a real split has a separator. Flex constrains the requested width while
   the window is narrow without changing the saved size or the left sidebar. */
#panel-resize {display:none}
@media (min-width:951px) {
  body:is(.tool-open,.agents-open):not(.agents-zoom) #main {min-width:350px}
  body.agents-open:not(.agents-zoom) #sidebar {flex-shrink:0}
  body:is(.tool-open,.agents-open):not(.agents-zoom) #extra-panel {
    position:relative; flex:0 1 var(--split-width,auto); min-width:314px
  }
  body.tool-open #extra-panel {--split-width:var(--toolWidth,auto)}
  body.tool-open #extra-panel.previewing {
    --split-width:var(--previewWidth,max(var(--toolWidth,0px),clamp(460px,42vw,920px)))
  }
  body.agents-open:not(.agents-zoom) #extra-panel {--split-width:var(--agentsWidth,auto); min-width:340px}
  body:is(.tool-open,.agents-open):not(.agents-zoom) #panel-resize {
    display:block; position:absolute; inset-block:0; left:-4px; width:10px; z-index:2;
    cursor:col-resize; touch-action:none; outline:none
  }
}
#panel-resize::before {content:""; position:absolute; inset-block:0; left:2px; width:3px}
#panel-resize:is(:hover,:focus-visible)::before,.panel-resizing #panel-resize::before {background:var(--focus)}
body.panel-resizing,body.panel-resizing * {cursor:col-resize!important; -webkit-user-select:none; user-select:none}
.panel-resizing .x-frame {pointer-events:none}
.panel-resizing #messages {overflow-anchor:none}
/* A compact project strip leaves the vertical space for the actual tree. */
#panel-environment {display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 15px;min-height:42px}
#panel-environment .env-label {order:2;min-width:0;max-width:42%;margin-left:auto}
#panel-environment .env-path,#panel-environment.browsing :is(.env-label,#panel-folder),.env-active[hidden]+.env-label>span:first-child {display:none}
#panel-environment .env-active {flex-basis:100%;margin:2px 0;padding-bottom:6px}
#panel-environment:has(.env-active:not([hidden])) .env-label {max-width:100%;width:100%;order:0}
#panel-folder {margin:0 0 0 -6px;max-width:calc(58% - 2px);font-size:13px;font-weight:600}
#panel-folder span {min-width:0}
.view-root {display:flex;align-items:center;gap:8px;width:100%;height:28px}
.view-root a {min-width:16px;max-width:34%;text-decoration:none;color:var(--dim)}
.view-root a:hover {color:var(--ink);text-decoration:underline}
.view-root a+svg {width:12px;height:12px;color:var(--dim)}
.view-root small {margin-left:auto;color:var(--dim);font-size:12px;white-space:nowrap}
#collapse-panel {display:none}
@media(min-width:951px) {
  body:is(.tool-open,.agents-open):not(.agents-zoom) #collapse-panel {
    display:flex;position:absolute;z-index:3;top:calc(50% - 21px);left:-23px;width:23px;height:42px;
    background:var(--panel-bg);border:0;border-radius:9px 0 0 9px
  }
  #collapse-panel:hover,#collapse-panel:focus-visible {color:var(--ink);background:var(--selection)}
  #collapse-panel svg {width:15px;height:15px}
  .panel-resizing #collapse-panel {pointer-events:none}
  body:is(.tool-open,.agents-open):not(.agents-zoom) :is(#dock,#thread.wrap) {padding-right:15px}
}
.tree-pane {flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin;padding-block:7px 16px}
.tree-pane.split {flex:0 1 29%;min-height:min(65px,18dvh);border-bottom:1px solid var(--divider);padding-bottom:7px}
#panel-content.brief-preview {flex:0 1 auto;border-top:1px solid var(--divider)}
.tree-pane {--folder-color:light-dark(#4a709e,#98bbe1);--code-color:light-dark(#925822,#dbad77)}
.file-tree,.working-list {padding:0 7px}
.file-children {border-left:1px solid var(--divider);margin-left:13px;padding-left:2px}
#extra-panel .tree-section>summary {cursor:pointer;list-style:none;display:flex;align-items:center;gap:6px;min-height:28px;padding:3px 12px;font-size:13px;font-weight:600}
.tree-section>summary::-webkit-details-marker {display:none}
.tree-section>summary:hover {background:var(--hover)}
.tree-section>summary:focus-visible {outline:2px solid var(--dim);outline-offset:-2px}
.tree-section>summary svg {width:13px;height:13px;color:var(--dim);stroke-width:2}
.tree-section[open]>summary svg {transform:rotate(90deg)}
.tree-section>summary small {margin-left:auto;font-size:11px;font-weight:450;color:var(--dim)}
.working-files {border-bottom:1px solid var(--divider);margin-bottom:4px;padding-bottom:4px}
.working-list {max-height:clamp(72px,22vh,192px);overflow:auto;scrollbar-width:thin}
.working-file .file-location {max-width:35%;font-size:11px;color:var(--dim)}
.working-file .file-state {width:48px;text-align:right;font-size:11px;color:var(--dim)}
.working-file[data-running=true] .file-state {color:var(--accent);font-weight:550}
.file-node .git-mark {margin-left:auto;color:light-dark(#85510f,#dfb97d);font:500 11px ui-monospace,monospace}
.file-node[data-git=U] .git-mark,.file-node[data-git=A] .git-mark {color:light-dark(#237352,#82cba5)}
.file-node[data-git="!"] .git-mark {color:var(--error)}
.file-node .git-mark.nested {border-radius:50%;width:6px;height:6px;margin-right:1px;background:currentColor}
.file-node.markdownFile svg,.file-node.styleFile svg {color:light-dark(#2565a2,#82b9ea)}
.file-node.scriptFile svg {color:light-dark(#996006,#e2c36d)}
.file-node.dataFile svg {color:light-dark(#277457,#81cfaa)}
.file-node.documentFile svg {color:light-dark(#ad4639,#f29589)}
#extra-panel .file-node {display:flex;align-items:center;gap:6px;min-height:24px;width:100%;border-radius:4px;padding:2px 7px 2px 22px;text-align:left;justify-content:start;font-size:13px;line-height:20px}
#extra-panel .file-node[aria-expanded] {padding-left:6px}
#extra-panel .file-node[aria-current] {background:var(--selection)}
.file-node svg {width:15px;height:15px;color:var(--dim)}
.file-node .disclosure {width:12px;height:12px;margin-right:-2px;stroke-width:2}
.file-node[aria-expanded=true] .disclosure {transform:rotate(90deg)}
.file-node.files svg:nth-child(2) {color:var(--folder-color);fill:color-mix(in srgb,currentColor 14%,transparent)}
.file-node.codeFile svg {color:var(--code-color)}
.file-node:is(.video,.imageFile) svg {color:var(--mac-mark)}
.file-node span {flex:1;min-width:0}
.project-choices {padding:1px 10px 10px}
#extra-panel .project-link {display:flex;align-items:center;justify-content:start;width:100%;padding:6px 7px;gap:8px;border-radius:6px;color:var(--ink);text-decoration:none;text-align:left;min-height:32px}
.project-link:hover {background:var(--hover)}
.project-link svg {width:16px;height:16px;color:var(--mac-mark)}
.project-link small {margin-left:auto;max-width:44%;font-size:11px;color:var(--dim);direction:rtl;text-align:right}
.project-open {padding:8px 10px;margin:9px 5px 3px;gap:7px;font-size:13px;background:var(--selection);font-weight:500}
.default-files>summary {margin:0 12px;color:var(--dim);font-size:12px;border-top:1px solid var(--line);font-weight:550}
#extra-panel .file-heading {background:var(--panel-bg);position:sticky;top:-11px;z-index:1;margin:-11px -12px 9px;padding:4px 8px}
#extra-panel .file-heading .x-cluster {flex-wrap:nowrap}
#extra-panel .pdf-page {display:block;width:100%;height:auto;background:white;border-radius:3px}
#extra-panel .pdf-count {font-variant-numeric:tabular-nums;color:var(--dim);font-size:12px;white-space:nowrap;margin-right:6px}
#extra-panel .pdf-prev svg {transform:rotate(180deg)}
#extra-panel.previewing .tree-pane.split {flex:0 1 auto;max-height:clamp(100px,19vh,208px)}
#extra-panel .file-heading button:disabled {opacity:.35}
@media (max-width:760px) {
  #extra-panel.previewing .tree-pane.split {display:none}
}
#extra-panel .file-heading strong {white-space:nowrap;font-size:13px;direction:rtl;unicode-bidi:plaintext;text-align:left}
#extra-panel pre.source-code {white-space:pre;overflow-x:auto;tab-size:4;scrollbar-width:thin}
.source-code .xml-tag {color:light-dark(#814493,#bfabdd)}
.source-code .xml-key {color:light-dark(#175d8f,#98bbe1)}
@container (min-width:526px) and (max-width:775px) {
  body:is(.tool-open,.agents-open) #composer .tools {
    display:grid;grid-template-columns:auto auto minmax(0,1fr) auto auto;gap:3px;justify-items:start
  }
  body:is(.tool-open,.agents-open) #composer .choices {display:contents}
  body:is(.tool-open,.agents-open) #composer #permission-trigger {grid-column:1/4;grid-row:2}
  body:is(.tool-open,.agents-open) #composer #permission-face span {display:block}
  body:is(.tool-open,.agents-open) #composer .actions {grid-column:4/6;grid-row:2;justify-self:end}
}
#extra-panel .x-frame {height:calc(100% - 48px);border:0;border-radius:3px}
.html-notice {margin:18px 8px 14px;line-height:1.55}
.html-notice strong {font-size:15px;font-weight:600}
.html-notice p {margin:3px 0 12px;color:var(--dim)}
.html-actions,.html-open {display:flex;align-items:center;flex-wrap:wrap;gap:7px}
.html-open,.html-source {padding:7px 10px;font-weight:500;border-radius:7px;font-size:13px;line-height:18px}
.html-open {background:var(--ink);color:var(--bg);text-decoration:none}
.html-open svg {width:15px;height:15px}
.html-open:hover {opacity:.85}
.html-actions:has(+ .x-frame) {margin:0 0 10px}
.html-source {color:var(--dim)}
.git-project {display:flex;align-items:center;gap:8px;margin:5px;font-size:15px}
.git-project svg {color:var(--mac-mark)}
.git-project small {margin-left:auto;color:var(--dim);white-space:nowrap;font-size:12px}
#extra-panel .review-changes {margin:0 0 6px;font-weight:550}
#extra-panel .git-change .truncate {direction:rtl;unicode-bidi:plaintext;text-align:left}
#extra-panel .git-change .deleted {color:var(--error)}
#extra-panel .git-change :is(.new,.added) {color:var(--accent)}
`;
document.head.append(style);

function el(tag, cls, text) {
  const item = document.createElement(tag);
  if (cls) item.className=cls;
  if (text!=null) item.textContent=text;
  return item;
}
const glyphs = {
  fold:'M7 3h14v14M3 7h14v14H3z M7 14h6',
  codeFile:'M8 6l-6 6 6 6m8-12 6 6-6 6M14 4l-4 16',
  markdownFile:'M2 5h20v14H2z M5 15V9l3 3 3-3v6 M17 9v6m-2-2 2 2 2-2',
  dataFile:'M9 3H8a2 2 0 0 0-2 2v4q0 3-3 3 3 0 3 3v4a2 2 0 0 0 2 2h1m6-18h1a2 2 0 0 1 2 2v4q0 3 3 3-3 0-3 3v4a2 2 0 0 1-2 2h-1',
  scriptFile:'M3 3h18v18H3z M11 9v6a2 2 0 0 1-4 0M18 10c-3-3-6 1-2 3s1 6-2 3',
  styleFile:'M10 4 6 20m12-16-4 16M5 9h16M3 15h16',
  documentFile:'M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6m-6 4h4',
  imageFile:'M3 4h18v16H3z M3 16l5-5 5 5 3-3 5 5 M15 8h1',
  folderOpen:'M3 18V5h7l2 3h8v3 M3 19l3-8h16l-3 8z',
  folderAdd:'M21 11V8H12l-2-3H3v14h9 M18 13v8m-4-4h8',
  robot:'M12 2v3M5 5h14a2 2 0 0 1 2 2v5a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a2 2 0 0 1 2-2Z M8 9v1M16 9v1M4 22c2-7 14-7 16 0',
  expand:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',
  shrink:'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5',
  analytics:'M4 17V8m8 13V3m8 11V8',
  files:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18',
  file:'M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6m-6 4h6',
  git:'M6 4a2 2 0 1 0 .1 0 M18 4a2 2 0 1 0 .1 0 M6 16a2 2 0 1 0 .1 0 M6 8v8m12-8c0 7-12 1-12 8',
  agents:'M12 3a2 2 0 1 0 .1 0 M5 17a2 2 0 1 0 .1 0 M19 17a2 2 0 1 0 .1 0 M12 7v5 M5 17v-2a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v2',
  activity:'M2 12h5l3-9 4 18 3-9h5',
  loops:'M17 3l3 3-3 3M20 6H9a6 6 0 0 0-5.2 9M7 21l-3-3 3-3M4 18h11a6 6 0 0 0 5.2-9',
  more:'M5 12h.1m6.9 0h.1m6.9 0h.1',
  outline:'M9 6h12M9 12h12M9 18h12M4 6h.1M4 12h.1M4 18h.1',
  review:'M5 3h9l5 5v13H5z M12 8v6m-3-3h6 M9 17.5h6',
  terminal:'M4 6l6 6-6 6M12 19h8',
  right:'M9 5l7 7-7 7',
  panels:'M6 4h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3Zm9 0v16',
  close:'M6 6l12 12M6 18 18 6',
  refresh:'M20 10a8 8 0 1 0-1 6M20 4v6h-6',
  down:'M5 9l7 7 7-7',
  back:'M20 12H4m7-7-7 7 7 7',
  open:'M14 4h6v6M20 4 10 14M10 5H4v15h15v-6',
  chatFolder:'M3 16V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-4 M3 16h10m-6-4-4 4 4 4',
  video:'M3 6h12v12H3z M15 10l6-3v10l-6-3',
  add:'M12 5v14M5 12h14'
};
function svg(name) {
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');
  icon.setAttribute('viewBox','0 0 24 24');
  icon.setAttribute('aria-hidden','true');
  const path=document.createElementNS(icon.namespaceURI,'path');
  path.setAttribute('d',glyphs[name]);
  if (name==='more') path.setAttribute('stroke-width','4');
  icon.append(path);
  return icon;
}
function button(label, action, glyph, cls='x-link') {
  const b=el('button',cls);
  b.type='button';
  b.title=label;
  b.setAttribute('aria-label',label);
  if (glyph) b.append(svg(glyph));
  if (cls!=='icon') b.append(el('span','truncate',label));
  b.onclick=action;
  return b;
}
const note = text=>el('p','x-note',text);
const error = text=>el('p','x-err',text);
const section = text=>el('h3','x-section',text);
const stamp = t=>Number.isFinite(t) && t>0 ? new Date(t).toLocaleString([], {dateStyle:'medium',timeStyle:'short'}) : '';
const host = name=>window.webkit?.messageHandlers?.[name];
const shortStamp = t=>{
  if (!Number.isFinite(t) || t<=0) return '';
  const date=new Date(t);
  return date.toDateString()===new Date().toDateString() ? date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}) :
    date.toLocaleDateString([], {day:'numeric',month:'short'});
};
const labels={files:'Files',git:'Git',agents:'Agents',activity:'Activity',outline:'Outline',review:'Review',terminal:'Terminal',
  loops:'Loops',more:'More',phone:'Connect phone',settings:'Settings',machine:localHost,analytics:'Analytics'};
// Controls per panel. Settings, machine and analytics open only from the optional header and footer buttons.
const triggers=Object.fromEntries(Object.keys(labels).map(name=>[name,[]]));
const compact=matchMedia('(max-width:1060px)'), shown=item=>!!item?.getClientRects().length;
const popup=button('Panels',()=>menu(popup.getAttribute('aria-expanded')!=='true'),'panels','icon');
popup.id='panel-menu';
popup.setAttribute('aria-controls','extra-buttons');
const toolbar=el('div'); toolbar.id='extra-buttons';
toolbar.setAttribute('role','group'); toolbar.setAttribute('aria-label','Panels');
tools.append(popup,toolbar);
function menu(open) {popup.setAttribute('aria-expanded',String(open))}
menu(false);
function bind(name,item) {
  item.setAttribute('aria-controls','extra-panel');
  item.setAttribute('aria-pressed','false');
  item.addEventListener('click',()=>open(name,item));
  triggers[name].push(item);
}
for (const [parent,names] of [[toolbar,['files','git','agents','outline','review','terminal']],[nav,['loops','more']]]) {
  for (const name of names) {
    const b=button(labels[name],null,name,'x-trigger');
    b.id='show-'+name;
    bind(name,b);
    parent.append(b);
  }
}
for (const [id,name] of Object.entries({'footer-settings':'settings','footer-machine':'machine','footer-analytics':'analytics',
  'header-agents':'agents'})) {
  const item=get(id);
  if (item) bind(name,item);
}
if(!window.kestirWindows) {
  const connect=get('header-phone');
  connect.hidden=false;
  bind('phone',connect);
  app.openPhone=()=>{if(tab!=='phone')open('phone',connect)};
}
const loopCount=el('small'), moreArrow=svg('right');
loopCount.id='loops-count'; loopCount.hidden=true;
moreArrow.classList.add('x-go');
get('show-loops').append(loopCount);
get('show-more').append(moreArrow);
let loopRequest=0, loopTimer, serverLoops=null, personalCount=null;
let scheduledPanel;
let loopSearch='', loopSort='next';
function showLoopCount(list) {
  // Until the server answers for the first time there is no count to show. Local checks never stand in for it.
  loopCount.hidden=!!serverLoops && serverLoops.updated_at==null && !personalCount;
  const total=(personalCount??0)+list.filter(loop=>loop.enabled).length;
  loopCount.textContent=total+' Active'+(serverLoops?.stale ? ' · Stale' : '');
  get('show-loops').setAttribute('aria-label',loopCount.hidden ? 'Loops' : 'Loops, '+loopCount.textContent);
}
async function loadLoops(action) {
  const ticket=++loopRequest;
  let wait=30000;
  clearTimeout(loopTimer);
  try {
    const data=await app.api('loops',action);
    if (ticket===loopRequest && data.schedules && window.kestirSchedules) {
      try {personalCount=await window.kestirSchedules.count(app)} catch {personalCount=null}
    }
    if (ticket===loopRequest) {
      serverLoops=data.server || null;
      if (serverLoops?.pending) wait=1000;
      showLoopCount(serverLoops?.loops ?? (data.schedules?[]:data.loops));
      showServerLoops();
    }
    return data;
  } catch (issue) {
    if (ticket===loopRequest && serverLoops) {
      serverLoops={...serverLoops,failed:true,stale:true};
      showLoopCount(serverLoops.loops);
      showServerLoops();
    }
    throw issue;
  } finally {
    // Only server loops need repeated reads, and only while the window is visible.
    if (ticket===loopRequest && serverLoops && !document.hidden) loopTimer=setTimeout(refreshLoopCount,wait);
  }
}
const refreshLoopCount=()=>{
  if (document.hidden) clearTimeout(loopTimer);
  else loadLoops().catch(()=>{});
};
refreshLoopCount();
document.addEventListener('visibilitychange',refreshLoopCount);
// A full-height rail beside the panel on desktop, a menu in the header on narrow windows.
let slot=get('panel-entry');
if (!slot) {slot=el('div'); slot.id='panel-entry'; get('quick-new').before(slot)}
function placeTools() {
  const focused=tools.contains(document.activeElement) ? document.activeElement : null;
  menu(false);
  if (compact.matches) slot.append(tools); else panel.after(tools);
  if (focused) (shown(focused) ? focused : shown(popup) ? popup : get('show-files')).focus({preventScroll:true});
}
compact.addEventListener('change',placeTools);
placeTools();
document.addEventListener('pointerdown',event=>{if (!tools.contains(event.target)) menu(false)});
const heading=el('strong'), body=el('div'), bar=el('div','x-bar');
heading.id='panel-heading'; body.id='panel-content';
panel.setAttribute('aria-labelledby',heading.id);
const dismiss=button('Close panel',close,'close','icon'), refresh=button('Refresh panel',()=>{tree=null;render()},'refresh','icon');
const foldPanel=button('Collapse panel',close,'right','icon');
foldPanel.id='collapse-panel';
foldPanel.setAttribute('aria-controls',panel.id);
foldPanel.title='Collapse panel (Esc)';
dismiss.id='close-panel'; refresh.id='refresh-panel';
const fileActions=el('div','file-actions');
fileActions.setAttribute('role','group');
fileActions.setAttribute('aria-label','File actions');
bar.append(heading,refresh,dismiss);
const environment=el('div'), envLabel=el('div','env-label'), envCaption=el('span'), envHost=el('span','truncate');
const envPath=el('div','env-path'), envActive=el('div','env-active');
const envFolder=button('Change workspace',()=>window.kestirWorkspaceMenu(envFolder),'files','env-folder');
environment.id='panel-environment';
environment.hidden=true;
envFolder.id='panel-folder';
envFolder.setAttribute('aria-haspopup','menu');
envFolder.setAttribute('aria-expanded','false');
envFolder.append(svg('down'));
const envSymbol=svg('file'), envUse=document.createElementNS(envSymbol.namespaceURI,'use');
envSymbol.replaceChildren(envUse);
envLabel.append(envCaption,envSymbol,envHost);
environment.append(envActive,envLabel,envFolder,envPath);
const viewRoot=el('div','view-root'), treePane=el('div','tree-pane');
viewRoot.hidden=treePane.hidden=true;
environment.append(viewRoot);
panel.append(bar,environment,treePane,body,foldPanel);
let tab='',version=0, directory='', preview='', objectURL=null, lastFocus=null, lastWorkspace=app.workspace, lastSlot=app.slot;
const closeAfterJump=matchMedia('(max-width:1250px)');
const toolReplacesChat=matchMedia('(max-width:950px)');
toolReplacesChat.addEventListener('change',()=>{
  if (!tab || fullView(tab)) return;
  if (!toolReplacesChat.matches) app.readVisibleReply();
  else if (get('main').contains(document.activeElement)) dismiss.focus({preventScroll:true});
});
const fullView=name=>name==='loops' || name==='analytics';
const insights=window.kestirInsights({app,el,svg,button,get,body,panel,heading,dismiss,refresh,bar,stamp,
  jumpTo,close,current:()=>tab});
function revoke() {
  fileActions.remove();
  fileActions.replaceChildren();
  const player=body.querySelector('video');
  if (player) {
    player.onerror=player.onloadedmetadata=null;
    player.pause();
    player.removeAttribute('src');
    player.load();
  }
  if (objectURL) URL.revokeObjectURL(objectURL);
  objectURL=null;
}
function loopLayout(enabled) {
  document.body.classList.toggle('loops-open',enabled);
  const label=enabled ? 'Back to chat' : 'Close panel';
  dismiss.className=enabled ? 'x-link' : 'icon';
  dismiss.title=label;
  dismiss.setAttribute('aria-label',label);
  dismiss.replaceChildren(svg(enabled ? 'back' : 'close'));
  if (enabled) dismiss.append(label);
  if (enabled) {
    heading.setAttribute('role','heading');
    heading.setAttribute('aria-level','1');
  } else {
    heading.removeAttribute('role');
    heading.removeAttribute('aria-level');
  }
}
function close() {
  version++;
  revoke();
  body.replaceChildren();
  panel.hidden=true;
  document.body.classList.remove('tool-open');
  const previous=tab;
  if (fullView(tab)) loopLayout(false);
  insights.layout('');
  mark(false);
  tab='';
  const fallback=fullView(previous) ? get('open-sidebar') : popup;
  app.readVisibleReply();
  [lastFocus,toolbar.contains(lastFocus) ? popup : null,...(triggers[previous]||[]),fallback,get('open-sidebar')].find(shown)?.focus({preventScroll:true});
}
function mark(on) {for (const item of triggers[tab]||[]) item.setAttribute('aria-pressed',String(on))}
function open(next,source,keep=false) {
  menu(false);
  if (next===tab) {close(); return}
  // Browsing is per conversation. Switching tools never changes the run target.
  if (!keep) missing='';
  if (next==='files') tree=null;
  mark(false);
  if (matchMedia('(max-width:760px)').matches) app.sidebar(false);
  lastFocus=source;
  if (fullView(tab) || fullView(next)) loopLayout(fullView(next));
  tab=next;
  mark(true);
  document.body.classList.toggle('tool-open',!fullView(tab) && tab!=='agents');
  panel.hidden=false;
  heading.textContent=labels[tab];
  insights.layout(tab);
  dismiss.focus({preventScroll:true});
  render();
}
document.addEventListener('keydown',event=>{
  if (event.key!=='Escape' || event.defaultPrevented || document.querySelector('dialog[open]')) return;
  if (popup.getAttribute('aria-expanded')==='true') {menu(false); popup.focus()}
  else if (tab) close();
});
// An image can also be viewed directly in Files without opening the modal.
document.addEventListener('click',event=>{
  if (tab!=='files' || !preview || event.button!==0 || !body.querySelector('.x-image') ||
      document.querySelector('dialog[open]')) return;
  if (event.target===body || get('main').contains(event.target) &&
      !event.target.closest('button,a,input,select,[data-preview],[role=button]')) go(directory);
},true);
window.addEventListener('pagehide',revoke);
const picker=el('select','truncate'), createFolder=button('Choose a folder',selectFolder,'files','icon');
picker.id='workspace'; picker.setAttribute('aria-label','Workspace');
createFolder.id='choose-folder';
meta.append(createFolder,picker);
let workspaces=[], machineName='', choosing=false, pendingSlot, workspaceRequest=0, lastMachine=app.machine;
const pcDialog=get('pc-folder-dialog'), pcPath=get('pc-path'), pcError=get('pc-path-error');
let folderRequest=0;
function folders() {
  if (app.machine==='mac') return workspaces;
  const paths=new Set(app.remoteInfo?.folders || []);
  if (app.workspace!=='default') paths.add(app.workspace);
  const remoteName=app.machine==='server'?app.serverName:'PC';
  return [{id:'default',name:app.machine==='pc'?'PC workspace':'Workspace',
    path:(app.remoteInfo?.default_folder || 'Default folder on '+remoteName)+' · Files are not synced with this Mac'},...Array.from(paths,path=>({
    id:path,name:path.split(/[\\/]/).filter(Boolean).at(-1) || path,path
  }))];
}
// Only use a registered workspace or the selected host's path. A reply
// preview and an imported project label are not execution environments.
function hostName(target) {
  return target==='server' ? app.serverName : target==='pc' ? app.pcInfo?.machine_label || 'PC' : machineName || localHost;
}
function folderPath(target,id) {
  if (target==='mac') return workspaces.find(w=>w.id===id)?.path || 'Folder unavailable';
  if (id!=='default') return id;
  return app.remoteFor(target)?.default_folder || 'Default folder on '+hostName(target);
}
function syncEnvironment() {
  environment.hidden=!['files','git','agents','outline','review','terminal'].includes(tab);
  if (environment.hidden) return;
  const browsing=projectTab() && !!viewing;
  environment.classList.toggle('browsing',browsing);
  viewRoot.hidden=!browsing;
  if (browsing && viewRoot.title!==viewing.root) {
    viewRoot.title=viewing.root;
    const parts=viewing.root.split('/');
    viewRoot.replaceChildren(svg('files'));
    if (host('openLink') && parts[1]==='Users' && parts.length>4) {
      const parent=el('a','truncate',parts.at(-2));
      parent.href='#';
      parent.title=parent.dataset.open=parts.slice(0,-1).join('/');
      parent.setAttribute('aria-label','Open parent folder, '+parts.at(-2));
      viewRoot.append(parent,svg('right'));
    }
    viewRoot.append(el('strong','truncate',viewing.name),el('small','','Read-only'));
  }
  const target=app.machine, id=app.workspace, chat=app.chat;
  const active=chat?.active_machine, folder=chat?.active_workspace;
  const different=active && folder && (active!==target || folder!==id);
  envActive.hidden=!different;
  if (different) {
    const title=(chat.status==='queued'?'Queued on ':'Running on ')+hostName(active);
    const path=folderPath(active,folder);
    if (envActive.textContent!==title+path) envActive.replaceChildren(el('strong','',title),el('span','',path));
  } else if (envActive.firstChild) envActive.replaceChildren();
  envCaption.textContent=different ? 'Next message' : 'Environment';
  envHost.textContent=envHost.title=hostName(target);
  envLabel.dataset.target=target==='mac' && window.kestirWindows ? 'pc' : target;
  envUse.setAttribute('href',target==='server'?'#cloud':envLabel.dataset.target==='pc'?'#windows-pc':'#pc');
  const label=picker.selectedOptions[0]?.label || 'Workspace';
  envFolder.querySelector('span').textContent=label;
  envFolder.disabled=picker.disabled || picker.options.length<2;
  envFolder.title=folderPath(target,id)+(envFolder.disabled ? '' : '\nChange workspace for the next message');
  envFolder.setAttribute('aria-label',envFolder.disabled ? label : 'Change workspace, '+label);
  const path=folderPath(target,id);
  if (envPath.textContent!==path) envPath.textContent=path;
}
function syncPicker() {
  const items=folders(), chosen=items.find(item=>item.id===app.workspace);
  const remote=app.machine!=='mac', canAdd=remote || !!host('chooseFolder');
  const signature=JSON.stringify([app.machine,items,app.workspace,canAdd]);
  if (picker.dataset.items!==signature) {
    picker.dataset.items=signature;
    picker.replaceChildren();
    if (!chosen) picker.append(new Option(items.length?'Unavailable':'Workspace',app.workspace));
    for (const w of items) {
      const option=new Option(w.name,w.id);
      option.title=w.path;
      picker.append(option);
    }
    if (canAdd) picker.append(new Option(app.machine==='server'?'Enter a server folder…':
      remote?'Enter a PC folder…':'Choose a folder…','__choose'));
  }
  picker.title=chosen?.path || 'Workspace';
  picker.value=app.workspace;
  createFolder.hidden=!canAdd;
  const locked=choosing || app.sending || !!(app.active && !app.chat);
  picker.disabled=locked || (!items.length && !canAdd);
  createFolder.disabled=locked;
  for (const row of body.querySelectorAll('[data-workspace],#add-workspace')) row.disabled=locked;
  syncEnvironment();
  window.kestirSyncPermission?.();
}
async function loadWorkspaces() {
  const ticket=++workspaceRequest;
  try {
    const data=await app.api('workspaces');
    if (ticket===workspaceRequest) {workspaces=data.workspaces; machineName=data.machine_label || ''}
  } catch {if(ticket===workspaceRequest) workspaces=[]}
  if (ticket===workspaceRequest) app.setSidebarFolders(workspaces);
  syncPicker();
}
function selectFolder() {
  if (choosing || app.sending) return;
  pendingSlot=app.slot;
  if (app.machine!=='mac') {
    const server=app.machine==='server';
    ++folderRequest;
    pcDialog.dataset.machine=app.machine;
    pcPath.maxLength=server?1024:480;
    pcPath.disabled=get('pc-folder-form').querySelector('.primary').disabled=false;
    get('pc-folder-title').textContent=server?'Choose a server folder':'Choose a PC folder';
    get('path-label').textContent=server?'Full path on '+app.serverName:'Full path on Windows';
    pcPath.placeholder=server?'/srv/project':'C:\\Projects\\Website';
    pcPath.value=app.workspace==='default'?'':app.workspace;
    pcError.hidden=true;
    pcDialog.showModal();
    pcPath.focus();
    return;
  }
  if (!host('chooseFolder')) return;
  choosing=true;
  syncPicker();
  try {host('chooseFolder').postMessage({})}
  catch {choosing=false; syncPicker()}
}
get('pc-folder-cancel').onclick=()=>pcDialog.close();
get('pc-folder-form').onsubmit=async event=>{
  event.preventDefault();
  const submit=event.currentTarget.querySelector('.primary'), target=pcDialog.dataset.machine;
  const raw=pcPath.value.trim();
  const path=target==='server'?raw.replace(/\/+$/,''):raw;
  if (submit.disabled || target!==app.machine || pendingSlot!==app.slot) return;
  if (target==='server' && (!path.startsWith('/') || path.includes('~'))) {
    pcError.textContent='Enter an absolute path starting with / and without ~.';
    pcError.hidden=false;
    pcPath.focus();
    return;
  }
  submit.disabled=pcPath.disabled=true;
  pcError.hidden=true;
  const slot=pendingSlot, ticket=++folderRequest;
  try {
    const folder=await app.api(target+'-folder',{path});
    if (ticket===folderRequest && pcDialog.open && slot===app.slot && app.machine===target) {
      app.updateWorkspace(folder.path);
      pcDialog.close();
    }
  } catch (issue) {
    if (ticket===folderRequest && pcDialog.open) {pcError.textContent=issue.message; pcError.hidden=false}
  } finally {if (ticket===folderRequest) submit.disabled=pcPath.disabled=false}
};
window.kestirFolderChosen=async item=>{
  if (!choosing) return;
  try {
    if (item?.id) {
      await loadWorkspaces();
      if (app.slot===pendingSlot && app.machine==='mac') app.updateWorkspace(item.id);
    }
  } finally {choosing=false; syncPicker()}
};
picker.onchange=()=>{
  const id=picker.value;
  if (id==='__choose') {syncPicker(); selectFolder()}
  else pickWorkspace(id);
};
function pickWorkspace(id) {
  app.updateWorkspace(id);
  syncPicker();
}
function workspaceChanged() {
  syncPicker();
  if (lastWorkspace===app.workspace && lastMachine===app.machine && lastSlot===app.slot) return;
  const remember=lastSlot!==app.slot;
  if (remember && lastSlot) {
    recentViews.delete(lastSlot);
    if (viewing) recentViews.set(lastSlot,{workspace:lastWorkspace,machine:lastMachine,viewing});
    if (recentViews.size>48) recentViews.delete(recentViews.keys().next().value);
  }
  lastSlot=app.slot;
  const previous=recentViews.get(lastSlot);
  recentViews.delete(lastSlot);
  resetTree();
  viewing=remember && previous?.workspace===app.workspace && previous.machine===app.machine ? previous.viewing : null;
  missing='';
  lastWorkspace=app.workspace;
  lastMachine=app.machine;
  directory=preview='';
  if (projectTab() || tab==='machine') render();
}
document.addEventListener('kestir:workspace',workspaceChanged);
document.addEventListener('kestir:remote',()=>{if (tab==='machine') render()});
document.addEventListener('kestir:sidebar',()=>{if (tab) close()});
document.addEventListener('kestir:navigate',()=>{
  if (fullView(tab) || (tab && toolReplacesChat.matches && tab!=='agents') ||
      (tab==='agents' && (toolReplacesChat.matches || document.body.classList.contains('agents-zoom')))) close();
});
document.addEventListener('kestir:list',()=>{if (tab==='activity') render()});
document.addEventListener('kestir:chat',()=>{
  workspaceChanged();
  if (tab==='files' && tree) updateWorkingFiles(tree);
  if (tab==='outline') showOutline();
  else if (['terminal','machine'].includes(tab)) render();
});
// Paging does not emit a chat event. The page's own button always reflects its state.
new MutationObserver(()=>{if (tab==='outline') showOutline()}).observe(get('load-earlier'),{childList:true,attributes:true});
syncPicker();
loadWorkspaces();
window.kestirOverview({app,el,svg,button,get,stamp,jumpTo,localHost,
  agents:insights.agentSummary, machineLabel:()=>machineName,
  localFolder:id=>workspaces.find(item=>item.id===id),
  openPanel:(name,source)=>{if (tab!==name) open(name,source)},
  showOutput(item,source) {
    const folder=workspaces.find(w=>w.id===item.workspace_id);
    if (!folder) return;
    if (app.machine==='mac' && app.workspace===item.workspace_id) {
      if (viewing) resetTree();
      else tree=null;
      viewing=null;
      missing='';
      go(item.path,true);
    } else {
      window.kestirView({workspace_id:folder.id,name:folder.name,root:folder.path,path:item.path});
    }
    lastFocus=source;
  }
});
// A folder opened from a link in a reply. It never changes where the chat runs.
let viewing=null, missing='', tree=null, expanded=new Set(), sectionId='';
const recentViews=new Map();
function projectTab() {return ['files','git','review'].includes(tab)}
function resetTree() {
  sectionId='';
  tree=null;
  expanded.clear();
  treePane.replaceChildren();
  directory=preview='';
}
function backToChat() {
  viewing=null;
  missing='';
  resetTree();
  render();
}
const shownFolder=()=>viewing?.id || app.workspace;
let playTicket;
window.kestirView=(item,target)=>{
  if (!item || shownFolder()!==item.workspace_id) resetTree();
  else tree=null; // A reply may point at a file created since the previous listing.
  viewing=item && {id:item.workspace_id,name:item.name,root:item.root};
  missing=item ? '' : target;
  preview=item?.path || '';
  sectionId=item?.fragment || '';
  directory=item?.directory || preview.split('/').slice(0,-1).join('/');
  if (tab==='files' || (item && !preview && projectTab())) render();
  else open('files',document.activeElement,true);
  // Only this explicit video link can start playback. Refresh and browsing get a new ticket.
  if (target && /\.(mp4|mov|m4v)$/i.test(target)) playTicket=version;
};
function go(path, file=false) {
  sectionId='';
  directory=file ? path.split('/').slice(0,-1).join('/') : path;
  preview=file ? path : '';
  if (tab!=='files') open('files',undefined,true); else render();
}
function folderName(id) {
  return workspaces.find(item=>item.id===id)?.name || 'Workspace';
}
function fileHeading(workspace) {
  const title=preview+(sectionId?'#'+sectionId:'');
  const row=el('div','x-cluster');
  refresh.before(fileActions);
  if (preview) row.append(button('Back to folder',()=>{
    const file=preview;
    go(directory);
    tree?.rows.get(file)?.focus({preventScroll:true});
  },'back','icon'));
  const name=el('strong','truncate',title); name.title=title;
  row.append(name);
  // The native side acts only on a real click on this exact button.
  const native=(label,id,path,icon,extra)=>{
    const shown=preview || directory;
    const item=button(label,()=>{
      if (shownFolder()!==workspace || shown!==(preview || directory) || opening) return;
      opening={element:item,ticket:version};
      item.disabled=true;
      try {host('openDocument').postMessage({workspace_id:workspace,path,...extra})}
      catch {window.kestirDocumentOpened(false)}
    },icon,'icon');
    item.id=id;
    item.dataset.workspaceId=workspace;
    item.dataset.path=path;
    fileActions.append(item);
  };
  if (window.kestirWindowsDocs) {
    const action=(label,id,path,icon,reveal)=>{
      const item=button(label,null,icon,'icon');
      item.id=id;
      item.dataset.winDocument='';
      item.dataset.folder=workspace;
      if (reveal) item.dataset.reveal=path;
      else {item.dataset.open=path; item.dataset.fileAction='native'}
      fileActions.append(item);
    };
    if (preview && window.kestirDocumentType(preview)) action('Open in default app','open-document',preview,'open');
    action('Show in Explorer','reveal-document',preview || directory || '.','files',true);
  } else if (host('openDocument')) {
    if (host('fileAction') && (sectionId || /\.htm$/i.test(preview)) && /\.html?$/i.test(preview)) {
      const item=button('Open in browser',null,'open','icon');
      item.id='open-document';
      item.dataset.fileAction='native';
      item.dataset.folder=workspace;
      item.dataset.open='./'+title;
      fileActions.append(item);
    } else if (preview && window.kestirDocumentType(preview)) native('Open in default app','open-document',preview,'open');
    native('Show in Finder','reveal-document',preview || directory || '.','files',{action:'reveal'});
  }
  const box=el('div','file-heading');
  if (preview) box.append(row);
  return box;
}
let opening=null;
window.kestirDocumentOpened=ok=>{
  if (!opening) return;
  const {element,ticket}=opening;
  opening=null;
  element.disabled=false;
  if (!ok && ticket===version) (body.hidden?treePane:body).prepend(error('The document did not open.'));
};
function htmlPreview(content,{sheets={},images={}}={}) {
  // Bound expansion even if a document repeats the same large reference.
  let budget=24*1024*1024;
  const take=value=>{
    if (typeof value!=='string' || value.length>budget) return '';
    budget-=value.length;
    return value;
  };
  const css=(value,urls=images)=>value.replace(/url\(\s*["']?([^"'()\r\n]{1,1024}?)["']?\s*\)/gi,
    (all,ref)=>Object.hasOwn(urls,ref.trim())?'url("'+take(urls[ref.trim()])+'")':all);
  const styleText=(value,urls)=>css(value,urls).replaceAll('<','\\3c ');
  // Template content stays inert. Rebuild only ordinary layout and text elements.
  // A parsed document runs no scripts and loads nothing. It keeps the page's own theme attributes.
  const page=new DOMParser().parseFromString(content,'text/html'), source=page.documentElement, result=el('template');
  // JSON data, import maps and empty script tags do not make a page interactive.
  const scripted=Array.from(source.querySelectorAll('script')).some(script=>{
    const type=(script.getAttribute('type') || '').trim().toLowerCase();
    return (!type || type==='module' || /^(?:application|text)\/(?:x-)?(?:java|ecma)script$/.test(type)) &&
      !script.noModule && (script.getAttribute('src')?.trim() || script.textContent.trim());
  });
  const tags=new Set(('a button dialog article aside header footer main section nav div p pre blockquote span br hr details summary figure figcaption picture img style small strong em b i u s code kbd mark sub sup label del ins time h1 h2 h3 h4 h5 h6 ul ol li dl dt dd table thead tbody tfoot tr th td colgroup col caption').split(' '));
  const drop=new Set(('title script noscript link base meta iframe frame frameset embed object svg math audio video source template input textarea select').split(' '));
  const attr=new Set(('class style id title lang dir width height colspan rowspan scope alt open').split(' '));
  const target=sectionId && page.getElementById(sectionId);
  const copy=(from,to,depth)=>{
    if (depth>100) return;
    for (const child of from.childNodes) {
      if (child.nodeType===3) {
        to.append(document.createTextNode(child.data));
        continue;
      }
      if (child.localName==='link' && child.relList?.contains('stylesheet') && !child.hasAttribute('disabled')) {
        const ref=child.getAttribute('href');
        if (Object.hasOwn(sheets,ref)) {
          const sheet=sheets[ref], style=result.content.ownerDocument.createElement('style');
          style.media=child.getAttribute('media') || 'all';
          style.textContent=styleText(take(sheet.css),sheet.urls);
          to.append(style);
        }
      }
      if (child.nodeType!==1 || child.namespaceURI!=='http://www.w3.org/1999/xhtml' || drop.has(child.localName)) continue;
      // Unwrapping an unsupported element must not make its hidden descendants visible.
      const hidden=child.localName!=='style' && (child.hasAttribute('hidden') || child.style.display==='none');
      if (hidden && !(target && child.contains(target))) continue;
      if (!tags.has(child.localName)) {copy(child,to,depth+1); continue}
      const item=result.content.ownerDocument.createElement(child.localName);
      if (child.localName==='button') item.disabled=true;
      for (const {name,value} of child.attributes) {
        if (name==='style') {item.setAttribute(name,css(value)); continue}
        if (child.localName==='img' && name==='src' && Object.hasOwn(images,value)) {
          const src=take(images[value]);
          if (src.startsWith('data:image/')) item.setAttribute('src',src);
          continue;
        }
        if (attr.has(name) || (child.localName==='img' && name==='src' && /^data:image\/(png|jpeg|gif|webp);base64,/i.test(value))) item.setAttribute(name,value);
      }
      // Only a direct link may reveal a hidden section and its enclosing layout.
      if (hidden) item.style.setProperty('display','block','important');
      if (child.localName==='style') item.textContent=styleText(child.textContent);
      else copy(child,item,depth+1);
      to.append(item);
    }
  };
  copy(source,result.content,0);
  if (scripted) {
    // Script-driven routes may not exist in the static DOM. Preserve the
    // sandbox and offer the full URL instead of showing the wrong section.
    const section=sectionId && result.content.getElementById(sectionId);
    if (sectionId && !section) return null;
    if (section?.matches?.('article,section,main,div')) {
      if (section.localName==='article') {
        // A routed article should not be obscured by sticky navigation.
        // Keep style sheets and the ancestors used by its layout.
        for (let node=section;node.parentNode;node=node.parentNode) {
          for (const other of [...node.parentNode.children]) {
            if (other!==node && other.localName!=='style') other.remove();
          }
        }
      }
      section.style.setProperty('display','block','important');
      for (let node=section;node;node=node.parentElement)
        if (node.localName==='details') node.open=true;
    }
    // Test only what survived the copy. A short heading or a single picture can be the whole page.
    // Navigation and a subject label can survive even when the main content needs a script.
    // Prefer a requested section, then a single explicit page root. Avoid guessing from arbitrary IDs.
    const mains=result.content.querySelectorAll('main');
    const roots=mains.length ? mains : result.content.querySelectorAll('#app,#root');
    if (!section && !roots.length && source.querySelector('main,#app,#root')) return null;
    const scope=section || (roots.length===1 ? roots[0] : result.content);
    const walker=document.createTreeWalker(scope,NodeFilter.SHOW_TEXT);
    const text=[];
    while (walker.nextNode()) {
      if (walker.currentNode.parentElement?.localName!=='style') text.push(walker.currentNode.data);
    }
    const visible=text.join(' ').trim().replace(/\s+/g,' ').normalize();
    const loading=/^(?:loading|načítám|načítání|please wait|prosím,? čekejte)(?: (?:data|content|page|podklady|obsah|stránku))? *[.…]*$/i;
    const progress=/^(?:loading|načítám|načítání)[, ]+[^.!?…]{1,60}(?:…|\.{3})$/i;
    if (loading.test(visible) || progress.test(visible)) return null;
    const image='img[src], img[alt]:not([alt=""])';
    if (!visible && !scope.matches?.(image) && !scope.querySelector(image)) return null;
  }
  const shell=tag=>{
    const item=result.content.ownerDocument.createElement(tag);
    for (const {name,value} of page[tag==='html'?'documentElement':'body'].attributes)
      if (['class','style','lang','dir','data-theme'].includes(name)) item.setAttribute(name,value);
    return item.cloneNode().outerHTML.replace('</'+tag+'>','');
  };
  const policy="default-src 'none'; script-src 'none'; connect-src 'none'; frame-src 'none'; object-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'";
  return '<!doctype html>'+shell('html')+'<meta http-equiv="Content-Security-Policy" content="'+policy+'"><meta charset="utf-8"><meta name="referrer" content="no-referrer">'+shell('body')+result.innerHTML;
}
function showHtmlSource(path,content) {
  const notice=el('section','html-notice'), source=el('pre','x-code');
  notice.append(el('strong','','This page needs JavaScript'),el('p','','Scripts are disabled in file previews.'));
  // The host expands leading ~ even after ./, and treats anything starting with http as a web link.
  if (host('openLink') && path===preview && /\.html?$/i.test(path) && !/^~|[:\\\x00-\x1f]/.test(path) &&
      path.split('/').every(part=>part && !part.startsWith('.'))) {
    const actions=el('div','html-actions'), link=el('a','html-open'), toggle=el('button','html-source','View source');
    link.href='#';
    link.dataset.folder=shownFolder();
    link.dataset.open=(/^http/i.test(path)?'./'+path:path)+(sectionId?'#'+sectionId:'');
    link.append(svg('open'),'Open in browser');
    source.hidden=true;
    source.id='html-source';
    toggle.type='button';
    toggle.setAttribute('aria-controls',source.id);
    toggle.setAttribute('aria-expanded','false');
    toggle.onclick=()=>{
      source.hidden=!source.hidden;
      source.textContent=source.hidden?'':content;
      toggle.textContent=source.hidden?'View source':'Hide source';
      toggle.setAttribute('aria-expanded',String(!source.hidden));
    };
    actions.append(link,toggle);
    notice.append(actions);
  } else source.textContent=content;
  body.append(notice,source);
}
function folderInstead(ticket,reason) {
  if (ticket!==version) return;
  const message=el('p','file-fallback',reason);
  message.setAttribute('role','status');
  body.append(message);
  treePane.classList.remove('split');
  body.classList.add('brief-preview');
}
function textPreview(path,content) {
  const block=el('pre','x-code');
  const xml=/\.(plist|xml|svg)$/i.test(path);
  if (xml || fileGlyph({name:path})==='codeFile') block.classList.add('source-code');
  if (!xml || content.length>60000) {
    block.textContent=content;
    return block;
  }
  // Keep the source as text even for SVG, including in the enlarged viewer.
  let start=0;
  for (const match of content.matchAll(/<key>[^<>]*<\/key>|<[^<>]{1,2048}>/gi)) {
    block.append(content.slice(start,match.index),el('span',/^<key>/i.test(match[0])?'xml-key':'xml-tag',match[0]));
    start=match.index+match[0].length;
  }
  block.append(content.slice(start));
  return block;
}
async function showPdf(id,path,ticket) {
  const row=body.querySelector('.file-heading .x-cluster');
  const prev=button('Previous page',()=>load(current-1),'right','icon');
  prev.classList.add('pdf-prev');
  const count=el('span','pdf-count');
  count.setAttribute('aria-live','polite');
  const next=button('Next page',()=>load(current+1),'right','icon');
  const expand=button('Expand preview',()=>window.kestirViewer.expand(image,expand,path),'expand','icon');
  let current=0, image;
  row.append(prev,count,next,expand);
  const output=el('div');
  body.append(output);
  async function load(page) {
    prev.disabled=next.disabled=expand.disabled=true;
    count.textContent='Loading…';
    body.scrollTop=0;
    try {
      const data=await app.api('workspace',{workspace_id:id,action:'pdf-page',path,page});
      if (ticket!==version) return;
      if (data.kind!=='pdf-page' || data.page!==page || data.mime!=='image/png') throw Error();
      const pageImage=el('img','pdf-page');
      pageImage.alt='Page '+page+' of '+data.pages;
      pageImage.src='data:image/png;base64,'+data.content;
      await pageImage.decode();
      if (ticket!==version) return;
      current=page;
      image=pageImage;
      window.kestirViewer?.bind(image);
      output.replaceChildren(image);
      count.textContent=page+' / '+data.pages;
      prev.disabled=page<=1;
      next.disabled=page>=data.pages;
      expand.disabled=!window.kestirViewer;
      body.scrollTop=0;
    } catch (issue) {
      if (ticket!==version) return;
      count.textContent='Page '+page;
      const message=issue.message || 'This PDF page cannot be displayed.';
      output.replaceChildren(error(message+(get('open-document')?' Use the arrow above to open it in the default app.':'')),
        button('Try again',()=>load(page),'refresh','x-link x-action'));
      if (current && current!==page) output.append(button('Back to page '+current,()=>load(current),'back','x-link x-action'));
    }
  }
  await load(1);
}
function showPreview(data,ticket) {
  const {kind,content,mime,path}=data;
  function previewElement(element,markdown) {
    body.append(element);
    if (!window.kestirViewer) return;
    const expand=button('Expand preview',()=>window.kestirViewer.expand(element,expand,path,markdown),'expand','icon');
    body.querySelector('.file-heading .x-cluster')?.append(expand);
  }
  if (kind==='video' && /^\/api\/media\/[a-zA-Z0-9_-]+$/.test(data.url)) {
    const video=el('video','x-video'), info=el('div','video-info'), duration=el('span');
    video.setAttribute('aria-label',path);
    video.controls=true;
    video.playsInline=true;
    video.preload='metadata';
    info.append(el('span','',path.split('.').at(-1).toUpperCase()+' · '+formattedSize(data.size)),duration);
    video.onloadedmetadata=()=>{
      if (ticket!==version) return;
      const seconds=Math.round(video.duration);
      if (Number.isFinite(seconds)) duration.textContent=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
    };
    video.onerror=()=>{
      if (ticket!==version) return;
      video.remove();
      info.remove();
      folderInstead(ticket,'This video cannot be played here.'+(get('open-document')?' Open it in the default app using the arrow above.':''));
    };
    body.append(video,info);
    const play=ticket===playTicket;
    video.src=data.url+(play?'':'#t=0.1');
    if (play) video.play().catch(()=>{}); // The player controls stay available if WebKit requires another gesture.
    return;
  }
  if (kind==='text' && /\.(md|markdown)$/i.test(path)) {
    const page=el('div','reply x-markdown');
    page.dataset.folder=shownFolder();
    window.kestirMarkdown(page,content);
    previewElement(page,content);
    return;
  }
  if (kind==='text') {previewElement(textPreview(path,content)); return}
  let blob;
  if (kind==='html') {
    const html=htmlPreview(content,data.assets);
    if (html===null) return showHtmlSource(path,content);
    blob=new Blob([html],{type:'text/html;charset=utf-8'});
  } else {
    if (!(kind==='pdf' && mime==='application/pdf') && !(kind==='image' && ['image/webp','image/jpeg','image/png'].includes(mime))) throw new Error('Unsupported file type.');
    const raw=atob(content), bytes=new Uint8Array(raw.length);
    for (let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i);
    blob=new Blob([bytes],{type:mime});
  }
  objectURL=URL.createObjectURL(blob);
  if (kind==='image') {
    const image=el('img','x-image');
    image.alt=path;
    image.src=objectURL;
    previewElement(image);
    window.kestirViewer?.bind(image);
    return;
  }
  const frame=el('iframe','x-frame');
  frame.setAttribute('sandbox','');
  frame.referrerPolicy='no-referrer';
  frame.title=path;
  frame.src=objectURL+(kind==='html' && sectionId?'#'+encodeURIComponent(sectionId):'');
  if (kind==='html' && (sectionId || data.assets) && host('openLink') && path===preview &&
      /\.html?$/i.test(path) && !/^~|[:\\\x00-\x1f]/.test(path) && path.split('/').every(part=>part && !part.startsWith('.'))) {
    const row=el('div','html-actions'), link=el('a','html-open');
    link.href='#';
    link.dataset.folder=shownFolder();
    link.dataset.open='./'+path+(sectionId?'#'+sectionId:'');
    link.append(svg('open'),'Open in browser');
    row.append(link,note('Static preview · open in browser for all content'));
    body.append(row);
  }
  previewElement(frame);
}
function formattedSize(bytes) {
  if (bytes<1024) return bytes+' B';
  if (bytes<1048576) return Math.ceil(bytes/1024)+' KB';
  return (bytes/1048576).toFixed(1)+' MB';
}
function fileGlyph(entry) {
  if (entry.dir) return 'files';
  if (/\.(md|mdx|markdown)$/i.test(entry.name)) return 'markdownFile';
  if (/\.(json|jsonc|ya?ml|toml)$/i.test(entry.name)) return 'dataFile';
  if (/\.([cm]?js|jsx)$/i.test(entry.name)) return 'scriptFile';
  if (/\.(css|scss|less)$/i.test(entry.name)) return 'styleFile';
  if (/\.(pdf|docx?|pptx?)$/i.test(entry.name)) return 'documentFile';
  if (/\.(mp4|mov|m4v)$/i.test(entry.name)) return 'video';
  if (/\.(png|jpe?g|gif|webp|svg|heic)$/i.test(entry.name)) return 'imageFile';
  if (/\.(py|swift|[mc]?[jt]sx?|rs|go|css|scss|json|html?|sh|c|cpp|h|java|xml|sql)$/i.test(entry.name)) return 'codeFile';
  return 'file';
}
// These links are suggestions only. The native host checks the real click and
// the exact target before it grants a read-only folder, just like a reply link.
function chatFolders() {
  const links=new Set();
  if (!host('openLink') || app.machine!=='mac' || !app.chat || app.chat.id!==app.active) return links;
  const title=' '+(app.chat.title || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ')+' ';
  const parents=new Set();
  for (const reply of [...get('thread').querySelectorAll('.turn[data-status=done] .reply')].reverse().slice(0,12)) {
    for (const anchor of reply.querySelectorAll('a[data-open]')) {
      const file=anchor.dataset.open;
      if (!/^(?:~|\/Users\/[^/]+)\//.test(file) || /[\x00-\x1f\\:]|\/\./.test(file)) continue;
      const parts=file.split('/');
      // A folder link can itself be the project. Offer its parent for files.
      if (parts.at(-1).includes('.') || !parts.at(-1)) parts.pop();
      const start=file.startsWith('~')?1:3;
      if (parts.length<=start || parts.includes('..')) continue;
      for (let i=parts.length-1;i>start;i--) {
        const name=parts[i].toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
        if (name.length>=3 && title.includes(' '+name+' ')) {links.add(parts.slice(0,i+1).join('/'));break}
      }
      const parent=parts.join('/');
      if (parent!==viewing?.root) parents.add(parent);
      if (links.size>=4 || parents.size>=12) break;
    }
    if (links.size>=4 || parents.size>=12) break;
  }
  links.delete(viewing?.root);
  for (const parent of parents) if (links.size<4) links.add(parent);
  return links;
}
function projectChoices(container) {
  const links=chatFolders();
  const known=workspaces.filter(w=>w.id!=='default' && w.id!==shownFolder());
  if (links.size) {
    container.append(section('From this chat'));
    for (const path of links) {
      const link=el('a','project-link');
      link.title=link.dataset.open=path;
      link.href='#';
      link.append(svg('files'),el('span','truncate',path.split('/').at(-1)),el('small','truncate',path.split('/').slice(-3,-1).join('/')));
      container.append(link);
    }
  }
  if (known.length) {
    container.append(section('Recent folders'));
    for (const item of known.slice(0,5)) {
      const row=button(item.name,()=>{
        resetTree();
        viewing={id:item.id,name:item.name,root:item.path};
        render();
      },'files','project-link');
      row.title=item.path;
      row.append(el('small','truncate',item.path.split(/[\\/]/).slice(-3,-1).join('/')));
      container.append(row);
    }
  }
  if (app.machine==='mac' && host('chooseFolder')) {
    const open=button('Open folder…',selectFolder,'folderAdd','project-open');
    open.title='Choose the project folder for this chat and its next message';
    open.id='add-workspace';
    open.disabled=picker.disabled;
    container.append(open);
  }
}
function selectTreeRow(path) {
  const current=tree?.rows.get(path);
  tree?.selected?.removeAttribute('aria-current');
  if (!current) return;
  tree.selected=current;
  current.setAttribute('aria-current','true');
  if (current.getClientRects().length) current.scrollIntoView({block:'nearest'});
}
function treeSection(label,cls) {
  const box=el('details','tree-section '+cls), summary=el('summary');
  box.open=true;
  summary.append(svg('right'),el('span','truncate',label));
  box.append(summary);
  return box;
}
function markChange(state,row) {
  const path=row.dataset.entry, mark=state.changes.get(path);
  if (!mark) return;
  const badge=el('small','git-mark'+(mark.nested?' nested':''),mark.nested?'':mark.code);
  badge.title=mark.nested?'Contains Git changes':mark.label;
  row.dataset.git=mark.code;
  row.title+=' · '+badge.title;
  row.append(badge);
}
async function loadChanges(state) {
  try {
    const data=await app.api('explorer-status',{workspace_id:state.id});
    if (tree!==state) return;
    for (const change of data.changes) {
      const label=changeName(change.status), path=change.path.replace(/\/$/,'');
      const code=({New:'U',Conflict:'!',Added:'A',Modified:'M',Deleted:'D'})[label];
      const parts=path.split('/');
      parts.pop();
      while (parts.length) {
        const parent=parts.join('/');
        if (state.changes.has(parent)) break;
        state.changes.set(parent,{code,nested:true});
        parts.pop();
      }
      state.changes.set(path,{code,label});
    }
    for (const row of state.rows.values()) markChange(state,row);
  } catch {} // Files remains available when this folder has no supported repository.
}
function showWorkingFiles(state,files) {
  const signature=JSON.stringify(files);
  if (signature===state.signature) return;
  state.signature=signature;
  state.working.hidden=!files.length;
  state.count.textContent=String(files.length);
  const focused=state.list.contains(document.activeElement) && document.activeElement.dataset.workingPath;
  const buttons=files.map(file=>{
    const parts=file.path.split('/'), name=parts.pop(), type=fileGlyph({name});
    const verb=file.running ? {Read:'Reading',Edit:'Editing',Write:'Writing'} : {Read:'Read',Edit:'Edited',Write:'Wrote'};
    const label=verb[file.operation], row=button(name,()=>{
      // A file can have appeared since its parent directory was expanded.
      if (!state.rows.has(file.path)) tree=null;
      go(file.path,true);
    },type,'file-node working-file '+type);
    row.title=file.path+' · '+label;
    row.setAttribute('aria-label',row.title);
    row.dataset.workingPath=file.path;
    row.dataset.running=String(file.running);
    if (parts.length) row.append(el('small','truncate file-location',parts.at(-1)));
    row.append(el('small','file-state',label));
    return row;
  });
  state.list.replaceChildren(...buttons);
  if (focused) buttons.find(row=>row.dataset.workingPath===focused)?.focus({preventScroll:true});
}
async function updateWorkingFiles(state) {
  const chat=app.active;
  if (tab!=='files' || tree!==state || app.machine!=='mac' || !chat || app.chat?.id!==chat) return;
  clearTimeout(state.timer);
  if (state.loading) {state.again=true;return}
  state.loading=true;
  try {
    const result=await app.api('working-files',{chat_id:chat,workspace_id:state.id});
    if (tab==='files' && tree===state && chat===app.active) showWorkingFiles(state,result.files);
  } catch {
    if (tree===state) showWorkingFiles(state,[]);
  } finally {
    state.loading=false;
    if (tab==='files' && tree===state && chat===app.active && (state.again || app.chat?.status==='running')) {
      state.timer=setTimeout(()=>updateWorkingFiles(state),state.again?0:1500);
      state.again=false;
    }
  }
}
function newTree(id) {
  const root=el('div','file-tree'), project=treeSection(viewing?.name || folderName(id),'project-tree');
  project.firstChild.title=viewing?.root || folderPath('mac',id);
  project.append(root);
  const working=treeSection('Working files','working-files'), list=el('div','working-list'), count=el('small');
  working.hidden=true;
  working.firstChild.append(count);
  working.append(list);
  const state={root,project,working,list,count,rows:new Map(),changes:new Map(),id};
  root.setAttribute('role','tree');
  root.setAttribute('aria-label','Project files');
  function focus(row) {
    if (!row) return;
    if (state.tabStop) state.tabStop.tabIndex=-1;
    state.tabStop=row;
    row.tabIndex=0;
    row.focus({preventScroll:true});
    row.scrollIntoView({block:'nearest'});
  }
  root.onkeydown=event=>{
    const row=event.target.closest('[data-entry]');
    if (!row || event.altKey || event.metaKey || event.ctrlKey) return;
    const key=event.key, path=row.dataset.entry;
    if (key==='ArrowLeft') {
      if (row.ariaExpanded==='true') row.click();
      else focus(state.rows.get(path.split('/').slice(0,-1).join('/')));
    } else if (key==='ArrowRight') {
      if (row.ariaExpanded==='false') row.click();
      else if (row.ariaExpanded==='true') focus(row.nextElementSibling.querySelector('[data-entry]'));
    } else if (['Home','End','ArrowDown','ArrowUp'].includes(key)) {
      const items=[...root.querySelectorAll('[data-entry]')].filter(item=>!item.closest('[hidden]'));
      focus(key==='Home'?items[0]:key==='End'?items.at(-1):items[items.indexOf(row)+(key==='ArrowDown'?1:-1)]);
    } else return;
    event.preventDefault();
  };
  async function populate(group,path,depth) {
    group.replaceChildren(note('Loading…'));
    let result;
    try {
      result=await app.api('workspace',{workspace_id:id,action:'list',path});
    } catch (issue) {
      if (tree===state) group.replaceChildren(error(issue.message || 'This folder is unavailable.'),
        button('Try again',()=>populate(group,path,depth),'refresh'));
      return;
    }
    if (tree!==state) return;
    const fragment=document.createDocumentFragment();
    for (const entry of result.entries) {
      const type=fileGlyph(entry), row=button(entry.name,null,type,'file-node '+type);
      row.dataset.entry=entry.path;
      row.setAttribute('role','treeitem');
      row.setAttribute('aria-level',depth+1);
      row.title=entry.path+(entry.dir?'':' · '+formattedSize(entry.size));
      row.tabIndex=state.tabStop?-1:0;
      state.tabStop??=row;
      state.rows.set(entry.path,row);
      markChange(state,row);
      fragment.append(row);
      if (entry.dir) {
        const children=el('div','file-children'), chevron=svg('right');
        chevron.classList.add('disclosure');
        row.prepend(chevron);
        children.setAttribute('role','group');
        fragment.append(children);
        function unfold(on) {
          row.setAttribute('aria-expanded',String(on));
          children.hidden=!on;
          row.children[1].replaceWith(svg(on?'folderOpen':'files'));
          if (on && !children.childElementCount) populate(children,entry.path,depth+1);
        }
        row.onclick=()=>{
          const show=children.hidden;
          if (show) expanded.add(entry.path); else expanded.delete(entry.path);
          unfold(show);
          if (!preview) {
            directory=show ? entry.path : path;
            selectTreeRow(directory || entry.path);
            updateFileActions();
          }
          focus(row);
        };
        row.unfold=unfold;
        unfold(expanded.has(entry.path));
      } else {
        row.onclick=()=>{focus(row);go(entry.path,true)};
      }
    }
    if (!result.entries.length) fragment.append(note(path?'Empty folder':'No visible files in this folder.'));
    if (result.truncated) fragment.append(note('Only part of this folder is shown.'));
    group.replaceChildren(fragment);
    if (!path && id==='default' && !viewing) {
      const choices=el('div','project-choices');
      projectChoices(choices);
      if (choices.childElementCount) {
        const internal=result.entries.every(item=>item.name==='AGENTS.md' || (item.dir && /^tmp\w+$/.test(item.name)));
        project.classList.add('default-files');
        project.open=!internal || !!preview || !!directory;
        if (!result.entries.length) project.replaceWith(choices);
        else if (internal) project.before(choices);
        else project.after(choices);
      }
    }
    if ([preview,directory].some(name=>name && name.split('/').slice(0,-1).join('/')===path)) selectTreeRow(preview || directory);
  }
  state.start=()=>populate(root,'',0);
  return state;
}
function showTree(id) {
  const parts=directory?directory.split('/'):[];
  let path='';
  for (const part of parts) {
    path=path?path+'/'+part:part;
    expanded.add(path);
    tree?.rows.get(path)?.unfold?.(true);
  }
  if (!tree || tree.id!==id) {
    tree=newTree(id);
    treePane.replaceChildren(tree.working,tree.project);
    tree.start();
    loadChanges(tree);
    updateWorkingFiles(tree);
  }
  treePane.hidden=false;
  treePane.classList.toggle('split',!!preview);
  if (preview || directory) {
    tree.project.open=true;
    selectTreeRow(preview || directory);
  }
}
function updateFileActions() {
  fileActions.replaceChildren();
  if (viewing) {
    refresh.before(fileActions);
    fileActions.append(button('Back to chat folder',backToChat,'chatFolder','icon'));
  }
  if (tab!=='files') return;
  const header=fileHeading(shownFolder());
  if (preview) body.append(header);
  else {
    fileActions.prepend(button('Collapse all folders',()=>{
      expanded.clear();
      directory='';
      tree=null;
      render();
    },'fold','icon'));
  }
}
function showGit(data) {
  const top=el('div','git-project'), name=el('strong','truncate',data.repository);
  name.title=data.scope || data.repository;
  top.append(svg('git'),name,el('small','',data.remote?'Remote configured':'Local only'));
  body.append(top,section(data.branch || 'Git changes'));
  if (data.scoped) body.append(note('Showing changes in '+(viewing?.name || folderName(shownFolder()))+' only.'));
  const count=data.changes.length;
  if (!count) body.append(note('No visible changes.'));
  else {
    const review=button('Review changes',()=>open('review',lastFocus),'review','x-row review-changes');
    review.append(el('small','',count+(count===1?' file':' files')),svg('right'));
    body.append(review);
  }
  for (const change of data.changes) {
    const dir=change.path.endsWith('/'), path=change.path.replace(/\/$/,'');
    const row=button(path,()=>go(path,!dir),fileGlyph({name:path,dir}),'x-row git-change');
    const label=changeName(change.status);
    row.append(el('small',label.toLowerCase(),label));
    if (label==='Deleted') row.disabled=true;
    body.append(row);
  }
  if (data.omitted) body.append(note(data.omitted+' hidden or unsupported items omitted.'));
  if (data.truncated) body.append(note('Only part of the changes is shown.'));
}
function splitDiff(diff) {
  const files=new Map();
  for (const part of ('\n'+diff).split('\ndiff --git ').slice(1)) {
    const lines=part.split('\n'), names=lines.shift();
    if (lines.at(-1)==='') lines.pop();
    // Renames are off, so both halves of the header name the same file.
    const half=names.slice(0,(names.length-1)/2);
    const path=half.startsWith('"') ? half.slice(3,-1).replace(/\\(["\\])/g,'$1') : half.slice(2);
    const start=lines.findIndex(line=>line.startsWith('@@'));
    const hunks=start<0 ? [] : lines.slice(start);
    files.set(path,{hunks,header:start<0 ? lines : [],
      added:hunks.filter(line=>line[0]==='+').length,removed:hunks.filter(line=>line[0]==='-').length});
  }
  return files;
}
function diffView(file) {
  const view=el('pre','x-code x-diff'), kinds={'+':'add','-':'del','@':'hunk'};
  let block, kind;
  for (const line of file.hunks) {
    const next=kinds[line[0]]||'';
    if (!block || next!==kind) {block=el('span',next,line); kind=next; view.append(block)}
    else block.append('\n'+line);
  }
  return view;
}
function changeName(status) {
  if (status==='??') return 'New';
  if (status.includes('U')) return 'Conflict';
  return status.includes('D') ? 'Deleted' : status.includes('A') ? 'Added' : 'Modified';
}
function showReview(data,workspace) {
  const files=splitDiff(data.diff || ''), count=data.changes.length;
  const sum=key=>Array.from(files.values()).reduce((total,file)=>total+file[key],0);
  const totals=files.size ? ' · +'+sum('added')+' -'+sum('removed') : '';
  body.append(section(count ? count+(count===1?' changed file':' changed files')+totals : 'No visible changes'),
    note('Uncommitted changes in '+(data.repository || folderName(workspace))+(data.branch?' on '+data.branch:'')+
      (data.scoped?' · Only '+(viewing?.name || folderName(workspace)):'')+'. Review is read-only.'));
  data.changes.forEach((change,index)=>{
    const file=files.get(change.path), dir=change.path.endsWith('/'), label=changeName(change.status);
    const item=el('details','x-file'), summary=el('summary'), name=el('span','truncate',change.path);
    name.title=change.path;
    summary.append(svg('down'),name,el('small','',label+(file?.hunks.length ? ' · +'+file.added+' -'+file.removed : '')));
    item.dataset.change=change.path;
    item.append(summary);
    item.ontoggle=()=>{
      if (!item.open || item.childElementCount>1) return;
      if (file?.hunks.length) item.append(diffView(file));
      else if (change.status==='??') item.append(note(dir ? 'New folder. Git does not track it yet.' : 'New file. Git has no earlier version to compare.'));
      else if (file) item.append(note(file.header.some(line=>line.startsWith('Binary files')) ? 'Binary file. No text diff is available.' : 'No text changes. Only file details changed.'));
      else item.append(note('The diff for this file is not available.'));
      if (label!=='Deleted') item.append(button(dir?'Open folder':'Open file',()=>go(dir?change.path.slice(0,-1):change.path,!dir),dir?'files':'file','x-link x-action'));
    };
    item.open=index===0;
    body.append(item);
  });
  if (data.omitted) body.append(note(data.omitted+' hidden or unsupported items omitted.'));
  if (data.truncated) body.append(note('Only part of the changes is shown.'));
}
let jumpTicket=0;
document.addEventListener('kestir:navigate',()=>{jumpTicket++});
async function jumpTo(chatId,id) {
  if (tab && closeAfterJump.matches) close();
  const ready=app.openChat(chatId);
  const mine=++jumpTicket;
  await ready;
  while (mine===jumpTicket && app.chat?.id===chatId) {
    if (app.chat.messages.some(m=>m.request_id===id)) {jump(id);return}
    const earlier=app.chat.earlier_count;
    if (!earlier) return;
    await get('load-earlier').onclick();
    if (!app.chat || app.chat.earlier_count>=earlier) return;
  }
}
function jump(id) {
  const turn=Array.from(get('thread').children).find(item=>item.dataset.requestId===id);
  if (!turn) return;
  if (tab && closeAfterJump.matches) close();
  const scroller=get('messages');
  scroller.scrollTop+=turn.getBoundingClientRect().top-scroller.getBoundingClientRect().top-16;
  app.holdPosition();
  turn.animate([{backgroundColor:'var(--selection)'},{backgroundColor:'transparent'}],900);
}
const outlineNote=note(''), outlineList=el('div'), outlineMore=button('Load earlier',()=>get('load-earlier').click(),null,'x-link x-action');
outlineList.id='outline-prompts'; outlineMore.id='outline-earlier';
let outlineKey='', outlineCurrent='';
function showOutline() {
  const chat=app.chat, earlier=get('load-earlier');
  if (!outlineList.isConnected) {outlineKey=''; body.replaceChildren(outlineNote,outlineMore,outlineList)}
  const more=!!chat && !earlier.hidden, label=earlier.textContent;
  if (!more && document.activeElement===outlineMore) dismiss.focus({preventScroll:true});
  outlineMore.hidden=!more;
  outlineMore.setAttribute('aria-disabled',String(earlier.disabled));
  outlineMore.title=label; outlineMore.setAttribute('aria-label',label);
  outlineMore.lastChild.textContent=label;
  const prompts=chat ? chat.messages.filter(m=>m.text || m.has_image) : [];
  outlineNote.textContent=!app.active ? 'Open a conversation to see its prompts.' : !chat ? 'This conversation is not loaded yet.' :
    prompts.length ? 'Select a prompt to scroll to it.' : more ? 'No prompts in the loaded messages.' : 'No prompts in this conversation yet.';
  const key=JSON.stringify([app.active,prompts.map(m=>m.request_id)]);
  if (key===outlineKey) return;
  outlineKey=key;
  const focused=outlineList.contains(document.activeElement) ? document.activeElement.dataset.prompt : '';
  outlineList.replaceChildren(...prompts.map(m=>{
    const text=(m.text||'').slice(0,400).replace(/\s+/g,' ').trim().slice(0,200) || 'PNG attached', time=shortStamp(m.created_at);
    const row=button(text,()=>{
      outlineCurrent=m.request_id;
      for (const item of outlineList.children) select(item);
      jump(m.request_id);
    },null,'x-row');
    row.dataset.prompt=m.request_id;
    if (time) row.append(el('small','',time));
    select(row);
    return row;
  }));
  if (focused) Array.from(outlineList.children).find(row=>row.dataset.prompt===focused)?.focus({preventScroll:true});
}
function select(row) {
  const current=row.dataset.prompt===outlineCurrent;
  row.classList.toggle('current',current);
  if (current) row.setAttribute('aria-current','true'); else row.removeAttribute('aria-current');
}
// The activity endpoint carries categorical labels and times only.
function showTerminal(data,ticket) {
  const list=el('div'); list.id='terminal-activity';
  body.append(note('Read-only. Commands cannot be run from this panel.'),section('Recent activity in this chat'),list,
    note('No command transcript is available here. Select an action to see the available details in the chat.'));
  let seen;
  function fill(events) {
    const rows=events.filter(event=>event.kind==='tool' && event.chat_id===app.active), key=JSON.stringify(rows);
    if (key===seen) return;
    seen=key;
    list.replaceChildren(...rows.map(event=>{
      const time=new Date(event.created_at).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});
      const row=button(event.label,()=>jump(event.request_id),['Shell','Run command'].includes(event.label)?'terminal':'activity','x-row');
      row.dataset.action=event.label;
      row.setAttribute('aria-label',event.label+', '+time);
      row.disabled=!app.chat?.messages.some(m=>m.request_id===event.request_id);
      row.append(el('small','',time));
      return row;
    }));
    if (!rows.length) list.append(note(app.active ? 'No commands or tools recorded for this chat.' : 'Open a conversation to see its activity.'));
  }
  fill(data.events);
  async function follow() {
    if (ticket!==version || app.chat?.status!=='running') return;
    try {
      const next=document.hidden ? null : await app.api('activity');
      if (ticket!==version) return;
      if (next) fill(next.events);
    } catch {}
    setTimeout(follow,2500);
  }
  setTimeout(follow,2500);
}
function showMachine(data) {
  heading.textContent=app.machine==='server'?'Server':app.machine==='pc'?'PC':localHost;
  const list=el('dl'), targets=el('div','host-switch');
  for (const option of get('machine').options) {
    const id=option.value, label=option.label;
    const target=button(label,()=>{
      const select=get('machine');
      if (select.disabled || select.value===id) return;
      select.value=id;
      select.dispatchEvent(new Event('change',{bubbles:true}));
    },null,'host-option');
    target.title=option.title;
    target.setAttribute('aria-pressed',String(app.machine===id));
    target.disabled=get('machine').disabled;
    targets.append(target);
  }
  body.append(targets);
  for (const [label,value] of [['Conversations',data.chats.filter(c=>(c.machine || 'mac')===app.machine).length],
       ['Running now',data.chats.filter(c=>c.status==='running' && (c.active_machine || 'mac')===app.machine).length]])
    list.append(el('dt','',label),el('dd','',String(value)));
  body.append(section(app.machine==='server'?app.serverTitle:app.machine==='pc'?'PC · Windows':machineName || localHost),list,section('Workspace'),
    note(app.active ? 'The folder used by this conversation.' : 'The folder used by your next conversation.'));
  for (const item of folders()) {
    const current=item.id===app.workspace;
    const row=button(item.name,()=>pickWorkspace(item.id),'files','x-row');
    row.dataset.workspace=item.id;
    row.title=item.path;
    row.classList.toggle('current',current);
    row.setAttribute('aria-pressed',String(current));
    body.append(row,note(item.path));
  }
  if (!folders().length) body.append(note('Workspaces are unavailable.'));
  if (app.machine!=='mac' || host('chooseFolder')) {
    const add=button('Choose a folder',selectFolder,'add','x-link x-action');
    add.id='add-workspace';
    body.append(add);
  }
  syncPicker();
}
function showActivity(data,ticket) {
  const box=el('div');
  body.append(box);
  let snapshot='';
  function draw(data) {
    const chats=new Map(data.chats.map(c=>[c.id,c]));
    const key=JSON.stringify(data.events.map(e=>[e,chats.get(e.chat_id)?.title]));
    if (snapshot===key) return;
    snapshot=key;
    const top=body.scrollTop, focus=document.activeElement.dataset.event;
    box.replaceChildren();
    if (!data.events.length) box.append(note('No recent activity.'));
    for (const event of data.events) {
      const chat=chats.get(event.chat_id);
      const row=button(event.label || event.kind,()=>jumpTo(event.chat_id,event.request_id),'activity','x-row');
      row.disabled=!chat;
      row.dataset.kind=event.kind;
      row.dataset.event=event.request_id+'-'+event.created_at+'-'+event.kind;
      row.setAttribute('aria-label',[row.title,chat?.title,stamp(event.created_at)].filter(Boolean).join(', '));
      box.append(row,note([chat?.title,stamp(event.created_at)].filter(Boolean).join(' · ')));
      if (focus===row.dataset.event) row.focus({preventScroll:true});
    }
    body.scrollTop=top;
  }
  draw(data);
  async function follow() {
    if (ticket!==version) return;
    try {
      if (!document.hidden && app.chats.some(c=>c.status==='running')) {
        const next=await app.api('activity');
        if (ticket===version) draw(next);
      }
    } catch {}
    if (ticket===version) setTimeout(follow,1500);
  }
  setTimeout(follow,1500);
}
function serverLoop(loop) {
  const block=el('div','x-loop'), title=el('div','x-cluster'), plan=el('div','x-cluster');
  const failed=loop.state==='failed', result={running:'Running',succeeded:'Succeeded',failed:'Failed'}[loop.state];
  block.dataset.serverLoop=loop.id;
  title.append(el('strong','',loop.name));
  if (failed) title.append(el('span','x-pill bad',result));
  plan.append(el('span','',loop.schedule || 'No schedule'),
    el('span',loop.enabled ? 'x-pill on' : 'x-pill',loop.enabled ? 'Active' : 'Paused'),el('span','x-pill','Read-only'));
  const summary=el('div'), times=el('div','loop-times');
  summary.append(title,note([loop.host,loop.description].filter(Boolean).join(' · ')));
  if (loop.enabled && loop.nextRunAt) times.append(note('Next run · '+stamp(loop.nextRunAt)));
  if (loop.lastRunAt) times.append(note(['Last run',!failed && result,stamp(loop.lastRunAt)].filter(Boolean).join(' · ')));
  block.append(summary,plan,times);
  return block;
}
// Redraws only its own section, so a refresh never touches the local controls below it.
function showServerLoops() {
  const list=get('server-loops'), status=get('server-loops-status');
  if (!list || !serverLoops) return;
  const {loops,updated_at,failed,stale}=serverLoops;
  const last=updated_at ? ' Last update '+stamp(updated_at)+'.' : '';
  const text=failed ? "Server loops can't be reached. Check Tailscale on this Mac."+last : stale ? 'Updating…'+last :
    updated_at==null ? 'Loading…' : loops.length ? '' : 'No server loops.';
  if (status.textContent!==text) status.textContent=text;
  status.hidden=!text;
  const next=loop=>loop.enabled && loop.nextRunAt || Infinity;
  const visible=loops.filter(entry=>[entry.name,entry.host,entry.description].join(' ').toLowerCase().includes(loopSearch));
  visible.sort((a,b)=>loopSort==='name' ? a.name.localeCompare(b.name) :
    (next(a)===next(b) ? b.enabled-a.enabled : next(a)-next(b)) || a.name.localeCompare(b.name));
  list.replaceChildren(...visible.map(serverLoop));
  if (loops.length && !visible.length) list.append(note('No matching server loops.'));

}
function showLoops(data) {
  if (data.schedules && window.kestirSchedules) {
    scheduledPanel??=el('div');
    scheduledPanel.id='personal-loops';
    body.append(scheduledPanel);
    window.kestirSchedules.mount(scheduledPanel,app,refreshLoopCount);
  }
  if (data.server) {
    const status=note(''), list=el('div');
    status.id='server-loops-status'; status.setAttribute('role','status');
    list.id='server-loops';
    const controls=el('div','x-cluster'), search=el('input'), order=el('select');
    search.type='search'; search.placeholder='Search server loops'; search.value=loopSearch;
    search.setAttribute('aria-label','Search server loops');
    search.oninput=()=>{loopSearch=search.value.toLowerCase().trim();showServerLoops()};
    order.append(new Option('Next run','next'),new Option('Name','name'));
    order.value=loopSort; order.setAttribute('aria-label','Sort server loops');
    order.onchange=()=>{loopSort=order.value; showServerLoops()};
    controls.id='loop-filter'; controls.append(search,order);
    const head=el('div','loop-heading');
    head.append(section('Server loops'),controls);
    body.append(head,status,list,section('Checks on '+(window.kestirWindows?'this PC':'this Mac')));
    serverLoops??=data.server;
    showServerLoops();
  }
  if (!data.server && data.schedules) body.append(section('Checks on '+(window.kestirWindows?'this PC':'this Mac')));
  body.append(note('These checks run while the app is open. Your choices are saved locally.'));
  for (const loop of data.loops) {
    const block=el('div','x-loop'), line=el('div','x-cluster'), label=el('label'), check=el('input');
    check.type='checkbox';
    check.checked=loop.enabled;
    check.setAttribute('aria-label','Enable '+loop.name);
    check.onchange=()=>render({id:loop.id,enabled:check.checked});
    label.append(check,'Enabled');
    line.append(el('strong','',loop.name),label,button('Run now',()=>render({id:loop.id,run:true})));
    const interval=loop.interval%60===0 ? loop.interval/60+' min' : loop.interval+' sec';
    block.dataset.loop=loop.id;
    block.append(line,note('Every '+interval+(loop.last_run?' · Last run '+stamp(loop.last_run):'')),note(loop.result+' · Repairs '+loop.repairs));
    body.append(block);
  }
}
let importing=false, importResult='';
async function importFile(file) {
  if (!file || importing) return;
  importing=true;
  importResult='Checking history…';
  showImportState();
  try {
    if (file.size>8*1024*1024) throw new Error('Choose a JSON file up to 8 MiB.');
    const payload=JSON.parse(await file.text());
    if (payload?.version!==1 || !Array.isArray(payload.chats)) throw new Error('Choose a version 1 history export.');
    const result=await app.api('import',payload);
    importResult='Imported '+result.imported+' conversations. Skipped '+result.skipped+'.';
    await app.reload();
    if (tab==='more') render();
  } catch (issue) {importResult=issue instanceof SyntaxError ? 'The file is not valid JSON.' : issue.message}
  finally {importing=false; showImportState()}
}
function showImportState() {
  const result=get('import-result');
  if (result) {
    result.textContent=importResult;
    get('choose-history').disabled=importing;
  }
}
function phoneSettings(target, guided=false) {
  const area=el('div'), heading=section('Remote Sessions');
  area.id='phone';
  area.classList.toggle('phone-guide',guided);
  if(!guided)target.append(heading);
  target.append(area);
  const title=text=>el('h3','phone-title',text);
  const action=(label,fn)=>button(label,fn,null,'x-link x-action');
  const primary=(label,fn)=>button(label,fn,null,'x-link phone-primary');
  const external=(label,url)=>{
    const link=el('a','phone-link',label);
    link.href=link.dataset.open=url;
    link.target='_blank'; link.rel='noopener noreferrer';
    return link;
  };
  const check=()=>refresh({action:'check'});
  const disable=()=>refresh({enabled:false});
  const setup={
    missing:['Install Tailscale on this Mac','Download Tailscale, move it to Applications and open it. Sign in, then connect from the menu bar.'],
    login:['Sign in to Tailscale','Open Tailscale from the Mac menu bar, sign in and connect. Then come back here.'],
    approval:['Approve this Mac','Ask your Tailscale administrator to approve this Mac. Then connect from the menu bar.'],
    offline:['Connect this Mac to Tailscale','Open Tailscale from Applications, sign in and choose Connect from the menu bar.']
  };
  let timer, revision=0, last, snapshot;
  function launchTailscale() {
    const launch=action('Open Tailscale',async()=>{
      launch.disabled=true;
      try {await app.api('phone',{action:'open-tailscale'})}
      catch {launch.replaceWith(error('Open Tailscale from Applications, then check again.'))}
      finally {launch.disabled=false}
    });
    return launch;
  }
  function showSetup(state) {
    const [label,hint]=setup[state] || setup.offline;
    area.append(title(label),note(hint));
    const next=state==='missing'?external('Download Tailscale for Mac','https://tailscale.com/download/mac'):launchTailscale();
    const retry=action('Check again',check);
    next.classList.add('phone-primary');
    next.addEventListener('click',()=>{next.classList.remove('phone-primary');retry.classList.add('phone-primary')});
    area.append(next,retry,note('Only this Mac needs Tailscale for Remote Sessions. Nothing is public yet.'));
  }
  async function refresh(command) {
    if(!area.isConnected)return;
    if(command?.enabled && !confirm('Connect over your private Tailscale network? The paired phone can read shared conversations and send read-only messages on this Mac.'))return;
    if(command?.action==='start-remote' && !confirm('Make the pairing page public through Tailscale Funnel? Your phone needs a code and your approval to start new chats and control shared chats on this Mac, PC and server. Bypass can run commands and change files without asking.'))return;
    if(command?.action==='renew' && last?.paired && !confirm('Disconnect the paired phone and issue a new code?'))return;
    const run=++revision;
    clearTimeout(timer);
    if(command)area.querySelectorAll('button').forEach(b=>b.disabled=true);
    if(command?.action==='check')area.replaceChildren(note('Checking Tailscale on this Mac…'));
    if(command?.action==='start-remote')area.replaceChildren(note('Starting Remote Sessions…'));
    try {
      const current=await app.api('phone',command);
      if(run!==revision)return;
      app.remoteEnabled(current.enabled);
      if(!area.isConnected)return;
      const remote=current.mode==='remote';
      if(current.enabled)timer=setTimeout(()=>refresh(),remote?1500:current.paired?7000:3000);
      const next=JSON.stringify([current.enabled,current.paired,current.mode,current.code,current.verify,current.expires_at,current.reconnecting,current.remember]);
      if(!command && snapshot===next)return;
      snapshot=next;
      const ended=last?.enabled && !current.enabled && !command;
      last=current;
      area.replaceChildren();
      heading.textContent=remote || !current.enabled?'Remote Sessions':'Phone access';
      if(!current.enabled) {
        if(current.setup==='permission') {
          area.append(title('Allow Funnel in Tailscale'),
            note('Open the Tailscale permission page and review the network changes. If you agree, enable Funnel there and come back here.'),
            external('Review Funnel permissions',current.permission_url),
            primary('Start Remote Sessions',()=>refresh({action:'start-remote'})),
            button('Back to connection options',check));
          return;
        }
        if(current.setup && current.setup!=='ready'){showSetup(current.setup);return}
        if(ended)area.append(note('Phone access ended. Start again for a new code.'));
        if(guided)area.append(title('Use your phone anywhere'));
        area.append(note('Keep this Mac awake and connected to Tailscale. Your phone only needs a browser.'),
          note('Tailscale Funnel makes the pairing page public. Scan the QR code, tap Connect and approve your phone here.'),
          primary('Start Remote Sessions',()=>refresh({action:'start-remote'})),
          note('Chats are shared by default. To hide a chat, clear the Allow phone control checkbox in the conversation title menu.'),
          section('Private network'),note('For read-only access, connect both devices to the same Tailscale account.'),
          action('Enable private access',()=>refresh({enabled:true})));
        if(!guided)area.append(button('Check Tailscale',check));
        return;
      }
      const actions=el('div','x-cluster');
      if(current.paired) {
        area.append(title(current.reconnecting?'Reconnecting to your phone':'Phone connected'));
        const paired=note(current.reconnecting ? 'Open Tailscale and connect this Mac. Your phone is remembered and will reconnect automatically.' :
          current.remember ? 'Paired until disconnected. Public access resumes when KESTIR CODE reopens.' :
          'Paired until '+stamp(current.expires_at)+'. Quitting KESTIR CODE ends access.');
        paired.id='phone-paired';
        area.append(paired);
        if(current.reconnecting)area.append(launchTailscale());
        if(remote && !current.reconnecting)area.append(note('Clear Allow phone control in the conversation title menu to hide a conversation from your phone.'));
      } else if(current.verify) {
        area.append(title('Compare the numbers'),note('Approve only if your phone shows the same six digits.'));
        const verify=el('strong','',current.verify);
        verify.id='phone-verify';
        area.append(verify,note(current.remember ? 'Remember this phone until disconnected. Public access resumes when KESTIR CODE reopens.' :
          'This pairing lasts up to 12 hours.'),note('New chats start in Read-only. Your phone can select project folders and reuse shared permissions. Bypass can run commands and change files without asking.'),
          primary('Approve phone',()=>refresh({action:'approve',verify:current.verify})),button('Deny and turn off',disable));
        return;
      } else if(current.code && current.expires_at>Date.now()) {
        area.append(title(current.qr?'Scan with your phone camera':'Open this address on your phone'));
        if(current.qr) {
          const image=el('img');
          image.id='phone-qr'; image.alt='Scan to open KESTIR CODE'; image.src=current.qr;
          area.append(image);
        }
        area.append(el('div','phone-url',current.url),note(remote && current.qr ?
          'Tap Connect on your phone. If the code is blank, enter these digits.' : 'Enter this code on your phone.'));
        const code=el('strong','',current.code);
        code.id='phone-code';
        const expires=new Date(current.expires_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
        area.append(code,note('Valid until '+expires+(current.qr ? '. Keep both codes private.' : '. Keep this code private.')));
        if(remote)area.append(note('Then compare the numbers and approve here. The first connection may take a few minutes.'));
        area.append(note('Want an app icon? Before you tap Connect, add the page to your Home Screen. Then open the icon and type the 8 digits.'));
      } else area.append(note('No active code. Choose New code to pair your phone.'));
      if(!current.reconnecting)actions.append(action('New code',()=>refresh({action:'renew'})));
      actions.append(button('Disable access',disable));
      area.append(actions);
    } catch (issue) {
      if(run!==revision || !area.isConnected)return;
      snapshot=null;
      area.replaceChildren(error(issue.status ? issue.message : 'Could not check phone access. Check this Mac and try again.'));
      if(command?.action==='start-remote')area.append(note('If Tailscale asks for permission, review the request in your browser and try again.'),
        external('Check Funnel requirements','https://tailscale.com/kb/1223/funnel'));
      area.append(action('Check status',check),button('Disable access',disable));
    }
  }
  if(guided)check();
  else {area.append(note('Checking…'));refresh()}
}
function settings() {
  const guide=button('Getting started',()=>{close();app.openGuide()},'outline','x-row');
  guide.id='getting-started';
  const activity=button('Activity',()=>open('activity',lastFocus),'activity','x-row');
  activity.id='show-activity';
  body.append(guide,activity);
  if (tab==='more') body.append(button('Analytics',()=>open('analytics',lastFocus),'analytics','x-row'));
  const archive=get('archive-filter');
  if (tab==='more' && !archive.hidden) {
    const link=button('Archived conversations',()=>{
      close(); app.sidebar(true);
      if (archive.getAttribute('aria-expanded')!=='true') archive.click();
      archive.focus();
    },'outline','x-row');
    link.id='view-archive';
    body.append(link);
  }
  const accent=el('select'); accent.id='accent'; accent.setAttribute('aria-label','Accent color');
  for(const [key,label] of Object.entries({green:'Pine',slate:'Slate',indigo:'Indigo',sand:'Sand'})) accent.append(new Option(label,key));
  accent.value=document.documentElement.dataset.accent || 'green';
  accent.onchange=()=>{document.documentElement.dataset.accent=accent.value;app.savePreference({accent:accent.value})};
  body.append(section('Accent color'),accent);
  body.append(section('Conversations'),el('p','small','Codex and Claude Code use their own sessions when available. API and Ollama chats send previous messages and attachments from this conversation.'));
  if (!window.kestirWindows) phoneSettings(body);
  const input=el('input'); input.type='file'; input.accept='.json,application/json'; input.hidden=true; input.id='history-file';
  input.onchange=()=>{const file=input.files[0]; input.value=''; importFile(file)};
  const choose=button('Import history',()=>input.click(),'file','x-link x-action');
  choose.id='choose-history';
  const result=note(importResult); result.id='import-result'; result.setAttribute('role','status');
  choose.title='Import a version 1 JSON export up to 8 MiB. Existing conversations are kept.';
  body.append(section('Data and application'),input,choose,result);
  showImportState();
  body.append(button('About KESTIR CODE',showAbout,'right'));
}
function showAbout() {
  const dialog=el('dialog'), heading=el('h2','','About KESTIR CODE');
  heading.id='about-heading';
  dialog.id='licenses';
  dialog.setAttribute('aria-labelledby',heading.id);
  const licenses=el('details'), summary=el('summary','', 'Third-party licenses'), licenseText=el('pre');
  licenses.append(summary,licenseText);
  licenses.ontoggle=async()=>{
    if (!licenses.open || licenseText.textContent) return;
    licenseText.textContent='Loading…';
    try {
      const response=await fetch('/THIRD_PARTY_NOTICES.txt',{cache:'no-store'});
      if (!response.ok) throw new Error();
      licenseText.textContent=await response.text();
    } catch {licenseText.textContent='Licenses are unavailable.'}
  };
  const buttons=el('div','buttons');
  buttons.append(button('Close',()=>dialog.close(),null,'primary'));
  dialog.append(heading,licenses,buttons);
  dialog.onclose=()=>dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
}
async function render(loopAction) {
  const ticket=++version, current=tab, id=projectTab()?shownFolder():app.workspace;
  panel.classList.toggle('previewing',current==='files' && !!preview && !missing);
  treePane.hidden=true;
  body.hidden=false;
  body.classList.remove('brief-preview');
  revoke();
  body.replaceChildren();
  body.scrollTop=0;
  syncEnvironment();
  if (!current) return;
  if (current==='outline') {showOutline(); return}
  if (current==='agents') {insights.openAgents(); return}
  if (current==='analytics') {insights.analytics(); return}
  if (current==='files' && missing) {
    body.append(error('This file or folder cannot be shown here. It may have moved, be hidden, or sit outside your home folder.'),note(missing),
      button('Open the chat folder',()=>{missing='';render()},'files','x-link x-action'));
    return;
  }
  if (app.machine!=='mac' && !viewing && projectTab()) {
    const name=app.machine==='server'?app.serverName:'PC';
    body.append(note('This panel only shows folders on the Mac. Your next message will run on '+name+'.'));
    return;
  }
  if (projectTab()) updateFileActions();
  if (current==='files') {
    showTree(id);
    body.hidden=!preview;
    if (!preview) return;
    if (!window.kestirWindows && /\.pdf$/i.test(preview)) return showPdf(id,preview,ticket);
  }
  if (current==='phone') {phoneSettings(body,true);return}
  if (current==='more' || current==='settings') {settings();return}
  const loading=note('Loading…');
  body.append(loading);
  try {
    let result;
    if (projectTab()) {
      const action=current==='files' ? 'preview' : 'git';
      result=await app.api('workspace',{workspace_id:id,action,path:action==='git'?directory:preview});
    } else if (current==='loops') result=await loadLoops(loopAction);
    else [result]=await Promise.all([app.api('activity'),current==='machine' ? loadWorkspaces() : null]);
    if (ticket!==version) return;
    loading.remove();
    if (current==='files') showPreview(result,ticket);
    else if (current==='git') showGit(result);
    else if (current==='review') showReview(result,id);
    else if (current==='terminal') showTerminal(result,ticket);
    else if (current==='machine') showMachine(result);
    else if (current==='activity') showActivity(result,ticket);
    else if (current==='loops') showLoops(result);
  } catch (issue) {
    if (ticket!==version) return;
    if (current==='files' && preview && ['File is too large to preview.','This file type cannot be previewed.'].includes(issue.message)) {
      loading.remove();
      return folderInstead(ticket,get('open-document')?'Preview unavailable. Use the arrow above to open this file in its default app.':'Preview unavailable. Showing the containing folder.');
    }
    loading.remove();
    if (['git','review'].includes(current) && ['This folder is not a Git repository.','Choose a project folder first.'].includes(issue.message)) {
      body.append(section('Open a Git project'),note('No repository found for '+(directory || viewing?.name || folderName(id))+'.'));
      projectChoices(body);
    } else body.append(error(issue.message || 'This view is unavailable.'));
  }
}

// Keep independent widths for Subagents and the tool rail. Zero restores the responsive default.
const separator=el('div'), main=get('main');
separator.id='panel-resize';
separator.tabIndex=0;
separator.title='Drag to resize panel. Double-click to reset.';
separator.setAttribute('role','separator');
separator.setAttribute('aria-label','Resize panel');
separator.setAttribute('aria-controls',panel.id);
separator.setAttribute('aria-orientation','vertical');
panel.prepend(separator);
const widths={}, panelKey=()=>tab==='agents' ? 'agentsWidth' :
  panel.classList.contains('previewing') ? 'previewWidth' : 'toolWidth';
let drag=null;
function setPanelWidth(key,value,save=false) {
  if (value) panel.style.setProperty('--'+key,value+'px');
  else panel.style.removeProperty('--'+key);
  if (save) {
    widths[key]=value;
    app.savePreference({[key]:value});
  }
}
app.preferences.then(p=>{
  for (const key of ['agentsWidth','toolWidth','previewWidth']) {
    if (key in widths) continue;
    widths[key]=p[key] || 0;
    if (drag?.key!==key) setPanelWidth(key,widths[key]);
  }
});
function limits() {
  const size=panel.getBoundingClientRect().width;
  const min=parseInt(getComputedStyle(panel).minWidth,10);
  const room=main.getBoundingClientRect().width-parseInt(getComputedStyle(main).minWidth,10);
  const max=Math.min(16384,Math.round(size+room));
  return {size:Math.round(size),min,max};
}
function endDrag(save=false) {
  if (!drag) return;
  const {id,key,width,start}=drag;
  drag=null;
  document.body.classList.remove('panel-resizing');
  if (separator.hasPointerCapture(id)) separator.releasePointerCapture(id);
  if (save && width!==start) setPanelWidth(key,width,true);
  else setPanelWidth(key,widths[key]);
}
const watchSplit=new ResizeObserver(()=>{
  if (drag && drag.key!==panelKey()) endDrag();
  if (!separator.offsetWidth) endDrag();
  else {
    const {size,min,max}=limits();
    separator.setAttribute('aria-valuemin',min);
    separator.setAttribute('aria-valuemax',max);
    separator.setAttribute('aria-valuenow',size);
    separator.setAttribute('aria-valuetext',size+' pixels');
  }
  if (getComputedStyle(main).visibility==='visible') app.resizeInput();
});
watchSplit.observe(panel);
watchSplit.observe(main);
separator.onpointerdown=event=>{
  if (drag || event.button!==0 || !event.isPrimary) return;
  event.preventDefault();
  separator.setPointerCapture(event.pointerId);
  const {size,min,max}=limits();
  drag={id:event.pointerId,key:panelKey(),x:event.clientX,start:size,width:size,min,max};
  document.body.classList.add('panel-resizing');
};
separator.onpointermove=event=>{
  if (drag?.id!==event.pointerId) return;
  drag.width=Math.max(drag.min,Math.min(drag.max,Math.round(drag.start+drag.x-event.clientX)));
  setPanelWidth(drag.key,drag.width);
};
separator.onpointerup=event=>{
  if (drag?.id===event.pointerId) endDrag(true);
};
separator.onpointercancel=separator.onlostpointercapture=event=>{
  if (drag?.id===event.pointerId) endDrag();
};
window.addEventListener('blur',()=>endDrag());
separator.ondblclick=()=>setPanelWidth(panelKey(),0,true);
separator.onkeydown=event=>{
  const {size,min,max}=limits(), step=event.shiftKey ? 48 : 12;
  const options={ArrowLeft:Math.min(size+step,max),ArrowRight:Math.max(size-step,min),Home:min,End:max,Enter:0};
  if (!Object.hasOwn(options,event.key) || drag) return;
  event.preventDefault();
  setPanelWidth(panelKey(),options[event.key],true);
};
// Reuse the desktop actions and their existing permission and navigation checks.
{
  const heading=get('title-form').parentElement;
  const trigger=el('button');
  trigger.type='button';
  trigger.id='session-options';
  trigger.title='Conversation options';
  const arrow=svg('right');
  arrow.style.transform='rotate(90deg)';
  trigger.append(get('title'),arrow);
  heading.prepend(trigger);
  const actions=el('div');
  actions.id='session-actions';
  actions.hidden=true;
  actions.setAttribute('role','group');
  actions.setAttribute('aria-label','Conversation options');
  trigger.setAttribute('aria-controls',actions.id);
  trigger.setAttribute('aria-expanded','false');
  heading.append(actions);
  const dock=get('dock'), strip=dock.querySelector('.meta');
  get('composer').before(strip);
  const machine=get('header-machine');
  const project=button('Choose project',null,'files','session-action');
  project.id='session-project';
  const dismiss=(focus=false)=>{
    if (actions.hidden) return;
    actions.hidden=true;
    trigger.setAttribute('aria-expanded','false');
    if (focus) trigger.focus({preventScroll:true});
  };
  function reveal(id) {
    dock.dataset.expanded='';
    dismiss();
    const select=get(id);
    select.focus({preventScroll:true});
    select.click();
  }
  machine.onclick=()=>reveal('machine');
  project.onclick=()=>reveal('workspace');
  const path=get('title-path');
  if (path) actions.append(path);
  actions.append(machine,project);
  for (const id of ['rename-title','edit-chat','branch','quick-new','header-phone']) {
    const item=get(id);
    item.classList.add('session-action');
    item.append(el('span','truncate',id==='rename-title'?'Rename conversation':item.getAttribute('aria-label')));
    actions.append(item);
  }
  actions.append(get('chat-phone'),get('header-agents'),document.querySelector('.relations'));
  function place() {
    const r=trigger.getBoundingClientRect();
    actions.style.left=Math.max(10,Math.min(innerWidth-actions.offsetWidth-10,r.left))+'px';
    actions.style.top=(r.bottom+4)+'px';
    actions.style.maxHeight=Math.max(0,innerHeight-r.bottom-14)+'px';
  }
  trigger.onclick=event=>{
    if (!actions.hidden) return dismiss(true);
    window.kestirDismissPermission?.();
    project.disabled=picker.disabled;
    project.hidden=!!dock.hasAttribute('data-api');
    project.querySelector('span').textContent=app.workspace==='default'?'Choose project':picker.selectedOptions[0]?.label || 'Choose project';
    actions.hidden=false;
    trigger.setAttribute('aria-expanded','true');
    place();
    if (!event.detail) [...actions.querySelectorAll('button:enabled')].find(shown)?.focus({preventScroll:true});
  };
  actions.addEventListener('click',event=>{
    const item=event.target.closest('button');
    if (item && item.id!=='chat-phone') dismiss(actions.contains(document.activeElement));
  });
  get('edit-dialog').addEventListener('close',()=>trigger.focus({preventScroll:true}));
  const outside=event=>{if (!trigger.contains(event.target) && !actions.contains(event.target)) dismiss()};
  document.addEventListener('pointerdown',outside);
  document.addEventListener('focusin',outside);
  window.kestirDismissSession=()=>{if (actions.hidden) return false; dismiss(true); return true};
  document.addEventListener('kestir:navigate',()=>{dismiss();delete dock.dataset.expanded});
  window.addEventListener('resize',()=>{if (!actions.hidden) place()});
}
})();
