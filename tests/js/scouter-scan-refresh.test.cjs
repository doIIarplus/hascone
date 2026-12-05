const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const source=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter.js'),'utf8');
const queue=fs.readFileSync(path.join(__dirname,'../../src/hover_queue.py'),'utf8');

test('every poll follows the background scan queue for the shown character',()=>{
 assert.ok(source.includes('await followScanReadings();'));
 assert.ok(source.includes('const reads=await api.get(`/api/scan/queue/${encodeURIComponent(target)}`);'));
});

test('a landed reading is found by the queue\'s finish counter, not by list sizes',()=>{
 // A rescan of a slot already done leaves the list sizes unchanged; the counter still moves.
 assert.ok(source.includes('const landed=!!before&&now.finished>before.finished;'));
 assert.ok(!source.includes('now.done>before.done'));
 assert.ok(queue.includes('entry["finished"] = entry.get("finished", 0) + 1'));
 assert.match(source,/if\(landed\)\{\s*await save\(\);if\(disposed\|\|target!==id\(\)\)return;\s*await load\(\);/);
});

test('the queue is read before the profile, on opening and on switching character',()=>{
 assert.match(source,/scanReads=await readQueue\(id\(\)\)\.catch\(\(\)=>null\);\s*await load\(\);\s*showTab\(activeTab\);/);
 assert.ok(source.includes('readsPending=0;scanReads=await readQueue(next).catch(()=>null);await load();'));
});

test('Calculate waits while readings are processing, but not for a read that seems stuck',()=>{
 assert.ok(source.includes("q('#sc-calculate').disabled = pending || count>0 || readsPending>0;"));
 assert.ok(source.includes("q('#sc-calculate').disabled=!!calc.active||missingCount()>0||readsPending>0;"));
 assert.ok(source.includes('Waiting for ${readsPending} scan reading'));
 assert.ok(source.includes('readsPending=now.pending&&now.elapsed<READ_HOLD?now.pending:0;'));
});

test('an unreadable queue holds nothing and lets the rest of the poll run',()=>{
 assert.ok(source.includes('try{now=await readQueue(target);}catch{if(!disposed){readsPending=0;refreshMissing();}return;}'));
});

test('the reload waits while an input is being typed in, keeping the reading unseen',()=>{
 assert.match(source,/if\(landed&&q\('#sc-fields'\)\.contains\(active\)&&active\.matches\('input,select,textarea'\)\)\{\s*scanReads=\{\.\.\.now,finished:before\.finished,failures:before\.failures\};/);
});

test('an unsaved edit typed before a scan is dropped; one typed after it is kept',async()=>{
 const {staleEdits}=await import('../../web/scouter_drafts.js');
 const draft={'stat.bossDmg':'512','stat.critical':'100','stat.dmg':'120','stat.level':'293'};
 // Boss % was typed before the scan and dmg is a legacy edit with no time; crit was typed after it.
 const editTimes={'stat.bossDmg':1000,'stat.critical':3000,'stat.level':1000};
 const scanTimes={'stat.bossDmg':2000,'stat.critical':2000,'stat.dmg':2000};
 assert.deepEqual(staleEdits(draft,editTimes,scanTimes),['stat.bossDmg','stat.dmg']);
 assert.deepEqual(staleEdits(draft,editTimes,undefined),[]);
});

test('editing a field again moves its time forward; untouched fields keep theirs',async()=>{
 const {noteEdits}=await import('../../web/scouter_drafts.js');
 const draft={'stat.bossDmg':'512'},times={},stamped=new Map();
 noteEdits(draft,times,stamped,1000);
 assert.deepEqual(times,{'stat.bossDmg':1000});
 draft['stat.critical']='100';
 noteEdits(draft,times,stamped,2000);
 assert.deepEqual(times,{'stat.bossDmg':1000,'stat.critical':2000});
 draft['stat.bossDmg']='540';
 noteEdits(draft,times,stamped,3000);
 assert.deepEqual(times,{'stat.bossDmg':3000,'stat.critical':2000});
});

test('drafts are checked against scans on load and before a rebased save, which then shows the scan',()=>{
 assert.match(source,/editTimes=JSON\.parse\(localStorage\.getItem\(timeKey\(target\)\)[\s\S]*?dropEditsOlderThanScans\(data\);/);
 assert.match(source,/const fresh=await api\.get\(url\);\s*dropEditsOlderThanScans\(fresh\);/);
 assert.ok(source.includes('if(!Object.keys(changes).length){profile=fresh;showSaved();continue;}'));
 assert.ok(source.includes('noteEdits(draft,editTimes,stamped,Date.now());'));
 assert.ok(source.includes('localStorage.setItem(timeKey(profile.character.id),JSON.stringify(editTimes));'));
 // The notice is a toast, which later status lines can't overwrite.
 assert.match(source,/toast\(`A newer scan replaced/);
});
