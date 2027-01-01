# `app/src/transport/` — the node-side wire (M-NET client)

Dependency-free ESM implementing `Transport` from the retired `docs/spec/net.md` §6 (now `docs/archive/spec-net.md`; the wire is `docs/spec/contracts.md` §5) against the real MC server
(`mcp/brx_mcp/mc/net.py`). Mirrors `mcp/brx_mcp/mc/mock_node.py` — the Python reference node.

```js
import { Transport } from './transport/transport.js';

const t = new Transport({ node: { app_ver: '0.4.0' }, gun: { name: advertName, tail: advertTail, fw } }); // name/tail from the BLE advert, never deviceId
t.setStatusProvider(() => ({ hp, armor, ammo, alive, shots, battery, arm_state, t_minus_ms, synced: t.synced() }));
t.setPreflight({ ssid_ok, mc_reachable: true, phone_batt, screen_on, foreground, gun_linked, headset_ok });
t.onHydrate(node => applyContext(node));      // welcome.node: player/team/roster/config/frames/start/score (also on reconnect)
t.onMessage(({ kind, body }) => { /* assign|config|tutorial|start|feedback|control|apply|time_res|pull_log */ });
t.onState(s => hud.link(s));                   // connecting|open|bound|offline
const welcome = await t.connect({ url: qrUrl });  // resolves with the first welcome
t.send({ type: 'death', shooter_num, shooter_team });   // persisted fact: queued offline, flushed + acked later
t.report('ack_config', { config_id, ok: true, gun_echo });  // non-fact uplink
t.armedOrLive = true;                          // reconnect is unbounded anyway; flag is informational for now
const now = t.syncedNow();                     // all go_live_t / expiry / respawn math uses this
```

The app still owns: the gun engine and frame writes (`frames.*` verbatim + `$SFLASH`/`$PLAYX,0` + the
probe set), the HUD, BLE plumbing, the §3.10 resync protocol, `match_id`/`arm_state` bookkeeping fed to
`status()`, and running `report('ready', …)`. Storage: `localStorage` (falls back to memory); keys
`brx.node_id`, `brx.outbox`, `brx.clock`. Tests: `cd app && node --test test/*.test.mjs` (the `MODULE_TYPELESS` warning goes away if `"type": "module"` is added to app/package.json — not done here).

`mclink.js` owns MC address dials, mDNS parsing, and LAN sweep entry points for both phone roles.
`HUD_POLICY` remembers a user URL at dial time and a discovered URL after bind. It uses proof dials and offers sweep hits.
`STATION_POLICY` remembers an operator URL at dial time and an auto-discovered URL after welcome.
It auto-dials sweep hits, subject to the in-play host lock. A hit does not cut a dial that has an open socket, or that started less than 3 s ago (F729). An operator-named address holds discovery off for 20 s (`spec/utility.md` §5b). Each screen supplies its own Transport setup and UI callbacks.

`contract.gen.js` in this folder is **generated, never hand-edit**: `mcp/tools/gen_contract.py` renders
it from `mcp/brx_mcp/mc/types.py` + `envelope.py` (the wire's constants, kind sets and required-field
tables), and `mcp/tests/test_contract_generated.py` fails CI when it drifts from the source. Regenerate
with `python3 mcp/tools/gen_contract.py` from the repo root after touching either Python module.
`envelope.js` imports the generated tables and re-exports every name it exported before.
