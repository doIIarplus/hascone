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
 // One rule holds Calculate: an action or calculation running, readings pending, or inputs missing.
 assert.ok(source.includes('busy=pending||calcActive||reloading;'));
 assert.match(source,/:readsPending\?`Waiting for \$\{readsPending\} scan reading.*:count\?`\$\{count\} missing or invalid`:'';/);
 assert.ok(source.includes('button.disabled=!!reason;'));
 // The poll records the job before anything else it does, so a later failure can't leave Calculate held.
 assert.match(source,/const calc=await api\.get\('\/api\/scouter\/state'\);\s*if\(disposed\|\|generation!==pollGeneration\)return;[\s\S]*?const calculating=[^\n]*\n(\s*\/\/[^\n]*\n)*\s*calcActive=!!calc\.active;calcKind=calc\.kind\|\|'';\s*reloading=\(lastCalculation&&!calculating\)\|\|\(lastSuggestions&&!suggesting\);setCalculate\(\);\s*suggestions\.setBusy/);
 // Starting a calculation holds Calculate at once, before the next poll sees the job.
 assert.ok(source.includes("lastCalculation=s.active;calcActive=!!s.active;calcKind=s.kind||'';setCalculate();"));
 assert.ok(source.includes('readsPending=now.pending&&now.elapsed<READ_HOLD?now.pending:0;'));
});

test('Stop takes Calculate\'s place only while a Scouter job runs, with the job named beside it',()=>{
 assert.ok(source.includes('id="sc-stop" hidden>Stop</button>'));
 assert.ok(source.includes('button.hidden=calcActive;stop.hidden=!calcActive;'));
 assert.ok(source.includes("calcActive?(JOB_LABELS[calcKind]||'Working…'):''"));
 // Calculate and Stop come before the divider, so Scan and the menu after it never move.
 assert.match(source,/id="sc-calculate"[^>]*>Calculate<\/button><button[^>]*id="sc-stop"[^>]*>Stop<\/button><span class="sc-divider"[^>]*><\/span><button class="btn" id="sc-scan"/);
});

test('Calculate stays held while a finished result first reloads; a failed reload retries without holding',()=>{
 assert.ok(source.includes('reloading=true;setCalculate();'));
 assert.ok(source.includes('try{await fn();}finally{reloading=false;if(!disposed)setCalculate();}'));
 assert.ok(source.includes('if(lastSuggestions&&!suggesting){lastSuggestions=false;await holding(async()=>{'));
 // A finished calculation's first reload holds Calculate; a failed one is retried on later polls without holding.
 assert.ok(source.includes('if(lastCalculation&&!calculating){lastCalculation=false;finishedRun={state:calc,tries:0};}'));
 // The last try gives up after it has run, so it still gets its chance.
 assert.match(source,/try\{await \(run\.tries===1\?holding\(reload\):reload\(\)\);\}\s*finally\{if\(run\.tries>=RELOAD_TRIES&&finishedRun===run\)finishedRun=null;\}/);
 // A character switch during the reload ends the poll, and a poll that leaves early never leaves Calculate held.
 assert.match(source,/finally\{if\(run\.tries>=RELOAD_TRIES&&finishedRun===run\)finishedRun=null;\}\s*\}\s*if\(disposed\|\|generation!==pollGeneration\)return;/);
 assert.ok(source.includes('if(reloading){reloading=false;if(!disposed)setCalculate();}'));
});

test('a result that never loaded is dropped by a new Calculate or a character switch',()=>{
 assert.match(source,/q\('#sc-calculate'\)\.onclick=\(\)=>action\(async\(\)=>\{\s*(\/\/[^\n]*\n\s*)*finishedRun=null;/);
 assert.ok(source.includes('lastSuggestions=false;lastCalculation=false;finishedRun=null;readsPending=0;'));
 // A reload already in flight checks again after its save, so it can't select its result over the new one.
 assert.ok(source.includes('if(disposed||target!==id()||finishedRun!==run)return;'));
});

test('the form\'s preparation link opens the guide without sending focus to ⋯',()=>{
 assert.ok(source.includes("if(e.target.closest('#sc-form-prep')){e.preventDefault();openPrep();return;}"));
 assert.ok(source.includes('q(\'#sc-prep\').onclick=openPrep;'));
 assert.doesNotMatch(source,/q\('#sc-prep'\)\.click\(\)/);
});

test('focus follows Calculate and Stop as they swap, and returns to ⋯ after a menu pick',()=>{
 // Pressing Calculate disables it (dropping focus) before Stop appears, so the place remembers it had focus.
 assert.ok(source.includes("slotFocus=!!e.target.closest?.('#sc-calculate,#sc-stop');parked=null;"));
 assert.ok(source.includes("if(!at||at===document.body||at===parked||at.hidden||at.disabled){"));
 assert.ok(source.includes("if(!shown.disabled){parked=null;moveFocus(shown);}"));
 assert.ok(source.includes('focusWatch.abort();window.removeEventListener'));
 assert.ok(source.includes('const cleanup=()=>{disposed=true;focusWatch.abort();'));
 assert.ok(source.includes("if(!menu.hidden&&e.target.closest('[role=menuitem]')){setMenu(false);more.focus();}"));
});

test('the header row wraps as a whole, never leaving the divider at the start of a line',()=>{
 const css=fs.readFileSync(path.join(__dirname,'../../web/styles/app.css'),'utf8');
 assert.ok(source.includes('<div class="sc-actions sc-head-actions">'));
 assert.ok(css.includes('.sc-head-actions { flex-wrap: nowrap; }'));
 // Only when even a row of its own is too narrow does it wrap, and then without the divider.
 assert.match(css,/@media \(max-width: 560px\) \{\s*\.sc-head-actions \{ flex-wrap: wrap;[^}]*\}\s*\.sc-head-actions \.sc-divider \{ display: none; \}/);
});

test('Export and the preparation guide sit in the ⋯ menu',()=>{
 assert.match(source,/<div class="sc-more-menu" id="sc-more-menu" role="menu"[^>]*hidden><button type="button" role="menuitem" id="sc-preset-export">Export to MapleScouter<\/button><button type="button" role="menuitem" id="sc-prep"/);
 assert.ok(source.includes("more.setAttribute('aria-expanded',String(open))"));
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

test('the Inputs form is locked while scan readings are processed, and unlocks for a stuck one',()=>{
 // One rule: an action running or a reading pending. readsPending leaves out a read past READ_HOLD.
 assert.ok(source.includes('fields.inert=pending||reading;'));
 assert.ok(source.includes("const reading=readsPending>0, note=q('#sc-inputs-locked'), fields=q('#sc-fields');"));
 // Every place that changes readsPending or pending ends in refreshMissing, which applies the lock first.
 assert.match(source,/function refreshMissing\(\) \{\s*lockInputs\(\);/);
 assert.ok(!source.includes("q('#sc-fields').inert=true"));
 assert.ok(!source.includes("q('#sc-fields').inert=false"));
 // The reason is shown, and only the reading lock dims the form (an action's brief lock does not).
 assert.ok(source.includes('<p class="sc-warning" id="sc-inputs-locked" role="status" hidden></p><div id="sc-fields"></div>'));
 assert.ok(source.includes("note.hidden=!reading;"));
 assert.ok(source.includes("fields.classList.toggle('sc-reading-lock',reading);"));
});

test('missing-field links and Fix input point at the lock note while the inputs are locked',()=>{
 assert.ok(source.includes("if(readsPending>0){q('#sc-inputs-locked').scrollIntoView({block:'center'});toast("));
 assert.ok(source.includes("forEach(b=>b.onclick=()=>jumpTo(q(`[data-path=\"${b.dataset.jump}\"]`)))"));
 assert.match(source,/q\('#sc-fix-input'\)\?\.addEventListener\('click',\(\)=>\{showTab\('inputs'\);jumpTo\(/);
});
