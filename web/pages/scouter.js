import {downloadScouterPreset} from '../scouter_export.js';
import {revealSection} from '../sections.js';
import {renderEfficiencies} from './scouter-efficiencies.js';
import { api } from '../api.js';
import { noteEdits, staleEdits } from '../scouter_drafts.js';
import { refreshButton } from '../portrait.js';
import { confirmDelete, escapeHtml as esc, toast } from '../ui.js';
import { efficiencySummary } from './scouter-efficiency.js';
import { createSuggestions } from './scouter-suggestions.js';
import { createSimulator } from './scouter-simulator.js';
import { createSwap } from './scouter-swap.js';
import { createHyper } from './scouter-hyper.js';
import { loadedVersion, savedInputs, versionOptions } from './input-versions.js';
import { createHexaStat } from './scouter-hexastat.js';
import { renderBossPanels } from './scouter-bosses.js';
import { buffPreset, exclusiveBuffs, guildSkills } from './scouter-fields.js';
import { renderInputs, updateDisplayStats, attachInputTooltips } from './scouter-inputs.js';

// How many polls try to reload a finished calculation's result before giving up (its error stays shown).
const RELOAD_TRIES = 3;
// The short note beside Stop, by the running job's kind ('' is a calculation).
const JOB_LABELS = {'':'Calculating…',connection:'Connecting…',hexa_order:'Calculating HEXA order…',simulation:'Simulating…',suggestions:'Comparing upgrades…'};
const PREP = 'Prepare your character using MapleScouter’s class instructions. Use a bossing preset with 100% critical rate for HEXA calculation. Let temporary buffs settle. The guided scanner asks you to open each panel and hover relevant values yourself. Use a 2560 × 1440 game client with Default Ratio (Filter Applied), 1920 × 1080 with Default or Ideal Ratio, or 1366 × 768 with Ideal Ratio. Review buffs, rings and Legion manually before calculating.';
const human = s => s.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const fmt = v => typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : '—';
const flat = (obj, p = '') => Object.fromEntries(Object.entries(obj).flatMap(([k,v]) => {
  const path = p ? `${p}.${k}` : k;
  return v !== null && typeof v === 'object' ? Object.entries(flat(v,path)) : [[path,v]];
}));
const EFF = {dmgeff1:'Damage +1%', atkeff1:'Attack +1', atkPereff1:'Attack +1%', cridmgeff1:'Critical damage +1%',
  igreff1_380:'IED +1% · 380 DEF', mainStateff1:'Main stat +1', mainStatPereff1:'Main stat +1%',
  subStateff1:'Secondary stat +1', subStatPereff1:'Secondary stat +1%', allStatEff:'All stat +1%'};

export async function mountScouter(view,{resultId=null}={}) {
  view.classList.add('scouter');
  let profile, draft = {}, dirty = false, disposed = false, pending = false, selectedResult = resultId || '', polling = false;
  let activeTab = ['results','simulator','swap','hyper','hexastat','suggestions','efficiencies'].includes(localStorage.getItem('hascone.scouter.tab')) ? localStorage.getItem('hascone.scouter.tab') : 'inputs';
  if(resultId)activeTab='results';
  let lastSimulation=false, lastSuggestions=false, pollGeneration=0;
  let bossFilter = 'relevant';
  let lastCalculation = false, lastConnection = false, portrait = null;
  // Scan readings are read and saved in a background queue, often after the scan guide has closed.
  // scanReads is the last queue state seen for this character; readsPending holds Calculate.
  let scanReads = null, readsPending = 0;
  // A Scouter job is running (from the state poll): it holds Calculate and puts Stop in its place.
  let calcActive = false, calcKind = '';
  // A finished job's result is being saved and reloaded: Calculate stays held, but Stop has nothing left to stop.
  // finishedRun is a finished calculation whose result hasn't loaded yet; a failed reload is retried on later polls.
  let reloading = false, finishedRun = null;
  // Focus in the Calculate/Stop place outlives its button being disabled or swapped: slotFocus remembers it,
  // parked is where focus waits meanwhile, and focus goes back once the shown button can take it.
  let slotFocus = false, parked = null, movingFocus = false;
  const focusWatch = new AbortController();
  const moveFocus = el => { movingFocus=true; try { el.focus(); } finally { movingFocus=false; } };
  document.addEventListener('focusin',e=>{if(movingFocus)return;slotFocus=!!e.target.closest?.('#sc-calculate,#sc-stop');parked=null;},{signal:focusWatch.signal});
  document.addEventListener('pointerdown',e=>{if(!e.target.closest?.('#sc-calculate,#sc-stop'))slotFocus=false;},{signal:focusWatch.signal});
  const urls = new Map();
  let saveTimer=null, saveFlight=null, editSerial=0;
  const edits=new Map();
  // When each unsaved edit was typed (Unix ms), and the value it was stamped for. A scan
  // read after an edit wins: an edit kept from earlier must never overwrite a newer scan.
  let editTimes={};
  const stamped=new Map();
  const cacheKey = target => `hascone.scouter.pending.${target}`;
  const timeKey = target => `hascone.scouter.pending-time.${target}`;
  function cacheDraft() {
    for(const path of Object.keys(editTimes)) if(!Object.hasOwn(draft,path)) {delete editTimes[path];stamped.delete(path);}
    if(dirty) {
      localStorage.setItem(cacheKey(profile.character.id),JSON.stringify(draft));
      localStorage.setItem(timeKey(profile.character.id),JSON.stringify(editTimes));
    } else {
      localStorage.removeItem(cacheKey(profile.character.id));
      localStorage.removeItem(timeKey(profile.character.id));
    }
  }
  // Drop unsaved edits to fields DATA (a profile snapshot) scanned after they were typed.
  function dropEditsOlderThanScans(data) {
    const dropped=staleEdits(draft,editTimes,data.scan_times);
    for(const path of dropped){delete draft[path];delete editTimes[path];stamped.delete(path);edits.delete(path);}
    if(dropped.length){
      dirty=Object.keys(draft).length>0;cacheDraft();
      if(!disposed)toast(`A newer scan replaced ${dropped.length===1?'an unsaved edit':dropped.length+' unsaved edits'} to the same field${dropped.length===1?'':'s'}.`);
    }
    return dropped;
  }
  view.beforeLeave=async()=>{
    try { await save();return true; }
    catch(e) { status(`Could not save: ${e.message}`);return false; }
  };
  const all = await api.get('/api/characters');
  const selected = localStorage.getItem('hascone.scouter.character') || all.default_character;
  const characters = all.profiles || [];
  view.innerHTML = `<div class="page-head"><h1>Scouter</h1><div class="sc-scope"><span>GMS</span><span id="sc-scope-server">Reboot</span><span class="sc-liberated" id="sc-scope-liberated">Liberated</span></div></div>
    <section class="card sc-profile"><div class="card-body sc-toolbar"><span class="sc-portrait"><img id="sc-portrait" alt="" hidden>${selected&&!characters.find(c=>c.id===selected)?.custom?refreshButton(selected,characters.find(c=>c.id===selected)?.name||''):''}</span>
      <div class="sc-identity"><strong>${esc(characters.find(c=>c.id===selected)?.name||'')}</strong><select class="input" id="sc-character" hidden>${characters.map(c => `<option value="${esc(c.id)}" ${c.id===selected?'selected':''}>${esc(c.name)} · ${esc(human(c.class))}</option>`).join('')}</select><div class="sub" id="sc-scan-date">No scan yet</div></div>
      <div class="sc-actions sc-head-actions"><span class="sub sc-calc-reason" id="sc-calc-reason" hidden></span><button class="btn btn-primary sc-run" id="sc-calculate" aria-describedby="sc-calc-reason">Calculate</button><button class="btn btn-danger sc-run" id="sc-stop" hidden>Stop</button><span class="sc-divider" aria-hidden="true"></span><button class="btn" id="sc-scan" title="${esc(PREP)}">Scan stats from game</button>
        <div class="sc-more"><button class="btn btn-ghost" id="sc-more" aria-haspopup="menu" aria-expanded="false" aria-controls="sc-more-menu" aria-label="More Scouter actions" title="More Scouter actions">⋯</button><div class="sc-more-menu" id="sc-more-menu" role="menu" aria-labelledby="sc-more" hidden><button type="button" role="menuitem" id="sc-preset-export">Export to MapleScouter</button><button type="button" role="menuitem" id="sc-prep" title="MapleScouter’s input page, with each class’s preparation steps">Preparation guide ↗</button></div></div></div>
    </div><div id="sc-progress" role="status" aria-live="polite"></div></section>
    <div id="sc-problem" class="sc-problem" role="alert"></div><nav class="fl-subtabs sc-tabs" role="tablist" aria-label="Scouter view"><button class="btn" id="sc-tab-inputs" role="tab" aria-controls="sc-panel-inputs" data-sc-tab="inputs">Inputs</button><button class="btn" id="sc-tab-results" role="tab" aria-controls="sc-panel-results" data-sc-tab="results">Results</button><button class="btn" id="sc-tab-simulator" role="tab" aria-controls="sc-panel-simulator" data-sc-tab="simulator">Simulator</button><button class="btn" id="sc-tab-swap" role="tab" aria-controls="sc-panel-swap" data-sc-tab="swap">Item Swap</button><button class="btn" id="sc-tab-hyper" role="tab" aria-controls="sc-panel-hyper" data-sc-tab="hyper">Stat Optimizations</button><button class="btn" id="sc-tab-hexastat" role="tab" aria-controls="sc-panel-hexastat" data-sc-tab="hexastat">HEXA Stat</button><button class="btn" id="sc-tab-suggestions" role="tab" aria-controls="sc-panel-suggestions" data-sc-tab="suggestions">Compare Upgrades</button><button class="btn" id="sc-tab-efficiencies" role="tab" aria-controls="sc-panel-efficiencies" data-sc-tab="efficiencies">Efficiencies</button></nav><div class="sc-layout"><section class="sc-inputs" id="sc-panel-inputs" role="tabpanel" aria-labelledby="sc-tab-inputs"><div class="sc-section-title"><h2>Inputs</h2><span class="sub" id="sc-missing"></span><label class="sc-input-versions" id="sc-input-versions" hidden>Saved inputs<select class="input" id="sc-input-version"></select></label><button class="btn btn-sm sc-delete-snapshot" id="sc-input-delete" type="button" aria-label="Delete saved inputs" hidden>Delete</button><span class="sub sc-save-status" id="sc-save-status" role="status" aria-live="polite">Saved</span></div>
      <div id="sc-missing-links" class="sc-missing-links"></div><p class="sc-warning" id="sc-inputs-locked" role="status" hidden></p><div id="sc-fields"></div></section><section class="sc-results" id="sc-panel-results" role="tabpanel" aria-labelledby="sc-tab-results"><div class="sc-section-title"><h2>Results</h2></div>
      <div class="sub sc-note">Scores come directly from MapleScouter. Calculations save a snapshot of these inputs.</div>
      <div class="sc-snapshot-toolbar"><select class="input" id="sc-history" aria-label="Saved calculation"></select><form id="sc-name-form"><input class="input" id="sc-snapshot-name" aria-label="Snapshot name" maxlength="80" placeholder="Snapshot name (optional)"><button class="btn" type="submit">Save name</button></form><button class="btn sc-delete-snapshot" id="sc-delete-snapshot" type="button" aria-label="Delete saved calculation">Delete</button></div><div id="sc-output"></div></section><section id="sc-panel-simulator" role="tabpanel" aria-labelledby="sc-tab-simulator"></section><section id="sc-panel-swap" role="tabpanel" aria-labelledby="sc-tab-swap"></section><section id="sc-panel-hyper" role="tabpanel" aria-labelledby="sc-tab-hyper"></section><section id="sc-panel-hexastat" role="tabpanel" aria-labelledby="sc-tab-hexastat"></section><section id="sc-panel-suggestions" role="tabpanel" aria-labelledby="sc-tab-suggestions"></section><section id="sc-panel-efficiencies" role="tabpanel" aria-labelledby="sc-tab-efficiencies"></section></div>`;
  const q = s => view.querySelector(s);
  const disposeTooltips=attachInputTooltips(q('#sc-fields'));
  function showTab(name) {
    activeTab = name;
    localStorage.setItem('hascone.scouter.tab',name);
    for (const tab of ['inputs','results','simulator','swap','hyper','hexastat','suggestions','efficiencies']) {
      q(`#sc-panel-${tab}`).hidden = tab !== name;
      q(`#sc-tab-${tab}`).setAttribute('aria-selected',String(tab===name));
      q(`#sc-tab-${tab}`).tabIndex = tab === name ? 0 : -1;
    }
    loadIcons();
  }
  q('.sc-tabs').onclick = e => { const tab = e.target.closest('[data-sc-tab]'); if(tab) showTab(tab.dataset.scTab); };
  q('.sc-tabs').onkeydown = e => {
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    e.preventDefault();const tabs=['inputs','results','simulator','swap','hyper','hexastat','suggestions','efficiencies'];showTab(e.key==='Home'?tabs[0]:e.key==='End'?tabs.at(-1):tabs[(tabs.indexOf(activeTab)+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length]);
    q(`#sc-tab-${activeTab}`).focus({preventScroll:true});
  };
  const id = () => q('#sc-character').value;
  const endpoint = () => `/api/scouter/characters/${encodeURIComponent(id())}`;
  const status = message => {
    if(disposed)return;
    q('#sc-progress').textContent=message;
    const text=String(message||'');
    const target=/critical/i.test(text)?'stat.critical':/HEXA.*(invalid|input)|invalid.*HEXA/i.test(text)?'hexa.hexaStat':null;
    const error=/failed|error|invalid|rejected|impossible|could not|unavailable|requires.*100|100% critical|timed out|timeout|disconnected|verification window closed|still requires|HTTP [4-9]/i.test(text);
    const network=/HTTP|network|connect|timed out|API|client configuration/i.test(text);
    const verification=/HTTP 403|verification|browser.*(closed|disconnected)|disconnected.*browser/i.test(text);
    q('#sc-problem').innerHTML=error?`<strong>Check this before retrying</strong><p>${esc(text)}</p>${verification?'<p>Complete verification in the browser, then retry Calculate. You can also export your inputs to MapleScouter.</p><button class="btn" id="sc-verify">Verify in browser</button>':network?'<p>Check your connection and whether MapleScouter opens in your browser. Retry Calculate after the service is available.</p><a class="btn" href="https://maplescouter.com/en/gms/manual/input" target="_blank" rel="noopener noreferrer">Open MapleScouter</a>':''}${!network&&!verification?`<button class="btn" id="sc-fix-input">${target?'Go to '+esc(target==='stat.critical'?'Critical Rate':'HEXA inputs'):'Review inputs and highlighted fields'}</button>`:''}`:'';
    q('#sc-verify')?.addEventListener('click',verifyConnection);
    q('#sc-fix-input')?.addEventListener('click',()=>{showTab('inputs');jumpTo(target?(q(`[data-path="${target}"]`)||(target.startsWith('hexa.')?q('[data-path^="hexa."]'):null)):q('[aria-invalid="true"]'));});
  };
  // The run is already deleted: a failed refresh is reported on its own, not as a delete the dialog offers to retry.
  const reloadAfterDelete=()=>load().catch(error=>toast(error.message,'danger'));
  const simulator=createSimulator(q('#sc-panel-simulator'),{
    loadIcons,
    onBaseline:resultId=>{selectedResult=resultId;renderResults();},
    onDeleteRun:async(resultId,runId)=>{
      await api.delete(`${endpoint()}/history/${encodeURIComponent(resultId)}/simulations/${encodeURIComponent(runId)}`);
      reloadAfterDelete();
    },
    onRun:async(resultId,changes,settings={})=>{
      const state=await api.post(`${endpoint()}/simulate`,{result_id:resultId,changes,settings});
      lastSimulation=state.active;status(state.message);
    },
  });
  const swap=createSwap(q('#sc-panel-swap'),{
    loadIcons,
    onBaseline:resultId=>{selectedResult=resultId;renderResults();},
    onDeleteRun:async(resultId,runId)=>{
      await api.delete(`${endpoint()}/history/${encodeURIComponent(resultId)}/swaps/${encodeURIComponent(runId)}`);
      reloadAfterDelete();
    },
    onRun:async(resultId,config)=>{
      const state=await api.post(`${endpoint()}/swap/simulate`,{result_id:resultId,config});
      lastSimulation=state.active;status(state.message);
    },
  });
  const hyper=createHyper(q('#sc-panel-hyper'),{
    loadIcons,
    onBaseline:resultId=>{selectedResult=resultId;renderResults();},
    onDeleteRun:async(resultId,runId)=>{
      await api.delete(`${endpoint()}/history/${encodeURIComponent(resultId)}/hyper/${encodeURIComponent(runId)}`);
      reloadAfterDelete();
    },
    onRun:async(resultId,settings)=>{
      const state=await api.post(`${endpoint()}/hyper/verify`,{result_id:resultId,settings});
      lastSimulation=state.active;status(state.message);
    },
  });
  const hexaStat=createHexaStat(q('#sc-panel-hexastat'),{
    loadIcons,
    onBaseline:resultId=>{selectedResult=resultId;renderResults();},
    onDeleteRun:async(resultId,runId)=>{
      await api.delete(`${endpoint()}/history/${encodeURIComponent(resultId)}/hexa-stat/${encodeURIComponent(runId)}`);
      reloadAfterDelete();
    },
    onRun:async(resultId,settings)=>{
      const state=await api.post(`${endpoint()}/hexa-stat/verify`,{result_id:resultId,settings});
      lastSimulation=state.active;status(state.message);
    },
  });

  const suggestions=createSuggestions(q('#sc-panel-suggestions'),{onGenerate:()=>action(async()=>{
    await save();const state=await api.post(`${endpoint()}/suggestions`,{});
    lastSuggestions=state.active;suggestions.setBusy(state.active);status(state.message);
    if(!state.active)await load();
  }),section:'scouter',onOptions:async options=>{
    await action(async()=>{await save();await api.post(`${endpoint()}/starforce-options`,options);await load();});
  }});

  const currentValues = () => ({...flat(profile.values), ...draft});
  const asset = name => `<img data-icon="${esc(name)}" alt="" width="28" height="28" loading="lazy">`;
  // The header mirrors the profile: Reboot follows the character's world; Liberated is editable.
  function renderScope() {
    const values=currentValues(),world=profile.character?.world,server=q('#sc-scope-server');
    server.textContent=(values['special.isReboot']===false?'Interactive':'Reboot')+(world?'':' (world unknown)');
    server.title=world?`World: ${world}`:'Hascone doesn’t know this character’s world, so it assumes Reboot. Choose the world on the Bossing page.';
    const liberated=values['special.genesis']!==false,badge=q('#sc-scope-liberated');
    badge.textContent=liberated?'Liberated':'Unliberated';badge.classList.toggle('sc-liberated',liberated);
  }
  function renderFields() {
    renderScope();
    q('#sc-fields').innerHTML = renderInputs(profile,currentValues(),draft);
    updateDisplayStats(q('#sc-fields'),currentValues(),profile.class_info);
    loadIcons(); refreshMissing();
  }
  function missingCount() {
    const values=currentValues();
    return [...q('#sc-fields').querySelectorAll('[data-path]')].filter(el=>el.value===''||!el.validity.valid).length
      + [...q('#sc-fields').querySelectorAll('[data-cycle]')].filter(el=>values[el.dataset.cycle]==null).length;
  }
  // Background scan readings save into these inputs. While any are processing (and not stuck), the form is locked,
  // so a change can't be typed between a capture and its save and then lost to the reading. An action locks it too.
  function lockInputs() {
    const reading=readsPending>0, note=q('#sc-inputs-locked'), fields=q('#sc-fields');
    fields.inert=pending||reading;fields.classList.toggle('sc-reading-lock',reading);
    note.hidden=!reading;
    note.textContent=reading?`Inputs are locked while ${readsPending} scan reading${readsPending===1?' is':'s are'} processed, so a reading can't overwrite a change you make. They unlock when ${readsPending===1?'it is':'they are'} saved.`:'';
  }
  // Show FIELD to edit. While scan readings lock the form it cannot take focus, so point at the lock note instead.
  function jumpTo(field) {
    if(readsPending>0){q('#sc-inputs-locked').scrollIntoView({block:'center'});toast('The inputs are locked until the scan readings are saved. Edit this field after that.');return;}
    revealSection(field);field?.scrollIntoView({block:'center'});field?.focus({preventScroll:true});
  }
  // The saved calculation whose inputs are on screen, or the current inputs.
  function renderVersions() {
    const select=q('#sc-input-version'), remove=q('#sc-input-delete');
    q('#sc-input-versions').hidden=!savedInputs(profile).length;
    remove.hidden=!loadedVersion(profile,dirty);remove.disabled=pending||readsPending>0;
    select.innerHTML=versionOptions(profile,dirty);
    select.disabled=pending||readsPending>0;
  }
  function refreshMissing() {
    lockInputs();renderVersions();
    q('#sc-fields').querySelectorAll('[data-path]').forEach(el=>{
      const invalid=el.type==='number'&&(el.value===''||!el.validity.valid);
      el.closest('.sc-field')?.classList.toggle('sc-missing',invalid);
      if(el.type==='number')el.setAttribute('aria-invalid',String(invalid));
    });
    const count = missingCount();
    const missing=[...q('#sc-fields').querySelectorAll('[aria-invalid="true"]')];
    q('#sc-missing-links').innerHTML=missing.slice(0,8).map(el=>`<button class="btn btn-sm" data-jump="${esc(el.dataset.path)}">${esc(el.getAttribute('aria-label')||human(el.dataset.path))}</button>`).join('');
    q('#sc-missing-links').querySelectorAll('[data-jump]').forEach(b=>b.onclick=()=>jumpTo(q(`[data-path="${b.dataset.jump}"]`)));
    q('#sc-missing').textContent = count ? `${count} missing or invalid` : 'Ready to calculate';
    q('#sc-save-status').textContent = dirty ? 'Saving…' : 'Saved';
    setCalculate();
  }
  // Calculate, its tooltip and the short note beside it, from one rule. The note shows on every tab. While a Scouter
  // job runs (a calculation, simulation or check), Stop takes Calculate's place and the note names the job. While
  // an action runs, or with no character, the status line already says why, so the note stays hidden.
  function setCalculate() {
    const count=characters.length?missingCount():0, busy=pending||calcActive||reloading;
    // Calculating now would mix old inputs with readings that haven't been saved yet.
    const reason=!characters.length?'Add a character profile first.':busy?'Wait for the current task to finish.'
      :readsPending?`Waiting for ${readsPending} scan reading${readsPending===1?'':'s'}…`:count?`${count} missing or invalid`:'';
    const button=q('#sc-calculate'), stop=q('#sc-stop'), note=q('#sc-calc-reason');
    const running=calcActive?(JOB_LABELS[calcKind]||'Working…'):'', quiet=!running&&(busy||!characters.length);
    button.disabled=!!reason;button.hidden=calcActive;stop.hidden=!calcActive;
    // Calculate and Stop share one place. Pressing Calculate disables it, which drops focus, and the job then swaps
    // in Stop. So while that place had focus, focus left on nothing (or on a disabled or hidden button) goes to the
    // button shown there, or waits on the next control that can take it until that button can.
    if(slotFocus){
      const shown=calcActive?stop:button, at=document.activeElement;
      if(!at||at===document.body||at===parked||at.hidden||at.disabled){
        if(!shown.disabled){parked=null;moveFocus(shown);}
        else if(at!==parked){parked=[q('#sc-scan'),q('#sc-more')].find(el=>!el.disabled)||null;if(parked)moveFocus(parked);}
      }
    }
    button.title=reason||'Calculate with MapleScouter';
    // The note keeps its text while hidden, so the button's description still gives the reason.
    note.textContent=running||reason;note.hidden=quiet||!(running||reason);
  }
  async function loadIcons() {
    for (const img of view.querySelectorAll('img[data-icon]')) {
      const name = img.dataset.icon;
      try {
        if (!urls.has(name)) urls.set(name, await api.blobUrl(`/api/scouter/icons/${encodeURIComponent(name)}`));
        if (disposed) { URL.revokeObjectURL(urls.get(name)); continue; }
        img.src = urls.get(name);
      } catch { img.hidden = true; }
    }
  }
  function renderResults() {
    const history = [...profile.history].reverse();
    q('#sc-history').innerHTML = history.length ? history.map(r=>`<option value="${esc(r.id)}">${esc(new Date(r.created).toLocaleString())}${r.name?" · "+esc(r.name):""}</option>`).join('') : '<option>No calculations yet</option>';
    if (!history.some(r=>r.id===selectedResult)) selectedResult = history[0]?.id || '';
    q('#sc-history').value = selectedResult;
    simulator.update(profile,selectedResult);
    swap.update(profile,selectedResult);
    hyper.update(profile,selectedResult);
    hexaStat.update(profile,selectedResult);
    suggestions.update(profile,dirty);
    const result = history.find(r=>r.id===selectedResult);
    q('#sc-name-form').hidden=!result;
    q('#sc-delete-snapshot').hidden=!result;
    q('#sc-snapshot-name').value=result?.name||'';
    renderEfficiencies(q('#sc-panel-efficiencies'),result,dirty||result?.fingerprint!==profile.fingerprint);
    q('#sc-eff-preset')?.addEventListener('click',exportPreset);
    q('#sc-eff-results')?.addEventListener('click',()=>showTab('results'));
    if (!result) { q('#sc-output').innerHTML = '<div class="card empty">Scan your character, review the inputs, then calculate your HEXA score and upgrade order.</div>'; return; }
    const d = result.damage?.calculatedData || {};
    const stale = dirty || result.fingerprint !== profile.fingerprint;
    q('#sc-output').innerHTML = `${stale?'<p class="sc-warning">Saved result · inputs have changed. Calculate again to refresh.</p>':''}
      <div class="sc-score-grid">${[['HEXA score · 380 DEF',d.boss380_hexaStat],['HEXA score · 300 DEF',d.boss300_hexaStat],['Stat score · 380 DEF',d.boss380_stat]].map(([l,v])=>`<div class="card sc-score"><span>${esc(l)}</span><strong>${fmt(v)}</strong></div>`).join('')}</div>
      ${efficiencySummary(d.specEfficiency)}
      ${renderBossPanels(result.boss_cuts,bossFilter)}
      <details class="card sc-group"><summary>Stat efficiencies</summary><div class="sc-eff">${Object.entries(EFF).filter(([k])=>d.specEfficiency?.[k]!==undefined).map(([k,l])=>`<div><span>${esc(l)}</span><strong>${Number(d.specEfficiency[k]*100).toLocaleString(undefined,{maximumFractionDigits:3})}% FD</strong></div>`).join('')}</div></details>
      <button class="btn" id="sc-open-hexa">View HEXA upgrade order</button>
      <button class="btn btn-ghost btn-sm" id="sc-export">Export saved inputs & result</button>`;
    q('#sc-open-hexa').onclick=()=>window.dispatchEvent(new CustomEvent('open-hexa'));
    q('#sc-quick-fd-run').onclick=()=>{const input=q('#sc-quick-fd-value');if(!input.checkValidity()){input.reportValidity();return;}showTab('simulator');simulator.compareFD(input.value||'0');};
    if(q('#sc-boss-filter')) q('#sc-boss-filter').onchange = e => { bossFilter=e.target.value; renderResults();q('#sc-boss-filter')?.focus({preventScroll:true}); };
    q('#sc-export').onclick = async () => {
      try {
        const record = await api.get(`${endpoint()}/history/${encodeURIComponent(selectedResult)}`);
        const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}));
        const a=document.createElement('a');a.href=url;a.download=`scouter-${id()}-${record.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
      } catch(e) { toast(e.message,'danger'); }
    };
    loadIcons();
  }
  async function exportPreset(){
    const identifier=id();
    await action(async()=>{
      await save();
      const preset=await api.get(`/api/characters/${encodeURIComponent(identifier)}/scouter-preset`);
      if(!disposed)downloadScouterPreset(preset);
    });
  }
  async function load() {
    const target = id();
    const data = await api.get(endpoint());
    if (disposed || id()!==target) return;
    if(profile?.character.id===target && data.revision<profile.revision)return;
    profile=data;
    try { draft=JSON.parse(localStorage.getItem(cacheKey(target))||'{}'); } catch { draft={}; }
    try { editTimes=JSON.parse(localStorage.getItem(timeKey(target))||'{}'); } catch { editTimes={}; }
    stamped.clear();
    for(const path of Object.keys(editTimes)) if(Object.hasOwn(draft,path)) stamped.set(path,draft[path]);
    dirty=Object.keys(draft).length>0;
    for(const path of Object.keys(draft)) edits.set(path,++editSerial);
    dropEditsOlderThanScans(data);
    q('#sc-scan-date').textContent=data.scan?`Scanned ${new Date(data.scan.finished).toLocaleString()}`:'No scan yet';
    renderFields();renderResults();
    if(dirty) scheduleSave();
    status(data.scan?.errors?.join(' · ')||'Hover Scan stats from game for preparation tips, or open ⋯ › Preparation guide.');
    await loadPortrait(target);
  }
  async function loadPortrait(target) {
    if (portrait) URL.revokeObjectURL(portrait);
    portrait=null;q('#sc-portrait').hidden=true;
    try {
      const url = await api.blobUrl(`/api/characters/${encodeURIComponent(target)}/portrait?v=${Date.now()}`);
      if (disposed || id()!==target) { URL.revokeObjectURL(url);return; }
      portrait=url;q('#sc-portrait').src=url;q('#sc-portrait').hidden=false;
    } catch { /* Portrait failure must never block stat entry. */ }
  }
  const onPortrait = e => { if (!disposed && e.detail===id()) loadPortrait(id()); };
  window.addEventListener('portrait-refreshed', onPortrait);
  function scheduleSave(delay=350) {
    clearTimeout(saveTimer);
    saveTimer=setTimeout(()=>save().catch(e=>{
      if(disposed)return;
      q('#sc-save-status').textContent='Not saved · '+e.message;
      // Keep edits locally across navigation/reload and retry temporary failures.
      if(!e.status || e.status>=500) scheduleSave(2000);
    }),delay);
  }
  // Show the saved profile in every field without an unsaved edit, keeping the focused
  // numeric control and in-progress typing intact.
  function showSaved() {
    if(disposed)return;
    refreshMissing();renderResults();
    const savedValues=flat(profile.values);
    for(const el of q('#sc-fields').querySelectorAll('[data-path]')) if(!Object.hasOwn(draft,el.dataset.path)) {
      if(!el.closest('[data-sc-tooltip]'))el.title=(el.getAttribute('aria-label')||'')+' · Saved';
      if(el!==document.activeElement) {
        if(el.type==='checkbox')el.checked=!!savedValues[el.dataset.path];
        else el.value=savedValues[el.dataset.path]??'';
      }
    }
    updateDisplayStats(q('#sc-fields'),currentValues(),profile.class_info);
  }
  async function save() {
    clearTimeout(saveTimer);
    if(saveFlight) { await saveFlight; if(dirty)return save(); return; }
    if(!dirty)return;
    const target=profile.character.id;
    const url=`/api/scouter/characters/${encodeURIComponent(target)}`;
    saveFlight=(async()=>{
      while(dirty) {
        let changes={...draft}, versions=new Map(edits);
        let result;
        try { result=await api.post(url,{revision:profile.revision,changes}); }
        catch(e) {
          if(e.status!==409)throw e;
          // Rebase only changed fields, never send a stale copy of the whole form,
          // and let readings scanned since an edit replace it.
          const fresh=await api.get(url);
          dropEditsOlderThanScans(fresh);
          changes=Object.fromEntries(Object.entries(changes).filter(([path])=>Object.hasOwn(draft,path)));
          // Nothing left to send: show the scanned values in place of the dropped edits.
          if(!Object.keys(changes).length){profile=fresh;showSaved();continue;}
          result=await api.post(url,{revision:fresh.revision,changes});
        }
        profile=result;
        for(const path of Object.keys(changes)) if(edits.get(path)===versions.get(path)) {
          delete draft[path];edits.delete(path);
        }
        dirty=Object.keys(draft).length>0;cacheDraft();
        showSaved();
      }
    })();
    try { await saveFlight; } finally { saveFlight=null; }
  }
  async function action(fn) {
    if (pending) return;
    pollGeneration++;
    pending=true;q('#sc-character').disabled=true;q('#sc-scan').disabled=true;
    refreshMissing();
    try { await fn(); } catch(e) { status(e.message);toast(e.message,'danger'); }
    finally { if (!disposed) {pending=false;q('#sc-character').disabled=false;q('#sc-scan').disabled=false;refreshMissing();} }
  }
  function markEdited() {
    dirty=Object.keys(draft).length>0;
    for(const path of Object.keys(draft)) edits.set(path,++editSerial);
    noteEdits(draft,editTimes,stamped,Date.now());
    cacheDraft();refreshMissing();scheduleSave();suggestions.update(profile,dirty);
    updateDisplayStats(q('#sc-fields'),currentValues(),profile.class_info);
    if (profile.history.length && !q('#sc-output .sc-warning')) q('#sc-output').insertAdjacentHTML('afterbegin','<p class="sc-warning">Inputs changed. Calculate again to refresh.</p>');
  }
  const numericField = el => el.matches?.('input[type="number"][data-path]');
  q('#sc-fields').addEventListener('focusin',e=>{
    const el=e.target;if(!numericField(el))return;
    el.dataset.numberEditing=el.value!==''?'true':'false';
    if(el.value!==''&&Number(el.value)===0)el.value='';
    else el.select();
  });
  q('#sc-fields').addEventListener('focusout',e=>{
    const el=e.target;if(!numericField(el))return;
    if(el.value===''&&el.dataset.numberEditing==='true'&&!el.validity.badInput){
      el.value='0';
      if(String(currentValues()[el.dataset.path])!=='0')el.dispatchEvent(new Event('input',{bubbles:true}));
    }
    delete el.dataset.numberEditing;
  });
  q('#sc-fields').addEventListener('input',e=>{
    if(e.target.id==='sc-all-buffs') {
      const enabled=e.target.checked;
      for(const [path,value] of Object.entries(currentValues())) {
        if(path.startsWith('doping.')) draft[path]=typeof value==='boolean'?false:'0';
      }
      Object.assign(draft,buffPreset(enabled,profile.class_info.name==='Demon Avenger'));
      markEdited();renderFields();q('#sc-all-buffs').checked=enabled;return;
    }
    if(e.target.dataset.ability) {
      draft['stat.passiveSkillLevelUp']=e.target.dataset.ability==='passiveSkillLevelUp';
      draft['stat.increaseTarget']=e.target.dataset.ability==='increaseTarget';
      markEdited();return;
    }
    if(e.target.dataset.weapon) {
      draft['special.oneHandSword']=e.target.dataset.weapon==='true';markEdited();return;
    }
    const path=e.target.dataset.path;if(!path)return;
    if(numericField(e.target)){
      // Empty while replacing a number is an edit buffer, not a missing scan.
      if(e.target.value==='')return;
      // Cap typed values at the field's in-game maximum (HEXA 30, guild skills 15, ...).
      if(e.target.max!==''&&Number(e.target.value)>Number(e.target.max))e.target.value=e.target.max;
      e.target.dataset.numberEditing='true';
    }
    draft[path]=e.target.type==='checkbox'?e.target.checked:(e.target.value===''?null:e.target.value);
    if(path==='special.genesis')renderScope();
    if(path.startsWith('doping.')) {
      const group=exclusiveBuffs.find(keys=>keys.includes(path.slice(7)));
      if(group && e.target.checked) for(const key of group) if(`doping.${key}`!==path) draft[`doping.${key}`]=false;
      if(path==='doping.stat') draft['doping.statPotion']=Number(e.target.value)>0;
      const guild=guildSkills.find(([,,,index])=>path===`doping.nobless.${index}`);
      if(guild)draft[`doping.${guild[0]}`]=Number(e.target.value)>0;
      for(const el of q('#sc-fields').querySelectorAll('input[type=checkbox][data-path]')) el.checked=!!currentValues()[el.dataset.path];
      q('#sc-all-buffs').checked=false;
    }
    if(path==='stat.resetCoolDown') {
      const disabled=Number(e.target.value)>17.5;
      if(disabled){draft['stat.passiveSkillLevelUp']=false;draft['stat.increaseTarget']=false;}
      for(const el of q('#sc-fields').querySelectorAll('[data-ability]')) {
        el.disabled=disabled&&el.dataset.ability!=='none';
        if(disabled)el.checked=el.dataset.ability==='none';
      }
    }
    for(const tile of q('#sc-fields').querySelectorAll('.sc-site-tile')) {
      const checkbox=tile.querySelector('input[type=checkbox]');
      tile.classList.toggle('is-on',checkbox?checkbox.checked:Number(tile.querySelector('input').value)>0);
    }
    e.target.closest('.sc-field')?.classList.toggle('sc-missing',e.target.value==='');
    if(!e.target.closest('[data-sc-tooltip]'))e.target.title=e.target.getAttribute('aria-label')+' · Saving…';
    markEdited();
  });
  q('#sc-fields').addEventListener('click',e=>{
    // Straight to the guide: clicking the ⋯ menu's item would send focus up to the ⋯ button.
    if(e.target.closest('#sc-form-prep')){e.preventDefault();openPrep();return;}
    const cycle=e.target.closest('[data-cycle]');
    if(cycle){
      const choices=cycle.dataset.choices.split(','),path=cycle.dataset.cycle;
      draft[path]=choices[(choices.indexOf(String(currentValues()[path]))+1)%choices.length];
      markEdited();renderFields();return;
    }

  });
  q('#sc-character').onchange=()=>action(async()=>{
    const next=id();q('#sc-character').value=profile.character.id;
    await save();q('#sc-character').value=next;
    localStorage.setItem('hascone.scouter.character',next);window.dispatchEvent(new CustomEvent('character-selected',{detail:next}));selectedResult='';lastSimulation=false;lastSuggestions=false;lastCalculation=false;finishedRun=null;readsPending=0;scanReads=await readQueue(next).catch(()=>null);await load();
  });
  async function loadVersion(version){
    await save();
    profile=await api.post(`${endpoint()}/inputs/restore`,{revision:profile.revision,version});
    if(!disposed){renderFields();renderResults();}
  }
  q('#sc-input-version').onchange=e=>{const version=e.target.value;action(()=>loadVersion(version));};
  q('#sc-input-delete').onclick=()=>{
    const version=loadedVersion(profile,dirty);if(!version)return;
    confirmDeleteCalculation(version.id,'Delete these saved inputs?');
  };
  q('#sc-scan').onclick=()=>action(async()=>{await save();window.dispatchEvent(new CustomEvent('scouter-guide',{detail:id()}));});
  q('#sc-calculate').onclick=()=>action(async()=>{
    // A new calculation replaces an older one whose result never loaded: that one is no longer the one to show.
    finishedRun=null;
    await save();showTab('results');
    const target=id(), s=await api.post(`${endpoint()}/calculate`,{});
    window.dispatchEvent(new CustomEvent('scouter-calculated',{detail:s}));
    if(disposed||target!==id())return;
    // Calculate always starts a job; the poll follows it and loads its result when it finishes.
    lastCalculation=s.active;calcActive=!!s.active;calcKind=s.kind||'';setCalculate();status(s.message);
  });
  q('#sc-stop').onclick=async()=>{try {await api.post('/api/scouter/cancel',{});status('Stop requested.');}catch(e){toast(e.message,'danger');}};
  q('#sc-preset-export').onclick=exportPreset;
  // The ⋯ menu: opens on its first item; Escape, Tab, picking an item or focus leaving it closes it.
  const more=q('#sc-more'), menu=q('#sc-more-menu'), menuItems=()=>[...menu.querySelectorAll('[role=menuitem]')];
  function setMenu(open){menu.hidden=!open;more.setAttribute('aria-expanded',String(open));if(open)menuItems()[0].focus();}
  more.onclick=()=>setMenu(menu.hidden);
  // Picking an item hides it, so focus goes back to the ⋯ button.
  menu.addEventListener('click',e=>{if(!menu.hidden&&e.target.closest('[role=menuitem]')){setMenu(false);more.focus();}});
  menu.addEventListener('keydown',e=>{
    const items=menuItems(), at=items.indexOf(document.activeElement);
    if(e.key==='Escape'){e.preventDefault();setMenu(false);more.focus();}
    else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();items[(at+(e.key==='ArrowDown'?1:-1)+items.length)%items.length].focus();}
    else if(e.key==='Home'||e.key==='End'){e.preventDefault();items[e.key==='Home'?0:items.length-1].focus();}
    else if(e.key==='Tab')setMenu(false);
  });
  q('.sc-more').addEventListener('focusout',e=>{if(!menu.hidden&&!e.currentTarget.contains(e.relatedTarget))setMenu(false);});
  function openPrep(){window.open('https://maplescouter.com/en/gms/manual/input','_blank','noopener,noreferrer');}
  q('#sc-prep').onclick=openPrep;
  function verifyConnection(){return action(async()=>{
    await save();const state=await api.post('/api/scouter/connect',{});
    lastConnection=state.active;status(state.message);
  });}
  q('#sc-name-form').onsubmit=e=>{e.preventDefault();action(async()=>{const record=selectedResult;const saved=await api.post(`${endpoint()}/history/${encodeURIComponent(record)}/name`,{name:q('#sc-snapshot-name').value});profile.history.find(r=>r.id===record).name=saved.name;
    renderVersions();renderResults();});};
  q('#sc-history').onchange=()=>{selectedResult=q('#sc-history').value;renderResults();};
  // Delete the selected saved calculation, with its simulations, after confirmation.
  q('#sc-delete-snapshot').onclick=()=>confirmDeleteCalculation(selectedResult,'Delete this calculation?');
  function confirmDeleteCalculation(recordId,title){
    const record=profile.history.find(r=>r.id===recordId);if(!record)return;
    const inputs=loadedVersion(profile,dirty)?.id!==recordId?'Your inputs stay.'
      :profile.input_versions.current?'Your current inputs come back.':'The inputs on screen stay, as your current inputs.';
    const checks=['simulations','swap_runs','hyper_runs','hexa_stat_runs'].reduce((n,k)=>n+(record[k]?.length||0),0);
    confirmDelete({label:'Delete calculation',title,details:[new Date(record.created).toLocaleString(),record.name].filter(Boolean).join(' · '),
      text:`The whole calculation is removed: its inputs, its results${checks?` and the ${checks===1?'simulation, swap or check':`${checks} simulations, swaps and checks`} saved with it`:''}. Other calculations stay. ${inputs}`,
      done:'Calculation deleted.',async remove(){
        await save();await api.delete(`${endpoint()}/history/${encodeURIComponent(record.id)}`);
        if(selectedResult===record.id)selectedResult='';
        reloadAfterDelete();
      }});
  }
  // The queue's state for one character. `finished` and `failures` count every read that has ended,
  // so a landed read is never missed, even a rescan of a slot that was already done.
  async function readQueue(target){
    const reads=await api.get(`/api/scan/queue/${encodeURIComponent(target)}`);
    return {character:target,pending:reads.pending.length,finished:reads.finished||0,failures:reads.failures||0,elapsed:reads.elapsed||0};
  }
  // Seconds a single read may run before it stops holding Calculate: past this it may be stuck.
  const READ_HOLD=180;
  // Reload the inputs whenever a background scan reading for this character finishes (or fails),
  // so the form never shows values older than what Calculate would use.
  async function followScanReadings(){
    const target=id();
    let now;
    // The queue is only a hint: if it can't be read, nothing is held and the rest of the poll goes on.
    try{now=await readQueue(target);}catch{if(!disposed){readsPending=0;refreshMissing();}return;}
    if(disposed||target!==id())return;
    const before=scanReads?.character===target?scanReads:null;
    readsPending=now.pending&&now.elapsed<READ_HOLD?now.pending:0;
    const landed=!!before&&now.finished>before.finished;
    // While a box is being typed in, the reload waits (the reading stays unseen) so focus isn't lost.
    const active=document.activeElement;
    if(landed&&q('#sc-fields').contains(active)&&active.matches('input,select,textarea')){
      scanReads={...now,finished:before.finished,failures:before.failures};
      status('A scan reading was saved · the inputs refresh when you leave this box.');refreshMissing();return;
    }
    scanReads=now;
    if(landed){
      await save();if(disposed||target!==id())return;
      await load();if(disposed||target!==id())return;
      status(now.failures>before.failures?'A scan reading failed. Rescan it from the scan guide.':now.pending?`Scan reading saved · ${now.pending} still processing.`:'Scan readings saved · inputs updated.');
    }else if(now.pending)status(readsPending?`${now.pending} scan reading${now.pending===1?'':'s'} processing…`:'A scan reading is taking a long time · Calculate won’t wait for it.');
    refreshMissing();
  }
  // Holds Calculate while a finished job's result is saved and reloaded, so a new run can't start under it.
  async function holding(fn){
    reloading=true;setCalculate();
    try{await fn();}finally{reloading=false;if(!disposed)setCalculate();}
  }
  async function tick() {
    if (disposed || polling || pending || saveFlight) return;polling=true;
    const generation=pollGeneration;
    try {
      const calc=await api.get('/api/scouter/state');
      if(disposed||generation!==pollGeneration)return;
      const connecting=calc.active&&calc.kind==='connection';
      if(connecting||lastConnection)status(calc.message);
      lastConnection=connecting;
      const simulating=calc.active&&calc.kind==='simulation'&&calc.profile===id();
      const suggesting=calc.active&&calc.kind==='suggestions'&&calc.profile===id();
      const calculating=calc.active&&!['simulation','suggestions'].includes(calc.kind)&&calc.profile===id();
      // First, so Stop appears at once and nothing below that fails can leave Calculate held. A finished result
      // about to be reloaded keeps it held from the same moment, so focus leaving Stop doesn't land on a button
      // that is disabled a moment later.
      calcActive=!!calc.active;calcKind=calc.kind||'';
      reloading=(lastCalculation&&!calculating)||(lastSuggestions&&!suggesting);setCalculate();
      suggestions.setBusy(!!calc.active);
      simulator.setBusy(!!calc.active);
      swap.setBusy(!!calc.active);
      hyper.setBusy(!!calc.active);
      hexaStat.setBusy(!!calc.active);
      if(q('#sc-quick-fd-run'))q('#sc-quick-fd-run').disabled=!!calc.active;
      if(simulating||suggesting)status(calc.message);
      // Each reload runs once: if it fails, its error shows and Calculate isn't held by a retry on every poll.
      if(lastSuggestions&&!suggesting){lastSuggestions=false;await holding(async()=>{await save();await load();status(calc.message);});}
      lastSuggestions=suggesting;
      if(lastSimulation&&!simulating){
        const target=id(), fresh=await api.get(endpoint());
        if(disposed||target!==id())return;
        profile=fresh;renderResults();status(calc.message);
      }
      lastSimulation=simulating;
      if(calculating)status(calc.message);
      // The first reload of a finished calculation holds Calculate. If it fails, its error shows and later polls
      // retry it (a few times) without holding Calculate.
      if(lastCalculation&&!calculating){lastCalculation=false;finishedRun={state:calc,tries:0};}
      if(finishedRun&&!calculating){
        const run=finishedRun, done=run.state, reload=async()=>{
          const target=id();
          await save();
          // Calculate or a character switch meanwhile drops this run, so its result isn't shown over theirs.
          if(disposed||target!==id()||finishedRun!==run)return;
          if(done.profile===target&&done.status==='complete'&&done.result_id){
            selectedResult=done.result_id;showTab('results');
          }
          await load();status(done.message);
          if(finishedRun===run)finishedRun=null;
        };
        run.tries++;
        // The last try gives up afterwards, whether or not it worked.
        try{await (run.tries===1?holding(reload):reload());}
        finally{if(run.tries>=RELOAD_TRIES&&finishedRun===run)finishedRun=null;}
      }
      if(disposed||generation!==pollGeneration)return;
      lastCalculation=calculating;
      await followScanReadings();
      if(disposed||generation!==pollGeneration)return;
      if(!calc.active&&!dirty&&!pending)await api.post(`/api/characters/${id()}/progression`,{});
    }catch(e){if(!disposed)status(e.message);}finally{
      polling=false;
      // A poll that left before its reload ran must not leave Calculate held.
      if(reloading){reloading=false;if(!disposed)setCalculate();}
    }
  }
  if(!characters.length){status('Add a character profile first.');q('#sc-scan').disabled=true;setCalculate();return ()=>{disposed=true;focusWatch.abort();window.removeEventListener('portrait-refreshed',onPortrait);suggestions.dispose();disposeTooltips();};}
  // The queue is read before the profile, so a reading that lands in between is still reloaded.
  scanReads=await readQueue(id()).catch(()=>null);
  await load();
  showTab(activeTab);
  const timer=setInterval(tick,1200);tick();
  const cleanup=()=>{disposed=true;focusWatch.abort();swap.dispose();hyper.dispose();hexaStat.dispose();window.removeEventListener('portrait-refreshed',onPortrait);suggestions.dispose();disposeTooltips();clearInterval(timer);clearTimeout(saveTimer);if(dirty)void save().catch(()=>{});if(portrait)URL.revokeObjectURL(portrait);for(const u of urls.values())URL.revokeObjectURL(u);};
  cleanup.showResult=async result=>{
    await save();if(disposed)return false;
    selectedResult=result;await load();if(disposed)return false;
    showTab('results');
  };
  return cleanup;
}
