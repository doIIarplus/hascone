const {test}=require('node:test');
const assert=require('node:assert/strict');
const load=()=>import('../../web/pages/input-versions.js');
const calculation=(id,created,name,score)=>({id,created,name,settings:{},damage:{calculatedData:{boss380_hexaStat:score}}});
// Oldest first, as in a profile. One saved without its inputs can't be loaded.
const history=[{id:'old',created:'2026-12-01T10:00:00Z'},calculation('a','2026-12-13T10:00:00Z','<Boss>',5),calculation('b','2026-12-14T10:00:00Z','',117390.4)];
const profile=(loaded,current)=>({history,input_versions:{loaded,current}});
const picked=html=>[...html.matchAll(/<option value="(\w+)" selected>/g)].map(m=>m[1]);

test('a calculation’s inputs are named by date, name and score, with no current entry when there are none',async()=>{
 const {versionOptions}=await load();
 const html=versionOptions(profile('b',false),false);
 assert.deepEqual(picked(html),['b']);assert.doesNotMatch(html,/Current inputs|"old"/);
 assert.ok(html.indexOf('"b"')<html.indexOf('"a"'));
 assert.match(html,/value="b" selected>[^<]*HEXA 117,390</);assert.match(html,/value="a" >[^<]*&lt;Boss&gt; · HEXA 5</);
});

test('the current inputs always come first: selected, put aside, or the moment saved ones are edited',async()=>{
 const {versionOptions,loadedVersion}=await load();
 const first=/^<option value="current" (selected)?>Current inputs · not calculated</;
 for(const [versions,edited,expected] of [
  [profile(null,true),false,'current'],
  [profile('a',true),false,'a'],
  [profile('a',false),true,'current'],
 ]){
  const html=versionOptions(versions,edited);
  assert.match(html,first);assert.deepEqual(picked(html),[expected]);
  assert.equal(loadedVersion(versions,edited)?.id??'current',expected);
 }
});
