// Compact meso display for modeled costs.
export const compactCost = value => {
  if(value==null || !Number.isFinite(Number(value)))return '—';
  const units=[[1e15,'Q'],[1e12,'T'],[1e9,'B'],[1e6,'M'],[1e3,'K']];
  const [size,suffix]=units.find(([size])=>Number(value)>=size)||[1,''];
  return new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format(Number(value)/size)+suffix;
};

// Up to 3 decimals.
export const fmt = v => Number(v).toLocaleString(undefined,{maximumFractionDigits:3});
// Rounded to what fmt shows first, so a tiny loss reads "0", never "-0".
export const signed = v => {const r=Math.round(Number(v)*1000)/1000;return r===0?'0':`${r>0?'+':''}${fmt(r)}`;};
