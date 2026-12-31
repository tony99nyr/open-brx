"""Persistence: known-device registry and session capture files.

Everything lives under ~/.brx-mcp/ on whichever machine runs the server
(on Windows that is C:\\Users\\<you>\\.brx-mcp) -- unless `BRX_MCP_HOME` is
set, in which case that directory is used instead. The operator's real ~/.brx-mcp
is field evidence (F151-class finding, 2026-09-13: hundreds of test session-*.sqlite
files had to be sifted from the real ones by hand after a field night), so a test run
must never write into it.

TWO MECHANISMS KEEP IT OUT, and it is worth being exact about which covers what -- this
docstring used to claim that "every e2e boot" set `BRX_MCP_HOME`, and NONE of them did:

  * `BRX_MCP_HOME` is set by `mcp/run_tests.py` (before its first import, so every test
    and every subprocess inherits it) and by the Mission Control e2e boot in
    `webapp/mc/test/e2e/koth.mjs`. Those two, and no others.
  * everything else that boots MC for a test relies on `--demo` / `--ephemeral`, which
    fall back to a throwaway tempdir for the session store, the pieces shelf and the
    tunnel pidfile (`mc/__main__.py`) whether or not the env var is set.

A harness that is in neither group writes to the real home, by design and by default:
that is what a bench run IS.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any


def home_dir() -> Path:
    """The base directory for everything brx-mcp persists. `BRX_MCP_HOME` overrides
    the default `~/.brx-mcp` -- read fresh on every call (not baked in at import time)
    so a test that sets the env var before importing anything downstream of this module
    gets an isolated tree, and so does a subprocess that inherits the env var."""
    override = os.environ.get("BRX_MCP_HOME")
    return Path(override) if override else Path.home() / ".brx-mcp"


# ⚠ LEGACY, and the one thing in this module that does NOT follow the rule above: these three are
# resolved ONCE, at import, so a `BRX_MCP_HOME` set afterwards does not move them. They are kept because
# the bench modules that use them (`usbconsole.py`, the CLI's diag reports, `mc/pieces.py`) are
# monkeypatched by name in `tests/test_usbconsole.py` and `tests/test_rename_flow.py` -- patching
# `storage.BASE_DIR` is how those tests get an isolated tree, and that only works while the value is a
# module attribute read at call time.
#
# NEW CODE CALLS `home_dir()`, at the point of use. Anything that captures the path at import is a
# second rule in a module that has one, and it silently ignores an env var set later -- exactly how
# `mc/api.py`, `mc/tunnel.py` and `stage/stage.py` (which hardcoded `Path.home() / ".brx-mcp"`, worse
# still) kept writing into the real home after the isolation landed.
BASE_DIR = home_dir()
CAPTURES_DIR = BASE_DIR / "captures"
REGISTRY_PATH = BASE_DIR / "known-devices.json"


def ensure_dirs() -> None:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)


def load_registry() -> dict[str, Any]:
    if REGISTRY_PATH.exists():
        try:
            registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            devices = registry.get("devices") if isinstance(registry, dict) else None
            if isinstance(devices, list) and all(
                isinstance(device, dict) and isinstance(device.get("address"), str) for device in devices
            ):
                return registry
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass
        kept = move_aside_exclusive(REGISTRY_PATH)
        if kept is None:
            raise OSError(f"Cannot move damaged registry aside: {REGISTRY_PATH}")
        logging.getLogger(__name__).warning("Damaged device registry kept as %s; starting empty", kept)
    return {"devices": []}


def save_device(address: str, alias: str | None = None,
                generation: str | None = None, name: str | None = None) -> None:
    ensure_dirs()
    registry = load_registry()
    for dev in registry["devices"]:
        if dev["address"] == address:
            if alias:
                dev["alias"] = alias
            if generation:
                dev["generation"] = generation
            if name:
                dev["name"] = name
            break
    else:
        registry["devices"].append({
            "address": address, "alias": alias,
            "generation": generation, "name": name,
        })
    atomic_write_text(REGISTRY_PATH, json.dumps(registry, indent=2))


def atomic_write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Write `text` to `path` so a crash leaves either the old file or the new one, never a partial one:
    a uniquely named temp file in the same folder, fsynced, then renamed over the target.

    A symlink is followed (the temp file and the rename sit beside the real target, as `write_text` did).
    Permissions: an explicit `mode` wins; else an existing target keeps its mode; else a new file gets
    the umask default, as `write_text` gave."""
    import contextlib, os, stat, secrets
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            pass            # a new file: the kernel applies the umask to 0o666 below (never read or set the umask: it is process-wide)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    while True:
        tmp = str(path.parent / f"{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            fd = os.open(tmp, flags, 0o666 if mode is None else 0o600)
            break
        except FileExistsError:
            continue
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            with contextlib.suppress(OSError):
                os.chmod(tmp, mode)
        _replace_with_retry(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


_REPLACE_BUDGET_S = 1.0


def _replace_with_retry(src, dst, budget_s: float | None = None) -> None:
    """os.replace, retried for PermissionError only. On Windows a reader that has `dst` open makes the
    rename fail with a sharing violation for a moment. Bounded: re-raises once `budget_s` is spent."""
    import os, time
    deadline, delay = time.monotonic() + (_REPLACE_BUDGET_S if budget_s is None else budget_s), 0.01
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


def move_aside_exclusive(path: Path, label: str = "bad", budget_s: float | None = None) -> Path | None:
    """Move `path` to `<name>.<label>-<UTC stamp with ms>[-N]` without ever overwriting an existing file:
    the name is reserved with an exclusive create first, then the file is renamed over the placeholder (a
    rename keeps the file's mode). Returns the new path, or None when the move failed (the original is
    left where it was)."""
    import contextlib, os, time
    ns = time.time_ns()
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(ns // 10**9)) + f"{ns // 10**6 % 1000:03d}"
    n = 0
    while True:
        kept = path.with_name(f"{path.name}.{label}-{stamp}" + (f"-{n}" if n else ""))
        try:
            with open(kept, "xb"):
                pass
            break
        except FileExistsError:
            n += 1
        except OSError:
            return None
    try:
        _replace_with_retry(path, kept, budget_s)     # same bounded PermissionError retry as atomic_write_text
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(kept)
        return None
    return kept


def load_versioned(path: Path, version: int, key: str, log, empty: str) -> list | None:
    """Read a versioned JSON store `{"v": version, key: [rows]}` (a bare list or a dict with no `v` is the first
    shape). DRY review H2: the pieces and favourites stores each had a copy of this, and both swallowed a failed
    move-aside, so the next save overwrote the operator's file.

    Returns the rows; `[]` for no file; `[]` after a store from another MC version was kept as `<name>.v<tag>-<stamp>`
    (D15: never guessed at, never overwritten) or an unreadable one as `<name>.corrupt-<stamp>`; and None when that
    move failed: the caller must turn its saving off, as the session snapshot does. `empty` ends the log line."""
    import json
    import re
    if not path.exists():
        return []

    def aside(label: str, why: str) -> list | None:
        kept = move_aside_exclusive(path, label)
        if kept is None:
            log.error("%s %s, and it could not be moved aside: saving %s is OFF for this run", path.name, why, path.name)
            return None
        log.warning("%s %s: kept as %s; %s", path.name, why, kept, empty)
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return aside("corrupt", f"is unreadable ({e})")
    v = raw.get("v") if isinstance(raw, dict) else None
    if v is not None and v != version:
        tag = re.sub(r"[^0-9A-Za-z]", "", str(v))[:8] or "x"
        return aside(f"v{tag}", f"was saved by an MC with store version {v!r}; this MC reads {version} "
                                f"(restore it with the MC that wrote it)")
    rows = raw.get(key) if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return aside("corrupt", "is unreadable (expected a list)")
    return rows


def capture_path(label: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)
    return CAPTURES_DIR / f"{safe}.jsonl"


def list_captures() -> list[str]:
    ensure_dirs()
    return sorted(p.stem for p in CAPTURES_DIR.glob("*.jsonl"))


def diff_captures(file_a: str, file_b: str) -> dict[str, Any]:
    """Token-level diff of two capture files.

    Pairs up frames by command name and occurrence order, then reports which
    token positions differ — the workhorse for cracking $WEAP field meanings
    by diffing official-app captures that change one setting at a time.
    """
    from .protocol import command_name, tokenize

    def load(path_str: str) -> tuple[list[dict[str, Any]], list[str]]:
        path = Path(path_str)
        if not path.exists():
            labelled = capture_path(path_str)  # allow bare labels
            if not labelled.exists():
                raise FileNotFoundError(
                    f"capture file not found: {path_str} (also looked for {labelled})"
                )
            path = labelled
        lines = path.read_text(encoding="utf-8").splitlines()
        last = max((i for i, line in enumerate(lines) if line.strip()), default=-1)
        rows = []
        warnings = []
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                # A recording that stopped mid-line loses only that line.
                # A bad line with complete lines after it is real damage.
                if i == last:
                    warnings.append(f"{path.name}: skipped cut-off last line {i + 1}")
                else:
                    raise ValueError(
                        f"{path.name}: invalid JSON on line {i + 1}: {e.msg}"
                    ) from e
        return rows, warnings

    (rows_a, warnings_a), (rows_b, warnings_b) = load(file_a), load(file_b)

    def by_command(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        for r in rows:
            grouped.setdefault(command_name(r["raw"]), []).append(r["raw"])
        return grouped

    grouped_a, grouped_b = by_command(rows_a), by_command(rows_b)
    diffs: list[dict[str, Any]] = []
    for cmd in sorted(set(grouped_a) | set(grouped_b)):
        frames_a = grouped_a.get(cmd, [])
        frames_b = grouped_b.get(cmd, [])
        if len(frames_a) != len(frames_b):
            diffs.append({"command": cmd, "count_a": len(frames_a),
                          "count_b": len(frames_b),
                          "note": "frame count differs between captures"})
        for i, (fa, fb) in enumerate(zip(frames_a, frames_b)):
            if fa == fb:
                continue
            ta, tb = tokenize(fa), tokenize(fb)
            changed = [
                {"token_index": idx, "a": (ta[idx] if idx < len(ta) else None),
                 "b": (tb[idx] if idx < len(tb) else None)}
                for idx in range(max(len(ta), len(tb)))
                if (ta[idx] if idx < len(ta) else None)
                != (tb[idx] if idx < len(tb) else None)
            ]
            diffs.append({"command": cmd, "occurrence": i,
                          "frame_a": fa, "frame_b": fb,
                          "changed_tokens": changed})
    return {"file_a": file_a, "file_b": file_b,
            "frames_a": len(rows_a), "frames_b": len(rows_b), "diffs": diffs,
            "warnings": warnings_a + warnings_b}
