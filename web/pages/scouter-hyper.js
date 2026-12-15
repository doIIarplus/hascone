import { escapeHtml as esc } from '../ui.js';
import { clone, createOptimizerTab, fmt } from './scouter-optimizer.js';

const LOCK = '<svg class="sc-hyper-lock" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path fill="currentColor" d="M4 7V5a4 4 0 0 1 8 0v2h1v8H3V7zm2 0h4V5a2 2 0 0 0-4 0z"/></svg>';
const ARCHER_NOTE = 'Vicious Shot turns overcapped crit into crit damage, which this optimizer doesn’t value. Keep Critical Rate (around level 7–8 is typical).';

// Exported for tests.
export function effectText(stat,level){return level?`+${fmt(stat.values[level-1])}${stat.unit}`:'';}

// A typed level box: a whole number within the stat's in-game maximum. The app caps whole-number boxes
// at their max while typing (ui.js capWholeNumber), so this mainly rejects blanks, decimals and negatives.
export function parseLevel(raw,stat){
  const top=stat.values.length, text=String(raw??'').trim(), n=Number(text);
  if(text===''||!Number.isInteger(n)||n<0||n>top)return {error:`${stat.label} must be a whole number from 0 to ${top}`};
  return {level:n};
}

export function pointsUsed(levels,costs){
  return Object.values(levels).reduce((sum,level)=>sum+costs.slice(0,level).reduce((a,b)=>a+b,0),0);
}

// Saved settings, or a blank allocation with the class's default Keep.
export function initialSettings(data){
  const levels=Object.fromEntries(data.stats.map(s=>[s.key,0]));
  const saved=data.settings;
  if(!saved)return {levels,keep:[...data.keep],defense:'380',crit_rate:null};
  return {levels:{...levels,...saved.levels},keep:[...saved.keep],defense:saved.defense||'380',crit_rate:saved.crit_rate??null};
}

const canonical = s => JSON.stringify({levels:Object.keys(s.levels).sort().map(k=>[k,s.levels[k]]),keep:[...s.keep].sort(),defense:s.defense,crit_rate:s.crit_rate??null});
export function sameSettings(a,b){return canonical(a)===canonical(b);}

export function createHyper(view,callbacks) {
  let typed={}, critText='';
  const stats = () => tab.state.data.stats;
  const kept = key => tab.state.settings.keep.includes(key);
  const errors = () => stats().map(s=>parseLevel(typed[s.key],s).error).filter(Boolean).concat(critError()?[critError()]:[]);
  function critError(){
    if(kept('crit_rate')||critText.trim()==='')return '';
    const n=Number(critText);
    return Number.isFinite(n)&&n>=0&&n<=1000?'':'In-combat Critical Rate must be a number from 0 to 1000';
  }
  function row(stat){
    const key=stat.key, level=typed[key];
    const parsed=parseLevel(level,stat), lock=kept(key);
    return `<tr data-row="${esc(key)}" class="${lock?'sc-hyper-kept':''}">
      <td><input type="checkbox" data-keep="${esc(key)}" ${lock?'checked':''} aria-label="Keep ${esc(stat.label)}"></td>
      <th scope="row">${esc(stat.label)}</th>
      <td><input class="input" type="number" min="0" max="${stat.values.length}" step="1" inputmode="numeric" data-level="${esc(key)}" value="${esc(level)}" aria-label="${esc(stat.label)} current level" aria-invalid="${!!parsed.error}" ${parsed.error?`title="${esc(parsed.error)}"`:''}></td>
      <td data-effect="current">${esc(parsed.error?'':effectText(stat,parsed.level))}</td>
      <td class="sc-hyper-sug" data-suggested></td><td class="sc-hyper-sug" data-effect="suggested"></td></tr>`;
  }
  // The Suggested column, points and the crit box from the latest local result.
  function fill({data,result,busy},shown){
    const q=tab.q, current=errors().length?null:Object.fromEntries(stats().map(s=>[s.key,Number(typed[s.key])]));
    for(const stat of stats()){
      const tr=q(`[data-row="${stat.key}"]`), level=shown?.suggested.levels[stat.key];
      const from=Number(typed[stat.key]), moved=shown&&level!==from;
      tr.classList.toggle('sc-hyper-changed',!!moved);
      tr.querySelector('[data-suggested]').innerHTML=level==null?'<span class="sc-hyper-none">—</span>':`${kept(stat.key)?LOCK:''}<span class="${moved?level>from?'sc-gain':'sc-loss':''}">${level}</span>`;
      tr.querySelector('[data-effect="suggested"]').textContent=level==null?'':effectText(stat,level);
    }
    const budget=result?.budget;
    const of=used=>`${used.toLocaleString()}${budget!=null?` / ${budget.toLocaleString()}`:''}`;
    q('#sc-hyper-points-current').textContent=current?of(pointsUsed(current,data.costs)):'—';
    q('#sc-hyper-points-suggested').textContent=shown?of(shown.suggested.cost):'—';
    const scanned=result?.scanned_crit_rate;
    q('#sc-hyper-crit').placeholder=scanned!=null?fmt(scanned):'';
    q('#sc-hyper-crit').disabled=busy||kept('crit_rate');
    q('#sc-hyper-crit').setAttribute('aria-invalid',String(!!critError()));
    q('#sc-hyper-crit-reset').hidden=critText.trim()==='';
    q('#sc-hyper-crit-note').textContent=kept('crit_rate')?'Not used while Critical Rate is kept.':critText.trim()===''?(scanned!=null?`From your scan: ${fmt(scanned)}%`:'From your scan'):'Entered by you';
  }
  const tab=createOptimizerTab(view,{
    prefix:'sc-hyper', title:'Stat Optimizations', path:'hyper', runsKey:'hyper_runs',
    words:{subject:'hyper stats', name:'hyper stats', check:'hyper stat check', Check:'Hyper stat check', onScreen:'levels',
      layout:'allocation', beaten:'allocation', suggested:'suggested levels', invalid:'Fix the highlighted boxes'},
    hooks:{
      initial:data=>initialSettings(data),
      same:sameSettings,
      restore(saved){
        const settings={...clone(saved),crit_rate:saved.crit_rate??null};
        typed=Object.fromEntries(Object.entries(settings.levels).map(([k,v])=>[k,String(v)]));
        critText=settings.crit_rate==null?'':String(settings.crit_rate);
        return settings;
      },
      blocked:({data})=>data.blocked,
      options:()=>`<label for="sc-hyper-crit">In-combat Critical Rate<span class="sc-hyper-crit"><input class="input" id="sc-hyper-crit" type="number" min="0" max="1000" step="any" value="${esc(critText)}"><span>%</span><button class="btn btn-ghost btn-sm" id="sc-hyper-crit-reset" type="button">Use scan</button></span><small id="sc-hyper-crit-note"></small></label>`,
      intro:({data})=>`<p class="sub sc-note">Enter the levels of the hyper stat preset you scanned with, in the same order as the in-game window. Kept stats stay at their level. Critical Rate, when not kept, is set to the lowest level that keeps you at 100%.</p>
      ${data.archer?`<p class="sc-warning" role="note">${esc(ARCHER_NOTE)}</p>`:''}`,
      form:()=>`<div class="card sc-hyper-card"><table class="sc-hyper-table"><thead><tr><th scope="col">Keep</th><th scope="col">Stat</th><th scope="col">Current</th><th scope="col">Effect</th><th scope="col" class="sc-hyper-sug">Suggested</th><th scope="col" class="sc-hyper-sug">Effect</th></tr></thead>
        <tbody>${stats().map(row).join('')}</tbody>
        <tfoot><tr><td></td><th scope="row">Points</th><td colspan="2" id="sc-hyper-points-current"></td><td colspan="2" class="sc-hyper-sug" id="sc-hyper-points-suggested"></td></tr></tfoot></table></div>`,
      bind(){tab.q('#sc-hyper-crit-reset').onclick=()=>{critText='';tab.q('#sc-hyper-crit').value='';tab.changed();};},
      errors,
      commit({settings}){
        settings.levels=Object.fromEntries(stats().map(s=>[s.key,Number(typed[s.key])]));
        settings.crit_rate=critText.trim()===''?null:Number(critText);
      },
      fill,
    },
  },callbacks);
  view.addEventListener('input',e=>{
    const t=e.target;
    if(t.dataset.level){
      typed[t.dataset.level]=t.value;
      const stat=stats().find(s=>s.key===t.dataset.level), parsed=parseLevel(t.value,stat);
      t.setAttribute('aria-invalid',String(!!parsed.error));
      if(parsed.error)t.title=parsed.error;else t.removeAttribute('title');
      t.closest('tr').querySelector('[data-effect="current"]').textContent=parsed.error?'':effectText(stat,parsed.level);
      tab.changed();
    }else if(t.id==='sc-hyper-crit'){critText=t.value;tab.changed();}
  });
  view.addEventListener('change',e=>{
    const t=e.target;
    if(!t.dataset.keep)return;
    const key=t.dataset.keep, {settings}=tab.state;
    settings.keep=t.checked?[...new Set([...settings.keep,key])]:settings.keep.filter(k=>k!==key);
    t.closest('tr').classList.toggle('sc-hyper-kept',t.checked);
    tab.changed();
  });
  return {update:tab.update,setBusy:tab.setBusy,dispose:tab.dispose};
}
