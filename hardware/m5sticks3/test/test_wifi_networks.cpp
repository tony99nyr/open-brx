// The Stick's saved Wi-Fi networks (wifi_networks.h): add, replace, drop the oldest, forget, the stored record,
// the migration from the one-network keys, and which network a scan picks.
// Build + run: g++ -std=c++17 -I.. test_wifi_networks.cpp -o /tmp/twifi && /tmp/twifi
#include "check.h"
#include "wifi_networks.h"

#include "fake_prefs.h"

using namespace brx;

static std::string names(const WifiNetworks& n) {
  std::string out;
  for (const WifiNetwork& w : n.all()) out += (out.empty() ? "" : ",") + w.ssid;
  return out;
}

static void test_add_forget_clear() {
  WifiNetworks n;
  std::string dropped = "x";
  CHECK(n.add("home", "p1", &dropped) == WifiAdd::ADDED && dropped.empty());
  CHECK(n.add("field", "p2") == WifiAdd::ADDED);
  CHECK_EQ(names(n), std::string("field,home"));  // newest first
  // The same SSID replaces its password, moves to the front and forgets its last good MC.
  CHECK(n.set_last_good("home", "ws://192.168.1.5:8766/ws"));
  CHECK(!n.set_last_good("home", "ws://192.168.1.5:8766/ws"));  // nothing changed
  CHECK(!n.set_last_good("nope", "ws://192.168.1.5:8766/ws"));
  CHECK(n.add("home", "p3") == WifiAdd::UPDATED);
  CHECK_EQ(names(n), std::string("home,field"));
  CHECK_EQ(n.all()[0].pass, std::string("p3"));
  CHECK(n.all()[0].mc_last.empty());
  CHECK_EQ(n.count(), (size_t)2);
  // A fifth network drops the oldest.
  CHECK(n.add("a", "") == WifiAdd::ADDED && n.add("b", "") == WifiAdd::ADDED);
  CHECK_EQ(names(n), std::string("b,a,home,field"));
  CHECK(n.add("c", "pc", &dropped) == WifiAdd::ADDED);
  CHECK_EQ(dropped, std::string("field"));
  CHECK_EQ(names(n), std::string("c,b,a,home"));
  CHECK_EQ(n.count(), WIFI_MAX_NETWORKS);
  // Replacing a saved network in a full list drops nothing.
  CHECK(n.add("home", "p4", &dropped) == WifiAdd::UPDATED && dropped.empty() && n.count() == WIFI_MAX_NETWORKS);
  // Refused: no SSID, a 33-character SSID, a 65-character password. The list is unchanged.
  CHECK(n.add("", "p") == WifiAdd::REFUSED);
  CHECK(n.add(std::string(33, 's'), "p") == WifiAdd::REFUSED);
  CHECK(n.add("d", std::string(65, 'p')) == WifiAdd::REFUSED);
  CHECK(n.add(std::string(32, 's'), std::string(64, 'p'), &dropped) == WifiAdd::ADDED && dropped == "a");
  CHECK_EQ(names(n), std::string(32, 's') + ",home,c,b");
  CHECK(n.forget("c") && !n.forget("c") && names(n) == std::string(32, 's') + ",home,b");
  n.clear();
  CHECK(n.empty() && n.find("home") == -1);
}

static void test_record_round_trip() {
  WifiNetworks n;
  n.add("open net", "");                   // an open network: no password
  n.add("odd", "a|b:c 9:x\\");             // a password with the record's own separators in it
  n.set_last_good("odd", "ws://10.0.0.2:8766/ws");
  const std::string rec = n.encode();
  WifiNetworks back;
  CHECK(back.decode(rec));
  CHECK_EQ(names(back), std::string("odd,open net"));
  CHECK_EQ(back.all()[0].pass, std::string("a|b:c 9:x\\"));
  CHECK_EQ(back.all()[0].mc_last, std::string("ws://10.0.0.2:8766/ws"));
  CHECK(back.all()[1].pass.empty() && back.all()[1].mc_last.empty());
  WifiNetworks empty;
  CHECK(back.decode(empty.encode()) && back.empty());
  // A bad record decodes to nothing: wrong version, cut short, a bad length, a duplicate, too many, an empty SSID.
  for (const std::string& bad : {std::string("w2|1:a0:0:"), rec.substr(0, rec.size() - 3), std::string("w1|x:a0:0:"),
                                 std::string("w1|9:a0:0:"), std::string("w1|1:a0:0:1:a0:0:"),
                                 std::string("w1|1:a0:0:1:b0:0:1:c0:0:1:d0:0:1:e0:0:"), std::string("w1|0:0:0:"),
                                 std::string("w1|99999:a")}) {
    WifiNetworks d;
    d.add("keep", "");
    CHECK(!d.decode(bad));
    CHECK(d.empty());
  }
}

static void test_migration_and_save() {
  // A one-network Stick upgrades: its ssid/pass/mc_last become the list, and it stays joined.
  FakePrefs p;
  NvsFailures f;
  p.str["ssid"] = "home";
  p.str["pass"] = "p1";
  p.str["mc_last"] = "ws://192.168.1.5:8766/ws";
  WifiNetworks n;
  CHECK(load_wifi_networks(p, n));
  CHECK_EQ(names(n), std::string("home"));
  CHECK_EQ(n.all()[0].pass, std::string("p1"));
  CHECK_EQ(n.all()[0].mc_last, std::string("ws://192.168.1.5:8766/ws"));
  // The save keeps the list and removes the one-network keys, so no copy of the password is left behind.
  CHECK(save_wifi_networks(p, f, n) && f.count == 0);
  CHECK(p.isKey(WIFI_NETS_KEY) && !p.isKey("ssid") && !p.isKey("pass") && !p.isKey("mc_last"));
  // The next boot reads the list and changes nothing.
  WifiNetworks again;
  CHECK(!load_wifi_networks(p, again) && names(again) == "home" && again.all()[0].mc_last == n.all()[0].mc_last);
  // The list is the truth once it exists: one-network keys written later (a downgrade, a power cut before
  // their removal) do not change it, and the next save removes them.
  p.str["ssid"] = "cafe";
  p.str["pass"] = "p9";
  WifiNetworks stale;
  CHECK(load_wifi_networks(p, stale) && names(stale) == "home");
  // A failed removal of the one-network keys is tried again at the next boot.
  p.bad_remove.insert("pass");
  CHECK(!save_wifi_networks(p, f, stale) && p.isKey("pass") && !p.isKey("ssid"));
  p.bad_remove.clear();
  WifiNetworks retry;
  CHECK(load_wifi_networks(p, retry) && save_wifi_networks(p, f, retry) && !p.isKey("pass"));
  // Forgetting the last network keeps an empty list, so nothing comes back from older keys.
  retry.clear();
  CHECK(save_wifi_networks(p, f, retry) && p.isKey(WIFI_NETS_KEY));
  p.str["ssid"] = "home";
  WifiNetworks cleared;
  CHECK(load_wifi_networks(p, cleared) && cleared.empty());
  // A damaged record with no older keys loads empty, and asks to be rewritten.
  FakePrefs bad;
  bad.str[WIFI_NETS_KEY] = "w1|9:a";
  WifiNetworks damaged;
  CHECK(load_wifi_networks(bad, damaged) && damaged.empty());
  // A Stick with no network saved loads nothing and writes nothing.
  FakePrefs blank;
  WifiNetworks none;
  CHECK(!load_wifi_networks(blank, none) && none.empty());
  // A failed list write is counted and named, and leaves the one-network keys in place.
  FakePrefs full;
  full.str["ssid"] = "home";
  full.bad.insert(WIFI_NETS_KEY);
  WifiNetworks one;
  one.add("home", "");
  const uint32_t before = f.count;
  CHECK(!save_wifi_networks(full, f, one) && f.count == before + 1 && full.isKey("ssid"));
}

static void test_pick() {
  std::vector<std::string> tried;
  WifiNetworks n;
  CHECK_EQ(wifi_pick(n, {{"home", -40}}, tried), -1);
  n.add("home", "p1");
  n.add("field", "p2");  // list: field, home
  // The strongest visible saved network wins; unsaved networks are ignored.
  CHECK_EQ(wifi_pick(n, {{"cafe", -30}, {"home", -70}, {"field", -55}}, tried), 0);
  CHECK_EQ(wifi_pick(n, {{"home", -50}, {"field", -80}}, tried), 1);
  // An SSID on two access points counts its best one.
  CHECK_EQ(wifi_pick(n, {{"home", -90}, {"field", -60}, {"home", -45}}, tried), 1);
  // A tie goes to the newer network.
  CHECK_EQ(wifi_pick(n, {{"home", -60}, {"field", -60}}, tried), 0);
  // The home router is off: only the field router is visible.
  CHECK_EQ(wifi_pick(n, {{"field", -75}}, tried), 0);
  // Nothing saved is visible (a hidden SSID, a failed scan): the newest untried one.
  CHECK_EQ(wifi_pick(n, {}, tried), 0);
  CHECK(tried.empty());
  // A cycle: the join to the strongest did not hold (a wrong password), so the others get their turn, a hidden
  // one included, before it is tried again.
  n.add("hidden", "p3");  // list: hidden, field, home
  const std::vector<WifiSeen> seen = {{"home", -40}, {"field", -70}};
  tried = {"home"};
  CHECK_EQ(wifi_pick(n, seen, tried), 1);  // field
  tried.push_back("field");
  CHECK_EQ(wifi_pick(n, seen, tried), 0);  // hidden: not visible, but not tried yet
  tried.push_back("hidden");
  CHECK_EQ(wifi_pick(n, seen, tried), 2);  // all tried: a new cycle, the strongest again
  CHECK(tried.empty());
}

int main() {
  test_add_forget_clear();
  test_record_round_trip();
  test_migration_and_save();
  test_pick();
  return report("wifi networks: all checks passed");
}
