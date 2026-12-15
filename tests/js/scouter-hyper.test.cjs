const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const scouter=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter.js'),'utf8');
const table=JSON.parse(fs.readFileSync(path.join(__dirname,'../../src/hyperstats/data/hyper_stats.json'),'utf8'));
const stat=key=>table.stats.find(s=>s.key===key);
const hyper=()=>import('../../web/pages/scouter-hyper.js');

test('the Stat Optimizations tab sits after Item Swap and is wired like it',()=>{
 assert.match(scouter,/data-sc-tab="swap">Item Swap<\/button><button class="btn" id="sc-tab-hyper" role="tab" aria-controls="sc-panel-hyper" data-sc-tab="hyper">Stat Optimizations</);
 assert.match(scouter,/<section id="sc-panel-hyper" role="tabpanel" aria-labelledby="sc-tab-hyper">/);
 for(const call of ['hyper.update(profile,selectedResult)','hyper.setBusy(!!calc.active)','hyper.dispose()'])assert.ok(scouter.includes(call),call);
 assert.match(scouter,/\/hyper\/verify`,\{result_id:resultId,settings\}/);
});

test('the tab is built on the shared optimizer shell',()=>{
 const source=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-hyper.js'),'utf8');
 assert.match(source,/createOptimizerTab\(view,\{\s*prefix:'sc-hyper', title:'Stat Optimizations', path:'hyper', runsKey:'hyper_runs'/);
});

test('level boxes take whole numbers within the in-game maximum',async()=>{
 const {parseLevel}=await hyper();
 assert.deepEqual(parseLevel('0',stat('luk')),{level:0});
 assert.deepEqual(parseLevel(' 15 ',stat('luk')),{level:15});
 assert.deepEqual(parseLevel('10',stat('df_tf')),{level:10});
 for(const raw of ['','16','-1','1.5','abc',null])assert.match(parseLevel(raw,stat('luk')).error,/LUK must be a whole number from 0 to 15/);
 assert.match(parseLevel('11',stat('df_tf')).error,/0 to 10/);
});

test('effects and points follow the in-game table',async()=>{
 const {effectText,pointsUsed}=await hyper();
 assert.equal(effectText(stat('str'),10),'+300');
 assert.equal(effectText(stat('crit_rate'),6),'+7%');
 assert.equal(effectText(stat('exp'),1),'+0.5%');
 assert.equal(effectText(stat('ied'),0),'');
 assert.equal(pointsUsed({luk:15,ied:0},table.costs),550);
 assert.equal(pointsUsed({luk:10,crit_damage:5},table.costs),150+25);
});

test('settings start from the saved allocation, else blank with the class default Keep',async()=>{
 const {initialSettings,sameSettings}=await hyper();
 const data={stats:table.stats,keep:['int','hp'],settings:null};
 const blank=initialSettings(data);
 assert.equal(Object.keys(blank.levels).length,17);
 assert.ok(Object.values(blank.levels).every(v=>v===0));
 assert.deepEqual(blank.keep,['int','hp']);
 assert.equal(blank.defense,'380');assert.equal(blank.crit_rate,null);
 const saved=initialSettings({...data,settings:{levels:{luk:10},keep:['crit_rate'],defense:'300',crit_rate:120}});
 assert.equal(saved.levels.luk,10);assert.equal(saved.levels.dex,0);
 assert.deepEqual(saved.keep,['crit_rate']);assert.equal(saved.defense,'300');assert.equal(saved.crit_rate,120);
 const reordered={...saved,levels:Object.fromEntries(Object.entries(saved.levels).reverse()),keep:[...saved.keep]};
 assert.ok(sameSettings(saved,reordered));
 assert.ok(!sameSettings(saved,{...saved,crit_rate:null}));
});

const board=JSON.parse(fs.readFileSync(path.join(__dirname,'../../src/hyperstats/data/legion_stats.json'),'utf8')).stats;
const legionStat=key=>board.find(s=>s.key===key);
const points=(set={})=>Object.fromEntries(board.map(s=>[s.key,set[s.key]??0]));
const legion=(changes={})=>({enabled:true,points:60,levels:points({ied:10}),lock:[],...changes});
const texts=(set={},total='60')=>({points:total,levels:Object.fromEntries(board.map(s=>[s.key,set[s.key]??'0']))});

test('Legion boxes take whole numbers within each stat and the board',async()=>{
 const {parseLegion,legionErrors}=await hyper();
 assert.deepEqual(parseLegion('15','LUK',15),{level:15});
 for(const raw of ['','16','-1','1.5',null])assert.equal(parseLegion(raw,'LUK',15).error,'Legion LUK must be a whole number from 0 to 15');
 assert.deepEqual(legionErrors(texts({ied:'40'}),board,440),[]);
 assert.deepEqual(legionErrors(texts({ied:'41'},''),board,440),['Legion points must be a whole number from 1 to 440','Legion Ignore Defense must be a whole number from 0 to 40']);
 assert.equal(legionErrors(texts({},'441'),board,440).length,1);
});

test('Legion effects follow the points',async()=>{
 const {legionEffect}=await hyper();
 assert.equal(legionEffect(legionStat('str'),15),'+75');
 assert.equal(legionEffect(legionStat('crit_damage'),5),'+2.5%');
 assert.equal(legionEffect(legionStat('hp'),2),'+500');
 assert.equal(legionEffect(legionStat('exp'),0),'');
});

test('Legion starts off, with an empty board, for a new character and for settings saved before it existed',async()=>{
 const {initialSettings,legionText}=await hyper();
 const data={stats:table.stats,legion_stats:board,keep:['crit_rate'],settings:null};
 const off={enabled:false,points:0,levels:points(),lock:[],restore_keep:false};
 assert.deepEqual(initialSettings(data).legion,off);
 assert.deepEqual(initialSettings({...data,settings:{levels:{},keep:[],defense:'380'}}).legion,off);
 const saved=initialSettings({...data,settings:{levels:{},keep:[],defense:'380',legion:legion({lock:['exp']})}}).legion;
 assert.deepEqual(saved,legion({lock:['exp'],restore_keep:false}));
 assert.equal(legionText(off).points,'');
 assert.equal(legionText(saved).points,'60');assert.equal(legionText(saved).levels.ied,'10');
});

test('restoring an old check turns Legion off without losing the board entered so far',async()=>{
 const {restoreLegion}=await hyper();
 const current=legion({lock:['exp']}), other=legion({points:90,enabled:false});
 assert.deepEqual(restoreLegion(undefined,current),{...current,enabled:false,restore_keep:false});
 assert.deepEqual(restoreLegion(other,current),{...current,enabled:false,restore_keep:false});
 assert.deepEqual(restoreLegion({...other,enabled:true},current),{...other,enabled:true});
 assert.deepEqual(restoreLegion(other,null),other);
});

test('switching Legion on frees hyper Critical Rate, and switching it off puts back only what it removed',async()=>{
 const {switchLegion,initialSettings}=await hyper();
 const start={keep:['crit_rate','exp'],legion:legion({enabled:false})};
 const on=switchLegion(start,true);
 assert.deepEqual(on.keep,['exp']);assert.ok(on.legion.enabled);
 const off=switchLegion(on,false);
 assert.deepEqual([...off.keep].sort(),['crit_rate','exp']);assert.ok(!off.legion.enabled);
 // Also after the app was closed, when all that is left is what was saved.
 const data={stats:table.stats,legion_stats:board,keep:['crit_rate'],settings:{levels:{},...JSON.parse(JSON.stringify(on))}};
 assert.deepEqual([...switchLegion(initialSettings(data),false).keep].sort(),['crit_rate','exp']);
 assert.deepEqual(switchLegion(switchLegion({...start,keep:['exp']},true),false).keep,['exp']);
 // Ticked again by hand meanwhile: it stays ticked, once.
 assert.deepEqual(switchLegion({...on,keep:['exp','crit_rate']},false).keep,['exp','crit_rate']);
});

test('a board typed before its points total is still saved, with the last good value for a bad box',async()=>{
 const {legionBoard}=await hyper();
 const saved={points:50,levels:points({ied:7})};
 assert.deepEqual(legionBoard(texts({boss_damage:'31',ied:'x'},''),board,440,saved),{points:0,levels:points({boss_damage:31,ied:7})});
 assert.equal(legionBoard(texts({},'999'),board,440,saved).points,50);
});

test('an in-combat crit the server would refuse is never sent',async()=>{
 const {critSetting}=await hyper();
 for(const raw of ['','  ','2000','-1','abc'])assert.equal(critSetting(raw),null,raw);
 assert.equal(critSetting('0'),0);assert.equal(critSetting(' 120.5 '),120.5);
});

test('the in-combat crit is used unless every Critical Rate source stays put',async()=>{
 const {usesCrit}=await hyper();
 const keep=['crit_rate'];
 assert.ok(usesCrit({keep:[]}));
 assert.ok(!usesCrit({keep,legion:legion({enabled:false})}));
 assert.ok(usesCrit({keep,legion:legion()}));
 assert.ok(!usesCrit({keep,legion:legion({lock:['crit_rate']})}));
});

test('Legion counts as a change only while it is on',async()=>{
 const {sameSettings}=await hyper();
 const base={levels:{luk:1},keep:[],defense:'380',crit_rate:null};
 const withLegion=l=>({...base,legion:l});
 assert.ok(sameSettings(base,withLegion(legion({enabled:false}))));
 assert.ok(sameSettings(withLegion(legion({enabled:false,points:5})),withLegion(legion({enabled:false}))));
 assert.ok(!sameSettings(base,withLegion(legion())));
 assert.ok(sameSettings(withLegion(legion({lock:['exp','hp']})),withLegion(legion({lock:['hp','exp']}))));
 for(const change of [{points:61},{levels:points({ied:11})},{lock:['ied']}])assert.ok(!sameSettings(withLegion(legion()),withLegion(legion(change))),JSON.stringify(change));
});

test('the Legion card draws the 4 x 4 board with a labelled box and lock per stat',async()=>{
 const {legionCard}=await hyper();
 const html=legionCard(board,texts({str:'15',ied:'10',exp:'x"'}),['ied'],440);
 const tile=key=>html.split('data-legion-tile="').find(part=>part.startsWith(`${key}"`));
 assert.deepEqual([...html.matchAll(/data-legion-tile="(\w+)"/g)].map(m=>m[1]),board.map(s=>s.key));
 assert.match(html,/sc-legion-tile is-max" data-legion-tile="str"/);
 assert.match(html,/sc-legion-tile is-locked" data-legion-tile="ied"/);
 assert.match(tile('ied'),/aria-pressed="true" aria-label="Lock Ignore Defense"/);
 assert.match(tile('ied'),/10 \/ 40/);assert.match(tile('ied'),/\+10%/);
 assert.match(tile('str'),/aria-pressed="false" aria-label="Lock STR"/);
 assert.match(tile('exp'),/value="x&quot;"[^>]*aria-invalid="true"/);
 assert.match(html,/id="sc-legion-points"[^>]*max="440"[^>]*value="60"/);
});

test('Legion points show what is left to place, as in game',async()=>{
 const {pointsRemaining,legionCard}=await hyper();
 assert.equal(pointsRemaining(texts({ied:'40',str:'15'}),board,440),5);
 assert.equal(pointsRemaining(texts({ied:'40',exp:'40'}),board,440),-20);
 assert.equal(pointsRemaining(texts({ied:'x'}),board,440),null);
 assert.equal(pointsRemaining(texts({},''),board,440),null);
 const html=legionCard(board,texts(),[],440);
 assert.match(html,/Legion points<span id="sc-legion-remaining"[^>]*><\/span>\/<input[^>]*id="sc-legion-points" aria-label="Total Legion points"/);
 assert.doesNotMatch(html,/sc-legion-totals|sc-legion-used/);
});

test('switched off, the Legion card stays in view, disabled, with nothing marked wrong',async()=>{
 const {legionCard}=await hyper();
 const off=legionCard(board,{...texts({exp:'x'}),points:''},[],440,false), on=legionCard(board,{...texts({exp:'x'}),points:''},[],440,true);
 assert.match(off,/sc-legion-card is-off"[^>]*><fieldset disabled>/);
 assert.equal([...off.matchAll(/data-legion-tile="/g)].length,16);
 assert.doesNotMatch(off,/aria-invalid="true"/);
 assert.doesNotMatch(on,/is-off|<fieldset disabled>/);assert.match(on,/aria-invalid="true"/);
});

test('HEXA Stat keeps the usual text under its estimate',()=>{
 const page=name=>fs.readFileSync(path.join(__dirname,`../../web/pages/${name}`),'utf8');
 assert.ok(page('scouter-optimizer.js').includes("hooks.advice?.(state)"));
 assert.ok(!page('scouter-hexastat.js').includes('advice'));
 assert.ok(page('scouter-hyper.js').includes('This is an estimate. Verify with MapleScouter before you spend points.'));
});
