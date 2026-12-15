const {test}=require('node:test');
const assert=require('node:assert/strict');

const saved={'stat.level':'285','stat.arcaneForce':'1320','stat.authenticForce':'110','special.restraintRing':'4',
  'special.continuosRing':'0','special.weaponRing':'0','doping.nobless.0':'15','doping.noblessBoss':true,
  'doping.stat':'30','doping.urus':true,'doping.fish':false,'doping.apple':true,'doping.legendHero':false,
  'doping.legendHp':false,'doping.championAll':'5'};

test('character settings list the level, force, ring skills and every saved buff',async()=>{
 const {settingRows}=await import('../../web/pages/scouter-simulator.js');
 const rows=settingRows(saved);
 const paths=rows.map(r=>r.path);
 for(const path of ['stat.level','stat.arcaneForce','stat.authenticForce','special.restraintRing','special.continuosRing',
   'doping.nobless.0','doping.stat','doping.urus','doping.apple','doping.championAll'])assert.ok(paths.includes(path),path);
 assert.equal(rows.find(r=>r.path==='special.restraintRing').max,6);
 assert.equal(rows.find(r=>r.path==='doping.urus').check,true);
 // Demon Avenger's Legendary Hero Potion is the HP one.
 const avenger={name:'Demon Avenger'};
 assert.ok(settingRows(saved,avenger).some(r=>r.path==='doping.legendHp'));
 assert.ok(!settingRows(saved,avenger).some(r=>r.path==='doping.legendHero'));
});

test('only changed settings are kept, and buffs that cannot stack turn each other off',async()=>{
 const {changeSetting}=await import('../../web/pages/scouter-simulator.js');
 let settings=changeSetting({},saved,'stat.arcaneForce','1300');
 assert.deepEqual(settings,{'stat.arcaneForce':'1300'});
 settings=changeSetting(settings,saved,'stat.arcaneForce','1320');
 assert.deepEqual(settings,{});
 // Fish and Onyx Apple share a group: turning Fish on turns the apple off, and turning it off brings it back.
 const auto=new Map();
 settings=changeSetting({},saved,'doping.fish',true,auto);
 assert.deepEqual(settings,{'doping.fish':true,'doping.apple':false});
 assert.deepEqual(changeSetting(settings,saved,'doping.fish',false,auto),{});
 // An apple the player turned off themselves stays off.
 const mine=new Map();
 settings=changeSetting({},saved,'doping.apple',false,mine);
 settings=changeSetting(settings,saved,'doping.fish',true,mine);
 assert.deepEqual(changeSetting(settings,saved,'doping.fish',false,mine),{'doping.apple':false});
 // An apple the player turned on comes back on, not to the saved value: here saved off, then on, then on again.
 const savedOff={...saved,'doping.apple':false}, picked=new Map();
 settings=changeSetting({},savedOff,'doping.apple',true,picked);
 settings=changeSetting(settings,savedOff,'doping.fish',true,picked);
 assert.deepEqual(settings,{'doping.fish':true});
 assert.deepEqual(changeSetting(settings,savedOff,'doping.fish',false,picked),{'doping.apple':true});
 // Three in one group: turning one off restores only what it displaced, never two buffs that cannot stack.
 const chain=new Map(), fishOn={...saved,'doping.fish':true,'doping.apple':false,'doping.cake':false};
 settings=changeSetting({},fishOn,'doping.cake',true,chain);
 assert.deepEqual(settings,{'doping.cake':true,'doping.fish':false});
 settings=changeSetting(settings,fishOn,'doping.apple',true,chain);
 assert.deepEqual(settings,{'doping.apple':true,'doping.fish':false});
 settings=changeSetting(settings,fishOn,'doping.apple',false,chain);
 assert.deepEqual(settings,{'doping.cake':true,'doping.fish':false});
 assert.deepEqual(changeSetting(settings,fishOn,'doping.cake',false,chain),{});
 // A guild skill at level 0 turns its flag off too.
 assert.deepEqual(changeSetting({},saved,'doping.nobless.0','0'),{'doping.nobless.0':'0','doping.noblessBoss':false});
 // Back at the saved level, the flag is the saved one even where the save had it off at a level above 0.
 const off={...saved,'doping.noblessBoss':false};
 settings=changeSetting({},off,'doping.nobless.0','10');
 assert.deepEqual(settings,{'doping.nobless.0':'10','doping.noblessBoss':true});
 assert.deepEqual(changeSetting(settings,off,'doping.nobless.0','15'),{});
});

test('the Simulator leaves out tiles for buffs the saved calculation has no input for',async()=>{
 const {buffTiles,ringTiles}=await import('../../web/pages/scouter-inputs.js');
 const include=p=>Object.hasOwn(saved,p);
 const sim=buffTiles(saved,false,{attr:'sim-setting',include});
 assert.match(sim,/data-sim-setting="doping\.urus"/);
 // Sayram's Elixir is a buff tile on the Inputs tab, but this save has no input for it.
 assert.match(buffTiles(saved,false),/data-path="doping\.sayram"/);
 assert.doesNotMatch(sim,/doping\.sayram/);
 assert.doesNotMatch(ringTiles(saved,{include:()=>false}),/sc-site-tile/);
});

test('the Simulator buff tiles are the Inputs tab tiles with their own ids and attribute',async()=>{
 const {buffTiles}=await import('../../web/pages/scouter-inputs.js');
 const inputs=buffTiles(saved,false), sim=buffTiles(saved,false,{attr:'sim-setting',prefix:'sc-set-',title:true,
   changed:p=>p==='doping.urus',note:p=>p==='doping.urus'?'saved off':''});
 assert.match(inputs,/data-path="doping\.urus"/);
 assert.doesNotMatch(inputs,/ title=/);
 assert.match(sim,/id="sc-set-doping\.urus" type="checkbox" role="switch" data-sim-setting="doping\.urus"/);
 assert.match(sim,/sc-sim-changed" data-sc-tooltip="Ursus buff · saved off" title="Ursus buff · saved off"/);
 assert.equal((inputs.match(/sc-site-tile /g)||[]).length,(sim.match(/sc-site-tile /g)||[]).length);
});

test('the Simulator HEXA tiles are the Inputs tab ones, for the skills this class has and the save holds',async()=>{
 const {hexaTiles,renderInputs}=await import('../../web/pages/scouter-inputs.js');
 const {settingRows}=await import('../../web/pages/scouter-simulator.js');
 const core=(title,url)=>({title,english_title:title,url});
 const info={name:'Hero',main:'STR',sub:'DEX',sub2:'',cores:{skillCore1:core('Origin','/a/Hero_1.png'),masteryCore1:core('Mastery','/a/Hero_2.png'),skillCore3:core('Unreleased','')}};
 const values={'hexa.skillCore1':'30','hexa.masteryCore1':'29','hexa.skillCore3':'0','huntSkill.erdaShower':'19'};
 const include=p=>Object.hasOwn(values,p), order=html=>[...html.matchAll(/data-[a-z-]+="((?:hexa|huntSkill)\.\w+)"/g)].map(m=>m[1]);
 const sim=hexaTiles(values,info,{attr:'sim-setting',prefix:'sc-set-',title:true,include});
 assert.deepEqual(order(sim),['hexa.masteryCore1','hexa.skillCore1','huntSkill.erdaShower']);
 assert.match(sim,/id="sc-set-hexa\.skillCore1" data-sim-setting="hexa\.skillCore1"[^>]* max="30"[^>]* value="30"/);
 assert.deepEqual(order(renderInputs({class_info:info,scanned:{}},values,{})),['hexa.hexaStat','hexa.masteryCore1','hexa.skillCore1','huntSkill.erdaShower','huntSkill.solJanus']);
 // A saved run names them too.
 const rows=settingRows(values,info).filter(r=>r.group==='HEXA');
 assert.deepEqual(rows.map(r=>r.path),order(sim));
 assert.match(rows[1].label,/level$/);
});

test('the Simulator ring tiles are the Inputs tab Oz ring tiles',async()=>{
 const {ringTiles}=await import('../../web/pages/scouter-inputs.js');
 const sim=ringTiles(saved,{attr:'sim-setting',prefix:'sc-set-',title:true});
 for(const key of ['restraintRing','weaponRing','continuosRing'])
  assert.match(sim,new RegExp(`id="sc-set-special\\.${key}" data-sim-setting="special\\.${key}"[^>]* max="6"`));
 assert.match(sim,/seedring_restraint\.png/);
 assert.match(ringTiles(saved),/data-path="special\.restraintRing"/);
});

test('saved simulations can be deleted like saved swaps and checks',()=>{
 const fs=require('node:fs'),path=require('node:path');
 const sim=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-simulator.js'),'utf8');
 const scouter=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter.js'),'utf8');
 // Beside the saved list, shown only while a saved run is picked.
 assert.match(sim,/id="sc-sim-history"[^]*?<\/label><button class="btn sc-delete-snapshot" id="sc-sim-delete"/);
 assert.match(sim,/q\('#sc-sim-delete'\)\.hidden=!picker\.selected;/);
 assert.match(sim,/remove:\(\)=>onDeleteRun\(baselineId,run\.id\)/);
 assert.match(scouter,/api\.delete\(`\$\{endpoint\(\)\}\/history\/\$\{encodeURIComponent\(resultId\)\}\/simulations\/\$\{encodeURIComponent\(runId\)\}`\)/);
 // Once deleted, a failed refresh is a toast, not an error in the dialog that offers to delete again.
 assert.match(scouter,/const reloadAfterDelete=\(\)=>load\(\)\.catch\(error=>toast\(error\.message,'danger'\)\);/);
 assert.equal((scouter.match(/onDeleteRun:async\(resultId,runId\)=>\{\s*await api\.delete\([^\n]*\);\s*reloadAfterDelete\(\);/g)||[]).length,4);
});

test('each saved list and its Delete button wrap together and stay on the right',()=>{
 const fs=require('node:fs'),path=require('node:path');
 for(const name of ['scouter-simulator.js','scouter-swap.js','scouter-optimizer.js']){
  const page=fs.readFileSync(path.join(__dirname,'../../web/pages',name),'utf8');
  assert.match(page,/<div class="sc-saved"><label>Saved [^<]*<select[^>]*><\/select><\/label><button class="btn sc-delete-snapshot"[^>]*>[^<]*<\/button><\/div>/,name);
 }
 const css=fs.readFileSync(path.join(__dirname,'../../web/styles/app.css'),'utf8');
 assert.match(css,/\.sc-saved \{ display:flex;[^}]*margin-left:auto;[^}]*max-width:100%; \}/);
 // A fixed cap inside the group: a percentage would let the group size itself from the whole run name.
 assert.match(css,/\.sc-saved > label \{ max-width:420px; \}/);
});
