import { escapeHtml as esc } from '../ui.js';
import { fmt, signed } from '../format.js';
import { renderBossPanels } from './scouter-bosses.js';

export const hexaScore = record => record.damage?.calculatedData?.boss380_hexaStat;

// The saved calculations a tab can start from, newest first.
export function baselineOptions(history,selected){
  return [...history].reverse().map(r=>`<option value="${esc(r.id)}" ${r.id===selected?'selected':''}>${esc(new Date(r.created).toLocaleString())} · HEXA ${fmt(hexaScore(r))}</option>`).join('');
}

/*
 * A saved run's MapleScouter result: the FD and HEXA score change at each defense, and the boss estimates.
 * `note(run)` is optional HTML above it. `onFilter` gets the bosses to show and draws the result again.
 */
export function showRunResult(host,run,{baseline,prefix,filter,onFilter,note}){
  // Without both scores there is nothing to compare; say so rather than fail to draw.
  if(!['380','300'].every(d=>run.scores?.[d])){host.innerHTML='<div class="card empty">This result has no MapleScouter scores to show.</div>';return;}
  host.innerHTML=`${note?.(run)||''}<div class="sc-sim-score-grid">${['380','300'].map(d=>{const s=run.scores[d];return `<div class="card sc-sim-score"><span>Boss ${d} DEF</span><strong class="${s.fd_percent<0?'sc-loss':'sc-gain'}">${signed(s.fd_percent)}% FD</strong><div><span>HEXA</span><b>${fmt(s.before)} → ${fmt(s.after)}</b><small>${signed(s.after-s.before)}</small></div></div>`;}).join('')}</div>
    ${renderBossPanels(run.boss_cuts,filter,baseline.boss_cuts,prefix)}`;
  const select=()=>host.querySelector(`#${prefix}-boss-filter`);
  if(select())select().onchange=e=>{onFilter(e.target.value);select()?.focus();};
}
