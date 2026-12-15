import { escapeHtml as esc } from '../ui.js';
import { hexaScore } from './run-result.js';

// Calculations saved with their inputs, newest first. Those are sent with the settings taken from them.
export const savedInputs = profile => profile.history.filter(r=>r.settings).reverse();

export function versionLabel(record){
  const score=hexaScore(record), text=typeof score==='number'?`HEXA ${score.toLocaleString(undefined,{maximumFractionDigits:0})}`:'No score';
  return [new Date(record.created).toLocaleString(),record.name,text].filter(Boolean).join(' · ');
}

// The saved calculation whose inputs are on screen, or null for the current inputs. An unsaved edit makes
// any inputs the current ones.
export function loadedVersion(profile,edited){
  return edited?null:savedInputs(profile).find(r=>r.id===profile.input_versions.loaded)||null;
}

// The current inputs come first, whenever there are any besides the saved ones.
export function versionOptions(profile,edited){
  const shown=loadedVersion(profile,edited);
  return (profile.input_versions.current||!shown?`<option value="current" ${shown?'':'selected'}>Current inputs · not calculated</option>`:'')
    +savedInputs(profile).map(r=>`<option value="${esc(r.id)}" ${r===shown?'selected':''}>${esc(versionLabel(r))}</option>`).join('');
}
