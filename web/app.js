import {mountRoster} from './roster.js';
import {mountFlameBreakdown} from './flame_breakdown.js';
import {mountSections} from './sections.js';
import {openFlameEditor} from './flame_editor.js';
import {mountHeader} from './header.js';
import {pageScroller} from './viewport.js';
import {mountHome} from './home.js';
import {mountProgression} from './progression.js';
import {mountPotentialWeights} from './potential_weights.js';
import {api} from './api.js';
import {escapeHtml as esc,toast,capNumbersWhileTyping} from './ui.js';
import {mountScouter} from './pages/scouter.js';
import {watchScouterCompletion} from './scouter_completion.js';
import {mountHexa} from './pages/hexa.js';
import {mountBossing} from './pages/bossing.js';
import {mountQuanah} from './pages/quanah.js';
import {mountUpdates} from './updates.js';
import {openGuide,openEquipmentGuide} from './guide.js';
import {mountEnhancement,flameIcon} from './enhancement.js';
import {potentialMarkup} from './components/potential.js';
import {createPotentialTooltip} from './components/potential_tooltip.js';
import {createFlameTooltip} from './components/flame_tooltip.js';
import {createGearTooltip} from './components/gear_tooltip.js';
import {mountFlameWeights} from './flame_weights.js';
import {refreshButton} from './portrait.js';
import {equipGrid} from './components/equip_grid.js';
// Capped whole-number fields never show a value above their max.
capNumbersWhileTyping();
let renderEpoch=0;
const view=document.querySelector('#view');
let page='home',dispose=null,slot='hat',selected=localStorage.getItem('hascone.character');
let scouterResult=null;
const human=s=>s.replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
async function render(){
 const epoch=++renderEpoch;
 view.dataset.sectionPage=page;
 if(view.beforeLeave&&!(await view.beforeLeave()))return;
 if(dispose){dispose();dispose=null;}view.beforeLeave=null;view.className='';
 const all=await api.get('/api/characters');
 if(epoch!==renderEpoch)return;
 if(!all.profiles.some(p=>p.id===selected))selected=all.default_character;
 roster.update(all.profiles,selected,page==='quanah'?'quanah':null);
 document.querySelector('#character').innerHTML=all.profiles.map(p=>`<option value="${p.id}" ${p.id===selected?'selected':''}>${esc(p.name)} &middot; ${esc(p.class)}</option>`).join('');
 document.querySelector('#character').disabled=!all.profiles.length;
 document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('btn-primary',b.dataset.page===page));
 // Quanah is seasonal and character-agnostic, so it opens even with no characters.
 if(page==='quanah'){
  const host=document.createElement('div');view.replaceChildren(host);
  const cleanup=await mountQuanah(host);
  if(epoch!==renderEpoch)cleanup();else dispose=cleanup;
  return;
 }
 if(!selected){view.innerHTML='<section class="empty"><h1>Your characters, clearly measured.</h1><p class="sub">Scan flames, potentials and character stats. Compare gains with Scouter.</p><p>Add your first character to begin.</p><button class="btn btn-primary" id="first-add">+ Add character</button></section>';document.querySelector('#first-add').onclick=()=>document.querySelector('#add-dialog').showModal();return;}
 localStorage.setItem('hascone.scouter.character',selected);
 if(page==='home'){const host=document.createElement('div');view.replaceChildren(host);await mountHome(host,id=>navigate('equipment',id),async()=>{await render();if(selected)localStorage.setItem('hascone.character',selected);else{localStorage.removeItem('hascone.character');localStorage.removeItem('hascone.scouter.character');}});return;}
 if(page==='scouter'){
  const resultId=scouterResult;scouterResult=null;
  const cleanup=await mountScouter(view,{resultId});
  if(epoch!==renderEpoch)cleanup();else dispose=cleanup;
  return;
 }
 if(page==='bossing'){
  const host=document.createElement('div');view.replaceChildren(host);
  const cleanup=await mountBossing(host,selected,id=>navigate('bossing',id).catch(toast));
  if(epoch!==renderEpoch)cleanup();else dispose=cleanup;
  return;
 }
 if(page==='hexa'){
  const host=document.createElement('div');view.replaceChildren(host);
  const cleanup=await mountHexa(host,selected);
  if(epoch!==renderEpoch)cleanup();else dispose=cleanup;
  return;
 }
 const profile=await api.get('/api/characters/'+selected);
 if(epoch!==renderEpoch)return;
 const slots=all.layout.slots;if(!slots[slot])slot=Object.keys(slots)[0];
 let item=profile.equipment[slot]||{},pot=item.potential;
 const detailMarkup=()=>`<h2>${esc(human(slot))}</h2><h3>${esc(item.name||'Not scanned yet')}</h3>${page==='equipment'?`<p class="sub">${item.flameable===false?'No flames':item.stats?'Flame score '+item.flame_score?.toFixed(1):'Flames not scanned'} / ${item.cubeable===false?'No potential':item.potential?.rank||'Potential not scanned'}</p>`:''}<p class="sub">${item.required_level?'Level '+item.required_level:'Item level unknown'}${item.starforce?.status==='scanned'?' / '+item.starforce.stars+' stars':item.starforce?.status==='not_applicable'?' / No Star Force':item.starforce?' / Stars not scanned':''}</p>${page==='equipment'&&item.stats?.length?`<div class="slot-lines" data-flame-summary><strong>Flames / ${item.flame_score?.toFixed(1)} score</strong>${item.stats.map(s=>`<p>${esc(s.name)} +${s.value}${s.percent?'%':''}</p>`).join('')}</div>`:''}${page==='starforce'?'':`<div class="slot-lines" ${page==='flame'?'data-flame-summary':''}>${page==='flame'?(item.stats?item.stats.map(s=>`<p>${esc(s.name)} <strong>+${s.value}${s.percent?'%':''}</strong></p>`).join('')+'<p>Flame score <strong>'+item.flame_score.toFixed(1)+'</strong></p>':'No flame saved for this slot.'):(pot?`${potentialMarkup(item)}<p>${esc(item.equivalent?.label||'Equivalent')}: <strong>${item.equivalent?.value?.toFixed(2)??'Unavailable'}%</strong></p><p class="sub">${esc(item.equivalent?.formula||'')}</p>`:'No potential saved for this slot.')}</div>`}${page==='flame'&&item.name&&(item.flameable??slots[slot].flameable)!==false?'<button class="btn" id="edit-flame">Edit flame stats</button>':''}<div id="flame-breakdown"></div><div id="enhancement-selected" class="selected-costs"></div>${item.updated?`<p class="sub">Last saved ${esc(new Date(item.updated).toLocaleString())}</p>`:''}`;
 view.innerHTML=`<div class="intro"><h1>${page==='equipment'?'Equipment':page==='flame'?'Flame':page==='starforce'?'Star Force':'Potential'} scanner</h1><p>Capture your equipment, then hover each item. Stars, flames and potentials are saved together.</p></div><div class="gear-layout"><section class="profile-panel">${equipGrid({characterId:selected,name:profile.name,slots,equipment:profile.equipment,captured:profile.equipment_captured,selected:slot,portraitExtra:profile.custom?'':refreshButton(selected,profile.name),slotClass:(key,saved)=>page!=='flame'?esc(saved?.potential?.rank||''):'',badge:(key,saved)=>page==='flame'&&saved?.stats?`<span class="score with-flame">${flameIcon}${saved.flame_score?.toFixed(1)||'0.0'}</span>`:['equipment','starforce'].includes(page)&&saved?.starforce?.status==='scanned'?`<span class="score">${saved.starforce.stars}*</span>`:''})}<p class="sub">${page==='flame'?'Numbers show flame score.':['equipment','starforce'].includes(page)?'Numbers show stars. Colored borders show potential tier.':'Borders show potential tier. Hover to see saved lines.'}</p><div class="actions"><button class="btn" id="scan-all">Scan equipped gear…</button><button id="scan-level" class="btn btn-primary">Scan ${esc(human(slot))}</button></div><div id="enhancement-totals" class="profile-costs"></div></section><div class="gear-work"><section class="detail-panel">${detailMarkup()}</section><div id="enhancement-panels"></div></div></div>`;
 const selectGear=key=>{
  const x=pageScroller().scrollLeft,y=pageScroller().scrollTop;
  slot=key;item=profile.equipment[slot]||{};pot=item.potential;
  view.querySelector('.detail-panel').innerHTML=detailMarkup();
  view.querySelector('#scan-level').textContent='Scan '+human(slot);
  view.querySelectorAll('[data-slot]').forEach(b=>b.classList.toggle('selected',b.dataset.slot===slot));
  bindDetail();dispose?.select?.(slot);
  pageScroller().scrollTo({left:x,top:y,behavior:'instant'});
 };
 const enhancement=mountEnhancement(view,{profile,page,slot,onSelect:selectGear});
 const tooltip=page==='flame'?createFlameTooltip(view,key=>profile.equipment[key]):page==='equipment'?createGearTooltip(view,key=>profile.equipment[key]?.name?profile.equipment[key]:null,key=>enhancement.combined(key)):createPotentialTooltip(view,key=>profile.equipment[key]?.potential?profile.equipment[key]:null);
 const progression=mountProgression(view,profile,page,()=>enhancement.refresh());
 dispose=()=>{enhancement();tooltip?.dispose();progression();};dispose.select=enhancement.select;
 async function refreshWeights(){
  const fresh=await api.get('/api/characters/'+profile.id);
  if(epoch!==renderEpoch)return;
  Object.assign(profile,fresh);
  selectGear(slot);
  view.querySelectorAll('[data-slot] .score').forEach(label=>{
   const gear=profile.equipment[label.closest('[data-slot]').dataset.slot];
   if(page==='flame'&&gear?.stats)label.innerHTML=flameIcon+gear.flame_score.toFixed(1);
  });
  await enhancement.refresh();
 }
 // Pinned to the bottom of the page, so the weight source is always visible.
 function weightsFooter(){const footer=document.createElement('div');footer.className='page-footer';footer.setAttribute('role','region');footer.setAttribute('aria-label','Weights');view.append(footer);return footer;}
 if(page==='flame') {
  const weights=document.createElement('div');weights.className='profile-costs';weights.dataset.collapsible='flame-weights';
  view.querySelector('#enhancement-totals').before(weights);
  mountFlameWeights(weights,profile,refreshWeights,weightsFooter());
 }
 if(page==='potential'){const weights=document.createElement('div');weights.dataset.collapsible='potential-weights';view.querySelector('#enhancement-totals').before(weights);mountPotentialWeights(weights,profile,refreshWeights,weightsFooter());}
 view.querySelectorAll('[data-slot]').forEach(b=>b.onclick=()=>selectGear(b.dataset.slot));
 function bindDetail(){
 if(['equipment','flame'].includes(page)&&item.stats?.length)mountFlameBreakdown(view.querySelector('#flame-breakdown'),profile.id,slot);
 document.querySelector('#edit-flame')?.addEventListener('click',()=>openFlameEditor(profile,slot,refreshWeights));
 document.querySelector('#scan-all').onclick=()=>openEquipmentGuide(selected,render);
 document.querySelector('#scan-level').onclick=()=>openGuide(selected,[{mode:'hover:'+slot,slot,label:human(slot),instruction:`Hover your ${human(slot)} in Equipment. Keep the full tooltip visible; stars, flames and potentials are read together.`}],render);
 }
 bindDetail();
}
async function navigate(nextPage,nextCharacter=selected,resultId=null){
 if(view.beforeLeave&&!(await view.beforeLeave())){document.querySelector('#character').value=selected;return false;}
 view.beforeLeave=null;selected=nextCharacter;page=nextPage;scouterResult=resultId;localStorage.setItem('hascone.character',selected);await render();pageScroller().scrollTo({top:0,behavior:'instant'});
}
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>navigate(b.dataset.page).catch(toast));
// Characters open their own pages; Home and seasonal pages fall back to Equipment.
const characterPage=()=>['home','quanah'].includes(page)?'equipment':page;
document.querySelector('#character').onchange=e=>navigate(characterPage(),e.target.value).catch(toast);
document.querySelector('#home').onclick=()=>navigate('home').catch(toast);
const settingsMenu=document.querySelector('#settings-menu');
window.addEventListener('blur',()=>{settingsMenu.open=false;});
document.addEventListener('pointerdown',e=>{if(!settingsMenu.contains(e.target))settingsMenu.open=false;});
document.addEventListener('keydown',e=>{if(e.key==='Escape')settingsMenu.open=false;});
document.querySelectorAll('[data-native]').forEach(b=>{b.disabled=!window.chrome?.webview;b.onclick=()=>{settingsMenu.open=false;window.chrome.webview.postMessage(b.dataset.native);};});
window.addEventListener('open-scouter',()=>navigate('scouter').catch(toast));
window.addEventListener('open-hexa',()=>navigate('hexa').catch(toast));
// The add dialog finds ranked characters through Nexon; custom mode tracks one Nexon doesn't list.
const addDialog=document.querySelector('#add-dialog'),addSub=document.querySelector('#add-sub'),customFields=document.querySelector('#custom-fields'),customButton=document.querySelector('#add-custom'),addSubmit=document.querySelector('#add-submit'),addError=document.querySelector('#add-error');
const FIND_SUB=addSub.textContent;
let customMode=false,choicesLoaded=false;
function setCustomMode(on){
 customMode=on;customFields.hidden=!on;customButton.hidden=on;document.querySelector('#add-find').hidden=!on;
 addSubmit.textContent=on?'Create character':'Find character';
 addSub.textContent=on?'For characters Nexon’s rankings don’t list. Enter their class, level and world yourself; Nexon is never asked.':FIND_SUB;
 ['#custom-class','#custom-level','#custom-world'].forEach(s=>document.querySelector(s).required=on);
 addError.textContent='';
}
addDialog.addEventListener('close',()=>setCustomMode(false));
document.querySelector('#add-cancel').onclick=()=>addDialog.close();
document.querySelector('#add-find').onclick=()=>setCustomMode(false);
customButton.onclick=async()=>{
 setCustomMode(true);
 if(choicesLoaded)return;
 try{
  // Classes and worlds come from the server, so the dialog offers exactly what it accepts.
  const [{classes},{worlds}]=await Promise.all([api.get('/api/classes'),api.get('/api/worlds')]);
  const classSelect=document.querySelector('#custom-class'),worldSelect=document.querySelector('#custom-world');
  classes.forEach(c=>classSelect.add(new Option(c.label,c.key)));
  for(const [label,heroic] of [['Heroic (Reboot)',true],['Interactive',false]]){
   const group=document.createElement('optgroup');group.label=label;
   worlds.filter(w=>w.heroic===heroic).forEach(w=>group.append(new Option(w.name,w.id)));
   worldSelect.append(group);
  }
  choicesLoaded=true;
 }catch(e){addError.textContent=e.message;}
};
document.querySelector('#add-form').onsubmit=async e=>{e.preventDefault();addSubmit.disabled=true;addError.textContent=customMode?'Creating character…':'Looking up character…';try{const name=document.querySelector('#new-name').value;const p=customMode?await api.post('/api/characters/custom',{name,class:document.querySelector('#custom-class').value,level:Number(document.querySelector('#custom-level').value),world_id:Number(document.querySelector('#custom-world').value)}):await api.post('/api/characters',{name});page='equipment';selected=p.id;localStorage.setItem('hascone.character',selected);addDialog.close();await render();await openEquipmentGuide(selected,render);}catch(e){addError.textContent=e.message;}finally{addSubmit.disabled=false;}};
window.addEventListener('scouter-guide',async e=>{try{page='scouter';await render();await openGuide(e.detail,await api.get('/api/characters/'+e.detail+'/steps'),render);}catch(e){toast(e.message);}});
window.addEventListener('character-selected',e=>{selected=e.detail;localStorage.setItem('hascone.character',selected);});
const roster=mountRoster(id=>navigate(characterPage(),id),()=>navigate('quanah'));
render().then(()=>watchScouterCompletion(async(character,resultId)=>{
 if(page==='scouter'&&selected===character&&dispose?.showResult){
  return dispose.showResult(resultId);
 }
 return navigate('scouter',character,resultId);
})).catch(toast);

mountHeader();
mountUpdates();
mountSections(view);
