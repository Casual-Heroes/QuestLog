/* Vins data/controller adapter, including verified class preset identities. */
(() => {
  'use strict';
  const byId=id=>document.getElementById(id);
  const frame=document.querySelector('.sl-builder-frame');
  if(!frame)return;
  frame.classList.add('sl-vins-builder');
  const text=(id,value)=>{const node=byId(id);if(node)node.textContent=String(value??'—');};
  const node=(tag,value,classes='')=>{const element=document.createElement(tag);element.textContent=value;element.className=classes;return element;};
  const message=value=>{text('build-change-status',value);byId('build-change-status')?.classList.remove('hidden');};
  let seed;
  try{seed=JSON.parse(byId('vins-builder-seed').textContent);if(seed?.game!=='erv')throw Error();}
  catch{message('The Vins workspace requires a QuestLog service reload.');return;}
  const state={game:'erv',class:seed.class||'',stats:{...seed.stats},slots:{...seed.slots},upgrades:{...seed.upgrades},affinities:{...seed.affinities},boss:seed.boss||'',name:seed.name||''};
  const attrs=['vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane'];
  const weaponSlots=['rh1','rh2','rh3','lh1','lh2','lh3'];
  const slots=[...weaponSlots,'helm','chest','gauntlet','leg','talisman1','talisman2','talisman3','talisman4'];
  const apiSlot=slot=>({gauntlet:'gauntlets',leg:'legs'}[slot]||slot);
  for(const slot of ['gauntlet','leg'])state.slots[slot]=state.slots[apiSlot(slot)]||'';
  const catalogs={weapons:[],armor:[],talismans:[],bosses:[],classes:[],spells:[],affinities:[],tears:[],spirits:[]};
  function mobileColumn(column){
    ['character','equipment','summary'].forEach(key=>{
      byId('mob-col-'+key)?.classList.toggle('mob-active',key===column);
      byId('mob-tab-'+key)?.classList.toggle('active',key===column);
    });
  }
  mobileColumn('character');
  const items=new Map();let requestId=0,controller,timer,ready=false;
  const permitted=new Set(['toggle-game-menu','open-game-database','save-build','reset-build','clear-slot',
    'equip-tab','left-tab','mobile-column','toggle-weapon-combobox','toggle-gear-combobox',
    'open-weapon-analysis','open-boss-analysis','close-build-analysis','refresh-weapon-rankings','clear-boss-target']);
  document.querySelectorAll('[data-builder-action]').forEach(button=>{
    if(!permitted.has(button.dataset.builderAction)){button.disabled=true;button.title='Not enabled for Vins yet';}
  });
  ['combat','scadu','curios','fortunes','runes'].forEach(tab=>{
    const button=byId('equip-tab-'+tab);if(button){button.disabled=true;button.title='Vins adapter not enabled for this system yet';}
  });
  text('game-selector-label','Elden Ring Vins');text('total-level','—');
  byId('build-name').value=state.name;
  const manual=node('div','Manual attributes · Vins 1.9.1','col-span-2 rounded border border-teal-900 p-3 text-xs text-teal-200');
  byId('class-grid')?.replaceChildren(manual);
  // Magic is a source-backed reference browser, not a damage/loadout simulator.
  const magicPanel=byId('equip-panel-spells');
  if(magicPanel){magicPanel.replaceChildren(node('h3','Vins magic reference','font-bold text-teal-200'),
    node('p','Costs, slots, requirements and source references. Spell damage and active spell effects are not simulated.','my-3 text-xs text-neutral-300'));
    const search=node('input','','sl-weapon-combobox-input');search.type='search';search.placeholder='Search Vins magic';search.setAttribute('aria-label','Search Vins magic');
    search.addEventListener('input',()=>paintMagic(search.value));magicPanel.append(search);
    const results=node('div');results.id='vins-magic-results';magicPanel.append(results);}
  byId('left-tab-optimizer')?.setAttribute('disabled','');
  byId('level-override-toggle')?.setAttribute('disabled','');
  text('weapon-rank-method','Native Vins weapon comparison. Base encounter profiles exclude resident/event effects.');
  function referenceLink(item,label=item.name){const link=node('a',label,'block text-xs font-bold text-teal-200');
    if(item.detail_url?.startsWith('/soulslike/database/elden-ring-vins/'))link.href=item.detail_url;return link;}
  function sourceDetails(item,label='All source fields'){const details=node('details');details.append(node('summary',label,'cursor-pointer text-xs text-teal-200'));
    details.addEventListener('toggle',()=>{if(details.open&&!details.querySelector('pre'))details.append(node('pre',JSON.stringify(item,null,2),'whitespace-pre-wrap break-words text-xs text-neutral-400'));});return details;}
  function paintMagic(query=''){
    const results=byId('vins-magic-results');if(!results)return;results.replaceChildren();
    catalogs.spells.filter(item=>[item.name,item.description,item.school,item.type].join(' ').toLocaleLowerCase().includes(query.toLocaleLowerCase())).forEach(item=>{
      const box=node('article','','my-3 rounded border border-neutral-800 p-3');box.append(referenceLink(item));
      box.append(node('p',item.description||'','mt-2 text-xs text-neutral-300'));
      box.append(node('p',`FP ${item.fp_cost??'Unresolved'} · Stamina ${item.stamina_cost??'Unresolved'} · Slots ${item.slots??'Unresolved'}`,'mt-2 text-xs text-neutral-200'));
      box.append(node('p','Requirements: '+Object.entries(item.requirements||{}).map(([key,value])=>key.toUpperCase()+' '+value).join(' · '),'mt-2 text-xs text-neutral-300'));
      box.append(sourceDetails(item));results.append(box);
    });
  }
  function paintClasses(){const grid=byId('class-grid');if(!grid)return;grid.replaceChildren();
    const manualButton=node('button','Manual attributes','rounded border border-neutral-700 p-2 text-xs');manualButton.type='button';
    manualButton.addEventListener('click',()=>{state.class='';paintClasses();schedule();});grid.append(manualButton);
    catalogs.classes.forEach(item=>{const button=node('button',item.name+' · Lv '+item.level,'rounded border p-2 text-xs '+(state.class===item.stable_id?'border-teal-400 text-teal-200':'border-neutral-700'));button.type='button';button.setAttribute('aria-pressed',String(state.class===item.stable_id));
      button.disabled=!Number.isInteger(item.level)||attrs.some(key=>!Number.isInteger(item[key])||item[key]<1||item[key]>99);
      if(button.disabled)button.title='Source level or base attributes unresolved';
      button.addEventListener('click',()=>{state.class=item.stable_id;attrs.forEach(key=>state.stats[key]=item[key]);paint();paintClasses();schedule();message('Starting attributes applied. Existing equipment was kept.');});grid.append(button);});
    const chosen=items.get(state.class);if(!chosen)return;
    grid.append(referenceLink(chosen,'Class stats and starting equipment →'));
    grid.append(node('p',chosen.description||'','col-span-2 text-xs text-neutral-400'));
    const loadout=node('button','Apply resolved starting equipment…','col-span-2 rounded border border-teal-800 p-2 text-xs text-teal-200');loadout.type='button';
    loadout.addEventListener('click',()=>applyStartingLoadout(chosen));grid.append(loadout);
  }
  function paintReferences(){for(const [tab,category,title] of [['spirit','spirits','Vins Spirit Ashes'],['physick','tears','Vins Crystal Tears']]){
    const panel=byId('equip-panel-'+tab);if(!panel)continue;panel.replaceChildren(node('h3',title,'font-bold text-teal-200'),
      node('p','Source reference only. Summon combat, timed effects and modifiers are not simulated.','my-3 text-xs text-neutral-400'));
    catalogs[category].forEach(item=>{const box=node('article','','my-3 rounded border border-neutral-800 p-3');box.append(referenceLink(item),node('p',item.description||'','mt-2 text-xs text-neutral-300'));
      box.append(sourceDetails(item));panel.append(box);});
  }}
  function applyStartingLoadout(chosen){
    // Only source-declared, slot-qualified links can replace equipment.
    const equipment=chosen.starting_equipment;
    if(!equipment||!Array.isArray(equipment)){message('Starting equipment is available on the class detail page; no slot-qualified loadout is supplied.');return;}
    const projected=equipment.map(item=>({slot:slots.find(slot=>slot===item.slot||apiSlot(slot)===item.slot),id:item.stable_id,affinity:item.affinity||'Standard',upgrade:item.upgrade_level??0}));
    const changes=projected.filter(change=>change.slot&&choices(change.slot).some(item=>item.stable_id===change.id));
    const skipped=projected.length-changes.length;
    if(!changes.length){message('Starting loadout has no resolved supported equipment. Existing equipment was kept.');return;}
    if(!window.confirm('Apply '+chosen.name+' resolved starting equipment? This replaces: '+changes.map(change=>change.slot.toUpperCase()).join(', ')+'. Other slots are kept. '+skipped+' unresolved or unsupported entries will be skipped. Starting spells and custom Ashes/skills are reference-only; they are not applied.'))return;
    changes.forEach(change=>{state.slots[change.slot]=change.id;state.upgrades[change.slot]=change.upgrade;state.affinities[change.slot]=change.affinity;});paint();schedule();
    message('Resolved starting equipment applied. '+skipped+' unresolved or unsupported entries kept unchanged.');
  }
  function choices(slot){
    if(weaponSlots.includes(slot))return catalogs.weapons;
    if(slot.startsWith('talisman'))return catalogs.talismans;
    const type={helm:'head',chest:'body',gauntlet:'arms',leg:'legs'}[slot];
    return catalogs.armor.filter(item=>item.type===type);
  }
  function paintSlot(slot){
    const item=items.get(state.slots[slot]);const weapon=weaponSlots.includes(slot);
    byId('affinity-row-'+slot)?.classList.toggle('hidden',!item);
    const input=byId((weapon?'weapon':'gear')+'-combo-'+slot);
    if(input)input.value=item?.name||'';
    text('slot-'+slot+'-name',item?.name||'Empty');
    const image=byId('slot-'+slot+'-image');
    if(image){const url=item?.image_url||'';image.classList.toggle('hidden',!url);if(url.startsWith('/api/soulslike/vins/icons/'))image.src=url;else image.removeAttribute('src');}
    byId('slot-'+slot+'-fallback-icon')?.classList.toggle('hidden',Boolean(item?.image_url));
    byId('slot-'+slot+'-ar')?.classList.toggle('hidden',!item);
    const info=byId('slot-'+slot+'-details');
    if(info){info.textContent=item?.description||item?.effect||'';info.classList.toggle('hidden',!item);}
    byId('upgrade-row-'+slot)?.classList.toggle('hidden',!item);
    if(weapon&&item){const select=byId('upgrade-'+slot);select.replaceChildren();
      const available=item.affinity_upgrades?.[state.affinities[slot]||'Standard']||item.upgrades;
      for(const value of available)select.add(new Option('+'+value,String(value)));
      if(!available.includes(Number(state.upgrades[slot])))state.upgrades[slot]=0;
      select.value=String(state.upgrades[slot]||0);
      const row=byId('affinity-row-'+slot);if(row){row.classList.remove('hidden');row.removeAttribute('data-builder-action');
        let affinity=byId('vins-affinity-'+slot);if(!affinity){row.replaceChildren();const label=node('label','Affinity','text-xs text-neutral-400');label.htmlFor='vins-affinity-'+slot;
          affinity=node('select','','bg-neutral-900 text-xs text-teal-200');affinity.id='vins-affinity-'+slot;affinity.dataset.builderChange='weapon-affinity';affinity.dataset.slot=slot;row.append(label,affinity);}
        affinity.replaceChildren();(item.available_affinities||['Standard']).forEach(value=>affinity.add(new Option(value,value)));
        if(!(item.available_affinities||['Standard']).includes(state.affinities[slot]))state.affinities[slot]='Standard';affinity.value=state.affinities[slot]||'Standard';}
    }
  }
  function choose(slot,item){state.slots[slot]=item?.stable_id||'';state.upgrades[slot]=0;state.affinities[slot]='Standard';paintSlot(slot);byId('affinity-row-'+slot)?.classList.toggle('hidden',!item);closeMenus();schedule();}
  function closeMenus(){document.querySelectorAll('.sl-weapon-combobox-menu').forEach(menu=>menu.classList.add('hidden'));
    document.querySelectorAll('.sl-weapon-combobox.open').forEach(box=>box.classList.remove('open'));
    document.querySelectorAll('[role="combobox"]').forEach(input=>input.setAttribute('aria-expanded','false'));}
  function openMenu(slot,query=''){
    const weapon=weaponSlots.includes(slot),menu=byId((weapon?'weapon':'gear')+'-options-'+slot);
    if(!menu)return;closeMenus();menu.replaceChildren();const search=query.trim().toLocaleLowerCase();
    const filtered=choices(slot).filter(item=>!search||item.name.toLocaleLowerCase().includes(search));
    filtered.slice(0,100).forEach(item=>{const button=node('button',item.name,'sl-weapon-combobox-option');
      button.type='button';button.setAttribute('role','option');button.addEventListener('click',()=>choose(slot,item));menu.append(button);});
    if(filtered.length>100)menu.append(node('p','Type to narrow '+filtered.length+' results.','px-3 py-2 text-xs text-neutral-400'));
    menu.classList.remove('hidden');menu.closest('.sl-weapon-combobox')?.classList.add('open');byId((weapon?'weapon':'gear')+'-combo-'+slot)?.setAttribute('aria-expanded','true');
  }
  function draftList(){const list=byId('my-builds-list')||byId('device-builds-list');if(!list)return;list.replaceChildren();
    let value;try{value=JSON.parse(localStorage.getItem('questlog.erv.draft.v2')||'null');}catch{return;}
    if(value?.game==='erv'){const load=node('button',value.name||'Vins browser draft','w-full rounded p-3 text-left text-sm text-teal-200');load.type='button';
      load.addEventListener('click',()=>{if(!value.stats||!value.slots||!value.upgrades){message('Invalid browser draft.');return;}
        state.stats={...seed.stats};attrs.forEach(key=>{const v=Number(value.stats[key]);if(Number.isInteger(v)&&v>=1&&v<=99)state.stats[key]=v;});
        slots.forEach(slot=>{state.slots[slot]=choices(slot).some(item=>item.stable_id===value.slots[slot])?value.slots[slot]:'';state.upgrades[slot]=Number(value.upgrades[slot])||0;});
        state.class=catalogs.classes.some(item=>item.stable_id===value.class)?value.class:'';state.affinities={};weaponSlots.forEach(slot=>{state.affinities[slot]=String(value.affinities?.[slot]||'Standard');});
        state.name=String(value.name||'').slice(0,120);state.boss=catalogs.bosses.some(item=>item.stable_id===value.boss)?value.boss:'';paint();paintClasses();schedule();message('Vins browser draft loaded.');});list.append(load);}
  }
  function paint(){attrs.forEach(key=>{byId('stat-'+key).value=state.stats[key];});slots.forEach(paintSlot);byId('build-name').value=state.name;
    const boss=items.get(state.boss);if(byId('weapon-rank-boss'))byId('weapon-rank-boss').value=boss?.name||'';}
  function schedule(){if(!ready)return;clearTimeout(timer);timer=setTimeout(recalculate,180);}
  async function recalculate(){
    const revision=++requestId;controller?.abort();controller=new AbortController();
    const query=new URLSearchParams(state.stats);slots.forEach(slot=>{if(state.slots[slot])query.set(apiSlot(slot),state.slots[slot]);});
    weaponSlots.forEach(slot=>{query.set(slot+'_upgrade',state.upgrades[slot]||0);query.set(slot+'_affinity',state.affinities[slot]||'Standard');});if(state.boss)query.set('boss',state.boss);if(state.class)query.set('class',state.class);
    try{const response=await fetch('/api/soulslike/vins/build-analysis/?'+query,{headers:{Accept:'application/json'},signal:controller.signal});
      if(!response.ok)throw Error('Vins calculation unavailable.');const report=await response.json();if(revision!==requestId)return;
      text('total-level',report.level??'—');
      text('total-weight',report.total_weight);text('total-poise',report.armor_poise);text('derived-weight',report.total_weight);text('derived-poise',report.armor_poise);
      const summary=byId('ar-summary-list');summary.replaceChildren();
      report.analyses.forEach(value=>{const box=node('div','','rounded border border-neutral-800 p-3');
        const link=node('a',value.slot+' · '+value.name+' +'+value.upgrade_level,'block text-xs font-bold text-teal-200');link.href=value.database_url;box.append(link);
        box.append(node('p',value.total_sheet_ar+' sheet AR','mt-2 text-lg font-black text-white'));
        if(value.sorcery_scaling!==null)box.append(node('p','Sorcery scaling '+value.sorcery_scaling,'text-xs text-neutral-300'));
        if(value.incantation_scaling!==null)box.append(node('p','Incantation scaling '+value.incantation_scaling,'text-xs text-neutral-300'));
        if(!value.requirements_met)box.append(node('p','Requirements not met; penalties not included.','text-xs text-amber-300'));
        box.append(node('p','Status buildup: '+(Object.entries(value.status_buildup||{}).map(([key,value])=>key+' '+value).join(' · ')||'No resolved buildup'),'mt-2 text-xs text-neutral-300'));
        summary.append(box);text('slot-'+value.slot.toLowerCase()+'-ar',value.total_sheet_ar+' AR');byId('slot-'+value.slot.toLowerCase()+'-ar')?.classList.remove('hidden');
      });
      if(!report.analyses.length)summary.append(node('p','No weapons equipped','p-3 text-xs text-neutral-400'));
      const results=byId('weapon-rank-results');results.replaceChildren();
      if(state.boss){report.boss_phases.forEach(phase=>{const box=node('div','','mb-3 rounded border border-neutral-800 p-3');box.append(node('h3','Phase '+phase.ordinal+' · '+phase.name,'font-bold text-white'));box.append(node('p','Base HP '+phase.hp,'mt-2 text-xs text-neutral-200'));
          if(phase.unresolved_reason)box.append(node('p',phase.unresolved_reason,'text-xs text-amber-200'));
          box.append(node('p','Base stance: '+(phase.stance??'Unresolved'),'text-xs text-neutral-300'));
          [...(phase.defenses||[]),...(phase.negation||[]).map(v=>({name:v.name+' negation (%)',value:v.value})),...Object.entries(phase.status_resistance||{}).map(([key,value])=>({name:'Base '+key+' resistance',value}))].forEach(value=>box.append(node('p',value.name+': '+value.value,'mt-1 text-xs text-neutral-300')));results.append(box);});
        if(report.boss_evidence){(report.boss_evidence.unresolved||[]).forEach(phase=>results.append(node('p','Unresolved phase '+(phase.ordinal??'?')+' · '+(phase.name||phase.encounter_id||'')+': '+phase.reason,'my-3 rounded border border-amber-900 p-3 text-xs text-amber-200')));
          results.append(sourceDetails(report.boss_evidence,'Encounter contracts, coverage and source hashes'));}
        if(items.get(state.boss))results.append(referenceLink(items.get(state.boss),'Open full Vins encounter evidence →'));
        text('weapon-rank-summary','Base NPC profiles only. Resident/event scaling and full boss damage are not resolved.');
      }else{report.analyses.forEach(value=>results.append(node('p',value.name+': '+value.total_sheet_ar+' AR','p-3 text-sm text-teal-200')));text('weapon-rank-summary','Equipped weapon comparison at your current attributes.');}
      if(report.errors.length)message(report.errors.join(' '));
    }catch(error){if(error.name!=='AbortError'&&revision===requestId)message(error.message);}
  }
  document.addEventListener('click',event=>{
    if(!event.target.closest('.sl-weapon-combobox'))closeMenus();
    const control=event.target.closest('[data-builder-action]');if(!control||control.disabled)return;
    const action=control.dataset.builderAction;if(!permitted.has(action))return;event.preventDefault();
    if(action==='toggle-game-menu')byId('game-menu').classList.toggle('hidden');
    else if(action==='open-game-database')location.assign('/soulslike/database/elden-ring-vins/');
    else if(action==='toggle-weapon-combobox'||action==='toggle-gear-combobox')openMenu(control.dataset.slot);
    else if(action==='clear-slot')choose(control.dataset.slot,null);
    else if(action==='equip-tab'){document.querySelectorAll('[id^="equip-panel-"]').forEach(panel=>panel.classList.toggle('hidden',panel.id!=='equip-panel-'+control.dataset.tab));document.querySelectorAll('[data-builder-action="equip-tab"]').forEach(button=>button.classList.toggle('active',button===control));}
    else if(action==='mobile-column')mobileColumn(control.dataset.column);
    else if(action==='save-build'){try{state.name=byId('build-name').value.slice(0,120);localStorage.setItem('questlog.erv.draft.v2',JSON.stringify(state));message('Vins draft saved on this device.');draftList();}catch{message('Browser storage is unavailable.');}}
    else if(action==='reset-build'){slots.forEach(slot=>state.slots[slot]='');state.stats={...seed.stats};state.class=seed.class||'';state.affinities={...seed.affinities};state.boss=seed.boss||'';paint();paintClasses();schedule();}
    else if(action==='open-weapon-analysis'||action==='open-boss-analysis'){byId('weapon-rank-panel').classList.remove('hidden');byId('weapon-rank-boss')?.focus();recalculate();}
    else if(action==='close-build-analysis')byId('weapon-rank-panel').classList.add('hidden');
    else if(action==='clear-boss-target'){state.boss='';byId('weapon-rank-boss').value='';schedule();}
    else if(action==='refresh-weapon-rankings')recalculate();
  });
  document.addEventListener('input',event=>{const input=event.target;
    if(input.dataset.builderInput==='stat'){const value=Number(input.value);if(Number.isInteger(value)&&value>=1&&value<=99){state.stats[input.dataset.stat]=value;schedule();}}
    else if(input.dataset.builderInput==='weapon-slot-search'||input.dataset.builderInput==='gear-slot-search')openMenu(input.dataset.slot,input.value);
    else if(input.id==='weapon-rank-boss'){const menu=byId('weapon-rank-boss-options');menu.replaceChildren();const q=input.value.toLocaleLowerCase();catalogs.bosses.filter(boss=>boss.name.toLocaleLowerCase().includes(q)).slice(0,60).forEach(boss=>{const button=node('button',boss.name,'block w-full rounded px-3 py-2 text-left text-xs text-neutral-200 hover:bg-teal-950');button.type='button';button.addEventListener('click',()=>{state.boss=boss.stable_id;input.value=boss.name;menu.classList.add('hidden');schedule();});menu.append(button);});menu.classList.remove('hidden');}
  });
  document.addEventListener('change',event=>{if(event.target.dataset.builderChange==='weapon-upgrade'){state.upgrades[event.target.dataset.slot]=Number(event.target.value);schedule();}
    else if(event.target.dataset.builderChange==='weapon-affinity'){const slot=event.target.dataset.slot;state.affinities[slot]=event.target.value;paintSlot(slot);schedule();}});
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'){closeMenus();return;}
    const input=event.target.closest('[data-builder-input="weapon-slot-search"],[data-builder-input="gear-slot-search"]');
    if(input&&event.key==='ArrowDown'){event.preventDefault();openMenu(input.dataset.slot,input.value);const menu=byId((weaponSlots.includes(input.dataset.slot)?'weapon':'gear')+'-options-'+input.dataset.slot);menu?.querySelector('[role="option"]')?.focus();}
    const option=event.target.closest('.sl-weapon-combobox-option');
    if(option&&['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();const options=[...option.parentElement.querySelectorAll('[role="option"]')];const index=options.indexOf(option);options[(index+(event.key==='ArrowDown'?1:-1)+options.length)%options.length]?.focus();}
  });
  Promise.all(Object.keys(catalogs).map(async category=>{const response=await fetch('/api/soulslike/vins/catalog/'+category+'/',{headers:{Accept:'application/json'}});if(!response.ok)throw Error('Vins '+category+' could not load.');const payload=await response.json();catalogs[category]=payload[category];catalogs[category].forEach(item=>items.set(item.stable_id,item));}))
    .then(()=>{ready=true;slots.forEach(slot=>{if(!choices(slot).some(item=>item.stable_id===state.slots[slot]))state.slots[slot]='';});paint();paintClasses();paintMagic();paintReferences();draftList();recalculate();})
    .catch(error=>message(error.message));
})();
