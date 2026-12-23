"""Offline tests for HOST DISCONNECTED banner ordering in brx_mcp.__main__._fieldstart."""

from __future__ import annotations

import asyncio
import sys
import types
from contextlib import redirect_stderr
from unittest.mock import patch

from brx_mcp import __main__ as cli


class _OrderRecorder:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.text = ""

    def write(self, s: str) -> int:
        self.text += s
        if "HOST DISCONNECTED" in s:
            self.events.append("banner")
        return len(s)

    def flush(self) -> None:
        pass


def _make_fake_ble(events: list[str], *, fail_on: str | None = None,
                   fail_disconnect: str | None = None):
    class FakeConnectionManager:
        def __init__(self) -> None:
            self.sessions: dict[str, str] = {}

        async def connect(self, addr: str, alias: str) -> None:
            if alias == fail_on:
                raise RuntimeError("connect failed")
            self.sessions[alias] = addr
            events.append(f"connect:{alias}")

        async def send(self, alias: str, cmd: str, reply_window_ms: int = 0) -> None:
            pass

        async def disconnect(self, alias: str) -> None:
            events.append(f"disconnect:{alias}")
            if alias == fail_disconnect:
                raise RuntimeError("link stuck")
            self.sessions.pop(alias, None)

    return types.SimpleNamespace(ConnectionManager=FakeConnectionManager)


def test_fieldstart_prints_host_disconnected_after_all_disconnects() -> None:
    rec = _OrderRecorder()
    fake_ble = _make_fake_ble(rec.events)

    async def _no_sleep(_s: float) -> None:
        pass

    with (
        patch.dict(sys.modules, {"brx_mcp.ble": fake_ble}),
        patch.object(cli.asyncio, "sleep", _no_sleep),
        redirect_stderr(rec),
    ):
        asyncio.run(cli._fieldstart(["AA:BB", "CC:DD"]))

    assert "banner" in rec.events
    banner_idx = rec.events.index("banner")
    assert rec.events.index("disconnect:p0") < banner_idx
    assert rec.events.index("disconnect:p1") < banner_idx


def test_fieldstart_failed_start_does_not_print_host_disconnected() -> None:
    rec = _OrderRecorder()
    fake_ble = _make_fake_ble(rec.events, fail_on="p1")

    async def _no_sleep(_s: float) -> None:
        pass

    try:
        with (
            patch.dict(sys.modules, {"brx_mcp.ble": fake_ble}),
            patch.object(cli.asyncio, "sleep", _no_sleep),
            redirect_stderr(rec),
        ):
            asyncio.run(cli._fieldstart(["AA:BB", "CC:DD"]))
        raise AssertionError("expected RuntimeError from failed connect")
    except RuntimeError as exc:
        assert "connect failed" in str(exc)

    assert "disconnect:p0" in rec.events
    assert "banner" not in rec.events


def test_fieldstart_reports_a_failed_disconnect_instead_of_the_banner() -> None:
    rec = _OrderRecorder()
    fake_ble = _make_fake_ble(rec.events, fail_disconnect="p0")

    async def _no_sleep(_s: float) -> None:
        pass

    with (
        patch.dict(sys.modules, {"brx_mcp.ble": fake_ble}),
        patch.object(cli.asyncio, "sleep", _no_sleep),
        redirect_stderr(rec),
    ):
        try:
            asyncio.run(cli._fieldstart(["AA:BB", "CC:DD"]))
            code = 0
        except SystemExit as exc:
            code = exc.code

    assert code == 1
    assert "disconnect:p1" in rec.events   # one failure does not stop the others
    assert "banner" not in rec.events
    assert "could not disconnect p0 (AA:BB): RuntimeError: link stuck" in rec.text
    assert "1 disconnect(s) failed: p0" in rec.text
    assert "fieldresults" in rec.text
