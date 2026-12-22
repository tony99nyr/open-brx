"""Tests for pure helper functions in brx_mcp.protocol."""

from brx_mcp.protocol import (
    command_name,
    extract_frames,
    is_known_safe,
    parse_alcd,
    parse_event,
    parse_version,
    parse_volts,
    tokenize,
    validate_frame,
)


def test_command_name_strips_only_one_dollar() -> None:
    assert command_name("$GLED,1,2,3,*") == "GLED"
    assert command_name("$PING,*") == "PING"
    assert command_name("$$PING,*") == "$PING"
    assert command_name("$!DFP,PONG,*") == "PONG"
    assert command_name("$$!DFP,PONG,*") == "$!DFP"
    assert command_name("PING,*") == "PING"


def test_is_known_safe() -> None:
    assert is_known_safe("$PING,*") is True
    assert is_known_safe("$GLED,1,2,3,*") is True
    assert is_known_safe("$$PING,*") is False
    assert is_known_safe("$UNKNOWN_CMD,*") is False


def test_tokenize_and_validate_frame() -> None:
    assert tokenize("$GLED,1,2,*") == ["GLED", "1", "2"]
    assert tokenize("  $PING,*  ") == ["PING"]
    assert validate_frame("$PING,*") is None
    assert validate_frame("$GLED,1,2,3,*") is None
    assert validate_frame("PING,*") == "frame must start with '$'"
    assert validate_frame("$PING") == "frame must end with ',*'"


def test_parse_helpers() -> None:
    alcd = parse_alcd("$ALCD,10,100,2,30,15,*")
    assert alcd["mag"] == 10
    assert alcd["slot"] == 2
    assert alcd["reserve"] == 30
    assert alcd["heat"] == 15
    assert alcd["overheating"] is True
    assert parse_alcd("$PING,*") == {}

    volts = parse_volts("$VOLTS,7662,3921,55,70,*")
    assert volts["pack_mv"] == 7662
    assert volts["cell_mv"] == 3921
    assert volts["pack_v"] == 7.662
    assert volts["cell_v"] == 3.921
    assert parse_volts("$PING,*") == {}

    ver = parse_version("$VERSION,v4.32,?,4,,devhost.03,*")
    assert ver["firmware"] == "v4.32"
    assert ver["host_image"] == "devhost.03"
    assert ver["is_devhost"] is True
    assert parse_version("$PING,*") == {}


def test_parse_event_and_extract_frames() -> None:
    ev = parse_event("$HP,80,20,10,*")
    assert ev["command"] == "HP"
    assert ev["hp"] == 80
    assert ev["armor"] == 20
    assert ev["shield"] == 10
    assert ev["died"] is False

    frames, rem = extract_frames("noise$PING,*$ALCD,1,2$BUT,0,1,*$PARTIAL")
    assert frames == ["$PING,*", "$ALCD,1,2", "$BUT,0,1,*"]
    assert rem == "$PARTIAL"
