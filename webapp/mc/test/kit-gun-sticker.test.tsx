// F700 (field 2026-12-06): guns rotated between players, and the KIT roster did not say which gun a player held, so the
// host could not find a gun to rename its player. Each row names its gun by sticker id, beside the callsign.
import { act } from 'react';
import { describe, expect, it } from 'vitest';
import type { State } from '../src/api/types';
import { Kit } from '../src/screens/Kit';
import { demo, fixtureApi, mountScreen } from './harness';

async function rows(armory: { gun_id: string; sticker: string; ble: { tail?: string } }[], patch: (s: State) => State = s => s) {
  const d = await demo();
  const state = patch(structuredClone(d.state));
  const api = fixtureApi({ armory: async () => armory }, d.api);
  const m = await mountScreen(<Kit />, { ...d, state, api, view: 'kit' });
  await act(async () => { await new Promise(r => setTimeout(r, 0)); });
  const out = Object.fromEntries([...m.find('[data-kit-name]')].map(e => {
    const pid = e.getAttribute('data-kit-name')!;
    return [pid, m.find(`[data-kit-gun="${pid}"]`)[0]?.textContent ?? null];
  }));
  m.unmount();
  return { out, state };
}

describe('F700 KIT rows name the gun', () => {
  it('the armory sticker, matched by gun id or BLE tail, sits beside the callsign', async () => {
    const d = await demo();
    const [a, b] = d.state.players.filter(p => p.gun_id);
    const { out } = await rows([{ gun_id: a.gun_id!, sticker: 'STK-ONE', ble: {} }, { gun_id: 'X', sticker: 'STK-TWO', ble: { tail: b.gun_id! } }]);
    expect(out[a.player_id]).toBe('STK-ONE');
    expect(out[b.player_id]).toBe('STK-TWO');
  });

  it('with no armory row, the live phone\'s gun name; with neither, no tag', async () => {
    const d = await demo();
    const [a, b] = d.state.players.filter(p => p.gun_id);
    // a field gun: `$NAME` is its sticker id, and the claim stored that name as the player's gun id
    const { out } = await rows([], s => ({ ...s,
      players: s.players.map(p => p.player_id === a.player_id ? { ...p, gun_id: 'STK-NINE' } : p),
      nodes: s.nodes.map(n => n.player_id === a.player_id ? { ...n, gun_name: 'STK-NINE', gun_tail: 'AB12' }
        : n.player_id === b.player_id ? { ...n, gun_name: undefined } : n) }));
    expect(out[a.player_id]).toBe('STK-NINE');
    expect(out[b.player_id]).toBeNull();
  });

  it('a player moved to another gun never shows the old gun\'s name from their phone', async () => {
    const d = await demo();
    const [a] = d.state.players.filter(p => p.gun_id);
    const { out } = await rows([], s => ({ ...s,
      players: s.players.map(p => p.player_id === a.player_id ? { ...p, gun_id: 'NEW-GUN-ID' } : p),
      nodes: s.nodes.map(n => n.player_id === a.player_id ? { ...n, gun_name: 'OLD-GUN', gun_tail: 'OLD-TAIL' } : n) }));
    expect(out[a.player_id]).toBeNull();
  });
});
