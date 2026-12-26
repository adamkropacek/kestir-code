/* Local Markdown renderer for assistant replies: window.kestirMarkdown(el, text).
   Reply text is untrusted. It only reaches the page through textContent, never as
   HTML or class names. Only checked web addresses and file paths become links, with
   the real target in the tooltip. Only viewer.js can load local reply images.
   Every scan moves forward and nesting is capped, so cost grows linearly. */
(() => {
  'use strict';

  const MAX_CHARS = 200000;  // Longer replies are shown as plain text.
  const MAX_DEPTH = 8;       // Deeper lists and quotes are shown as plain text.
  const MAX_COLUMNS = 50;
  const ESCAPABLE = '*_`#|'; // Other backslashes stay, so Windows paths survive.

  const CSS = `
.reply > :first-child {margin-top:0}
.reply > :last-child {margin-bottom:0}
.reply p,.reply ul,.reply ol,.reply blockquote,.reply .md-code,.reply .md-table {margin:0 0 1em}
.reply > :is(p,ul,ol,blockquote,h2,h3,h4,h5,h6) {max-width:min(48em,100%); line-height:1.6; text-wrap:pretty}
.reply p,.reply li,.reply th,.reply td,.reply h2,.reply h3,.reply h4,.reply h5,.reply h6 {unicode-bidi:plaintext}
.reply h2,.reply h3,.reply h4,.reply h5,.reply h6 {margin:1.3em 0 .5em; color:var(--ink); font-size:1em; font-weight:600; line-height:1.35}
.reply h2 {font-size:1.4em}
.reply h3 {font-size:1.26em}
.reply h4 {font-size:1.15em}
.reply > :is(h2,h3,h4) {margin:24px 0 8px; line-height:1.4; letter-spacing:-.012em}
.reply > :is(h2,h3,h4):first-child {margin-top:0}
.reply hr {border:none; border-top:1px solid var(--line); margin:1.35em 0}
.reply strong {font-weight:650}
.reply a {color:var(--accent); text-decoration:underline; text-decoration-color:color-mix(in srgb,currentColor 38%,transparent); text-underline-offset:3px; text-decoration-thickness:1px; overflow-wrap:anywhere; cursor:pointer; border-radius:3px}
.reply a:hover {text-decoration-color:currentColor}
.reply a.md-web::after {content:'↗'; font-size:.8em; margin-left:.15em; display:inline-block; text-decoration:none}
.reply a.md-file {color:var(--ink); text-decoration:none; font-size:.94em; background:var(--hover); border-radius:6px; padding:.13em .38em; box-decoration-break:clone; -webkit-box-decoration-break:clone}
.reply a.md-file:hover {background:var(--selection); text-decoration:underline}
.reply a.md-file::before {content:''; display:inline-block; width:.67em; height:.85em; margin-right:.36em; border:1.2px solid currentColor; border-radius:2px; vertical-align:-.08em; opacity:.7; background:linear-gradient(currentColor,currentColor) center 45%/55% 1px no-repeat,linear-gradient(currentColor,currentColor) center 70%/55% 1px no-repeat}
.reply .md-actions {display:inline-flex; vertical-align:middle; gap:1px; margin-left:2px}
.reply .md-actions button {display:inline-flex; align-items:center; justify-content:center; width:1.65em; height:1.55em; padding:0; border:0; border-radius:5px; background:transparent; color:var(--dim); cursor:pointer; font:inherit}
.reply a.md-video::before {width:.7em; height:.8em; vertical-align:-.03em; border:none; border-radius:0; background:currentColor; clip-path:polygon(5% 0,100% 50%,5% 100%)}
.reply a.md-file[data-reveal]::before {display:none}
.reply .md-actions svg,.reply a.md-file[data-reveal] svg {width:1em; height:1em}
.reply a.md-file[data-reveal] svg {vertical-align:-.13em; margin-right:.35em}
.reply .md-actions button:is(:hover,:focus-visible) {color:var(--ink); background:var(--selection)}
.reply a.md-file:has(code) {padding:0; background:none}
.reply a.md-file:has(code)::before {display:none}
.reply .md-picture {display:block; max-width:100%; margin:.65em 0; line-height:1.4}
.reply p:has(> .md-picture) {max-width:100%}
.reply .md-picture:first-child {margin-top:0}
.reply .md-picture:last-child {margin-bottom:0}
.reply .md-picture > a,.reply .md-picture > span {color:var(--dim); font-size:.86em}
.reply .md-picture .md-zoom {display:block; position:relative; width:fit-content; max-width:100%}
.reply .md-zoom svg {position:absolute; top:8px; right:8px; width:30px; height:30px; padding:6px; border-radius:8px; background:#151515d9; color:white; box-shadow:0 0 0 1px #ffffff30; pointer-events:none}
@media (hover:hover) and (min-width:700px) {
  .reply .md-zoom:not(:hover,:focus-within) svg {visibility:hidden}
}
.reply .md-picture > a:hover {color:var(--ink)}
.reply .md-zoom img {display:block; max-width:100%; max-height:480px; width:auto; height:auto; border-radius:10px; outline:1px solid var(--line); outline-offset:-1px; margin-bottom:6px}
.reply .md-zoom img:focus-visible {outline:2px solid var(--focus)}
.reply .md-picture .md-unavailable {margin-left:8px; font-size:12px}
.reply .md-jump {color:var(--accent); display:inline; font:inherit; text-align:left; text-decoration:underline; text-underline-offset:3px; overflow-wrap:anywhere}
.reply ul,.reply ol {padding-inline-start:21px}
.reply li {margin:.45em 0}
.reply a code {color:inherit}
.reply li::marker {color:var(--dim)}
.reply li > * {margin-block:0 .4em}
.reply li > :last-child,.reply blockquote > :last-child {margin-bottom:0}
.reply blockquote {border-inline-start:3px solid var(--line); padding-inline-start:14px; color:var(--dim)}
.reply code {font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:.88em}
.reply :not(pre) > code {display:inline-block; max-width:100%; overflow-wrap:anywhere; vertical-align:baseline; background:var(--side); border:1px solid var(--line); border-radius:5px; padding:.08em .35em}
.reply .md-code {background:var(--side); color:var(--ink); border:1px solid var(--line); border-radius:10px; overflow:hidden}
.reply .md-head {display:flex; align-items:center; justify-content:space-between; gap:12px; padding:4px 6px 4px 13px; border-bottom:1px solid var(--line); color:var(--dim); font-size:12px}
.reply .md-lang {overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0}
.reply .md-copy {color:var(--dim); font-size:12px; padding:3px 8px; border-radius:6px}
.reply .md-copy:hover {color:var(--ink)}
.reply .md-keyword {color:#824492}
.reply .md-value {color:#186c4b}
.reply .md-comment {color:var(--dim)}
.reply .md-number {color:#1d6094}
:root[data-theme=dark] .reply .md-keyword {color:#c7aff1}
:root[data-theme=dark] .reply .md-value {color:#a0d4ac}
:root[data-theme=dark] .reply .md-number {color:#98c9f1}
.reply .md-more {width:100%; border-top:1px solid var(--line); color:var(--dim); border-radius:0; font-size:12px; padding:7px}
.reply .md-code:has(.md-more[aria-expanded=false]) pre {max-height:24em; overflow-y:hidden}
.reply pre {margin:0; padding:11px 13px; overflow-x:auto; white-space:pre; overflow-wrap:normal; line-height:1.5; tab-size:4; scrollbar-width:thin}
.reply .md-table {overflow-x:auto; scrollbar-width:thin}
.reply table {border-collapse:collapse; overflow-wrap:break-word; line-height:1.45; width:100%; font-size:.94em; font-variant-numeric:tabular-nums}
.reply th,.reply td {padding:.65em .8em; border-bottom:1px solid var(--line); text-align:start; vertical-align:top}
.reply th {font-weight:600; background:var(--side)}
.reply th:first-child {border-top-left-radius:7px}
.reply th:last-child {border-top-right-radius:7px}
.reply td:first-child {font-weight:500}
`;

  function add(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    parent.append(el);
    return el;
  }
  const isBlank = line => line.trim() === '';
  const isSpace = char => char === undefined || char.trim() === '';
  function runLength(text, at) {
    let end = at + 1;
    while (text[end] === text[at]) end++;
    return end - at;
  }
  // pos is the first character after the indentation, col its visual column.
  function indentOf(line) {
    let pos = 0, col = 0;
    for (; line[pos] === ' ' || line[pos] === '\t'; pos++) col += line[pos] === '\t' ? 4 - col % 4 : 1;
    return {pos, col};
  }
  function dedent(line, columns) {
    let pos = 0, col = 0;
    for (; col < columns && (line[pos] === ' ' || line[pos] === '\t'); pos++) col += line[pos] === '\t' ? 4 - col % 4 : 1;
    return ' '.repeat(Math.max(0, col - columns)) + line.slice(pos);
  }

  // Links. The label is model text, so a label that names another site shows the real one.
  const MAX_LABEL = 400, MAX_URL = 2048;
  const URL_AT = /https?:\/\/[^\s<>"'`|*\\]+/iy;
  const winDocs = window.kestirWindowsDocs === true;
  const FILE = winDocs ? /^[a-z]:[\\/][^\\/:*?"<>|\x00-\x1f][^:*?"<>|\x00-\x1f]*$/i : /^(?:~|\/(?:Users|Volumes|private|tmp))\/[^\0\n]+$/;
  const FILE_AT = winDocs ? /[a-z]:[\\/][^\s<>"'|*?]+/iy : /(?:~|\/(?:Users|Volumes|private|tmp))\/[^\s<>"'`|*\\]+/y;
  // A relative target counts only in [label](target), and only if it looks like a path.
  const RELATIVE = /^(?:\.{1,2}\/)*[\p{L}\p{N}_.@() -]+(?:\/[\p{L}\p{N}_.@() -]+)*\/?$/u;
  function webAddress(text) {
    try {
      const url = new URL(text);
      return /^https?:$/.test(url.protocol) && url.hostname && !url.username && !url.password ? url : null;
    } catch {return null}
  }
  function linkTo(label, target) {
    if (/^#[^\s#]+$/.test(target)) return {jump:target.slice(1),label};
    const url = /^https?:\/\//i.test(target) ? webAddress(target) : null;
    if (!url) {
      let path = target.replace(/^file:\/\/(?=\/)/i, '');
      try {path = decodeURIComponent(path)} catch {}
      if (winDocs) path = path.replace(/^\/(?=[a-z]:[\\/])/i,'').replaceAll('\\','/');
      const file = path.replace(/(\.html?)#[^\x00-\x1f]*$/i, '$1');
      return FILE.test(path) || (RELATIVE.test(file) && /\/|\.[a-z0-9]{1,5}$/i.test(file)) ? {link:path, label, note:''} : null;
    }
    const named = /(?:[a-z0-9-]+\.)+[a-z]{2,}/i.exec(label)?.[0].toLowerCase().replace(/^www\./, '');
    const host = url.hostname.replace(/^www\./, '');
    return {link:url.href, web:true, label, note:named && named !== host ? ' (' + host + ')' : ''};
  }
  // [label](target), with balanced brackets inside the target. Bounded look-ahead keeps it linear.
  function bracketLink(text, at, image = false) {
    const mid = text.slice(at, at + MAX_LABEL).indexOf('](');
    if (mid < 1 || (!image && (mid < 2 || /[!\w]/.test(text[at - 1] || '')))) return null;
    const label = text.slice(at + 1, at + mid), from = at + mid + 2;
    if (/[\[\]\n]/.test(label) || (!image && isBlank(label))) return null;
    for (let end = from, open = 0; end < text.length && end - from <= MAX_URL && text[end] !== '\n'; end++) {
      if (text[end] === '(') open++;
      else if (text[end] === ')' && open-- === 0) {
        const target = text.slice(from, end).trim().replace(/\s+"[^"]*"$/, '').replace(/^<(.*)>$/, '$1');
        const link = linkTo(label.replaceAll('**', '').replace(/^`([^`]+)`$/, '$1') || target.split('/').pop() || 'Image', target);
        if (image && link && !link.web && !link.jump) link.source = text.slice(at - 1, end + 1);
        return link && {link, end:end + 1};
      }
    }
    return null;
  }
  function bareLink(text, at, file) {
    if (at && (file ? !/[\s(\[„“"]/.test(text[at - 1]) : /[\w/]/.test(text[at - 1]))) return null;
    const pattern = file ? FILE_AT : URL_AT;
    pattern.lastIndex = at;
    let found = pattern.exec(text)?.[0].slice(0, MAX_URL) || '';
    for (;;) {
      const last = found.at(-1);
      if (/[.,;:!?…”“»\]}]/.test(last || '') || (last === ')' && found.split('(').length < found.split(')').length))
        found = found.slice(0, -1);
      else break;
    }
    if (file) return FILE.test(found) ? {link:{link:found, label:found, note:''}, end:at + found.length} : null;
    const url = webAddress(found);
    return url && {link:{link:url.href, web:true, label:found, note:''}, end:at + found.length};
  }

  // Inline: `code`, **bold** and links.
  function closingTicks(text, from, size) {
    let at = text.indexOf('`', from);
    while (at >= 0) {
      const run = runLength(text, at);
      if (run === size) return at;
      at = text.indexOf('`', at + run);
    }
    return -1;
  }
  function codeText(text) {
    text = text.replaceAll('\n', ' ');
    return text.length > 2 && text[0] === ' ' && text.at(-1) === ' ' && !isBlank(text) ? text.slice(1, -1) : text;
  }
  function parseInline(text) {
    let runs = [], outer = null, from = 0, i = 0;
    const unmatched = new Set(); // Backtick run sizes with no closing run ahead.
    const say = part => {
      if (!part) return;
      if (typeof runs.at(-1) === 'string') runs[runs.length - 1] += part;
      else runs.push(part);
    };
    while (i < text.length) {
      const char = text[i];
      if (char === '\\' && i + 1 < text.length && ESCAPABLE.includes(text[i + 1])) {
        say(text.slice(from, i));
        from = i + 1;
        i += 2;
      } else if (char === '`') {
        const size = runLength(text, i);
        const end = size > 3 || unmatched.has(size) ? -1 : closingTicks(text, i + size, size);
        if (end < 0) {
          unmatched.add(size);
          i += size;
          continue;
        }
        say(text.slice(from, i));
        runs.push({code:codeText(text.slice(i + size, end))});
        i = from = end + size;
      } else if (char === '*') {
        const size = runLength(text, i), end = i + size;
        if (size === 2 || size === 3) {
          if (outer && !isSpace(text[i - 1])) {
            say(text.slice(from, end - 2));
            outer.push({bold:runs});
            runs = outer;
            outer = null;
            from = end;
          } else if (!outer && !isSpace(text[end])) {
            say(text.slice(from, i));
            outer = runs;
            runs = [];
            from = i + 2;
          }
        }
        i = end;
      } else if (winDocs && text[i+1] === ':' && /[a-z]/i.test(char) && /[\\/]/.test(text[i+2])) {
        const found = bareLink(text,i,true);
        if (found) {
          say(text.slice(from,i));
          runs.push(found.link);
          i = from = found.end;
        } else i++;
      } else if ('[hH/~'.includes(char) || (char === '!' && text[i + 1] === '[')) {
        const found = char === '!' ? bracketLink(text, i + 1, true) :
          char === '[' ? bracketLink(text, i) : bareLink(text, i, char === '/' || char === '~');
        if (found) {
          say(text.slice(from, i));
          runs.push(found.link);
          i = from = found.end;
        } else i++;
      } else i++;
    }
    say(text.slice(from));
    if (outer) { // The bold never closed: keep its asterisks as text.
      const inner = runs;
      runs = outer;
      say('**');
      for (const run of inner) typeof run === 'string' ? say(run) : runs.push(run);
    }
    return runs;
  }
  const shortPath = path => path.length > 45 ? path.replace(/\/$/, '').split('/').pop() : path;
  function jumpToHeading(button, target) {
    try {target = decodeURIComponent(target)} catch {}
    const slug = s => s.trim().toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s_-]/gu, '').replace(/\s+/g, '-');
    const heading = [...button.closest('.reply').querySelectorAll('h2,h3,h4,h5,h6')]
      .find(el => slug(el.textContent) === slug(target));
    heading?.scrollIntoView({block:'start'});
  }
  function fileIcon(button, shape) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', shape);
    path.setAttribute('stroke-linejoin', 'round');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '1.7');
    svg.append(path);
    button.prepend(svg);
  }
  const documentType = winDocs ? /\.(?:txt|md|log|csv|tsv|json|docx|xlsx|pptx|pdf|png|jpe?g|gif|webp|wav|mp3|mp4|mov|m4v)$/i : /\.(?:csv|docx?|gif|heic|html?|ics|jpe?g|json|key|log|m4a|m4v|md|mov|mp3|mp4|numbers|odp|ods|odt|pages|pdf|png|pptx?|rtf|sql|tsv|txt|wav|webp|xlsx?|xml|ya?ml)$/i;
  window.kestirDocumentType = path => documentType.test(path);
  function finderLink(link) {
    const host = window.webkit?.messageHandlers;
    if (!winDocs && !host?.revealLink) return;
    if (winDocs) link.classList.add('md-file');
    const target = link.dataset.open, label = link.textContent;
    const folder = 'M2.5 7V5.5a1 1 0 0 1 1-1H9l2.5 3h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-17a1 1 0 0 1-1-1V7Z M3 10h18';
    if (/\b(?:in Finder|ve? Finderu)$/i.test(label.trim())) {
      link.dataset.reveal = target;
      fileIcon(link, folder);
      return;
    }
    const actions = add(link.parentNode, 'span', null, 'md-actions');
    function control(name, action, shape) {
      const b = add(actions, 'button', null, 'md-' + action);
      b.type = 'button';
      b.title = name;
      b.setAttribute('aria-label', name + ': ' + label);
      if (action === 'finder') b.dataset.reveal = target;
      else {b.dataset.fileAction = action; b.dataset.open = target}
      fileIcon(b, shape);
    }
    // Keep the original one-click browser / video behavior on the title.
    const path = target.replace(/(?::\d+){1,2}$/, '');
    if (!winDocs && host.fileAction && /\.html?(?:#|$)/i.test(path)) {
      link.title = 'Open in browser: ' + target;
      control('Preview in Files', 'preview', 'M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0');
    } else if ((winDocs || host.fileAction) && documentType.test(path)) {
      link.title = 'Preview in Files: ' + target;
      control('Open in default app', 'native', 'M14 4h6v6M20 4l-10 10M10 5H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5');
    }
    if (/\.(?:mp4|mov|m4v)$/i.test(path)) {
      link.classList.add('md-video');
      link.setAttribute('aria-label', 'Play video: ' + label);
    }
    control(winDocs ? 'Show in Explorer' : 'Show in Finder', 'finder', folder);
  }
  function fill(parent, runs) {
    if (runs.length === 1 && typeof runs[0] === 'string') {
      parent.textContent = runs[0];
      return;
    }
    for (const run of runs) {
      if (typeof run === 'string') add(parent, 'span', run);
      else if (run.bold) fill(add(parent, 'strong'), run.bold);
      else if (run.jump) {
        const b = add(parent, 'button', run.label, 'md-jump');
        b.type = 'button';
        b.onclick = () => jumpToHeading(b, run.jump);
      }
      else if (run.source) {
        // Only a finished, local reply is eligible for an automatic preview.
        const holder = add(parent, 'span', null, 'md-picture');
        holder.markdownSource = run.source;
        const caption = add(holder, native() || (winDocs && !run.web) ? 'a' : 'span', run.label);
        caption.title = run.link;
        if (native() || (winDocs && !run.web)) {
          caption.href = '#';
          caption.dataset.open = run.link;
          if (!run.web) finderLink(caption);
        }
      }
      else if (run.link && !run.web && !winDocs && !native()) add(parent, 'span', run.label).title = run.link; // No files on a phone.
      else if (run.link) {
        const label = !run.web && run.link === run.label ? shortPath(run.label) : run.label;
        const a = add(parent, 'a', label, run.web ? 'md-web' : 'md-file');
        a.href = run.web ? run.link : '#';
        a.title = run.link;
        a.dataset.open = run.link;
        if (!run.web) finderLink(a);
        if (run.web && !native()) {
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
        }
        if (run.note) add(parent, 'span', run.note);
      }
      else if ((winDocs || native()) && FILE.test(run.code)) {
        const a = add(parent, 'a', null, 'md-file');
        a.href = '#';
        a.title = a.dataset.open = run.code;
        add(a, 'code', shortPath(run.code));
        finderLink(a);
      }
      else add(parent, 'code', run.code);
    }
  }
  const inline = (parent, text) => fill(parent, parseInline(text));
  const native = () => window.webkit?.messageHandlers?.openLink;
  document.addEventListener('click', event => {
    const a = event.target?.closest?.('a[data-open],button[data-reveal],button[data-file-action]');
    if (!a) return;
    const action = a.dataset.fileAction;
    const handler = action ? window.webkit?.messageHandlers?.fileAction :
      a.dataset.reveal ? window.webkit?.messageHandlers?.revealLink : native();
    if (handler) handler.postMessage({target:a.dataset.reveal || a.dataset.open,
      workspace_id:a.closest('[data-folder]')?.dataset.folder || window.kestir?.workspace || 'default', ...(action ? {action} : {})});
    else if (a.getAttribute('href') !== '#') return;
    event.preventDefault();
  });

  // Block starts: each looks at one line and returns null when it does not match.
  function fenceAt(line) {
    const {pos, col} = indentOf(line), mark = line[pos];
    if (mark !== '`' && mark !== '~') return null;
    const size = runLength(line, pos), info = line.slice(pos + size).trim();
    return size < 3 || (mark === '`' && info.includes('`')) ? null : {mark, size, col, info};
  }
  const closes = (fence, open) => fence && fence.mark === open.mark && fence.size >= open.size && !fence.info;
  function headingAt(line) {
    const {pos} = indentOf(line);
    if (line[pos] !== '#') return null;
    const level = runLength(line, pos);
    if (level > 6 || !isSpace(line[pos + level])) return null;
    const text = line.slice(pos + level).trim();
    let end = text.length;
    while (text[end - 1] === '#') end--;
    return {level, text:isSpace(text[end - 1]) ? text.slice(0, end).trim() : text};
  }
  // "8. prosince" and "8. 12." are Czech dates, not the eighth item of a list.
  const DATE = /^(?:(?:ledna|února|března|dubna|května|června|července|srpna|září|října|listopadu|prosince)(?![\p{L}\p{N}])|(?:1[0-2]|[1-9])\.(?:\s|$|\d{4}))/iu;
  function markerAt(line) {
    const {pos, col} = indentOf(line);
    let end = pos;
    while (end - pos < 9 && line[end] >= '0' && line[end] <= '9') end++;
    const ordered = end > pos;
    if (ordered ? line[end] !== '.' && line[end] !== ')' : !'-*+'.includes(line[end] || ' ')) return null;
    end++;
    if (!isSpace(line[end])) return null;
    const rest = line.slice(end).trimStart();
    if (ordered && line[end - 1] === '.' && end - pos <= 3 && Number(line.slice(pos, end - 1)) <= 31 && DATE.test(rest)) return null;
    const gap = line.length - end - rest.length;
    return {ordered, col, rest, number:ordered ? Number(line.slice(pos, end - 1)) : 0,
      width:col + end - pos + (rest && gap <= 4 ? gap : 1)};
  }
  const isQuote = line => line[indentOf(line).pos] === '>';
  function cellsOf(line) {
    const text = line.trim(), cells = [];
    let cell = '';
    for (let i = text[0] === '|' ? 1 : 0; i < text.length; i++) {
      if (text[i] === '\\' && text[i + 1] === '|') {
        cell += '|';
        i++;
      } else if (text[i] === '|') {
        cells.push(cell.trim());
        cell = '';
      } else cell += text[i];
    }
    if (cell.trim() || !text.endsWith('|')) cells.push(cell.trim());
    return cells;
  }
  function tableAt(lines, i) {
    const rule = lines[i + 1];
    if (rule === undefined || !lines[i].includes('|') || !/^[\s|:-]+$/.test(rule)) return null;
    const rules = cellsOf(rule);
    if (rules.length > MAX_COLUMNS || !rules.every(cell => /^:?-+:?$/.test(cell))) return null;
    const heads = cellsOf(lines[i]);
    if (heads.length !== rules.length) return null;
    return {heads, aligns:rules.map(cell => cell.endsWith(':') ? cell[0] === ':' ? 'center' : 'right' : '')};
  }
  function interrupts(lines, i) {
    const marker = markerAt(lines[i]);
    return (marker && marker.rest && (!marker.ordered || marker.number === 1)) ||
      fenceAt(lines[i]) || headingAt(lines[i]) || isQuote(lines[i]) || tableAt(lines, i);
  }

  // Block renderers: each consumes lines from i and returns the next index.
  function legacyCopy(button, text) {
    const area = add(button.parentNode, 'textarea');
    area.value = text;
    area.readOnly = true;
    area.style.cssText = 'position:fixed; top:0; left:0; opacity:0';
    area.select();
    let copied = false;
    try {copied = document.execCommand('copy')} catch {}
    area.remove();
    button.focus({preventScroll:true});
    return copied;
  }
  // A small, bounded token pass for common snippets. Preserve the exact source for selection and Copy.
  function colorCode(code, text, lang) {
    const shell = /^(sh|bash|console|shell|zsh)$/.test(lang);
    const python = /^(python|py)$/.test(lang);
    if (text.length > 30000 || !(shell || python || /^(js|jsx|javascript|ts|tsx|typescript|json)$/.test(lang))) {
      code.textContent = text;
      return;
    }
    const tokens = /"(?:\\.|[^\n"\\])*"|'(?:\\.|[^\n'\\])*'|\/\/[^\n]*|#[^\n]*|[a-zA-Z_$][\w$]*|--?[\w-]+|\b\d+(?:\.\d+)?\b/g;
    const words = new Set('def class const function from import export let var return for in of if elif else then fi do done while case async await try catch except raise throw with as and or not pass yield new this'.split(' '));
    let offset = 0;
    for (const match of text.matchAll(tokens)) {
      const word = match[0], at = match.index;
      let cls;
      if (/^['"]/.test(word)) cls = 'md-value';
      else if (word.startsWith('#') && (shell || python) || word.startsWith('//') && !shell && !python) cls = 'md-comment';
      else if (/^(?:\d|True$|False$|None$|true$|false$|null$)/.test(word) || shell && word[0]==='-') cls = 'md-number';
      else if (words.has(word) || shell && (!at || text[at-1]==='\n')) cls = 'md-keyword';
      if (!cls) continue;
      if (at>offset) code.append(text.slice(offset,at));
      add(code, 'span', word, cls);
      offset = at + word.length;
    }
    if (offset<text.length) code.append(text.slice(offset));
  }
  function codeBlock(parent, lines, i, fence) {
    const code = [];
    for (i++; i < lines.length; i++) {
      if (closes(fenceAt(lines[i]), fence)) {
        i++;
        break;
      }
      code.push(dedent(lines[i], fence.col));
    }
    const text = code.join('\n');
    const box = add(parent, 'div', null, 'md-code'), head = add(box, 'div', null, 'md-head');
    add(head, 'span', fence.info.split(/\s/, 1)[0].slice(0, 40) || 'code', 'md-lang');
    const button = add(head, 'button', 'Copy', 'md-copy');
    button.type = 'button';
    button.setAttribute('aria-live', 'polite');
    let timer;
    button.onclick = async () => {
      let copied = true;
      try {await navigator.clipboard.writeText(text)} catch {copied = legacyCopy(button, text)}
      button.textContent = copied ? 'Copied' : 'Copy failed';
      clearTimeout(timer);
      timer = setTimeout(() => {button.textContent = 'Copy'}, 1600);
    };
    colorCode(add(add(box, 'pre'), 'code'), text, head.firstChild.textContent.toLowerCase());
    if (code.length>20) {
      const more = add(box, 'button', null, 'md-more');
      more.type = 'button';
      function expand(open) {
        more.setAttribute('aria-expanded', String(open));
        more.textContent = open ? 'Show less' : 'Show all ' + code.length + ' lines';
      }
      more.onclick = () => expand(more.getAttribute('aria-expanded') !== 'true');
      expand(false);
    }
    return i;
  }
  function quote(parent, lines, i, depth) {
    const inner = [];
    for (; i < lines.length && isQuote(lines[i]); i++) {
      const at = indentOf(lines[i]).pos + 1;
      inner.push(lines[i].slice(lines[i][at] === ' ' ? at + 1 : at));
    }
    blocks(add(parent, 'blockquote'), inner, depth + 1);
    return i;
  }
  function list(parent, lines, i, depth, marker) {
    const {ordered, number} = marker, box = add(parent, ordered ? 'ol' : 'ul');
    if (ordered && number !== 1) box.start = number;
    while (marker && marker.ordered === ordered) {
      const item = [marker.rest], floor = marker.col + 2;
      let fence = fenceAt(marker.rest), strip = fence ? marker.width : -1;
      for (i++; i < lines.length; i++) {
        // An open code fence owns every line until it closes, whatever the indent.
        if (!fence) {
          let next = i;
          while (next < lines.length && isBlank(lines[next])) next++;
          const col = next < lines.length ? indentOf(lines[next]).col : -1;
          if (col < floor) {
            i = next;
            break;
          }
          for (; i < next; i++) item.push('');
          if (strip < 0) strip = Math.min(marker.width, col);
        }
        const line = dedent(lines[i], strip), found = fenceAt(line);
        item.push(line);
        if (!fence) fence = found;
        else if (closes(found, fence)) fence = null;
      }
      blocks(add(box, 'li'), item, depth + 1);
      marker = i < lines.length ? markerAt(lines[i]) : null;
    }
    return i;
  }
  function table(parent, lines, i, {heads, aligns}) {
    const box = add(add(parent, 'div', null, 'md-table'), 'table');
    const row = (section, tag, cells) => {
      const tr = add(section, 'tr');
      cells.forEach((text, column) => {
        const cell = add(tr, tag);
        if (aligns[column]) cell.style.textAlign = aligns[column];
        inline(cell, text);
      });
    };
    row(add(box, 'thead'), 'th', heads);
    const body = add(box, 'tbody');
    for (i += 2; i < lines.length && lines[i].includes('|'); i++) {
      const cells = cellsOf(lines[i]);
      // Surplus cells join the last column instead of disappearing.
      if (cells.length > heads.length) cells.push(cells.splice(heads.length - 1).join(' | '));
      row(body, 'td', cells);
    }
    return i;
  }
  function paragraph(parent, lines, i, plain) {
    const text = [];
    do text.push(lines[i++].trimEnd());
    while (i < lines.length && (plain || (!isBlank(lines[i]) && !interrupts(lines, i))));
    inline(add(parent, 'p'), text.join('\n').trimEnd());
    return i;
  }
  function blocks(parent, lines, depth) {
    for (let i = 0; i < lines.length;) {
      const line = lines[i];
      let found;
      if (isBlank(line)) i++;
      else if (depth >= MAX_DEPTH) i = paragraph(parent, lines, i, true);
      else if (found = fenceAt(line)) i = codeBlock(parent, lines, i, found);
      else if (found = headingAt(line)) {
        // The app owns the only h1, so "#" starts at h2.
        inline(add(parent, 'h' + Math.min(found.level + 1, 6)), found.text);
        i++;
      }
      else if (/^\s*(?:-{3,}|_{3,}|\*{3,})\s*$/.test(line)) {add(parent, 'hr'); i++}
      else if (isQuote(line)) i = quote(parent, lines, i, depth);
      else if (found = tableAt(lines, i)) i = table(parent, lines, i, found);
      else if (found = markerAt(line)) i = list(parent, lines, i, depth, found);
      else i = paragraph(parent, lines, i, false);
    }
  }

  const style = document.createElement('style');
  style.textContent = CSS;
  document.head.append(style);

  window.kestirMarkdown = (el, text) => {
    text = String(text ?? '');
    if (text.length > MAX_CHARS) {
      el.textContent = text;
      return;
    }
    const fragment = document.createDocumentFragment();
    blocks(fragment, text.replace(/\r\n?/g, '\n').split('\n'), 0);
    el.replaceChildren(fragment);
  };
})();
