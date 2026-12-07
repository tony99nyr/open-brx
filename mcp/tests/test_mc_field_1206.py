"""Field 2026-12-06 (F697): MC's new identity was only a log line, and MC kept its start-up address after the Mac
changed networks."""
from __future__ import annotations

import asyncio
import sys
import types


def _session():
    from brx_mcp.mc.fakes import FakeArmory, FakeCompiler, FakeNet, demo_armory
    from brx_mcp.mc.state import Session
    return Session(FakeCompiler(), FakeNet(), FakeArmory(demo_armory()))


def test_f697_new_identity_stands_on_the_console_until_a_match_arms():
    s = _session()
    assert "new_identity" not in s._notices(), "control: no notice without a new identity"
    s.note_new_identity()
    assert s._notices().get("new_identity") == s.NEW_IDENTITY_NOTICE
    s._set_phase("lobby")
    assert "new_identity" in s._notices(), "kit and lobby keep it"
    s._set_phase("armed")
    assert "new_identity" not in s._notices(), "the phones joined a match: the notice is done"
    s._set_phase("recap")
    assert "new_identity" not in s._notices()


def test_f697_the_start_banner_is_a_box_that_names_the_secret_file():
    from pathlib import Path
    from brx_mcp.mc.mcid import SECRET_FILE, new_identity_banner
    lines = new_identity_banner(Path("/x/.brx-mcp"))
    assert len(lines) >= 4 and lines[0] == lines[-1] and set(lines[0]) == {"!"}
    assert any("NEW MC IDENTITY" in ln for ln in lines)
    assert any(str(Path("/x/.brx-mcp") / SECRET_FILE) in ln for ln in lines)


class _FakeZeroconf:
    registered: list = []
    closed: list = []

    def register_service(self, info):
        _FakeZeroconf.registered.append(info)

    def close(self):
        _FakeZeroconf.closed.append(self)


def _with_fake_zeroconf(fn):
    fake = types.ModuleType("zeroconf")
    fake.Zeroconf = _FakeZeroconf
    fake.ServiceInfo = lambda *a, **k: {"addresses": k.get("addresses")}
    saved = sys.modules.get("zeroconf")
    sys.modules["zeroconf"] = fake
    _FakeZeroconf.registered, _FakeZeroconf.closed = [], []
    try:
        return fn()
    finally:
        if saved is None:
            sys.modules.pop("zeroconf", None)
        else:
            sys.modules["zeroconf"] = saved


def test_f697_readvertise_moves_the_qr_and_republishes_mdns():
    import socket
    from brx_mcp.mc.net import NetServer

    def go():
        net = NetServer()
        net._port, net._advertised_host = 8766, "192.168.0.233"
        net._server = object()                       # a started server
        assert net.advertise_mdns() is True
        old = net._zeroconf
        assert net.readvertise("192.168.8.20") is True
        assert old in _FakeZeroconf.closed, "the old advert is unpublished"
        assert _FakeZeroconf.registered[-1]["addresses"] == [socket.inet_aton("192.168.8.20")]
        assert net.join_info()["url"] == "ws://192.168.8.20:8766/ws"
        net.abort_mdns()                              # a start-up advert that timed out...
        assert net.readvertise("192.168.8.21") is True, "...does not block the new one"
        net._server = None                           # stopped
        n = len(_FakeZeroconf.registered)
        assert net.readvertise("192.168.8.22") is False and len(_FakeZeroconf.registered) == n
    _with_fake_zeroconf(go)


def _watch(answers, *, adv_s=0.0, ssids=None, mdns_timeout=6.0):
    """Runs the LAN watcher over `answers` (one address per round) and returns what it did, in order."""
    import time
    from brx_mcp.mc.__main__ import _follow_lan_address
    calls = []

    class Net:
        def move_host(self, host):
            calls.append(("host", host))

        def readvertise(self, host):
            time.sleep(adv_s)
            calls.append(("adv", host))
            return True

        def abort_mdns(self):
            calls.append(("abort",))

    class Sess:
        def refresh_join_info(self, net, url):
            calls.append(("url", url))

        def set_lan_ssid(self, s, moved=False):
            calls.append(("ssid", s))

    it, names = iter(answers), iter(ssids or [None] * len(answers))
    asyncio.run(_follow_lan_address(Net(), Sess(), "192.168.0.233", 8766, lan_ip=lambda: next(it), ssid=lambda: next(names),
                                    interval=0, rounds=len(answers), mdns_timeout=mdns_timeout))
    return calls


def test_f697_the_watcher_moves_the_qr_then_mdns_when_the_address_moves():
    calls = [c for c in _watch(["192.168.0.233", "127.0.0.1", "192.168.8.20", "192.168.8.20"]) if c[0] != "ssid"]
    assert calls == [("host", "192.168.8.20"), ("url", "ws://192.168.8.20:8766/ws"), ("adv", "192.168.8.20")], calls


def test_f697_a_hung_mdns_advert_still_moves_the_qr_and_is_aborted():
    calls = [c for c in _watch(["192.168.8.20"], adv_s=0.3, mdns_timeout=0.05) if c[0] != "ssid"]
    assert calls[:3] == [("host", "192.168.8.20"), ("url", "ws://192.168.8.20:8766/ws"), ("abort",)], calls


def test_f698_the_watcher_reads_the_network_name_every_round():
    calls = _watch(["192.168.0.233", "192.168.0.233"], ssids=["Home", "FieldNet"])
    assert [c for c in calls if c[0] == "ssid"] == [("ssid", "Home"), ("ssid", "FieldNet")], calls


def test_f697_an_older_mdns_attempt_that_finishes_late_does_not_publish():
    from brx_mcp.mc.net import NetServer

    def go():
        net = NetServer()
        net._port, net._advertised_host = 8766, "192.168.0.233"
        net._server = object()
        inner = []
        real = _FakeZeroconf.register_service

        def register(self, info):                    # the old attempt is still registering when the address moves
            real(self, info)
            if not inner:
                inner.append(None)
                inner[0] = net.readvertise("192.168.8.20")
        _FakeZeroconf.register_service = register
        try:
            assert net.advertise_mdns() is False, "the older attempt gives way"
        finally:
            _FakeZeroconf.register_service = real
        assert inner == [True]
        assert net._zeroconf is not None and net._zeroconf not in _FakeZeroconf.closed, "the newer advert stands"
        assert len(_FakeZeroconf.closed) == 1, "only the older advert was unpublished"
    _with_fake_zeroconf(go)


def test_f698_mc_keeps_its_last_network_name_and_tells_the_console_only_on_a_change():
    s = _session()
    seen = []
    s._notify_listeners = lambda: seen.append(dict(s.lan))
    s.lan["ssid"] = "FieldNet"
    s.set_lan_ssid(None)
    s.set_lan_ssid("FieldNet")
    assert s.lan["ssid"] == "FieldNet" and seen == []
    s.set_lan_ssid("Home")
    assert s.lan["ssid"] == "Home" and len(seen) == 1
    s.set_lan_ssid(None, moved=True)                 # the Mac moved to a network it cannot name (Ethernet, a hidden SSID)
    assert s.lan["ssid"] is None and len(seen) == 2, "a stale name would send every phone to the wrong network"


def test_f697_a_move_aborted_while_the_old_advert_closes_publishes_nothing():
    from brx_mcp.mc.net import NetServer

    def go():
        net = NetServer()
        net._port, net._advertised_host = 8766, "192.168.0.233"
        net._server = object()
        assert net.advertise_mdns() is True
        n = len(_FakeZeroconf.registered)
        real = _FakeZeroconf.close
        _FakeZeroconf.close = lambda self: (real(self), net.abort_mdns())   # the watcher timed out during the close
        try:
            assert net.readvertise("192.168.8.20") is False
        finally:
            _FakeZeroconf.close = real
        assert len(_FakeZeroconf.registered) == n, "no advert after the abort"
    _with_fake_zeroconf(go)


def _phone_row(ssid, mc_ssid, *, via="lan", ssid_ok=True, wifi_ip=None):
    from brx_mcp.mc import envelope as E  # noqa: F401  (the fakes need the envelope module loaded)
    from brx_mcp.mc.fakes import FakeArmory, FakeCompiler, FakeNet, demo_armory
    from brx_mcp.mc.state import Session
    net = FakeNet()
    net.start("10.0.0.5", 8766, "/ws")
    s = Session(FakeCompiler(), net, FakeArmory(demo_armory()))
    s.set_ws_url(net.join_info()["url"])
    s.lan["ssid"] = mc_ssid
    s.set_config({"mode": "tdm", "time_limit_s": 600})
    p = s.add_player("reaper", gun_id="GUN-A")
    s.net.simulate_hello("n1", "GUN-A", via=via)
    pf = {"ssid_ok": ssid_ok, "mc_reachable": True, "gun_linked": True, "ssid": ssid, "wifi_ip": wifi_ip}
    s.net.simulate_status("n1", {"node_id": "n1", "arm_state": "kitted", "synced": True, "preflight": pf}, s.now_ms())
    return next(r for r in s.readiness()["board"] if r["player_id"] == p["player_id"])


def test_f698_a_phone_on_another_wifi_is_an_amber_line_that_names_both_networks():
    row = _phone_row("Tactixel", "FieldNet")
    lines = [a for a in row["ambers"] if a.startswith("OFF THE FIELD WI-FI")]
    assert lines == ['OFF THE FIELD WI-FI (ON "Tactixel", MC ON "FieldNet"): JOIN THE PHONE TO "FieldNet"'], row
    assert not any("OFF THE FIELD" in b for b in row["blockers"]), "advisory only: it never gates START"
    backhaul = _phone_row("Tactixel", "FieldNet", via="backhaul")
    assert any(a.startswith("OFF THE FIELD WI-FI") for a in backhaul["ambers"]), "the hotspot phone on backhaul is the field case"


def test_f698_no_line_when_a_name_is_unknown_or_the_same():
    for ssid, mc in (("FieldNet", "FieldNet"), (None, "FieldNet"), ("Tactixel", None), ("", "FieldNet"),
                     ("FieldNet-5G", "FieldNet"), ("FieldNet", "fieldnet_5GHz"), ("5G", "5G")):   # one router's two bands are one network
        row = _phone_row(ssid, mc)
        assert not any(a.startswith("OFF THE FIELD WI-FI") for a in row["ambers"]), (ssid, mc, row)


def test_f698_with_no_name_the_phone_is_judged_by_its_wifi_address():
    # Android 12 and later name no network without a location permission; the address needs none. MC is on 10.0.0.5.
    row = _phone_row(None, "FieldNet", wifi_ip="172.20.10.4", via="backhaul")
    assert [a for a in row["ambers"] if a.startswith("OFF THE FIELD")] == [
        'OFF THE FIELD WI-FI (ON 172.20.10.X, MC ON 10.0.0.X): JOIN THE PHONE TO "FieldNet"'], row
    for ip in ("10.0.0.77", None, "garbage"):
        row = _phone_row(None, "FieldNet", wifi_ip=ip)
        assert not any(a.startswith("OFF THE FIELD") for a in row["ambers"]), (ip, row)


def test_f698_a_phone_written_network_name_is_clamped_before_it_reaches_the_board():
    from brx_mcp.mc.state import off_field_wifi_line
    line = off_field_wifi_line("Evil\x1b[2J\"" + "x" * 200, "FieldNet")
    assert line and "\x1b" not in line and '"Evil[2J' in line and "x" * 33 not in line, line


def test_f698_two_band_only_names_are_two_networks():
    assert _phone_row("5G", "2.4GHz")["ambers"] and any(a.startswith("OFF THE FIELD") for a in _phone_row("5G", "2.4GHz")["ambers"])
