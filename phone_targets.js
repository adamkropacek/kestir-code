// Only embedded in the authenticated Remote Sessions page. The shared composer owns drafts and delivery.
window.phoneLaunch = (() => {
  const el=id=>document.getElementById(id);
  const style=document.createElement('style');
  style.textContent=`
    #main.home header::before{content:"New chat";position:absolute;left:50%;transform:translateX(-50%);
      font-size:16px;letter-spacing:-.3px;font-weight:550}
    #phone-launch button,#phone-destination{-webkit-tap-highlight-color:transparent}
    #phone-launch button:active,#phone-destination:active{opacity:.7}
    #phone-destination{width:100%;min-height:48px;justify-content:flex-start;padding:0 10px;gap:8px;
      font-size:15px;font-weight:500;letter-spacing:-.25px;margin-bottom:8px;
      background:var(--phone-button);border:1px solid var(--line);border-radius:15px}
    #phone-destination .truncate{font-weight:400;text-align:left;color:var(--dim);flex:1}
    #phone-destination small{font-size:13px;font-weight:450;color:var(--dim)}
    #phone-destination>svg:first-child,#phone-computers svg{width:21px;height:21px}
    #phone-destination[data-machine=mac]>svg:first-child,#phone-computers [data-machine=mac] svg{color:var(--mac-mark)}
    #phone-destination[data-machine=pc]>svg:first-child,#phone-computers [data-machine=pc] svg{color:var(--pc-mark)}
    #phone-destination[data-machine=server]>svg:first-child,#phone-computers [data-machine=server] svg{color:var(--cloud-mark)}
    #phone-launch{--sheet:var(--bg);--group:var(--side);margin:auto auto 0;padding:16px 18px max(18px,env(safe-area-inset-bottom));
      width:min(100%,520px);max-width:100%;max-height:92dvh;background:var(--sheet);border:0;border-radius:26px 26px 0 0;
      color:var(--ink);box-shadow:0 -1px 0 var(--line);overscroll-behavior:contain}
    :root[data-theme=dark] #phone-launch{--sheet:#191919;--group:#252525}
    #phone-launch::backdrop{background:#0007}
    #phone-launch h2{display:flex;align-items:center;font-size:21px;letter-spacing:-.55px;line-height:1.2;
      margin:0 0 15px 3px;font-weight:600;justify-content:space-between}
    #phone-launch h2 button{height:44px;width:44px;margin-right:-7px}
    #phone-launch h2 svg{width:21px;height:21px}
    #phone-computers{display:flex;gap:4px;padding:4px;border-radius:16px;background:var(--group)}
    #phone-computers button{flex:1;flex-direction:column;gap:5px;font-size:14px;min-height:66px;padding:6px;border-radius:12px}
    #phone-computers button[aria-pressed=true]{background:var(--sheet);box-shadow:0 1px 4px #0002,inset 0 0 0 1px var(--line)}
    #phone-launch h3{margin:21px 3px 7px;font-size:14px;font-weight:500;color:var(--dim)}
    #phone-folders{max-height:min(28dvh,250px);overflow:auto;overscroll-behavior:contain;border-radius:14px;background:var(--group)}
    #phone-folders button{width:100%;min-height:50px;text-align:left;justify-content:flex-start;gap:12px;font-size:16px;font-weight:400}
    #phone-folders button+button{border-top:1px solid color-mix(in srgb,var(--ink) 7%,transparent);border-radius:0}
    #phone-folders button[aria-pressed=true]{font-weight:550}
    #phone-folders button[aria-pressed=false] svg:last-child{visibility:hidden}
    #phone-folders button span{overflow-wrap:anywhere;flex:1}
    #phone-folders button svg:first-child{color:var(--dim);width:19px;height:19px}
    #phone-launch label{display:flex;align-items:center;margin:0 3px;min-height:50px;justify-content:space-between;
      color:var(--ink);font-size:16px;gap:8px}
    #phone-launch select{font-size:16px;min-height:44px;text-align:right;color:var(--dim)}
    #phone-launch p{margin:1px 4px 16px;font-size:14px;line-height:1.4}
    #phone-launch #phone-availability{margin:24px 4px 18px;font-size:16px}
    #phone-apply{border-radius:24px;min-height:48px;width:100%;font-size:16px;font-weight:550}
    #phone-launch #phone-settings-list{margin-top:9px}
    #phone-launch #phone-apply:focus-visible{outline-offset:3px}
    #header-machine{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    @media(max-width:360px){#phone-destination{font-size:14px;padding:0 4px;gap:6px}#phone-launch{padding-inline:13px}}
    @media(max-height:700px){
      #phone-launch{padding-block:8px max(10px,env(safe-area-inset-bottom));max-height:96dvh}
      #phone-launch h2{margin-bottom:5px;font-size:19px}
      #phone-computers button{min-height:54px;gap:3px}
      #phone-launch h3{margin:12px 3px 6px}
      #phone-folders{max-height:min(23.5dvh,132px)}
      #phone-folders button,#phone-launch label{min-height:44px}
      #phone-launch p{margin-bottom:10px;font-size:13px}
      #phone-launch #phone-settings-list{margin-top:4px}
    }
    @media(min-width:650px){#phone-launch{margin:auto;border-radius:24px}}
  `;
  document.head.append(style);
  const bar=document.createElement('button');
  bar.id='phone-destination';
  bar.type='button';
  bar.setAttribute('aria-haspopup','dialog');
  bar.setAttribute('aria-controls','phone-launch');
  bar.innerHTML='<svg><use/></svg><span></span><span class="truncate"></span><small></small><svg><use href="#down"/></svg>';
  el('composer-state').before(bar);
  const dialog=document.createElement('dialog');
  dialog.id='phone-launch';
  dialog.setAttribute('aria-labelledby','phone-target-title');
  dialog.innerHTML=`
    <h2 id="phone-target-title">New chat<button aria-label="Close"><svg><use href="#close"/></svg></button></h2>
    <div id="phone-computers" role="group" aria-label="Machine"></div>
    <p id="phone-availability" role="status" hidden></p>
    <div id="phone-selection">
      <h3 id="phone-env-title">Environment</h3>
      <div id="phone-folders" role="group" aria-labelledby="phone-env-title"></div>
      <div id="phone-settings-list">
        <label>Permission<select id="phone-permission"></select></label>
      </div>
      <p id="phone-permission-help"></p>
    </div>
    <button id="phone-apply" class="primary"></button>`;
  document.body.append(dialog);
  const computers=el('phone-computers'), folders=el('phone-folders'), apply=el('phone-apply');
  const access=el('phone-permission'), notice=el('phone-availability');
  const modes={'bypass':'Bypass','workspace-write':'Workspace write','read-only':'Read-only'};
  const help={'bypass':'Can run commands and change files outside this folder without asking.',
    'workspace-write':'Can make changes in this folder.','read-only':'Can inspect files without changing them.'};
  const catalogs=new Map();
  let selected, draft, ticket=0, choice, folder, engine, committing=false;
  dialog.querySelector('h2 button').onclick=()=>dialog.close();
  dialog.onclick=e=>{
    if(e.target!==dialog) return;
    const rect=dialog.getBoundingClientRect();
    if(e.clientY<rect.top || e.clientY>rect.bottom || e.clientX<rect.left || e.clientX>rect.right) dialog.close();
  };
  dialog.onclose=()=>{if(!dialog.open) ticket++};
  document.addEventListener('kestir:navigate',()=>{if(dialog.open) dialog.close()});
  const matching=(data,d)=>data?.environments.find(item=>item.id===d.destination?.id);
  function permissionFor(item,engine,want) {
    const allowed=item?.permissions[engine] || [];
    if(allowed.includes(want)) return want;
    return 'read-only';
  }
  function showPermission(){
    const options=folder.permissions[engine];
    choice=permissionFor(folder,engine,choice);
    setOptions(access,options.map(k=>[k,modes[k]]),choice);
    access.disabled=options.length<2;
    el('phone-permission-help').textContent=help[choice];
  }
  function pick(item){
    if(folder && folder.id!==item.id) choice='read-only';
    folder=item;
    for(const row of folders.children) row.setAttribute('aria-pressed',String(row.dataset.id===item.id));
    showPermission();
  }
  access.onchange=()=>{choice=access.value;showPermission()};
  async function inspect(target) {
    const epoch=++ticket;
    // A permission picked in this dialog cannot travel to another machine
    // or back to the draft's original folder when refreshing the catalog.
    if(target!==(selected?.machine || draft.destination?.machine) ||
       (folder && folder.id!==draft.destination?.id)) choice='read-only';
    for(const button of computers.children) button.setAttribute('aria-pressed',String(button.dataset.machine===target));
    selected=null;
    el('phone-selection').hidden=true;
    notice.hidden=false;
    notice.textContent='Checking '+hostNames[target]+'…';
    apply.disabled=true;
    apply.textContent='Use '+hostNames[target];
    let data;
    try { data=await api('phone-targets/'+target) } catch {}
    if(!dialog.open || epoch!==ticket) return;
    apply.disabled=false;
    if(!data?.online || !data.providers.length || !data.environments.length) {
      notice.textContent=!data?.online ? hostNames[target]+' is offline. Check its connection and try again.' :
        !data.providers.length ? 'Sign in to Codex or Claude Code on '+hostNames[target]+', then try again.' :
        'No folders are available on '+hostNames[target]+'. Check folder access on the Mac.';
      apply.textContent='Try again';
      apply.onclick=()=>inspect(target);
      return;
    }
    selected=data;
    notice.hidden=true;
    el('phone-selection').hidden=false;
    const settings=currentSettings();
    // The composer owns the provider. Preview any required switch before applying the target.
    engine=data.providers.includes(settings.provider) ? settings.provider : data.providers[0];
    const switched=engine!==settings.provider;
    if(switched) apply.textContent+=' with '+modelName(engine);
    if(switched || !matching(data,draft)) choice='read-only';
    folder=null;
    folders.replaceChildren();
    for(const item of data.environments){
      const row=node('button');
      row.dataset.id=item.id;
      row.innerHTML='<svg viewBox="0 0 24 24"><path d="M3 19V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/></svg><span></span><svg viewBox="0 0 24 24"><path d="m5 12 4 4L19 6"/></svg>';
      row.querySelector('span').textContent=item.name;
      row.onclick=()=>pick(item);
      folders.append(row);
    }
    const saved=matching(data,draft);
    if(!saved && draft.destination?.machine===target) {
      notice.hidden=false;
      notice.textContent='Select a folder again to confirm where this draft will run.';
    }
    pick(saved || data.environments[0]);
    const current=folders.querySelector('[aria-pressed=true]');
    folders.scrollTop=current.offsetTop-folders.firstChild.offsetTop;
    apply.onclick=commit;
  }
  function remember(data){
    catalogs.set(data.machine,data);
    if(data.machine==='mac'){macModels=data.models;claudeModels=data.claude}
    else {remotes.get(data.machine).info=data;claudeAliases=data.claude}
  }
  function commit(){
    if(!selected || active || draft!==draftFor(null) || settingsLocked(draft)) return;
    const old=currentSettings();
    remember(selected);
    const same=old.provider===engine &&
      ((!old.model && old.machine===selected.machine) || catalog(selected.machine,engine).some(m=>m.id===old.model));
    draft.destination={machine:selected.machine,id:folder.id,name:folder.name,permission:choice,provider:engine};
    committing=true;
    try {
      changeSettings({machine:selected.machine,permission:choice,provider:engine,
        ...(!same && {model:'',speed:'standard',effort:'default'})});
    } finally {committing=false}
    dialog.close();
  }
  async function loadPicker(){
    const epoch=++ticket;
    el('phone-selection').hidden=true;
    notice.hidden=false;
    notice.textContent='Loading computers…';
    apply.disabled=true;
    apply.textContent='Loading…';
    await window.kestir.loadModels();
    if(!dialog.open || epoch!==ticket || active || draft!==draftFor(null)) return;
    if(catalogs.has('mac')) return inspect(draft.destination?.machine || 'mac');
    notice.textContent='Cannot load computers. Check the connection to your Mac.';
    apply.textContent='Try again';
    apply.disabled=false;
    apply.onclick=loadPicker;
  }
  bar.onclick=()=>{
    if(active || dialog.open) return;
    draft=draftFor(null);
    selected=folder=null;
    choice=draft.destination?.permission || 'read-only';
    dialog.showModal();
    if(!catalogs.has('mac')) return loadPicker();
    inspect(draft.destination?.machine || 'mac');
  };
  return {
    start(data){
      remember(data);
      computers.replaceChildren();
      for(const target of data.targets){
        const button=node('button');
        button.dataset.machine=target;
        button.append(icon(hostSymbol(target)),hostNames[target]);
        button.onclick=()=>inspect(target);
        computers.append(button);
      }
    },
    defaults(d,settings){
      const dest=d.destination;
      settings.machine=dest?.machine || 'mac';
      const data=catalogs.get(settings.machine);
      const item=dest?matching(data,d):data?.environments[0];
      // An elevated choice belongs only to the selected provider and folder.
      // Reverting a provider switch must not revive the previous access.
      if(dest && !committing && (dest.provider || d.provider)!==settings.provider) {
        dest.permission='read-only';
        dest.provider=settings.provider;
      }
      settings.permission=permissionFor(item,settings.provider,dest?.permission);
      if(dest && item && !committing) dest.permission=settings.permission;
    },
    sync(d,known,settings){
      bar.hidden=!!active;
      if(active){
        if(known?.phone_grant){
          const remote=remotes.get(settings.machine);
          for(const option of provider.options){
            const disabled=!known.phone_providers?.includes(option.value) ||
              (!!remote && (!remote.info?.online || !remote.info.providers.includes(option.value))) ||
              !catalog(settings.machine,option.value).length;
            if(option.disabled!==disabled) option.disabled=disabled;
          }
          if(!Array.from(provider.options).some(o=>!o.disabled && o.value!==settings.provider)) provider.disabled=true;
        } else {
          for(const option of provider.options) if(option.disabled) option.disabled=false;
        }
        if(known?.phone_folder && (!known.active_machine || known.active_machine===known.machine)){
          const label=el('header-machine');
          label.textContent=[hostNames[known.machine],known.phone_folder,known.phone_locked?'View only':modes[known.permission]].join(' · ');
        }
        return false;
      }
      const data=catalogs.get(settings.machine), dest=d.destination;
      const item=dest?matching(data,d):data?.environments[0];
      const ready=!!item?.permissions[settings.provider];
      bar.disabled=settingsLocked(d);
      bar.dataset.machine=settings.machine;
      bar.querySelector('use').setAttribute('href','#'+hostSymbol(settings.machine));
      bar.children[1].textContent=hostNames[settings.machine];
      bar.children[2].textContent=item?.name || dest?.name || 'Workspace';
      bar.children[3].textContent=ready ? modes[settings.permission] : modelsLoaded?'Select again':'Loading…';
      bar.setAttribute('aria-label','Choose environment, '+[...bar.children].map(c=>c.textContent).filter(Boolean).join(', '));
      for(const option of provider.options) option.disabled=!!data && !data.providers.includes(option.value);
      return !ready;
    },
    payload(d,s){
      return {phone_target:d.destination?.id || catalogs.get('mac').environments[0].id,
        permission:s.permission,effort:s.effort,speed:s.speed,...(s.model && {model:s.model})};
    }
  };
})();
