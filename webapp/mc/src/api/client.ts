import type { Api, FeedEntry, FieldWifiStatus, GameConfig, OperatorActionResult, Player, ReportResult, State } from './types';
import { MC_OLDER, MC_RESTART_CMD, alertWords, operatorTokenLine, tokenRefusedLine } from '../alerts';

/** A missing route can occur while Vite serves this console against a separate, older MC. */
const olderServer = (): string => `${alertWords(MC_OLDER.what, MC_OLDER.act)} (${MC_RESTART_CMD})`;

// ---- operator token (server requires it on mutating /api/* and on /ui-ws; OP2: sent on GETs too, for the PINs) ----
const TOK_KEY = 'brx_mc_tok';
/** F586: told when a `#tok=` link replaces the stored token, so the store redials at once and clears the refused line. */
const pickListeners = new Set<(tok: string) => void>();
export const onTokenPicked = (cb: (tok: string) => void) => { pickListeners.add(cb); return () => { pickListeners.delete(cb); }; };
function pickupHashToken(previousHash = '') {
  try {
    const m = /(?:^#|[#&])tok=([^&]+)/.exec(location.hash);
    if (m) {
      localStorage.setItem(TOK_KEY, decodeURIComponent(m[1]));
      pickListeners.forEach(cb => cb(decodeURIComponent(m[1])));
      // Strip ONLY the token, keeping any other hash: the hash also carries the current view now, and
      // wiping it wholesale sent every refresh back to the phase screen.
      // A bare `#tok=` link pasted into an OPEN tab (F540 review) keeps the view that tab was on.
      const strip = (h: string) => h.replace(/(?:^#|&)tok=[^&]*/, '').replace(/^[#&]+/, '');
      const rest = strip(location.hash) || strip(previousHash);
      history.replaceState(null, '', location.pathname + location.search + (rest ? '#' + rest : ''));
    }
  } catch { /* no storage / no history: ignore */ }
}
pickupHashToken();
// F540 review: the cure the refusal names is "open the #tok= link"; pasted into an OPEN tab it changes only the hash.
try {
  window.addEventListener('hashchange', e => {
    let old = '';
    try { old = new URL(e.oldURL).hash; } catch { /* no old URL: no view to keep */ }
    pickupHashToken(old);
  });
} catch { /* no window: ignore */ }
export const getToken = (): string => { try { return localStorage.getItem(TOK_KEY) ?? ''; } catch { return ''; } };
export const setToken = (tok: string) => { try { localStorage.setItem(TOK_KEY, tok.trim()); } catch { /* ignore */ } };

/** Listeners told when the server answers 401 (operator token missing/wrong). */
const authListeners = new Set<(required: boolean) => void>();
export const onAuthRequired = (cb: (required: boolean) => void) => { authListeners.add(cb); return () => { authListeners.delete(cb); }; };
const notifyAuth = (required: boolean) => authListeners.forEach(cb => cb(required));

// Block 9 (2026-09-24): a tab left open across an MC restart holds the OLD token, and 'TOKEN REQUIRED' read as
// nothing Tony had done wrong. Say what happened and the cure.
// F221 round 2: this used to retype OPERATOR_TOKEN in a second, mixed-case wording. `operatorTokenLine()`
// is the one fact, one sentence; the header's own NEUTRAL token control already shows it (CommandBar
// skips the RED error toast for this message, see `frame-error-toast`'s render site).
// F540: a refused WRITE says so in red with the cure (`tokenRefusedLine`); the neutral prompt was hidden behind the pill.
export class AuthError extends Error { constructor(write = false) { super(write ? tokenRefusedLine() : operatorTokenLine()); } }

/** O15: a stalled MC (a blocking scan, a hung executor) must not leave a control busy for ever. */
export const REQUEST_TIMEOUT_MS = 15000;
/** Slow routes get a budget from the server's real worst case (mcp/brx_mcp/mc), not the 15 s default.
 *  SCAN: the BLE scan holds the request for `duration_s` (1-30), then `armory.scan` takes the inventory
 *  file lock twice (`correlate`, `load_inventory`) and `state.scan` once more (`armory.list`), each with up
 *  to a 10 s lock wait: duration + 3 x 10 s, plus 5 s of slack. */
export const scanTimeoutMs = (duration_s: number) => duration_s * 1000 + 3 * 10000 + 5000;
/** REPORT: `POST /api/report` reads a copy of the session database, scrubs it and zips it in a worker thread
 *  (routes/reports.py `report_build`, report.py `build_report`). The server sets no bound and the zip may pass 25 MB, so
 *  allow two minutes: a stalled MC still ends, a slow big session does not. */
export const REPORT_TIMEOUT_MS = 120000;

async function j<T>(path: string, init?: RequestInit, timeoutMs = REQUEST_TIMEOUT_MS): Promise<T> {
  const method = (init?.method ?? 'GET').toUpperCase();
  const headers: Record<string, string> = { 'content-type': 'application/json' };
  { const t = getToken(); if (t) headers.authorization = `Bearer ${t}`; }   // OP2: GETs too -- MC answers an open GET without headset PINs unless it carries the token
  let r: Response;
  try {
    r = await fetch(path, { ...init, signal: AbortSignal.timeout(timeoutMs), headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) } });
  } catch (e) {
    if ((e as Error)?.name === 'TimeoutError') throw new Error(`MC DID NOT ANSWER IN ${Math.round(timeoutMs / 1000)} S: CHECK MC IS RUNNING, THEN TRY AGAIN`);
    throw e;
  }
  // A write refused while the tab HOLDS a token is MC refusing that token; with none, it is still the neutral prompt.
  if (r.status === 401) { notifyAuth(true); throw new AuthError(method !== 'GET' && !!getToken()); }
  if (!r.ok) {
    let msg = r.statusText || `HTTP ${r.status}`, body: unknown;
    // Review MEDIUM (brx1, 222b1a81): a 400 refusal can carry `{errors: [...]}` with no singular
    // `error` at all (PUT /api/pieces/:id's own shape, mirrored in mock/backend.ts) -- that used to fall
    // through to `msg`'s own default (`r.statusText`, "Bad Request"), losing the server's own words.
    try {
      body = await r.json();
      const b = body as { error?: string; errors?: string[] };
      msg = b.error ?? (b.errors?.length ? b.errors.join(' · ') : msg);
    } catch { /* not JSON: the status line is all there is */ }
    const err = new Error(msg) as Error & { status?: number; body?: unknown };
    err.status = r.status;   // callers can tell a 404 (route missing) from a 400
    err.body = body;         // A27: the 409 from POST /api/phase carries `not_ready` — the operator needs the LIST, not just the sentence
    throw err;
  }
  if (method !== 'GET') notifyAuth(false);
  if (r.status === 204) return {} as T;   // NEVER `undefined`: callers read undefined as "the call failed" (`store.run`), so a 204 must not look like one
  return (await r.json()) as T;
}
const post = <T,>(path: string, body: unknown = {}) => j<T>(path, { method: 'POST', body: JSON.stringify(body) });

/** F644: how long a `/ui-ws` socket that has carried a heartbeat may stay silent before the console gives it up
 *  (three of MC's 5 s heartbeats). */
export const LINK_SILENT_MS = 15000;

/** Real client: REST + `/ui-ws` snapshots with exponential-backoff reconnect. */
/** Vite can serve this console against an older MC that lacks the standby route.
 *  A 404 is version skew only when the route itself is missing.
 *  The handler's own 404 ("no such player", the second tap of a double-tap after the first one parked
 *  them) comes back as JSON with an `error` field and is the server's own words; Starlette's missing-route
 *  404 is a plain "Not Found" with no JSON error. Review 2026-09-12: the first cut turned every 404 into
 *  the RESTART banner, so a double-tap told the operator to restart a server that was fine. */
export function skewOr404(e: unknown): never {
  const err = e as Error & { status?: number; body?: unknown };
  const serverSaid = typeof (err?.body as { error?: unknown } | undefined)?.error === 'string';
  if (err?.status === 404 && !serverSaid) {
    const skew = new Error(olderServer()) as Error & { status?: number };
    skew.status = 404;
    throw skew;
  }
  throw e;
}

/** Download a file the server gates the same way as any other operator call (`Authorization: Bearer`),
 *  which a plain `<a href>` cannot send. Fetch → blob → object URL → a real, attached `<a download>`
 *  (Safari/Firefox cancel a download from a detached anchor whose object URL is revoked synchronously). */
export async function downloadWithAuth(url: string, filename: string): Promise<void> {
  const headers: Record<string, string> = {};
  const tok = getToken();
  if (tok) headers.authorization = `Bearer ${tok}`;
  const r = await fetch(url, { headers });
  if (r.status === 401) { notifyAuth(true); throw new AuthError(); }
  if (!r.ok) throw new Error(`Download failed (${r.status})`);
  const blob = await r.blob();
  const obj = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = obj; a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { a.remove(); URL.revokeObjectURL(obj); }, 1000);
}

export function createHttpApi(): Api {
  return {
    getState: () => j<State>('/api/state'),
    subscribe(onSnapshot, onFeed, onLink) {
      let ws: WebSocket | null = null, closed = false, delay = 500;
      const open = () => {
        if (closed) return;
        let opened = false, live = false;
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const tok = getToken();
        const socket = new WebSocket(`${proto}://${location.host}/ui-ws${tok ? `?tok=${encodeURIComponent(tok)}` : ''}`);
        ws = socket;
        // F644: MC sends a `heartbeat` every 5 s, and one right after a socket's first snapshot. A socket that has carried one and then
        // hears nothing for LINK_SILENT_MS is a dead path (a sleeping laptop, the Windows port proxy) that may never fire
        // `onclose`: give it up, say MC is offline, and redial. An older MC sends no heartbeat, so it is never watched.
        let heard = Date.now(), beats = false;
        const watchdog = setInterval(() => {
          if (closed || ws !== socket) { clearInterval(watchdog); return; }
          if (!beats || Date.now() - heard < LINK_SILENT_MS) return;
          clearInterval(watchdog);
          ws = null;                       // its late `onclose` (minutes, on a dead path) must not touch the next socket
          if (live) onLink?.(false);
          try { socket.close(); } catch { /* already closing */ }
          setTimeout(open, delay); delay = Math.min(delay * 2, 10000);
        }, 1000);
        socket.onmessage = ev => {
          heard = Date.now();
          try {
            const m = JSON.parse(ev.data);
            if (m.kind === 'heartbeat') beats = true;
            // F540: a socket is up when MC SENDS on it. MC accepts a socket whose token it refuses and then closes it
            // (4401), so `onopen` alone reported the link up and reset the backoff: a refused tab reconnected twice a
            // second for ever and the console flickered.
            if (!live && (m.kind === 'snapshot' || m.kind === 'feed' || m.kind === 'feed_edit')) {
              live = true; delay = 500; onLink?.(true); notifyAuth(false);   // F540 review: MC took the token
            }
            if (m.kind === 'snapshot') onSnapshot(m.state as State);
            else if (m.kind === 'feed') onFeed(m.entry as FeedEntry);
            else if (m.kind === 'feed_edit') onFeed(m.entry as FeedEntry, true);
            else if (m.kind === 'error' && m.code === 401) notifyAuth(true);
          } catch { /* malformed frame: ignore */ }
        };
        socket.onopen = () => { opened = true; };
        socket.onclose = ev => {
          clearInterval(watchdog);
          if (closed || ws !== socket) return;
          if (live && !closed) onLink?.(false);   // F586 review: a closed subscription's socket closing late (a redial for a new token) must not mark the new link down
          if (ev.code === 4401 || ev.code === 1008) notifyAuth(true);     // server refused the token
          else if (!opened && !closed) {
            // Handshake refused before open (browsers report 1006): if the HTTP API answers, the server is up and
            // the WS refusal was auth — show the token prompt instead of "MC OFFLINE".
            fetch('/api/state', { method: 'GET' }).then(r => { if (r.ok) notifyAuth(true); }).catch(() => { /* really offline */ });
          }
          if (!closed) { setTimeout(open, delay); delay = Math.min(delay * 2, 10000); }
        };
        socket.onerror = () => socket.close();
      };
      open();
      return () => { closed = true; ws?.close(); };
    },
    scan: (duration_s = 6) => j('/api/armory/scan', { method: 'POST', body: JSON.stringify({ duration_s }) }, scanTimeoutMs(duration_s)),
    armory: () => j('/api/armory'),
    setPhase: (phase: string, force?: boolean) => post('/api/phase', force ? { phase, force: true } : { phase }),
    getModes: () => j('/api/modes'),
    getVoices: () => j('/api/voices'),
    getWeapons: () => j('/api/weapons'),
    getPerks: () => j('/api/perks'),
    getPieces: () => j('/api/pieces'),
    createPiece: p => post('/api/pieces', p),
    updatePiece: (id, p) => j(`/api/pieces/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(p) }),
    deletePiece: async id => { await j(`/api/pieces/${encodeURIComponent(id)}`, { method: 'DELETE' }); },
    pick: p => post('/api/play/pick', p),
    getFavourites: () => j('/api/favourites'),
    createFavourite: p => post('/api/favourites', p),
    updateFavourite: (id, p) => j(`/api/favourites/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(p) }),
    deleteFavourite: async id => { await j(`/api/favourites/${encodeURIComponent(id)}`, { method: 'DELETE' }); },
    loadFavourite: id => post(`/api/favourites/${encodeURIComponent(id)}/load`, {}),
    previewPool: (loadout_policy, mode) => post('/api/loadout/pool', { loadout_policy, mode }),
    putConfig: (partial: Partial<GameConfig>) => j('/api/config', { method: 'PUT', body: JSON.stringify(partial) }),
    addPlayer: p => post('/api/players', p),
    patchPlayer: (id, patch: Partial<Player>) => j(`/api/players/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
    deletePlayer: async id => { await j(`/api/players/${id}`, { method: 'DELETE' }); },
    // Keep one missing-route explanation for Vite against an older MC. A handler 404 keeps its own words.
    standbyPlayer: id => j<Player>(`/api/players/${id}/standby`, { method: 'POST' }).catch(skewOr404),
    reinstatePlayer: id => j<Player>(`/api/players/${id}/standby`, { method: 'DELETE' }).catch(skewOr404),
    evictNode: async id => { await j(`/api/nodes/${encodeURIComponent(id)}`, { method: 'DELETE' }); },
    getOptions: () => j('/api/options'),
    setOptions: opts => j('/api/options', { method: 'PUT', body: JSON.stringify(opts) }),
    pullLog: id => post(`/api/nodes/${encodeURIComponent(id)}/pull_log`),
    setTunnel: on => post('/api/tunnel', { on }),
    getFieldWifi: () => j<FieldWifiStatus>('/api/field_wifi').catch(skewOr404),
    putFieldWifi: (ssid, password) => j<FieldWifiStatus>('/api/field_wifi', { method: 'PUT', body: JSON.stringify(password === undefined ? { ssid } : { ssid, password }) }).catch(skewOr404),
    clearFieldWifi: () => j<FieldWifiStatus>('/api/field_wifi', { method: 'DELETE' }).catch(skewOr404),
    getPowerups: () => j('/api/powerups'),
    resetStation: id => post<{ ok?: boolean }>(`/api/stations/${encodeURIComponent(id)}/reset`),
    putStation: (id, a) => j(`/api/stations/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(a) }),
    deleteStation: async id => { await j(`/api/stations/${encodeURIComponent(id)}`, { method: 'DELETE' }); },
    armStations: () => post('/api/stations/arm'),
    unlockStations: () => post('/api/stations/unlock'),
    releaseStation: id => post(`/api/stations/${encodeURIComponent(id)}/release`),
    dismissDeparture: id => j(`/api/stations/${encodeURIComponent(id)}/departure`, { method: 'DELETE' }),
    dismissArmoryCorrupt: () => post('/api/armory/corrupt/dismiss'),
    tryout: async (id, weapon_id) => { await post(`/api/players/${id}/tryout`, { weapon_id }); },
    rangeVerdicts: () => j('/api/range/verdicts'),
    rangeVerdict: (weapon_id, verdict, note) => post('/api/range/verdict', { weapon_id, verdict, note }),
    endTryout: async id => { await j(`/api/players/${id}/tryout`, { method: 'DELETE' }); },
    setReady: (id, ready) => post(`/api/players/${id}/ready`, { ready }),
    readyAll: () => post('/api/lobby/ready_all'),
    // LOAD: tell the phones which game is loaded. NO frames, NO head, no gun write (state.py
    // `load_game`). Deliberately a different route from the push below — that one configures guns.
    loadGame: () => post('/api/games/load', {}),
    pushLobby: (force?: boolean) => post('/api/lobby/push', { force: !!force }),
    start: (runway_s, force) => post('/api/start', { runway_s, force: !!force }),
    reschedule: runway_s => post('/api/start/reschedule', { runway_s }),
    abort: () => post('/api/start/abort'),
    control: (cmd, confirm) => post('/api/control', { cmd, confirm }),
    operatorAction: (id, cmd, match_id) => post<OperatorActionResult>(`/api/players/${encodeURIComponent(id)}/operator`, { cmd, match_id }),
    getRecap: () => j('/api/recap'),
    finaliseRecap: () => post<{ ok: boolean }>('/api/recap/finalise', {}).catch(skewOr404),
    matchHistory: () => j('/api/matches'),
    recapCsvUrl: () => '/api/recap.csv',
    matchCsvUrl: (match_id: string) => `/api/matches/${encodeURIComponent(match_id)}.csv`,
    newSession: keep_roster => post('/api/session/new', { keep_roster }),
    nextMatch: () => post<State>('/api/match/next', {}),
    resumeOrphan: match_id => post<State>('/api/match/orphan/resume', { match_id }),
    endOrphan: match_id => post<State>('/api/match/orphan/end', { match_id }),
    makeReport: () => j<ReportResult>('/api/report', { method: 'POST', body: '{}' }, REPORT_TIMEOUT_MS),
  };
}
