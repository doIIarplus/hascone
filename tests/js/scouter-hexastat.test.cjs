const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const scouter=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter.js'),'utf8');
const table=JSON.parse(fs.readFileSync(path.join(__dirname,'../../src/hexastat/data/hexa_stat.json'),'utf8'));
const stat=key=>table.stats.find(s=>s.key===key);
const hexa=()=>import('../../web/pages/scouter-hexastat.js');
const core=(stats,levels)=>({main:{stat:stats[0],level:levels[0]},additional:[{stat:stats[1],level:levels[1]},{stat:stats[2],level:levels[2]}]});

test('the HEXA Stat tab sits after Stat Optimizations and is wired like it',()=>{
 assert.match(scouter,/data-sc-tab="hyper">Stat Optimizations<\/button><button class="btn" id="sc-tab-hexastat" role="tab" aria-controls="sc-panel-hexastat" data-sc-tab="hexastat">HEXA Stat</);
 assert.match(scouter,/<section id="sc-panel-hexastat" role="tabpanel" aria-labelledby="sc-tab-hexastat">/);
 for(const call of ['hexaStat.update(profile,selectedResult)','hexaStat.setBusy(!!calc.active)','hexaStat.dispose()'])assert.ok(scouter.includes(call),call);
 assert.match(scouter,/\/hexa-stat\/verify`,\{result_id:resultId,settings\}/);
 assert.equal((scouter.match(/'hyper','hexastat','suggestions'/g)||[]).length,3);
});

test('the tab is built on the shared optimizer shell and never draws a result for other cores',()=>{
 const source=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-hexastat.js'),'utf8');
 assert.match(source,/createOptimizerTab\(view,\{\s*prefix:'sc-hexastat', title:'HEXA Stat', path:'hexa-stat', runsKey:'hexa_stat_runs'/);
 assert.ok(source.includes('fits:result=>result.suggested?.length===cores().length'));
});

test('the completed-cores count comes from the live profile',async()=>{
 const {completedCores}=await hexa();
 assert.equal(completedCores({values:{hexa:{hexaStat:'2'}}}),2);
 assert.equal(completedCores({values:{hexa:{hexaStat:3}}}),3);
 for(const raw of [null,'','1.5',undefined])assert.equal(completedCores({values:{hexa:{hexaStat:raw}}}),null);
 assert.equal(completedCores({}),null);
});

test('line effects follow the user table',async()=>{
 const {effectText,lineValue}=await hexa();
 assert.equal(lineValue(stat('crit_damage'),'main',8,table.units),4.55);
 assert.equal(effectText(stat('boss_damage'),'main',10,table.units),'+20%');
 assert.equal(effectText(stat('boss_damage'),'additional',10,table.units),'+10%');
 assert.equal(effectText(stat('attack'),'additional',6,table.units),'+30');
 assert.equal(effectText(stat('main_stat'),'main',0,table.units),'');
});

test('level boxes take whole numbers from 0 to 10',async()=>{
 const {parseLevel}=await hexa();
 assert.deepEqual(parseLevel(' 10 ',10),{level:10});
 assert.deepEqual(parseLevel('0',10),{level:0});
 for(const raw of ['','11','-1','1.5','abc',null])assert.match(parseLevel(raw,10).error,/0 to 10/);
});

test('layout rules: distinct stats per core, one main per stat, two additionals per stat, 20 points',async()=>{
 const {layoutErrors,layoutProblems}=await hexa();
 assert.deepEqual(layoutErrors([core(['boss_damage','attack','crit_damage'],[10,5,5]),core(['main_stat','boss_damage','attack'],[5,6,9])],20),[]);
 assert.match(layoutErrors([core(['ied','ied','attack'],[1,1,1])],20)[0],/uses ied more than once/);
 assert.match(layoutErrors([core(['ied','damage','attack'],[10,10,1])],20)[0],/21 points/);
 const mains=layoutProblems([core(['ied','damage','attack'],[1,0,0]),core(['ied','boss_damage','attack'],[1,0,0])],20);
 assert.match(mains.errors[0],/main line of more than one core/);
 assert.deepEqual([...mains.lines].sort(),['0:0','1:0']);
 // Crit Damage as an additional on all three cores breaks the cap of two; two is fine.
 const three=[core(['ied','crit_damage','attack'],[1,0,0]),core(['damage','crit_damage','main_stat'],[1,0,0]),core(['boss_damage','crit_damage','main_stat'],[1,0,0])];
 const capped=layoutProblems(three,20,{maxAdditional:2,label:k=>k==='crit_damage'?'Critical Damage':k});
 assert.deepEqual(capped.errors,['Critical Damage is an additional line on more than 2 cores; the most is 2']);
 assert.deepEqual([...capped.lines].sort(),['0:1','1:1','2:1']);
 assert.deepEqual(layoutErrors(three.slice(0,2),20),[]);
});

test('a line with no stat is flagged, never filled in for the user',async()=>{
 const {layoutProblems,blankCore,effectText}=await hexa();
 const result=layoutProblems([blankCore()],20);
 assert.deepEqual(result.errors,['Choose a stat for every line of HEXA Stat I']);
 assert.deepEqual([...result.lines].sort(),['0:0','0:1','0:2']);
 assert.equal(effectText(undefined,'main',5,table.units),'');
});

test('cores start from the saved layout, else one blank core per completed core',async()=>{
 const {initialSettings,sameSettings,lines}=await hexa();
 const data={stats:table.stats,max_cores:3,settings:null};
 const start=initialSettings(data,2);
 assert.equal(start.cores.length,2);assert.equal(start.defense,'380');
 assert.ok(start.cores.flatMap(lines).every(l=>l.stat===null&&l.level===0));
 assert.equal(initialSettings(data,null).cores.length,1);
 const saved={cores:[core(['ied','damage','attack'],[1,2,3])],defense:'300'};
 assert.deepEqual(initialSettings({...data,settings:saved},2),saved);
 assert.ok(sameSettings(saved,JSON.parse(JSON.stringify(saved))));
 assert.ok(!sameSettings(saved,{...saved,defense:'380'}));
});
