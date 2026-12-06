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
 assert.ok(settingRows(saved,true).some(r=>r.path==='doping.legendHp'));
 assert.ok(!settingRows(saved,true).some(r=>r.path==='doping.legendHero'));
});

test('only changed settings are kept, and buffs that cannot stack turn each other off',async()=>{
 const {changeSetting}=await import('../../web/pages/scouter-simulator.js');
 let settings=changeSetting({},saved,'stat.arcaneForce','1300');
 assert.deepEqual(settings,{'stat.arcaneForce':'1300'});
 settings=changeSetting(settings,saved,'stat.arcaneForce','1320');
 assert.deepEqual(settings,{});
 // Fish and Onyx Apple share a group: turning Fish on turns the apple off, and turning it off brings it back.
 const auto=new Set();
 settings=changeSetting({},saved,'doping.fish',true,auto);
 assert.deepEqual(settings,{'doping.fish':true,'doping.apple':false});
 assert.deepEqual(changeSetting(settings,saved,'doping.fish',false,auto),{});
 // An apple the player turned off themselves stays off.
 const mine=new Set();
 settings=changeSetting({},saved,'doping.apple',false,mine);
 settings=changeSetting(settings,saved,'doping.fish',true,mine);
 assert.deepEqual(changeSetting(settings,saved,'doping.fish',false,mine),{'doping.apple':false});
 // A guild skill at level 0 turns its flag off too.
 assert.deepEqual(changeSetting({},saved,'doping.nobless.0','0'),{'doping.nobless.0':'0','doping.noblessBoss':false});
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
 assert.match(sim,/q\('#sc-sim-delete'\)\.hidden=!records\.some\(r=>r\.id===selected\);/);
 assert.match(sim,/await onDeleteRun\(baselineId,run\.id\)/);
 assert.match(scouter,/api\.delete\(`\$\{endpoint\(\)\}\/history\/\$\{encodeURIComponent\(resultId\)\}\/simulations\/\$\{encodeURIComponent\(runId\)\}`\)/);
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
