"""`python -m brx_mcp.mc.device_check`: a good client passes, and broken clients fail with the right words.

The clients are MockNodes as `node_type: "companion"` over a real socket. Skips cleanly without `websockets`.
"""
from __future__ import annotations

import asyncio
import json

from _skip import needs

try:
    import websockets  # noqa: F401
    HAVE_WS = True
except ImportError:
    HAVE_WS = False


def _run(make_client, *, on_dead=None, **waits):
    """One check against one client. Returns (passed, {name: Check})."""
    needs(HAVE_WS, "websockets")
    from brx_mcp.mc import device_check as dc

    async def go():
        client: dict = {}

        def listening(url):
            client["node"] = make_client(url)
            client["task"] = asyncio.create_task(client["node"].start())

        def live(num, tid):
            async def die_and_respawn():
                node = client["node"]
                while not node.alive:
                    await asyncio.sleep(0.02)
                node.take_hit(num, tid, dmg=500)
                await asyncio.sleep(check.timing.respawn_s)
                node.respawn()
            client["dying"] = asyncio.create_task(die_and_respawn())

        check = dc.DeviceCheck(port=0, timing=dc.Timing(countdown_s=2, time_limit_s=10, respawn_s=3), wait_s=10,
                               out=lambda _: None, on_listening=listening, on_live=live)
        for name, value in waits.items():
            setattr(check, name, value)
        try:
            passed = await check.run()
        finally:
            for key in ("dying", "task"):
                if key in client:
                    client[key].cancel()
            if "node" in client:
                await client["node"].close()
        return passed, {c.name: c for c in check.checks}

    return asyncio.run(asyncio.wait_for(go(), 45))


def _mock(url, cls=None):
    from brx_mcp.mc.mock_node import MockNode
    return (cls or MockNode)(url, node_id="board-1", node_type="companion", gun_name="Tactix-AB12", gun_tail="AB12")


def test_a_good_companion_client_passes():
    passed, checks = _run(_mock)
    bad = {n: c.wrong for n, c in checks.items() if c.status != "PASS"}
    assert passed and not bad, bad


def test_a_wrong_envelope_says_what_is_missing():
    needs(HAVE_WS, "websockets")

    class NoVersion:
        def __init__(self, url):
            self.url = url

        async def start(self):
            from websockets.asyncio.client import connect
            async with connect(self.url) as ws:
                await ws.send(json.dumps({"kind": "hello", "t": 1_800_000_000_000, "body": {}}))
                await ws.wait_closed()

        async def close(self):
            pass

    passed, checks = _run(NoVersion, BAD_HELLO_GRACE_S=0.2)
    c = checks["connects and sends a valid hello"]
    assert not passed and c.status == "FAIL" and '"v": 1' in c.wrong, c


def test_a_client_that_never_syncs_its_clock_fails():
    needs(HAVE_WS, "websockets")
    from brx_mcp.mc.mock_node import MockNode

    class NoSync(MockNode):
        def _take_time_res(self, body):
            return False

    passed, checks = _run(lambda url: _mock(url, NoSync), SYNC_WAIT_S=3.0)
    c = checks["syncs its clock"]
    assert not passed and c.status == "FAIL" and "synced" in c.wrong and "time_req" in c.fix, c


def test_a_client_that_never_resends_an_unacked_event_fails():
    needs(HAVE_WS, "websockets")
    from brx_mcp.mc.mock_node import MockNode

    class Forgets(MockNode):
        async def _session(self, ws):
            self.ring.clear()
            await super()._session(ws)

    passed, checks = _run(lambda url: _mock(url, Forgets), RESEND_WAIT_S=3.0)
    c = checks["resends an event MC did not get"]
    assert not passed and c.status == "FAIL" and "did not send seq" in c.wrong and "event_batch" in c.fix, c
