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


def test_f697_an_address_move_is_followed_and_loopback_is_not():
    from brx_mcp.mc.__main__ import _moved_lan_address
    assert _moved_lan_address("192.168.0.233", "192.168.8.20") == "192.168.8.20"
    assert _moved_lan_address("192.168.0.233", "192.168.0.233") is None
    assert _moved_lan_address("192.168.0.233", "127.0.0.1") is None, "between networks: keep the old address"
    assert _moved_lan_address("192.168.0.233", "") is None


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


def test_f697_the_watcher_refreshes_the_join_url_when_the_address_moves():
    from brx_mcp.mc.__main__ import _follow_lan_address
    calls = []

    class Net:
        def readvertise(self, host):
            calls.append(("adv", host))
            return True

    class Sess:
        def refresh_join_info(self, net, url):
            calls.append(("url", url))

    answers = iter(["192.168.0.233", "127.0.0.1", "192.168.8.20", "192.168.8.20"])
    asyncio.run(_follow_lan_address(Net(), Sess(), "192.168.0.233", 8766, lan_ip=lambda: next(answers), interval=0, rounds=4))
    assert calls == [("adv", "192.168.8.20"), ("url", "ws://192.168.8.20:8766/ws")], calls


def _phone_row(ssid, mc_ssid, *, via="lan", ssid_ok=True):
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
    pf = {"ssid_ok": ssid_ok, "mc_reachable": True, "gun_linked": True, "ssid": ssid}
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
    for ssid, mc in (("FieldNet", "FieldNet"), (None, "FieldNet"), ("Tactixel", None), ("", "FieldNet")):
        row = _phone_row(ssid, mc)
        assert not any(a.startswith("OFF THE FIELD WI-FI") for a in row["ambers"]), (ssid, mc, row)
