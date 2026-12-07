"""Field Wi-Fi credentials kept beside the MC home, outside session evidence."""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import cast

from ..storage import atomic_write_text, home_dir


def _path() -> Path:
    return home_dir() / "field_wifi.json"


def validate(ssid: object, password: object) -> dict[str, str]:
    try:
        valid_name = (isinstance(ssid, str) and 1 <= len(ssid.encode("utf-8")) <= 32
                      and not any(unicodedata.category(c) == "Cc" for c in ssid))
    except UnicodeError:
        valid_name = False
    if not valid_name:
        raise ValueError("Wi-Fi name must be 1 to 32 UTF-8 bytes with no control characters")
    if not isinstance(password, str) or (password != "" and
            (not 8 <= len(password) <= 63 or any(not 32 <= ord(c) <= 126 for c in password))):
        raise ValueError("Wi-Fi password must be empty for an open network or 8 to 63 printable ASCII characters")
    return {"ssid": cast(str, ssid), "password": password}   # ssid: a str, checked above


def load(path: Path | None = None) -> dict[str, str] | None:
    try:
        data = json.loads((path or _path()).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return validate(data.get("ssid"), data.get("password"))
    except (OSError, ValueError, UnicodeError):
        return None


def save(ssid: object, password: object, path: Path | None = None) -> dict[str, str]:
    data = validate(ssid, password)
    atomic_write_text(path or _path(), json.dumps(data, ensure_ascii=False), mode=0o600)
    return data


def clear(path: Path | None = None) -> None:
    (path or _path()).unlink(missing_ok=True)
