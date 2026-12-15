const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

const source=fs.readFileSync(path.join(__dirname,'../../web/pages/scouter-optimizer.js'),'utf8');

test('every edit invalidates a preview still in flight, and a gone baseline drops the pending one',()=>{
 assert.match(source,/clearTimeout\(timer\);state\.previewing=true;waiting=true;\s*const mine=\+\+serial;\s*timer=setTimeout\(async\(\)=>\{\s*waiting=false;\s*if\(!state\.baseline\)\{state\.previewing=false;return;\}/);
 assert.ok(source.includes('if(!state.baseline){clearTimeout(timer);serial++;state.previewing=false;}'));
});

test('a profile reload that changes nothing on the form does not rebuild it',()=>{
 assert.match(source,/if\(!switched&&nextView===viewKey&&q\(`#\$\{P\}-summary`\)\)\{renderHistory\(\);renderSuggestion\(\);renderOutput\(\);return;\}/);
 // The first load remembers what it drew, so the very next reload doesn't rebuild either.
 assert.ok(source.includes('if(state.baseline&&!state.data){viewKey=nextView;render();loadData();return;}'));
});

test('a check that lost says MapleScouter did not confirm the gain',()=>{
 assert.ok(source.includes('MapleScouter didn’t confirm a gain at ${d} DEF · keep your current ${words.layout}.'));
 assert.ok(!source.includes('Already optimized · the local suggestion'));
});

test('Verify stays visible but disabled while the form has problems',()=>{
 assert.ok(source.includes('const verify=invalid.length||usable&&!result.already_optimized;'));
 assert.ok(source.includes('q(`#${P}-run`).disabled=state.busy||state.previewing||errors().length>0;'));
});

test('an edit still waiting to be saved is saved before a check, another character or leaving replaces it',()=>{
 assert.ok(source.includes('if(e.target.value)flush();'));
 assert.match(source,/if\(characterChanged\)flush\(\);\s*state\.profile=p;/);
 assert.match(source,/function dispose\(\)\{flush\(\);/);
});

test('a layout with problems is never sent for a preview when restored',()=>{
 assert.match(source,/function show\(\)\{\s*render\(\);\s*\/\/[^\n]*\n\s*if\(!errors\(\)\.length\)schedule\(0\);/);
});

test('signed never shows -0',async()=>{
 const {signed}=await import('../../web/format.js');
 assert.equal(signed(-0.0001),'0');
 assert.equal(signed(0.0049),'+0.005');
 assert.equal(signed(-0.007),'-0.007');
});

test('a result for older settings is not drawn while a newer preview runs',()=>{
 assert.ok(source.includes('hooks.fill(state,usable&&!state.previewing&&(hooks.fits?.(result,state)??true)?result:null);'));
 assert.ok(source.includes('else if(!result||state.previewing)body='));
});
