/* Local image previews. No model-supplied path or URL is ever assigned to an image src. */
(() => {
  'use strict';
  const phone=location.protocol==='https:';
  const make = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const style = make('style');
  style.textContent = `
img[data-preview] {cursor:zoom-in}
#image-viewer {width:100%; height:100%; max-width:none; max-height:none; margin:0; border:0; padding:0; border-radius:0; color:#f5f5f5; background:#0b0b0c}
#image-viewer::backdrop {background:#0b0b0c}
.viewer-shell {display:flex; flex-direction:column; width:100%; height:100%; background:#0b0b0c}
.viewer-bar {display:flex; align-items:center; gap:4px; padding:8px 12px; min-height:52px; border-bottom:1px solid #2a2a2b; background:#141415}
.viewer-name {margin:0 auto 0 5px; font-size:14px; font-weight:500; padding-right:8px}
.viewer-bar button {min-width:34px; min-height:34px; padding:0 6px; color:#ddd; font-size:13px; font-variant-numeric:tabular-nums}
.viewer-bar button:enabled:hover,.viewer-bar button[aria-pressed=true] {background:#303032; color:white}
.viewer-bar button:disabled {opacity:.36}
.viewer-bar .viewer-scale {width:54px}
.viewer-bar svg {width:18px; height:18px}
.viewer-position {font-size:12px; font-variant-numeric:tabular-nums; color:#c8c8ca}
.viewer-bar .viewer-full {margin-left:10px}
.viewer-stage {overflow:auto; overscroll-behavior:contain; flex:1; min-height:0; scrollbar-width:thin; display:flex; touch-action:none; user-select:none; -webkit-user-select:none}
.viewer-stage.document {display:block; background:var(--bg); color:var(--ink); user-select:text; -webkit-user-select:text; touch-action:auto}
.viewer-stage.document > iframe {display:block; transform-origin:top left; border:0; background:white}
.viewer-stage.document > :is(pre,div) {max-width:52em; margin:0 auto; padding:2em; white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.55}
.viewer-stage.document > div {white-space:normal}
.viewer-stage img {margin:auto; flex:none; display:block; cursor:zoom-in; -webkit-user-drag:none}
.viewer-stage.can-pan img {cursor:grab}
.viewer-stage.panning img {cursor:grabbing}
@media (max-width:660px) {
  .viewer-bar {flex-wrap:wrap; justify-content:center; padding:7px; gap:2px}
  .viewer-name {width:100%; text-align:center; font-size:13px; line-height:22px}
  .viewer-bar .viewer-full {margin-left:0}
  .viewer-bar button {min-width:31px; padding:0 4px}
}
`;
  document.head.append(style);

  const dialog = make('dialog'), shell = make('div','viewer-shell');
  dialog.id = 'image-viewer';
  dialog.setAttribute('aria-label','Image preview');
  const bar = make('div','viewer-bar'), title = make('div','viewer-name truncate');
  const stage = make('div','viewer-stage'), picture = make('img');
  picture.draggable = false;
  stage.append(picture);
  bar.append(title);
  shell.append(bar,stage);
  dialog.append(shell);
  const icons = {
    minus:'M5 12h14', plus:'M5 12h14M12 5v14', close:'M6 6l12 12M6 18 18 6',
    full:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',
    exit:'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5',
    prev:'M15 5l-7 7 7 7', next:'M9 5l7 7-7 7',
    magnify:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6M7 10h6M10 7v6'
  };
  function glyph(icon) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    const path = document.createElementNS(svg.namespaceURI,'path');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    path.setAttribute('d',icons[icon]);
    svg.append(path);
    return svg;
  }
  function control(label, action, icon, text) {
    const button = make('button',null,text);
    button.type = 'button';
    button.title = label;
    button.setAttribute('aria-label',label);
    if (icon) button.append(glyph(icon));
    button.onclick = action;
    bar.append(button);
    return button;
  }
  let opener, gallery = [], index = 0, scale = 1, fitting = true, drag, sheet, backdropPress;
  const prev = control('Previous image',()=>select(index-1),'prev');
  const position = make('span','viewer-position');
  bar.append(position);
  const next = control('Next image',()=>select(index+1),'next');
  const minus = control('Zoom out',()=>zoom(scale/1.25),'minus');
  const percent = control('Actual size (100%)',()=>zoom(1));
  percent.className = 'viewer-scale';
  const plus = control('Zoom in',()=>zoom(scale*1.25),'plus');
  const fit = control('Fit to window',()=>zoom(null),null,'Fit');
  const full = control('Enter full screen',toggleFull,'full');
  full.className = 'viewer-full';
  const close = control('Close preview',dismiss,'close');
  let inViewerFullscreen = false;
  function fullscreenState() {
    const active = document.fullscreenElement === shell;
    // Some hosts handle Escape themselves and only send fullscreenchange.
    if (inViewerFullscreen && !active && dialog.open && !sheet) dismiss();
    inViewerFullscreen = active;
    full.title = active ? 'Exit full screen' : 'Enter full screen';
    full.setAttribute('aria-label',full.title);
    full.querySelector('path').setAttribute('d',active ? icons.exit : icons.full);
  }
  document.addEventListener('fullscreenchange',fullscreenState);
  async function toggleFull() {
    try {
      if (document.fullscreenElement === shell) {
        inViewerFullscreen = false; // The toolbar button keeps the preview open.
        await document.exitFullscreen();
      } else await shell.requestFullscreen();
    } catch {fullscreenState()} // The window-sized viewer remains usable in restricted hosts.
  }
  function dismiss() {
    if (!dialog.open) return;
    inViewerFullscreen = false;
    const restore=opener;
    if (document.fullscreenElement === shell) {
      // The fullscreen top layer is still active until the exit completes.
      document.exitFullscreen().catch(()=>{}).then(()=>{
        if (!dialog.open && document.activeElement===document.body) restore?.focus({preventScroll:true});
      });
    }
    dialog.close();
    if (sheet) {
      stage.replaceChildren(picture);
      stage.classList.remove('document');
      sheet = null;
    }
    picture.removeAttribute('src');
    gallery = [];
    drag = backdropPress = null;
    stage.classList.remove('panning');
    opener = null;
    dialog.remove();
    restore?.focus({preventScroll:true});
  }
  function escape() {
    if (!dialog.open) return false;
    if (sheet && document.fullscreenElement === shell) toggleFull();
    else dismiss();
    return true;
  }
  dialog.oncancel = event => {event.preventDefault(); escape()};
  function zoom(value, clientX, clientY) {
    if (!dialog.open) return;
    if (sheet) {
      scale = Math.min(4,Math.max(.5,value ?? 1));
      if (sheet.tagName==='IFRAME') {
        // Keep the sandbox. Change the layout viewport and scale its contents together.
        sheet.style.width = sheet.style.height = 100/scale+'%';
        sheet.style.transform = 'scale('+scale+')';
      } else sheet.style.fontSize = scale*15+'px';
      percent.textContent = Math.round(scale*100)+'%';
      minus.disabled = scale<=.5;
      plus.disabled = scale>=4;
      fit.setAttribute('aria-pressed',String(scale===1));
      return;
    }
    const image = gallery[index];
    if (!image?.naturalWidth) return;
    const rect = stage.getBoundingClientRect(), old = picture.getBoundingClientRect();
    const x = clientX ?? rect.left + rect.width/2, y = clientY ?? rect.top + rect.height/2;
    const u = old.width ? (x-old.left)/old.width : .5, v = old.height ? (y-old.top)/old.height : .5;
    const ratio = Math.min(1,(rect.width-24)/image.naturalWidth,(rect.height-24)/image.naturalHeight);
    const minimum = Math.min(.1,ratio);
    fitting = value === null;
    scale = fitting ? ratio : Math.min(8,Math.max(minimum,value));
    picture.style.width = image.naturalWidth*scale+'px';
    picture.style.height = image.naturalHeight*scale+'px';
    stage.scrollLeft = fitting ? 0 : u*image.naturalWidth*scale - (x-rect.left);
    stage.scrollTop = fitting ? 0 : v*image.naturalHeight*scale - (y-rect.top);
    stage.classList.toggle('can-pan',stage.scrollWidth>stage.clientWidth || stage.scrollHeight>stage.clientHeight);
    percent.textContent = Math.round(scale*100)+'%';
    minus.disabled = scale<=minimum;
    plus.disabled = scale>=8;
    fit.setAttribute('aria-pressed',String(fitting));
  }
  new ResizeObserver(()=>{if (dialog.open) zoom(fitting ? null : scale)}).observe(stage);
  function select(n) {
    const image = gallery[n];
    if (!image) return;
    index = n;
    picture.src = image.src;
    title.textContent = title.title = picture.alt = image.alt;
    prev.hidden = next.hidden = position.hidden = gallery.length<2;
    prev.disabled = n===0;
    next.disabled = n===gallery.length-1;
    position.textContent = (n+1)+' / '+gallery.length;
    zoom(null);
  }
  function show(trigger,label) {
    opener = trigger;
    dialog.setAttribute('aria-label',label);
    document.body.append(dialog);
    full.hidden = !document.fullscreenEnabled || !shell.requestFullscreen;
    dialog.showModal();
    close.focus({preventScroll:true});
  }
  function expand(element,trigger,name,markdown) {
    if (dialog.open) return;
    if (element.tagName==='IMG') {open(element); return}
    sheet = element.cloneNode(true);
    if (markdown!==undefined) window.kestirMarkdown(sheet,markdown);
    stage.classList.add('document');
    stage.replaceChildren(sheet);
    title.textContent = title.title = name;
    prev.hidden = next.hidden = position.hidden = true;
    show(trigger,'Document preview');
    zoom(null);
    stage.scrollTop = stage.scrollLeft = 0;
  }
  // Empty toolbar space belongs to the backdrop too. Controls, the picture
  // itself and a drag that ends outside the picture must never dismiss it.
  function outsideImage(target) {
    return target===stage || target===bar || target===title || target===position || target===shell || target===dialog;
  }
  dialog.addEventListener('pointerdown',event=>{
    backdropPress = !sheet && event.isPrimary && event.button===0 && outsideImage(event.target)
      ? {x:event.clientX,y:event.clientY} : null;
  },true);
  dialog.addEventListener('pointermove',event=>{
    if (backdropPress && Math.hypot(event.clientX-backdropPress.x,event.clientY-backdropPress.y)>6) backdropPress=null;
  },true);
  dialog.onpointercancel = ()=>{backdropPress=null};
  dialog.addEventListener('click',event=>{
    if (sheet && event.target.closest('a[data-open]')) queueMicrotask(dismiss);
    // Pointer capture can retarget an image click or the end of a pan to the stage.
    const start = backdropPress;
    backdropPress = null;
    if (!sheet && start && event.button===0 && outsideImage(event.target) &&
        Math.hypot(event.clientX-start.x,event.clientY-start.y)<=6 &&
        outsideImage(document.elementFromPoint(event.clientX,event.clientY))) dismiss();
  });
  function open(image) {
    if (!image.naturalWidth || dialog.open) return;
    const group = image.closest('.reply,#attachment,.sent-images');
    gallery = group ? [...group.querySelectorAll('img[data-preview]')].filter(el=>el.naturalWidth) : [image];
    const input = document.getElementById('message');
    show(document.activeElement===input ? input : image,'Image preview');
    select(gallery.indexOf(image));
  }
  function bind(image) {
    image.dataset.preview = '';
    image.tabIndex = 0;
    image.setAttribute('role','button');
    image.setAttribute('aria-label','Preview image: '+image.alt);
    image.title = 'Preview image';
    // Keep an active text insertion point for ongoing system dictation.
    image.addEventListener('mousedown',event=>{
      if (event.button===0 && document.activeElement===document.getElementById('message')) event.preventDefault();
    });
    image.onclick = ()=>open(image);
    image.onkeydown = event=>{
      if (event.key==='Enter' || event.key===' ') {
        event.preventDefault();
        open(image);
      }
    };
  }
  // A gallery arrow or a zoom button can lose focus when it becomes disabled.
  document.addEventListener('keydown',event=>{
    if (!dialog.open || event.isComposing || event.defaultPrevented) return;
    const action = {
      '+':()=>zoom(scale*1.25), '=':()=>zoom(scale*1.25), '-':()=>zoom(scale/1.25),
      '0':()=>zoom(null), '1':()=>zoom(1), f:toggleFull,
      ArrowLeft:()=>select(index-1), ArrowRight:()=>select(index+1)
    }[event.key];
    if (!action || (event.metaKey || event.ctrlKey) && event.key==='f') return;
    event.preventDefault();
    event.stopPropagation();
    action();
  },true);
  stage.onwheel = event=>{
    if (!(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    zoom(scale*Math.exp(-event.deltaY*.01),event.clientX,event.clientY);
  };
  let initialScale;
  stage.addEventListener('gesturestart',event=>{event.preventDefault(); backdropPress=null; initialScale=scale});
  stage.addEventListener('gesturechange',event=>{
    event.preventDefault();
    zoom(initialScale*event.scale,event.clientX,event.clientY);
  });
  picture.ondblclick = event=>zoom(fitting ? Math.max(1,scale*2) : null,event.clientX,event.clientY);
  stage.onpointerdown = event=>{
    if (sheet || event.button!==0 || !stage.classList.contains('can-pan')) return;
    drag = {x:event.clientX+stage.scrollLeft,y:event.clientY+stage.scrollTop};
    stage.setPointerCapture(event.pointerId);
    stage.classList.add('panning');
  };
  stage.onpointermove = event=>{
    if (!drag || !stage.hasPointerCapture(event.pointerId)) return;
    stage.scrollLeft = drag.x-event.clientX;
    stage.scrollTop = drag.y-event.clientY;
  };
  stage.onlostpointercapture = ()=>{
    drag = null;
    stage.classList.remove('panning');
  };

  // Resolve only figures near the viewport. Keep at most two file reads in flight.
  const queue = new Map();
  let active = 0;
  const observer = new IntersectionObserver(entries=>{
    for (const entry of entries) {
      if (!entry.target.isConnected) {observer.unobserve(entry.target); continue}
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      queue.set(entry.target,entry.target.requestID);
    }
    drain();
  },{rootMargin:'500px 0px'});
  function drain() {
    for (const [holder,request_id] of queue) {
      if (active>=2) break;
      queue.delete(holder);
      if (!holder.isConnected) continue;
      active++;
      const read=holder.classList.contains('sent-image') ? loadAttachment : load;
      read(holder,request_id).finally(()=>{active--;drain()});
    }
  }
  function keepPosition(holder,change) {
    const feed = holder.closest('#messages');
    const follow = feed && feed.scrollHeight-feed.scrollTop-feed.clientHeight<5;
    const above = feed && holder.getBoundingClientRect().bottom<=feed.getBoundingClientRect().top;
    const before = feed?.scrollHeight, scroll = feed?.scrollTop;
    change();
    if (follow) feed.scrollTop = feed.scrollHeight;
    else if (above) feed.scrollTop = scroll + feed.scrollHeight - before;
  }
  async function load(holder,request_id) {
    const source = holder.markdownSource;
    const image = make('img');
    image.alt = holder.firstChild.textContent;
    try {
      const data = await window.kestir.api('reply-image',{request_id,source});
      if (!holder.isConnected) return;
      if (data.kind!=='image' || !['image/png','image/jpeg','image/webp'].includes(data.mime)) throw Error();
      image.src = 'data:'+data.mime+';base64,'+data.content;
      await image.decode();
      if (!holder.isConnected) return;
      bind(image);
      const frame = make('span','md-zoom');
      frame.append(image);
      if (image.naturalWidth>=96 && image.naturalHeight>=72) frame.append(glyph('magnify'));
      keepPosition(holder,()=>holder.prepend(frame));
    } catch {
      if (holder.isConnected) keepPosition(holder,()=>holder.append(make('span','md-unavailable','Preview unavailable')));
    }
  }
  function attachments(id,count,urls) {
    const strip=make('div','sent-images');
    strip.setAttribute('role','list');
    strip.setAttribute('aria-label','Attached images');
    for (let i=0;i<count;i++) {
      const holder=make('div','sent-image');
      holder.setAttribute('role','listitem');
      holder.requestID=id;
      holder.ordinal=i;
      strip.append(holder);
      if (urls?.[i]) {
        const image=attachmentImage(holder);
        image.src=urls[i];
        holder.append(image);
      } else {
        holder.textContent='Loading…';
        observer.observe(holder);
      }
    }
    return strip;
  }
  function attachmentImage(holder) {
    const image=make('img');
    image.alt='Image '+(holder.ordinal+1);
    image.decoding='async';
    image.loading='lazy';
    image.onload=()=>{if (holder.isConnected && holder.parentElement.childElementCount===1) holder.classList.add('loaded')};
    image.onerror=()=>{if (holder.isConnected) unavailable(holder)};
    bind(image);
    return image;
  }
  function unavailable(holder) {
    const retry=make('button','','Retry image '+(holder.ordinal+1));
    retry.type='button';
    retry.onclick=()=>{
      holder.textContent='Loading…';
      observer.observe(holder);
    };
    holder.replaceChildren(retry);
  }
  async function loadAttachment(holder,id) {
    try {
      const data=await window.kestir.api('prompt-image/'+encodeURIComponent(id)+'/'+holder.ordinal);
      if (!holder.isConnected) return;
      if (!data.content || typeof data.content!=='string') throw Error();
      const image=attachmentImage(holder);
      image.loading='eager';
      image.src='data:image/png;base64,'+data.content;
      await image.decode();
      if (holder.isConnected) keepPosition(holder,()=>{
        holder.classList.add('loaded');
        holder.replaceChildren(image);
      });
    } catch {
      if (holder.isConnected) unavailable(holder);
    }
  }
  function prepare(reply,id) {
    if (phone) return;
    for (const holder of reply.querySelectorAll('.md-picture')) {
      holder.requestID = id;
      observer.observe(holder);
    }
  }
  // A chat can disappear before an offscreen figure has ever intersected.
  new MutationObserver(records=>{
    for (const record of records) for (const removed of record.removedNodes) {
      if (removed.nodeType!==1 || removed.isConnected) continue;
      for (const holder of removed.querySelectorAll('.md-picture,.sent-image')) observer.unobserve(holder);
    }
  }).observe(document.getElementById('thread'),{childList:true});
  window.kestirViewer = {bind,prepare,escape,expand,attachments};
})();
