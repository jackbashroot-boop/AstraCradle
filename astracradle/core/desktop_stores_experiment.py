"""Hardened, non-destructive desktop state stores (Diagnostics, Hardware, Queue).

UNINTEGRATED experiment addressing the persistence and overwrite hazards found in
`private-ui/diagnostics.py`, `private-ui/hardware_store.py`, and
`private-ui/queue_store.py`:

1. Requires absolute `XDG_STATE_HOME` and fails closed on symlinked or
   group/world-accessible directories instead of calling `os.chmod` on unsafe dirs.
2. Uses `O_RDONLY | O_NOFOLLOW` + `fstat` (`S_ISREG`, owner UID, `0o077` mode,
   size bound) for all reads.
3. Never calls `unlink`.
4. `DiagnosticsLogSafe`: rotates `desktop.jsonl` into numbered immutable
   segments (`desktop.jsonl.1`, `desktop.jsonl.2`, ...) via Linux
   `renameat2(RENAME_NOREPLACE)` instead of overwriting `desktop.jsonl.1`.
5. `HardwareStoreSafe`: archives every prior verified `inventory.json` generation
   into `inventory_history/inventory-<seq>.json.bak` via `O_EXCL` before replacement
   so snapshots evicted from the 12-item inline summary are never lost.
6. `QueueStoreSafe`: archives every prior verified `queue.json` generation into
   `queue_history/queue-<seq>.json.bak` via `O_EXCL` before replacement so
   completed/terminal transitions never destroy the previous checkpoint.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import stat
import sys
import threading
import time
from typing import Any, Callable
import zipfile


RENAME_NOREPLACE = 1
_AT_FDCWD = -100

_libc_name = ctypes.util.find_library("c")
_libc = ctypes.CDLL(_libc_name, use_errno=True) if _libc_name else None
_SYS_renameat2 = 316 if sys.platform.startswith("linux") and os.uname().machine == "x86_64" else None


def rename_noreplace(src: Path, dst: Path) -> None:
    """Atomically renames `src` to `dst` failing with FileExistsError if `dst` exists."""
    src_b = os.fsencode(src)
    dst_b = os.fsencode(dst)
    if _libc is not None and hasattr(_libc, "renameat2"):
        fn = _libc.renameat2
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        rc = fn(_AT_FDCWD, src_b, _AT_FDCWD, dst_b, RENAME_NOREPLACE)
        if rc != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(src), None, str(dst))
        return
    if _libc is not None and _SYS_renameat2 is not None:
        rc = _libc.syscall(
            ctypes.c_long(_SYS_renameat2),
            ctypes.c_int(_AT_FDCWD),
            ctypes.c_char_p(src_b),
            ctypes.c_int(_AT_FDCWD),
            ctypes.c_char_p(dst_b),
            ctypes.c_uint(RENAME_NOREPLACE),
        )
        if rc != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(src), None, str(dst))
        return
    raise RuntimeError("Linux renameat2(RENAME_NOREPLACE) is required")


def _resolve_state_root(custom_root: Path | None = None) -> Path:
    if custom_root is not None:
        root = Path(custom_root)
    else:
        env_val = os.environ.get("XDG_STATE_HOME")
        root = Path(env_val) if env_val else (Path.home() / ".local" / "state")
    if not root.is_absolute():
        raise ValueError("XDG_STATE_HOME must be an absolute path")
    return root / "scryvane-private-desktop"


def _ensure_private_dir(directory: Path) -> Path:
    if not directory.is_absolute():
        raise ValueError("State directory path must be absolute")
    for parent in (directory, *directory.parents):
        if parent.exists() and parent.is_symlink():
            raise PermissionError(f"Refusing symlinked directory component: {parent}")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    st = directory.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise PermissionError(f"Directory is not owned by current user: {directory}")
    if st.st_mode & 0o077:
        raise PermissionError(f"Directory has unsafe group/world permissions ({oct(st.st_mode & 0o777)}): {directory}")
    return directory


def _fsync_dir(directory: Path) -> None:
    dfd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _read_verified_bytes(path: Path, max_bytes: int) -> tuple[bytes, os.stat_result] | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or (st.st_mode & 0o077) != 0:
            raise PermissionError(f"File is not a private regular file owned by current user: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds size limit ({st.st_size} > {max_bytes}): {path}")
        with os.fdopen(fd, "rb") as f:
            fd = -1
            data = f.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"File exceeds size limit: {path}")
        return data, st
    finally:
        if fd >= 0:
            os.close(fd)


def _write_new_exclusive_file(path: Path, data: bytes) -> None:
    flags = (
        os.O_CREAT
        | os.O_EXCL
        | os.O_WRONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    finally:
        if fd >= 0:
            os.close(fd)


def _archive_prior_generation(history_dir: Path, prefix: str, suffix: str, raw_bytes: bytes) -> Path:
    _ensure_private_dir(history_dir)
    seq = 1
    while True:
        candidate = history_dir / f"{prefix}-{seq:06d}{suffix}"
        try:
            _write_new_exclusive_file(candidate, raw_bytes)
            _fsync_dir(history_dir)
            return candidate
        except FileExistsError:
            seq += 1


def _publish_with_archive(
    dest: Path,
    new_bytes: bytes,
    *,
    history_dir: Path,
    archive_prefix: str,
    archive_suffix: str = ".json.bak",
    max_bytes: int,
) -> Path | None:
    """Publishes `new_bytes` to `dest` without losing any prior verified file content."""
    parent = _ensure_private_dir(dest.parent)
    if dest.is_symlink():
        raise PermissionError(f"Refusing symlink destination: {dest}")

    prior = _read_verified_bytes(dest, max_bytes=max_bytes)
    if prior is not None and prior[0] == new_bytes:
        return None  # Idempotent no-op

    archived_path: Path | None = None
    prior_st: os.stat_result | None = None
    if prior is not None:
        prior_bytes, prior_st = prior
        archived_path = _archive_prior_generation(history_dir, archive_prefix, archive_suffix, prior_bytes)

    # Allocate unique staging file via O_EXCL
    stage_seq = 1
    while True:
        stage_path = parent / f".{dest.name}.stage-{os.getpid()}-{stage_seq}"
        try:
            _write_new_exclusive_file(stage_path, new_bytes)
            break
        except FileExistsError:
            stage_seq += 1

    if prior_st is None:
        # Initial publication: must use RENAME_NOREPLACE so a concurrent creator is never overwritten
        rename_noreplace(stage_path, dest)
        _fsync_dir(parent)
        return None

    # Verify target stat signature did not change since archiving
    cur_st = dest.lstat()
    if (
        not stat.S_ISREG(cur_st.st_mode)
        or cur_st.st_ino != prior_st.st_ino
        or cur_st.st_dev != prior_st.st_dev
        or cur_st.st_size != prior_st.st_size
        or cur_st.st_mtime_ns != prior_st.st_mtime_ns
    ):
        raise RuntimeError(f"Concurrent modification detected on {dest}; staging preserved at {stage_path}")

    os.replace(stage_path, dest)
    _fsync_dir(parent)
    return archived_path


# ----------------------------------------------------------------------
# 1. Hardened Diagnostics Log (Non-Overwriting Rotation via RENAME_NOREPLACE)
# ----------------------------------------------------------------------
class DiagnosticsLogSafe:
    LIMIT = 1024 * 1024
    MAX_ENTRY_BYTES = 8192

    def __init__(self, state_root: Path | None = None) -> None:
        self._state_root = state_root
        self._lock = threading.Lock()

    def directory(self) -> Path:
        return _ensure_private_dir(_resolve_state_root(self._state_root))

    def _rotate_noreplace(self, primary: Path, parent: Path) -> Path:
        seq = 1
        while True:
            archive = parent / f"desktop.jsonl.{seq}"
            if archive.exists() or archive.is_symlink():
                seq += 1
                continue
            try:
                rename_noreplace(primary, archive)
                _fsync_dir(parent)
                return archive
            except FileExistsError:
                seq += 1

    def write(self, event: str, **fields: Any) -> bool:
        try:
            d = self.directory()
            p = d / "desktop.jsonl"
            entry = {
                "time_utc": datetime.now(timezone.utc).isoformat(),
                "event": str(event)[:80],
                **fields,
            }
            data = (json.dumps(entry, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
            if len(data) > self.MAX_ENTRY_BYTES:
                raise ValueError("diagnostic entry too long")

            with self._lock:
                if p.is_symlink():
                    raise PermissionError("unsafe diagnostics file symlink")
                if p.exists():
                    st = p.lstat()
                    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or (st.st_mode & 0o077) != 0:
                        raise PermissionError("unsafe diagnostics file")
                    if st.st_size + len(data) > self.LIMIT:
                        self._rotate_noreplace(p, d)

                fd = os.open(
                    p,
                    os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                    0o600,
                )
                try:
                    st_fd = os.fstat(fd)
                    if not stat.S_ISREG(st_fd.st_mode) or st_fd.st_uid != os.getuid():
                        raise PermissionError("not a regular owned file")
                    os.fchmod(fd, 0o600)
                    os.write(fd, data)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            return True
        except (OSError, ValueError, TypeError):
            return False

    def list_segments(self) -> list[Path]:
        d = self.directory()
        segments: list[Path] = []
        primary = d / "desktop.jsonl"
        if primary.exists() and not primary.is_symlink():
            segments.append(primary)
        rotated = sorted(
            (p for p in d.glob("desktop.jsonl.*") if not p.is_symlink() and p.name.split(".")[-1].isdigit()),
            key=lambda p: int(p.name.split(".")[-1]),
        )
        segments.extend(rotated)
        return segments

    def export_zip(self, dest_dir: Path) -> Path:
        dest_dir = _ensure_private_dir(Path(dest_dir))
        segments = self.list_segments()
        if not segments:
            raise FileNotFoundError("No desktop diagnostic logs yet.")
        seq = 1
        while True:
            zip_path = dest_dir / f"scryvane-private-desktop-diagnostics-{int(time.time())}-{os.getpid()}-{seq}.zip"
            try:
                fd = os.open(
                    zip_path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                    0o600,
                )
                break
            except FileExistsError:
                seq += 1
        with os.fdopen(fd, "wb") as stream:
            with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as zf:
                for seg in segments:
                    verified = _read_verified_bytes(seg, max_bytes=self.LIMIT + self.MAX_ENTRY_BYTES)
                    if verified is not None:
                        zf.writestr(seg.name, verified[0])
                zf.writestr(
                    "README.txt",
                    "Desktop client diagnostics only. Review the contents before sharing.\n",
                )
            stream.flush()
            os.fsync(stream.fileno())
        _fsync_dir(dest_dir)
        return zip_path


# ----------------------------------------------------------------------
# 2. Hardened Hardware Inventory Store (No-Loss History & O_EXCL Archiving)
# ----------------------------------------------------------------------
class HardwareStoreSafe:
    INTERVAL = 4 * 60 * 60
    MAX_STORE = 2_000_000

    def __init__(self, state_root: Path | None = None) -> None:
        self._state_root = state_root

    def directory(self) -> Path:
        return _ensure_private_dir(_resolve_state_root(self._state_root) / "hardware-library")

    def path(self) -> Path:
        return self.directory() / "inventory.json"

    def history_dir(self) -> Path:
        return _ensure_private_dir(self.directory() / "inventory_history")

    def load(self, custom_path: Path | None = None) -> dict[str, Any]:
        target = Path(custom_path) if custom_path is not None else self.path()
        _ensure_private_dir(target.parent)
        res = _read_verified_bytes(target, max_bytes=self.MAX_STORE)
        if res is None:
            return {}
        data = json.loads(res[0].decode("utf-8"))
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise ValueError("invalid inventory")
        return data

    def refresh(
        self,
        collector: Callable[[], dict[str, Any]],
        *,
        custom_path: Path | None = None,
        now: float | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        target = Path(custom_path) if custom_path is not None else self.path()
        hist_dir = _ensure_private_dir(target.parent / "inventory_history")
        prev = self.load(target)
        now_ts = time.time() if now is None else float(now)
        oldtime = prev.get("refreshed_at", 0)
        if prev and not force and isinstance(oldtime, (float, int)) and 0 <= now_ts - oldtime < self.INTERVAL:
            return prev
        if collector is None:
            raise ValueError("collector required")
        current = collector()
        if not isinstance(current, dict) or current.get("schema") != 1:
            raise ValueError("invalid collection result")
        history = prev.get("history", [])
        if not isinstance(history, list):
            raise ValueError("invalid history")
        old = prev.get("current")
        if isinstance(old, dict) and old != current:
            history = (history + [{"refreshed_at": oldtime, "inventory": old}])[-12:]
        result = {"schema": 1, "refreshed_at": now_ts, "current": current, "history": history}
        raw = json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")
        if len(raw) > self.MAX_STORE:
            raise ValueError("inventory too large")
        _publish_with_archive(
            target,
            raw,
            history_dir=hist_dir,
            archive_prefix="inventory",
            archive_suffix=".json.bak",
            max_bytes=self.MAX_STORE,
        )
        return result


# ----------------------------------------------------------------------
# 3. Hardened Queue Checkpoint Store (Preserves Prior Checkpoint Generations)
# ----------------------------------------------------------------------
class QueueStoreSafe:
    MAX_BYTES = 1024 * 1024
    MAX_ITEMS = 100
    TERMINAL = frozenset(("done", "failed", "timeout", "killed", "rejected", "cancelled"))
    STATES = TERMINAL | frozenset(
        ("pending", "reviewing", "submitting", "awaiting approval", "running", "archiving", "unknown")
    )

    def __init__(self, state_root: Path | None = None) -> None:
        self._state_root = state_root

    def directory(self) -> Path:
        return _ensure_private_dir(_resolve_state_root(self._state_root))

    def path(self) -> Path:
        return self.directory() / "queue.json"

    def history_dir(self) -> Path:
        return _ensure_private_dir(self.directory() / "queue_history")

    @classmethod
    def _clean(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValueError("invalid queue record")
        action = item.get("action")
        body = item.get("body")
        status = item.get("status")
        tid = item.get("task_id")
        if not isinstance(action, dict) or not isinstance(body, dict) or status not in cls.STATES:
            raise ValueError("invalid queue record")
        aid = action.get("id")
        args = body.get("args")
        if (
            not isinstance(aid, str)
            or not 1 <= len(aid) <= 160
            or body.get("action_id") != aid
            or not isinstance(args, dict)
            or len(args) > 32
            or "confirm_token" in body
        ):
            raise ValueError("invalid queue action")
        if any(
            not isinstance(k, str) or not isinstance(v, str) or len(k) > 128 or len(v) > 4096
            for k, v in args.items()
        ):
            raise ValueError("invalid queue arguments")
        if tid is not None and (not isinstance(tid, str) or not 1 <= len(tid) <= 64):
            raise ValueError("invalid task id")
        label = action.get("label", aid)
        description = action.get("description", "")
        if not isinstance(label, str) or len(label) > 512 or not isinstance(description, str) or len(description) > 4096:
            raise ValueError("invalid action metadata")
        safe_action = {
            "id": aid,
            "label": label,
            "description": description,
            "mutating": action.get("mutating") is True,
            "network": action.get("network") is True,
        }
        return {
            "action": safe_action,
            "body": {"action_id": aid, "args": dict(args)},
            "status": status,
            "task_id": tid,
        }

    def save(self, items: list[dict[str, Any]]) -> Path | None:
        if not isinstance(items, list) or len(items) > self.MAX_ITEMS:
            raise ValueError("queue size limit")
        if any(not isinstance(x, dict) for x in items):
            raise ValueError("invalid queue record")
        cleaned_all = [self._clean(x) for x in items]
        records = [x for x in cleaned_all if x["status"] not in self.TERMINAL]
        encoded = json.dumps({"version": 1, "items": records}, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        if len(encoded) > self.MAX_BYTES:
            raise ValueError("queue file too large")
        return _publish_with_archive(
            self.path(),
            encoded,
            history_dir=self.history_dir(),
            archive_prefix="queue",
            archive_suffix=".json.bak",
            max_bytes=self.MAX_BYTES,
        )

    def load(self) -> list[dict[str, Any]]:
        res = _read_verified_bytes(self.path(), max_bytes=self.MAX_BYTES)
        if res is None:
            return []
        obj = json.loads(res[0].decode("ascii"))
        if (
            not isinstance(obj, dict)
            or obj.get("version") != 1
            or not isinstance(obj.get("items"), list)
            or len(obj["items"]) > self.MAX_ITEMS
        ):
            raise ValueError("invalid queue file")
        result: list[dict[str, Any]] = []
        for raw in obj["items"]:
            item = self._clean(raw)
            if item["status"] in self.TERMINAL:
                continue
            if item["status"] != "pending":
                item["status"] = "unknown"
            result.append(item)
        return result
