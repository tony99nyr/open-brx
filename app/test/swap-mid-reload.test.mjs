// Bench 2026-11-29, step 25 (3 of 3, Energy Rifle and Assault Rifle on 0.4.47): the player fired slot 0, pulled the lever,
// and pressed ALT while the gun's own reload ran. The phone bound the trigger to slot 1 (`$BMAP,0,1`), the player pulled
// before the gun's refill, and from then on the gun fired slot 0 on every pull while bound to slot 1. The frozen firmware
// emulator reproduced it from the same frames (2026-11-29): the pull the reload refuses takes the bind, the refill lands on
// slot 1, slot 0's reload is lost, and the selection stays on slot 0. src/gunmodel.js encodes that rule.
//
// The phone's rule (ammo.js `noteGunLever`, its wait half): while the gun's own reload of a slot may run, a bind to another slot waits,
// with the trigger held, for the refill. These tests drive the REAL engine against the gun model; each breaks when the
// rule is reverted (the model then logs `gun fired slot 0, bound 1`).
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import { GunModel } from '../src/gunmodel.js';
import { runPhone } from './bench-gun-drive.mjs';

// the arming rows of the emulator fixture (captured AR and USP-S), and the Energy Rifle as compile.py writes it
const AR = '$WEAP,0,,70,0,0,9,0,,,,,,,,100,850,32,384,1400,0,0,100,100,,0,,,R01,,,,D04,D03,D02,D18,,,,,32,192,75,*';
const USP = '$WEAP,1,,100,0,3,10,0,,,,,,,,190,500,12,240,2200,0,7,100,100,,0,2,50,Q04,,,,D08,D07,D06,D18,,,,,12,120,75,*';
const ER = '$WEAP,0,,100,0,0,9,0,,,,,,,,150,850,300,600,2400,0,0,100,100,,6,,,E12,,,,D17,D16,D15,A73,D11,,,150,300,300,75,*';

/** A synthetic fixture: the `$WEAP` seed and one press (90 ms) per [button, at] pair. */
function fixture(seed, presses) {
  const frames = [];
  for (const [b, at, ms = 90] of presses) frames.push([at, 'rx', `$BUT,${b},1,*`], [at + ms, 'rx', `$BUT,${b},0,*`]);
  frames.sort((a, b) => a[0] - b[0]);
  return { seed, frames, marks: {} };
}
/** An `$ALCD` as `slot S: M` (the slot it names, its magazine). */
const slotMag = f => { const k = f.split(','); return `slot ${k[3]}: ${k[1]}`; };
const pulls = (from, every, n) => Array.from({ length: n }, (_, i) => [0, from + i * every]);
/** MC's catalogue rows for the loadout (mcp/brx_mcp/mc/weapons.json), so the phone times reloads as on a real match. */
const CATALOG = { perks: [], weapons: JSON.parse(readFileSync(fileURLToPath(new URL('../../mcp/brx_mcp/mc/weapons.json', import.meta.url)))).weapons
  .filter(w => ['assault_rifle', 'usp', 'energy_rifle'].includes(w.weapon_id))
  .map(w => ({ weapon_id: w.weapon_id, name: w.name, weapon_class: w.weapon_class, reload_s: w.reload_ms / 1000, reload_type: w.reload_type })) };
const run = async (fx, weapons, onEdge = null) => runPhone(fx, { from: -1, to: Math.max(...fx.frames.map(f => f[0])), weapons, onEdge, catalog: CATALOG });

test('gun model: a pull during the reload takes a pending bind, and the gun then fires the reloading slot (emulator 2026-11-29)', () => {
  const play = (bindAt, pullsAt) => {
    const m = new GunModel();
    for (const f of [AR, USP, '$BMAP,0,0,,,,,*', '$BMAP,1,98,,,,,*']) m.write(f, 0);
    for (const t of [100, 300, 500]) { m.button(0, 1, t); m.button(0, 0, t + 60); }   // three rounds on slot 0
    m.button(2, 1, 1000); m.button(2, 0, 1200);                                       // the lever: slot 0 reloads
    m.write('$BMAP,0,98,,,,,*', bindAt - 500); m.write('$BMAP,0,1,,,,,*', bindAt);
    for (const t of pullsAt) { m.button(0, 1, t); m.button(0, 0, t + 90); }
    m.advance(5000); m.take();
    m.button(0, 1, 5000); m.button(0, 0, 5090);
    return { fired: m.take().map(o => slotMag(o.f)), m };
  };
  const bad = play(1900, [2000, 2200]);   // the step 25 shape: bound to slot 1, pulls before the refill
  assert.deepEqual(bad.fired, ['slot 0: 28'], 'the pull fires slot 0, bound to slot 1');
  assert.equal(bad.m.mag[0], 28, "slot 0's reload is lost (29 before that pull)");
  const ok = play(1900, []);              // the same bind with no pull before the refill (emulator `no_pulls`)
  assert.deepEqual(ok.fired, ['slot 1: 11']);
  assert.equal(ok.m.mag[0], 32);
  const cure = bad.m;                     // emulator `weap1_ammo1`: the bound slot's own `$WEAP` puts the trigger back
  cure.write(USP, 6000); cure.write('$AMMO,1,12,240,1,*', 6000); cure.take();
  cure.button(0, 1, 7000); cure.button(0, 0, 7090);
  assert.deepEqual(cure.take().map(o => slotMag(o.f)), ['slot 1: 11']);
});

test('step 25, Assault Rifle: ALT during the gun\'s reload, then pulls before the refill: no desync, the swap binds after the refill', async () => {
  // three rounds, the lever at 1500 (refill at 1500 + 1.25 x 1400 = 3250), ALT 900 ms later (bench: 930), and nine pulls
  // 180 ms apart from 3050 (bench: 9 pulls inside the reload), then four more
  const fx = fixture([AR, USP], [[0, 0], [0, 200], [0, 400], [2, 1500, 200], [1, 2400, 200], ...pulls(3050, 180, 9), ...pulls(5500, 250, 4)]);
  const r = await run(fx, ['assault_rifle', 'usp']);
  assert.deepEqual(r.desyncs, [], 'the gun fired the slot the phone bound');
  assert.ok(r.logs.some(([, l]) => /the bind of slot 1 waits for the gun's own reload of slot 0/.test(l)), 'the bind waited');
  assert.equal(r.model.mag[0], 32, "slot 0's reload landed on slot 0");
  assert.ok(r.model.mag[1] < 12, 'the pulls after the refill fired slot 1');
  assert.equal(r.state.activeSlot, 1);
  assert.equal(r.model.bound, 1);
});

test('step 25, Energy Rifle: a phone reload of the weapon in hand binds only after the gun\'s own longer reload (F650 path)', async () => {
  // USP-S rounds, ALT to the Energy Rifle, its rounds, ALT back to the USP-S (not fired since), then the lever: the gun
  // reloads the Energy Rifle (fired last; refill 3000 ms later) and the phone reloads the USP-S (2200 ms), so the phone's
  // bind at its reload's end would land inside the gun's reload. Pulls from 2300 to 2900 ms after the lever.
  const lever = 5000;
  const fx = fixture([ER, USP], [[1, 0, 200], [0, 800], [0, 1100], [0, 1400], [1, 2200, 200], [0, 3200], [0, 3500], [1, 4200, 200],
    [2, lever, 200], ...pulls(lever + 2300, 150, 5), ...pulls(lever + 4500, 250, 4)]);
  const r = await run(fx, ['energy_rifle', 'usp']);
  assert.ok(r.logs.some(([, l]) => /the phone reload ended/.test(l)), 'setup: the phone reloaded the USP-S');
  assert.deepEqual(r.desyncs, [], 'the gun fired the slot the phone bound');
  assert.ok(r.logs.some(([, l]) => /the bind of slot 1 waits for the gun's own reload of slot 0/.test(l)), 'the bind waited');
  assert.ok(r.model.mag[1] < 12, 'the pulls after the refill fired slot 1');
  assert.equal(r.model.bound, 1);
});

test('a bind to the slot the gun reloads waits too, and the gun stays right (emulator `target_is_G`)', async () => {
  // swap to the USP-S, no round from it, the lever (the gun reloads the AR, fired last), ALT back to the AR at once
  const fx = fixture([AR, USP], [[0, 0], [0, 200], [1, 1000, 200], [2, 1800, 200], [1, 2300, 200], ...pulls(4600, 250, 3)]);
  const r = await run(fx, ['assault_rifle', 'usp']);
  assert.deepEqual(r.desyncs, []);
  assert.ok(r.logs.some(([, l]) => /the bind of slot 0 waits for the gun's own reload of slot 0/.test(l)));
  assert.equal(r.model.bound, 0);
  assert.equal(r.model.mag[0], 30 - 3, 'the three pulls fired the AR (its refill is put back: the lever was on slot 1, SR19)');
});

test('a dry pull moves the slot the gun reloads: the bind waits for that reload (review: Codex and Opus)', async () => {
  // empty the USP-S, ALT to the AR, fire 2 and refill it (full, fired last), ALT to the empty USP-S, one dry pull, the lever:
  // the gun reloads the USP-S (the slot pulled dry), not the full AR. ALT back to the AR at once, then pulls.
  const fx = fixture([AR, USP], [[1, 0, 200], ...pulls(800, 250, 12), [1, 4000, 200], [0, 5200], [0, 5450], [2, 6000, 200],
    [1, 8500, 200], [0, 9300], [2, 9800, 200], [1, 10000, 200], ...pulls(11000, 200, 8), ...pulls(13000, 300, 4)]);
  const r = await run(fx, ['assault_rifle', 'usp']);
  assert.equal(r.model.mag[1], 12, 'setup: the gun refilled the USP-S');
  assert.deepEqual(r.desyncs, [], 'the gun fired the slot the phone bound');
  assert.equal(r.model.mag[0], 32 - 4, 'the four pulls after the refill fired the AR');
});

test('a gun already in the state: a plain re-bind fails, the next re-bind re-equips the slot in hand, and it fires (emulator `cure_at_once`)', async () => {
  // AR rounds, ALT to the USP-S and two of its rounds, then the gun is put in the step 25 state (selection on slot 0, the
  // bind to slot 1 taken): the next pull fires the AR. The plain re-bind does not cure it, so after the second AR round the
  // phone holds the trigger and writes the USP-S `$WEAP`, `$AMMO` and `$BMAP,0,1`; every later pull fires the USP-S.
  let put = false, usp = null;
  const fx = fixture([AR, USP], [[0, 0], [0, 200], [1, 1000, 200], [0, 2000], [0, 2400], ...pulls(3000, 600, 6)]);
  const r = await run(fx, ['assault_rifle', 'usp'], (t, m) => { if (t >= 3000 && !put) { put = true; usp = m.mag[1]; m.sel = 0; m._rebound(); } });
  assert.ok(put && r.model.bound === 1, 'the model fires slot 1 at the end');
  const alarms = r.logs.filter(([, l]) => /^gun fired slot 0, bound 1$/.test(l));
  assert.equal(alarms.length, 2, `two rounds from slot 0, then the cure: ${r.desyncs.map(d => d[1]).join(' | ')}`);
  assert.ok(r.writes.some(f => f.startsWith('$WEAP,1,')), 'the cure re-equips slot 1');
  assert.equal(r.model.mag[0], 32 - 2 - 2, 'slot 0 fired only the two rounds');
  assert.equal(r.model.mag[1], usp - 4, 'the four pulls after the cure fired slot 1');
});
