import { act } from 'react';
import { describe, expect, it } from 'vitest';
import { CommandBar } from '../src/frame/CommandBar';
import { StoreCtx } from '../src/store';
import { demo, fixtureApi, makeStore, mount } from './harness';

async function open(overrides: Record<string, unknown> = {}) {
  const d = await demo();
  const api = fixtureApi({
    getFieldWifi: async () => ({ ssid: 'FieldNet', set: true, open: false }),
    putFieldWifi: async (ssid: string) => ({ ssid, set: true, open: false }),
    clearFieldWifi: async () => ({ ssid: null, set: false, open: false }),
    ...overrides,
  });
  const store = makeStore(d, { api });
  const m = await mount(<StoreCtx.Provider value={store}><CommandBar /></StoreCtx.Provider>);
  await m.click('☰');
  await m.click('Field Wi-Fi');
  return m;
}

describe('Field Wi-Fi panel', () => {
  it('loads the saved name without receiving or displaying a password', async () => {
    const m = await open();
    const p = m.find('[data-testid="field-wifi-panel"]')[0];
    expect((p.querySelector('[aria-label="Wi-Fi name"]') as HTMLInputElement).value).toBe('FieldNet');
    expect((p.querySelector('[aria-label="Wi-Fi password"]') as HTMLInputElement).type).toBe('password');
    expect(p.textContent).toContain('PASSWORD SET');
    m.unmount();
  });

  it('saves, clears the input and never renders the saved password as text', async () => {
    let submitted = '';
    const m = await open({ putFieldWifi: async (ssid: string, password: string) => {
      submitted = password; return { ssid, set: true, open: false };
    }});
    const p = m.find('[data-testid="field-wifi-panel"]')[0];
    const input = p.querySelector('[aria-label="Wi-Fi password"]') as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      setter.call(input, 'secret123');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await m.click('SAVE');
    expect(submitted).toBe('secret123');
    expect(input.value).toBe('');
    expect(p.textContent).not.toContain('secret123');
    await m.click('CLEAR');
    expect(p.textContent).toContain('NOT SET');
    m.unmount();
  });

  it('a blank password keeps the saved one instead of saving an open network', async () => {
    const calls: Array<string | undefined> = [];
    const m = await open({ putFieldWifi: async (ssid: string, password?: string) => {
      calls.push(password); return { ssid, set: true, open: false };
    }});
    const p = m.find('[data-testid="field-wifi-panel"]')[0];
    expect((p.querySelector('[aria-label="Wi-Fi password"]') as HTMLInputElement).placeholder).toContain('keep');
    await m.click('SAVE');
    expect(calls).toEqual([undefined]);
    m.unmount();
  });

  it('shows the server validation message', async () => {
    const m = await open({ putFieldWifi: async () => { throw new Error('Wi-Fi password must be 8 to 63 printable ASCII characters'); } });
    await m.click('SAVE');
    expect(m.find('[role="alert"]').some(x => x.textContent?.includes('8 to 63'))).toBe(true);
    m.unmount();
  });
});
