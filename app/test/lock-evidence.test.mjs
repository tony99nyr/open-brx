// F695 (field 2026-12-06): a gun lock's log lines and link frames survive a force close and ride the next log upload.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { saveLockEvidence, lockEvidenceBlock, clearLockEvidence, LOCK_EVIDENCE_LINES, LOCK_EVIDENCE_FRAMES,
  LOCK_EVIDENCE_MAX, LOCK_EVIDENCE_KEY } from '../src/lockevidence.js';
import { Engine, GUN_SILENT_MS, GUN_PROBE_GAP_MS, GUN_PROBE_REPLY_MS } from '../src/engine.js';

function storage() {
  const m = new Map();
  return { getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k), m };
}
const lines = n => Array.from({ length: n }, (_, i) => `[00:00:00] line ${i}`);
const frames = n => Array.from({ length: n }, (_, i) => ({ t: 1000 + i, dir: 'in', f: `$HP,${i},*` }));

test('F695: the lock saves the last lines and frames, and a new store (an app restart) still reads them', () => {
  const st = storage();
  const id = saveLockEvidence(st, { lock: { at: 5, match_id: 'm1' }, lines: lines(500), frames: frames(900), wall: 1_700_000_000_000 });
  const after = { getItem: k => st.getItem(k) };   // the same disk, read by a fresh page
  const b = lockEvidenceBlock(after);
  assert.equal(b.through, id);
  assert.match(b.text, /gun lock evidence .*match m1/);
  assert.ok(b.text.includes('line 499') && b.text.includes(`line ${500 - LOCK_EVIDENCE_LINES}`) && !b.text.includes(`line ${499 - LOCK_EVIDENCE_LINES}\n`));
  assert.ok(b.text.includes('$HP,899,*') && b.text.includes(`$HP,${900 - LOCK_EVIDENCE_FRAMES},*`) && !b.text.includes(`$HP,${899 - LOCK_EVIDENCE_FRAMES},*`));
});

test('F695: an upload clears only the entries it carried; a lock saved meanwhile stays for the next upload', () => {
  const st = storage();
  saveLockEvidence(st, { lock: { at: 1, match_id: 'm1' }, lines: ['a'], wall: 100 });
  const carried = lockEvidenceBlock(st).through;
  saveLockEvidence(st, { lock: { at: 2, match_id: 'm1' }, lines: ['b'], wall: 100 });   // same wall ms: ids stay unique
  clearLockEvidence(st, carried);
  const b = lockEvidenceBlock(st);
  assert.ok(b.text.includes('\nb\n') && !b.text.includes('\na\n'));
  clearLockEvidence(st, b.through);
  assert.equal(st.getItem(LOCK_EVIDENCE_KEY), null);
  assert.deepEqual(lockEvidenceBlock(st), { text: null, through: null });
});

test('F695: storage keeps the newest few locks, and a broken value reads as none', () => {
  const st = storage();
  for (let i = 0; i < LOCK_EVIDENCE_MAX + 2; i++) saveLockEvidence(st, { lock: { at: i, match_id: `m${i}` }, wall: 10 + i });
  assert.equal(JSON.parse(st.getItem(LOCK_EVIDENCE_KEY)).length, LOCK_EVIDENCE_MAX);
  assert.ok(!lockEvidenceBlock(st).text.includes('match m0,'));
  st.setItem(LOCK_EVIDENCE_KEY, '{not json');
  assert.deepEqual(lockEvidenceBlock(st), { text: null, through: null });
});

test('F695: the engine calls onGunLock once, at the verdict, after the verdict line is logged', () => {
  let now = 1_000_000;
  const logged = [], calls = [];
  const eng = new Engine({ writer: () => true, emit: () => {}, report: () => {}, now: () => now, synced: () => true,
    storage: storage(), log: m => logged.push(m), delay: (_ms, fn) => fn(), rng: () => 0 });
  eng.onGunLock = lock => calls.push({ lock, lastLine: logged[logged.length - 1] });
  Object.assign(eng, { phase: 'live', spawned: true, alive: true, bleUp: true, matchId: 'm1', lastGunFrameAt: now });
  const tick = ms => { now += ms; eng._gunLockTick(now); };
  tick(GUN_SILENT_MS); eng._gunProbe && (eng._gunProbe.writing = false);
  tick(GUN_PROBE_GAP_MS); eng._gunProbe && (eng._gunProbe.writing = false);
  tick(GUN_PROBE_REPLY_MS);
  assert.ok(eng.gunLocked, 'control: the verdict fired');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].lock.match_id, 'm1');
  assert.match(calls[0].lastLine, /gun locked/);
  tick(GUN_SILENT_MS);
  assert.equal(calls.length, 1, 'a held verdict does not save again');
});
