(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const panel = byId('queued'), count = byId('queue-count');
  const preview = byId('queue-preview'), next = byId('cancel-next');
  const style = document.createElement('style');
  style.textContent = `
    /* Keep history nodes in place for paging. Show waiting prompts here only. */
    main:has(#queued.queue-panel):has(#composer:not([hidden])) #thread .turn[data-status=queued] {display:none}
    .queue-announcement {position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%)}
    #queued.queue-panel {display:block; padding:0; margin:0 0 7px; border:1px solid var(--line); border-radius:14px; overflow:hidden; background:var(--soft); --row:30px}
    #queue-toggle {width:100%; min-height:32px; justify-content:start; padding:0 12px; gap:8px; border-radius:0}
    #queue-toggle svg {width:15px; height:15px}
    #queue-toggle .queue-mark {width:19px; height:19px; flex:none}
    #queue-count {font-weight:550; color:var(--ink); white-space:nowrap; font-variant-numeric:tabular-nums}
    #queue-toggle[aria-expanded=true] .queue-arrow {transform:rotate(180deg)}
    #queue-toggle .queue-arrow {margin-left:auto}
    #queue-toggle .truncate {text-align:left}
    #queue-list {list-style:none; margin:0; padding:2px 4px; background:var(--bg); border-top:1px solid var(--line);
      max-height:min(25dvh,calc(6 * var(--row) + 5px)); overflow:auto; overscroll-behavior:contain; scrollbar-width:thin}
    #queue-list li {display:flex; align-items:start; gap:2px}
    #queue-list .queue-read {flex:1; min-height:var(--row); align-items:baseline; gap:5px; padding:calc((var(--row) - 18px) / 2) 5px;
      text-align:left; color:var(--ink); font-size:13px; line-height:18px}
    #queue-list .queue-number {flex:none; width:20px; font-size:12px; color:var(--dim); text-align:center; font-variant-numeric:tabular-nums}
    #queue-list .queue-read[aria-expanded=true] .truncate {white-space:pre-wrap; overflow-wrap:anywhere}
    #queue-list .cancel-turn {width:calc(var(--row) + 6px); height:var(--row); padding:0}
    #queue-list .cancel-turn:enabled:hover {color:var(--error)}
    #queue-list .cancel-turn:disabled {opacity:.5}
    #queue-list svg {width:15px; height:15px}
    #queue-list .queue-image {font-size:11px; color:var(--dim)}
    #queue-list .queue-model {color:var(--dim); font-size:11px; flex:none; max-width:42%; line-height:var(--row); white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
    @container (max-width:580px) {#queue-list .queue-model {max-width:27%}}
    #queue-list .queue-duration {font-size:11px; color:var(--dim); flex:none; line-height:var(--row); margin-left:auto; padding:0 3px}
    @media (pointer:coarse), (max-width:760px) {
      #queued.queue-panel {--row:36px}
      #queue-toggle {min-height:36px}
      #queue-list {max-height:min(22dvh,149px)}
    }
    @media(max-height:490px) {#queue-list {max-height:clamp(38px, 100dvh - 340px, 76px)}}
  `;
  document.head.append(style);

  function make(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    if (tag === 'button') el.type = 'button';
    return el;
  }
  function icon(d, cls) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    if (cls) svg.classList.add(cls);
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', d);
    svg.append(path);
    return svg;
  }
  const toggle = make('button'), latest = make('span', 'truncate'), list = make('ol');
  const announcement = make('span', 'queue-announcement');
  announcement.setAttribute('role', 'status');
  panel.after(announcement);
  toggle.id = 'queue-toggle';
  list.id = 'queue-list';
  list.setAttribute('aria-label', 'Queued messages');
  toggle.setAttribute('aria-controls', list.id);
  const mark = make('img', 'queue-mark');
  mark.alt = '';
  mark.src = '/brand.png';
  toggle.append(mark, count, latest, icon('m6 9 6 6 6-6', 'queue-arrow'));
  panel.classList.add('queue-panel');
  panel.replaceChildren(toggle, list);
  function showList(open) {
    list.hidden = !open;
    latest.hidden = open;
    toggle.setAttribute('aria-expanded', String(open));
  }
  // A taller dock should only move a reader who was already following the reply.
  const messages = byId('messages');
  function following() {
    return messages.scrollHeight - messages.clientHeight - messages.scrollTop < 72;
  }
  function resizePanel(change) {
    const follow = following();
    change();
    if (follow) messages.scrollTop = messages.scrollHeight;
  }
  toggle.onclick = () => resizePanel(() => showList(list.hidden));

  // The host updates these two nodes on every keystroke, even when the queue
  // is empty. Keep them mounted and preserve the host's Cancel next handler.
  function row(first) {
    const item = make('li'), read = make('button', 'queue-read');
    const number = make('span', 'queue-number'), text = first ? preview : make('span', 'truncate');
    const image = make('span', 'queue-image', 'PNG');
    const cancel = first ? next : make('button', 'cancel-turn');
    cancel.replaceChildren(icon('M6 6l12 12M6 18 18 6'));
    read.append(number, image, text);
    read.setAttribute('aria-expanded', 'false');
    read.onclick = () => resizePanel(() => read.setAttribute('aria-expanded', String(read.getAttribute('aria-expanded') !== 'true')));
    const elapsed=make('time','queue-duration'), model=make('span','queue-model');
    item.append(read, model, elapsed, cancel);
    list.append(item);
    return {item, read, number, image, text, cancel, elapsed, model};
  }
  const rows = [row(true)];
  let chat, ids = [];
  window.kestirQueue = (queued, stop, chatId, countdown, turnLabel) => {
    const changed = chat !== chatId || ids.length !== queued.length || queued.some((m,i) => ids[i] !== m.request_id);
    if (changed) {
      const follow = queued.length && following();
      const fresh = chat !== chatId || !ids.length;
      const appended = !fresh && queued.length > ids.length && ids.every((id,i) => queued[i].request_id === id);
      const expanded = fresh ? [] : ids.filter((id,i) => rows[i].read.getAttribute('aria-expanded') === 'true');
      if (fresh) showList(true);
      chat = chatId;
      ids = queued.map(m => m.request_id);
      while (rows.length > Math.max(1, ids.length)) rows.pop().item.remove();
      const countLabel=m=>m.image_count>1 ? m.image_count+' PNGs' : 'PNG';
      latest.textContent = queued.length ? queued.at(-1).text || countLabel(queued.at(-1)) : '';
      announcement.textContent = queued.length ? count.textContent : '';
      queued.forEach((m, i) => {
        const r = rows[i] ||= row(false);
        r.number.textContent = String(i + 1);
        r.model.textContent = m.model ? turnLabel(m) : m.provider==='claude' ? 'Claude' : 'Codex';
        r.model.title = r.model.textContent;
        r.elapsed.hidden=!m.created_at;
        if (m.created_at) countdown(r.elapsed,m.created_at,'Queued');
        r.image.textContent=countLabel(m);
        r.image.hidden = !m.has_image || !m.text;
        r.read.setAttribute('aria-expanded', String(expanded.includes(m.request_id)));
        if (i) {
          r.text.textContent = m.text || countLabel(m);
          r.cancel.onclick = () => stop(m.request_id);
        }
        r.cancel.title = i ? 'Cancel queued message ' + (i + 1) : 'Cancel next queued message';
        r.cancel.setAttribute('aria-label', r.cancel.title);
      });
      if (fresh) list.scrollTop = 0;
      else if (appended && !expanded.length && !list.contains(document.activeElement)) list.scrollTop = list.scrollHeight;
      if (follow) messages.scrollTop = messages.scrollHeight;
    }
    for (const r of rows) r.cancel.disabled = next.disabled;
  };
})();
