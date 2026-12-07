"""Hardened Astra CommandDatabaseManagerSafe, TelemetryHistoryDBSafe, ThermalSpcMonitorSafe, HermesCustomToolsMixinSafe, and ForensicJournalSafe."""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
from typing import Any
import uuid

from astracradle.core.command_db import CommandDatabaseManager, CommandRecord
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hermes_custom_tools import HermesCustomToolsMixin
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import ForensicEntry, SelfAuditFinding, SystemSnapshot, utc_now_iso
from astracradle.core.telemetry_history import HistoryPoint, TelemetryHistoryDB
from astracradle.core.thermal_spc import WORKLOAD_TIERS, ThermalSpcMonitor, WorkloadBaseline
import secrets

try:
    from .astra_crash_and_catalogs_experiment import _move_file_noreplace_with_seq
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively as _archive_existing_bytes,
        atomic_write_json_safe,
    )
except ImportError:
    from astra_crash_and_catalogs_experiment import _move_file_noreplace_with_seq
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively as _archive_existing_bytes,
        atomic_write_json_safe,
    )


def atomic_write_bytes_safe(
    path: Path,
    payload_bytes: bytes,
    *,
    history_dir: Path | None = None,
    chmod_0600: bool = True,
) -> Path | None:
    _ensure_safe_dir(path.parent)
    archived_path: Path | None = None
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing to overwrite non-regular file: {path}")
        if st.st_uid != os.getuid():
            raise StateStoreSecurityError(f"Owner UID mismatch on {path}")
        prior_bytes = _read_regular_file_nofollow(path)
        if history_dir is not None:
            archived_path = _archive_existing_bytes(history_dir, path.stem, prior_bytes, suffix=f"{path.suffix}.bak")
    except FileNotFoundError:
        pass

    while True:
        tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
        try:
            _write_exclusive_bytes(tmp_path, payload_bytes)
            if chmod_0600:
                os.chmod(tmp_path, 0o600)
            break
        except FileExistsError:
            continue

    os.replace(tmp_path, path)
    _fsync_dir(path.parent)
    return archived_path


def _validate_sqlite_path_before_open(db_path: Path) -> None:
    _ensure_safe_dir(db_path.parent)
    try:
        st = os.lstat(db_path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode):
        raise StateStoreSecurityError(f"Refusing non-regular SQLite file: {db_path}")
    if st.st_uid != os.getuid():
        raise StateStoreSecurityError(f"Refusing foreign-owned SQLite file: {db_path}")


class ForensicJournalSafe(ForensicJournal):
    """Hardened ForensicJournal that refuses symlinks/non-regular files via `O_NOFOLLOW` and fsyncs every entry."""

    def _tail_last_hash(self) -> str:
        path = self.cfg_mgr.forensic_log_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            self._cached_last_hash = "GENESIS"
            self._cached_file_size = -1
            return "GENESIS"
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise StateStoreSecurityError(f"Unsafe forensic journal file: {path}")

        st_size = st.st_size
        if self._cached_last_hash is not None and st_size == self._cached_file_size:
            return self._cached_last_hash
        if st_size == 0:
            self._cached_last_hash = "GENESIS"
            self._cached_file_size = 0
            return "GENESIS"

        raw_bytes = _read_regular_file_nofollow(path)
        chunk = raw_bytes[-min(len(raw_bytes), 8192) :].decode("utf-8", errors="ignore")
        for raw_ln in reversed(chunk.splitlines()):
            ln = raw_ln.strip()
            if not ln:
                continue
            try:
                raw = json.loads(ln)
                if isinstance(raw, dict) and "entry_hash" in raw:
                    h = str(raw["entry_hash"] or "GENESIS")
                    self._cached_last_hash = h
                    self._cached_file_size = st_size
                    return h
            except Exception:
                continue

        entries = self.read_entries(limit=1, newest_first=True)
        h = entries[0].entry_hash if entries else "GENESIS"
        self._cached_last_hash = h
        self._cached_file_size = st_size
        return h

    def log_event(
        self,
        component: str,
        action: str,
        how: str,
        why: str,
        outcome: str = "ok",
        details: str = "",
    ) -> ForensicEntry:
        with self._lock:
            self.cfg_mgr.ensure_directories()
            path = self.cfg_mgr.forensic_log_path
            _ensure_safe_dir(path.parent)
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
                    raise StateStoreSecurityError(f"Unsafe forensic journal target: {path}")
            except FileNotFoundError:
                pass

            prev_hash = self._last_hash()
            entry = ForensicEntry(
                entry_id=f"fj-{uuid.uuid4().hex[:8]}",
                timestamp=utc_now_iso(),
                component=component,
                action=action,
                how=how,
                why=why,
                outcome=outcome,
                details=details,
                prev_hash=prev_hash,
                entry_hash="",
            )
            d = asdict(entry)
            entry.entry_hash = self._compute_hash(d)
            d["entry_hash"] = entry.entry_hash

            line_bytes = (json.dumps(d) + "\n").encode("utf-8")
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            try:
                fd = os.open(path, flags, 0o600)
            except OSError as exc:
                raise StateStoreSecurityError(f"Refusing to open forensic journal {path}: {exc}") from exc
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode) or fst.st_nlink != 1 or fst.st_uid != os.getuid():
                    raise StateStoreSecurityError(f"Forensic journal descriptor check failed: {path}")
                os.fchmod(fd, 0o600)
                view = memoryview(line_bytes)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
                self._cached_file_size = os.fstat(fd).st_size
            finally:
                os.close(fd)
            _fsync_dir(path.parent)
            self._cached_last_hash = entry.entry_hash
            return entry

    def read_entries(self, limit: int = 200, newest_first: bool = True) -> list[ForensicEntry]:
        path = self.cfg_mgr.forensic_log_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return []
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise StateStoreSecurityError(f"Unsafe forensic journal file: {path}")

        valid = {f.name for f in ForensicEntry.__dataclass_fields__.values()}
        req = {"entry_id", "timestamp", "component", "action", "how", "why", "outcome"}
        entries: list[ForensicEntry] = []
        raw_bytes = _read_regular_file_nofollow(path)
        lines = raw_bytes.decode("utf-8", errors="ignore").splitlines()
        seq = reversed(lines) if newest_first else lines
        for line in seq:
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
                if isinstance(raw, dict) and req.issubset(raw.keys()):
                    entries.append(ForensicEntry(**{k: v for k, v in raw.items() if k in valid}))
                    if len(entries) >= limit:
                        break
            except Exception:
                continue
        return entries

    def verify_and_audit(self) -> list[SelfAuditFinding]:
        path = self.cfg_mgr.forensic_log_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return super().verify_and_audit()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise StateStoreSecurityError(f"Unsafe forensic journal file: {path}")
        return super().verify_and_audit()


class CommandDatabaseManagerSafe(CommandDatabaseManager):
    """Hardened CommandDatabaseManager that closes all SQLite connections deterministically,
    never unlinks corrupted `commands.db`, never overwrites a corrupted `commands_backup.json`,
    and archives deleted custom commands into `commands_deleted_history/`."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.db_path: Path = cfg_mgr.base_dir / "commands.db"
        self.backup_path: Path = cfg_mgr.state_dir / "commands_backup.json"
        self.db_history_dir: Path = cfg_mgr.state_dir / "commands_db_history"
        self.backup_history_dir: Path = cfg_mgr.state_dir / "commands_backup_history"
        self.deleted_history_dir: Path = cfg_mgr.state_dir / "commands_deleted_history"
        self._init_and_seed()

    def _connect(self) -> sqlite3.Connection:
        self.cfg_mgr.ensure_directories()
        _validate_sqlite_path_before_open(self.db_path)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_and_seed(self) -> None:
        try:
            with closing(self._connect()) as conn:
                with conn:
                    self._create_schema(conn)
                    self._seed_missing_builtins(conn)
            self._write_backup()
        except Exception:
            self.verify_and_repair()

    def _write_backup(self) -> None:
        try:
            # If backup_path exists and is currently corrupted JSON, preserve it into backup_history_dir
            # via _move_file_noreplace_with_seq before writing a fresh backup!
            if self.backup_path.exists():
                try:
                    raw = _read_regular_file_nofollow(self.backup_path)
                    parsed = json.loads(raw.decode("utf-8"))
                    if not isinstance(parsed, list):
                        raise ValueError("commands_backup.json is not a list")
                except Exception:
                    _move_file_noreplace_with_seq(self.backup_path, self.backup_history_dir)

            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT * FROM commands ORDER BY favorite DESC, is_builtin ASC, use_count DESC, title ASC"
                ).fetchall()
            items = [self._row_to_record(r) for r in rows]
            atomic_write_json_safe(
                self.backup_path,
                [asdict(c) for c in items],
                history_dir=self.backup_history_dir,
                chmod_0600=True,
            )
        except Exception:
            pass

    def list_commands(
        self,
        category: str = "All",
        search: str = "",
        platform: str = "All",
    ) -> list[CommandRecord]:
        clauses: list[str] = []
        params: list[str] = []
        if category and category != "All":
            clauses.append("category = ?")
            params.append(category)
        if platform and platform != "All":
            clauses.append("(platform LIKE ? OR platform = 'All')")
            params.append(f"%{platform}%")
        if search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR script LIKE ? OR description LIKE ? OR category LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM commands {where} ORDER BY favorite DESC, is_builtin ASC, use_count DESC, title ASC"
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(sql, params).fetchall()
            return [self._row_to_record(r) for r in rows]
        except Exception:
            self.verify_and_repair()
            with closing(self._connect()) as conn:
                rows = conn.execute(sql, params).fetchall()
            return [self._row_to_record(r) for r in rows]

    def get_categories(self) -> list[str]:
        base = [
            "All",
            "Install",
            "Linux Bash",
            "Linux Fish",
            "Tailscale",
            "Sunshine & Moonlight",
            "iOS & Apple Watch",
            "Android",
            "Diagnostics & Self-Heal",
            "Custom",
        ]
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT DISTINCT category FROM commands ORDER BY category ASC").fetchall()
            for r in rows:
                cat = str(r["category"])
                if cat and cat not in base:
                    base.append(cat)
        except Exception:
            pass
        return base

    def get_command(self, cmd_id: str) -> CommandRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM commands WHERE cmd_id = ?", (cmd_id,)).fetchone()
        return self._row_to_record(row) if row is not None else None

    def add_command(
        self,
        title: str,
        category: str,
        platform: str,
        script: str,
        description: str = "",
        cmd_id: str | None = None,
        favorite: bool = False,
    ) -> CommandRecord:
        clean_title = title.strip()
        clean_script = script.strip()
        if not clean_title or not clean_script:
            raise ValueError("Command title and script text are required.")
        cid = (cmd_id or f"custom_{uuid.uuid4().hex[:8]}").strip()
        now = utc_now_iso()
        cat = (category or "Custom").strip()
        plat = (platform or "All").strip()
        desc = description.strip()
        with closing(self._connect()) as conn:
            with conn:
                self._create_schema(conn)
                existing = conn.execute("SELECT created_at, is_builtin, use_count FROM commands WHERE cmd_id = ?", (cid,)).fetchone()
                if existing is not None:
                    conn.execute(
                        """
                        UPDATE commands
                        SET title = ?, category = ?, platform = ?, script = ?, description = ?, favorite = ?, updated_at = ?
                        WHERE cmd_id = ?
                        """,
                        (clean_title, cat, plat, clean_script, desc, int(favorite), now, cid),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO commands (
                            cmd_id, title, category, platform, script, description,
                            is_builtin, favorite, use_count, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?)
                        """,
                        (cid, clean_title, cat, plat, clean_script, desc, int(favorite), now, now),
                    )
        self._write_backup()
        if self.journal:
            self.journal.log_event(
                component="CommandDatabase",
                action="save_command",
                how=f"Saved command '{clean_title}' [{cat}/{plat}] into commands.db",
                why="Persist user or install command script for quick dropdown reuse",
                outcome="ok",
            )
        rec = self.get_command(cid)
        assert rec is not None
        return rec

    def delete_command(self, cmd_id: str) -> tuple[bool, str]:
        rec = self.get_command(cmd_id)
        if rec is None:
            return False, "Command not found."
        if rec.is_builtin:
            return False, "Built-in install commands are protected; create or delete custom commands."

        # Archive the deleted custom command before removing from SQLite
        _ensure_safe_dir(self.deleted_history_dir)
        payload = (json.dumps(asdict(rec), indent=2, sort_keys=True) + "\n").encode("utf-8")
        _archive_existing_bytes(self.deleted_history_dir, f"deleted_{rec.cmd_id}", payload)

        with closing(self._connect()) as conn:
            with conn:
                conn.execute("DELETE FROM commands WHERE cmd_id = ?", (cmd_id,))
        self._write_backup()
        if self.journal:
            self.journal.log_event(
                component="CommandDatabase",
                action="delete_command",
                how=f"Archived and removed custom command '{rec.title}' ({cmd_id})",
                why="User deleted stored command from vault",
                outcome="ok",
            )
        return True, f"Deleted '{rec.title}'."

    def mark_copied(self, cmd_id: str) -> None:
        try:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "UPDATE commands SET use_count = use_count + 1, updated_at = ? WHERE cmd_id = ?",
                        (utc_now_iso(), cmd_id),
                    )
            self._write_backup()
        except Exception:
            pass

    def verify_and_repair(self) -> tuple[bool, str]:
        repaired = False
        notes: list[str] = []
        healthy = False
        if self.db_path.exists():
            try:
                with closing(self._connect()) as conn:
                    chk = conn.execute("PRAGMA integrity_check").fetchone()
                    tbl = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='commands'"
                    ).fetchone()
                    healthy = bool(chk and str(chk[0]).lower() == "ok" and tbl is not None)
            except Exception:
                healthy = False

        if not healthy:
            repaired = True
            # Archive corrupted commands.db (and any -wal/-shm sidecars) via RENAME_NOREPLACE instead of unlinking!
            for candidate in (
                self.db_path,
                self.db_path.with_name(self.db_path.name + "-wal"),
                self.db_path.with_name(self.db_path.name + "-shm"),
            ):
                if candidate.exists() or candidate.is_symlink():
                    _move_file_noreplace_with_seq(candidate, self.db_history_dir)

            restored = 0
            backup_records: list[dict[str, Any]] = []
            if self.backup_path.exists():
                try:
                    raw_bytes = _read_regular_file_nofollow(self.backup_path)
                    raw = json.loads(raw_bytes.decode("utf-8"))
                    if not isinstance(raw, list):
                        raise ValueError("commands_backup.json is not a list")
                    backup_records = [item for item in raw if isinstance(item, dict)]
                except Exception:
                    # Archive the corrupted shadow backup via RENAME_NOREPLACE before rebuilding!
                    _move_file_noreplace_with_seq(self.backup_path, self.backup_history_dir)

            with closing(self._connect()) as conn:
                with conn:
                    self._create_schema(conn)
                    for item in backup_records:
                        if item.get("cmd_id") and item.get("script"):
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO commands (
                                    cmd_id, title, category, platform, script, description,
                                    is_builtin, favorite, use_count, created_at, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    str(item["cmd_id"]),
                                    str(item.get("title", "Restored Command")),
                                    str(item.get("category", "Custom")),
                                    str(item.get("platform", "All")),
                                    str(item["script"]),
                                    str(item.get("description", "")),
                                    int(bool(item.get("is_builtin", False))),
                                    int(bool(item.get("favorite", False))),
                                    int(item.get("use_count", 0) or 0),
                                    str(item.get("created_at") or utc_now_iso()),
                                    str(item.get("updated_at") or utc_now_iso()),
                                ),
                            )
                            restored += 1
                    seeded = self._seed_missing_builtins(conn)
            notes.append(f"Rebuilt commands.db ({restored} restored from shadow backup, {seeded} built-ins seeded)")
        else:
            with closing(self._connect()) as conn:
                with conn:
                    seeded = self._seed_missing_builtins(conn)
            if seeded:
                repaired = True
                notes.append(f"Re-seeded {seeded} missing built-in command(s)")

        self._write_backup()
        if not notes:
            notes.append("commands.db SQLite integrity OK")
        return repaired, "; ".join(notes)


class TelemetryHistoryDBSafe(TelemetryHistoryDB):
    """Hardened TelemetryHistoryDB that closes all SQLite connections deterministically and
    moves aged-out >30d samples into `archived_samples` before pruning `samples`."""

    def _connect(self) -> sqlite3.Connection:
        _validate_sqlite_path_before_open(self.db_path)
        return sqlite3.connect(self.db_path, timeout=5.0)

    def _init_db(self) -> None:
        try:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=NORMAL")
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS samples ("
                        "ts REAL PRIMARY KEY, "
                        "health_score INTEGER, "
                        "cpu_percent REAL, "
                        "mem_percent REAL, "
                        "temp_c REAL)"
                    )
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS archived_samples ("
                        "ts REAL PRIMARY KEY, "
                        "health_score INTEGER, "
                        "cpu_percent REAL, "
                        "mem_percent REAL, "
                        "temp_c REAL)"
                    )
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS benchmarks ("
                        "ts REAL PRIMARY KEY, "
                        "health_score INTEGER, "
                        "idle_ram_mb REAL, "
                        "boot_uptime_sec REAL, "
                        "bufferbloat_grade TEXT, "
                        "top_ram_process TEXT, "
                        "top_ram_mb REAL)"
                    )
        except Exception:
            pass

    def record(self, snap: SystemSnapshot, health_score: int, now: float | None = None) -> None:
        ts = now if now is not None else __import__("time").time()
        cutoff = ts - (30 * 86400)
        self._write_count += 1
        try:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO samples (ts, health_score, cpu_percent, mem_percent, temp_c) VALUES (?, ?, ?, ?, ?)",
                        (ts, int(health_score), float(snap.cpu_percent), float(snap.mem_percent), snap.temperature_c),
                    )
                    if self._write_count % 20 == 1:
                        conn.execute(
                            "INSERT OR IGNORE INTO archived_samples (ts, health_score, cpu_percent, mem_percent, temp_c) "
                            "SELECT ts, health_score, cpu_percent, mem_percent, temp_c FROM samples WHERE ts < ?",
                            (cutoff,),
                        )
                        conn.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))
        except Exception:
            pass

    def _query_since(self, since: float, limit: int = 200) -> list[HistoryPoint]:
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT ts, health_score, cpu_percent, mem_percent, temp_c FROM samples "
                    "WHERE ts >= ? ORDER BY ts ASC LIMIT ?",
                    (since, limit),
                ).fetchall()
            return [HistoryPoint(float(r[0]), int(r[1]), float(r[2]), float(r[3]), r[4]) for r in rows]
        except Exception:
            return []

    def query_archived_samples(self, limit: int = 200) -> list[HistoryPoint]:
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT ts, health_score, cpu_percent, mem_percent, temp_c FROM archived_samples "
                    "ORDER BY ts ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [HistoryPoint(float(r[0]), int(r[1]), float(r[2]), float(r[3]), r[4]) for r in rows]
        except Exception:
            return []

    def record_weekly_benchmark(
        self,
        snap: SystemSnapshot,
        health_score: int,
        bufferbloat_grade: str = "A",
        now: float | None = None,
    ) -> dict[str, object]:
        ts = now if now is not None else __import__("time").time()
        idle_ram_mb = round(snap.mem_used_bytes / (1024 * 1024), 1)
        top_proc_name = ""
        top_proc_mb = 0.0
        for p in sorted(getattr(snap, "top_processes", None) or [], key=lambda x: getattr(x, "memory_mb", 0.0), reverse=True)[:1]:
            top_proc_name = p.name
            top_proc_mb = round(float(p.memory_mb), 1)
        try:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO benchmarks "
                        "(ts, health_score, idle_ram_mb, boot_uptime_sec, bufferbloat_grade, top_ram_process, top_ram_mb) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (ts, int(health_score), idle_ram_mb, float(snap.uptime_seconds), bufferbloat_grade, top_proc_name, top_proc_mb),
                    )
        except Exception:
            pass
        return {
            "ts": ts,
            "health_score": int(health_score),
            "idle_ram_mb": idle_ram_mb,
            "bufferbloat_grade": bufferbloat_grade,
            "top_ram_process": top_proc_name,
            "top_ram_mb": top_proc_mb,
        }

    def list_benchmarks(self, limit: int = 12) -> list[dict[str, object]]:
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT ts, health_score, idle_ram_mb, boot_uptime_sec, bufferbloat_grade, top_ram_process, top_ram_mb "
                    "FROM benchmarks ORDER BY ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                {
                    "ts": float(r[0]),
                    "health_score": int(r[1]),
                    "idle_ram_mb": float(r[2]),
                    "boot_uptime_sec": float(r[3]),
                    "bufferbloat_grade": str(r[4] or "A"),
                    "top_ram_process": str(r[5] or ""),
                    "top_ram_mb": float(r[6] or 0.0),
                }
                for r in rows
            ]
        except Exception:
            return []


class ThermalSpcMonitorSafe(ThermalSpcMonitor):
    """Hardened ThermalSpcMonitor that reads via `O_NOFOLLOW` and archives prior Welford baselines into `thermal_spc_history/`."""

    def load_baselines(self) -> dict[str, WorkloadBaseline]:
        base = {t: WorkloadBaseline(tier=t) for t in WORKLOAD_TIERS}
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            return base
        except OSError:
            return base
        if not stat.S_ISREG(st.st_mode):
            return base
        try:
            raw_bytes = _read_regular_file_nofollow(self.path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, dict):
                return base
            valid = {f.name for f in WorkloadBaseline.__dataclass_fields__.values()}
            for t in WORKLOAD_TIERS:
                item = raw.get(t)
                if isinstance(item, dict):
                    cleaned = {k: v for k, v in item.items() if k in valid}
                    wb = WorkloadBaseline(**cleaned)
                    wb.tier = t
                    wb.count = max(0, int(wb.count)) if isinstance(wb.count, (int, float)) and math.isfinite(wb.count) else 0
                    for fk in ("mean_temp_c", "m2_temp", "mean_cpu_pct", "m2_cpu", "mean_power_w", "m2_power"):
                        v = getattr(wb, fk, 0.0)
                        if not isinstance(v, (int, float)) or not math.isfinite(v):
                            setattr(wb, fk, 0.0)
                    wb.m2_temp = max(0.0, float(wb.m2_temp))
                    wb.m2_cpu = max(0.0, float(wb.m2_cpu))
                    wb.m2_power = max(0.0, float(wb.m2_power))
                    base[t] = wb
            return base
        except Exception:
            return base

    def save_baselines(self, baselines: dict[str, WorkloadBaseline]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.path,
            {k: asdict(v) for k, v in baselines.items()},
            history_dir=self.cfg_mgr.state_dir / "thermal_spc_history",
            chmod_0600=True,
        )


class HermesCustomToolsMixinSafe(HermesCustomToolsMixin):
    """Hardened HermesCustomToolsMixin that stages `registry.json` and tool scripts atomically,
    confines `script_path` strictly to `custom_tools_scripts_dir`, and archives deleted scripts
    into `custom_tools_versions_dir` via `RENAME_NOREPLACE` (zero `unlink` calls)."""

    def _init_custom_tools_dir(self) -> None:
        _ensure_safe_dir(self.custom_tools_dir)
        _ensure_safe_dir(self.custom_tools_scripts_dir)
        _ensure_safe_dir(self.custom_tools_versions_dir)
        if not self.custom_tools_registry_path.exists():
            atomic_write_json_safe(
                self.custom_tools_registry_path,
                {},
                history_dir=self.custom_tools_versions_dir / "registry_history",
                chmod_0600=True,
            )

    def _load_custom_tools_registry(self) -> dict[str, dict[str, Any]]:
        self._init_custom_tools_dir()
        try:
            raw_bytes = _read_regular_file_nofollow(self.custom_tools_registry_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_custom_tools_registry(self, reg: dict[str, dict[str, Any]]) -> None:
        self._init_custom_tools_dir()
        atomic_write_json_safe(
            self.custom_tools_registry_path,
            reg,
            history_dir=self.custom_tools_versions_dir / "registry_history",
            chmod_0600=True,
        )

    def create_python_custom_tool(
        self,
        *,
        name: str,
        description: str,
        code: str,
        parameters: dict[str, Any] | None = None,
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        perm = self._effective_permission_level(config) if config is not None else "safe_user"
        if perm in ("read_only", "safe_user"):
            return {
                "ok": False,
                "blocked": True,
                "error": "Creating executable Python custom tools requires Level 3 (Up to Just Below Sudo) or Level 4. Use create_composite for safe Level 2 macro tools.",
            }
        ok_v, msg_v = self._validate_custom_python(code)
        if not ok_v:
            return {"ok": False, "error": msg_v}

        tname = self._sanitize_custom_tool_name(name)
        if config is not None:
            ok_ap, msg_ap = self._request_mutation_approval(
                f"Save Custom Python Tool '{tname}'",
                f"Hermes wants to save custom Python tool `{tname}`:\n{description[:180]}\n\nCode preview:\n{code[:320]}",
                config,
            )
            if not ok_ap:
                return {"ok": False, "blocked": True, "error": msg_ap}

        self._init_custom_tools_dir()
        script_path = self.custom_tools_scripts_dir / f"{tname}.py"
        atomic_write_bytes_safe(
            script_path,
            (code.rstrip() + "\n").encode("utf-8"),
            history_dir=self.custom_tools_versions_dir,
            chmod_0600=True,
        )

        schema = parameters if isinstance(parameters, dict) and parameters.get("type") == "object" else {
            "type": "object",
            "properties": {},
            "required": [],
        }
        now_iso = utc_now_iso()
        with self._lock:
            reg = self._load_custom_tools_registry()
            prev = dict(reg.get(tname) or {})
            ver = int(prev.get("version", 0) or 0) + 1
            rec = {
                "name": tname,
                "kind": "python",
                "description": (description or f"Custom Python tool {tname}").strip()[:280],
                "parameters": schema,
                "code_path": str(script_path),
                "source_tools": [],
                "version": ver,
                "enabled": True,
                "auto_learned": False,
                "runs": int(prev.get("runs", 0) or 0),
                "successes": int(prev.get("successes", 0) or 0),
                "failures": int(prev.get("failures", 0) or 0),
                "last_error": "",
                "created_at": prev.get("created_at") or now_iso,
                "updated_at": now_iso,
            }
            reg[tname] = rec
            self._save_custom_tools_registry(reg)
        self.journal.log_event("HermesOS", "custom_tool_save", f"Saved custom Python tool {tname} v{ver}", "Custom Tool Forge", "ok")
        return {"ok": True, "tool": rec}

    def delete_custom_tool(self, name: str) -> dict[str, Any]:
        tname = self._sanitize_custom_tool_name(name)
        with self._lock:
            reg = self._load_custom_tools_registry()
            if tname not in reg:
                return {"ok": False, "error": f"Custom tool '{tname}' not found."}
            rec = reg.pop(tname)
            # Archive the deleted tool metadata into custom_tools_versions_dir
            _archive_existing_bytes(
                self.custom_tools_versions_dir,
                f"deleted_{tname}",
                (json.dumps(rec, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
            self._save_custom_tools_registry(reg)

        # Strictly confine script removal to `custom_tools_scripts_dir / f"{tname}.py"` (never trust `rec["code_path"]`)
        # and move it into `custom_tools_versions_dir` via RENAME_NOREPLACE instead of unlinking!
        confined_script = self.custom_tools_scripts_dir / f"{tname}.py"
        try:
            st = os.lstat(confined_script)
            if stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid():
                _move_file_noreplace_with_seq(confined_script, self.custom_tools_versions_dir)
        except FileNotFoundError:
            pass
        return {"ok": True, "deleted": tname}
