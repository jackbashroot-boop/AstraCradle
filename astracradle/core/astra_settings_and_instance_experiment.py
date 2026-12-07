"""Hardened Astra atomic_write_json_safe, UserSettingsProfileManagerSafe, and SingleInstanceManagerSafe.

Fixes:
1. SingleInstanceManager PID-reuse arbitrary process termination hazard: verifies both
   `is_gui_cmdline(proc.cmdline())` AND `/proc/<pid>/stat` `starttime_ticks` before considering
   `lock_pid` an active AstraCradle instance, and replaces `unlink` with non-destructive lock state archival.
2. UserSettingsProfileManager self-clobbering `.bak` overwrite: preserves the *previous*
   `user_settings_profile.json` generation into `.bak` and archives all prior generations into
   `settings_profile_history/` via `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`, with zero `unlink` calls.
3. runtime_utils.atomic_write_json predictable `.tmp` symlink vulnerability and `.bak` overwrite:
   uses cryptographic random staging names with `O_CREAT | O_EXCL | O_NOFOLLOW` at mode `0o600`
   before `os.replace`, and preserves the prior target file into `bak_path` and `history_dir`.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import time
from typing import Any

import psutil

from astracradle import __version__
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import utc_now_iso
from astracradle.core.settings_profile import SettingsScanReport, UserSettingsProfileManager
from astracradle.core.single_instance import SingleInstanceManager
try:
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
except ImportError:
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )


def _read_proc_starttime_ticks(pid: int, *, proc_root: Path = Path("/proc")) -> int | None:
    """Reads Linux `/proc/<pid>/stat` field 22 (`starttime` in clock ticks since boot) without following symlinks."""
    if pid <= 0:
        return None
    stat_path = proc_root / str(pid) / "stat"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(stat_path, flags)
    except OSError:
        return None
    try:
        raw = os.read(fd, 4096)
    except OSError:
        return None
    finally:
        os.close(fd)
    text = raw.decode("utf-8", errors="replace").strip()
    rparen = text.rfind(")")
    if rparen < 0:
        return None
    after = text[rparen + 2 :].split()
    # Field 3 is state (index 0 in `after`), so field 22 (`starttime`) is index 19 in `after`
    if len(after) <= 19:
        return None
    try:
        return int(after[19], 10)
    except ValueError:
        return None


def _next_exclusive_archive_path(history_dir: Path, prefix: str, suffix: str = ".json.bak") -> Path:
    _ensure_safe_dir(history_dir)
    seq = 1
    while True:
        candidate = history_dir / f"{prefix}-{seq:06d}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        seq += 1


def _archive_bytes_exclusively(history_dir: Path, prefix: str, data: bytes, suffix: str = ".json.bak") -> Path:
    _ensure_safe_dir(history_dir)
    seq = 1
    while True:
        candidate = history_dir / f"{prefix}-{seq:06d}{suffix}"
        try:
            _write_exclusive_bytes(candidate, data)
            _fsync_dir(history_dir)
            return candidate
        except FileExistsError:
            seq += 1


def atomic_write_json_safe(
    path: Path,
    payload: Any,
    *,
    bak_path: Path | None = None,
    history_dir: Path | None = None,
    chmod_0600: bool = True,
    indent: int = 2,
) -> Path | None:
    """Atomically serializes JSON to `path` with O_EXCL | O_NOFOLLOW staging at mode 0o600,
    preserving the *previous* content of `path` into `bak_path` and `history_dir`."""
    _ensure_safe_dir(path.parent)
    h_dir = history_dir or (path.parent / f"{path.stem}_history")
    _ensure_safe_dir(h_dir)

    archived_path: Path | None = None
    prior_bytes: bytes | None = None

    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None

    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing to replace non-regular file: {path}")
        prior_bytes = _read_regular_file_nofollow(path)
        archived_path = _archive_bytes_exclusively(h_dir, path.stem, prior_bytes)

    if bak_path is not None and prior_bytes is not None:
        _ensure_safe_dir(bak_path.parent)
        try:
            bak_st = os.lstat(bak_path)
        except FileNotFoundError:
            bak_st = None
        if bak_st is not None:
            if not stat.S_ISREG(bak_st.st_mode):
                raise StateStoreSecurityError(f"Refusing to replace non-regular backup file: {bak_path}")
            old_bak_bytes = _read_regular_file_nofollow(bak_path)
            if old_bak_bytes != prior_bytes:
                _archive_bytes_exclusively(h_dir, f"{path.stem}-bak", old_bak_bytes)
        bak_stage = bak_path.parent / f".{bak_path.name}.stage-{secrets.token_hex(12)}.tmp"
        _write_exclusive_bytes(bak_stage, prior_bytes)
        os.replace(bak_stage, bak_path)
        _fsync_dir(bak_path.parent)

    raw = (json.dumps(payload, indent=indent, sort_keys=True) + "\n").encode("utf-8")
    stage = path.parent / f".{path.name}.stage-{secrets.token_hex(12)}.tmp"
    _write_exclusive_bytes(stage, raw)
    if not chmod_0600 and os.name == "posix":
        os.chmod(stage, 0o644)
    os.replace(stage, path)
    _fsync_dir(path.parent)
    return archived_path


class UserSettingsProfileManagerSafe(UserSettingsProfileManager):
    """Hardened UserSettingsProfileManager that preserves previous generations in `.bak` and
    `settings_profile_history/`, validates files with `O_RDONLY | O_NOFOLLOW`, and never calls `unlink`."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        super().__init__(cfg_mgr, journal)
        self.history_dir = self.cfg_mgr.state_dir / "settings_profile_history"
        self.reload_marker_history_dir = self.cfg_mgr.state_dir / "reload_marker_history"
        self.last_scan_history_dir = self.cfg_mgr.state_dir / "last_settings_scan_history"

    def save_profile(
        self,
        cfg: AppConfig,
        *,
        source: str = "user_save",
        mark_post_update_reload: bool = False,
        build_sha: str = "",
    ) -> Path:
        self.cfg_mgr.ensure_directories()
        clean_cfg = self.cfg_mgr._sanitize_config(asdict(cfg))
        settings_dict = asdict(clean_cfg)
        digest = self._canonical_sha256(settings_dict)
        envelope = {
            "schema_version": self.SCHEMA_VERSION,
            "app_version": __version__,
            "build_sha": str(build_sha or "")[:40],
            "saved_at": utc_now_iso(),
            "source": str(source or "user_save"),
            "sha256": digest,
            "pending_post_update_reload": bool(mark_post_update_reload),
            "settings": settings_dict,
        }
        atomic_write_json_safe(
            self.profile_path,
            envelope,
            bak_path=self.profile_bak_path,
            history_dir=self.history_dir,
            chmod_0600=True,
        )
        # On the very first save when .bak does not exist yet, initialize .bak Exclusively
        if not self.profile_bak_path.exists() and not self.profile_bak_path.is_symlink():
            first_bytes = _read_regular_file_nofollow(self.profile_path)
            _write_exclusive_bytes(self.profile_bak_path, first_bytes)
            _fsync_dir(self.profile_bak_path.parent)

        if mark_post_update_reload:
            marker = {
                "pending": True,
                "marked_at": utc_now_iso(),
                "profile_path": str(self.profile_path),
                "expected_sha256": digest,
                "source": str(source or "github_update"),
            }
            atomic_write_json_safe(
                self.reload_marker_path,
                marker,
                history_dir=self.reload_marker_history_dir,
                chmod_0600=True,
            )
        return self.profile_path

    def has_pending_post_update_reload(self) -> bool:
        try:
            st = os.lstat(self.reload_marker_path)
        except FileNotFoundError:
            return False
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode):
            return False
        try:
            raw = _read_regular_file_nofollow(self.reload_marker_path)
            data = json.loads(raw.decode("utf-8"))
            return isinstance(data, dict) and bool(data.get("pending"))
        except Exception:
            return False

    def clear_post_update_reload_marker(self) -> None:
        """Clears the pending reload state non-destructively (zero unlink calls)."""
        try:
            st = os.lstat(self.reload_marker_path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular reload marker: {self.reload_marker_path}")
        marker = {
            "pending": False,
            "cleared_at": utc_now_iso(),
            "profile_path": str(self.profile_path),
        }
        atomic_write_json_safe(
            self.reload_marker_path,
            marker,
            history_dir=self.reload_marker_history_dir,
            chmod_0600=True,
        )

    def _quarantine_corrupt_profile(self, bad_path: Path) -> None:
        try:
            st = os.lstat(bad_path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing to quarantine non-regular file: {bad_path}")
        raw = _read_regular_file_nofollow(bad_path)
        self.cfg_mgr.ensure_directories()
        _archive_bytes_exclusively(self.cfg_mgr.quarantine_dir, "corrupt_settings", raw, suffix=".json")

    def _record_last_scan(self, report: SettingsScanReport) -> None:
        try:
            payload = {
                "timestamp": utc_now_iso(),
                "ok": report.ok,
                "safe_to_load": report.safe_to_load,
                "source_path": report.source_path,
                "recovered_from_backup": report.recovered_from_backup,
                "checksum_verified": report.checksum_verified,
                "errors": list(report.errors),
                "warnings": list(report.warnings),
                "repairs": list(report.repairs),
                "summary": report.summary(),
            }
            atomic_write_json_safe(
                self.last_scan_path,
                payload,
                history_dir=self.last_scan_history_dir,
                chmod_0600=True,
            )
        except Exception:
            pass

    def load_last_scan_status(self) -> dict[str, Any] | None:
        try:
            st = os.lstat(self.last_scan_path)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        try:
            raw = _read_regular_file_nofollow(self.last_scan_path)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def scan_and_reload_after_update(
        self,
        current_cfg: AppConfig | None = None,
        *,
        force: bool = False,
        keep_startup_reload_marker: bool = False,
        strict_checksum: bool = False,
    ) -> tuple[bool, AppConfig, SettingsScanReport]:
        """Scans user_settings_profile.json without letting ConfigManager.load()/save() clobber it first."""
        prev_skip = getattr(self.cfg_mgr, "_skip_profile_sync", False)
        self.cfg_mgr._skip_profile_sync = True
        try:
            base_cfg = current_cfg if current_cfg is not None else self.cfg_mgr.load()
            return super().scan_and_reload_after_update(
                base_cfg,
                force=force,
                keep_startup_reload_marker=keep_startup_reload_marker,
                strict_checksum=strict_checksum,
            )
        finally:
            self.cfg_mgr._skip_profile_sync = prev_skip


class SingleInstanceManagerSafe(SingleInstanceManager):
    """Hardened SingleInstanceManager that verifies both `is_gui_cmdline` and Linux `/proc/<pid>/stat`
    `starttime_ticks` to defeat PID reuse, and archives lock state transitions with zero `unlink` calls."""

    def __init__(self, cfg_mgr: ConfigManager, *, proc_root: Path = Path("/proc")) -> None:
        super().__init__(cfg_mgr)
        self.proc_root = proc_root
        self.history_dir = cfg_mgr.state_dir / "instance_lock_history"

    def read_lock_record(self) -> dict[str, Any] | None:
        try:
            st = os.lstat(self.lock_path)
        except FileNotFoundError:
            return None
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        try:
            raw = _read_regular_file_nofollow(self.lock_path, max_bytes=16384)
            doc = json.loads(raw.decode("utf-8"))
            return doc if isinstance(doc, dict) else None
        except Exception:
            return None

    def read_lock_pid(self) -> int | None:
        doc = self.read_lock_record()
        if not doc or doc.get("active", True) is False:
            return None
        try:
            pid = int(doc.get("pid", 0))
            return pid if pid > 0 else None
        except (TypeError, ValueError):
            return None

    def _matches_locked_instance(self, pid: int, record: dict[str, Any]) -> bool:
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return False
            cmd = proc.cmdline()
            if not self.is_gui_cmdline(cmd):
                return False
            expected_ticks = record.get("starttime_ticks")
            if expected_ticks is not None:
                actual_ticks = _read_proc_starttime_ticks(pid, proc_root=self.proc_root)
                if actual_ticks is None or int(expected_ticks) != actual_ticks:
                    return False
            return True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, ValueError, TypeError):
            return False

    def find_existing_pids(self, include_process_scan: bool = True) -> list[int]:
        me = os.getpid()
        parent = os.getppid()
        pids: set[int] = set()

        record = self.read_lock_record()
        if record and record.get("active", True) is not False:
            try:
                lock_pid = int(record.get("pid", 0))
            except (TypeError, ValueError):
                lock_pid = 0
            if lock_pid > 0 and lock_pid not in (me, parent) and psutil.pid_exists(lock_pid):
                if self._matches_locked_instance(lock_pid, record):
                    pids.add(lock_pid)

        if include_process_scan:
            for proc in psutil.process_iter(["pid", "cmdline", "status"]):
                try:
                    pid = int(proc.info.get("pid") or 0)
                    if pid <= 0 or pid in (me, parent):
                        continue
                    if proc.info.get("status") == psutil.STATUS_ZOMBIE:
                        continue
                    if self.is_gui_cmdline(proc.info.get("cmdline")):
                        pids.add(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue

        return sorted(pids)

    def acquire(self) -> Path:
        me = os.getpid()
        payload = {
            "active": True,
            "pid": me,
            "starttime_ticks": _read_proc_starttime_ticks(me, proc_root=self.proc_root),
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        atomic_write_json_safe(
            self.lock_path,
            payload,
            history_dir=self.history_dir,
            chmod_0600=True,
        )
        return self.lock_path

    def release(self) -> None:
        """Marks instance.lock inactive for this PID and archives the prior state (zero unlink calls)."""
        record = self.read_lock_record()
        if not record:
            return
        me = os.getpid()
        try:
            lock_pid = int(record.get("pid", 0))
        except (TypeError, ValueError):
            return
        if lock_pid != me:
            return
        expected_ticks = record.get("starttime_ticks")
        if expected_ticks is not None:
            actual_ticks = _read_proc_starttime_ticks(me, proc_root=self.proc_root)
            if actual_ticks is not None and int(expected_ticks) != actual_ticks:
                return
        released_payload = {
            **record,
            "active": False,
            "released_at": datetime.now(timezone.utc).isoformat(),
        }
        atomic_write_json_safe(
            self.lock_path,
            released_payload,
            history_dir=self.history_dir,
            chmod_0600=True,
        )
