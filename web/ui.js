export function escapeHtml(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
let timer;
export function toast(message){const el=document.querySelector('#toast');el.textContent=message;el.classList.add('visible');clearTimeout(timer);timer=setTimeout(()=>el.classList.remove('visible'),6000);}
// A whole-number field (no step, or a whole step) at or over its max shows the max while typing.
export function capWholeNumber(el){
 if(el?.tagName!=='INPUT'||el.type!=='number'||el.max==='')return false;
 const step=el.getAttribute('step');
 if(step!==null&&!Number.isInteger(Number(step)))return false;
 const max=Number(el.max);
 if(!Number.isFinite(max)||!(el.valueAsNumber>max))return false;
 el.value=String(max);
 return true;
}
// Runs before each field's own input handlers, so they only ever see the capped value.
export function capNumbersWhileTyping(root=document){root.addEventListener('input',e=>capWholeNumber(e.target),true);}
export const clone = v => JSON.parse(JSON.stringify(v));
// A typed whole-number box: {level} or {error}. The app caps these boxes at their max while typing (see
// capWholeNumber), so this mainly rejects blanks, decimals and negatives.
export function parseWhole(raw,low,top,error){
  const text=String(raw??'').trim(), n=Number(text);
  return text===''||!Number.isInteger(n)||n<low||n>top?{error}:{level:n};
}
// Ask before deleting. `remove` does it; if that fails, the dialog stays open with the reason, to try again.
export function confirmDelete({label,title,details,text,done,remove}){
  const dialog=document.createElement('dialog');dialog.className='delete-character-dialog';
  dialog.setAttribute('aria-label',label);
  dialog.innerHTML=`<h2>${escapeHtml(title)}</h2><p>${escapeHtml(details)}</p><p class="sub">${escapeHtml(text)} This cannot be undone.</p><p class="warn" role="alert"></p><footer><button class="btn" data-cancel autofocus>Cancel</button><button class="btn delete-confirm">Delete</button></footer>`;
  document.body.append(dialog);dialog.showModal();
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  dialog.querySelector('[data-cancel]').onclick=()=>dialog.close();
  dialog.querySelector('.delete-confirm').onclick=async e=>{
    const button=e.currentTarget;button.disabled=true;button.textContent='Deleting…';
    try{await remove();dialog.close();toast(done);}
    catch(error){dialog.querySelector('[role="alert"]').textContent=error.message;button.disabled=false;button.textContent='Delete';}
  };
}
