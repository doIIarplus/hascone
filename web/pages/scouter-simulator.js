import { escapeHtml as esc, toast } from '../ui.js';
import { renderBossPanels } from './scouter-bosses.js';
import { buffs, champions, exclusiveBuffs, guildSkills, rings } from './scouter-fields.js';
import { buffTiles, ringTiles } from './scouter-inputs.js';

const fmt = v => Number(v).toLocaleString(undefined,{maximumFractionDigits:3});
const signed = v => `${Number(v)>0?'+':''}${fmt(v)}`;
const clean = changes => Object.fromEntries(Object.entries(changes).filter(([,v])=>Number(v)!==0).sort(([a],[b])=>a.localeCompare(b)).map(([k,v])=>[k,String(Number(v))]));
const sameValue = (a,b) => typeof a==='boolean'||typeof b==='boolean' ? !!a===!!b : Number(a||0)===Number(b||0);
const sorted = o => Object.fromEntries(Object.entries(o).sort(([a],[b])=>a.localeCompare(b)));

// Character settings the Simulator can change, prefilled from the baseline's own inputs.
const NUMBERS = [['stat.level','Level',1,300],['stat.arcaneForce','Arcane Force',0,100000],['stat.authenticForce','Sacred Force',0,100000]];
export function settingRows(saved, demonAvenger=false) {
  const has = path => Object.hasOwn(saved||{},path);
  return [
    ...NUMBERS.filter(([p])=>has(p)).map(([path,label,min,max])=>({path,label,min,max,group:'Character'})),
    ...rings.filter(([k])=>has(`special.${k}`)).map(([k,label])=>({path:`special.${k}`,label:`${label} level`,min:0,max:6,group:'Character'})),
    ...guildSkills.filter(([,,,i])=>has(`doping.nobless.${i}`)).map(([,label,,i])=>({path:`doping.nobless.${i}`,label,min:0,max:15,group:'Buffs'})),
    ...(has('doping.stat')?[{path:'doping.stat',label:'Stat potion amount',min:0,max:30,group:'Buffs'}]:[]),
    ...buffs.map(([k,label])=>demonAvenger&&k==='legendHero'?['legendHp','Legendary HP Potion']:[k,label]).filter(([k])=>has(`doping.${k}`)).map(([k,label])=>({path:`doping.${k}`,label,check:true,group:'Buffs'})),
    ...champions.filter(([k])=>has(`doping.${k}`)).map(([k,label])=>({path:`doping.${k}`,label:`Legion Champion · ${label}`,min:0,max:5,group:'Buffs'})),
  ];
}
// Only values that differ from the baseline are kept. Turning on a buff turns off the ones it cannot stack
// with, as on the Inputs tab; `auto` (a Map) remembers each of those as {before, by}: the value it had (undefined when
// it was the saved one) and the buff that turned it off. Turning that buff off again restores only what it displaced,
// so two buffs that cannot stack never come back on together. A changed guild skill level turns its on/off flag on or
// off; back at the saved level, the flag is the saved one again.
export function changeSetting(settings, saved, path, value, auto=new Map()) {
  const next={...settings,[path]:value};
  auto.delete(path);
  const effective=key=>Object.hasOwn(next,key)?next[key]:saved[key];
  const group=path.startsWith('doping.')&&exclusiveBuffs.find(keys=>keys.includes(path.slice(7)));
  for(const key of (group||[]).map(k=>`doping.${k}`).filter(k=>k!==path&&Object.hasOwn(saved,k))){
    if(value===true&&effective(key)){auto.set(key,{before:Object.hasOwn(next,key)?next[key]:undefined,by:path});next[key]=false;}
    else if(value===false&&auto.get(key)?.by===path){const {before}=auto.get(key);if(before===undefined)delete next[key];else next[key]=before;auto.delete(key);}
  }
  const guild=guildSkills.find(([,,,index])=>path===`doping.nobless.${index}`);
  const flag=guild&&`doping.${guild[0]}`;
  if(flag&&Object.hasOwn(saved,flag)){if(sameValue(value,saved[path]))delete next[flag];else next[flag]=Number(value)>0;}
  for(const key of Object.keys(next))if(sameValue(next[key],saved[key]))delete next[key];
  // A buff turned off this way stays remembered while it is off; once something turns it on, there is nothing to restore.
  for(const key of [...auto.keys()])if(effective(key))auto.delete(key);
  return next;
}

export function createSimulator(view, {onRun,onBaseline,onDeleteRun,loadIcons}) {
  let profile, baseline, changes={}, settings={}, auto=new Map(), key='', selected='', count=0, busy=false, filter='relevant';
  const q = s => view.querySelector(s);
  const label = f => f.label.replace('Other secondary stat',profile.class_info.sub2||'Other secondary stat')
    .replace('Secondary stat',profile.class_info.sub).replace('Main stat',profile.class_info.main);
  function pendingChanges() {
    const result=baseline?.simulations?.find(r=>r.id===selected);
    return result && (JSON.stringify(clean(result.changes))!==JSON.stringify(clean(changes))
      || JSON.stringify(sorted(result.settings||{}))!==JSON.stringify(sorted(settings)));
  }
  const saved = () => baseline?.settings||{};
  const da = () => profile.class_info.name==='Demon Avenger';
  const settingValue = path => Object.hasOwn(settings,path)?settings[path]:saved()[path];
  const settingLabel = path => settingRows(saved(),da()).find(r=>r.path===path)?.label||path;
  // Update the controls in place: re-rendering them would drop the focus Tab just moved to the next box.
  function refreshSettings() {
    for(const el of view.querySelectorAll('[data-sim-setting]')){
      const path=el.dataset.simSetting, value=settingValue(path), changed=Object.hasOwn(settings,path), label=el.closest('label');
      if(el.type==='checkbox')el.checked=!!value;else if(el.value!==String(value??''))el.value=value??'';
      const tile=el.closest('.sc-site-tile');
      if(tile){
        const tip=`${tile.querySelector('[aria-label]').getAttribute('aria-label')}${changed?` · saved ${saved()[path]===true?'on':saved()[path]===false?'off':saved()[path]??0}`:''}`;
        tile.classList.toggle('is-on',el.type==='checkbox'?el.checked:Number(el.value)>0);
        tile.classList.toggle('sc-sim-changed',changed);tile.title=tip;tile.dataset.scTooltip=tip;
        continue;
      }
      label?.classList.toggle('sc-sim-changed',changed);
      const was=label?.querySelector('[data-was]');if(was)was.textContent=changed?`was ${saved()[path]??0}`:'total';
    }
  }
  // Level and Arcane/Sacred Force are absolute values, not changes: their small label says "total", or the saved
  // value once changed.
  function settingFieldsHtml() {
    return settingRows(saved(),da()).filter(r=>r.group==='Character'&&!r.path.startsWith('special.')).map(r=>{
      const changed=Object.hasOwn(settings,r.path);
      return `<label class="${changed?'sc-sim-changed':''}" for="sc-set-${esc(r.path)}"><span>${esc(r.label)}<small data-was>${changed?`was ${esc(String(saved()[r.path]??0))}`:'total'}</small></span><input class="input" type="number" id="sc-set-${esc(r.path)}" data-sim-setting="${esc(r.path)}" min="${r.min}" max="${r.max}" step="1" value="${esc(settingValue(r.path)??'')}"></label>`;
    }).join('');
  }
  // Buffs and ring levels: the Inputs tab's image tiles, in a right-hand column like that tab's sidebar.
  function settingsSideHtml() {
    const rows=settingRows(saved(),da());
    if(!rows.length)return '';
    const values=Object.fromEntries(rows.map(r=>[r.path,settingValue(r.path)]));
    // Only tiles for inputs this calculation saved: the server refuses any other setting.
    const options={attr:'sim-setting',prefix:'sc-set-',title:true,include:path=>Object.hasOwn(values,path),
      changed:path=>Object.hasOwn(settings,path),
      note:path=>Object.hasOwn(settings,path)?`saved ${saved()[path]===true?'on':saved()[path]===false?'off':saved()[path]??0}`:''};
    return `<aside class="sc-site-form sc-site-sidebar sc-sim-settings-side" aria-label="Buffs and Oz rings">
      <section class="sc-site-section sc-sim-section" data-group="Buffs"><h3>Buffs</h3><div class="sc-site-tiles">${buffTiles(values,da(),options)}</div></section>
      ${rows.some(r=>r.path.startsWith('special.'))?`<section class="sc-site-section sc-sim-section"><h3>Oz rings</h3><div class="sc-site-tiles">${ringTiles(values,options)}</div></section>`:''}
    </aside>`;
  }
  const simFields = () => profile.simulator_fields.filter(f=>!f.key.startsWith('ssubStat')||profile.class_info.sub2);
  // A saved run in words. Flags the page sets on its own (a guild skill's on/off) follow a listed setting, so they
  // are not named.
  function runText(r) {
    const fields=simFields(), shown=new Set(settingRows(saved(),da()).map(row=>row.path));
    return [...Object.entries(r.changes).map(([k,v])=>`${label(fields.find(f=>f.key===k)||{label:k})} ${signed(v)}`),
      ...Object.entries(r.settings||{}).filter(([k])=>shown.has(k)).map(([k,v])=>`${settingLabel(k)} ${typeof v==='boolean'?(v?'on':'off'):`→ ${v}`}`)].join(', ')||'No changes';
  }
  function confirmDelete() {
    const run=baseline?.simulations?.find(r=>r.id===selected);if(!run||busy)return;
    // The calculation the dialog opened on, even if another one is picked meanwhile.
    const baselineId=baseline.id;
    const dialog=document.createElement('dialog');dialog.className='delete-character-dialog';
    dialog.setAttribute('aria-label','Delete saved simulation');
    dialog.innerHTML=`<h2>Delete this simulation?</h2><p>${esc(new Date(run.created).toLocaleString())} · ${esc(runText(run))}</p><p class="sub">Its result is removed. Your calculation, other simulations and the changes on screen stay. This cannot be undone.</p><p class="warn" role="alert"></p><footer><button class="btn" data-cancel autofocus>Cancel</button><button class="btn delete-confirm">Delete</button></footer>`;
    document.body.append(dialog);dialog.showModal();
    dialog.addEventListener('close',()=>dialog.remove(),{once:true});
    dialog.querySelector('[data-cancel]').onclick=()=>dialog.close();
    dialog.querySelector('.delete-confirm').onclick=async e=>{
      const button=e.currentTarget;button.disabled=true;button.textContent='Deleting…';
      try{await onDeleteRun(baselineId,run.id);dialog.close();toast('Simulation deleted.');}
      catch(error){dialog.querySelector('[role="alert"]').textContent=error.message;button.disabled=false;button.textContent='Delete';}
    };
  }
  function render() {
    if(!baseline) {
      view.innerHTML='<div class="card empty">Calculate your character first, then use that saved result to simulate upgrades.</div>';
      return;
    }
    const fields=simFields();
    view.innerHTML=`<div class="sc-section-title"><h2>Simulator</h2></div>
      <div class="card sc-sim-form"><div class="sc-sim-toolbar"><label>Baseline calculation<select class="input" id="sc-sim-baseline">${[...profile.history].reverse().map(r=>`<option value="${esc(r.id)}" ${r.id===baseline.id?'selected':''}>${esc(new Date(r.created).toLocaleString())} · HEXA ${fmt(r.damage?.calculatedData?.boss380_hexaStat)}</option>`).join('')}</select></label><div class="sc-saved"><label>Saved simulations<select class="input" id="sc-sim-history" aria-label="Saved simulation"></select></label><button class="btn sc-delete-snapshot" id="sc-sim-delete" type="button" aria-label="Delete saved simulation">Delete</button></div></div>
      <div class="sc-sim-subbar"><p class="sub sc-note">Add or subtract stats from this saved baseline. +10 attack % adds 10 percentage points. Additional IED combines as an IED source. Final damage is a relative multiplier.</p><div class="sc-actions"><button class="btn btn-ghost" id="sc-sim-reset">Reset changes</button><button class="btn btn-primary" id="sc-sim-run">Simulate</button></div></div></div>
      <div class="card sc-sim-form sc-sim-changes"><h3>Stat changes</h3><div class="sc-sim-fd"><label for="sc-sim-finalDmg">Custom final damage <small>Relative gain or loss (%)</small></label><input class="input" type="number" id="sc-sim-finalDmg" data-sim-field="finalDmg" min="-99.99" max="75" step="0.01" placeholder="e.g. 3" value="${esc(changes.finalDmg??'')}"><button class="btn" id="sc-sim-fd-only">Compare FD only</button><small>Simulate combines all fields; this button uses only the FD value.</small></div>
      <div class="sc-sim-layout">${['Damage','Stats','Other'].map(group=>`<fieldset data-sim-group="${group}"><legend>${group}</legend><div class="sc-sim-fields">${fields.filter(f=>f.group===group&&f.key!=='finalDmg').map(f=>`<label for="sc-sim-${f.key}"><span>${esc(label(f))}<small>${esc(f.unit)}</small></span><input class="input" type="number" id="sc-sim-${f.key}" data-sim-field="${f.key}" min="${f.min}" max="${f.max}" step="${f.step}" placeholder="0" value="${esc(changes[f.key]??'')}"></label>`).join('')}${group==='Other'?settingFieldsHtml():''}</div></fieldset>`).join('')}
      ${settingsSideHtml()}</div>
      <p class="sub sc-note" id="sc-sim-message" role="status"></p></div>
      <div class="sc-section-title"><h2>Comparison</h2></div><div id="sc-sim-output"></div>`;
    q('#sc-sim-baseline').onchange=e=>onBaseline(e.target.value);
    q('#sc-sim-fd-only').onclick=()=>{const input=q('#sc-sim-finalDmg');if(!input.checkValidity()){input.reportValidity();return;}compareFD(input.value||'0');};
    q('#sc-sim-reset').onclick=()=>{changes={};settings={};auto=new Map();render();};
    q('#sc-sim-run').onclick=async()=>{
      if(busy)return;
      const invalid=[...view.querySelectorAll('[data-sim-field],[data-sim-setting]')].find(i=>!i.checkValidity());
      if(invalid){invalid.reportValidity();return;}
      setBusy(true);
      try {await onRun(baseline.id,clean(changes),settings);}
      catch(e){setBusy(false);q('#sc-sim-message').textContent=e.message;toast(e.message,'danger');}
    };
    view.oninput=e=>{if(!e.target.dataset.simField)return;changes[e.target.dataset.simField]=e.target.value;q('#sc-sim-message').textContent=pendingChanges()?'Changes not simulated yet.':'';};
    view.onchange=e=>{
      const path=e.target.dataset.simSetting;if(!path)return;
      if(e.target.type!=='checkbox'&&!e.target.checkValidity()){e.target.reportValidity();return;}
      const value=e.target.type==='checkbox'?e.target.checked:e.target.value===''?String(saved()[path]??''):String(Number(e.target.value));
      settings=changeSetting(settings,saved(),path,value,auto);
      refreshSettings();
      q('#sc-sim-message').textContent=pendingChanges()?'Changes not simulated yet.':'';
    };
    const records=[...(baseline.simulations||[])].reverse();
    q('#sc-sim-delete').onclick=confirmDelete;
    q('#sc-sim-delete').hidden=!records.some(r=>r.id===selected);
    q('#sc-sim-history').innerHTML=records.length?records.map(r=>`<option value="${esc(r.id)}" ${r.id===selected?'selected':''}>${esc(new Date(r.created).toLocaleTimeString())} · ${esc(runText(r))}</option>`).join(''):'<option>No simulations yet</option>';
    q('#sc-sim-history').disabled=!records.length;
    q('#sc-sim-history').onchange=e=>{selected=e.target.value;const run=baseline.simulations.find(r=>r.id===selected);changes={...run.changes};settings={...(run.settings||{})};auto=new Map();render();};
    renderOutput();loadIcons();setBusy(busy);
  }
  function renderOutput() {
    const result=baseline.simulations?.find(r=>r.id===selected);
    if(!result){q('#sc-sim-output').innerHTML='<div class="card empty">Enter stat changes and press Simulate to compare FD, HEXA scores, and boss estimates.</div>';return;}
    q('#sc-sim-output').innerHTML=`<div class="sc-sim-score-grid">${['380','300'].map(d=>{const s=result.scores[d];return `<div class="card sc-sim-score"><span>Boss ${d} DEF</span><strong class="${s.fd_percent<0?'sc-loss':'sc-gain'}">${signed(s.fd_percent)}% FD</strong><div><span>HEXA</span><b>${fmt(s.before)} → ${fmt(s.after)}</b><small>${signed(s.after-s.before)}</small></div></div>`;}).join('')}</div>
    ${renderBossPanels(result.boss_cuts,filter,baseline.boss_cuts,'sc-sim')}`;
    const picker=q('#sc-sim-boss-filter');if(picker)picker.onchange=e=>{filter=e.target.value;renderOutput();q('#sc-sim-boss-filter')?.focus();};
    loadIcons();
    q('#sc-sim-message').textContent=pendingChanges()?'Changes not simulated yet.':'Saved comparison · your saved character inputs are unchanged.';
  }
  function setBusy(value) {
    busy=value;
    for(const el of view.querySelectorAll('input,button,#sc-sim-baseline'))el.disabled=busy;
    // Like the saved checks: no switching to another simulation while one runs.
    const history=q('#sc-sim-history');if(history)history.disabled=busy||!(baseline?.simulations||[]).length;
    if(busy&&q('#sc-sim-message'))q('#sc-sim-message').textContent='Calculating with MapleScouter…';
  }
  function update(p,id) {
    profile=p;baseline=p.history.find(r=>r.id===id);
    const nextKey=`${p.character.id}:${id}`, records=baseline?.simulations||[];
    if(key!==nextKey){key=nextKey;changes={...(records.at(-1)?.changes||{})};settings={...(records.at(-1)?.settings||{})};auto=new Map();selected=records.at(-1)?.id||'';count=records.length;}
    else if(records.length!==count){selected=records.at(-1)?.id||'';count=records.length;}
    render();
  }
  function compareFD(value) {
    if(busy||!baseline)return;
    changes={finalDmg:value};settings={};auto=new Map();render();q('#sc-sim-run').click();
  }
  return {update,setBusy,compareFD};
}
