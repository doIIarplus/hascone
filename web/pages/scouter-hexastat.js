import { escapeHtml as esc } from '../ui.js';
import { clone, createOptimizerTab, fmt, signed } from './scouter-optimizer.js';

const ROMAN = ['I','II','III'];
const KINDS = ['main','additional','additional'];
const LINE_NAMES = ['Main','Additional','Additional'];

// Exported for tests.
export function lineValue(stat,kind,level,units){return level?Math.round(stat.per_unit*units[kind][level-1]*1e10)/1e10:0;}
export function effectText(stat,kind,level,units){return level&&stat?`+${fmt(lineValue(stat,kind,level,units))}${stat.unit}`:'';}

// A typed level box: a whole number from 0 to the line maximum. The app caps whole-number boxes at
// their max while typing (ui.js capWholeNumber), so this mainly rejects blanks, decimals and negatives.
export function parseLevel(raw,top){
  const text=String(raw??'').trim(), n=Number(text);
  if(text===''||!Number.isInteger(n)||n<0||n>top)return {error:`Levels must be whole numbers from 0 to ${top}`};
  return {level:n};
}

export const lines = core => [core.main,...core.additional];

// The "HEXA Stat cores completed" Scouter input from the live profile, or null when it isn't set.
export function completedCores(profile){
  const raw=profile?.values?.hexa?.hexaStat;
  const n=raw==null||raw===''?NaN:Number(raw);
  return Number.isInteger(n)?n:null;
}

// A new core: every line starts with no stat chosen, so any stat can be picked in any order.
export function blankCore(){
  return {main:{stat:null,level:0},additional:[{stat:null,level:0},{stat:null,level:0}]};
}

// Saved cores, else one blank core per completed HEXA Stat core (at least one).
export function initialSettings(data,completed){
  if(data.settings)return clone(data.settings);
  const cores=Array.from({length:Math.max(1,Math.min(completed||0,data.max_cores))},blankCore);
  return {cores,defense:'380'};
}

/*
 * The in-game rules, matching the server's checks. Any stat can be chosen on any line; a layout that
 * breaks a rule is reported here (and its lines flagged) instead of being prevented.
 *   - within a core the three stats differ
 *   - a stat can be the main line of only one core
 *   - a stat can be an additional line on at most `maxAdditional` cores
 * Returns {errors, lines}: messages, and the "core:line" refs of the lines involved.
 */
export function layoutProblems(cores,maxPoints,{maxAdditional=2,label=k=>k}={}){
  const errors=[], flagged=new Set();
  const flag=(refs,message)=>{errors.push(message);for(const r of refs)flagged.add(r);};
  cores.forEach((core,c)=>{
    const ls=lines(core), blank=ls.map((l,i)=>l.stat?null:`${c}:${i}`).filter(Boolean);
    if(blank.length)flag(blank,`Choose a stat for every line of HEXA Stat ${ROMAN[c]}`);
    const chosen=ls.map((l,i)=>[l.stat,`${c}:${i}`]).filter(([k])=>k);
    for(const key of new Set(chosen.map(([k])=>k))){
      const refs=chosen.filter(([k])=>k===key).map(([,r])=>r);
      if(refs.length>1)flag(refs,`HEXA Stat ${ROMAN[c]} uses ${label(key)} more than once`);
    }
    const points=ls.reduce((a,l)=>a+l.level,0);
    if(points>maxPoints)errors.push(`HEXA Stat ${ROMAN[c]} has ${points} points; the most is ${maxPoints}`);
  });
  const uses=(pick,limit,message)=>{
    const seen=new Map();
    cores.forEach((core,c)=>pick(core).forEach(([line,i])=>{if(line.stat)seen.set(line.stat,[...(seen.get(line.stat)||[]),`${c}:${i}`]);}));
    for(const [key,refs] of seen)if(refs.length>limit)flag(refs,message(label(key)));
  };
  uses(core=>[[core.main,0]],1,name=>`${name} is the main line of more than one core; a stat can be main on only one`);
  uses(core=>core.additional.map((l,i)=>[l,i+1]),maxAdditional,name=>`${name} is an additional line on more than ${maxAdditional} cores; the most is ${maxAdditional}`);
  return {errors,lines:flagged};
}
export const layoutErrors = (cores,maxPoints,options) => layoutProblems(cores,maxPoints,options).errors;

const canonical = s => JSON.stringify({cores:s.cores.map(c=>lines(c).map(l=>[l.stat,l.level])),defense:s.defense});
export function sameSettings(a,b){return canonical(a)===canonical(b);}

export function createHexaStat(view,callbacks) {
  let typed=[];
  const data = () => tab.state.data;
  const cores = () => tab.state.settings.cores;
  const stat = key => data().stats.find(s=>s.key===key);
  const label = key => stat(key)?.label||key;
  const problems = () => layoutProblems(cores(),data().max_points,{maxAdditional:data().max_additional_uses,label});
  const errors = () => {
    const bad=typed.flat().map(raw=>parseLevel(raw,data().max_level).error).filter(Boolean);
    return [...new Set(bad),...problems().errors];
  };

  function options(c,i){
    const line=lines(cores()[c])[i];
    return `<option value="" disabled ${line.stat?'':'selected'}>Choose a stat</option>`+data().stats.map(s=>`<option value="${esc(s.key)}" ${s.key===line.stat?'selected':''}>${esc(s.label)}</option>`).join('');
  }
  function coreCard(core,c){
    const {max_level:top,units}=data();
    const rows=lines(core).map((line,i)=>{
      const raw=typed[c][i], parsed=parseLevel(raw,top);
      return `<tr data-line="${c}:${i}"><th scope="row">${LINE_NAMES[i]}</th>
        <td><input class="input" type="number" min="0" max="${top}" step="1" inputmode="numeric" data-level="${c}:${i}" value="${esc(raw)}" aria-label="HEXA Stat ${ROMAN[c]} ${LINE_NAMES[i]} line level" aria-invalid="${!!parsed.error}"></td>
        <td><select class="input" data-stat="${c}:${i}" aria-label="HEXA Stat ${ROMAN[c]} ${LINE_NAMES[i]} line stat">${options(c,i)}</select></td>
        <td data-effect="current">${esc(parsed.error?'':effectText(stat(line.stat),KINDS[i],parsed.level,units))}</td>
        <td class="sc-hyper-sug" data-suggested></td><td class="sc-hyper-sug" data-effect="suggested"></td></tr>`;
    }).join('');
    return `<div class="card sc-hyper-card sc-hexa-core" data-core="${c}">
      <div class="sc-hexa-core-head"><img data-icon="hexa-stat-${c+1}.png" alt="" width="28" height="28" loading="lazy"><h3>HEXA Stat ${ROMAN[c]}</h3><span class="sub" data-points></span>${cores().length>1?`<button class="btn btn-ghost btn-sm" type="button" data-remove="${c}" aria-label="Remove HEXA Stat ${ROMAN[c]}">Remove</button>`:''}</div>
      <table class="sc-hyper-table sc-hexa-table"><thead><tr><th scope="col">Line</th><th scope="col">Level</th><th scope="col">Current stat</th><th scope="col">Effect</th><th scope="col" class="sc-hyper-sug">Suggested</th><th scope="col" class="sc-hyper-sug">Effect</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  // The Suggested columns, points and the completed-cores hint.
  function fill({profile},shown){
    const {max_level:top,max_points:most,units}=data(), q=tab.q;
    cores().forEach((core,c)=>{
      const card=q(`[data-core="${c}"]`);if(!card)return;
      const points=typed[c].reduce((a,raw)=>a+(parseLevel(raw,top).level??0),0);
      card.querySelector('[data-points]').textContent=`${points} / ${most} points`;
      lines(core).forEach((line,i)=>{
        const tr=card.querySelector(`[data-line="${c}:${i}"]`), sug=shown?lines(shown.suggested[c])[i]:null;
        const moved=sug&&sug.stat!==line.stat;
        tr.classList.toggle('sc-hyper-changed',!!moved);
        tr.querySelector('[data-suggested]').innerHTML=sug?`<span class="${moved?'sc-gain':''}">${esc(label(sug.stat))}</span>`:'<span class="sc-hyper-none">—</span>';
        tr.querySelector('[data-effect="suggested"]').textContent=sug?effectText(stat(sug.stat),KINDS[i],sug.level,units):'';
      });
    });
    // Lines that break a rule (or have no stat yet) are flagged where they are.
    const flagged=problems().lines;
    for(const sel of view.querySelectorAll('select[data-stat]'))sel.setAttribute('aria-invalid',String(flagged.has(sel.dataset.stat)));
    const hint=q('#sc-hexastat-count'), done=completedCores(profile), n=cores().length;
    if(hint){hint.hidden=done==null||done===n;hint.textContent=`Your Scouter inputs say ${done} HEXA Stat core${done===1?'':'s'} completed; ${n} ${n===1?'is':'are'} entered here.`;}
  }
  const tab=createOptimizerTab(view,{
    prefix:'sc-hexastat', title:'HEXA Stat', path:'hexa-stat', runsKey:'hexa_stat_runs',
    words:{subject:'HEXA Stat lines', name:'HEXA Stat', check:'HEXA Stat check', Check:'HEXA Stat check', onScreen:'cores',
      layout:'layout', beaten:'stat layout', suggested:'suggested stats', invalid:'Fix this first'},
    hooks:{
      initial:(fresh,{profile})=>initialSettings(fresh,completedCores(profile)),
      same:sameSettings,
      restore(saved){
        const settings=clone(saved);
        typed=settings.cores.map(c=>lines(c).map(l=>String(l.level)));
        return settings;
      },
      intro:({data:d})=>`<p class="sub sc-note">Enter the HEXA Stat cores you had when you scanned. Line levels stay as they are (only a reset changes them); the suggestion only moves stats between lines. In-game, every line of a core is a different stat, a stat can be the main line of only one core, and an additional line on at most two cores.</p>
      ${d.note?`<p class="sc-warning" role="note">${esc(d.note)}</p>`:''}<p class="sc-warning" id="sc-hexastat-count" role="note" hidden></p>`,
      form:({data:d})=>`<div id="sc-hexastat-cores">${cores().map(coreCard).join('')}</div>
      ${cores().length<d.max_cores?'<div class="sc-actions sc-hexa-add"><button class="btn" id="sc-hexastat-add" type="button">Add core</button></div>':''}`,
      bind(){
        const edited=()=>{tab.state.result=null;tab.render();tab.changed();};
        const add=tab.q('#sc-hexastat-add');
        if(add)add.onclick=()=>{cores().push(blankCore());typed.push(['0','0','0']);edited();};
        for(const b of view.querySelectorAll('[data-remove]'))b.onclick=()=>{const c=Number(b.dataset.remove);cores().splice(c,1);typed.splice(c,1);edited();};
      },
      errors,
      // A result for a different number of cores is never drawn into the form.
      fits:result=>result.suggested?.length===cores().length,
      fill,
    },
  },callbacks);
  const at = ref => ref.split(':').map(Number);
  const showEffect = (t,c,i) => {
    const line=lines(cores()[c])[i], parsed=parseLevel(typed[c][i],data().max_level);
    t.closest('tr').querySelector('[data-effect="current"]').textContent=parsed.error?'':effectText(stat(line.stat),KINDS[i],parsed.level,data().units);
  };
  view.addEventListener('input',e=>{
    const t=e.target;if(!t.dataset.level)return;
    const [c,i]=at(t.dataset.level), parsed=parseLevel(t.value,data().max_level);
    typed[c][i]=t.value;
    t.setAttribute('aria-invalid',String(!!parsed.error));
    if(!parsed.error)lines(cores()[c])[i].level=parsed.level;
    showEffect(t,c,i);
    tab.changed();
  });
  view.addEventListener('change',e=>{
    const t=e.target;if(!t.dataset.stat)return;
    const [c,i]=at(t.dataset.stat);
    lines(cores()[c])[i].stat=t.value;
    showEffect(t,c,i);
    tab.changed();
  });
  return {update:tab.update,setBusy:tab.setBusy,dispose:tab.dispose};
}
