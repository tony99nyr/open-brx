// mc_link_glue.h - the Arduino plumbing for H8 (docs/spec/utility.md §5g): Wi-Fi, mDNS discovery,
// the WebSocket to Mission Control, the one shared BLE player scan (a powerup CLAIM, and the player
// presence a Bluetooth hill or respawn station runs on), and Preferences. Everything that DECIDES
// anything lives in station_link.h / station_ui.h / presence.h / station_controller.h (host-tested); this
// file only drives real hardware from those decisions and is never built on the host. ARCH-4 (2026-10-10):
// which saved state an MC message writes or erases, and in what order, is station_controller.h's; this
// file only applies it (GlueEffects, beside mcHandleFrame).
//
// Libraries: WiFi.h + ESPmDNS.h + Preferences.h (bundled with the esp32/m5stack Arduino core) and
// "WebSockets" by Markus Sattler (github.com/Links2004/arduinoWebSockets, installed via
// `arduino-cli lib install "WebSockets"`) for the client socket -- chosen over ArduinoWebsockets
// (gilmaimon) because its `onEvent`/`loop()` shape matches this sketch's existing non-blocking
// poll-every-loop() style with no extra thread or blocking call, and it is the library M5Stack's
// own examples use most often, so the ESP32-S3 + NimBLE coexistence path is well trodden.
//
// BENCH TO CONFIRM (none of this has run on a Stick): mDNS query timing, WebSocket reconnect
// behaviour under Wi-Fi 4 + BLE 5 coexistence (utility.md §5g.4's whole point), the CLAIM scan
// window against a phone advertising every ~100-250 ms while claiming, and the player advert
// (contract::ADVERT_ROLE_PLAYER) layout this file assumes (id = player_num, value = target station id, state bits 4/5) -- FYI'd by
// brx5, never seen on our own bench.
#pragma once
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEScan.h>
#include <ESPmDNS.h>
#include <mdns.h>  // the ESP-IDF component under ESPmDNS: its async query (mcPollMdns)
#include <Preferences.h>
#include <WebSocketsClient.h>
#include <WiFi.h>
#include <esp_random.h>
#include <esp_wifi.h>  // esp_wifi_scan_stop: the Arduino scanDelete() frees the results but leaves the radio scanning
#include <esp_system.h>  // esp_reset_reason (F658: a power-on restarts the hill ring fresh)
#include <esp_task_wdt.h>  // the loop watchdog while the match lock is on (pmicWatchLoop)
#include <errno.h>
#include <fcntl.h>
#include <lwip/sockets.h>  // F642: the subnet scan's non-blocking TCP probes
#include <unistd.h>

#include "battery_gauge.h"
#include "brx_advert.h"
#include "contract.gen.h"
#include "json_lite.h"
#include "mc_discovery.h"
#include "presence.h"
#include "station_controller.h"
#include "station_link.h"
#include "station_ui.h"
#include "wifi_networks.h"
#include "station_persistence.h"
#include "tick_controller.h"

namespace brx_glue {

using namespace brx;

// ---- tunables (bench to confirm all of them) ---------------------------------------------------
constexpr uint32_t MDNS_RETRY_MS = 4000;         // how often to re-browse _openbrx._tcp
constexpr uint32_t SCAN_WINDOW_S = 1;      // BLEScan duration per window (async, non-blocking)
// Polish round 1 (2026-09-24): this MUST stay longer than SCAN_WINDOW_S's 1000 ms, or a new window
// is requested while the last one is still running -- `mcPollPlayerScan` also guards with
// `isScanning()` below. A short gap lets the BLE callback clear its results.
// The same 1 s every 1.2 s serves presence: the 200 ms gap is far inside beacon.js's 4 s expiry.
constexpr uint32_t SCAN_PERIOD_MS = 1200;
// Scan duty inside a window, in BLE units of 0.625 ms (BLEScan::setInterval/setWindow). Polish round 1
// (MEDIUM): the claim scan used 99 of 100, and nothing in the code shows the full window is safe once it
// runs all match beside the advert and (HELD) Wi-Fi on one radio, so it is 50 of 100. BENCH TO CONFIRM
// (README): a phone's advert every ~100-250 ms still lands several times per 1 s window at 50%.
constexpr uint16_t SCAN_INTERVAL_UNITS = 100;
// Tony (2026-09-24): a revive at a respawn Stick flashes the screen green, REDEPLOY, and counts up.
static const uint32_t REVIVE_FLASH_MS = 1500;
static uint32_t reviveFlashUntilMs = 0;

constexpr uint16_t SCAN_WINDOW_UNITS = 50;

// ---- persisted state (Preferences, namespace "brxmc" -- separate from "brx"'s bench settings) --
Preferences mcPrefs;
WifiNetworks wifiNets;   // the saved networks, newest first (wifi_networks.h)
String wifiSsid;         // the network being joined, or joined: STATUS `wifi=`
String savedMcUrl;
BatteryGauge batteryGauge;  // the battery percentage: the .ino samples it, the status and the screen read it
McDiscovery mcDisc;  // F642: typed, last good, mDNS, the /24 scan (mc_discovery.h)
// ARCH-4: the flash mirrors (config, hill, clock) and the lock snapshot's bookkeeping, owned by the
// host-tested controller. The references below keep the boot restore and the hill tick reading as before.
StationController station;
// O13: "<sketch version>+<short sha>". The sketch version is bumped by hand when behaviour MC cares about
// changes (MC's STATION_MIN_FW is the oldest it accepts); tools/stick.py passes the sha as -DBRX_FW_SHA.
// The sha is a bare token (an arduino-cli property cannot carry quotes safely across WSL to Windows).
#ifndef BRX_FW_SHA
#define BRX_FW_SHA unknown
#endif
#define BRX_STR_(x) #x
#define BRX_STR(x) BRX_STR_(x)
String stationAppVer = station_version("h8-0.4", BRX_STR(BRX_FW_SHA)).c_str();
NvsFailures nvsFails;  // O12: failed Preferences writes since boot; rides on the status as `nvs_fail`
// Print the serial line for a failed write; passes the result through.
static bool nvsOk(bool ok) {
  if (!ok) Serial.println(nvsFails.last_line);
  return ok;
}
bool actionsEnabled = false;      // mirrors link.actions_enabled(); persisted so ACTIONS survives a reboot
uint32_t bootCount = 0;           // A58: incremented once per boot in mcSetup(); rides on every status

// A58: count this boot. MC reads `boot_count` (with `uptime_s`) off the status heartbeat to notice
// that a Stick restarted during a match.
static void mcCountBoot() {
  mcPrefs.begin("brxmc", false);
  bootCount = mcPrefs.getUInt("boots", 0) + 1;
  nvsOk(nvs_put_u32(mcPrefs, nvsFails, "boots", bootCount));
  mcPrefs.end();
}

static void mcLoadPrefs(StationLink& link) {
  // The saved networks first: a one-network Stick migrates here (load_wifi_networks) and stays joined. A failed
  // write is tried again at the next boot.
  mcPrefs.begin("brxmc", false);
  if (load_wifi_networks(mcPrefs, wifiNets) && save_wifi_networks(mcPrefs, nvsFails, wifiNets))
    Serial.printf("WIFI saved networks: the one-network keys moved into the list (%u saved)\n", (unsigned)wifiNets.count());
  mcPrefs.end();
  if (!wifiNets.empty()) {
    wifiSsid = wifiNets.all()[0].ssid.c_str();
    mcDisc.set_last_good(wifiNets.all()[0].mc_last);
  }
  mcPrefs.begin("brxmc", true);
  savedMcUrl = mcPrefs.getString("mc_url", "");
  String nodeId = mcPrefs.getString("node_id", "");
  String nodeKey = mcPrefs.getString("node_key", "");
  const bool assocSaved = mcPrefs.isKey("assoc");  // polish round 2: no saved mode boots HELD (boot_assoc_mode)
  uint8_t assoc = mcPrefs.getUChar("assoc", (uint8_t)AssocMode::HELD);
  actionsEnabled = mcPrefs.getBool("actions", true);  // default ON since MC accepts station_action (A56, f3fe3cf6); ACTIONS OFF for an older MC
  mcPrefs.end();
  if (nodeId.length() == 0) {
    // A stable id, or MC sees a new item every power cycle (§5g.2). No node_id was ever chosen, so
    // mint one from the chip's own MAC-derived id, which is stable across reboots without needing a
    // real RNG seed this early in boot.
    char buf[24];
    snprintf(buf, sizeof buf, "stick-%012llx", (unsigned long long)ESP.getEfuseMac());
    nodeId = buf;
    mcPrefs.begin("brxmc", false);
    nvsOk(nvs_put_str(mcPrefs, nvsFails, "node_id", nodeId.c_str()));
    mcPrefs.end();
  }
  StationIdentity id;
  id.node_id = nodeId.c_str();
  id.node_key = nodeKey.c_str();
  id.app_ver = stationAppVer.c_str();
  id.platform = "esp32";
  link.set_identity(id);
  link.set_mode(boot_assoc_mode(assocSaved, assoc));
  link.set_actions_enabled(actionsEnabled);
  if (!wifiNets.empty()) link.wifi_configured();
}

// The hill's save is dual-written: "hill_v1" (read first) and the five older keys (a downgrade still reads them).
static void mcRemoveHillKeys() {
  mcPrefs.remove("hill_v1");
  mcPrefs.remove("hill_owner");
  mcPrefs.remove("hill_game");
  mcPrefs.remove("hill_id");
  mcPrefs.remove("hill_sid");
  mcPrefs.remove("hill_hold");
}

// Writes the saved networks; a failed write prints its line and counts into `nvs_fail`.
static bool mcWriteWifiNets() {
  mcPrefs.begin("brxmc", false);
  const bool ok = save_wifi_networks(mcPrefs, nvsFails, wifiNets);
  mcPrefs.end();
  if (!ok) {
    Serial.println(nvsFails.last_line);
    Serial.println("ERR WIFI a write of the saved networks failed: after a reboot, the Stick can show the older list");
  }
  return ok;
}

// `WIFI <ssid> <pass>`: add the network, or replace a saved one's password. False when the list refused it.
static bool mcSaveWifi(const String& ssid, const String& pass) {
  std::string dropped;
  const WifiAdd r = wifiNets.add(ssid.c_str(), pass.c_str(), &dropped);
  if (r == WifiAdd::REFUSED) {
    Serial.printf("ERR WIFI <ssid> <pass>: the SSID is 1 to %u characters, the password at most %u\n",
                  (unsigned)WIFI_SSID_MAX, (unsigned)WIFI_PASS_MAX);
    return false;
  }
  mcWriteWifiNets();
  mcPrefs.begin("brxmc", false);
  // A WIFI command means a new event: a station config saved at the last one must not come back. (A Stick that
  // moves between its saved networks on its own keeps its station config.)
  mcPrefs.remove("station_cfg");
  mcPrefs.remove("station_sid");
  mcRemoveHillKeys();
  mcPrefs.end();
  if (!dropped.empty()) Serial.printf("WIFI dropped the oldest saved network: %s\n", dropped.c_str());
  return true;
}

static void mcSaveTypedMcUrl(const String& url) {
  std::string clean = normalise_saved_mc_url(url.c_str());
  if (const char* why = saved_mc_url_refusal(clean.empty() ? std::string(url.c_str()) : clean)) {
    Serial.printf("ERR MC url refused: %s (saved url unchanged)\n", why);  // O12: say why, keep the old url
    return;
  }
  mcPrefs.begin("brxmc", false);
  const bool saved = nvsOk(nvs_put_str(mcPrefs, nvsFails, "mc_url", clean.c_str()));
  mcPrefs.end();
  if (!saved) return;  // the old url is still the saved one
  savedMcUrl = clean.c_str();
  mcDisc.new_url();
}


static void mcSaveNodeKey(const String& key) {
  mcPrefs.begin("brxmc", false);
  nvsOk(nvs_put_str(mcPrefs, nvsFails, "node_key", key.c_str()));
  mcPrefs.end();
}

static void mcSaveAssoc(AssocMode m) {
  mcPrefs.begin("brxmc", false);
  nvsOk(nvs_put_u8(mcPrefs, nvsFails, "assoc", (uint8_t)m));
  mcPrefs.end();
}

static void mcSaveActionsEnabled(bool on) {
  mcPrefs.begin("brxmc", false);
  nvsOk(nvs_put_bool(mcPrefs, nvsFails, "actions", on));
  mcPrefs.end();
}

// ---- restart survival: the last applied station_config ("station_cfg", no lock_s) ---------------
// SavedStationConfig (station_link.h, host-tested) decides WHEN to write; these only touch flash. A
// same-config re-push (MC's mid-match lock carrier) serialises to the same string and writes nothing.
SavedStationConfig& savedConfig = station.config;

static void mcWriteSavedConfig(const std::string& body, const std::string& sid) {
  mcPrefs.begin("brxmc", false);
  const bool ok = nvsOk(nvs_put_str(mcPrefs, nvsFails, "station_cfg", body.c_str())) &
                  nvsOk(nvs_put_str(mcPrefs, nvsFails, "station_sid", sid.c_str()));  // the WELCOME session it came in
  mcPrefs.end();
  if (ok) Serial.println("# station_config saved (restart survival)");
}

static void mcEraseSavedConfig() {
  mcPrefs.begin("brxmc", false);
  mcPrefs.remove("station_cfg");
  mcPrefs.remove("station_sid");
  mcPrefs.end();
  Serial.println("# saved station_config erased");
}

// ---- restart survival: the Bluetooth hill's owner ("hill_owner"/"hill_game"/"hill_id"/"hill_sid"/"hill_hold")
// SavedHill (station_link.h, host-tested) decides WHEN: an owner change, the whistle, or at most once per HILL_CLOCK_SAVE_MS
// while the tally grows (F557).
SavedHill& savedHill = station.hill;

static void mcLoadSavedHill() {
  mcPrefs.begin("brxmc", true);
  const HillLoad h = load_saved_hill(mcPrefs, contract::STATION_TEAM_ANY);  // hill_v1 first, the legacy keys when it is missing or invalid
  mcPrefs.end();
  savedHill.loaded(h.has, h.owner, h.game, h.id, h.sid, h.have_hold ? h.hold : nullptr, h.own);   // own_ms: 0 from a v1 or legacy save
}

// ---- A68 review 2026-09-25: the duration hill's time left ("hclk_game"/"hclk_id"/"hclk_sid"/"hclk_rem") ----
// SavedHillClock (station_link.h, host-tested) decides WHEN: at the anchor, then at most every
// HILL_CLOCK_SAVE_MS, and once as 0 at the whistle. A restart resumes the whistle from it.
SavedHillClock& savedClock = station.clock;

static void mcLoadSavedClock() {
  mcPrefs.begin("brxmc", true);
  bool has = mcPrefs.isKey("hclk_rem");
  int game = mcPrefs.getUChar("hclk_game", 0);
  int id = mcPrefs.getUShort("hclk_id", 0);
  String sid = mcPrefs.getString("hclk_sid", "");
  int32_t rem = mcPrefs.getInt("hclk_rem", -1);
  mcPrefs.end();
  savedClock.loaded(has, game, id, sid.c_str(), rem);
}

static void mcWriteSavedClock() {
  mcPrefs.begin("brxmc", false);
  nvsOk(nvs_put_u8(mcPrefs, nvsFails, "hclk_game", (uint8_t)savedClock.game()));
  nvsOk(nvs_put_u16(mcPrefs, nvsFails, "hclk_id", (uint16_t)savedClock.id()));
  nvsOk(nvs_put_str(mcPrefs, nvsFails, "hclk_sid", savedClock.session_id().c_str()));
  nvsOk(nvs_put_i32(mcPrefs, nvsFails, "hclk_rem", savedClock.remaining_ms()));
  mcPrefs.end();
}

static void mcEraseSavedClock() {
  mcPrefs.begin("brxmc", false);
  mcPrefs.remove("hclk_game");
  mcPrefs.remove("hclk_id");
  mcPrefs.remove("hclk_sid");
  mcPrefs.remove("hclk_rem");
  mcPrefs.end();
  Serial.println("# saved hill clock erased");
}

static void mcWriteSavedHill() {
  mcPrefs.begin("brxmc", false);
  const bool ok = save_hill(mcPrefs, nvsFails, savedHill.owner(), savedHill.game(), savedHill.id(), savedHill.hold_ms(),
                            savedHill.session_id(), savedHill.own_ms());
  if (!ok) Serial.println(nvsFails.last_line);
  mcPrefs.end();
  if (ok) Serial.printf("# hill owner saved: %d (game %d, id %d)\n", savedHill.owner(), savedHill.game(), savedHill.id());
}

// ---- F658: the static hill's follower and tally ring ("brxmc"/"hill_ring", presence.h encode_hill_ring) ----------
// StationLink::ring_save_due decides WHEN (follow starts or ends, a game switch, an owner change, a growing tally at most
// every HILL_CLOCK_SAVE_MS). Restored at boot after the saved config, so a restarted hill keeps following.
static void mcWriteSavedRing(StationLink& link) {
  mcPrefs.begin("brxmc", false);
  const std::string body = encode_hill_ring(link.assignment().id, link.follower(), link.hill(), millis());
  nvsOk(nvs_put_str(mcPrefs, nvsFails, "hill_ring", body.c_str()));
  mcPrefs.end();
}

static void mcLoadSavedRing(StationLink& link) {
  if (!link.has_control_assignment()) return;
  mcPrefs.begin("brxmc", true);
  String body = mcPrefs.getString("hill_ring", "");
  mcPrefs.end();
  // Review of F658: after a power-on the saved times say nothing about the hours the Stick was off: start every game fresh
  const bool power_on = esp_reset_reason() == ESP_RST_POWERON;
  if (decode_hill_ring(body.c_str(), link.assignment().id, link.follower(), link.hill(), millis(), power_on))
    Serial.printf("RESTORED hill follows game %d (owner %d)\n", link.follower().current, link.hill().owner);
}

// ---- F658: the static powerup's follower and item ("brxmc"/"pu_follow", station_link.h encode_powerup_follow) -----
// StationLink::pu_save_due decides WHEN (follow starts, a game switch, a spawn or a claim). Restored at boot after the
// saved config, so a restarted powerup keeps following its game with its item and spawn clock.
static void mcWriteSavedPuFollow(StationLink& link) {
  mcPrefs.begin("brxmc", false);
  const std::string body = encode_powerup_follow(link.assignment().id, link.pu_follower(), link.powerup(), millis());
  nvsOk(nvs_put_str(mcPrefs, nvsFails, "pu_follow", body.c_str()));
  mcPrefs.end();
}

static void mcLoadSavedPuFollow(StationLink& link) {
  if (!link.has_powerup_assignment()) return;
  mcPrefs.begin("brxmc", true);
  String body = mcPrefs.getString("pu_follow", "");
  mcPrefs.end();
  const bool power_on = esp_reset_reason() == ESP_RST_POWERON;   // as the hill ring: the time off is unknown
  if (decode_powerup_follow(body.c_str(), link.assignment().id, link.pu_follower(), link.powerup(), millis(), power_on)) {
    link.claims().set_follow(link.pu_follower().current, true);   // at boot, before the player scan starts: no claimMux
    Serial.printf("RESTORED powerup follows game %d\n", link.pu_follower().current);
  }
}

// ---- F365 / A67: the on-station range edit in NVS ("brxmc"/"range") -----------------------------------
// StationLink::range_storage_body(): the edited values (tagged with the station id) and the edit log with
// its seq. Written only when that body changes (an edit, an MC config that drops an edit, a release):
// never per beat, since the body carries no ages. Loaded at boot after the saved config is restored.
static String lastRangeSaved;
// seq must never go down (MC reads a lower seq as a reset): if the NVS namespace cannot be opened at boot,
// nothing here knows the old seq, so this boot never WRITES the range key either (it would overwrite a
// higher seq with a lower one). Only an erased NVS (a reinstall) restarts seq at 1.
static bool rangeNvsReadable = true;
static void mcLoadRange(StationLink& link) {
  if (!mcPrefs.begin("brxmc", true)) {
    rangeNvsReadable = false;
    Serial.println("ERR NVS unreadable: range edits stay in RAM this boot (seq kept safe on flash)");
    return;
  }
  String body = mcPrefs.getString("range", "");
  mcPrefs.end();
  if (!range_body_usable(body.c_str())) {  // there, but unparsable: its seq is unknowable, so never write over it
    rangeNvsReadable = false;
    Serial.println("ERR NVS range body does not parse: range edits stay in RAM this boot (seq kept safe on flash)");
    return;
  }
  lastRangeSaved = body;
  if (body.length() && link.restore_range(body.c_str())) {
    Serial.printf("RESTORED range threshold=%d src=%s tx=%s src=%s edits=%u next_seq=%lu\n", link.threshold_dbm(),
                  link.threshold_setting().src(), tx_power_name(link.tx_power_level()), link.tx_power_setting().src(),
                  (unsigned)link.range_edits().edits().size(), (unsigned long)link.range_edits().next_seq());
  }
}
static void mcSaveRangeIfChanged(StationLink& link) {
  if (!rangeNvsReadable) return;
  std::string body = link.range_storage_body();
  if (lastRangeSaved == body.c_str()) return;
  mcPrefs.begin("brxmc", false);
  nvsOk(nvs_put_str(mcPrefs, nvsFails, "range", body.c_str()));
  mcPrefs.end();
  lastRangeSaved = body.c_str();
}

// F365 RANGE CLEAR (the serial command, m5sticks3.ino handleLine): drop the on-station edit and forget
// the saved "range" key -- with the edit gone there is nothing left for that key to restore, and a
// stray copy would only re-arm the very edit this just cleared on the next reboot. Removes ONLY
// "range" (mcPrefs.remove, never a namespace erase); every other "brxmc" key (assoc, station_cfg,
// hill_owner, the WELCOME/node identity, ...) is untouched. The edit LOG (edits_, RAM) is unaffected --
// it is a history, and station_link.h's clear_range_edit() already logs the clear itself -- so a
// following real edit or beat re-derives a fresh "range" body from that RAM state and writes it back
// the normal way; only a reboot taken before that next write would start the log's seq over. Returns
// whether there was anything on-station to clear (nothing written when there was not).
static bool mcClearRangeEdit(StationLink& link) {
  if (!link.clear_range_edit(millis())) return false;
  mcPrefs.begin("brxmc", false);
  mcPrefs.remove("range");
  mcPrefs.end();
  lastRangeSaved = "";
  return true;
}

static void mcEraseSavedHill() {
  mcPrefs.begin("brxmc", false);
  mcRemoveHillKeys();
  mcPrefs.end();
  Serial.println("# saved hill owner erased");
}

// At boot, before Wi-Fi: restore the saved station. A timed hill waits frozen for MC.
// See restore_station_config for why this never latches the MUSTER drop or carries a lock.
static void mcRestoreSavedConfig(StationLink& link) {
  mcPrefs.begin("brxmc", true);
  String body = mcPrefs.getString("station_cfg", "");
  String sid = mcPrefs.getString("station_sid", "");
  mcPrefs.end();
  savedConfig.loaded(body.c_str(), sid.c_str());
  if (!savedConfig.has()) {
    if (savedHill.clear()) mcEraseSavedHill();  // a hill save with no station to restore is an orphan
    if (savedClock.clear()) mcEraseSavedClock();
    return;
  }
  // Review round 1: bench mode (no Wi-Fi SSID set) never restores; the saved copy is left alone.
  if (wifiNets.empty()) {
    Serial.println("# saved station_config kept but not restored (no Wi-Fi set: bench mode)");
    return;
  }
  StationAssignment a = savedConfig.restore();
  if (!link.restore_station_config(a)) {
    Serial.println("# saved station_config does not parse; erasing it");
    if (savedConfig.note_released()) mcEraseSavedConfig();
    if (savedHill.clear()) mcEraseSavedHill();
    if (savedClock.clear()) mcEraseSavedClock();
    return;
  }
  Serial.printf("RESTORED kind=%s team=%d id=%d game=%d (from flash; lock checked next)\n", a.kind.c_str(), a.team,
                a.id, a.game);
  // F332: a restarted hill comes back held by the owner it had, when the save is this config's.
  // The tag must match this config AND the session it was saved in (a new MC session restarts game numbers).
  if (savedHill.note_config(a, savedConfig.session_id())) mcEraseSavedHill();
  if (savedHill.restore_into(a, savedConfig.session_id(), link.hill())) {
    Serial.printf("RESTORED hill owner=%d (held at 100 if a team)\n", link.hill().owner == contract::STATION_TEAM_ANY ? -1 : link.hill().owner);
  }
  link.enforce_restored_hill_freeze();
  mcLoadSavedRing(link);   // F658: a following hill comes back following, with every game's tally
  mcLoadSavedPuFollow(link);   // F658: a following powerup comes back following, with its item
  // A68 review: a duration hill resumes its whistle from the saved time left, before any advert.
  if (savedClock.note_config(a, savedConfig.session_id())) mcEraseSavedClock();
  const int32_t rem = savedClock.restore_remaining(a, savedConfig.session_id());
  if (link.resume_hill_clock(rem, millis())) Serial.printf("RESTORED hill clock: %ld ms left\n", (long)rem);
}

// ---- A58 / F332: the PMIC side-button lock ---------------------------------------------------------
// The StickS3's small side button is wired to the M5PM1 PMIC, not the ESP32: a single click resets
// the Stick and a double click powers it off, whatever the firmware says. While MC's match lock is on,
// both are disabled here; the rest of the time they are enabled.
//
// CONFIRMED 2026-09-24 from the M5PM1 Chip User Manual v1.9 (pp. 23-24,
// m5stack-doc.oss-cn-shenzhen.aliyuncs.com/1207/M5PM1_Datasheet_EN.pdf) and m5stack/M5PM1's driver:
// the PM1 sits at I2C 0x6E; BTN_CFG_1 0x49 (default 0x2A) bit0 SINGLE_RESET_DIS; BTN_CFG_2 0x4A
// (default 0x00) bit0 DOUBLE_POWEROFF_DIS. M5Unified's own register table stops at 0x45, so these are
// raw I2C. Neither register is cleared by a reset or a power-off, so a lock left set survives a crash:
// setup() clears both FIRST, right after M5.begin(), before anything that could crash-loop.
// 0x49 bit7 is DL_LOCK (download-mode lock, no documented way back): NEVER written. Each write is a
// manual read-modify-write that refuses to write at all when the read shows bit7 set
// (station_ui.h pm1_bit0_write_value, host-tested).
//
// Robustness (polish 2026-09-24): both registers are always attempted, and only a read-back of both
// bit0s matching the wanted state counts as done (SideButtonLockSync, host-tested); anything else is
// retried every PMIC_RETRY_MS from mcLoop (every PMIC_BACKOFF_MS after PMIC_BACKOFF_AFTER failures in a
// row). While locked, the loop task watchdog is on, at 20 s (pmicWatchLoop):
// a hang in loop() would otherwise leave the button disabled forever, since the RAM lock countdown
// and the A+B restart both need loop() to run. The watchdog resets the chip instead, and the boot
// clear gives the button back.
constexpr uint8_t PM1_ADDR = 0x6E;
constexpr uint8_t PM1_BTN_CFG_1 = 0x49;  // bit0 SINGLE_RESET_DIS (bit7 DL_LOCK: never)
constexpr uint8_t PM1_BTN_CFG_2 = 0x4A;  // bit0 DOUBLE_POWEROFF_DIS
constexpr uint32_t PM1_I2C_HZ = 100000;
SideButtonLockSync pmicLock;

static bool pm1ReadReg(uint8_t reg, uint8_t& v) { return M5.In_I2C.readRegister(PM1_ADDR, reg, &v, 1, PM1_I2C_HZ); }

static bool pm1WriteBit0(uint8_t reg, bool on, const char* reason) {
  uint8_t v = 0;
  if (!pm1ReadReg(reg, v)) {
    Serial.printf("ERR PMIC read 0x%02x failed\n", reg);
    return false;
  }
  uint8_t out = 0;
  if (!pm1_bit0_write_value(v, on, out)) {
    Serial.printf("ERR PMIC 0x%02x reads %02x (bit7 set): refusing to write\n", reg, v);
    return false;
  }
  if (out == v) return true;
  bool wrote = M5.In_I2C.writeRegister8(PM1_ADDR, reg, out, PM1_I2C_HZ);
  Serial.printf("# PMIC write reg=0x%02x value=0x%02x reason=%s result=%s\n", reg, out, reason,
                wrote ? "ok" : "failed");
  return wrote;
}

// Call every loop() (and once first thing in setup()) with the wanted lock state.
static void pmicSync(bool locked, uint32_t now, const char* reason = "loop state reconciliation") {
  if (!pmicLock.due(locked, now)) return;
  if (M5.getBoard() != m5::board_t::board_M5StickS3) {
    pmicLock.attempted(true, now);  // nothing to lock on this board: settled, so this never repeats
    Serial.println("# PMIC side-button lock skipped: not a StickS3");
    return;
  }
  const bool w1 = pm1WriteBit0(PM1_BTN_CFG_1, locked, reason);  // both attempted, whatever the first did
  const bool w2 = pm1WriteBit0(PM1_BTN_CFG_2, locked, reason);
  uint8_t r1 = 0, r2 = 0;
  const bool rd1 = pm1ReadReg(PM1_BTN_CFG_1, r1);
  const bool rd2 = pm1ReadReg(PM1_BTN_CFG_2, r2);
  const bool ok = rd1 && rd2 && pm1_bit0s_match(r1, r2, locked);
  pmicLock.attempted(ok, now);
  // One line per attempt: every second at first, then (backing off) once per PMIC_BACKOFF_MS.
  Serial.printf("# PMIC side-button lock %s %s (0x49=%02x 0x4A=%02x writes=%d%d)%s\n", locked ? "ON" : "OFF",
                ok ? "confirmed" : "NOT confirmed", r1, r2, w1 ? 1 : 0, w2 ? 1 : 0,
                ok ? "" : (pmicLock.backing_off() ? ", backing off: retrying every 30 s" : ", retrying in 1 s"));
}

// The loop watchdog follows the match lock (see above): on while locked, off otherwise. loop() is NOT
// free of blocking calls: WebSockets 2.7.2's ws.loop() can block for up to WEBSOCKETS_TCP_TIMEOUT
// (5000 ms) on a connect or a stalled read, exactly when MC has gone away mid-match. The core's task
// watchdog is also 5 s (CONFIG_ESP_TASK_WDT_TIMEOUT_S), which would reset a healthy locked Stick. So on
// lock the task watchdog is reconfigured to LOCKED_LOOP_WDT_MS (four times the socket's worst case)
// before the loop task subscribes, and on unlock the loop task leaves and the startup config comes back.
// The IDF has no getter for the running config and nothing in this sketch or the core changes it after
// startup, so "the existing config" is the sdkconfig's: the same idle-core mask and panic setting.
constexpr uint32_t LOCKED_LOOP_WDT_MS = 20000;
static esp_task_wdt_config_t taskWdtConfig(uint32_t timeout_ms) {
  esp_task_wdt_config_t c = {};
  c.timeout_ms = timeout_ms;
  c.idle_core_mask = 0;
#if defined(CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU0) && CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU0
  c.idle_core_mask |= 1u << 0;
#endif
#if defined(CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU1) && CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU1
  c.idle_core_mask |= 1u << 1;
#endif
#if defined(CONFIG_ESP_TASK_WDT_PANIC) && CONFIG_ESP_TASK_WDT_PANIC
  c.trigger_panic = true;
#else
  c.trigger_panic = false;
#endif
  return c;
}
bool loopWatchdogOn = false;
static void pmicWatchLoop(bool locked) {
  if (locked == loopWatchdogOn) return;
  if (locked) {
    esp_task_wdt_config_t c = taskWdtConfig(LOCKED_LOOP_WDT_MS);
    esp_err_t err = esp_task_wdt_reconfigure(&c);
    if (err != ESP_OK) Serial.printf("ERR task watchdog reconfigure to %lu ms: %d\n", (unsigned long)LOCKED_LOOP_WDT_MS, (int)err);
    enableLoopWDT();
  } else {
    disableLoopWDT();
    esp_task_wdt_config_t c = taskWdtConfig((uint32_t)CONFIG_ESP_TASK_WDT_TIMEOUT_S * 1000u);
    esp_err_t err = esp_task_wdt_reconfigure(&c);
    if (err != ESP_OK) Serial.printf("ERR task watchdog restore: %d\n", (int)err);
  }
  loopWatchdogOn = locked;
  Serial.printf("# loop watchdog %s\n", locked ? "ON, 20 s (match lock)" : "OFF (task watchdog back to its default)");
}

// ---- the typed floor: `MC <ws-url>` (persisted across reboots) -----------------------------------
struct WsAddress {
  bool valid = false;
  String host;
  uint16_t port = 80;
  String path = "/ws";
};

// Accepts "ws://host:port/path" or "host:port" (path defaults to /ws, port to 80). Bare enough for
// a typed console command; not a general URL parser.
static WsAddress mcParseWsUrl(String url) {
  WsAddress a;
  url.trim();
  if (url.startsWith("ws://")) url.remove(0, 5);
  int slash = url.indexOf('/');
  String hostPort = slash >= 0 ? url.substring(0, slash) : url;
  a.path = slash >= 0 ? url.substring(slash) : "/ws";
  int colon = hostPort.indexOf(':');
  if (colon < 0) return a;  // a port is mandatory: MC never lives on 80 in practice, and guessing hides a typo
  a.host = hostPort.substring(0, colon);
  a.port = (uint16_t)hostPort.substring(colon + 1).toInt();
  a.valid = a.host.length() > 0 && a.port > 0;
  return a;
}

// ---- module state --------------------------------------------------------------------------- //
StationLink link;
WebSocketsClient ws;
WsAddress pendingTypedMc;    // set by `MC <url>` or restored from Preferences
bool haveTypedMc = false;
WsAddress dialledMc;         // F642: the address of the dial in flight, saved as the last good MC on an ok welcome
uint32_t lastMdnsTryMs = 0;
uint32_t lastHeartbeatMs = 0;
uint32_t lastScanMs = 0;
bool wsWantOpen = false;     // true once we have picked an address and should be socket-connected
bool linkOff = false;         // explicit LINK OFF; only WIFI, MC or LINK RECONNECT clears it

// F391's lock snapshot on flash. WHEN to write or clear it is station_controller.h's (StationController,
// host-tested); these two only touch flash, and say false when the write or the clear did not happen.
static bool lockSnapshotWritten(uint32_t seconds, uint8_t game) {
  if (!mcPrefs.begin("brxmc", false)) return false;
  bool ok = nvsOk(nvs_put_u32(mcPrefs, nvsFails, "lock_s", seconds)) &&
            nvsOk(nvs_put_u8(mcPrefs, nvsFails, "lock_game", game));
  mcPrefs.end();
  if (!ok) Serial.println("ERR NVS lock snapshot write failed; retrying");
  return ok;
}

static bool lockSnapshotCleared() {
  if (!mcPrefs.begin("brxmc", false)) return false;
  bool ok = (!mcPrefs.isKey("lock_s") || mcPrefs.remove("lock_s")) &&
            (!mcPrefs.isKey("lock_game") || mcPrefs.remove("lock_game"));
  mcPrefs.end();
  if (!ok) { Serial.println("ERR NVS lock clear failed; retrying"); return false; }
  return true;
}
// Polish round 1: `status.live` must say whether the BLE advert is actually up, not merely that MC
// armed us -- an advert can fail to start (ERR advert start, m5sticks3.ino publishAdvert()) or a
// BRIDGE can withdraw it (no live beacon) while still fully ASSIGNED. The .ino calls mcSetLive()
// with its own `advertising` bool once per pollAdvert().
bool stationLive = false;
static void mcSetLive(bool live) { stationLive = live; }
uint32_t bootRandomPrefix = 0;  // set once in mcSetup(); the fixed half of every station_action id
uint32_t actionSeq = 0;         // the counter half; together they make every envelope id unique per send

// Polish round 1 (2026-09-24): a literal envelope id ("claim", "reset-btn") is the same id on every
// send, which is wrong on general principle even though MC does not check it today. One call site
// for both senders.
static String mcNextActionId() {
  char buf[16];
  snprintf(buf, sizeof buf, "%08lx%04x", (unsigned long)bootRandomPrefix, (unsigned)(actionSeq++ & 0xffff));
  return String(buf);
}

// The station's own advert-facing settings (kind/team/id/game come from `link.assignment()` once
// ASSIGNED; before that a Stick standing alone keeps whatever the existing `settings`/`point`
// bench mode already does -- see m5sticks3.ino's own ID/GAME/MODE commands, untouched by H8).

// ---- the shared BLE player scan (A56 claims + presence.h) ------------------------------------ //
// ONE passive scanner for every assigned kind that reads players (presence.h
// station_needs_player_scan): `control` and `respawn` all the time, `powerup` only while its item is
// available (exactly the old claim scan, so a pickup's radio behaviour and its awards are unchanged).
// It runs in 1 s windows every SCAN_PERIOD_MS. The BLE stack is NimBLE: the m5stack esp32 3.3.9 core's
// esp32s3 sdkconfig sets CONFIG_BT_NIMBLE_ENABLED=y (Bluedroid is not built), and the Arduino BLE
// library's BLEScan/BLEAdvertising sit on it. There a scan (GAP discovery) and the advert are separate
// procedures: publishAdvert() stops and starts only the advertiser, and a window starts and ends only
// the scanner. Their sharing of the one radio is the controller's; BENCH TO CONFIRM under Wi-Fi.
//
// The scan callback runs on the BLE host task, not loop(). It never reads the assignment
// (std::string) or touches the hill. It records ready claims under claimMux; loop() resolves them
// after a 100 ms tie window. Presence sightings go through a separate ring.
SightingRing<128> seenRing;  // presence.h; ~5 s of adverts from a dozen phones. Guarded by seenMux
portMUX_TYPE seenMux = portMUX_INITIALIZER_UNLOCKED;
portMUX_TYPE claimMux = portMUX_INITIALIZER_UNLOCKED;  // BLE callback writes; loop resolves after the tie window
volatile bool scanFeedsClaims = false;
volatile bool scanFeedsPresence = false;

// Stop callbacks before the loop changes ClaimGate's station identity or spawn. A callback that
// already holds claimMux finishes first; later callbacks see false until a new scan starts.
static bool mcPauseClaimFeed(bool discard = true) {
  portENTER_CRITICAL(&claimMux);
  const bool wasFeeding = scanFeedsClaims;
  scanFeedsClaims = false;
  if (discard) link.discard_claim_batch();
  portEXIT_CRITICAL(&claimMux);
  return wasFeeding;
}

static void mcResumeClaimFeed(bool wasFeeding) {
  if (!wasFeeding) return;
  portENTER_CRITICAL(&claimMux);
  scanFeedsClaims = true;
  portEXIT_CRITICAL(&claimMux);
}

static void seenPush(const Advert& a, int rssi, uint32_t seen_at) {
  portENTER_CRITICAL(&seenMux);
  seenRing.push(a, rssi, seen_at);
  portEXIT_CRITICAL(&seenMux);
}

static bool seenPop(Sighting& out) {
  portENTER_CRITICAL(&seenMux);
  bool got = seenRing.pop(out);
  portEXIT_CRITICAL(&seenMux);
  return got;
}

static void seenClear() {
  portENTER_CRITICAL(&seenMux);
  seenRing.clear();
  portEXIT_CRITICAL(&seenMux);
}

static uint32_t seenOverflow() {
  portENTER_CRITICAL(&seenMux);
  uint32_t n = seenRing.overflow();
  portEXIT_CRITICAL(&seenMux);
  return n;
}

class PlayerScanCallbacks : public BLEAdvertisedDeviceCallbacks {
 public:
  void onResult(BLEAdvertisedDevice advertisedDevice) override {
    if (!advertisedDevice.haveServiceUUID()) return;
    Advert a;
    String uuidStr = advertisedDevice.getServiceUUID().toString();  // BLEUUID::toString() -> Arduino String
    if (!decode_advert(std::string(uuidStr.c_str()), a)) return;
    if (a.role != contract::ADVERT_ROLE_PLAYER) return;
    const int rssi = advertisedDevice.getRSSI();
    if (scanFeedsPresence) seenPush(a, rssi, millis());
    if (!(a.state & (contract::ADVERT_PLAYER_STATE_CLAIMING | contract::ADVERT_PLAYER_STATE_CLAIM_READY))) return;
    portENTER_CRITICAL(&claimMux);
    // F658 (A86): the gate checks the scope (and the live bit while following) before the claim rule
    if (scanFeedsClaims) link.claims().observe_advert(a, rssi, millis());
    portEXIT_CRITICAL(&claimMux);
  }
};
PlayerScanCallbacks playerScanCallbacks;
bool playerScanConfigured = false;

// Set when something the operator should see changed: an MC frame, a self-spawn, a claim, a link change,
// a hill capture or a revive. The .ino reads and clears it, and treats it like a button press: repaint
// AND wake the backlight.
static volatile bool mcScreenWake = false;  // volatile: the scan callback sets it too

// The completion callback only clears scan results. Claim resolution and reporting run in mcLoop.
static void onPlayerScanComplete(BLEScanResults /*results*/) {
  BLEDevice::getScan()->clearResults();
}

static void mcPollClaimDecision(uint32_t now) {
  ClaimWinner w;
  portENTER_CRITICAL(&claimMux);
  if (link.claims().ready_due(now)) w = link.claims().resolve_batch();
  portEXIT_CRITICAL(&claimMux);
  if (!w.won) return;
  const bool awarded = link.award_claim(w, now);
  {
    portENTER_CRITICAL(&claimMux);
    scanFeedsClaims = false;
    link.discard_claim_batch();  // discard a later callback from this old spawn
    portEXIT_CRITICAL(&claimMux);
  }
  if (awarded) {
    mcScreenWake = true;
    Serial.printf("CLAIM station=%d taker=%u (queued for MC)\n", link.assignment().id, w.player_num);
  }
}

static void mcPollPlayerScan(uint32_t now) {
  // Polish round 1 (CRITICAL): gated on the PERSISTED assignment, never link state -- see
  // `has_powerup_assignment()`'s own comment in station_link.h. A MUSTER station scans with Wi-Fi down.
  const StationAssignment& a = link.assignment();
  if (!a.present) return;
  // Review round 2 (LOW): also gated on !powerup_ended(), so a Stick stops scanning for claims once
  // MATCH OVER has frozen the schedule, matching the advert (m5sticks3.ino's powerup_advert_view).
  const bool powerupAvailable =
      link.has_powerup_assignment() && !link.powerup_ended() && link.powerup().available();
  if (!station_needs_player_scan(a.kind, powerupAvailable)) return;
  if (now - lastScanMs < SCAN_PERIOD_MS) return;
  BLEScan* scan = BLEDevice::getScan();
  // A running scan must finish before another starts. `lastScanMs` advances only when a window
  // opens, so a busy scanner retries on the next loop without missing a whole period.
  if (scan->isScanning()) return;
  lastScanMs = now;
  if (!playerScanConfigured) {
    scan->setAdvertisedDeviceCallbacks(&playerScanCallbacks, /*wantDuplicates=*/true);
    scan->setActiveScan(false);  // passive: we only read the advert, never need a scan response
    scan->setInterval(SCAN_INTERVAL_UNITS);
    playerScanConfigured = true;
  }
  scan->setWindow(scan_window_units(link.assignment().kind));  // per kind: heavy for a hill only
  portENTER_CRITICAL(&claimMux);
  scanFeedsClaims = link.has_powerup_assignment();
  portEXIT_CRITICAL(&claimMux);
  // F658: a powerup feeds presence too, so its follower hears the players' live game
  scanFeedsPresence = link.has_control_assignment() || link.has_powerup_assignment() ||
                      (REVIVE_FEEDBACK_ENABLED && link.has_respawn_assignment());
  scan->start(SCAN_WINDOW_S, onPlayerScanComplete, false);
}

// ---- the Bluetooth hill and the respawn count (presence.h), one STATION_TICK_MS step ------------- //
// utility.js tick() on a phone station, on the Stick: drain the sightings into Presence, tick it,
// then run the assigned kind's rule (StationLink::tick_players). Gated on the persisted assignment
// like the scan, so a MUSTER hill keeps converting with Wi-Fi down.
PlayerPresence presence;
TickController tickController;
// An S57 capture word the .ino owes the field (it owns the IR transmitter): the new owner's tid, or -1.
int pendingCaptureTeam = -1;

static void mcApplyTickIntents(const TickIntents& intents) {
  for (const TickIntent& intent : intents) {
    switch (intent.kind) {
      case TickIntentKind::SAVE_HILL: mcWriteSavedHill(); break;
      case TickIntentKind::SAVE_CLOCK: mcWriteSavedClock(); break;
      case TickIntentKind::SAVE_RING: mcWriteSavedRing(link); break;   // F658
      case TickIntentKind::SAVE_PU_FOLLOW: mcWriteSavedPuFollow(link); break;   // F658
      case TickIntentKind::QUEUE_CAPTURE: pendingCaptureTeam = intent.value; break;
      case TickIntentKind::WAKE_SCREEN: mcScreenWake = true; break;
      case TickIntentKind::REVIVE_FLASH: reviveFlashUntilMs = millis() + REVIVE_FLASH_MS; break;
      case TickIntentKind::SERIAL_PRINTF: Serial.printf("%s", intent.text.c_str()); break;
      case TickIntentKind::SERIAL_PRINTLN: Serial.println(intent.text.c_str()); break;
      default: break;  // the .ino applies the radio and display intents
    }
  }
}

static void mcTickPlayers(uint32_t now) {
  const PlayerAdmission admission = tickController.begin_players(link, presence, now);
  if (!admission.due) return;
  for (const TickIntent& intent : admission.intents) {
    if (intent.kind == TickIntentKind::CLEAR_SIGHTINGS) seenClear();
    else if (intent.kind == TickIntentKind::CLEAR_PRESENCE) presence.clear();
  }
  Sighting sp;
  // P-L2 now lives in the controller: `(int32_t)(sp.seen_at - now) > 0 ? now : sp.seen_at`
  // is the timestamp passed to `presence.observe(sp.advert, sp.rssi, at)`.
  while (seenPop(sp)) tickController.observe_player(link, presence, now, sp);
  mcApplyTickIntents(tickController.finish_players(link, presence, savedHill, savedClock,
                                                    savedConfig.session_id(), now));
  // F658 review round 1: the powerup follower's claim rule reaches the gate under claimMux (the BLE callback reads it)
  portENTER_CRITICAL(&claimMux);
  link.apply_claim_follow();
  portEXIT_CRITICAL(&claimMux);
}

// ---- WebSocket event handling ------------------------------------------------------------------
McClock mcClock;  // wall-clock `t` for every frame this Stick sends (station_link.h)
static const uint32_t WIFI_KICK_MS = 10000;  // at most one WiFi.begin retry per 10 s while joining
static uint32_t lastWifiKickMs = 0;
static const uint32_t WIFI_SCAN_LIMIT_MS = 15000;  // an async scan normally takes 2 to 4 s
static bool wifiScanRunning = false;
static uint32_t wifiScanStartMs = 0;
static std::vector<std::string> wifiTried;  // the joins of this cycle that have not held; emptied once Wi-Fi is up (wifi_pick)

// An operator command (WIFI, WIFI FORGET, WIFI CLEAR) overrules a scan in flight: its result must not join.
static void mcCancelWifiScan() {
  if (!wifiScanRunning) return;
  wifiScanRunning = false;
  WiFi.scanDelete();     // first: it clears the core's scanning bit, so the stop's scan-done event frees nothing
  esp_wifi_scan_stop();
}

// Join one saved network, and use its own last good MC (F642, per network).
// The 10 s kick restarts here, so it cannot abort a join that has only just begun.
static void mcBeginNetwork(const WifiNetwork& n) {
  if (wifiSsid != n.ssid.c_str()) {
    // Another LAN: the socket's own redial must not chase the old network's MC (each try can block the loop).
    ws.disconnect();
    wsWantOpen = false;
  }
  wifiSsid = n.ssid.c_str();
  bool known = false;
  for (const std::string& t : wifiTried) known = known || t == n.ssid;
  if (!known) wifiTried.push_back(n.ssid);
  lastWifiKickMs = millis();
  mcDisc.set_last_good(n.mc_last);
  WiFi.begin(n.ssid.c_str(), n.pass.c_str());
}

// Start a join. One saved network: join it at once, as a one-network Stick always did. More: scan first
// (async, so the BLE loop keeps running), and mcPollWifiScan joins the strongest visible one.
static void mcStartJoin(uint32_t now) {
  if (wifiNets.empty() || wifiScanRunning) return;
  if (wifiNets.count() == 1) {
    mcBeginNetwork(wifiNets.all()[0]);
    return;
  }
  WiFi.disconnect();  // the driver refuses a scan while a connect is in progress
  if (WiFi.scanNetworks(true) == WIFI_SCAN_FAILED) {
    Serial.println("WIFI scan failed to start; trying the next saved network");
    mcBeginNetwork(wifiNets.all()[wifi_pick(wifiNets, {}, wifiTried)]);
    return;
  }
  wifiScanRunning = true;
  wifiScanStartMs = now;
}

// A finished scan picks the network (wifi_pick: the strongest visible saved one not yet tried this cycle). A join
// is no longer wanted (LINK OFF, a MUSTER drop, Wi-Fi up, the list cleared): drop the result and join nothing.
static void mcPollWifiScan(uint32_t now, bool joinWanted) {
  if (!wifiScanRunning) return;
  const int16_t n = WiFi.scanComplete();
  const bool late = now - wifiScanStartMs >= WIFI_SCAN_LIMIT_MS;
  if (n == WIFI_SCAN_RUNNING && !late) return;
  wifiScanRunning = false;
  std::vector<WifiSeen> seen;
  for (int16_t i = 0; i < n; ++i) seen.push_back(WifiSeen{WiFi.SSID(i).c_str(), (int)WiFi.RSSI(i)});
  WiFi.scanDelete();
  if (n == WIFI_SCAN_RUNNING) esp_wifi_scan_stop();  // late: give up on it (after scanDelete, as in mcCancelWifiScan)
  if (!joinWanted || wifiNets.empty()) return;
  const int pick = wifi_pick(wifiNets, seen, wifiTried);
  int visible = 0;
  for (const WifiNetwork& w : wifiNets.all())
    for (const WifiSeen& s : seen)
      if (s.ssid == w.ssid) { ++visible; break; }
  Serial.printf("WIFI scan: %d of %u saved networks visible%s; joining %s\n", visible, (unsigned)wifiNets.count(),
                n < 0 ? " (scan failed)" : "", wifiNets.all()[pick].ssid.c_str());
  mcBeginNetwork(wifiNets.all()[pick]);
}

static void mcSendHello() {
  String body = String(build_hello_body(link.identity(), 0).c_str());
  char envId[13];
  snprintf(envId, sizeof envId, "%08lx%02x", (unsigned long)millis(), (unsigned)esp_random() & 0xff);
  String env = String(make_envelope("hello", body.c_str(), envId, mcClock.epoch(millis())).c_str());
  ws.sendTXT(env);
  link.ws_open_hello_sent();
}

// The MUSTER drop's radio action. WHEN is station_link.h's decision (take_muster_drop, host-tested);
// this only performs it, from mcHandleFrame or mcLoop.
static void mcStopMdns();  // below, beside the mDNS search
static void mcPerformMusterDrop() {
  Serial.println("MUSTER: dropping the Wi-Fi association for the match (LINK RECONNECT to rejoin)");
  mcCancelWifiScan();
  ws.disconnect();
  WiFi.disconnect();
  wsWantOpen = false;
  link.wifi_down();
  mcStopMdns();
}

// F642: MC's welcome said ok. Remember a LAN address (private IPv4 ws:// only, never the typed URL) for next time.
static void mcOnWelcomed() {
  const std::string url = mcDisc.welcomed(mc_ws_url(dialledMc.host.c_str(), dialledMc.port, dialledMc.path.c_str()),
                                          savedMcUrl.c_str());
  if (url.empty() || !wifiNets.set_last_good(wifiSsid.c_str(), url)) return;
  // The last good MC is this network's own: the field router's MC is not the home LAN's.
  const bool saved = mcWriteWifiNets();  // on a failed write the list still holds it for this boot
  mcDisc.set_last_good(url);
  if (saved) Serial.printf("MC last good saved for %s: %s\n", wifiSsid.c_str(), url.c_str());
}

// ARCH-4: the controller's effects, applied to real Preferences, the claim scan, the socket and the screen.
// Each saved-state call is one of the mc* functions above, unchanged; the controller decides which and when.
class GlueEffects final : public StationEffects {
 public:
  void write_config(const std::string& body, const std::string& sid) override { mcWriteSavedConfig(body, sid); }
  void erase_config() override { mcEraseSavedConfig(); }
  void erase_hill() override { mcEraseSavedHill(); }
  void erase_clock() override { mcEraseSavedClock(); }
  bool write_lock(uint32_t seconds, uint8_t game) override { return lockSnapshotWritten(seconds, game); }
  bool clear_lock() override { return lockSnapshotCleared(); }
  void save_node_key(const std::string& key) override { mcSaveNodeKey(key.c_str()); }
  void save_range_if_changed() override { mcSaveRangeIfChanged(link); }
  bool pause_claim_feed(bool discard) override { return mcPauseClaimFeed(discard); }
  void resume_claim_feed(bool was_feeding) override { mcResumeClaimFeed(was_feeding); }
  void muster_drop() override { mcPerformMusterDrop(); }
  void dial_succeeded() override { mcOnWelcomed(); }
  void wake_screen() override { mcScreenWake = true; }
  void log(const std::string& text) override { Serial.print(text.c_str()); }
};
GlueEffects glueEffects;

// Clear the saved match lock now (a failure is retried from mcLoop). Also the A+B force restart's
// precondition (m5sticks3.ino): true only once the lock is really gone from flash.
static bool mcClearSavedLock() { return station.clear_lock(glueEffects); }

static void mcHandleFrame(const String& text) {
  bool ok = false;
  json::Value env = json::parse(std::string(text.c_str()), &ok);
  if (!ok || !env.is_object()) return;
  mcClock.observe(env.get("t").as_int64(0), millis());  // borrow MC's wall clock for our own `t`
  station.on_message(link, env.get("kind").as_string(), env.get("body"), millis(), glueEffects);
}

static void mcWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      Serial.println("WS connected; sending hello");
      mcSendHello();
      break;
    case WStype_DISCONNECTED: {
      Serial.println("WS disconnected");
      // F642: a dial that ended before a welcome stops here, so the library does not redial the dead host (each try
      // can block loop() for its 5 s TCP timeout); the cycle picks the next address. A drop after a welcome keeps
      // the library's own retry.
      if (mcDisc.dialling()) wsWantOpen = false;
      mcDisc.dial_failed(millis());  // a no-op once the dial deadline already failed it
      link.ws_closed();
      // Polish round 1: drive the library's own retry cadence from station_link.h's Backoff
      // (base 500 ms, x2, cap 10 s, +-20% jitter, tested in test_link.cpp) instead of leaving it at
      // the library's fixed default -- `apply_welcome()` resets the counter back to attempt 0 on a
      // successful reconnect, so a flaky link backs off and a healthy one recovers at the base rate.
      float rand01 = (float)esp_random() / 4294967295.0f;  // esp_random()'s full uint32_t range
      ws.setReconnectInterval(link.backoff().next(rand01));
      break;
    }
    case WStype_TEXT:
      mcHandleFrame(String((char*)payload, length));
      break;
    default:
      break;
  }
}

// ---- mDNS discovery (non-blocking) ------------------------------------------------------------ //
// Polish round 1 (HIGH): `MDNS.queryService` blocks loop() for its whole 3 s query, every retry, which
// stalled the hill's 250 ms tick (its conversion clamps to 1 s a step, so the point ran slow) and could
// overflow the sighting ring. The ESP-IDF mdns component in this core (m5stack esp32 3.3.9) has an async
// query: start it, poll it with a 0 ms timeout each loop(), read the result when it is done. Same PTR
// query and the same result reading as ESPmDNS's queryService/address/port/txt, so discovery for a fresh
// Stick is unchanged. mdns_init() (via MDNS.begin) was never called before, and a query needs it.
bool mdnsStarted = false;
mdns_search_once_t* mdnsSearch = nullptr;

static bool mcReadMdnsResult(mdns_result_t* r, WsAddress& out) {
  for (; r; r = r->next) {
    if (!r->port) continue;
    for (mdns_ip_addr_t* ip = r->addr; ip; ip = ip->next) {
      if (ip->addr.type != MDNS_IP_PROTOCOL_V4) continue;
      out.host = IPAddress(ip->addr.u_addr.ip4.addr).toString();
      out.port = r->port;
      out.path = "/ws";
      for (size_t i = 0; i < r->txt_count; i++) {
        if (r->txt[i].key && r->txt[i].value && strcmp(r->txt[i].key, "ws_path") == 0 && r->txt[i].value[0]) {
          out.path = r->txt[i].value;
        }
      }
      out.valid = true;
      return true;
    }
  }
  return false;
}

// A search left running when the link leaves LOOKING_FOR_MC (a typed address, a Wi-Fi drop) must not
// answer the NEXT search with an old address (§5g.3: a reconnect never dials a cached address).
static void mcCancelMdns() {
  if (mdnsSearch) { mdns_query_async_delete(mdnsSearch); mdnsSearch = nullptr; }
}
// Wi-Fi went down: stop mDNS as well, so the next association re-begins it on the new interface
// (LINK OFF turns the station interface off in core 3.x).
static void mcStopMdns() {
  mcCancelMdns();
  if (mdnsStarted) { MDNS.end(); mdnsStarted = false; }
}

// Call every loop() while LOOKING_FOR_MC. Never waits: true once a query has answered with an address.
static bool mcPollMdns(uint32_t now, WsAddress& out) {
  if (!mdnsSearch) {
    if (now - lastMdnsTryMs < MDNS_RETRY_MS) return false;
    lastMdnsTryMs = now;
    if (!mdnsStarted) mdnsStarted = MDNS.begin(link.identity().node_id.c_str());
    if (!mdnsStarted) return false;
    mdnsSearch = mdns_query_async_new(nullptr, "_openbrx", "_tcp", MDNS_TYPE_PTR, 3000, 4, nullptr);
    return false;
  }
  mdns_result_t* results = nullptr;
  if (!mdns_query_async_get_results(mdnsSearch, 0, &results, nullptr)) return false;  // still asking
  mdns_query_async_delete(mdnsSearch);
  mdnsSearch = nullptr;
  bool found = mcReadMdnsResult(results, out);
  if (results) mdns_query_results_free(results);
  return found;
}

// ---- F642: the subnet scan's sockets (the policy, order and pacing are mc_discovery.h's) ------------ //
// A probe is a non-blocking TCP connect to port 8766 that sends nothing; loop() never waits on one.
int scanFds[MC_SCAN_POOL] = {-1, -1, -1, -1};

static uint32_t mcIpU32(const IPAddress& a) {
  return (uint32_t)a[0] << 24 | (uint32_t)a[1] << 16 | (uint32_t)a[2] << 8 | (uint32_t)a[3];
}

static void mcScanCloseAll() {
  for (int& fd : scanFds) {
    if (fd >= 0) { close(fd); fd = -1; }
  }
}

static void mcScanStartProbe(unsigned slot, uint32_t ip) {
  int fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (fd < 0) { mcDisc.scan().probe_done(slot, false); return; }
  const int flags = fcntl(fd, F_GETFL, 0);
  if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {  // a blocking connect would stall loop()
    close(fd);
    mcDisc.scan().probe_done(slot, false);
    return;
  }
  sockaddr_in sa = {};
  sa.sin_family = AF_INET;
  sa.sin_port = htons(MC_SCAN_PORT);
  sa.sin_addr.s_addr = htonl(ip);
  const int r = connect(fd, (sockaddr*)&sa, sizeof sa);
  if (r == 0 || errno != EINPROGRESS) {
    close(fd);
    mcDisc.scan().probe_done(slot, r == 0);
    return;
  }
  scanFds[slot] = fd;
}

// 1: the host accepted; 0: refused or failed; -1: still connecting. A zero timeout: never waits.
static int mcScanProbeResult(int fd) {
  fd_set w, e;
  FD_ZERO(&w);
  FD_ZERO(&e);
  FD_SET(fd, &w);
  FD_SET(fd, &e);
  timeval tv = {0, 0};
  const int n = select(fd + 1, nullptr, &w, &e, &tv);
  if (n == 0) return -1;
  if (n < 0) return 0;
  int err = 0;
  socklen_t len = sizeof err;
  if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &len) < 0) return 0;
  return err == 0 ? 1 : 0;
}

// Call every loop() while the cycle says SCAN. True with `out` set once a host accepted the TCP connect.
static bool mcPollScan(uint32_t now, WsAddress& out) {
  McScan& s = mcDisc.scan();
  uint32_t ip = 0;
  for (unsigned i = 0; i < MC_SCAN_POOL && !s.candidate(ip); i++) {
    if (scanFds[i] < 0) continue;
    const int r = mcScanProbeResult(scanFds[i]);
    if (r < 0 && !s.probe_timed_out(i, now)) continue;
    close(scanFds[i]);
    scanFds[i] = -1;
    s.probe_done(i, r == 1);
  }
  unsigned slot = 0;
  uint32_t next = 0;
  while (!s.candidate(ip) && s.next_probe(now, slot, next)) mcScanStartProbe(slot, next);
  if (!s.candidate(ip)) return false;
  mcScanCloseAll();  // the policy dropped the other probes; they run again if this dial fails
  out.host = ipv4_string(ip).c_str();
  out.port = MC_SCAN_PORT;
  out.path = "/ws";
  out.valid = true;
  return true;
}

// ---- the main poll, called every loop() with the current millis() ------------------------------
static void mcLoop(uint32_t now) {
  // The station's own play runs FIRST, before any Wi-Fi or WebSocket handling, because MUSTER keeps Wi-Fi down for
  // the whole match: SELF-SPAWN, the player scan and the hill/revive tick are gated on the PERSISTED
  // assignment (`has_*_assignment()`), never on link state. (Polish round 3: they used to sit after the `!wifiUp` early
  // return below, so a muster station never spawned or awarded during play.)
  if (link.has_powerup_assignment()) {
    if (link.tick_powerup(now)) mcScreenWake = true;  // a SELF-SPAWN: the item is back
  }
  mcPollPlayerScan(now);  // every kind that reads players; itself gated on the persisted assignment
  mcPollClaimDecision(now);
  mcTickPlayers(now);
  // A58: the match lock counts down on millis() whatever the link is doing (MUSTER is off Wi-Fi for
  // the whole match) and auto-unlocks at zero. The PMIC follows the lock on every edge: a start, a
  // replacement by a later config, lock_s 0, a release, or the countdown running out.
  station.tick_lock(link, now, glueEffects);  // the countdown running out, a clear still owed, the snapshot refresh
  if (link.automatic_rejoin_due(now, linkOff)) {
    link.clear_dropped_for_match();
    Serial.println("MUSTER: match deadline or lock expired; rejoining MC");
  }
  const bool wantPmicLock = link.lock().locked(now);
  pmicSync(wantPmicLock, now);  // retries every second until the PMIC reads back what we want
  pmicWatchLoop(wantPmicLock);
  // Wi-Fi association.
  bool wifiUp = WiFi.status() == WL_CONNECTED;
  if (wifiUp && link.state() == LinkState::JOINING_WIFI) link.wifi_up();
  if (wifiUp) wifiTried.clear();  // the join held: a later loss starts a fresh cycle at the strongest network
  if (!wifiUp && link.state() != LinkState::NOT_CONFIGURED && link.state() != LinkState::JOINING_WIFI) {
    link.wifi_down();
    mcStopMdns();
  }
  // A deferred MUSTER drop whose 2 s ran out with no station_update (review round 1), or a powerup's
  // offline wait (F374). After the Wi-Fi refresh above, so a Wi-Fi that just came back is not read as lost;
  // then return, since `wifiUp` is stale once the radio is dropped (the next loop reads it again).
  if (link.take_muster_drop(now)) {
    mcPerformMusterDrop();
    mcScreenWake = true;
    return;
  }
  if (link.dropped_for_match() && !link.muster_drop_pending()) {
    ws.disconnect();
    wsWantOpen = false;
    haveTypedMc = false;
  }
  // Any link state change (Wi-Fi lost, MC found, joined, closed) is an event the operator should see.
  static LinkState lastLinkState = link.state();
  if (link.state() != lastLinkState) { lastLinkState = link.state(); mcScreenWake = true; }
  if (link.state() != LinkState::LOOKING_FOR_MC) mcCancelMdns();  // no stale answer for the next search
  // F642: every source honours LINK OFF and the MUSTER drop. Leaving LOOKING_FOR_MC for any reason but a
  // dial of our own (the scan pauses for its candidate) also ends the scan.
  const bool dialAllowed = mc_dial_allowed(wifiUp, link.radio_down_for_match(), linkOff);
  if (!dialAllowed || (link.state() != LinkState::LOOKING_FOR_MC && !mcDisc.dialling())) {
    mcDisc.halt();
    mcScanCloseAll();
  }
  // A scan in flight joins only while a join is still wanted (the same gate as the kick below).
  const bool joinWanted = !wifiUp && !linkOff && !link.radio_down_for_match() && link.state() == LinkState::JOINING_WIFI;
  mcPollWifiScan(now, joinWanted);
  if (!wifiUp) {
    // Polish round 2 (CRITICAL): a deliberate MUSTER drop must STAY dropped. Without this guard the
    // very next tick's kick re-associated Wi-Fi immediately, undoing the drop `mcHandleFrame` just
    // performed -- the whole point of MUSTER. A local deadline or operator action clears it. A drop that is
    // latched but not yet taken (F374: a powerup waiting for START) still rejoins.
    if (joinWanted && !wifiNets.empty() && !wifiScanRunning && WiFi.status() != WL_IDLE_STATUS &&
        now - lastWifiKickMs >= WIFI_KICK_MS) {
      // Not cheap: while the driver is still connecting, each call is refused ("sta is connecting,
      // cannot set config") and logged, hundreds of times a second (bench 2026-09-24). Kick at most
      // once per WIFI_KICK_MS.
      // With more than one network saved, each kick scans again, so a lost network falls back to another one.
      lastWifiKickMs = now;
      mcStartJoin(now);
    }
    return;
  }

  // F642: a dial with no ok welcome by its deadline has failed. A refused TCP connect already ends a dial (the
  // library's DISCONNECTED on the next ws.loop()); this catches a host that accepts TCP but never welcomes.
  if (mcDisc.dial_timed_out(now)) {
    Serial.printf("MC dial timed out (%s %s:%u)\n", mc_source_name(mcDisc.dial_source()), dialledMc.host.c_str(),
                  dialledMc.port);
    mcDisc.dial_failed(now);
    ws.disconnect();
    wsWantOpen = false;
    link.ws_closed();
  }

  // Address discovery (F642, mc_discovery.h): typed, last good, mDNS, then a scan of the Stick's own /24.
  if (link.state() == LinkState::LOOKING_FOR_MC && dialAllowed) {
    const bool typedUsable = haveTypedMc || saved_mc_url_usable(savedMcUrl.c_str());
    const McStep step = mcDisc.poll(now, typedUsable, mcIpU32(WiFi.localIP()), mcIpU32(WiFi.subnetMask()),
                                    link.in_live_play(now));
    if (step != McStep::BROWSE_MDNS) mcCancelMdns();
    if (step != McStep::SCAN) mcScanCloseAll();
    WsAddress target;
    McSource src = McSource::NONE;
    if (step == McStep::DIAL_TYPED) {
      target = haveTypedMc ? pendingTypedMc : mcParseWsUrl(savedMcUrl);
      haveTypedMc = false;
      src = McSource::TYPED;
    } else if (step == McStep::DIAL_LAST_GOOD) {
      target = mcParseWsUrl(String(mcDisc.last_good().c_str()));
      src = McSource::LAST_GOOD;
    } else if (step == McStep::BROWSE_MDNS) {
      if (mcPollMdns(now, target)) src = McSource::MDNS;
    } else if (step == McStep::SCAN) {
      if (mcPollScan(now, target)) src = McSource::SCAN;
    }
    if (src != McSource::NONE && target.valid) {
      // begin() drops the library's last WiFiClient without deleting it; disconnect() cleans it up first. Its
      // DISCONNECTED event, if any, finds no dial in flight and the link already LOOKING_FOR_MC.
      ws.disconnect();
      link.mc_address_known();
      mcDisc.dial_started(src, now);
      dialledMc = target;
      Serial.printf("MC dial %s %s:%u%s\n", mc_source_name(src), target.host.c_str(), target.port, target.path.c_str());
      ws.begin(target.host.c_str(), target.port, target.path.c_str());
      wsWantOpen = true;
    } else if (src != McSource::NONE) {
      // An address that does not parse counts as a failed dial, so the cycle moves on.
      mcDisc.dial_started(src, now);
      mcDisc.dial_failed(now);
    }
  }

  if (wsWantOpen && mc_dial_allowed(wifiUp, link.radio_down_for_match(), linkOff)) ws.loop();

  // A `held` reconnect after a drop needs nothing extra here: `ws_closed()` already put the link
  // back at LOOKING_FOR_MC, and the discovery block above re-dials as soon as an address is found
  // again, starting a fresh F642 cycle.

  // Heartbeat while connected (welcomed or armed).
  bool connected = (link.state() == LinkState::WELCOMED || link.state() == LinkState::ASSIGNED) &&
                   ws.isConnected();
  if (connected && now - lastHeartbeatMs >= static_cast<uint32_t>(contract::STATUS_HEARTBEAT_MS)) {
    lastHeartbeatMs = now;
    // The real BLE advert state, not merely "MC armed us" (polish round 1); the rest is the link's.
    StatusFields f = fill_status(link, now, stationLive, bootCount, nvsFails.count);
    f.battery_pct = batteryGauge.pct();  // -1 (unknown) sends no `battery` key
    String body = String(build_status_body(f).c_str());
    char envId[13];
    snprintf(envId, sizeof envId, "%08lx%02x", (unsigned long)now, (unsigned)esp_random() & 0xff);
    String env = String(make_envelope("status", body.c_str(), envId, mcClock.epoch(now)).c_str());
    ws.sendTXT(env);
  }

  // Polish round 2 (HIGH): the ONLY place a queued CLAIM report is ever sent -- never from the BLE
  // scan callback that enqueued it. Drained while MC has
  // welcomed this socket and the clock is synced (action_flush_allowed, station_ui.h), left queued otherwise (bounded, station_link.h's PendingActionQueue). `ACTIONS` gates
  // `maybe_build_taken_action` itself, so a report is simply dropped, never built, while it is off.
  if (action_flush_allowed(ws.isConnected(), link.state(), mcClock.synced)) {  // welcomed, clock synced (M3)
    // F453: a sent report stays queued until MC's `action_ack` names its envelope id, and a resend keeps that
    // id (flush_pending_actions, station_ui.h). The queue is bounded; an overflow is counted into the status heartbeat.
    flush_pending_actions(link, now, mcClock.offset_ms, [&]() { return std::string(mcNextActionId().c_str()); },
                          [&](const std::string& body, const std::string& id) {
      std::string env = make_envelope("station_action", body, id.c_str(), mcClock.epoch(now));
      String envArduino(env.c_str());
      return ws.sendTXT(envArduino);
    });
  }

}

// ---- serial commands: WIFI / MC / LINK ---------------------------------------------------------
// Returns true when `line` was one of ours (the .ino falls through to its own handleLine otherwise).
static bool mcHandleLine(const String& lineIn) {
  String line = lineIn;
  line.trim();
  if (line == "WIFI CLEAR") {
    mcCancelWifiScan();
    wifiNets.clear();
    const bool saved = mcWriteWifiNets();  // an empty list ("w1|"), and no one-network keys
    mcPrefs.begin("brxmc", false);
    mcPrefs.remove("mc_url");
    mcPrefs.end();
    mcDisc.set_last_good("");
    wifiSsid = ""; savedMcUrl = "";
    ws.disconnect(); WiFi.disconnect(true); wsWantOpen = false; haveTypedMc = false; linkOff = true;
    link.wifi_cleared();
    Serial.println(saved ? "WIFI every saved network and the typed MC address cleared"
                         : "WIFI CLEAR: networks cleared for now, but the write failed (see the ERR lines)");
    return true;
  }
  if (line == "WIFI LIST") {
    // The names only: a password never leaves the Stick.
    Serial.printf("WIFI LIST %u of %u saved, newest first\n", (unsigned)wifiNets.count(), (unsigned)WIFI_MAX_NETWORKS);
    for (const WifiNetwork& w : wifiNets.all()) {
      const bool joined = WiFi.status() == WL_CONNECTED && wifiSsid == w.ssid.c_str();
      Serial.printf("WIFI  %s%s%s\n", w.ssid.c_str(), joined ? " (joined)" : "", w.mc_last.empty() ? "" : " (last good MC saved)");
    }
    return true;
  }
  if (line == "WIFI FORGET") {
    Serial.println("ERR WIFI FORGET <ssid> (WIFI LIST names the saved networks)");
    return true;
  }
  if (line.startsWith("WIFI FORGET ")) {
    const String ssid = line.substring(12);
    if (!wifiNets.forget(ssid.c_str())) {
      Serial.printf("ERR WIFI FORGET: no saved network %s (WIFI LIST names them)\n", ssid.c_str());
      return true;
    }
    mcWriteWifiNets();
    if (wifiNets.empty() || wifiSsid == ssid) mcCancelWifiScan();
    if (wifiNets.empty()) {
      // The last one: as WIFI CLEAR, but the typed MC address stays.
      mcDisc.set_last_good("");
      wifiSsid = "";
      ws.disconnect(); WiFi.disconnect(true); wsWantOpen = false; linkOff = true;
      link.wifi_cleared();
    } else if (wifiSsid == ssid) {
      // The network in use: leave it now. The loop sees Wi-Fi down and joins another saved one at once.
      ws.disconnect(); WiFi.disconnect(); wsWantOpen = false;
      mcDisc.set_last_good("");
      wifiSsid = "";  // until the next join: a late welcome must not save this LAN's MC under another network
      lastWifiKickMs = millis() - WIFI_KICK_MS;
    }
    Serial.printf("WIFI FORGET %s (%u saved)\n", ssid.c_str(), (unsigned)wifiNets.count());
    return true;
  }
  if (line.startsWith("WIFI ")) {
    int sp = line.indexOf(' ', 5);
    String ssid = sp > 0 ? line.substring(5, sp) : line.substring(5);
    String pass = sp > 0 ? line.substring(sp + 1) : "";
    if (!mcSaveWifi(ssid, pass)) return true;
    mcCancelWifiScan();
    wifiTried.clear();  // a new cycle: every saved network gets a turn after the one just typed
    linkOff = false;
    link.wifi_configured();
    mcBeginNetwork(wifiNets.all()[0]);  // the network just typed, at once
    Serial.printf("WIFI %s (joining; %u saved)\n", ssid.c_str(), (unsigned)wifiNets.count());
    return true;
  }
  if (line.startsWith("MC ")) {
    if (!saved_mc_url_usable(std::string(line.substring(3).c_str()))) {
      Serial.println("ERR MC ws://host:port/path (max 192 characters)"); return true;
    }
    WsAddress a = mcParseWsUrl(line.substring(3));
    if (!a.valid) { Serial.println("ERR MC ws://host:port/path"); return true; }
    pendingTypedMc = a;
    linkOff = false;
    haveTypedMc = true;
    mcSaveTypedMcUrl(line.substring(3));
    ws.disconnect();
    wsWantOpen = false;
    link.ws_closed();
    Serial.printf("MC %s:%u%s (typed and saved)\n", a.host.c_str(), a.port, a.path.c_str());
    return true;
  }
  if (line == "LINK MUSTER" || line == "LINK HELD") {
    AssocMode m = line == "LINK HELD" ? AssocMode::HELD : AssocMode::MUSTER;
    link.set_mode(m);
    mcSaveAssoc(m);
    Serial.printf("LINK %s\n", m == AssocMode::HELD ? "HELD" : "MUSTER");
    return true;
  }
  if (line == "LINK OFF") {
    mcCancelWifiScan();
    ws.disconnect();
    WiFi.disconnect(true);
    wsWantOpen = false;
    haveTypedMc = false;
    linkOff = true;
    Serial.println("LINK OFF");
    return true;
  }
  if (line == "LINK RECONNECT") {
    // Polish round 2: the documented operator action that clears a MUSTER drop's latch (§5g.4) --
    // "bring the Stick back to the table between matches". Without this the station can never
    // receive the NEXT muster's station_config at all: it has no other way back onto Wi-Fi.
    link.clear_dropped_for_match();
    linkOff = false;
    Serial.println("LINK RECONNECT (will rejoin Wi-Fi)");
    return true;
  }
  if (line == "ACTIONS ON" || line == "ACTIONS OFF") {
    bool on = line == "ACTIONS ON";
    actionsEnabled = on;
    link.set_actions_enabled(on);
    mcSaveActionsEnabled(on);
    Serial.printf("ACTIONS %s\n", on ? "ON" : "OFF");
    return true;
  }
  return false;
}

// ---- the RESET button's report (station_action; proposed, not final -- see station_ui.h) ---------
// Sends best-effort, applies nothing locally: the station only changes once MC answers (a
// `station_update` for a powerup). Returns false when there is nowhere to send it (no MC link, or
// ACTIONS is off), which the caller turns into "RESET NEEDS MISSION CONTROL" on the screen -- with
// ACTIONS off that is the honest answer too: this Stick is not telling MC anything either way.
static bool mcSendResetAction() {
  std::string body = maybe_build_reset_action(link, mcClock.epoch(millis()));
  if (body.empty() || !ws.isConnected()) return false;
  std::string env = make_envelope("station_action", body, mcNextActionId().c_str(), mcClock.epoch(millis()));
  String envArduino(env.c_str());
  return ws.sendTXT(envArduino);
}

// ---- setup ------------------------------------------------------------------------------------- //
static void mcSetup() {
  mcLoadPrefs(link);
  mcCountBoot();                   // A58
  mcLoadSavedHill();               // before the restore, which may bring the hill back held
  mcLoadSavedClock();              // A68 review: ...and resume a duration hill's whistle
  mcRestoreSavedConfig(link);      // restart survival: before WiFi.begin, so the station plays at once
  if (saved_mc_url_usable(savedMcUrl.c_str())) {
    pendingTypedMc = mcParseWsUrl(savedMcUrl);
    haveTypedMc = pendingTypedMc.valid;
  }
  mcPrefs.begin("brxmc", true);
  // F391: the saved lock in full, for the restored station's game only (boot_lock_restore_s, host-tested)
  const uint32_t restoredLock = boot_lock_restore_s(link.assignment().present, mcPrefs.isKey("lock_game"),
                                                    mcPrefs.getUChar("lock_game", 255), link.assignment().game,
                                                    mcPrefs.getUInt("lock_s", 0));
  mcPrefs.end();
  link.restore_lock(restoredLock, millis());
  pmicSync(restoredLock > 0, millis(), "boot lock restore");
  pmicWatchLoop(restoredLock > 0);
  station.lock_restored(restoredLock, (uint8_t)link.assignment().game);
  mcLoadRange(link);                   // F365: an on-station range edit and the edit log's seq, after the config
  // A58: setup clears PMIC bits first, then mcLoop reapplies a restored active lock.
  bootRandomPrefix = esp_random();  // the fixed half of every station_action envelope id this boot
  WiFi.mode(WIFI_STA);
  mcStartJoin(millis());
  ws.onEvent(mcWebSocketEvent);
  // The library's own reconnect timer is driven from station_link.h's Backoff on every
  // WStype_DISCONNECTED (polish round 1); nothing to set here before the first connect attempt.
}

}  // namespace brx_glue
