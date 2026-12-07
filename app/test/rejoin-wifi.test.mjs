// F699 (field 2026-12-06): back between matches, Android had blocked the field Wi-Fi, and only a tap on the network in
// Settings cleared it. The lobby and result screens offer REJOIN WI-FI (Android's Internet panel) while MC is not linked.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { loadStates, renderHtml } from './hud-html-harness.mjs';

// the templates schedule a focus read on `document` (as hud-html.test.mjs stubs it)
globalThis.document = globalThis.document || { activeElement: null, querySelector: () => null };
const states = loadStates(fileURLToPath(new URL('./fixtures/hud-html-states.json', import.meta.url)));
const lobbies = Object.entries(states).filter(([, f]) => /class="lobby( result rv)?"/.test(renderHtml(f).screen));   // the result screen too
const BTN = 'data-act="onRejoinWifi"';
const render = (f, platform, wsState) => renderHtml({ ...f, state: { ...f.state, wsState }, hud: { ...(f.hud || {}), platform } }).screen;

test('F699: an Android phone with no MC link gets REJOIN WI-FI on every lobby-family screen', () => {
  assert.ok(lobbies.length >= 3, `control: the fixtures hold lobby screens (${lobbies.length})`);
  assert.ok(lobbies.some(([, f]) => renderHtml(f).screen.includes('class="lobby result')), 'control: and a result screen');
  for (const [name, f] of lobbies) {
    for (const ws of ['closed', 'connecting', 'open']) assert.ok(render(f, 'android', ws).includes(BTN), `${name} ${ws}`);
  }
});

test('F699: no button with the MC link up, after a refusal, or off Android (no panel to open)', () => {
  for (const [name, f] of lobbies) {
    assert.ok(!render(f, 'android', 'bound').includes(BTN), `${name} bound`);
    assert.ok(!render(f, 'android', 'rejected').includes(BTN), `${name} rejected`);
    assert.ok(!render(f, 'web', 'closed').includes(BTN), `${name} web`);
  }
});
