import { confirmDelete, escapeHtml as esc, toast } from '../ui.js';
import { signed } from '../format.js';
import { baselineOptions, showRunResult } from './run-result.js';
import { buffs, champions, exclusiveBuffs, guildSkills, rings } from './scouter-fields.js';
import { buffTiles, hexaSkills, hexaTiles, hexaTitle, ringTiles } from './scouter-inputs.js';
import { createRunPicker, runOptions } from './saved-runs.js';

const clean = changes => Object.fromEntries(Object.entries(changes).filter(([,v])=>Number(v)!==0).sort(([a],[b])=>a.localeCompare(b)).map(([k,v])=>[k,String(Number(v))]));
const sameValue = (a,b) => typeof a==='boolean'||typeof b==='boolean' ? !!a===!!b : Number(a||0)===Number(b||0);
const sorted = o => Object.fromEntries(Object.entries(o).sort(([a],[b])=>a.localeCompare(b)));

// Character settings the Simulator can change, prefilled from the baseline's own inputs.
const NUMBERS = [['stat.level','Level',1,300],['stat.arcaneForce','Arcane Force',0,100000],['stat.authenticForce','Sacred Force',0,100000]];
export const isDemonAvenger = info => info.name==='Demon Avenger';
export function settingRows(saved, info={}) {
  const has = path => Object.hasOwn(saved||{},path);
  return [
    ...NUMBERS.filter(([p])=>has(p)).map(([path,label,min,max])=>({path,label,min,max,group:'Character'})),
    ...rings.filter(([k])=>has(`special.${k}`)).map(([k,label])=>({path:`special.${k}`,label:`${label} level`,min:0,max:6,group:'Character'})),
    ...hexaSkills(info).filter(([path])=>has(path)).map(([path,label])=>({path,label:`${label} level`,min:0,max:30,group:'HEXA'})),
    ...guildSkills.filter(([,,,i])=>has(`doping.nobless.${i}`)).map(([,label,,i])=>({path:`doping.nobless.${i}`,label,min:0,max:15,group:'Buffs'})),
    ...(has('doping.stat')?[{path:'doping.stat',label:'Stat potion amount',min:0,max:30,group:'Buffs'}]:[]),
    ...buffs.map(([k,label])=>isDemonAvenger(info)&&k==='legendHero'?['legendHp','Legendary HP Potion']:[k,label]).filter(([k])=>has(`doping.${k}`)).map(([k,label])=>({path:`doping.${k}`,label,check:true,group:'Buffs'})),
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
  let profile, baseline, changes={}, settings={}, auto=new Map(), key='', busy=false, filter='relevant';
  const picker=createRunPicker();
  const snapshot = () => ({changes:{...changes},settings:{...settings},auto:new Map(auto)});
  const put = own => {({changes,settings,auto}=own);};
  const q = s => view.querySelector(s);
  const label = f => f.label.replace('Other secondary stat',profile.class_info.sub2||'Other secondary stat')
    .replace('Secondary stat',profile.class_info.sub).replace('Main stat',profile.class_info.main);
  function pendingChanges() {
    const result=baseline?.simulations?.find(r=>r.id===picker.selected);
    return result && (JSON.stringify(clean(result.changes))!==JSON.stringify(clean(changes))
      || JSON.stringify(sorted(result.settings||{}))!==JSON.stringify(sorted(settings)));
  }
  const saved = () => baseline?.settings||{};
  const settable = () => settingRows(saved(),profile.class_info);
  const settingValue = path => Object.hasOwn(settings,path)?settings[path]:saved()[path];
  const settingLabel = path => settable().find(r=>r.path===path)?.label||path;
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
    return settable().filter(r=>r.group==='Character'&&!r.path.startsWith('special.')).map(r=>{
      const changed=Object.hasOwn(settings,r.path);
      return `<label class="${changed?'sc-sim-changed':''}" for="sc-set-${esc(r.path)}"><span>${esc(r.label)}<small data-was>${changed?`was ${esc(String(saved()[r.path]??0))}`:'total'}</small></span><input class="input" type="number" id="sc-set-${esc(r.path)}" data-sim-setting="${esc(r.path)}" min="${r.min}" max="${r.max}" step="1" value="${esc(settingValue(r.path)??'')}"></label>`;
    }).join('');
  }
  // Buffs, HEXA skills and ring levels: the Inputs tab's image tiles, in a right-hand column like that tab's sidebar.
  function settingsSideHtml() {
    const rows=settable();
    if(!rows.length)return '';
    const values=Object.fromEntries(rows.map(r=>[r.path,settingValue(r.path)]));
    // Only tiles for inputs this calculation saved: the server refuses any other setting.
    const options={attr:'sim-setting',prefix:'sc-set-',title:true,include:path=>Object.hasOwn(values,path),
      changed:path=>Object.hasOwn(settings,path),
      note:path=>Object.hasOwn(settings,path)?`saved ${saved()[path]===true?'on':saved()[path]===false?'off':saved()[path]??0}`:''};
    const info=profile.class_info;
    const section=(title,tiles)=>tiles.trim()?`<section class="sc-site-section sc-sim-section" data-group="${esc(title)}"><h3>${esc(title)}</h3><div class="sc-site-tiles">${tiles}</div></section>`:'';
    return `<aside class="sc-site-form sc-site-sidebar sc-sim-settings-side" aria-label="Buffs, HEXA skills and Oz rings">
      ${section('Buffs',buffTiles(values,isDemonAvenger(info),options))}${section(hexaTitle(info),hexaTiles(values,info,options))}${section('Oz rings',ringTiles(values,options))}
    </aside>`;
  }
  const simFields = () => profile.simulator_fields.filter(f=>!f.key.startsWith('ssubStat')||profile.class_info.sub2);
  // A saved run in words. Flags the page sets on its own (a guild skill's on/off) follow a listed setting, so they
  // are not named.
  function runText(r) {
    const fields=simFields(), shown=new Set(settable().map(row=>row.path));
    return [...Object.entries(r.changes).map(([k,v])=>`${label(fields.find(f=>f.key===k)||{label:k})} ${signed(v)}`),
      ...Object.entries(r.settings||{}).filter(([k])=>shown.has(k)).map(([k,v])=>`${settingLabel(k)} ${typeof v==='boolean'?(v?'on':'off'):`→ ${v}`}`)].join(', ')||'No changes';
  }
  function deleteRun() {
    const run=baseline?.simulations?.find(r=>r.id===picker.selected);if(!run||busy)return;
    // The calculation the dialog opened on, even if another one is picked meanwhile.
    const baselineId=baseline.id;
    confirmDelete({label:'Delete saved simulation',title:'Delete this simulation?',details:`${new Date(run.created).toLocaleString()} · ${runText(run)}`,
      text:`Its result is removed. Your calculation and other simulations stay${picker.borrowed?', and the changes you had before picking it come back':' and so do the changes on screen'}.`,
      done:'Simulation deleted.',remove:()=>onDeleteRun(baselineId,run.id)});
  }
  function render() {
    if(!baseline) {
      view.innerHTML='<div class="card empty">Calculate your character first, then use that saved result to simulate upgrades.</div>';
      return;
    }
    const fields=simFields();
    view.innerHTML=`<div class="sc-section-title"><h2>Simulator</h2></div>
      <div class="card sc-sim-form"><div class="sc-sim-toolbar"><label>Baseline calculation<select class="input" id="sc-sim-baseline">${baselineOptions(profile.history,baseline.id)}</select></label><div class="sc-saved"><label>Saved simulations<select class="input" id="sc-sim-history" aria-label="Saved simulation"></select></label><button class="btn sc-delete-snapshot" id="sc-sim-delete" type="button" aria-label="Delete saved simulation">Delete</button></div></div>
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
    view.oninput=e=>{if(!e.target.dataset.simField)return;changes[e.target.dataset.simField]=e.target.value;edited();};
    view.onchange=e=>{
      const path=e.target.dataset.simSetting;if(!path)return;
      if(e.target.type!=='checkbox'&&!e.target.checkValidity()){e.target.reportValidity();return;}
      const value=e.target.type==='checkbox'?e.target.checked:e.target.value===''?String(saved()[path]??''):String(Number(e.target.value));
      settings=changeSetting(settings,saved(),path,value,auto);
      refreshSettings();
      edited();
    };
    q('#sc-sim-delete').onclick=deleteRun;
    renderHistory();
    q('#sc-sim-history').onchange=e=>{
      const own=picker.choose(e.target.value,snapshot), run=baseline.simulations.find(r=>r.id===picker.selected);
      if(run)put({changes:{...run.changes},settings:{...(run.settings||{})},auto:new Map()});else if(own)put(own);
      render();
    };
    renderOutput();loadIcons();setBusy(busy);
  }
  function renderHistory() {
    const records=baseline.simulations||[], el=q('#sc-sim-history');
    el.innerHTML=runOptions(records,picker,pendingChanges(),r=>`${new Date(r.created).toLocaleTimeString()} · ${runText(r)}`,{choose:'Select a saved simulation',none:'No simulations yet'});
    el.disabled=busy||!records.length;
    q('#sc-sim-delete').hidden=!picker.selected;
  }
  function edited() {
    q('#sc-sim-message').textContent=pendingChanges()?'Changes not simulated yet.':'';
    renderHistory();
  }
  function renderOutput() {
    const result=baseline.simulations?.find(r=>r.id===picker.selected);
    if(!result){q('#sc-sim-output').innerHTML='<div class="card empty">Enter stat changes and press Simulate to compare FD, HEXA scores, and boss estimates.</div>';return;}
    showRunResult(q('#sc-sim-output'),result,{baseline,prefix:'sc-sim',filter,onFilter:value=>{filter=value;renderOutput();}});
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
    const switched=key!==nextKey;
    const own=picker.sync(records,{switched});key=nextKey;
    if(switched)put({changes:{},settings:{},auto:new Map()});else if(own)put(own);
    render();
  }
  function compareFD(value) {
    if(busy||!baseline)return;
    changes={finalDmg:value};settings={};auto=new Map();render();q('#sc-sim-run').click();
  }
  return {update,setBusy,compareFD};
}
