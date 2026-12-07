"""A93: the field password stays local and reaches only a LAN phone's welcome."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
from pathlib import Path

from brx_mcp.mc import fieldwifi, envelope as E


def test_validation_mode_round_trip_and_corrupt_file():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "field_wifi.json"
        for ssid, password in (("", "12345678"), ("é" * 17, "12345678"), ("x\n", "12345678"),
                               ("Field", "short"), ("Field", "bad\npassword"), ("Field", "é" * 8)):
            try:
                fieldwifi.save(ssid, password, path)
            except ValueError as e:
                assert str(e).startswith("Wi-Fi ") and password not in str(e)
            else:
                raise AssertionError("invalid credentials were saved")
        assert fieldwifi.save("Field", "12345678", path) == fieldwifi.load(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        fieldwifi.save("Open", "", path)
        assert fieldwifi.load(path) == {"ssid": "Open", "password": ""}
        path.write_text("not JSON")
        assert fieldwifi.load(path) is None
        fieldwifi.clear(path)
        assert fieldwifi.load(path) is None


def test_home_override_is_read_at_use_time():
    old = os.environ.get("BRX_MCP_HOME")
    try:
        with tempfile.TemporaryDirectory() as d:
            os.environ["BRX_MCP_HOME"] = d
            fieldwifi.save("Field", "12345678")
            assert (Path(d) / "field_wifi.json").exists()
            assert fieldwifi.load()["ssid"] == "Field"
    finally:
        if old is None: os.environ.pop("BRX_MCP_HOME", None)
        else: os.environ["BRX_MCP_HOME"] = old


def test_api_never_returns_password_and_validates():
    try:
        from starlette.testclient import TestClient
        import httpx  # noqa: F401
    except ImportError:
        return
    from brx_mcp.mc.api import create_app
    from brx_mcp.mc.fakes import FakeArmory, FakeCompiler, FakeNet, demo_armory
    from brx_mcp.mc.state import Session
    with tempfile.TemporaryDirectory() as d:
        s = Session(FakeCompiler(), FakeNet(), FakeArmory(demo_armory()))
        s.field_wifi_path = Path(d) / "field_wifi.json"
        c = TestClient(create_app(s, token="operator"))
        assert c.get("/api/field_wifi").status_code == 401
        h = {"Authorization": "Bearer operator"}
        assert c.get("/api/field_wifi", headers=h).json() == {"ssid": None, "set": False, "open": False}
        r = c.put("/api/field_wifi", json={"ssid": "Field", "password": "short"}, headers=h)
        assert r.status_code == 400 and "8 to 63" in r.json()["error"]
        r = c.put("/api/field_wifi", json={"ssid": "Field", "password": "12345678"}, headers=h)
        assert r.json() == {"ssid": "Field", "set": True, "open": False}
        assert "12345678" not in r.text + c.get("/api/field_wifi", headers=h).text
        # a PUT with no password renames the network and keeps the saved password
        assert c.put("/api/field_wifi", json={"ssid": "Field2"}, headers=h).json()["ssid"] == "Field2"
        assert fieldwifi.load(s.field_wifi_path) == {"ssid": "Field2", "password": "12345678"}
        assert c.delete("/api/field_wifi", headers=h).json()["set"] is False
        assert c.put("/api/field_wifi", json={"ssid": "Field"}, headers=h).status_code == 400   # nothing saved to keep


def test_welcome_is_lan_phone_only_and_is_read_fresh():
    from brx_mcp.mc.net import NetServer, NodeRecord
    class Ws:
        def __init__(self, host):
            self.remote_address = (host, 12345)
            self.request = type("Request", (), {"headers": {}})()
            self.sent = []
        async def send(self, raw): self.sent.append(E.decode(raw, direction="mc")["body"])
        async def close(self, *_): pass
    async def welcome(net, host, kind, ident):
        ws = Ws(host)
        rec = NodeRecord(node_id=ident, node_key="key")
        await net._hello_gate(ws, {"node_id": ident, "node_type": kind, "app_ver": "test", "seq_next": 1,
                                   "secret": "join-secret"}, rec, "")
        return ws.sent[0]
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "field_wifi.json"
        fieldwifi.save("Field", "12345678", path)
        net = NetServer()
        net.field_wifi_path = path
        net._advertised_host = "192.168.1.10"     # the address in MC's QR: its field Wi-Fi /24
        net.set_join(secret="join-secret", armed=True)
        a = asyncio.run(welcome(net, "192.168.1.40", "phone", "lan-1"))
        assert a["field_wifi"] == {"ssid": "Field", "password": "12345678"}
        fieldwifi.save("Field2", "87654321", path)
        b = asyncio.run(welcome(net, "192.168.1.41", "phone", "lan-2"))
        assert b["field_wifi"]["password"] == "87654321"
        assert "field_wifi" not in asyncio.run(welcome(net, "203.0.113.9", "phone", "remote"))
        assert "field_wifi" not in asyncio.run(welcome(net, "192.168.1.42", "utility", "utility"))
        # a VPN or tailnet peer counts as LAN for the join secret, but it is not on the field Wi-Fi
        for host in ("100.101.102.103", "10.8.0.2", "fd7a:115c:a1e0::5", "192.168.2.40"):
            assert "field_wifi" not in asyncio.run(welcome(net, host, "phone", "vpn-" + host)), host
        assert asyncio.run(welcome(net, "::ffff:192.168.1.43", "phone", "mapped"))["field_wifi"]["ssid"] == "Field2"
        fieldwifi.clear(path)
        assert asyncio.run(welcome(net, "192.168.1.44", "phone", "cleared"))["field_wifi"] is None   # the phone drops its copy


def test_report_bundle_and_snapshot_keep_password_out():
    from brx_mcp.mc import report
    from brx_mcp.mc.fakes import FakeArmory, FakeCompiler, FakeNet, demo_armory
    from brx_mcp.mc.state import Session
    from _report import make_evidence, members
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        # the name equals the password: the password must still count as a secret (an all-digit name is otherwise noise)
        fieldwifi.save("12345678", "12345678", root / "field_wifi.json")
        s = Session(FakeCompiler(), FakeNet(), FakeArmory(demo_armory()))
        assert "12345678" not in json.dumps(s.snapshot())
        evidence, armory, _ = make_evidence(root)
        log = evidence / "mc.log"
        log.write_text(log.read_text() + "\nfield_wifi password: 12345678\n")
        result = report.build_report(evidence, root / "out", armory_path=armory,
                                     roster_path=root / "missing.json", field_wifi_path=root / "field_wifi.json")
        files = members(result.zip_path)
        assert "field_wifi.json" not in files
        assert all(b"12345678" not in data for data in files.values()), [name for name, data in files.items() if b"12345678" in data]


def test_scrub_keeps_every_passphrase_shape():
    from brx_mcp.mc import report
    al = report.Aliaser()
    al.add(report.WIFI, "12345678")
    al.add(report.SECRET, "12345678")       # registered as a name first: still a secret
    al.add(report.SECRET, "[abcdefgh")      # starts like an alias: still a secret
    assert "12345678" in al.guard_values() and "[abcdefgh" in al.guard_values()
    assert al.literal_pattern().search("pw 12345678 and [abcdefgh") is not None
