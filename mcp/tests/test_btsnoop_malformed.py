"""Malformed btsnoop captures fail clearly or are skipped."""

import struct
import tempfile
from pathlib import Path

from brx_mcp.btsnoop import extract_att, parse_btsnoop

HEADER = b"btsnoop\x00" + struct.pack(">II", 1, 1002)


def _parse(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "capture.log"
        path.write_bytes(data)
        return parse_btsnoop(path)


def _expect_truncated(data, message):
    try:
        _parse(data)
    except ValueError as exc:
        assert message in str(exc), exc
    else:
        raise AssertionError(f"expected ValueError: {message}")


def test_truncated_header_raises_clear_error():
    _expect_truncated(b"btsnoop\x00", "truncated btsnoop header")


def test_record_shorter_than_stated_length_raises():
    record = struct.pack(">IIIiq", 10, 10, 0, 0, 0) + b"\x02\x00"
    _expect_truncated(HEADER + record, "truncated btsnoop record")


def test_non_acl_packet_is_skipped():
    packet = b"\x04\x0e\x04\x01\x03\x0c\x00"  # HCI event, not ACL data
    record = struct.pack(">IIIiq", len(packet), len(packet), 0, 0, 0) + packet
    packets = _parse(HEADER + record)
    assert len(packets) == 1
    assert extract_att(packets) == []
