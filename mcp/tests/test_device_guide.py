"""docs/build-a-device.md: every JSON example must still pass the MC validator, so that the guide cannot rot.

`envelope.py` has no dependencies, so this runs under system python too. The frame guard in the guide is checked
against the deny rule as well.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from _skip import needs
from brx_mcp.mc import envelope as E
from brx_mcp.protocol import ALL_DENIED_COMMANDS, deny_reason

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "build-a-device.md"
NODE_KINDS = ("hello", "bind", "time_req", "status", "ack_config", "event", "event_batch")


def _examples() -> list[dict]:
    return [json.loads(b) for b in re.findall(r"^```json\n(.*?)^```", GUIDE.read_text(encoding="utf-8"), re.M | re.S)]


def test_every_example_is_a_valid_message():
    for env in _examples():
        E.validate(env, direction="node" if env["kind"] in NODE_KINDS else "mc")


def test_the_guide_shows_every_message_of_the_sequence():
    examples = _examples()
    kinds = {e["kind"] for e in examples}
    missing = {*NODE_KINDS, "welcome", "time_res", "assign", "tutorial", "config", "start", "ack", "control",
               "result"} - kinds
    assert not missing, missing
    events = {e["body"]["type"] for e in examples if e["kind"] == "event"}
    assert events >= {"hit_taken", "death", "respawn"}, events


def test_only_events_carry_a_seq():
    for env in _examples():
        assert ("seq" in env) == (env["kind"] == "event"), env["kind"]


def _guard_source() -> str:
    return re.findall(r"^```cpp\n(.*?)^```", GUIDE.read_text(encoding="utf-8"), re.M | re.S)[0]


def test_the_frame_guard_lists_every_denied_command():
    table = _guard_source().split("DENIED[] = {")[1].split("};")[0]
    assert set(re.findall(r'"([^"]+)"', table)) == set(ALL_DENIED_COMMANDS)


def test_the_frame_guard_refuses_what_the_phone_refuses():
    """The snippet, compiled, against the cases of app/test/engine.test.mjs and the Python deny rule."""
    compiler = shutil.which("g++") or shutil.which("c++")
    needs(compiler, "a C++ compiler")
    assert compiler
    refused = ["$DPLAY,A10,4,*", "$dplay,A10,4,*", "$FACTORY,*", "$FACTORY*", "$ FACTORY ,*", "$!FSFORMAT,*",
               "$^RESET,*", "$&FWRNAME,*", "$CLEARDEVICE,*", "$\u00a0FACTORY,*", "$FACTORY\u3000,*", *[f"${w},*" for w in sorted(ALL_DENIED_COMMANDS)]]
    allowed = ["$PLAY,U37,3,10,,,,,*", "$CLEAR,*", "$SP,99,*", "$SPAWN,,*", "$HLED,1,0,,,10,,*"]
    assert all(deny_reason(f) for f in refused) and not any(deny_reason(f) for f in allowed)
    stricter = ["FACTORY", "$PLAY,A,*$FACTORY,*", "$$FACTORY,*"]
    cases = refused + stricter + allowed
    main = ('#include <stdio.h>\nint main(int c, char **v) {\n'
            '  for (int i = 1; i < c; i++) putchar(denied_frame(v[i]) ? \'1\' : \'0\');\n  return 0;\n}\n')
    with tempfile.TemporaryDirectory() as tmp:
        src, exe = Path(tmp, "guard.cpp"), Path(tmp, "guard")
        src.write_text(_guard_source() + main, encoding="utf-8")
        subprocess.run([compiler, "-Wall", "-Werror", "-o", str(exe), str(src)], check=True)
        got = subprocess.run([str(exe), *cases], check=True, capture_output=True, text=True).stdout
    want = "1" * len(refused + stricter) + "0" * len(allowed)
    assert got == want, [c for c, g, w in zip(cases, got, want) if g != w]
