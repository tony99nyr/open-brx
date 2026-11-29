// wifi_networks.h - the Stick's saved Wi-Fi networks (Tony 2026-11-29: "save multiple networks").
//
// Up to WIFI_MAX_NETWORKS networks, newest first. `WIFI <ssid> <pass>` adds a network or replaces the
// password of a saved one; a fifth network drops the oldest. Each network keeps its own last good MC (F642),
// because an MC address on the home LAN means nothing on the field router's LAN.
//
// Storage (namespace "brxmc"): ONE string, key "wifi_nets", so a power cut cannot leave half a list. An empty list
// is stored too ("w1|"), so the key's presence alone says the list is the truth. A one-network firmware kept its
// network in the keys "ssid", "pass" and "mc_last": the first boot moves it into the list and removes those keys
// (load_wifi_networks). A downgrade therefore starts with no network saved: type WIFI again.
//
// Pure C++: no Arduino. The glue (mc_link_glue.h) does the radio work: scan, WiFi.begin, the serial lines.
#pragma once
#include <string>
#include <vector>

#include "station_persistence.h"  // NvsFailures, nvs_put_str

namespace brx {

constexpr size_t WIFI_MAX_NETWORKS = 4;
constexpr size_t WIFI_SSID_MAX = 32;  // 802.11
constexpr size_t WIFI_PASS_MAX = 64;  // a WPA2 passphrase is 8 to 63 characters, a raw PSK is 64 hex digits
constexpr size_t WIFI_URL_MAX = 192;  // the same cap as a typed MC URL
constexpr const char* WIFI_NETS_KEY = "wifi_nets";

struct WifiNetwork {
  std::string ssid;
  std::string pass;
  std::string mc_last;  // this network's last good MC (F642), "" when none
};

// One access point in a scan result.
struct WifiSeen {
  std::string ssid;
  int rssi;
};

enum class WifiAdd { ADDED, UPDATED, REFUSED };

class WifiNetworks {
 public:
  const std::vector<WifiNetwork>& all() const { return nets_; }
  size_t count() const { return nets_.size(); }
  bool empty() const { return nets_.empty(); }
  int find(const std::string& ssid) const {
    for (size_t i = 0; i < nets_.size(); ++i)
      if (nets_[i].ssid == ssid) return (int)i;
    return -1;
  }

  // Adds `ssid` as the newest network, or moves a saved one to the front with the new password. A new password
  // forgets that network's last good MC, as a WIFI command always did. A fifth network drops the oldest; its
  // name goes to `*dropped`. REFUSED: an empty or too long SSID, or a too long password.
  WifiAdd add(const std::string& ssid, const std::string& pass, std::string* dropped = nullptr) {
    if (dropped) dropped->clear();
    if (ssid.empty() || ssid.size() > WIFI_SSID_MAX || pass.size() > WIFI_PASS_MAX) return WifiAdd::REFUSED;
    const int at = find(ssid);
    if (at >= 0) nets_.erase(nets_.begin() + at);
    nets_.insert(nets_.begin(), WifiNetwork{ssid, pass, std::string()});
    if (nets_.size() > WIFI_MAX_NETWORKS) {
      if (dropped) *dropped = nets_.back().ssid;
      nets_.pop_back();
    }
    return at >= 0 ? WifiAdd::UPDATED : WifiAdd::ADDED;
  }

  bool forget(const std::string& ssid) {
    const int at = find(ssid);
    if (at < 0) return false;
    nets_.erase(nets_.begin() + at);
    return true;
  }

  void clear() { nets_.clear(); }

  // Records `url` as the last good MC of `ssid`. False when the network is not saved or nothing changed.
  bool set_last_good(const std::string& ssid, const std::string& url) {
    const int at = find(ssid);
    if (at < 0 || url.size() > WIFI_URL_MAX || nets_[at].mc_last == url) return false;
    nets_[at].mc_last = url;
    return true;
  }

  // "w1|" then, per network, three fields, each "<length>:<bytes>": ssid, pass, mc_last. A length prefix
  // carries any byte a password can hold, '|' and ':' included.
  std::string encode() const {
    std::string out = "w1|";
    for (const WifiNetwork& n : nets_) {
      for (const std::string* f : {&n.ssid, &n.pass, &n.mc_last}) {
        out += std::to_string(f->size());
        out += ':';
        out += *f;
      }
    }
    return out;
  }

  // Strict: a bad record leaves the list empty and returns false (the older keys then still migrate).
  bool decode(const std::string& s) {
    nets_.clear();
    if (s.rfind("w1|", 0) != 0) return false;
    std::vector<WifiNetwork> out;
    size_t i = 3;
    while (i < s.size()) {
      WifiNetwork n;
      for (std::string* f : {&n.ssid, &n.pass, &n.mc_last}) {
        if (!take_field(s, i, *f)) return false;
      }
      if (n.ssid.empty() || n.ssid.size() > WIFI_SSID_MAX || n.pass.size() > WIFI_PASS_MAX ||
          n.mc_last.size() > WIFI_URL_MAX || out.size() == WIFI_MAX_NETWORKS)
        return false;
      for (const WifiNetwork& o : out)
        if (o.ssid == n.ssid) return false;
      out.push_back(n);
    }
    nets_ = out;
    return true;
  }

 private:
  static bool take_field(const std::string& s, size_t& i, std::string& out) {
    size_t len = 0, digits = 0;
    while (i < s.size() && s[i] >= '0' && s[i] <= '9' && digits < 4) len = len * 10 + (s[i++] - '0'), ++digits;
    if (digits == 0 || i >= s.size() || s[i] != ':') return false;
    ++i;
    if (len > s.size() - i) return false;
    out = s.substr(i, len);
    i += len;
    return true;
  }

  std::vector<WifiNetwork> nets_;
};

// Which saved network to join after a scan. `tried` names the joins of this cycle that did not hold (the glue adds
// each join and empties it once Wi-Fi is up), so every saved network is tried before one is tried again: a wrong
// password on the strongest network does not block the others, and a hidden SSID gets its turn. Among the untried:
// the visible one with the strongest signal (an SSID seen on several access points counts its best one; a tie goes
// to the newer network), else the newest untried one (hidden, or the scan failed). When every saved network was
// tried, `tried` is emptied and the cycle starts again. -1 only when nothing is saved.
inline int wifi_pick(const WifiNetworks& nets, const std::vector<WifiSeen>& seen, std::vector<std::string>& tried) {
  if (nets.empty()) return -1;
  auto was_tried = [&](const std::string& ssid) {
    for (const std::string& t : tried)
      if (t == ssid) return true;
    return false;
  };
  bool all_tried = true;
  for (const WifiNetwork& n : nets.all()) all_tried = all_tried && was_tried(n.ssid);
  if (all_tried) tried.clear();
  int best = -1, best_rssi = 0;
  for (const WifiSeen& s : seen) {
    const int at = nets.find(s.ssid);
    if (at < 0 || was_tried(s.ssid)) continue;
    if (best < 0 || s.rssi > best_rssi || (s.rssi == best_rssi && at < best)) best = at, best_rssi = s.rssi;
  }
  if (best >= 0) return best;
  for (size_t i = 0; i < nets.count(); ++i)
    if (!was_tried(nets.all()[i].ssid)) return (int)i;
  return 0;  // not reached: `tried` was emptied above when every network was in it
}

// Loads the list from `P` (Preferences on the Stick, FakePrefs on the host). Returns true when the caller must save
// it: a migration from the one-network keys, their leftovers to remove, or a damaged record to rewrite.
template <class P>
bool load_wifi_networks(P& p, WifiNetworks& nets) {
  const bool leftovers = p.isKey("ssid") || p.isKey("pass") || p.isKey("mc_last");
  if (nets.decode(std::string(p.getString(WIFI_NETS_KEY, "").c_str()))) return leftovers;
  const std::string ssid = p.getString("ssid", "").c_str();
  if (!ssid.empty() && nets.add(ssid, p.getString("pass", "").c_str()) == WifiAdd::ADDED)
    nets.set_last_good(ssid, p.getString("mc_last", "").c_str());
  return leftovers || p.isKey(WIFI_NETS_KEY);
}

// Writes the list, then removes the one-network keys (only once the list is safe). True when every write landed.
template <class P>
bool save_wifi_networks(P& p, NvsFailures& f, const WifiNetworks& nets) {
  if (!nvs_put_str(p, f, WIFI_NETS_KEY, nets.encode().c_str())) return false;
  bool ok = nvs_put_str(p, f, "ssid", "");
  ok &= nvs_put_str(p, f, "pass", "");
  ok &= nvs_put_str(p, f, "mc_last", "");
  return ok;
}

}  // namespace brx
