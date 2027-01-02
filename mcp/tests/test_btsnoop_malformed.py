"""Malformed btsnoop captures must not lose complete records."""

import contextlib
import io
import struct
import tempfile
from pathlib import Path

from brx_mcp.btsnoop import extract_att, parse_btsnoop


def _header(datalink=1002):
    return b"btsnoop\x00" + struct.pack(">II", 1, datalink)


def _record(payload, flags=0):
    header = struct.pack(">IIIIq", len(payload), len(payload), flags, 0, 0)
    return header + payload


def _parse(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "capture.log"
        path.write_bytes(data)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            packets = parse_btsnoop(path)
    return packets, stderr.getvalue()


def test_truncated_file_header_raises_clear_value_error():
    try:
        _parse(b"btsnoop\x00\x00\x00")
    except ValueError as exc:
        assert str(exc) == "truncated btsnoop file header: 10 of 16 bytes"
    else:
        raise AssertionError("expected ValueError for a truncated file header")


def test_truncated_record_payload_warns_and_keeps_complete_records():
    complete = b"\x02complete"
    truncated = _record(b"\x02partial")[:-3]
    packets, stderr = _parse(_header() + _record(complete) + truncated)
    assert [packet["data"] for packet in packets] == [complete]
    assert "warning: truncated btsnoop record payload" in stderr
    assert "5 of 8 payload bytes" in stderr
    assert "keeping 1 complete record(s)" in stderr


def test_truncated_record_header_warns_and_keeps_complete_records():
    complete = b"\x02complete"
    packets, stderr = _parse(_header() + _record(complete) + b"\x00" * 10)
    assert [packet["data"] for packet in packets] == [complete]
    assert "warning: truncated btsnoop record header" in stderr
    assert "10 of 24 bytes" in stderr
    assert "keeping 1 complete record(s)" in stderr


def test_non_acl_record_is_skipped_by_extract_att():
    event = b"\x04\x0e\x04\x01\x03\x0c\x00"
    packets, stderr = _parse(_header() + _record(event))
    assert [packet["data"] for packet in packets] == [event]
    assert extract_att(packets) == []
    assert stderr == ""


def test_header_only_capture_returns_no_packets_without_warning():
    packets, stderr = _parse(_header())
    assert packets == []
    assert stderr == ""
