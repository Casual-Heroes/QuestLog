/* Shared player-facing weapon filters. No credentials, storage or network calls. */
(() => {
  const labels={any:'Any innate status',none:'No innate status',bleed:'Innate Bleed',frost:'Innate Frost',poison:'Innate Poison',scarlet_rot:'Innate Scarlet Rot',sleep:'Innate Sleep',madness:'Innate Madness',death_blight:'Innate Death Blight'};
  const keys=['innate_status','usable_only','compatible_only','upgrade_path','max_weight'];
  function normalizeText(value) {
    return String(value ?? '')
      .normalize('NFKD')
      .replace(/[\u2018\u2019\u0060\u00b4]/g,"'")
      .replace(/[\u2010-\u2015\u2212]/g,'-')
      .replace(/\s+/g,' ')
      .trim()
      .toLocaleLowerCase();
  }
  function state(root) {
    return Object.fromEntries(keys.map(key=>{const input=root.querySelector(`[data-filter="${key}"]`);return [key,input?.type==='checkbox'?input.checked:input?.value || ''];}));
  }
  function matches(item,filters,context={}) {
    const statuses=item.innate_statuses || [];
    if(filters.innate_status && (!item.native_status_verified || (filters.innate_status==='any' ? !statuses.length : filters.innate_status==='none' ? statuses.length>0 : !statuses.includes(filters.innate_status))))return false;
    if(filters.upgrade_path && (filters.upgrade_path==='somber' ? Number(item.max_upgrade)!==10 : Number(item.max_upgrade)!==25))return false;
    if(filters.max_weight!=='' && Number.isFinite(Number(filters.max_weight)) && Number(item.weight)>Number(filters.max_weight))return false;
    if(filters.usable_only) {
      const names={str:'strength',dex:'dexterity',int:'intelligence',fai:'faith',arc:'arcane'};
      if(!context.stats || Object.entries(item.requirements || {}).some(([key,value])=>Number(value)>Number(context.stats[names[key] || key] || 1)))return false;
    }
    if(filters.compatible_only && context.affinity && context.affinity!=='best' && !(item.available_affinities || []).includes(context.affinity))return false;
    return true;
  }
  function bind(root,onChange=()=>{}) {
    if(!root)return null;
    root.querySelectorAll('[data-filter]').forEach(el=>{if(el.form){el.name=el.dataset.filter;if(el.type==='checkbox')el.value='1';}});
    const query=new URLSearchParams(location.search);
    keys.forEach(key=>{const el=root.querySelector(`[data-filter="${key}"]`);if(!el)return;const value=query.get(key);if(el.type==='checkbox'){if(value!==null)el.checked=value==='1';}else if(value!==null && (el.tagName!=='SELECT' || [...el.options].some(o=>o.value===value)))el.value=value;});
    const chips=document.getElementById(root.dataset.chips);
    const update=()=>{
      const values=state(root),active=keys.filter(key=>values[key]!=='' && values[key]!==false);
      root.querySelector('[data-filter-count]').textContent=active.length?` (${active.length})`:'';
      if(chips){chips.replaceChildren();active.forEach(key=>{const button=document.createElement('button');button.type='button';button.className='qlwf-chip';const title=key==='innate_status'?labels[values[key]]:key==='usable_only'?'Requirements met':key==='compatible_only'?'Supports selected affinity':key==='upgrade_path'?`${values[key]==='somber'?'Somber':'Standard'} upgrade`:`Weight ≤ ${values[key]}`;button.textContent=title+' ×';button.addEventListener('click',()=>{const el=root.querySelector(`[data-filter="${key}"]`);if(el.type==='checkbox')el.checked=false;else el.value='';update();});chips.append(button);});if(active.length){const clear=document.createElement('button');clear.type='button';clear.className='qlwf-chip';clear.textContent='Clear filters';clear.addEventListener('click',()=>{keys.forEach(key=>{const el=root.querySelector(`[data-filter="${key}"]`);if(el.type==='checkbox')el.checked=false;else el.value='';});update();});chips.append(clear);}}
      const url=new URL(location.href);keys.forEach(key=>{const value=values[key];if(value!=='' && value!==false)url.searchParams.set(key,value===true?'1':value);else url.searchParams.delete(key);});history.replaceState(null,'',url.pathname+url.search+url.hash);
      onChange(values);
    };
    root.addEventListener('change',update);
    update();
    return {getState:()=>state(root),refresh:update};
  }
  window.QuestLogWeaponFilters={matches,bind,state,normalizeText};
})();
