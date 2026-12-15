import { escapeHtml as esc } from '../ui.js';

/*
 * Which saved run a tab shows, and the user's own inputs from before one was picked. Nothing is picked at
 * first. `snapshot` copies the inputs on screen; what choose() and sync() return is such a copy to put back
 * on screen, or null when the inputs stay.
 *
 * `borrowed` means the inputs came from a run picked in the list rather than from the user: they aren't the
 * character's own, so they must not be saved as such. Only then is there a copy to go back to. A run that has
 * just finished is shown too, but it was made with the inputs on screen, so those stay the user's own.
 */
export function createRunPicker(){
  let selected='', own=null, borrowed=false, count=0;
  function clear(){
    const back=borrowed?own:null;
    selected='';own=null;borrowed=false;
    return back;
  }
  return {
    get selected(){return selected;},
    get borrowed(){return borrowed;},
    // A pick in the list; '' is its first option. Going from one run to another keeps the first copy.
    choose(id,snapshot){
      if(!id)return clear();
      if(!borrowed)own=snapshot();
      selected=id;borrowed=true;
      return null;
    },
    // The profile reloaded, with these runs. One that has just finished is shown, for the inputs on screen.
    sync(records,{switched}){
      const grew=records.length>count;
      count=records.length;
      if(switched)return clear();
      if(grew){selected=records.at(-1).id;return null;}
      return selected&&!records.some(r=>r.id===selected)?clear():null;
    },
    // What the copy was made from has changed: `renew` brings it up to date.
    renewOwn(renew){if(borrowed)own=renew(own);},
  };
}

// The options of a saved-run list, newest first. Inputs edited since the run was picked get an entry of
// their own, so the run can be picked again to undo the edits and the first option to leave it.
export function runOptions(records,{selected,borrowed},edited,label,{choose,none}){
  if(!records.length)return `<option value="">${esc(none)}</option>`;
  const run=records.find(r=>r.id===selected);
  return `<option value="">${esc(!run?choose:borrowed?'None · back to your inputs':'None')}</option>`
    +(run&&edited?`<option value="edited" selected>${esc(label(run))} · edited</option>`:'')
    +[...records].reverse().map(r=>`<option value="${esc(r.id)}" ${r===run&&!edited?'selected':''}>${esc(label(r))}</option>`).join('');
}
