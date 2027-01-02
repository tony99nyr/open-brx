// Control point (kind 5) tests — node --test. docs/spec/utility.md §5 row `control`, FOLLOWUPS K1.
//
// Every "nothing happened" assertion below is paired with a POSITIVE half on the same code path, because
// "no progress" is also exactly what a station with no control logic at all reports (F40,
// `guards-read-artefacts`): a guard that only checks the zero passes on a deleted feature.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ControlPoint, ControlAdvertiser, HillFollower } from '../src/control.js';
import { encodeUuid, decodeUuid, PLAYER_STATE } from '../src/beacon.js';
import { STATION_TEAM_ANY, ADVERT_CONTROL_STATE, HILL_REFUSED_TID, HILL_MAX_STEP_MS } from '../src/transport/contract.gen.js';

const RED = 0, BLUE = 1, GREEN = 3;     // the claimable tids: 2 is refused (F82), 4-7 are colours

/** A `Presence.players()` entry as utility.js sees one. */
function P(team, { id = 1, alive = true, present = true } = {}) {
  return { role: 'player', id, team, state: alive ? PLAYER_STATE.alive : 0, value: 0, present, rssi: -60 };
}
/** Run the point for `ms` in 250 ms steps, the cadence utility.js ticks at. Returns every event seen. */
function run(pt, players, ms, { step = 250, t0 = 1_000_000 } = {}) {
  const events = [];
  let now = pt.at == null ? t0 : pt.at;
  events.push(...pt.update(players, now).events);   // dt = 0, but the roster edges still fire on it
  for (let i = 0; i < Math.round(ms / step); i++) { now += step; events.push(...pt.update(players, now).events); }
  return events;
}
const held = pt => !!(pt.advert().state & ADVERT_CONTROL_STATE.held);

// ---------- rate = the NET difference of living, present players ----------

test('control: 1v0 converts a neutral point at the base rate', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 5000);
  assert.ok(Math.abs(pt.progress - 50) < 1, `10 %/s for 5 s ≈ 50%, got ${pt.progress}`);
  assert.equal(pt.owner, STATION_TEAM_ANY, 'not captured yet — no flip before 100');
  assert.equal(pt.capturing, RED, 'RED owns the bar while it builds');
  run(pt, [P(RED)], 5000);
  assert.equal(pt.owner, RED, '10 s at 10 %/s captures it');
  assert.equal(pt.progress, 100);
});

test('control: 2v0 converts at exactly TWICE the 1v0 rate', () => {
  const one = new ControlPoint({ captureS: 10 }); run(one, [P(RED, { id: 1 })], 4000);
  const two = new ControlPoint({ captureS: 10 }); run(two, [P(RED, { id: 1 }), P(RED, { id: 2 })], 4000);
  assert.ok(Math.abs(one.progress - 40) < 1, `1v0 ≈ 40%, got ${one.progress}`);
  assert.ok(Math.abs(two.progress - 80) < 1, `2v0 ≈ 80%, got ${two.progress}`);
  assert.ok(Math.abs(two.progress - 2 * one.progress) < 1, 'net 2 is exactly twice net 1');
});

test('control: 2v1 converts at the 1v0 rate — the NET difference, not a freeze', () => {
  const solo = new ControlPoint({ captureS: 10 }); run(solo, [P(RED, { id: 1 })], 4000);
  const push = new ControlPoint({ captureS: 10 });
  run(push, [P(RED, { id: 1 }), P(RED, { id: 2 }), P(BLUE, { id: 3 })], 4000);
  assert.ok(Math.abs(push.progress - solo.progress) < 1, `2v1 must move like 1v0 (${push.progress} vs ${solo.progress})`);
  assert.equal(push.net, 1, 'net is the lead, in players');
  assert.ok(push.contested, 'and it is contested the whole time — contested does NOT freeze it');
});

test('control: 1v1 nets zero and nothing moves (and the same pair minus one DOES move)', () => {
  const even = new ControlPoint({ captureS: 10 });
  run(even, [P(RED, { id: 1 }), P(BLUE, { id: 2 })], 8000);
  assert.equal(even.progress, 0, 'an even count nets zero');
  assert.equal(even.net, 0);
  assert.equal(even.dir, 0, 'and the bar is static, not rising');
  // The positive half: zero progress must not be what this code ALWAYS reports.
  const odd = new ControlPoint({ captureS: 10 });
  run(odd, [P(RED, { id: 1 })], 8000);
  assert.ok(odd.progress > 70, `the same push without the defender converts (got ${odd.progress})`);
});

test('control: net is the LARGEST SINGLE rival, never the sum — so 2v1v1 converts slowly (spec §5d.1)', () => {
  // In a TWO-team game "largest single rival" and "the sum of the others" are indistinguishable, which is
  // why this needs its own test: with three teams on the point the two readings disagree, and only the
  // largest-single reading lets a pair convert against two opponents split across two teams.
  const three = new ControlPoint({ captureS: 10 });
  run(three, [P(RED, { id: 1 }), P(RED, { id: 2 }), P(BLUE, { id: 3 }), P(GREEN, { id: 4 })], 4000);
  assert.equal(three.net, 1, '2 v 1 v 1 nets 1 (2 - 1), not 0 (2 - 2)');
  assert.ok(three.progress > 30, `so the pair converts, slowly (got ${three.progress})`);
  // and one rival team of EQUAL size does stall it, which is the other half of the same rule
  const even = new ControlPoint({ captureS: 10 });
  run(even, [P(RED, { id: 1 }), P(RED, { id: 2 }), P(BLUE, { id: 3 }), P(BLUE, { id: 4 }), P(GREEN, { id: 5 })], 4000);
  assert.equal(even.net, 0, '2 v 2 v 1 stalls');
  assert.equal(even.progress, 0);
  const three2 = new ControlPoint({ captureS: 10 });
  run(three2, [P(RED, { id: 1 }), P(RED, { id: 2 }), P(RED, { id: 3 }), P(BLUE, { id: 4 }), P(BLUE, { id: 5 }), P(GREEN, { id: 6 })], 2000);
  assert.equal(three2.net, 1, '3 v 2 v 1 converts');
});

test('control: a tie for the lead nets zero and net is never negative (spec §5d.1)', () => {
  const tie = new ControlPoint({ captureS: 10 });
  run(tie, [P(RED, { id: 1 }), P(BLUE, { id: 2 }), P(GREEN, { id: 3 })], 6000);
  assert.equal(tie.net, 0, 'three teams one each: nobody leads');
  assert.equal(tie.progress, 0);
  // A lone HOLDER facing two separate rivals stalls rather than being drained (the FFA case in §5d.1).
  const ffa = new ControlPoint({ captureS: 10 });
  run(ffa, [P(RED)], 10000);
  assert.equal(ffa.owner, RED);
  run(ffa, [P(RED, { id: 1 }), P(BLUE, { id: 2 }), P(GREEN, { id: 3 })], 6000);
  assert.equal(ffa.progress, 100, 'RED nets 1-1=0, so its point stalls at full rather than draining');
  assert.ok(ffa.net >= 0, 'net is never negative');
  // Positive half: one of the rivals brings a friend and the point DOES start to drain.
  run(ffa, [P(RED, { id: 1 }), P(BLUE, { id: 2 }), P(BLUE, { id: 4 }), P(GREEN, { id: 3 })], 3000);
  assert.ok(ffa.progress < 100, `2 BLUE against 1 RED and 1 GREEN drains it (got ${ffa.progress})`);
});

test('control: net is clamped to netCap, so a rush is fast and not instant (spec §5d.1)', () => {
  const many = [1, 2, 3, 4, 5, 6].map(id => P(RED, { id }));
  const capped = new ControlPoint({ captureS: 10, netCap: 3 });
  run(capped, [...many], 2000);
  assert.equal(capped.net, 3, 'six attackers count as three');
  assert.ok(Math.abs(capped.progress - 60) < 2, `so 2 s moves 60%, not 120 (got ${capped.progress})`);
  // The positive half: raise the cap and the SAME six players do move faster, so the clamp is a clamp and
  // not a hard-coded ceiling on the rate.
  const loose = new ControlPoint({ captureS: 10, netCap: 6 });
  run(loose, [...many], 1000);
  assert.equal(loose.net, 6);
  assert.ok(Math.abs(loose.progress - 60) < 2, `six uncapped move 60% in 1 s (got ${loose.progress})`);
});

test('control: capture_s is the knob, and the rate it implies is 100/capture_s per net player (spec §5d.1)', () => {
  const fast = new ControlPoint({ captureS: 4 });
  assert.equal(fast.rate, 25);
  run(fast, [P(RED)], 4000);
  assert.equal(fast.owner, RED, 'capture_s 4 means one phase takes 4 s at net 1');
  const slow = new ControlPoint({ captureS: 20 });
  run(slow, [P(RED)], 4000);
  assert.ok(Math.abs(slow.progress - 20) < 1, `capture_s 20 is a fifth as fast (got ${slow.progress})`);
  assert.equal(slow.owner, STATION_TEAM_ANY);
});

test('control: the capture log records every crossing, both ways, and survives a restart (spec §5d.6)', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);
  assert.deepEqual(pt.log.map(e => [e.from, e.to]), [[null, RED]], 'a neutral point taken from nobody');
  run(pt, [P(BLUE)], 10000);
  assert.deepEqual(pt.log.map(e => [e.from, e.to]), [[null, RED], [RED, null]], 'then RED losing it to neutral');
  run(pt, [P(BLUE)], 10000);
  assert.deepEqual(pt.log.map(e => [e.from, e.to]), [[null, RED], [RED, null], [RED, BLUE]], 'then BLUE completing the steal');
  assert.ok(pt.log.every(e => Number.isFinite(e.t)), 'every entry is stamped');
  assert.deepEqual(new ControlPoint().restore(pt.snapshot()).log.map(e => [e.from, e.to]),
    [[null, RED], [RED, null], [RED, BLUE]], 'and the whole log comes back after a restart');
  assert.deepEqual(new ControlPoint().log, [], 'a fresh point has no log');
});

test('control: a DOWN player on the point contributes nothing — and the same player alive does', () => {
  const down = new ControlPoint({ captureS: 10 });
  run(down, [P(RED, { id: 1, alive: false })], 6000);
  assert.equal(down.progress, 0, 'a body on the point is not a capture');
  assert.equal(down.counts[RED], undefined, 'and it is not counted at all');
  const up = new ControlPoint({ captureS: 10 });
  run(up, [P(RED, { id: 1, alive: true })], 6000);
  assert.ok(up.progress > 50, `the SAME player alive converts (got ${up.progress})`);
  assert.equal(up.counts[RED], 1);
  // And a down defender cannot hold a point either: 1 alive vs 1 down is 1v0, not 1v1.
  const mixed = new ControlPoint({ captureS: 10 });
  run(mixed, [P(RED, { id: 1 }), P(BLUE, { id: 2, alive: false })], 6000);
  assert.ok(mixed.progress > 50, 'a DOWN defender does not contest');
  assert.equal(mixed.contested, false);
});

test('control: a player outside the bubble contributes nothing — and the same player present does', () => {
  const far = new ControlPoint({ captureS: 10 });
  run(far, [P(RED, { id: 1, present: false })], 6000);
  assert.equal(far.progress, 0, 'in radio range is not on the point');
  const near = new ControlPoint({ captureS: 10 });
  run(near, [P(RED, { id: 1, present: true })], 6000);
  assert.ok(near.progress > 50, `the SAME player present converts (got ${near.progress})`);
});

// ---------- two phases: drain to neutral, THEN build. Never a flip ----------

test('control: an enemy-held point DRAINS to neutral first and only then builds — no instant flip', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);
  assert.equal(pt.owner, RED, 'precondition: RED holds it');

  const seen = run(pt, [P(BLUE)], 5000);
  assert.equal(pt.owner, RED, 'halfway through the drain RED STILL holds it — this is the no-flip rule');
  assert.ok(Math.abs(pt.progress - 50) < 1, `draining, not flipping (got ${pt.progress})`);
  assert.equal(pt.dir, -1, 'and the bar is visibly falling');
  assert.equal(seen.length, 0, 'nothing has changed hands yet');

  const toNeutral = run(pt, [P(BLUE)], 5000);
  assert.equal(pt.owner, STATION_TEAM_ANY, 'at 0 the point is NOBODY’s');
  assert.equal(held(pt), false);
  const n = toNeutral.find(e => e.type === 'neutralised');
  assert.ok(n && n.team === RED && n.by === BLUE, 'RED lost it to BLUE at zero');
  assert.ok(!toNeutral.some(e => e.type === 'captured'), 'and BLUE has NOT captured it at the same instant');

  const toBlue = run(pt, [P(BLUE)], 10000);
  assert.equal(pt.owner, BLUE, 'a further 10 s of building hands it over');
  const c = toBlue.find(e => e.type === 'captured');
  assert.ok(c && c.team === BLUE && c.from === RED, 'and the capture names who was robbed');
});

test('control: stealing a held point costs twice a neutral one (the 200-vs-100 unit rule)', () => {
  const fresh = new ControlPoint({ captureS: 10 });
  run(fresh, [P(RED)], 10000);
  assert.equal(fresh.owner, RED, 'a neutral point falls in 10 s');
  const steal = new ControlPoint({ captureS: 10 });
  run(steal, [P(RED)], 10000);
  run(steal, [P(BLUE)], 10000);
  assert.notEqual(steal.owner, BLUE, 'ten seconds only got BLUE to neutral');
  run(steal, [P(BLUE)], 10000);
  assert.equal(steal.owner, BLUE, 'twenty takes it');
});

test('control: a step that crosses zero carries its work into the new phase and never reads as stalled', () => {
  // Caught on the real screen (tools/screens.mjs #54): the tick on which a point crossed zero used to
  // report dir 0, so a defender watched "RED STALLED AT 0%" with RED standing on the point, and the step's
  // remaining work was thrown away at the boundary.
  const pt = new ControlPoint({ captureS: 10 }).restore({ owner: RED, progress: 1 });   // RED holds it, barely
  pt.update([P(BLUE)], 1_000_000);
  const r = pt.update([P(BLUE)], 1_000_250);       // 2.5 units: 1 drains it to neutral, 1.5 builds BLUE
  assert.ok(r.events.some(e => e.type === 'neutralised'), 'RED lost it');
  assert.equal(pt.owner, STATION_TEAM_ANY);
  assert.equal(pt.capturing, BLUE, 'BLUE now owns the bar');
  assert.ok(Math.abs(pt.progress - 1.5) < 0.01, `the overshoot became BLUE's progress (got ${pt.progress})`);
  assert.equal(pt.dir, 1, 'and it reads as RISING for BLUE on that very tick, not stalled');
  assert.ok(!!(pt.advert().state & ADVERT_CONTROL_STATE.rising), 'which is what goes out on the wire');
  // The positive half for the other boundary: a step that hits 100 stops there and reads as HELD, not rising.
  const cap = new ControlPoint({ captureS: 10 }).restore({ owner: STATION_TEAM_ANY, capturing: BLUE, progress: 99 });
  cap.update([P(BLUE)], 1_000_000); cap.update([P(BLUE)], 1_000_250);
  assert.equal(cap.owner, BLUE); assert.equal(cap.progress, 100);
  assert.equal(cap.dir, 0, 'a point pinned at 100 for its owner is held, not rising');
});

test('control: a contender pushed back off a half-built bar loses the build, and the defender rebuilds', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);            // RED holds it
  run(pt, [P(BLUE)], 10000);           // drained to neutral, BLUE holds the bar at 0
  run(pt, [P(BLUE)], 5000);            // BLUE builds to 50
  assert.equal(pt.capturing, BLUE); assert.ok(Math.abs(pt.progress - 50) < 1);
  run(pt, [P(RED, { id: 9 })], 3000);  // RED pushes BLUE's build back down
  assert.ok(Math.abs(pt.progress - 20) < 1, `BLUE's build drains (got ${pt.progress})`);
  assert.equal(pt.owner, STATION_TEAM_ANY, 'still nobody’s');
  run(pt, [P(RED, { id: 9 })], 12000);
  assert.equal(pt.owner, RED, 'and RED takes it back through zero');
});

// ---------- contested ----------

test('control: contested is a measured edge with both halves, and it appears in the advert', () => {
  const pt = new ControlPoint({ captureS: 10 });
  const a = run(pt, [P(RED, { id: 1 })], 1000);
  assert.equal(pt.contested, false, 'one team alone is not contested');
  assert.equal(!!(pt.advert().state & ADVERT_CONTROL_STATE.contested), false);
  assert.ok(!a.some(e => e.type === 'contested'));

  const b = run(pt, [P(RED, { id: 1 }), P(BLUE, { id: 2 })], 1000);
  assert.equal(pt.contested, true, 'two teams on it IS contested');
  assert.ok(!!(pt.advert().state & ADVERT_CONTROL_STATE.contested), 'and it goes out on the wire (byte 10 bit 1)');
  assert.equal(b.filter(e => e.type === 'contested').length, 1, 'the edge fires exactly once, not every tick');

  const c = run(pt, [P(RED, { id: 1 })], 1000);
  assert.equal(pt.contested, false, 'the defender leaving clears it');
  assert.equal(c.filter(e => e.type === 'uncontested').length, 1);
});

// ---------- F82: tid 2 ----------

test('control: F82 — a tid-2 team can never take or hold a point, and tid 0/1/3 can', () => {
  const two = new ControlPoint({ captureS: 10 });
  const ev = run(two, [P(HILL_REFUSED_TID, { id: 1 }), P(HILL_REFUSED_TID, { id: 2 })], 20000);
  assert.equal(two.owner, STATION_TEAM_ANY, 'a tid-2 push converts nothing');
  assert.equal(two.progress, 0);
  assert.equal(two.advert().team, STATION_TEAM_ANY, 'and the advert never NAMES team 2 as the owner');
  assert.equal(ev.filter(e => e.type === 'refused').length, 1, 'the operator is told once, not per tick');
  assert.equal(two.refusedSeen, true);
  // The decidable-roster control: the SAME push on a claimable tid converts, so "nothing happened" above
  // is the refusal and not a dead state machine.
  for (const tid of [RED, BLUE, GREEN]) {
    const ok = new ControlPoint({ captureS: 10 });
    run(ok, [P(tid, { id: 1 }), P(tid, { id: 2 })], 20000);
    assert.equal(ok.owner, tid, `tid ${tid} takes the same point`);
    assert.equal(ok.advert().team, tid);
  }
});

test('control: F82 — a tid-2 player cannot CONTEST a point either (they are not on the wire at all)', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED, { id: 1 }), P(HILL_REFUSED_TID, { id: 2 })], 6000);
  assert.equal(pt.contested, false, 'a refused team cannot deny a point it could never hold');
  assert.ok(pt.progress > 50, `RED converts through them (got ${pt.progress})`);
  // Positive half: a CLAIMABLE second team on the same roster does contest and does slow it down.
  const real = new ControlPoint({ captureS: 10 });
  run(real, [P(RED, { id: 1 }), P(BLUE, { id: 2 })], 6000);
  assert.equal(real.contested, true);
  assert.equal(real.progress, 0);
});

test('control: a colour tid (4-7) has no claim, but tid 3 does', () => {
  const colour = new ControlPoint({ captureS: 10 });
  run(colour, [P(6)], 6000);
  assert.equal(colour.progress, 0, 'tids 4-7 are colours, not teams');
  const green = new ControlPoint({ captureS: 10 });
  run(green, [P(GREEN)], 6000);
  assert.ok(green.progress > 50, 'tid 3 is a real team');
});

// ---------- the advert bytes ----------

test('control: byte 9 + the held bit make "RED owns it" and "RED is taking it" different states', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 4000);
  let v = pt.advert();
  assert.equal(v.team, RED, 'byte 9 names whose progress the bar is');
  assert.equal(v.state & ADVERT_CONTROL_STATE.held, 0, 'but NOT held: nobody owns it at 40%');
  assert.ok(v.state & ADVERT_CONTROL_STATE.rising);
  assert.ok(Math.abs(v.value - 40) <= 1, 'byte 11 is the progress percent');
  run(pt, [P(RED)], 6000);
  v = pt.advert();
  assert.equal(v.team, RED);
  assert.ok(v.state & ADVERT_CONTROL_STATE.held, 'at 100 it is held');
  assert.equal(v.value, 100);
  assert.equal(v.state & ADVERT_CONTROL_STATE.rising, 0, 'a point pinned at 100 is held, not still rising');
});

test('control: the advert triple survives the 16-byte codec round trip', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(BLUE, { id: 1 }), P(BLUE, { id: 2 }), P(RED, { id: 3 })], 3000);
  const v = pt.advert();
  const d = decodeUuid(encodeUuid({ role: 'station', id: 42, kind: 'control', ...v, seq: 7, game: 0, threshold: -74 }));
  assert.equal(d.kind, 'control');
  assert.equal(d.team, v.team); assert.equal(d.state, v.state); assert.equal(d.value, v.value);
  assert.ok(d.state & ADVERT_CONTROL_STATE.contested, 'contested rides through the wire');
  assert.ok(d.state & ADVERT_CONTROL_STATE.rising, 'so does the direction');
});

test('control: timeToChange() is the seconds a defender has, and it halves when the push doubles', () => {
  const one = new ControlPoint({ captureS: 10 }); run(one, [P(RED, { id: 1 })], 2000);
  const two = new ControlPoint({ captureS: 10 }); run(two, [P(RED, { id: 1 }), P(RED, { id: 2 })], 1000);
  assert.ok(Math.abs(one.progress - two.progress) < 1, 'same progress, different push');
  assert.ok(Math.abs(one.timeToChange() - 2 * two.timeToChange()) < 0.2, `twice the players, half the time (${one.timeToChange()} vs ${two.timeToChange()})`);
  const idle = new ControlPoint({ captureS: 10 }); run(idle, [], 2000);
  assert.equal(idle.timeToChange(), null, 'nothing moving has no eta');
});

// ---------- persistence ----------

test('control: progress AND owner survive a restart, and a fresh point does not inherit them', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);          // RED holds it
  run(pt, [P(BLUE)], 4000);          // drained to 60
  const saved = JSON.parse(JSON.stringify(pt.snapshot()));

  const back = new ControlPoint({ captureS: 10 }).restore(saved);
  assert.equal(back.owner, RED, 'the owner came back');
  assert.ok(Math.abs(back.progress - 60) < 1, `the progress came back (got ${back.progress})`);
  assert.ok(back.advert().state & ADVERT_CONTROL_STATE.held, 'and it still reads as held');
  // And it keeps going from there rather than restarting the drain.
  run(back, [P(BLUE)], 6000);
  assert.equal(back.owner, STATION_TEAM_ANY, 'six more seconds of draining finishes the job it was part-way through');

  // The positive half: a point that was NOT restored starts blank, so the check above is not reading a
  // default that happens to look right.
  const blank = new ControlPoint({ captureS: 10 });
  assert.equal(blank.owner, STATION_TEAM_ANY); assert.equal(blank.progress, 0);
  assert.equal(new ControlPoint({ captureS: 10 }).restore(null).progress, 0, 'a junk restore is blank, not a throw');
});

test('control: a restore can never bring back a tid-2 owner (F82 survives the round trip)', () => {
  const back = new ControlPoint().restore({ owner: HILL_REFUSED_TID, progress: 100, capturing: HILL_REFUSED_TID });
  assert.equal(back.owner, STATION_TEAM_ANY, 'a hand-edited or stale save cannot install team 2 as the owner');
  assert.equal(back.capturing, null);
  const ok = new ControlPoint().restore({ owner: BLUE, progress: 100 });
  assert.equal(ok.owner, BLUE, 'a real owner does come back');
});

test('control: a backgrounded station does not hand over the point on its first tick back', () => {
  const pt = new ControlPoint({ captureS: 10 });
  pt.update([P(RED)], 1_000_000);
  pt.update([P(RED)], 1_000_000 + 600_000);   // ten minutes asleep
  assert.ok(pt.progress <= 10 + 0.01, `one step is capped at 1 s of play, got ${pt.progress}`);
  // Positive half: ten real seconds of ticking DOES capture it.
  const awake = new ControlPoint({ captureS: 10 });
  run(awake, [P(RED)], 10000);
  assert.equal(awake.owner, RED);
});

// ---------- seq / republish policy ----------

test('control: seq bumps on every published change, and a progress-only change is rate-limited', () => {
  const ad = new ControlAdvertiser({ minIntervalMs: 1000 });
  const v = (team, state, value) => ({ team, state, value });
  let now = 1000;
  assert.equal(ad.due(v(STATION_TEAM_ANY, 0, 0), now), 'first', 'the first advert always goes out');
  assert.equal(ad.published(v(STATION_TEAM_ANY, 0, 0), now), 1, 'seq starts at 1');
  assert.equal(ad.due(v(STATION_TEAM_ANY, 0, 0), now), null, 'nothing changed: no republish, no seq bump');
  assert.equal(ad.seq, 1);

  now += 100;
  assert.equal(ad.due(v(RED, ADVERT_CONTROL_STATE.rising, 3), now), 'state', 'a team/state change is urgent, not rate-limited');
  assert.equal(ad.published(v(RED, ADVERT_CONTROL_STATE.rising, 3), now), 2, 'and it bumps seq');

  now += 250;
  assert.equal(ad.due(v(RED, ADVERT_CONTROL_STATE.rising, 6), now), null, 'progress alone, too soon: hold the advert');
  now += 800;
  assert.equal(ad.due(v(RED, ADVERT_CONTROL_STATE.rising, 6), now), 'progress', 'past the interval it goes out');
  assert.equal(ad.published(v(RED, ADVERT_CONTROL_STATE.rising, 6), now), 3);

  // contested is a state, so it must NOT wait for the rate limit — that is the whole point of the split.
  now += 10;
  assert.equal(ad.due(v(RED, ADVERT_CONTROL_STATE.rising | ADVERT_CONTROL_STATE.contested, 6), now), 'state');
});

test('control: seq wraps at a byte rather than escaping byte 12', () => {
  const ad = new ControlAdvertiser();
  for (let i = 0; i < 300; i++) ad.published({ team: i & 3, state: 0, value: i & 0x7f }, i * 2000);
  assert.ok(ad.seq >= 0 && ad.seq <= 255, `seq stayed inside a byte (got ${ad.seq})`);
  assert.equal(ad.seq, 300 & 0xff);
});

// ---------- the reading the screen animates ----------

test('control: the station knows who is contributing and who is down, per team', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED, { id: 1 }), P(RED, { id: 2 }), P(RED, { id: 3, alive: false }), P(BLUE, { id: 4 }), P(BLUE, { id: 5, present: false })], 1000);
  assert.deepEqual(pt.counts, { [RED]: 2, [BLUE]: 1 }, 'the down RED and the far BLUE are not counted');
  assert.equal(pt.lead, RED);
  assert.equal(pt.net, 1);
  assert.equal(pt.contested, true);
  assert.equal(pt.dir, 1, 'and the bar is rising for RED');
});

test('control: possession time is tallied per team for the station’s own recap', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);
  const atCapture = pt.holdMs[RED] || 0;
  run(pt, [P(RED)], 5000);
  assert.ok((pt.holdMs[RED] || 0) - atCapture >= 4500, `RED accrued its hold time (got ${pt.holdMs[RED] - atCapture} ms)`);
  assert.equal(pt.holdMs[BLUE], undefined, 'a team that never held it has no tally');
  assert.ok((new ControlPoint().restore(pt.snapshot()).holdMs[RED] || 0) > 0, 'and the tally survives a restart');
});

test('control: the station hold tally pauses while contested and resumes when clear', () => {
  const pt = new ControlPoint({ captureS: 10 }).restore({ owner: RED, progress: 100 });
  run(pt, [P(RED)], 2000);
  const held = pt.holdMs[RED];
  run(pt, [P(RED), P(BLUE)], 3000);
  assert.equal(pt.contested, true);
  assert.equal(pt.holdMs[RED], held, 'contested time is not credited');
  run(pt, [P(RED)], 2000);
  assert.equal(pt.contested, false);
  assert.ok(pt.holdMs[RED] >= held + 1750, 'uncontested possession accrues again');
});

// ---------- F103: possession is elapsed time; the F82 banner follows the player ----------

test('control: F103 — possession is credited in ELAPSED time, while conversion stays clamped per tick', () => {
  // `holdMs` used to add the same 1 s-clamped `dtMs` that bounds capture work, so a throttled or backgrounded
  // station that held the point for a minute credited its owner ONE SECOND -- a plausible wrong number in the
  // one figure the match is scored on. The two clocks are separate now.
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10000);
  assert.equal(pt.owner, RED);
  const t0 = pt.at, before = pt.holdMs[RED] || 0;   // captured on the last tick: nothing accrued yet
  pt.update([P(RED)], t0 + 60_000);                      // one tick, a minute later: the phone was throttled
  assert.ok(pt.holdMs[RED] - before >= 60_000 - 1, `a minute held is a minute credited (got ${pt.holdMs[RED] - before})`);
  // CONTROL: conversion over the same gap is still clamped -- the sleeping-station guard is intact.
  const blue = new ControlPoint({ captureS: 10 });
  blue.update([P(BLUE)], 1_000_000);
  blue.update([P(BLUE)], 1_000_000 + 60_000);
  assert.ok(blue.progress <= 10 + 0.01, `one step is still capped at 1 s of capture work (got ${blue.progress})`);
  assert.equal(blue.holdMs[BLUE], undefined, 'and nobody is credited for a point nobody owns');
});

test('control: F103 — reassigning the tid-2 player off team 2 takes the F82 banner down within the match', () => {
  const pt = new ControlPoint({ captureS: 10 });
  const ev = run(pt, [P(HILL_REFUSED_TID, { id: 1 })], 2000);
  assert.equal(ev.filter(e => e.type === 'refused').length, 1);
  assert.equal(pt.refusedSeen, true, 'banner up while they stand here on tid 2');
  run(pt, [P(BLUE, { id: 1 })], 500);                    // the operator moved them to blue in Mission Control
  assert.equal(pt.refusedSeen, false, 'banner down: nobody on tid 2 is here any more');
  // told again if a refused player comes BACK -- the hazard is present again, not a stale latch
  const again = run(pt, [P(HILL_REFUSED_TID, { id: 1 })], 500);
  assert.equal(again.filter(e => e.type === 'refused').length, 1);
  assert.equal(pt.refusedSeen, true);
});

// Bench 2026-10-02 (0.4.16): a RED player (tid 0) stood on a phone hill blue held and never contested it. The
// whole station path, advert bytes in to ownership out, with tid 0 on the wire: a red player alone captures,
// and red beside blue contests (no conversion, no possession tally).
import { Presence } from '../src/beacon.js';
test('tid 0 end to end: a RED advert is heard, a lone red captures, red beside blue contests', () => {
  const pres = new Presence({ dwellMs: 0, game: 7 });
  const advert = (id, team) => encodeUuid({ role: 'player', id, team, state: PLAYER_STATE.alive, game: 7 });
  const hear = (now, ...ps) => { for (const [id, team] of ps) pres.observe([advert(id, team)], -50, now); pres.tick(now); };
  const cp = new ControlPoint();
  let t = 1000;
  hear(t, [2, 0]); cp.update(pres.players(), t);
  assert.equal(pres.players().find(p => p.id === 2)?.team, 0, 'the red advert decodes as team 0');
  assert.equal(pres.players().find(p => p.id === 2)?.present, true, 'and is present');
  for (let i = 0; i < 40; i++) { t += 1000; hear(t, [2, 0]); cp.update(pres.players(), t); }
  assert.equal(cp.owner, 0, 'a lone RED player captures the point');
  // blue arrives: red + blue on the point is contested, and the red-held point does not tally while it is
  const held = cp.holdMs[0];
  t += 1000; hear(t, [2, 0], [3, 1]); cp.update(pres.players(), t);
  assert.equal(cp.contested, true, 'red beside blue contests');
  t += 3000; hear(t, [2, 0], [3, 1]); cp.update(pres.players(), t);
  assert.equal(cp.holdMs[0], held, 'no possession accrues while contested');
});

// F440 (bench 2026-10-02, Tony: "a newer phone with stronger bluetooth shouldn't get an advantage"; "it should be a
// minimum threshold and you are in the circle"). The real station parameters: threshold -75, a 3 dB exit band (F440), the
// utility page's 0.8 s dwell. A SPARSE advertiser (adverts every 1.5-3 s) whose RSSI swings +/-10 dB but stays inside
// the circle must capture within 15 s; an arriving opponent must contest within its own advert interval; a player
// OUTSIDE the threshold never counts however often it advertises; and a player who walks out stops counting.
function rng(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32); }
function sim({ seed = 7, players, untilMs = 30000, stepMs = 250, thr = -75, presence = {} }) {
  const r = rng(seed);
  const pres = new Presence({ defaultThreshold: thr, dwellMs: 800, alpha: 0.35, game: 7, ...presence });
  const cp = new ControlPoint();
  const next = new Map(players.map(p => [p.id, p.from ?? 0]));
  const trace = [];
  for (let t = 0; t <= untilMs; t += stepMs) {
    for (const p of players) {
      if (t < (p.from ?? 0) || t >= (p.until ?? Infinity) || t < next.get(p.id)) continue;
      const mean = typeof p.mean === 'function' ? p.mean(t) : p.mean;
      pres.observe([encodeUuid({ role: 'player', id: p.id, team: p.team, state: PLAYER_STATE.alive, game: 7 })], mean + (r() * 2 - 1) * p.swing, t);
      next.set(p.id, t + p.gapMin + r() * (p.gapMax - p.gapMin));
    }
    pres.tick(t);
    cp.update(pres.players(), t);
    trace.push({ t, owner: cp.owner, contested: cp.contested, progress: cp.progress, counts: { ...cp.counts }, fading: pres.players().filter(p => p.fading).length });
  }
  return trace;
}
const sparse = (id, team, o = {}) => ({ id, team, mean: -70, swing: 10, gapMin: 1500, gapMax: 3000, ...o });   // -80..-60: dips past the threshold and the exit level
const dense = (id, team, o = {}) => ({ id, team, mean: -66, swing: 4, gapMin: 200, gapMax: 300, ...o });

test('F440: a sparse, noisy advertiser alone never stalls: it captures 10 s after it first counts, plus any time it spends fading (C.7)', () => {
  // Measured from the first moment it COUNTS on the point (its first advert at the threshold): before that it is
  // rightly outside the circle (seed 5's first two adverts read -75.2 and -75.1). After it, no dip or silence may
  // stall the 10 s conversion.
  // Round 2 (review 2026-10-04): the exit reads the 2 s window median, so a sparse phone's lone sample counts as much as a
  // dense phone's run (exit time no longer depends on advert rate). The price: a sparse phone whose two adverts in a row
  // read past the exit level for longer than the grace steps out briefly. Measured over 40 seeds of this +/-10 dB model:
  // 2 seeds stall, by 0.5 s and 1.5 s (seeds 4 and 5 here). Every other seed captures 10 s after it first counts.
  let stalled = 0;
  for (const seed of [1, 2, 3, 4, 5, 6, 7, 8]) {
    const tr = sim({ seed, players: [sparse(1, 0)] });
    const counted = tr.find(s => s.counts[0])?.t;
    const at = tr.find(s => s.owner === 0)?.t;
    assert.ok(counted != null && at != null, `seed ${seed}: counted at ${counted}, captured at ${at}`);
    const gapTicks = tr.filter(s => s.t >= counted && s.t < at && s.counts[0] !== 1).length;
    if (gapTicks) stalled++;
    assert.ok(gapTicks * 250 <= 2000, `seed ${seed}: out of the circle ${gapTicks * 250} ms between entry and capture (want <= 2 s)`);
    // F464: a gap longer than the 0.5 s decay delay also DRAINS the bar (10 points a second), so it costs up to twice its length.
    // C.7 (Tony 2026-10-16): a tick in the exit grace (FADING) pauses the build, so it costs its own length (no decay: it still counts).
    const fadingTicks = tr.filter(s => s.t >= counted && s.t < at && s.fading).length;
    assert.ok(at - counted <= 10500 + 2 * gapTicks * 250 + fadingTicks * 250, `seed ${seed}: captured ${at - counted} ms after it first counted, ${gapTicks * 250} ms out of the circle, ${fadingTicks * 250} ms fading (want 10 s, plus twice the gap, plus the fading time)`);
    assert.ok(at - counted <= 16000, `seed ${seed}: captured ${at - counted} ms after it first counted (Opus review: an absolute ceiling; 40 seeds of this model measured at most 15.75 s under the 1 s fade)`);
  }
  assert.ok(stalled <= 2, `${stalled} of 8 seeds stalled (measured: 2, seeds 4 and 5)`);
});

test('F440: a dense opponent arriving at a sparse owner\'s hill contests at once', () => {
  for (const seed of [1, 2, 3]) {
    const tr = sim({ seed, players: [sparse(1, 1), dense(2, 0, { from: 18000 })] });
    assert.equal(tr.find(s => s.t === 17750)?.owner, 1, `seed ${seed}: control: blue (sparse) holds before red arrives`);
    const c = tr.find(s => s.t >= 18000 && s.contested)?.t;
    assert.ok(c != null && c - 18000 <= 1000, `seed ${seed}: contested ${c == null ? 'never' : `${c - 18000} ms`} after red arrived (want <= 1000)`);
  }
});

test('F440: a SPARSE opponent contests within two of its own adverts, and stays contesting while in the circle', () => {
  for (const seed of [1, 2, 3, 4]) {
    const tr = sim({ seed, players: [dense(2, 1), sparse(1, 0, { from: 15000 })] });
    assert.equal(tr.find(s => s.t === 14750)?.owner, 1, `seed ${seed}: control: blue holds`);
    const first = tr.find(s => s.t >= 15000 && s.contested)?.t;
    assert.ok(first != null && first - 15000 <= 6000, `seed ${seed}: contested ${first == null ? 'never' : `${first - 15000} ms`} after the sparse red arrived (want <= 6000: two of its adverts)`);
    const after = tr.filter(s => s.t >= first + 500);
    assert.ok(after.every(s => s.contested), `seed ${seed}: stays contested while red is in the circle (dropped at ${after.find(s => !s.contested)?.t})`);
  }
});

test('F440 (review High): a player OUTSIDE the threshold never counts, however often it advertises', () => {
  // inside the hysteresis band but never at the threshold: -79 +/-3 never reaches -75, at 4 adverts a second
  const tr = sim({ seed: 2, players: [{ id: 4, team: 0, mean: -79, swing: 3, gapMin: 250, gapMax: 250 }] });
  assert.ok(tr.every(s => !s.counts[0]), 'never counted on the point');
  assert.ok(tr.every(s => s.owner !== 0 && s.progress === 0), 'never captures, never builds');
});

test('F440: a player who walks out of the circle stops counting promptly (falling RSSI, same phone)', () => {
  // red stands at -66 beside blue, then walks away: its RSSI falls 3 dB a second from 20 s, to well outside
  const walk = t => (t < 20000 ? -66 : -66 - 3 * ((t - 20000) / 1000));
  const tr = sim({ seed: 3, untilMs: 40000, players: [dense(2, 1), dense(1, 0, { from: 14000, mean: walk })] });
  assert.ok(tr.some(s => s.t >= 15000 && s.t < 20000 && s.contested), 'control: red contests while in the circle');
  // red crosses the exit level (-78) at about 24 s; the grace and the sighting window keep it at most a few seconds more
  const clear = tr.find(s => s.t >= 20000 && !s.contested)?.t;
  assert.ok(clear != null && clear <= 31000, `uncontested at ${clear} ms (want <= 31000: about 6 s past the exit level)`);
});

test('F440: the exit grace is what keeps a dipping player present (fails without it)', () => {
  const pres = (graceMs) => {
    const p = new Presence({ defaultThreshold: -75, dwellMs: 800, alpha: 1, exitGraceMs: graceMs, sightMs: 0 });
    const adv = encodeUuid({ role: 'player', id: 1, team: 0, state: PLAYER_STATE.alive, game: 0 });
    let t = 0; for (; t <= 1000; t += 250) { p.observe([adv], -65, t); p.tick(t); }
    // a 1.5 s deep dip (round 2, 2026-10-04: the exit reads the 2 s window median, so a dip must fill half of it)
    let stayed = p.players()[0].present;
    for (t += 250; t <= 2500; t += 250) { p.observe([adv], -85, t); p.tick(t); stayed &&= p.players()[0].present; }
    for (t += 350; t <= 4500; t += 250) { p.observe([adv], -66, t); p.tick(t); stayed &&= p.players()[0].present; }   // back
    return stayed;
  };
  assert.equal(pres(0), false, 'control: with no grace, one dip drops the player');
  assert.equal(pres(2500), true, 'with the grace, a dip is not a step out');
});

// F464 (Tony 2026-10-05, option 1): stray sightings of a phone OUTSIDE the circle used to add up to a capture, because hill
// progress never decayed and (at 1 s or slower) one advert kept a player in the circle for seconds. This is a SEED SWEEP, not
// three lucky seeds: 200 seeds of 120 s with the phone 5 dB outside (mean -80 against -75), two noise models (uniform +/-6 dB
// and Gaussian sigma 4), at the dense rate Android lowLatency would give (100 ms) and at 1.4, 1.8 and 2.5 s. Captures of 200:
//                          100 ms  1.4 s  1.8 s  2.5 s
//   main, uniform             0       2    170    152
//   main, Gaussian            7      45    193    185
//   decay + 0.5 s delay, unif 0       3     29     12
//   decay + 0.5 s delay, gauss 1     33    138    115
// (decay with no delay measured 0 / 3 / 26 / 12 and 1 / 31 / 138 / 110: the delay costs almost nothing here.) The bounds sit
// between the last rows and main, so this fails on main. The uniform 1.4 s and 100 ms rows are measurements, not regression checks: main
// is already at 2 and 0 there, so their bounds pass the old code too. The Gaussian 1.4 s bound (40) sits between the fix (33) and main (45). The 100 ms column is HYPOTHETICAL for iPhones and for Android until phones advertise lowLatency (held
// for a bench). The Gaussian 1.8 s and 2.5 s rows are still about 70% and 57%: a phone that sends one advert per 1.8 s or
// slower stays in the circle for the 4 s sighting (F452(a), kept by Tony 2026-10-02) and presence exit is main's behaviour
// (any reading inside the 3 dB band resets the grace), so noise peaks keep it counted. That residual is not closed.
function strayCaptures({ gap, model, n = 200, untilMs = 120000 }) {
  let captures = 0;
  for (let seed = 1; seed <= n; seed++) {
    const r = rng(seed);
    const gauss = () => { let u = 0; while (!u) u = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * r()); };
    const pres = new Presence({ defaultThreshold: -75, dwellMs: 800, alpha: 0.35, game: 7 });
    const cp = new ControlPoint();
    const adv = encodeUuid({ role: 'player', id: 4, team: 0, state: PLAYER_STATE.alive, game: 7 });
    let next = 0;
    for (let t = 0; t <= untilMs; t += 250) {
      if (t >= next) { pres.observe([adv], model === 'uniform' ? -80 + (r() * 2 - 1) * 6 : -80 + 4 * gauss(), t); next = t + gap; }
      pres.tick(t); cp.update(pres.players(), t);
      if (cp.owner === 0) { captures++; break; }
    }
  }
  return captures;
}
test('F464 (review round 2 High, now a seed sweep): a phone 5 dB outside the circle almost never captures, at any advert rate', () => {
  const bound = { uniform: { 100: 4, 1400: 10, 1800: 50, 2500: 30 }, gauss: { 100: 5, 1400: 40, 1800: 160, 2500: 140 } };   // of 200
  for (const model of ['uniform', 'gauss']) {
    for (const gap of [100, 1400, 1800, 2500]) {
      const c = strayCaptures({ gap, model });
      assert.ok(c <= bound[model][gap], `${model} noise, an advert every ${gap} ms: ${c} of 200 seeds captured from 5 dB outside (want <= ${bound[model][gap]}; main: see the table above)`);
    }
  }
});

test('F464: capture progress DECAYS (after a 0.5 s delay) while nobody is counted on the point, and a contested point does not decay', () => {
  const red = [{ id: 1, team: 0, state: PLAYER_STATE.alive, present: true }];
  const blue = [{ id: 2, team: 1, state: PLAYER_STATE.alive, present: true }];
  const pt = new ControlPoint({ captureS: 10 });
  pt.update(red, 0);
  for (let t = 250; t <= 5000; t += 250) pt.update(red, t);
  assert.equal(Math.round(pt.progress), 50, 'half built');
  for (let t = 5250; t <= 7000; t += 250) pt.update([], t);              // red leaves: nothing for 0.5 s, then 10 points a second
  assert.equal(Math.round(pt.progress), 35, 'decays at the build rate once past the 0.5 s delay');   // 1750 ms out, 1250 ms drained
  for (let t = 7250; t <= 12000; t += 250) pt.update([], t);
  assert.equal(pt.progress, 0); assert.equal(pt.capturing, null, 'fully neutral again');
  // contest freezes it: red builds, then red and blue stand together
  const pc = new ControlPoint({ captureS: 10 });
  pc.update(red, 0); for (let t = 250; t <= 5000; t += 250) pc.update(red, t);
  const both = [...red, ...blue];
  for (let t = 5250; t <= 9000; t += 250) pc.update(both, t);
  assert.equal(Math.round(pc.progress), 50, 'a contested point neither builds nor decays');
  // an OWNED point is never decayed
  const po = new ControlPoint({ captureS: 10 });
  po.update(red, 0); for (let t = 250; t <= 11000; t += 250) po.update(red, t);
  assert.equal(po.owner, 0);
  for (let t = 11250; t <= 20000; t += 250) po.update([], t);
  assert.equal(po.progress, 100); assert.equal(po.owner, 0);
});

test('F464 option 1: the decay starts only after 500 ms with nobody counted', () => {
  const red = [{ id: 1, team: 0, state: PLAYER_STATE.alive, present: true }];
  const build = () => { const p = new ControlPoint({ captureS: 10 }); p.update(red, 0); for (let t = 250; t <= 5000; t += 250) p.update(red, t); return p; };
  // a step off for 400 ms and back keeps the bar exactly
  const a = build();
  a.update([], 5250); a.update([], 5400);                       // 400 ms with nobody counted
  assert.equal(a.progress, 50, 'nothing drained inside the delay');
  a.update(red, 5650);                                           // back: builds again from 50 (the step is 250 ms of work)
  assert.equal(a.progress, 52.5, 'back inside, the bar carries on from where it stood');
  // a long absence: the delay counts from the first empty tick, the drain covers only the time past it
  const b = build();
  b.update([], 5250); b.update([], 5500); assert.equal(b.progress, 50, 'exactly at the delay: still nothing');
  b.update([], 5750); assert.equal(b.progress, 47.5, '250 ms past the delay');
  // a lone stray sighting under the delay (one empty tick between two counted ones) does not drain at all
  const c = build();
  c.update([], 5100); c.update(red, 5200);
  assert.equal(c.progress > 50, true, 'a 100 ms blip builds on, never drains');
  // the delay restarts after a counted tick: two 300 ms absences with red in between never drain
  const d = build();
  d.update([], 5300); d.update(red, 5350); d.update([], 5650); d.update(red, 5700);
  assert.ok(d.progress >= 50, 'absences under the delay do not add up');
  // a restored point restarts the delay (absentMs is not in the snapshot)
  const e = build(); e.update([], 5250); e.update([], 5900);
  const snap = e.snapshot();
  const r = new ControlPoint({ captureS: 10 }).restore(snap);
  assert.equal(r.absentMs, 0);
  r.update([], 6000); r.update([], 6400);
  assert.equal(r.progress, snap.progress, 'the restored point waits out the delay again');
  r.update([], 6650);
  assert.ok(r.progress < snap.progress, 'and then drains');
});

test('F456: a capture that lands within the capture tolerance of 100 is held and STILL, not rising', () => {
  // capture fires at progress >= 100 - 1e-9, but `dir` read `progress < 100`: a step that lands just under 100 (any
  // tick length a loaded station happens to take) captured the point AND marked it rising for one tick. The screen
  // then read held + "rising" (tools/screens.mjs #52 flaked on exactly that), and the advert carried the rising bit.
  const pt = new ControlPoint({ captureS: 10 });              // 10 %/s at net 1
  const blue = [{ id: 7, team: 1, state: PLAYER_STATE.alive, present: true }];
  pt.update(blue, 0);                                         // first tick: the clock starts, nothing moves
  pt.capturing = 1; pt.progress = 100 - 0.01 - 5e-10;          // 1 ms of work short of a within-tolerance landing
  const { events } = pt.update(blue, 1);
  assert.ok(events.some(e => e.type === 'captured'), 'the step captures the point');
  assert.equal(pt.owner, 1);
  assert.equal(pt.progress, 100, 'a capture lands on 100 exactly');
  assert.equal(pt.dir, 0, 'a captured point at 100 is not rising');
  assert.equal(pt.advert().state & ADVERT_CONTROL_STATE.rising, 0, 'and the advert carries no rising bit');
});

// ---------- C.7 (bench 2026-10-16, F464): Tony: "to cap you have to be close, to contest you can be at edge" ----------
// A player in the exit grace (`fading`: present, but the exit level is below the band) still CONTESTS and stops the decay,
// but builds or drains nothing. Bench: a player walked away at 50% and the point still captured ~9 s later.

test('C.7: a lone player who fades at 50% stops building, and the point does not capture', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(BLUE)], 5000);
  assert.ok(Math.abs(pt.progress - 50) < 1, `setup: 50%, got ${pt.progress}`);
  run(pt, [{ ...P(BLUE), fading: true }], 4000);   // the 4 s exit grace
  assert.ok(Math.abs(pt.progress - 50) < 1, `no build while fading: ${pt.progress}`);
  assert.equal(pt.owner, STATION_TEAM_ANY, 'not captured');
  run(pt, [P(BLUE)], 1000);
  assert.ok(pt.progress > 55, 'CONTROL: back inside the band, it builds again');
});

test('C.7: a fading opponent still contests: it blocks a capturing team and gains nothing itself', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(BLUE, { id: 1 }), { ...P(RED, { id: 2 }), fading: true }], 3000);
  assert.equal(pt.progress, 0, 'BLUE 1 vs a fading RED 1: net 0, no build');
  const two = new ControlPoint({ captureS: 10 });   // Opus review: RED 2 (one fading) vs BLUE 1 is net 0, where it was net 1
  run(two, [P(RED, { id: 1 }), { ...P(RED, { id: 2 }), fading: true }, P(BLUE, { id: 3 })], 3000);
  assert.equal(two.progress, 0, 'a fading teammate adds nothing to the lead');
  assert.equal(pt.contested, true, 'the fading player still contests');
  run(pt, [P(BLUE, { id: 1 }), P(RED, { id: 2 })], 1000);
  assert.equal(pt.progress, 0, 'CONTROL: the same with RED inside the band');
});

test('C.7 end to end: a player who walks away at about 50% is fading for the exit grace, and the bar does not move meanwhile', () => {
  // The bench walk-away (F464 C.7) on the real Presence: -60 dBm, then -90 from 5 s (another room, weak adverts still heard).
  const tr = sim({ seed: 3, players: [{ id: 1, team: 1, mean: t => (t < 5000 ? -60 : -90), swing: 1, gapMin: 200, gapMax: 300 }], untilMs: 14000 });
  const fadingTicks = tr.filter(s => s.fading);
  assert.ok(fadingTicks.length >= 8, `the walk-away is FADING for the exit grace: ${fadingTicks.length} ticks`);
  const p0 = fadingTicks[0].progress, p1 = fadingTicks[fadingTicks.length - 1].progress;
  assert.ok(p0 > 20 && p0 < 90, `setup: part-built when it starts fading (${p0})`);
  assert.equal(p1, p0, 'no build while fading');
  assert.ok(tr.every(s => s.owner !== 1), 'and it never captures');
});

test('C.7 softer variant (Tony 2026-10-16): a dip below the band shorter than 1 s pauses nothing; a longer one pauses the build', () => {
  // A short dip (-90 for 0.8 s): the exit level falls below the band for under 1 s (it did read FADING before), so no pause.
  const dip = sim({ seed: 3, players: [{ id: 1, team: 1, mean: t => (t >= 3000 && t < 3800 ? -90 : -60), swing: 1, gapMin: 200, gapMax: 300 }], untilMs: 9000 });
  assert.equal(dip.filter(s => s.fading).length, 0, 'a dip under 1 s is never FADING');
  // CONTROL: the walk-away (a long drop) is still FADING once the drop has lasted 1 s.
  const away = sim({ seed: 3, players: [{ id: 1, team: 1, mean: t => (t < 5000 ? -60 : -90), swing: 1, gapMin: 200, gapMax: 300 }], untilMs: 14000 });
  assert.ok(away.filter(s => s.fading).length >= 8, 'a walk-away still fades');
});

test('C.7 (Opus review): a lone fading attacker on an OWNED point drains nothing', () => {
  const pt = new ControlPoint({ captureS: 10 });
  run(pt, [P(RED)], 10500);
  assert.equal(pt.owner, RED, 'setup: RED owns it');
  run(pt, [{ ...P(BLUE, { id: 2 }), fading: true }], 4000);
  assert.equal(pt.progress, 100, 'no drain from a fading attacker');
  assert.equal(pt.owner, RED);
  run(pt, [P(BLUE, { id: 2 })], 1000);
  assert.ok(pt.progress < 100, 'CONTROL: a close attacker drains it');
});

test('C.7 (reviews): FADING ends with the exit grace and on expiry', () => {
  const pres = new Presence({ defaultThreshold: -75, dwellMs: 800, alpha: 0.35, game: 7 });
  const id = [encodeUuid({ role: 'player', id: 1, team: 1, state: PLAYER_STATE.alive, game: 7 })];
  let t = 0;
  for (; t < 3000; t += 250) { pres.observe(id, -60, t); pres.tick(t); }
  assert.equal(pres.players()[0].present, true, 'setup: present');
  let faded = false;
  for (; t < 12000; t += 250) { pres.observe(id, -90, t); pres.tick(t); faded = faded || pres.players()[0].fading; }
  assert.ok(faded, 'it faded in the grace');
  assert.equal(pres.players()[0].present, false, 'the grace ended: out');
  assert.equal(pres.players()[0].fading, false, 'and no longer fading');
  const q = new Presence({ defaultThreshold: -75, dwellMs: 800, alpha: 0.35, game: 7 });
  for (t = 0; t < 3000; t += 250) { q.observe(id, -60, t); q.tick(t); }
  for (; t < 5000; t += 250) { q.observe(id, -90, t); q.tick(t); }
  assert.equal(q.players()[0].fading, true, 'setup: fading');
  q.tick(t + 5000);   // silence past expiryMs
  assert.equal(q.players()[0].fading, false, 'expiry clears FADING');
});

test('C.7 (Codex re-check): FADING starts exactly 1 s below the band, and a recovery resets the clock', () => {
  const pres = new Presence({ defaultThreshold: -75, dwellMs: 800, alpha: 0.35, game: 7, exitGraceMs: 4000, fadeAfterMs: 1000 });
  const id = [encodeUuid({ role: 'player', id: 1, team: 1, state: PLAYER_STATE.alive, game: 7 })];
  let t = 0;
  for (; t < 4000; t += 100) { pres.observe(id, -60, t); pres.tick(t); }
  const e = () => pres.players()[0];
  const below = () => { const at = t; for (; e().belowSince == null && t < at + 3000; t += 100) { pres.observe(id, -95, t); pres.tick(t); } return e().belowSince; };
  const b1 = below();
  assert.ok(b1 != null, 'setup: below the band');
  pres.observe(id, -95, b1 + 999); pres.tick(b1 + 999); assert.equal(e().fading, false, '999 ms below: not yet FADING');
  pres.observe(id, -95, b1 + 1000); pres.tick(b1 + 1000); assert.equal(e().fading, true, '1000 ms below: FADING');
  for (t = b1 + 1000; t < b1 + 3500; t += 100) { pres.observe(id, -60, t); pres.tick(t); }   // back on the point
  assert.equal(e().belowSince, null, 'the recovery resets the clock'); assert.equal(e().fading, false);
  const b2 = below();
  pres.observe(id, -95, b2 + 999); pres.tick(b2 + 999); assert.equal(e().fading, false, 'a second dip starts its own 1 s');
});

// ---- F658: the static hill's follower (the shared cases in presence-hill-cases.json hold the timing rules) ----
// A86: in scope of control station 1 (the control kind bit and id bit 1)
const IN1 = { scopeKinds: 1, scope: 1 << 1 };
const lp = (id, team, game, o = {}) => ({ id, team, game, state: PLAYER_STATE.alive | PLAYER_STATE.live, present: true, inCircle: true, ageMs: 0, ...IN1, ...o });

test('F658 follower: a snapshot restores the mode, the current game and every other game\'s tally', () => {
  const f = new HillFollower(), point = new ControlPoint();
  f.step(point, [lp(1, 0, 7)], 0, { expiryMs: 4000, stationId: 1 });
  for (let t = 0; t <= 10_000; t += 250) point.update([lp(1, 0, 7)], t);
  assert.equal(point.owner, 0, 'setup: red holds game 7');
  f.step(point, [lp(1, 0, 7, { state: PLAYER_STATE.alive })], 19_000, { expiryMs: 4000, stationId: 1 });   // game 7's whistle
  f.step(point, [lp(2, 1, 8)], 20_000, { expiryMs: 4000, stationId: 1 });   // game 7 has ended: the hill moves to 8
  assert.equal(f.current, 8);
  const back = new HillFollower().restore(JSON.parse(JSON.stringify(f.snapshot())));
  assert.equal(back.follows, true); assert.equal(back.current, 8);
  assert.equal(back.summary(point, 20_000)['7'].owner, 0, 'game 7 still held by red after a restart');
  assert.deepEqual(new HillFollower().restore({ follows: true, current: 300, games: [[999, {}]] }).snapshot(), { follows: false, current: null, games: [], ended: false, endAt: null, endExact: false, liveIds: [] }, 'junk is refused');
});

test('F658 follower: a restart keeps the current game\'s end, so the next game takes the hill at once (Codex review r2)', () => {
  const f = new HillFollower(), point = new ControlPoint();
  f.step(point, [lp(1, 0, 7)], 0, { expiryMs: 4000, stationId: 1 });
  f.step(point, [lp(1, 0, 7, { state: PLAYER_STATE.alive })], 1000, { expiryMs: 4000, stationId: 1 });   // game 7's whistle
  const back = new HillFollower().restore(JSON.parse(JSON.stringify(f.snapshot())));
  assert.equal(back.ended, true, 'the end survives the restart');
  back.step(point, [lp(2, 1, 8)], 2000, { expiryMs: 4000, stationId: 1 });
  assert.equal(back.current, 8, 'game 8 takes the hill at once');
  const live = new HillFollower();
  live.step(point, [lp(1, 0, 7)], 0, { expiryMs: 4000, stationId: 1 });
  const again = new HillFollower().restore(JSON.parse(JSON.stringify(live.snapshot())));
  again.step(point, [lp(1, 0, 7, { state: PLAYER_STATE.alive }), lp(2, 1, 8)], 1000, { expiryMs: 4000, stationId: 1 });
  assert.equal(again.current, 8, 'a player heard live before the restart still ends the game with its whistle');
});

test('F658 follower: a full ring never evicts the game it follows', () => {
  const f = new HillFollower({ size: 2 }), point = new ControlPoint();
  f.step(point, [lp(1, 0, 1)], 0, { expiryMs: 4000, stationId: 1 });
  // games 2 and 3 go live together while game 1 (current, heard longest ago) is still in the ring: game 2 is evicted, not
  // game 1, and the hill moves to game 3 without tripping over the game it just evicted
  f.step(point, [lp(1, 0, 1, { state: PLAYER_STATE.alive })], 500, { expiryMs: 4000, stationId: 1 });   // game 1's whistle
  f.step(point, [lp(2, 0, 2), lp(3, 0, 3)], 1000, { expiryMs: 4000, stationId: 1 });
  assert.deepEqual([...f.games.keys()].sort(), [1, 3]);
  assert.equal(f.current, 3);
});

test('F658 follower: counts() is MC\'s game before follow mode and the live bit of the current game after it', () => {
  const f = new HillFollower();
  assert.equal(f.counts({ state: 1, game: 7, ...IN1 }, 7, 1), true);
  assert.equal(f.counts({ state: 1, game: 9, ...IN1 }, 7, 1), false, 'another match');
  assert.equal(f.counts({ state: 1, game: 0, ...IN1 }, 7, 1), true, 'game 0 is any game');
  f.step(new ControlPoint(), [lp(1, 0, 9)], 0, { expiryMs: 4000, stationId: 1 });
  assert.equal(f.counts({ state: 1, game: 9, ...IN1 }, 7, 1), false, 'following: no live bit, no count');
  assert.equal(f.counts({ state: 129, game: 9, ...IN1 }, 7, 1), true);
  assert.equal(f.counts({ state: 129, game: 7, ...IN1 }, 7, 1), false, 'following: MC\'s byte no longer decides');
  assert.equal(f.counts({ state: 129, game: 9 }, 7, 1), false, 'A86: a zero scope never counts');
  assert.equal(f.counts({ state: 129, game: 9, ...IN1 }, 7, 2), false, 'A86: another station\'s id bit');
  f.clear();
  assert.equal(f.follows, false, 'the operator reset leaves follow mode');
});

test('F658 review: a neutral point restored from its snapshot has nobody capturing (+null is 0, red)', () => {
  const p = new ControlPoint().restore(new ControlPoint().snapshot());
  assert.equal(p.capturing, null); assert.equal(p.lastOwner, null);
});

test('own_ms: the owned clock clamps a gap whose start did not see the owner, and survives a snapshot', () => {
  const p = new ControlPoint();
  p.update([], 0);
  p.owner = 0; p.progress = 100;                 // the owner changed outside update() (no tick saw it)
  p.update([], 60_000);
  assert.equal(p.ownMs[0], HILL_MAX_STEP_MS, 'a gap whose start did not see red banks one step, not the stall');
  p.update([], 120_000);
  assert.equal(p.ownMs[0], HILL_MAX_STEP_MS + 60_000, 'owned at both ends: the whole gap banks, nobody on the point');
  assert.deepEqual(p.holdMs, {}, 'hold_ms needs a body on the point');
  const back = new ControlPoint().restore(JSON.parse(JSON.stringify(p.snapshot())));
  assert.deepEqual(back.ownMs, p.ownMs);
  back.update([], 200_000); back.update([], 200_250);
  assert.equal(back.ownMs[0], p.ownMs[0] + 250, 'a restored point restarts its clock: only the tick after it banks');
});
