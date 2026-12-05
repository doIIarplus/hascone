// Unsaved Scouter edits against scan readings: a scan read after an edit was typed wins.
// Times are Unix milliseconds; the page and the server share the machine's clock.

// Stamp the draft paths whose value changed since they were last stamped, with NOW.
// STAMPED (a Map) holds the value each path had when stamped, so editing a field again
// moves its time forward while untouched fields keep theirs.
export function noteEdits(draft, editTimes, stamped, now) {
  for (const [path, value] of Object.entries(draft)) {
    if (!stamped.has(path) || stamped.get(path) !== value || !Object.hasOwn(editTimes, path)) {
      editTimes[path] = now;
      stamped.set(path, value);
    }
  }
}

// The draft paths a scan read at or after their edit. An edit with no time was kept from
// before scan times were recorded, so any recorded scan of its field is newer.
export function staleEdits(draft, editTimes, scanTimes) {
  const scans = scanTimes || {};
  return Object.keys(draft).filter(path => Object.hasOwn(scans, path) && scans[path] >= (editTimes[path] ?? 0));
}
