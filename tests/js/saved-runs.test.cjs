const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const load=()=>import('../../web/pages/saved-runs.js');
const runs=ids=>ids.map(id=>({id}));
const words={choose:'Select a saved check',none:'No checks yet'};

// A tab in miniature: `form` is what is on screen.
async function tab(form,ids=['a','b']){
 const {createRunPicker}=await load();
 const picker=createRunPicker(), t={picker,form,snapshot:()=>t.form};
 t.sync=(list,switched=false)=>{const own=picker.sync(runs(list),{switched});if(own!==null)t.form=own;};
 t.choose=id=>{const own=picker.choose(id,t.snapshot);if(id)t.form=`run ${id}`;else if(own!==null)t.form=own;};
 t.sync(ids,true);
 return t;
}

test('nothing is picked at first, and unselecting brings back the inputs from before the pick',async()=>{
 const t=await tab('mine');
 assert.equal(t.picker.selected,'');
 t.choose('a');
 assert.deepEqual([t.picker.selected,t.form,t.picker.borrowed],['a','run a',true]);
 t.choose('');
 assert.deepEqual([t.picker.selected,t.form,t.picker.borrowed],['','mine',false]);
});

test('edits and other picks in between do not replace the inputs to go back to',async()=>{
 const t=await tab('mine');
 t.choose('a');t.form='run a, edited';t.choose('b');t.form='run b, edited';
 t.choose('b');assert.equal(t.form,'run b');
 t.choose('');assert.equal(t.form,'mine');
 // Inputs changed since then are what the next pick goes back to.
 t.form='mine, newer';t.choose('a');t.choose('');
 assert.equal(t.form,'mine, newer');
});

test('a run that just finished is picked without touching the inputs, which stay the user’s own',async()=>{
 const t=await tab('mine');
 t.sync(['a','b','c']);
 assert.deepEqual([t.picker.selected,t.form,t.picker.borrowed],['c','mine',false]);
 // Nothing was picked, so there is nothing to go back to: later edits stay.
 t.form='mine, edited';t.choose('');
 assert.deepEqual([t.picker.selected,t.form],['','mine, edited']);
});

test('edits after a finished run are what a later pick goes back to',async()=>{
 const t=await tab('mine');
 t.sync(['a','b','c']);t.form='mine, edited';
 t.choose('a');t.choose('');
 assert.equal(t.form,'mine, edited');
});

test('the inputs to go back to can be brought up to date while a run is picked',async()=>{
 const t=await tab('mine');
 t.picker.renewOwn(()=>'ignored');
 t.choose('a');t.picker.renewOwn(own=>`${own}, new gear`);t.choose('');
 assert.equal(t.form,'mine, new gear');
});

test('verifying an edited check picks the new one and still goes back to the user’s own inputs',async()=>{
 const t=await tab('mine');
 t.choose('a');t.form='run a, edited';
 t.sync(['a','b','c']);
 assert.deepEqual([t.picker.selected,t.form,t.picker.borrowed],['c','run a, edited',true]);
 t.choose('');assert.equal(t.form,'mine');
});

test('deleting the picked run, or leaving its calculation, brings back inputs it had replaced',async()=>{
 const t=await tab('mine');
 t.choose('a');t.sync(['b']);
 assert.deepEqual([t.picker.selected,t.form],['','mine']);
 t.choose('b');t.sync(['x'],true);
 assert.deepEqual([t.picker.selected,t.form],['','mine']);
 // The user's own inputs, edited since their run finished, stay as they are.
 t.sync(['x','y']);t.form='mine, edited';t.sync(['x']);
 assert.deepEqual([t.picker.selected,t.form],['','mine, edited']);
});

test('the list starts with a prompt, newest run first, and marks the picked run',async()=>{
 const {runOptions}=await load();
 const label=r=>`Run <${r.id}>`;
 assert.equal(runOptions([],{selected:''},true,label,words),'<option value="">No checks yet</option>');
 const none=runOptions(runs(['a','b']),{selected:''},true,label,words);
 assert.match(none,/^<option value="">Select a saved check<\/option><option value="b" >Run &lt;b&gt;<\/option><option value="a"/);
 assert.doesNotMatch(none,/selected>/);
 const picked=runOptions(runs(['a','b']),{selected:'a',borrowed:true},false,label,words);
 assert.match(picked,/^<option value="">None · back to your inputs<\/option>/);
 assert.match(picked,/<option value="a" selected>/);
 // A run that just finished replaced nothing.
 assert.match(runOptions(runs(['a']),{selected:'a',borrowed:false},false,label,words),/^<option value="">None<\/option>/);
});

test('an edited run gets its own entry, so both the run and the first option can still be picked',async()=>{
 const {runOptions}=await load();
 const html=runOptions(runs(['a','b']),{selected:'a',borrowed:true},true,r=>r.id,words);
 assert.match(html,/<option value="edited" selected>a · edited<\/option>/);
 assert.match(html,/<option value="a" >a<\/option>/);
 assert.equal([...html.matchAll(/ selected>/g)].length,1);
});

test('every tab with saved runs uses the same picker',()=>{
 for(const name of ['scouter-optimizer.js','scouter-simulator.js','scouter-swap.js']){
  const source=fs.readFileSync(path.join(__dirname,'../../web/pages',name),'utf8');
  assert.match(source,/picker\.choose\(e\.target\.value,snapshot\)/,name);
  assert.match(source,/picker\.sync\(records,\{switched\}\)/,name);
 }
});
