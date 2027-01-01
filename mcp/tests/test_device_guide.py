"""docs/build-a-device.md: every JSON example must still pass the MC validator, so that the guide cannot rot.

`envelope.py` has no dependencies, so this runs under system python too.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from brx_mcp.mc import envelope as E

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
