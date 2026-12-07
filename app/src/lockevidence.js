// F695 (field 2026-12-06): the evidence of a gun lock. Four locks that day left no log line: the log ring lives in
// memory, each player force-closed the app on the lock screen, and MC could not pull the log first (the phones were
// off its Wi-Fi). So on the lock verdict the app saves the last log lines and link frames to storage, beside the
// saved lock, and every log upload carries them until MC holds one that did.
//
// No `document` or Capacitor here, so a test can import it (the same split as logring.js).

export const LOCK_EVIDENCE_KEY = 'brx.lockEvidence';
export const LOCK_EVIDENCE_LINES = 200;
export const LOCK_EVIDENCE_FRAMES = 200;
/** A phone can lock more than once before MC pulls a log. Keep the newest few: storage is small. */
export const LOCK_EVIDENCE_MAX = 3;

function read(storage) {
  try {
    const v = JSON.parse(storage.getItem(LOCK_EVIDENCE_KEY) || '[]');
    return Array.isArray(v) ? v.filter(e => e && typeof e === 'object' && Number.isFinite(e.id)) : [];
  } catch (_) { return []; }
}
function write(storage, list) {
  try {
    if (list.length) storage.setItem(LOCK_EVIDENCE_KEY, JSON.stringify(list));
    else storage.removeItem(LOCK_EVIDENCE_KEY);
    return true;
  } catch (_) { return false; }
}

/** Saves one lock's evidence: `lock` is the engine's verdict ({at, match_id}), `lines` the log ring's lines and
 *  `frames` BrxLink's frame ring ({t, dir, f}). Takes the last LOCK_EVIDENCE_LINES and LOCK_EVIDENCE_FRAMES.
 *  @param {Storage|null|undefined} storage
 *  @param {{lock?: {at?: number|null, match_id?: string|null}|null, lines?: any[], frames?: {t:any, dir:any, f:any}[], wall?: number}} [ev] */
export function saveLockEvidence(storage, { lock, lines = [], frames = [], wall = Date.now() } = {}) {
  if (!storage) return null;
  const list = read(storage);
  const id = Math.max(wall, ...list.map(e => e.id + 1));
  const entry = {
    id, at: lock && lock.at || null, match_id: lock && lock.match_id || null, saved_wall: wall,
    lines: lines.slice(-LOCK_EVIDENCE_LINES).map(String),
    frames: frames.slice(-LOCK_EVIDENCE_FRAMES).map(f => `${f.t} ${f.dir} ${f.f}`),
  };
  list.push(entry);
  while (list.length > LOCK_EVIDENCE_MAX) list.shift();
  // A full storage drops the oldest saved lock before it gives up on this one.
  while (!write(storage, list) && list.length > 1) list.shift();
  return id;
}

/** The text block a log upload carries, and the newest id in it (null when nothing is saved).
 *  @returns {{text: string|null, through: number|null}} */
export function lockEvidenceBlock(storage) {
  const list = storage ? read(storage) : [];
  if (!list.length) return { text: null, through: null };
  const text = list.map(e => [
    `--- gun lock evidence (saved at the lock verdict, match ${e.match_id || '?'}, lock at ${e.at ?? '?'}, wall ${new Date(e.saved_wall || 0).toISOString()}) ---`,
    `--- log lines before the lock (last ${e.lines.length}) ---`,
    ...e.lines,
    `--- ble frames before the lock (last ${e.frames.length}) ---`,
    ...e.frames,
    '--- end of gun lock evidence ---',
  ].join('\n')).join('\n');
  return { text, through: list[list.length - 1].id };
}

/** MC holds an upload that carried every saved entry up to id `through`: drop those, keep any saved since. */
export function clearLockEvidence(storage, through) {
  if (!storage || !Number.isFinite(through)) return;
  write(storage, read(storage).filter(e => e.id > through));
}
