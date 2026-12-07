// CONNECT AND SYNC (Tony 2026-12-06, after the field game): one button on the post-game screen does every step a
// player did by hand that day. Back at Mission Control, Android had blocked the field Wi-Fi after weak-signal drops,
// the app found MC only after a restart, and the result sat unsent. The button rejoins the field Wi-Fi (a
// WifiNetworkSpecifier request, the Internet panel only as the fallback), finds and relinks MC (the F696 sweep), then
// waits until MC holds everything this phone owes it. It shows the step on itself, and on a failure the step that
// failed and what to do.
//
// No `document` or Capacitor here: app.js passes the pieces in, so a test drives every path.

/** How long each step waits before it fails. The Wi-Fi step includes Android's approval sheet or the panel. */
export const CS_WIFI_MS = 45_000;
export const CS_MC_MS = 25_000;
/** SYNCING fails when the count does not move for this long. */
export const CS_SYNC_STALL_MS = 30_000;
const POLL_MS = 500;
/** `a.b.c` of a dotted IPv4 address, else null. */
/** A dual-band router names its bands apart (`Field` and `Field-5G`): one network, as MC's `_ssid_base` (state.py). */
const ssidBase = s => s.trim().replace(/[ _-]?(5|2\.4|2)\s?G(HZ)?$/i, '').toLowerCase() || s.trim().toLowerCase();
const net24 = ip => (typeof ip === 'string' && /^\d{1,3}(\.\d{1,3}){3}$/.test(ip) ? ip.split('.').slice(0, 3).join('.') : null);

/** The button's one line for a step. `n` is the count left to send. */
export function csLabel(s) {
  if (!s) return 'CONNECT AND SYNC';
  switch (s.stage) {
    case 'wifi': return 'WI-FI…';
    case 'mc': return 'MISSION CONTROL…';
    case 'sync': return `SYNCING ${s.n || 0}`;
    case 'synced': return 'SYNCED';
    case 'failed': return s.msg;
    default: return 'CONNECT AND SYNC';
  }
}

const FAIL = {
  wifi: 'NO FIELD WI-FI · WALK CLOSER, TAP AGAIN',
  mc: 'NO MISSION CONTROL · TELL THE HOST',
  sync: 'SYNC STOPPED · STAY CLOSE, TAP AGAIN',
};

/**
 * Runs the steps once. `onStep` gets `{stage, n?}` for each step and `{stage: 'failed', step, msg}` or
 * `{stage: 'synced'}` at the end; the promise resolves with that last value.
 * @param {{
 *   android: boolean,
 *   fieldWifi: () => ({ssid: string, password: string}|null),
 *   wifiInfo: () => Promise<{wifi: boolean, ssid: string|null, ipv4?: string|null}|null>,
 *   mcHost?: () => string|null,
 *   joinWifi: (fw: {ssid: string, password: string}) => Promise<{ok: boolean, reason?: string}>,
 *   openPanel: () => Promise<boolean>,
 *   isBound: () => boolean,
 *   sweep: () => void,
 *   pending: () => number,
 *   synced: () => boolean,
 *   now: () => number,
 *   sleep: (ms: number) => Promise<void>,
 *   log?: (line: string) => void,
 * }} d
 * @param {(s: {stage: string, n?: number, step?: string, msg?: string}) => void} onStep
 */
export async function connectAndSync(d, onStep) {
  const log = d.log || (() => {});
  const fail = step => { const s = { stage: 'failed', step, msg: FAIL[step] }; log(`connect and sync: ${step} failed`); onStep(s); return s; };
  const waitFor = async (ok, ms) => { const end = d.now() + ms; while (!ok()) { if (d.now() >= end) return false; await d.sleep(POLL_MS); } return true; };

  if (!d.isBound()) {
    // WI-FI: Android only. A phone already on the field Wi-Fi goes straight to MC. Without a saved network or a name
    // (Android 12+ hides it from the app) the phone's /24 against MC's last address decides; with neither, any Wi-Fi counts.
    if (d.android) {
      onStep({ stage: 'wifi' });
      const fw = d.fieldWifi();
      const mcNet = net24((d.mcHost && d.mcHost()) || null);
      const sure = i => !!((fw && i.ssid) || (mcNet && net24(i.ipv4)));   // can this reading tell field from not?
      const onField = i => !!i && i.wifi && (fw && i.ssid ? ssidBase(i.ssid) === ssidBase(fw.ssid)
        : !sure(i) || net24(i.ipv4) === mcNet);
      let info = await d.wifiInfo();
      if (!onField(info)) {
        const r = fw ? await d.joinWifi(fw) : { ok: false, reason: 'no_saved_wifi' };
        log(`connect and sync: wifi join ${r.ok ? 'ok' : r.reason}`);
        if (!r.ok) await d.openPanel();   // the fallback: one tap on the field Wi-Fi in Android's own panel
        let seen = false;
        const end = d.now() + CS_WIFI_MS;
        while (d.now() < end) { info = await d.wifiInfo(); if (onField(info)) { seen = true; break; } await d.sleep(POLL_MS); }
        if (!seen) return fail('wifi');
      }
    }
    // MC: the F696 sweep finds it on this Wi-Fi; the transport relinks to what it finds.
    onStep({ stage: 'mc' });
    d.sweep();
    if (!await waitFor(d.isBound, CS_MC_MS)) return fail('mc');
  }
  // SYNCING N: the outbox drains on its own once linked; fail only when the count stops moving.
  let last = -1, movedAt = d.now();
  while (!d.synced()) {
    const n = d.pending();
    if (n !== last) { last = n; movedAt = d.now(); onStep({ stage: 'sync', n }); }
    if (d.now() - movedAt >= CS_SYNC_STALL_MS) return fail('sync');   // a drop shows here too: the count stops
    await d.sleep(POLL_MS);
  }
  const done = { stage: 'synced' };
  log('connect and sync: synced');
  onStep(done);
  return done;
}
