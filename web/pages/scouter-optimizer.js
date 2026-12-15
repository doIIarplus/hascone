import { api } from '../api.js';
import { clone, confirmDelete, escapeHtml as esc, toast } from '../ui.js';
import { signed } from '../format.js';
import { baselineOptions, showRunResult } from './run-result.js';

/*
 * The shared shell of a no-network optimizer tab (Hyper stats, HEXA Stat): baseline and saved-check
 * pickers, defense choice, debounced local previews, the suggestion summary, Verify, the saved
 * MapleScouter checks and their deletion. The tab supplies its form through `hooks`:
 *   initial(data,state)      settings to start from          restore(saved,state) → settings
 *   form(state)              the tab's own form HTML         intro(state)         notes under the options
 *   options(state)?          extra controls by the defense   bind(state)?         wire controls after render
 *   errors(state)            problems that block a preview   commit(state)?       typed values → settings
 *   fill(state,shown)        draw the suggestion into the form; shown is the usable result or null
 *   fits(result,state)?      whether a result still matches the form (default: yes)
 *   blocked(state)?          a message that replaces the whole tab
 * `words` holds the tab's nouns; see the Hyper and HEXA Stat tabs.
 */
export function createOptimizerTab(view,{prefix:P,title,path,runsKey,words,hooks},{onRun,onBaseline,onDeleteRun,loadIcons}){
  const state={profile:null,baseline:null,data:null,settings:null,result:null,previewing:false,busy:false};
  let loading='', selected='', count=0, timer=0, serial=0, filter='relevant', runKey='', viewKey='', failure='';
  const q = s => view.querySelector(s);
  const characterId = () => state.profile.character.id;
  const endpoint = () => `/api/scouter/characters/${encodeURIComponent(characterId())}`;
  const runs = () => [...(state.baseline?.[runsKey]||[])];
  const errors = () => hooks.errors(state);
  const runLabel = r => {const d=r.settings.defense, s=r.scores?.[d];return `${new Date(r.created).toLocaleTimeString()} · ${s?`${signed(s.fd_percent)}% FD at ${d} DEF`:'Saved check'}`;};
  const pendingChanges = () => {const run=runs().find(r=>r.id===selected);return !run||!hooks.same(run.settings,state.settings);};

  function render(){
    const {baseline,data,profile,settings}=state;
    if(!baseline){view.innerHTML=`<div class="card empty">Calculate your character first, then use that saved result to optimize your ${words.subject}.</div>`;return;}
    if(!data){view.innerHTML=`<div class="card empty">${loading==='error'?`Could not load ${words.name}.`:`Loading ${words.name}…`}</div>`;return;}
    const blocked=hooks.blocked?.(state);
    if(blocked){view.innerHTML=`<div class="sc-section-title"><h2>${title}</h2></div><div class="card sc-swap-blocked" role="note">${esc(blocked)}</div>`;return;}
    view.innerHTML=`<div class="sc-section-title"><h2>${title}</h2></div>
      <div class="card sc-sim-form"><div class="sc-sim-toolbar"><label>Baseline calculation<select class="input" id="${P}-baseline">${baselineOptions(profile.history,baseline.id)}</select></label><div class="sc-saved"><label>Saved checks<select class="input" id="${P}-history" aria-label="Saved ${words.check}"></select></label><button class="btn sc-delete-snapshot" id="${P}-delete" type="button" aria-label="Delete saved ${words.check}">Delete</button></div></div>
      <div class="sc-hyper-options"><fieldset class="sc-hyper-defense"><legend>Optimize for</legend><div>${['380','300'].map(d=>`<label><input type="radio" name="${P}-defense" value="${d}" ${settings.defense===d?'checked':''}>${d} DEF</label>`).join('')}</div></fieldset>${hooks.options?.(state)||''}</div>
      ${hooks.intro(state)}</div>
      ${hooks.form(state)}
      <div class="card sc-swap-summary" id="${P}-summary"></div>
      <div class="sc-section-title"><h2>MapleScouter check</h2></div><div id="${P}-output"></div>`;
    q(`#${P}-baseline`).onchange=e=>onBaseline(e.target.value);
    q(`#${P}-history`).onchange=e=>{selected=e.target.value;const run=runs().find(r=>r.id===selected);if(run)restore(run.settings);};
    q(`#${P}-delete`).onclick=deleteRun;
    hooks.bind?.(state);
    loadIcons();renderHistory();renderSuggestion();renderOutput();setBusy(state.busy);
  }
  function restore(saved){
    state.settings=hooks.restore(saved,state);
    state.result=null;render();
    // A layout with problems (blank lines, broken rules) is never sent: the server would only refuse it.
    if(!errors().length)schedule(0);
  }
  // Fill the form's suggestion and the summary from the latest local result.
  function renderSuggestion(){
    if(!q(`#${P}-summary`))return;
    const {result,settings}=state, invalid=errors();
    const usable=!invalid.length&&result&&!result.blockers.length;
    // While a preview runs the last result is for older settings, so it isn't drawn against the form.
    hooks.fill(state,usable&&!state.previewing&&(hooks.fits?.(result,state)??true)?result:null);
    const d=settings.defense, other=d==='380'?'300':'380';
    let body;
    if(invalid.length)body=`<div class="sc-loss" role="alert"><p>${words.invalid}:</p><ul>${invalid.map(e=>`<li>${esc(e)}.</li>`).join('')}</ul></div>`;
    else if(failure&&!state.previewing)body=`<p class="sc-loss" role="alert">${esc(failure)}</p>`;
    else if(!result||state.previewing)body=`<p class="sub">${state.previewing?`Finding the best ${words.layout}…`:''}</p>`;
    else if(result.blockers.length)body=result.blockers.map(b=>`<p class="sc-loss" role="alert">${esc(b)}</p>`).join('');
    else if(result.already_optimized)body=`<p class="sc-swap-grand"><strong>Already optimized</strong> · no other ${words.beaten} gains enough FD to measure at ${d} DEF.</p>`;
    else body=`<p class="sc-swap-grand">Local estimate: <strong class="sc-gain">${signed(result.fd_percent[d])}% FD</strong> at ${d} DEF <span class="sub">· ${signed(result.fd_percent[other])}% at ${other} DEF</span></p>
      <p class="sub">From your saved calculation’s stat efficiencies. Verify runs one MapleScouter calculation with the ${words.suggested}.</p>`;
    // While the form has problems Verify stays in view, disabled, so it's clear what unlocks it.
    const verify=invalid.length||usable&&!result.already_optimized;
    q(`#${P}-summary`).innerHTML=`<h3>Suggestion</h3>${body}${(!invalid.length&&!state.previewing&&result?.warnings||[]).map(w=>`<p class="sc-warning">${esc(w)}</p>`).join('')}
      <div class="sc-actions">${verify?`<button class="btn btn-primary" id="${P}-run" ${invalid.length?'title="Fix the problems above to verify"':''}>Verify with MapleScouter</button>`:''}<span class="sub" id="${P}-message" role="status" aria-live="polite"></span></div>`;
    q(`#${P}-run`)?.addEventListener('click',run);
    setBusy(state.busy);
  }
  function message(){
    const el=q(`#${P}-message`);if(!el)return;
    el.textContent=state.busy?'Checking with MapleScouter…':runs().length&&pendingChanges()?'Changes not verified yet.':'';
  }
  function renderOutput(){
    const host=q(`#${P}-output`);if(!host)return;
    const run=runs().find(r=>r.id===selected);
    if(!run){host.innerHTML='<div class="card empty">Verify a suggestion to see MapleScouter’s final damage difference and boss estimates.</div>';return;}
    showRunResult(host,run,{baseline:state.baseline,prefix:P,filter,onFilter:value=>{filter=value;renderOutput();},
      note({settings:{defense:d},scores}){return scores[d].fd_percent>0?'':`<p class="sc-warning" role="note">MapleScouter didn’t confirm a gain at ${d} DEF · keep your current ${words.layout}.</p>`;}});
    loadIcons();
  }
  function renderHistory(){
    const el=q(`#${P}-history`);if(!el)return;
    const records=runs().reverse();
    el.innerHTML=records.length?records.map(r=>`<option value="${esc(r.id)}" ${r.id===selected?'selected':''}>${esc(runLabel(r))}</option>`).join(''):'<option>No checks yet</option>';
    el.disabled=state.busy||!records.length;
    const remove=q(`#${P}-delete`);if(remove){remove.hidden=!records.some(r=>r.id===selected);remove.disabled=state.busy;}
  }
  function deleteRun(){
    const run=runs().find(r=>r.id===selected);if(!run||state.busy)return;
    // The calculation the dialog opened on, even if another one is picked meanwhile.
    const baselineId=state.baseline.id;
    confirmDelete({label:`Delete saved ${words.check}`,title:`Delete this ${words.check}?`,details:new Date(run.created).toLocaleString(),
      text:`Its result is removed. Your calculation, other checks and the ${words.onScreen} on screen stay.`,
      done:`${words.Check} deleted.`,remove:()=>onDeleteRun(baselineId,run.id)});
  }
  // Valid edits become the settings, previewed (and saved per character) by the next suggestion request.
  function changed(){
    if(!errors().length){hooks.commit?.(state);schedule();}
    else{clearTimeout(timer);serial++;state.previewing=false;}
    renderSuggestion();
  }
  // Every edit bumps serial at once, so a request still in flight for the old settings is ignored.
  function schedule(delay=200){
    clearTimeout(timer);state.previewing=true;
    const mine=++serial;
    timer=setTimeout(async()=>{
      if(!state.baseline){state.previewing=false;return;}
      const target=characterId(), base=state.baseline.id;
      try{
        const fresh=await api.post(`${endpoint()}/${path}/optimize`,{result_id:base,settings:clone(state.settings)});
        if(mine!==serial||target!==characterId()||base!==state.baseline?.id)return;
        state.result=fresh;failure='';state.previewing=false;renderSuggestion();
      }catch(e){if(mine===serial){state.previewing=false;state.result=null;failure=e.message;renderSuggestion();}}
    },delay);
  }
  async function run(){
    if(state.busy||!state.baseline||errors().length)return;
    setBusy(true);
    try{await onRun(state.baseline.id,clone(state.settings));}
    catch(e){setBusy(false);q(`#${P}-message`).textContent=e.message;toast(e.message,'danger');}
  }
  view.addEventListener('change',e=>{if(e.target.name===`${P}-defense`){state.settings.defense=e.target.value;changed();}});
  function setBusy(value){
    state.busy=value;
    if(q(`#${P}-run`))q(`#${P}-run`).disabled=state.busy||state.previewing||errors().length>0;
    for(const el of view.querySelectorAll(`#${P}-history,#${P}-baseline,#${P}-delete`))el.disabled=state.busy||(el.id===`${P}-history`&&!runs().length);
    message();
  }
  async function loadData(){
    const key=characterId();
    if(loading===key)return;
    loading=key;state.data=null;
    try{
      const fresh=await api.get(`${endpoint()}/${path}`);
      if(loading!==key)return;
      state.data=fresh;loading='';
      restore(hooks.initial(fresh,state));
    }catch(e){if(loading===key){loading='error';render();toast(e.message,'danger');}}
  }
  function update(p,id){
    const characterChanged=state.profile?.character.id!==p.character.id;
    state.profile=p;state.baseline=p.history.find(r=>r.id===id);
    if(!state.baseline){clearTimeout(timer);serial++;state.previewing=false;}
    if(characterChanged){state.data=null;state.result=null;loading='';}
    const nextKey=`${p.character.id}:${id}`, records=state.baseline?.[runsKey]||[];
    const switched=runKey!==nextKey;
    if(switched){runKey=nextKey;selected=records.at(-1)?.id||'';count=records.length;}
    else if(records.length!==count){selected=records.at(-1)?.id||'';count=records.length;}
    // A profile reload that changes nothing the form shows refreshes only the checks and the
    // suggestion, so a box being typed in keeps focus.
    const nextView=JSON.stringify([p.character.id,id,p.history.map(r=>r.id),records.map(r=>r.id),selected]);
    if(state.baseline&&!state.data){viewKey=nextView;render();loadData();return;}
    if(!switched&&nextView===viewKey&&q(`#${P}-summary`)){renderHistory();renderSuggestion();renderOutput();return;}
    viewKey=nextView;
    render();
    // Each calculation has its own efficiencies.
    if(switched&&state.baseline&&state.data){state.result=null;renderSuggestion();if(!errors().length)schedule(0);}
  }
  function dispose(){clearTimeout(timer);serial++;}
  return {state,q,render,renderSuggestion,changed,update,setBusy,dispose};
}
