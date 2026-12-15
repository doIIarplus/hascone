import { clone, escapeHtml as esc, parseWhole } from '../ui.js';
import { fmt } from '../format.js';
import { createOptimizerTab } from './scouter-optimizer.js';

const LOCK = '<svg class="sc-hyper-lock" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path fill="currentColor" d="M4 7V5a4 4 0 0 1 8 0v2h1v8H3V7zm2 0h4V5a2 2 0 0 0-4 0z"/></svg>';
const ARCHER_NOTE = 'Vicious Shot turns overcapped crit into crit damage, which this optimizer doesn’t value. Keep Critical Rate (around level 7–8 is typical).';
const LEGION_ARCHER_NOTE = 'Crit above 100% is valued as Vicious Shot crit damage. This is an estimate, measured on a Mercedes.';

// Exported for tests.
export function effectText(stat,level){return level?`+${fmt(stat.values[level-1])}${stat.unit}`:'';}

// A typed level box: a whole number within the stat's in-game maximum.
export function parseLevel(raw,stat){
  const top=stat.values.length;
  return parseWhole(raw,0,top,`${stat.label} must be a whole number from 0 to ${top}`);
}

export function legionEffect(stat,level){return level?`+${fmt(stat.per_point*level)}${stat.unit}`:'';}

export function parseLegion(raw,label,top,low=0){
  return parseWhole(raw,low,top,`Legion ${label} must be a whole number from ${low} to ${top}`);
}

// What is typed in the Legion card: {points, levels}, all text. No points yet shows an empty box.
export function legionText(legion){
  return {points:legion.points?String(legion.points):'',levels:Object.fromEntries(Object.entries(legion.levels).map(([k,v])=>[k,String(v)]))};
}

export function legionErrors(text,stats,maxPoints){
  return [parseLegion(text.points,'points',maxPoints,1),...stats.map(s=>parseLegion(text.levels[s.key],s.label,s.max))].map(r=>r.error).filter(Boolean);
}

// Points left to place, as in game: what the board in the boxes leaves of the total. Negative when it uses
// more than there are, null while a box has a problem.
export function pointsRemaining(text,stats,maxPoints){
  if(legionErrors(text,stats,maxPoints).length)return null;
  return Number(text.points)-stats.reduce((sum,s)=>sum+Number(text.levels[s.key]),0);
}

// The Legion settings to show for a restored check. One made without Legion turns it off and keeps the board
// entered so far (`current`, null when a character has just loaded).
export function restoreLegion(saved,current){
  return saved?.enabled||!current?clone(saved):{...clone(current),enabled:false,restore_keep:false};
}

// Switching Legion on frees Critical Rate, so it can be split; switching it off puts back a Keep it removed.
// `restore_keep` is saved with the board, so that also works after the app was closed.
export function switchLegion(settings,on){
  const had=settings.keep.includes('crit_rate'), others=settings.keep.filter(k=>k!=='crit_rate');
  const keep=on?others:had||settings.legion.restore_keep?[...others,'crit_rate']:others;
  return {...settings,keep,legion:{...settings.legion,enabled:on,restore_keep:on&&had}};
}

// The board to save: each box that holds a usable number, and what was saved before for one that doesn't.
export function legionBoard(text,stats,maxPoints,saved){
  const points=String(text.points??'').trim()===''?{level:0}:parseLegion(text.points,'points',maxPoints);
  return {points:points.level??saved.points,
    levels:Object.fromEntries(stats.map(s=>[s.key,parseLegion(text.levels[s.key],s.label,s.max).level??saved.levels[s.key]??0]))};
}

// The typed in-combat crit, or null for the scanned one. The box isn't checked while it isn't used, so it can
// hold something the server would refuse.
export function critSetting(text){
  const raw=String(text).trim(), n=Number(raw);
  return raw!==''&&Number.isFinite(n)&&n>=0&&n<=1000?n:null;
}

// The in-combat crit matters unless every source of Critical Rate stays put.
export function usesCrit({keep,legion}){
  return !keep.includes('crit_rate')||!!legion?.enabled&&!legion.lock.includes('crit_rate');
}

export function pointsUsed(levels,costs){
  return Object.values(levels).reduce((sum,level)=>sum+costs.slice(0,level).reduce((a,b)=>a+b,0),0);
}

// Saved settings, or a blank allocation with the class's default Keep. Legion starts off.
export function initialSettings(data){
  const levels=Object.fromEntries(data.stats.map(s=>[s.key,0]));
  const board=Object.fromEntries((data.legion_stats||[]).map(s=>[s.key,0]));
  const saved=data.settings, old=saved?.legion;
  const legion={enabled:!!old?.enabled,points:old?.points||0,levels:{...board,...old?.levels},lock:[...(old?.lock||[])],restore_keep:!!old?.restore_keep};
  if(!saved)return {levels,keep:[...data.keep],defense:'380',crit_rate:null,legion};
  return {levels:{...levels,...saved.levels},keep:[...saved.keep],defense:saved.defense||'380',crit_rate:saved.crit_rate??null,legion};
}

const sorted = levels => Object.keys(levels).sort().map(k=>[k,levels[k]]);
// With Legion off its contents change nothing, so they don't count.
const canonicalLegion = l => l?.enabled?{points:l.points,levels:sorted(l.levels),lock:[...l.lock].sort()}:null;
const canonical = s => JSON.stringify({levels:sorted(s.levels),keep:[...s.keep].sort(),defense:s.defense,crit_rate:s.crit_rate??null,legion:canonicalLegion(s.legion)});
export function sameSettings(a,b){return canonical(a)===canonical(b);}

function legionTile(stat,raw,locked,on){
  const {level,error}=parseLegion(raw,stat.label,stat.max), key=esc(stat.key), label=esc(stat.label);
  return `<div class="sc-legion-tile${level===stat.max?' is-max':''}${locked?' is-locked':''}" data-legion-tile="${key}">
    <div class="sc-legion-head"><span data-count>${error?'—':level} / ${stat.max}</span><button type="button" class="sc-legion-lock" data-legion-lock="${key}" aria-pressed="${!!locked}" aria-label="Lock ${label}" title="Lock ${label}">${LOCK}</button></div>
    <span class="sc-legion-name">${label}</span>
    <input class="input" type="number" min="0" max="${stat.max}" step="1" inputmode="numeric" data-legion="${key}" value="${esc(raw)}" aria-label="Legion ${label} current points" aria-invalid="${on&&!!error}" ${on&&error?`title="${esc(error)}"`:''}>
    <small data-effect="current">${error?'':esc(legionEffect(stat,level))}</small>
    <div class="sc-legion-sug"><span data-suggested></span><small data-effect="suggested"></small></div></div>`;
}

// Switched off, the board stays in view but can't be edited, and what is typed in it isn't judged.
export function legionCard(stats,text,lock,maxPoints,on=true){
  const invalid=on&&!!parseLegion(text.points,'points',maxPoints,1).error;
  return `<section class="card sc-legion-card${on?'':' is-off'}" aria-labelledby="sc-legion-title"><fieldset ${on?'':'disabled'}>
    <div class="sc-legion-top"><h3 id="sc-legion-title">Legion stats</h3><div class="sc-legion-points">Legion points<span id="sc-legion-remaining" title="Points remaining"></span>/<input class="input" id="sc-legion-points" aria-label="Total Legion points" type="number" min="1" max="${maxPoints}" step="1" inputmode="numeric" value="${esc(text.points)}" aria-invalid="${invalid}"></div></div>
    <div class="sc-legion-board">${stats.map(s=>legionTile(s,text.levels[s.key],lock.includes(s.key),on)).join('')}</div></fieldset></section>`;
}

export function createHyper(view,callbacks) {
  // legionTyped is null until a character's saved board has loaded.
  let typed={}, critText='', legionTyped=null;
  const stats = () => tab.state.data.stats;
  const kept = key => tab.state.settings.keep.includes(key);
  const legionStats = () => tab.state.data.legion_stats;
  const legionOn = () => tab.state.settings.legion.enabled;
  const legionTop = () => tab.state.data.legion_max_points;
  const errors = () => [...stats().map(s=>parseLevel(typed[s.key],s).error),critError(),...(legionOn()?legionErrors(legionTyped,legionStats(),legionTop()):[])].filter(Boolean);
  function critError(){
    const refused=critText.trim()!==''&&critSetting(critText)===null;
    return refused&&usesCrit(tab.state.settings)?'In-combat Critical Rate must be a number from 0 to 1000':'';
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
  function fillLegion(shown){
    const q=tab.q, suggested=shown?.suggested.legion;
    for(const stat of legionStats()){
      const tile=q(`[data-legion-tile="${stat.key}"]`), level=suggested?.levels[stat.key], from=Number(legionTyped.levels[stat.key]);
      const moved=level!=null&&level!==from;
      tile.classList.toggle('is-changed',moved);
      tile.querySelector('[data-suggested]').innerHTML=level==null?'<span class="sc-hyper-none">—</span>':`<span class="${moved?level>from?'sc-gain':'sc-loss':''}">${level}</span>`;
      tile.querySelector('[data-effect="suggested"]').textContent=level==null?'':legionEffect(stat,level);
    }
    const left=pointsRemaining(legionTyped,legionStats(),legionTop()), el=q('#sc-legion-remaining');
    el.textContent=left??'—';
    el.classList.toggle('sc-loss',left<0);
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
    fillLegion(shown);
    const budget=result?.budget, critUsed=usesCrit(tab.state.settings);
    const of=used=>`${used.toLocaleString()}${budget!=null?` / ${budget.toLocaleString()}`:''}`;
    q('#sc-hyper-points-current').textContent=current?of(pointsUsed(current,data.costs)):'—';
    q('#sc-hyper-points-suggested').textContent=shown?of(shown.suggested.cost):'—';
    const scanned=result?.scanned_crit_rate;
    q('#sc-hyper-crit').placeholder=scanned!=null?fmt(scanned):'';
    q('#sc-hyper-crit').disabled=busy||!critUsed;
    q('#sc-hyper-crit').setAttribute('aria-invalid',String(!!critError()));
    q('#sc-hyper-crit-reset').hidden=critText.trim()==='';
    q('#sc-hyper-crit-note').textContent=!critUsed?`Not used while Critical Rate is ${legionOn()?'kept and locked':'kept'}.`:critText.trim()===''?(scanned!=null?`From your scan: ${fmt(scanned)}%`:'From your scan'):'Entered by you';
  }
  const tab=createOptimizerTab(view,{
    prefix:'sc-hyper', title:'Stat Optimizations', path:'hyper', runsKey:'hyper_runs',
    words:{subject:'hyper stats', name:'hyper stats', check:'hyper stat check', Check:'Hyper stat check', onScreen:'levels',
      layout:'allocation', beaten:'allocation', suggested:'suggested levels', invalid:'Fix the highlighted boxes'},
    hooks:{
      initial(data){legionTyped=null;return initialSettings(data);},
      same:sameSettings,
      restore(saved,{settings:shown},exact){
        const legion=restoreLegion(saved.legion,!exact&&legionTyped&&shown.legion);
        const settings={...clone(saved),crit_rate:saved.crit_rate??null,legion};
        if(exact||!legionTyped||saved.legion?.enabled)legionTyped=legionText(legion);
        typed=Object.fromEntries(Object.entries(settings.levels).map(([k,v])=>[k,String(v)]));
        critText=settings.crit_rate==null?'':String(settings.crit_rate);
        return settings;
      },
      blocked:({data})=>data.blocked,
      options:()=>`<label for="sc-hyper-crit">In-combat Critical Rate<span class="sc-hyper-crit"><input class="input" id="sc-hyper-crit" type="number" min="0" max="1000" step="any" value="${esc(critText)}"><span>%</span><button class="btn btn-ghost btn-sm" id="sc-hyper-crit-reset" type="button">Use scan</button></span><small id="sc-hyper-crit-note"></small></label>
        <label class="sc-legion-switch" for="sc-legion-on"><input type="checkbox" role="switch" id="sc-legion-on" ${legionOn()?'checked':''}>Include Legion stats</label>`,
      intro:({data})=>`<p class="sub sc-note">Enter the levels of the hyper stat preset you scanned with, in the same order as the in-game window. Kept stats stay at their level. ${legionOn()?'Reaching 100% Critical Rate comes first, split between hyper stats and Legion.':'Critical Rate, when not kept, is set to the lowest level that keeps you at 100%.'}</p>
      ${legionOn()?'<p class="sub sc-note">Enter the Legion board you scanned with. Locked stats stay as they are. Buff Duration’s value is an average estimate, and real gains come in class-specific steps.</p>':''}
      ${data.archer?`<p class="sc-warning" role="note">${esc(legionOn()?LEGION_ARCHER_NOTE:ARCHER_NOTE)}</p>`:''}`,
      advice:()=>legionOn()?'This is an estimate. Verify with MapleScouter before you spend points.':'',
      form({data,settings}){
        const card=`<section class="card sc-hyper-card" aria-labelledby="sc-hyper-title"><h3 id="sc-hyper-title">Hyper stats</h3><table class="sc-hyper-table"><thead><tr><th scope="col">Keep</th><th scope="col">Stat</th><th scope="col">Current</th><th scope="col">Effect</th><th scope="col" class="sc-hyper-sug">Suggested</th><th scope="col" class="sc-hyper-sug">Effect</th></tr></thead>
        <tbody>${stats().map(row).join('')}</tbody>
        <tfoot><tr><td></td><th scope="row">Points</th><td colspan="2" id="sc-hyper-points-current"></td><td colspan="2" class="sc-hyper-sug" id="sc-hyper-points-suggested"></td></tr></tfoot></table></section>`;
        return `<div class="sc-legion-wrap"><div class="sc-legion-layout">${card}${legionCard(data.legion_stats,legionTyped,settings.legion.lock,data.legion_max_points,legionOn())}</div></div>`;
      },
      bind(){tab.q('#sc-hyper-crit-reset').onclick=()=>{critText='';tab.q('#sc-hyper-crit').value='';tab.changed();};},
      errors,
      commit({settings}){
        settings.levels=Object.fromEntries(stats().map(s=>[s.key,Number(typed[s.key])]));
        settings.crit_rate=critSetting(critText);
        Object.assign(settings.legion,legionBoard(legionTyped,legionStats(),legionTop(),settings.legion));
      },
      typed:()=>clone({typed,critText,legionTyped}),
      retype(boxes){({typed,critText,legionTyped}=boxes);},
      fill,
    },
  },callbacks);
  function mark(input,error){
    input.setAttribute('aria-invalid',String(!!error));
    if(error)input.title=error;else input.removeAttribute('title');
  }
  view.addEventListener('input',e=>{
    const t=e.target;
    if(t.dataset.level){
      typed[t.dataset.level]=t.value;
      const stat=stats().find(s=>s.key===t.dataset.level), parsed=parseLevel(t.value,stat);
      mark(t,parsed.error);
      t.closest('tr').querySelector('[data-effect="current"]').textContent=parsed.error?'':effectText(stat,parsed.level);
      tab.changed();
    }else if(t.id==='sc-hyper-crit'){critText=t.value;tab.changed();}
    else if(t.dataset.legion){
      const stat=legionStats().find(s=>s.key===t.dataset.legion), {level,error}=parseLegion(t.value,stat.label,stat.max), tile=t.closest('[data-legion-tile]');
      legionTyped.levels[stat.key]=t.value;
      mark(t,error);
      tile.classList.toggle('is-max',level===stat.max);
      tile.querySelector('[data-count]').textContent=`${error?'—':level} / ${stat.max}`;
      tile.querySelector('[data-effect="current"]').textContent=error?'':legionEffect(stat,level);
      tab.changed();
    }else if(t.id==='sc-legion-points'){legionTyped.points=t.value;mark(t,parseLegion(t.value,'points',legionTop(),1).error);tab.changed();}
  });
  view.addEventListener('click',e=>{
    const button=e.target.closest('[data-legion-lock]');
    if(!button)return;
    const key=button.dataset.legionLock, {legion}=tab.state.settings, locked=!legion.lock.includes(key);
    legion.lock=locked?[...legion.lock,key]:legion.lock.filter(k=>k!==key);
    button.setAttribute('aria-pressed',String(locked));
    button.closest('[data-legion-tile]').classList.toggle('is-locked',locked);
    tab.changed();
  });
  view.addEventListener('change',e=>{
    const t=e.target;
    if(t.id==='sc-legion-on'){
      tab.state.settings=switchLegion(tab.state.settings,t.checked);
      tab.render();tab.changed();
      tab.q('#sc-legion-on').focus();
      return;
    }
    if(!t.dataset.keep)return;
    const key=t.dataset.keep, {settings}=tab.state;
    if(key==='crit_rate')settings.legion.restore_keep=false;
    settings.keep=t.checked?[...new Set([...settings.keep,key])]:settings.keep.filter(k=>k!==key);
    t.closest('tr').classList.toggle('sc-hyper-kept',t.checked);
    tab.changed();
  });
  return {update:tab.update,setBusy:tab.setBusy,dispose:tab.dispose};
}
