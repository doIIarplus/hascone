const {test}=require('node:test');
const assert=require('node:assert/strict');

const run=(change=0.5)=>({scores:Object.fromEntries(['300','380'].map(d=>[d,{fd_percent:change,before:100,after:101}])),boss_cuts:null});
const host=(select=null)=>({innerHTML:'',querySelector:()=>select});
const options={baseline:{boss_cuts:null},prefix:'x',filter:'relevant'};

test('a saved run shows both defenses with the note above, and a tiny loss is not "-0"',async()=>{
 const {showRunResult}=await import('../../web/pages/run-result.js');
 const page=host();
 showRunResult(page,run(-0.0001),{...options,note:()=>'<p>note</p>'});
 assert.match(page.innerHTML,/^<p>note<\/p>/);
 assert.match(page.innerHTML,/Boss 380 DEF[^]*>0% FD<[^]*Boss 300 DEF/);
 assert.doesNotMatch(page.innerHTML,/-0/);
});

test('a saved run without both scores says so instead of failing to draw, on every tab',async()=>{
 const {showRunResult}=await import('../../web/pages/run-result.js');
 for(const broken of [{},{scores:{300:run().scores[300]}}]){
  const page=host();
  showRunResult(page,broken,{...options,note:()=>assert.fail('no scores to note')});
  assert.match(page.innerHTML,/no MapleScouter scores to show/);
 }
});

test('choosing which bosses to show draws again and keeps the focus there',async()=>{
 const {showRunResult}=await import('../../web/pages/run-result.js');
 const calls=[], select={focus:()=>calls.push('focus')};
 showRunResult(host(select),run(),{...options,onFilter:v=>calls.push(v)});
 select.onchange({target:{value:'all'}});
 assert.deepEqual(calls,['all','focus']);
});

test('a failed delete keeps the dialog open with the reason, and can be tried again',async()=>{
 const {confirmDelete}=await import('../../web/ui.js');
 const parts={}, dialog={open:false,setAttribute(){},addEventListener(){},remove(){},showModal(){this.open=true;},close(){this.open=false;},querySelector:s=>parts[s]??={}};
 const toasts={textContent:'',classList:{add(){},remove(){}}};
 const before=globalThis.document;
 globalThis.document={createElement:()=>dialog,body:{append(){}},querySelector:()=>toasts};
 try{
  let fail=true, removed=0;
  confirmDelete({label:'L',title:'Delete <it>?',details:'A & B',text:'Gone.',done:'Deleted.',async remove(){if(fail)throw new Error('busy');removed++;}});
  assert.match(dialog.innerHTML,/Delete &lt;it&gt;\?[^]*A &amp; B[^]*Gone\. This cannot be undone\./);
  const button={disabled:false,textContent:'Delete'}, press=()=>parts['.delete-confirm'].onclick({currentTarget:button});
  await press();
  assert.deepEqual([dialog.open,parts['[role="alert"]'].textContent,button.disabled,button.textContent],[true,'busy',false,'Delete']);
  fail=false;await press();
  assert.deepEqual([dialog.open,removed,toasts.textContent],[false,1,'Deleted.']);
 }finally{globalThis.document=before;}
});

test('whole-number boxes refuse blanks, decimals and anything out of range',async()=>{
 const {parseWhole}=await import('../../web/ui.js');
 for(const raw of ['',' ',null,'1.5','x','0','6'])assert.deepEqual(parseWhole(raw,1,5,'no'),{error:'no'},String(raw));
 assert.deepEqual(parseWhole(' 5 ',1,5,'no'),{level:5});
});
