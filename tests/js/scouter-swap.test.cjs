const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const scouter=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter.js'),'utf8');

test('the Item Swap tab is registered everywhere the Scouter tabs are listed',()=>{
 assert.match(scouter,/\['results','simulator','swap','hyper','hexastat','suggestions','efficiencies'\]\.includes\(/);
 assert.equal(scouter.match(/\['inputs','results','simulator','swap','hyper','hexastat','suggestions','efficiencies'\]/g).length,2);
 assert.match(scouter,/id="sc-tab-swap" role="tab" aria-controls="sc-panel-swap" data-sc-tab="swap">Item Swap</);
 assert.match(scouter,/<section id="sc-panel-swap" role="tabpanel" aria-labelledby="sc-tab-swap">/);
 assert.match(scouter,/swap\.setBusy\(!!calc\.active\)/);
 assert.match(scouter,/swap\.update\(profile,selectedResult\)/);
});

// The markup app.js produced before the grid moved into a shared component.
function legacyGrid({selected,profile,slots,slot,page,flameIcon,refresh,esc,human}){
 return `<div class="equip-grid"><img class="portrait" src="/api/characters/${selected}/portrait" alt="${esc(profile.name)}">${refresh}${Object.entries(slots).map(([key,pos])=>{const saved=profile.equipment[key],scanned=page==='flame'?saved?.stats:saved?.potential;return `<button class="equip-slot ${key===slot?'selected':''} ${page!=='flame'?esc(saved?.potential?.rank||''):''}" data-slot="${key}" style="left:${pos.x}px;top:${pos.y}px" aria-label="${esc(human(key))}">${saved?.name||saved?.occupied?`<img src="/api/characters/${selected}/equipment/${key}/icon?t=${encodeURIComponent(saved?.updated||profile.equipment_captured||'')}" alt="${esc(human(key))}">`:esc(human(key))}${page==='flame'&&scanned?`<span class="score with-flame">${flameIcon}${saved.flame_score?.toFixed(1)||'0.0'}</span>`:['equipment','starforce'].includes(page)&&saved?.starforce?.status==='scanned'?`<span class="score">${saved.starforce.stars}*</span>`:''}</button>`}).join('')}</div>`;
}

test('the shared equipment grid renders the existing pages unchanged',async()=>{
 const {equipGrid,slotLabel}=await import('../../web/components/equip_grid.js');
 const {escapeHtml:esc}=await import('../../web/ui.js');
 const slots={ring_1:{x:0,y:0},hat:{x:225,y:0},pendant_2:{x:45,y:180},medal:{x:270,y:225}};
 const profile={name:'Tekky <ru>',equipment_captured:'2026-10-24',equipment:{
  ring_1:{name:'Endless Terror',updated:'u1',potential:{rank:'Legendary'},starforce:{status:'scanned',stars:23}},
  hat:{name:'Eternal Knight Helm',stats:[{name:'STR'}],flame_score:151.25,potential:{rank:'Unique'},starforce:{status:'scanned',stars:19}},
  pendant_2:{occupied:true},
 }};
 const flameIcon='<svg class="flame-icon"></svg>', refresh='<button class="portrait-refresh"></button>';
 for(const page of ['equipment','flame','starforce','potential'])for(const slot of ['hat','medal']){
  const expected=legacyGrid({selected:'abc',profile,slots,slot,page,flameIcon,refresh,esc,human:slotLabel});
  const actual=equipGrid({characterId:'abc',name:profile.name,slots,equipment:profile.equipment,captured:profile.equipment_captured,selected:slot,portraitExtra:refresh,
   slotClass:(key,saved)=>page!=='flame'?esc(saved?.potential?.rank||''):'',
   badge:(key,saved)=>page==='flame'&&saved?.stats?`<span class="score with-flame">${flameIcon}${saved.flame_score?.toFixed(1)||'0.0'}</span>`:['equipment','starforce'].includes(page)&&saved?.starforce?.status==='scanned'?`<span class="score">${saved.starforce.stars}*</span>`:''});
  assert.equal(actual,expected,`${page}/${slot}`);
 }
});

test('weapon, android and pocket slots render disabled with a reason',async()=>{
 const {equipGrid}=await import('../../web/components/equip_grid.js');
 const html=equipGrid({characterId:'abc',name:'x',slots:{weapon:{x:0,y:0},hat:{x:1,y:1}},equipment:{},selected:'hat',
  disabled:key=>key==='weapon'?'Weapon cannot be swapped':''});
 assert.match(html,/data-slot="weapon"[^>]*aria-disabled="true" title="Weapon cannot be swapped"/);
 assert.doesNotMatch(html,/data-slot="hat"[^>]*aria-disabled/);
});

const data={slots:['hat','ring_1','ring_2'],current:{hat:{item:'warrior:eternal-warrior-hat',stars:19},ring_1:{item:'giant-fear'},ring_2:{item:null}}};

test('a turned-off slot keeps its inputs and only enabled slots are swapped',async()=>{
 const {freshConfig,enabledSlots}=await import('../../web/pages/scouter-swap.js');
 const config=freshConfig(data);
 assert.deepEqual(enabledSlots(config),[]);
 config.slots.ring_1.candidate={item:'whisper-of-the-source',stars:22};
 config.slots.ring_1.enabled=true;config.slots.hat.enabled=true;
 assert.deepEqual(enabledSlots(config),['hat','ring_1']);
 config.slots.ring_1.enabled=false;
 assert.deepEqual(enabledSlots(config),['hat']);
 assert.deepEqual(config.slots.ring_1.candidate,{item:'whisper-of-the-source',stars:22});
 assert.equal(data.current.hat.stars,19);config.slots.hat.current.stars=22;assert.equal(data.current.hat.stars,19);
});

test('restoring a saved run brings back every slot and group, and fills new slots from the scan',async()=>{
 const {restoreConfig}=await import('../../web/pages/scouter-swap.js');
 const saved={slots:{ring_1:{enabled:false,current:{item:'giant-fear'},candidate:{item:'whisper-of-the-source'}},weapon:{enabled:true}},
  groups:[{id:'g',name:'Lose set',enabled:false,fields:{bossDmg:'-10'}}]};
 const config=restoreConfig(saved,data);
 assert.deepEqual(config.slots.ring_1,saved.slots.ring_1);
 assert.equal(config.slots.weapon,undefined);
 assert.deepEqual(config.slots.hat,{enabled:false,current:{item:'warrior:eternal-warrior-hat',stars:19},candidate:{}});
 assert.deepEqual(config.groups,saved.groups);
 config.groups[0].fields.bossDmg='5';assert.equal(saved.groups[0].fields.bossDmg,'-10');
 assert.deepEqual(restoreConfig(null,data).groups,[]);
});

test('a saved run that swapped a slot no longer swappable says so with its result',async()=>{
 const {retiredSlotsNote}=await import('../../web/pages/scouter-swap.js');
 const {showRunResult}=await import('../../web/pages/run-result.js');
 // Zero's secondary: saved before it was taken out of Item Swap.
 const saved={slots:{secondary:{enabled:true},hat:{enabled:true}}};
 const note=retiredSlotsNote(saved,data);
 assert.match(note,/>Secondary can no longer be swapped for this character\./);
 assert.match(retiredSlotsNote({slots:{secondary:{enabled:true},weapon:{enabled:true}}},data),/>Secondary, Weapon can no longer/);
 // Slots that were off, or can still be swapped, are not mentioned.
 assert.equal(retiredSlotsNote({slots:{secondary:{enabled:false},hat:{enabled:true}}},data),'');
 assert.equal(retiredSlotsNote(undefined,data),'');
 const score={before:1,after:2,fd_percent:1}, host={querySelector:()=>null};
 showRunResult(host,{config:saved,scores:{380:score,300:score}},{baseline:{},prefix:'x',filter:'',note:r=>retiredSlotsNote(r.config,data)});
 assert.ok(host.innerHTML.startsWith(note));
 const tab=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.match(tab,/note:run=>retiredSlotsNote\(run\.config,data\)/);
});

test('stars an item cannot have are left out of what is sent, and kept on the page',async()=>{
 const {freshConfig,restoreConfig,sentConfig}=await import('../../web/pages/scouter-swap.js');
 const items=[{id:'feather',starforce:false},{id:'astra',starforce:true}];
 const scan={slots:['hat'],items,current:{hat:{item:'feather',stars:10,potential:{atkPer:33}}}};
 // A fresh scan and Reset use freshConfig: scanned stars must not block the swap.
 const config=freshConfig(scan);
 assert.deepEqual(sentConfig(config,items).slots.hat.current,{item:'feather',potential:{atkPer:33}});
 // Comparing with an item that takes no stars, then going back, keeps the typed stars.
 config.slots.hat.candidate={item:'astra',stars:22};
 config.slots.hat.candidate.item='feather';
 assert.deepEqual(sentConfig(config,items).slots.hat.candidate,{item:'feather'});
 config.slots.hat.candidate.item='astra';
 assert.deepEqual(sentConfig(config,items).slots.hat.candidate,{item:'astra',stars:22});
 config.slots.hat.candidate={item:'custom',stars:5};
 assert.deepEqual(sentConfig(config,items).slots.hat.candidate,{item:'custom',stars:5});
 const saved={slots:{hat:{enabled:true,current:{item:'feather',stars:10},candidate:{item:'astra',stars:15}}},groups:[]};
 assert.deepEqual(sentConfig(restoreConfig(saved,scan),items).slots.hat,
  {enabled:true,current:{item:'feather'},candidate:{item:'astra',stars:15}});
});

test('previews and simulations send the config without unusable stars',()=>{
 const tab=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.match(tab,/swap\/preview`,\{result_id:baseline\.id,config:sentConfig\(config,data\.items\)\}/);
 assert.match(tab,/onRun\(baseline\.id,sentConfig\(config,data\.items\)\)/);
});

test('only a simulation saves a swap: the tab keeps no draft in browser storage, and swaps can be deleted',()=>{
 const tab=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.doesNotMatch(tab,/localStorage\.setItem/);
 assert.match(tab,/id="sc-swap-delete"/);
 assert.match(scouter,/api\.delete\(`\$\{endpoint\(\)\}\/history\/\$\{encodeURIComponent\(resultId\)\}\/swaps\/\$\{encodeURIComponent\(runId\)\}`\)/);
});

test('a reopened saved swap is not reported as changed when the server sorted its keys',async()=>{
 const {restoreConfig,sameConfig}=await import('../../web/pages/scouter-swap.js');
 const onScreen=restoreConfig({slots:{ring_1:{enabled:true,current:{item:'giant-fear'},candidate:{stars:22,item:'whisper-of-the-source'}}},groups:[]},data);
 const fromServer={groups:[],slots:{ring_1:{candidate:{item:'whisper-of-the-source',stars:22},current:{item:'giant-fear'},enabled:true}}};
 assert.ok(sameConfig(restoreConfig(fromServer,data),onScreen));
 onScreen.slots.ring_1.candidate.stars=21;
 assert.ok(!sameConfig(restoreConfig(fromServer,data),onScreen));
});

test('swaps saved with a Lose group reopen as negative values; Gain groups keep their values',async()=>{
 const {restoreConfig}=await import('../../web/pages/scouter-swap.js');
 const config=restoreConfig({slots:{},groups:[
  {id:'a',name:'Lose',enabled:true,mode:'lose',fields:{bossDmg:'10',atk:'',criDmg:'-2'}},
  {id:'b',name:'Gain',enabled:true,mode:'gain',fields:{bossDmg:'5'}},
  {id:'c',name:'New',enabled:true,fields:{bossDmg:'-3'}}]},data);
 assert.deepEqual(config.groups,[
  {id:'a',name:'Lose',enabled:true,fields:{bossDmg:'-10',atk:'',criDmg:'2'}},
  {id:'b',name:'Gain',enabled:true,fields:{bossDmg:'5'}},
  {id:'c',name:'New',enabled:true,fields:{bossDmg:'-3'}}]);
});

test('copy from current brings over stars, flames and potential, and item extras only for the same item',async()=>{
 const {copiedCandidate}=await import('../../web/pages/scouter-swap.js');
 const current={item:'warrior:astra-force-shield',scanned_name:'Astra Force Shield',stars:18,flame:{str:1},potential:{atkPer:33},
  variant:{stage:2,version:1},addons:{rfs_infused:1},pick_variant:true};
 const same=copiedCandidate(current,{});
 assert.deepEqual(same,{item:'warrior:astra-force-shield',stars:18,flame:{str:1},potential:{atkPer:33},addons:{rfs_infused:1},variant:{stage:2,version:1}});
 same.potential.atkPer=36;assert.equal(current.potential.atkPer,33);
 assert.deepEqual(copiedCandidate(current,{item:'warrior:ruin-force-shield',stars:5}),
  {item:'warrior:ruin-force-shield',stars:18,flame:{str:1},potential:{atkPer:33}});
 assert.deepEqual(copiedCandidate({item:null},{}),{item:null});
});

test('renting sets only the ticked pieces and turns their slots on',async()=>{
 const {freshConfig,applyRentals}=await import('../../web/pages/scouter-swap.js');
 const config=freshConfig({slots:['face','ring_1','ring_2','totem_1'],current:{face:{item:'lotus-mark'},ring_1:{item:'giant-fear'}}});
 assert.equal(applyRentals(config,[{id:'red-beryl-face',name:'Red Beryl Face Accessory',target:'face'},{id:'arthur-totem',name:'Arthur Totem',target:'totem_1'}]),'');
 assert.deepEqual(config.slots.face,{enabled:true,current:{item:'lotus-mark'},candidate:{item:'red-beryl-face'}});
 assert.deepEqual(config.slots.totem_1.candidate,{item:'arthur-totem'});
 assert.equal(config.slots.ring_1.enabled,false);
 assert.deepEqual(config.slots.ring_1.candidate,{});
});

test('renting two pieces into one slot changes nothing and names both',async()=>{
 const {freshConfig,applyRentals}=await import('../../web/pages/scouter-swap.js');
 const config=freshConfig({slots:['ring_1','ring_2'],current:{}});
 const before=JSON.stringify(config);
 const error=applyRentals(config,[{id:'finite-red-beryl-ring',name:'Finite Red Beryl Ring',target:'ring_1'},{id:'infinite-red-beryl-ring',name:'Infinite Red Beryl Ring',target:'ring_1'}]);
 assert.match(error,/Finite Red Beryl Ring and Infinite Red Beryl Ring both go in the same slot/);
 assert.equal(JSON.stringify(config),before);
});

test('rented totems keep a worn copy in place and fill empty slots before worn ones',async()=>{
 const {totemTargets}=await import('../../web/pages/scouter-swap.js');
 const rentals=[{id:'arthur-totem',slot:'totem'},{id:'flash-totem',slot:'totem'},{id:'red-beryl-totem',slot:'totem'},
   {id:'red-beryl-face',slot:'face'}];
 const slots=['totem_1','totem_2','totem_3'];
 const config=current=>({slots:Object.fromEntries(slots.map((s,i)=>[s,{current:current[i]}]))});
 // Arthur is worn in totem_2: it stays there, and the others take the empty slots.
 assert.deepEqual(totemTargets(config([{item:null},{item:'arthur-totem'},{item:'jade-kettle-totem'}]),rentals,slots),
   {'arthur-totem':'totem_2','flash-totem':'totem_1','red-beryl-totem':'totem_3'});
 // An empty custom totem counts as an empty slot.
 const typed={item:'custom',custom_base:{str:'20'},custom_force:{}}, blank={item:'custom',custom_base:{},custom_force:{}};
 assert.deepEqual(totemTargets(config([typed,blank,typed]),rentals.slice(2),slots),{'red-beryl-totem':'totem_2'});
});

test('a rented ring can be the paired ring instead of taking a slot',async()=>{
 const {applyRentals,PAIRED,restoreConfig}=await import('../../web/pages/scouter-swap.js');
 const config={slots:{ring_4:{enabled:false,current:{item:'ring-of-restraint'},candidate:{}}},groups:[]};
 assert.equal(applyRentals(config,[{id:'finite-red-beryl-ring',target:'ring_4'},{id:'infinite-red-beryl-ring',target:PAIRED}]),'');
 assert.deepEqual(config.paired,{item:'infinite-red-beryl-ring'});
 assert.equal(config.slots.ring_4.candidate.item,'finite-red-beryl-ring');
 assert.match(applyRentals(config,[{id:'a',name:'A',target:PAIRED},{id:'b',name:'B',target:PAIRED}]),/same slot/);
 // A saved swap keeps its paired ring.
 const data={slots:['ring_4'],current:{ring_4:{item:'ring-of-restraint'}}};
 assert.deepEqual(restoreConfig({slots:{},groups:[],paired:{item:'infinite-red-beryl-ring'}},data).paired,{item:'infinite-red-beryl-ring'});
 assert.equal('paired' in restoreConfig({slots:{},groups:[]},data),false);
});

test('the rent dialog asks for default slots from the gear on screen, and delete dialogs keep their calculation',()=>{
 const tab=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.match(tab,/rentals=await api\.post\(`\/api\/scouter\/characters\/\$\{encodeURIComponent\(target\)\}\/swap\/rentals`,\{config\}\)/);
 assert.match(tab,/function showRentals\(rentals\)/);
 assert.doesNotMatch(tab.slice(tab.indexOf('function showRentals')),/data\.rentals/);
 for(const name of ['scouter-swap.js','scouter-simulator.js','scouter-optimizer.js']){
  const page=fs.readFileSync(path.join(__dirname,'../../web/pages',name),'utf8');
  assert.match(page,/const baselineId=(state\.)?baseline\.id;/,name);
  assert.match(page,/remove:\(\)=>onDeleteRun\(baselineId,run\.id\)/,name);
 }
});

test('a current totem is worn when it is listed or a custom one has something typed in',async()=>{
 const {totemWorn}=await import('../../web/pages/scouter-swap.js');
 assert.equal(totemWorn({item:null}),false);
 assert.equal(totemWorn(undefined),false);
 assert.equal(totemWorn({item:'custom',custom_base:{},custom_force:{}}),false);
 assert.equal(totemWorn({item:'custom',custom_base:{str:'0'},custom_force:{arcane:'10'}}),true);
 assert.equal(totemWorn({item:'jade-kettle-totem'}),true);
});

test('the rent dialog warns when no current totem is set, and rentals say Reboot',()=>{
 const page=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.match(page,/data\.totems\.some\(s=>totemWorn\(config\.slots\[s\]\?\.current\)\)\?'':'<p class="sub" data-rent-totem-note>/);
 assert.match(page,/No bonus potential on Reboot worlds\./);
 assert.doesNotMatch(page,/Heroic/);
});

test('the rental note and set summary follow the baseline the preview used',()=>{
 const page=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.match(page,/const interactive = \(\) => preview\?\.interactive \?\? data\.interactive;/);
 assert.match(page,/\$\{interactive\(\)\?` Bonus potential/);
 assert.doesNotMatch(page,/data\.interactive\?/);
 // A preview refreshes the rental notes already on screen.
 assert.match(page,/preview=result;previewing=false;\s*renderSummary\(\);\s*for\(const note of view\.querySelectorAll\('\[data-rental-note\]'\)\)/);
 assert.match(page,/preview\?\.weapon_saved===false\?' \(from your latest gear scan/);
});

test('Rent Red Beryl gear is held while a Scouter job runs, also after its request returns',()=>{
 const source=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-swap.js'),'utf8');
 assert.ok(source.includes("view.querySelectorAll('#sc-swap-history,#sc-swap-baseline,#sc-swap-reset,#sc-swap-delete,#sc-swap-rent')"));
 assert.ok(source.includes("finally{if(q('#sc-swap-rent'))q('#sc-swap-rent').disabled=busy;}"));
});

test('a set-up swap keeps its items but compares against newly scanned gear',async()=>{
 const {onNewGear}=await import('../../web/pages/scouter-swap.js');
 const data={slots:['hat','ring_1'],current:{hat:{item:'new-hat'},ring_1:{item:'new-ring'}}};
 const config={slots:{hat:{enabled:true,current:{item:'old-hat'},candidate:{item:'wanted',stars:'22'}},gone:{enabled:true,current:{},candidate:{}}},groups:[{id:'g'}],paired:{item:'p'}};
 assert.deepEqual(onNewGear(config,data),{slots:{hat:{enabled:true,current:{item:'new-hat'},candidate:{item:'wanted',stars:'22'}},ring_1:{enabled:false,current:{item:'new-ring'},candidate:{}}},groups:[{id:'g'}],paired:{item:'p'}});
});
