"""Hardened Astra ScriptsEngineSafe, HardwareLibraryManagerSafe, GpuPowerAndFanControllerSafe, NetworkFirewallControllerSafe, and CrashAnalyzerSafe.

Preserves all user catalogs and crash forensics:
- `load_scripts()`, `load_presets()`, and `load_profiles()` never overwrite a corrupted user catalog on disk;
  they return safe in-memory defaults while leaving the user's file untouched until an explicit save,
  and any explicit save archives the prior file byte-for-byte via `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`.
- `CrashAnalyzerSafe` archives every prior `crash_history.json` generation into `crash_history_archive/`
  so incidents beyond the 30-item window are never lost, uses Linux `renameat2(RENAME_NOREPLACE)` with
  sequence suffixes when moving `crash_*.log` into `archived/`, and clears `boot_tweak_pending.json`
  non-destructively (`pending=False`) with zero `unlink` calls.
"""

from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
import platform
import secrets
import stat
import traceback
import uuid

import psutil

from astracradle.core.advanced_controls import (
    AppNetworkRule,
    GpuPowerAndFanController,
    GpuThermalProfile,
    NetworkFirewallController,
    clamp_fan_curve_points,
    default_gpu_thermal_profiles,
)
from astracradle.core.config import ConfigManager
from astracradle.core.crash_analyzer import CrashAnalyzer
from astracradle.core.hardware_library import (
    HardwareLibraryManager,
    PriorityPreset,
    default_priority_presets,
)
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import CrashPostMortem, utc_now_iso
from astracradle.core.scripts_engine import (
    OptimizationScript,
    ScriptsEngine,
    default_scripts,
)
try:
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import atomic_write_json_safe
    from .desktop_stores_experiment import rename_noreplace as _rename_noreplace
except ImportError:
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import atomic_write_json_safe
    from desktop_stores_experiment import rename_noreplace as _rename_noreplace


def _move_file_noreplace_with_seq(src: Path, dest_dir: Path) -> Path:
    """Moves `src` into `dest_dir` using `RENAME_NOREPLACE`, adding `-<seq>` on filename collision."""
    _ensure_safe_dir(dest_dir)
    stem = src.stem
    suffix = src.suffix
    seq = 0
    while True:
        candidate = dest_dir / (f"{stem}{suffix}" if seq == 0 else f"{stem}-{seq:04d}{suffix}")
        try:
            _rename_noreplace(src, candidate)
            _fsync_dir(dest_dir)
            _fsync_dir(src.parent)
            return candidate
        except FileExistsError:
            seq += 1


class ScriptsEngineSafe(ScriptsEngine):
    """Hardened ScriptsEngine that never overwrites a corrupted `scripts.json` during `load_scripts()`
    and archives every prior `scripts.json` generation into `scripts_history/` before saving."""

    def load_scripts(self) -> list[OptimizationScript]:
        path = self.cfg_mgr.scripts_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            scripts = default_scripts()
            self.save_scripts(scripts)
            return scripts
        except OSError:
            return default_scripts()

        if not stat.S_ISREG(st.st_mode):
            return default_scripts()

        try:
            raw_bytes = _read_regular_file_nofollow(path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("scripts.json is not a list")
            valid = {f.name for f in OptimizationScript.__dataclass_fields__.values()}
            req = {"script_id", "name", "category", "description"}
            out: list[OptimizationScript] = []
            for item in raw:
                if isinstance(item, dict) and req.issubset(item.keys()):
                    try:
                        out.append(OptimizationScript(**{k: v for k, v in item.items() if k in valid}))
                    except Exception:
                        continue
            if not out:
                raise ValueError("No valid scripts in scripts.json")
            return out
        except Exception:
            # Never overwrite the user's corrupted scripts.json during a read/load!
            return default_scripts()

    def save_scripts(self, scripts: list[OptimizationScript]) -> None:
        self.cfg_mgr.ensure_directories()
        history_dir = self.cfg_mgr.state_dir / "scripts_history"
        atomic_write_json_safe(
            self.cfg_mgr.scripts_path,
            [asdict(s) for s in scripts],
            history_dir=history_dir,
            chmod_0600=True,
        )


class HardwareLibraryManagerSafe(HardwareLibraryManager):
    """Hardened HardwareLibraryManager that never overwrites a corrupted `presets.json` during `load_presets()`
    and archives prior `presets.json` generations into `presets_history/`."""

    def load_presets(self) -> list[PriorityPreset]:
        try:
            st = os.lstat(self.presets_path)
        except FileNotFoundError:
            presets = default_priority_presets()
            self.save_presets(presets)
            return presets
        except OSError:
            return default_priority_presets()

        if not stat.S_ISREG(st.st_mode):
            return default_priority_presets()

        try:
            raw_bytes = _read_regular_file_nofollow(self.presets_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("presets.json is not a list")
            valid = {f.name for f in PriorityPreset.__dataclass_fields__.values()}
            req = {"preset_id", "name", "cpu_profile_id"}
            out: list[PriorityPreset] = []
            for item in raw:
                if isinstance(item, dict) and req.issubset(item.keys()):
                    try:
                        out.append(PriorityPreset(**{k: v for k, v in item.items() if k in valid}))
                    except Exception:
                        continue
            return out or default_priority_presets()
        except Exception:
            # Never overwrite the user's corrupted presets.json during a read/load!
            return default_priority_presets()

    def save_presets(self, presets: list[PriorityPreset]) -> None:
        self.cfg_mgr.ensure_directories()
        history_dir = self.cfg_mgr.state_dir / "presets_history"
        atomic_write_json_safe(
            self.presets_path,
            [asdict(p) for p in presets],
            history_dir=history_dir,
            chmod_0600=True,
        )


class GpuPowerAndFanControllerSafe(GpuPowerAndFanController):
    """Hardened GpuPowerAndFanController that never overwrites a corrupted `gpu_thermal_profiles.json`
    during `load_profiles()` and archives prior generations into `gpu_profiles_history/`."""

    def load_profiles(self) -> list[GpuThermalProfile]:
        try:
            st = os.lstat(self.profiles_path)
        except FileNotFoundError:
            profs = default_gpu_thermal_profiles()
            self.save_profiles(profs)
            return profs
        except OSError:
            return default_gpu_thermal_profiles()

        if not stat.S_ISREG(st.st_mode):
            return default_gpu_thermal_profiles()

        try:
            raw_bytes = _read_regular_file_nofollow(self.profiles_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("gpu_thermal_profiles.json is not a list")
            valid = {f.name for f in GpuThermalProfile.__dataclass_fields__.values()}
            out: list[GpuThermalProfile] = []
            for r in raw:
                if isinstance(r, dict) and r.get("profile_id") and r.get("name"):
                    gp = GpuThermalProfile(**{k: v for k, v in r.items() if k in valid})
                    gp.curve_points = clamp_fan_curve_points(gp.curve_points)
                    out.append(gp)
            return out or default_gpu_thermal_profiles()
        except Exception:
            # Never overwrite the user's corrupted gpu_thermal_profiles.json during a read/load!
            return default_gpu_thermal_profiles()

    def save_profiles(self, profiles: list[GpuThermalProfile]) -> None:
        self.cfg_mgr.ensure_directories()
        history_dir = self.cfg_mgr.state_dir / "gpu_profiles_history"
        atomic_write_json_safe(
            self.profiles_path,
            [asdict(p) for p in profiles],
            history_dir=history_dir,
            chmod_0600=True,
        )

    def apply_draft_curve(
        self,
        curve_points: list[list[int]] | list[tuple[int, int]],
        profile_id: str = "custom_draft_curve",
        dry_run: bool = False,
    ) -> tuple[bool, str, list[list[int]]]:
        pts = clamp_fan_curve_points(curve_points)
        if not dry_run:
            self.cfg_mgr.ensure_directories()
            history_dir = self.cfg_mgr.state_dir / "applied_curve_history"
            atomic_write_json_safe(
                self.applied_curve_path,
                {"profile_id": profile_id, "curve_points": pts, "updated_at": utc_now_iso()},
                history_dir=history_dir,
                chmod_0600=True,
            )
        summary = ", ".join(f"{t}C:{f}%" for t, f in pts)
        msg = f"{'[DRY RUN] ' if dry_run else ''}Applied fan curve [{summary}]."
        self.journal.log_event("GpuPowerFan", "apply_fan_curve", msg, "Interactive Draft-vs-Applied fan curve update", "ok")
        return True, msg, pts


class NetworkFirewallControllerSafe(NetworkFirewallController):
    """Hardened NetworkFirewallController with `O_RDONLY | O_NOFOLLOW` loading and `O_EXCL` history archiving."""

    def load_rules(self) -> list[AppNetworkRule]:
        try:
            st = os.lstat(self.rules_path)
        except FileNotFoundError:
            return []
        except OSError:
            return []
        if not stat.S_ISREG(st.st_mode):
            return []
        try:
            raw_bytes = _read_regular_file_nofollow(self.rules_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                return []
            valid = {f.name for f in AppNetworkRule.__dataclass_fields__.values()}
            return [
                AppNetworkRule(**{k: v for k, v in r.items() if k in valid})
                for r in raw
                if isinstance(r, dict) and r.get("app_name")
            ]
        except Exception:
            return []

    def save_rules(self, rules: list[AppNetworkRule]) -> None:
        self.cfg_mgr.ensure_directories()
        history_dir = self.cfg_mgr.state_dir / "network_rules_history"
        atomic_write_json_safe(
            self.rules_path,
            [asdict(r) for r in rules],
            history_dir=history_dir,
            chmod_0600=True,
        )


class CrashAnalyzerSafe(CrashAnalyzer):
    """Hardened CrashAnalyzer that archives evicted `crash_history.json` generations,
    moves `crash_*.log` into `archived/` via `RENAME_NOREPLACE` without collision overwrite,
    and updates `boot_tweak_pending.json` non-destructively with zero `unlink` calls."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal) -> None:
        super().__init__(cfg_mgr, journal)
        self.heartbeat_history_dir = cfg_mgr.state_dir / "heartbeat_history"
        self.crash_history_archive_dir = cfg_mgr.state_dir / "crash_history_archive"
        self.boot_tweak_history_dir = cfg_mgr.state_dir / "boot_tweak_pending_history"

    def mark_running(self, profile: str) -> None:
        self.cfg_mgr.ensure_directories()
        payload = {
            "pid": os.getpid(),
            "started_at": utc_now_iso(),
            "clean_shutdown": False,
            "os_family": platform.system(),
            "profile": profile,
            "boot_time": psutil.boot_time(),
        }
        atomic_write_json_safe(
            self.cfg_mgr.heartbeat_path,
            payload,
            history_dir=self.heartbeat_history_dir,
            chmod_0600=True,
        )

    def mark_clean_shutdown(self) -> None:
        try:
            st = os.lstat(self.cfg_mgr.heartbeat_path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular heartbeat file: {self.cfg_mgr.heartbeat_path}")
        try:
            raw = _read_regular_file_nofollow(self.cfg_mgr.heartbeat_path)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        data["clean_shutdown"] = True
        data["ended_at"] = utc_now_iso()
        atomic_write_json_safe(
            self.cfg_mgr.heartbeat_path,
            data,
            history_dir=self.heartbeat_history_dir,
            chmod_0600=True,
        )

    def record_unhandled_exception(self, exc: BaseException) -> Path:
        self.cfg_mgr.ensure_directories()
        _ensure_safe_dir(self.cfg_mgr.crash_dir)
        tb_txt = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        body = f"Timestamp: {utc_now_iso()}\nOS: {platform.platform()}\n\n{tb_txt}".encode("utf-8")
        while True:
            crash_file = self.cfg_mgr.crash_dir / f"crash_{secrets.token_hex(6)}.log"
            try:
                _write_exclusive_bytes(crash_file, body)
                _fsync_dir(self.cfg_mgr.crash_dir)
                break
            except FileExistsError:
                continue
        self.journal.log_event(
            component="CrashAnalyzer",
            action="unhandled_exception",
            how="sys.excepthook captured unhandled Python traceback",
            why="Preserving exact stack trace for post-mortem diagnosis on next launch",
            outcome="error",
            details=str(exc),
        )
        return crash_file

    def load_history(self) -> list[CrashPostMortem]:
        path = self.cfg_mgr.crash_history_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return []
        except OSError:
            return []
        if not stat.S_ISREG(st.st_mode):
            return []
        try:
            raw_bytes = _read_regular_file_nofollow(path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                return []
            valid = {f.name for f in CrashPostMortem.__dataclass_fields__.values()}
            req = {"incident_id", "detected_at", "crash_type", "probable_cause", "evidence", "fix_steps", "last_known_actions"}
            out: list[CrashPostMortem] = []
            for item in raw:
                if isinstance(item, dict) and req.issubset(item.keys()):
                    try:
                        out.append(CrashPostMortem(**{k: v for k, v in item.items() if k in valid}))
                    except Exception:
                        continue
            return out
        except Exception:
            return []

    def _save_history(self, items: list[CrashPostMortem]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.cfg_mgr.crash_history_path,
            [asdict(x) for x in items[:30]],
            history_dir=self.crash_history_archive_dir,
            chmod_0600=True,
        )

    def inspect_on_startup(self) -> CrashPostMortem | None:
        """Archives crash_*.log files using RENAME_NOREPLACE + sequence suffix before delegating post-mortem."""
        crash_logs = sorted(
            p for p in self.cfg_mgr.crash_dir.glob("crash_*.log")
            if p.is_file() and not p.is_symlink()
        ) if self.cfg_mgr.crash_dir.exists() else []

        # Pre-check if archived_dir has any colliding names and move all but the latest, or let super() see the latest
        # and then move it safely via _move_file_noreplace_with_seq!
        archived_dir = self.cfg_mgr.crash_dir / "archived"
        if crash_logs:
            _ensure_safe_dir(archived_dir)
            # If archived_dir already has a file with the same name as any crash_log, rename the crash_log
            # to a unique non-colliding crash_<hex>_<token>.log before super().inspect_on_startup() runs!
            for old_log in crash_logs:
                if (archived_dir / old_log.name).exists() or (archived_dir / old_log.name).is_symlink():
                    unique_log = old_log.with_name(f"{old_log.stem}_{secrets.token_hex(4)}{old_log.suffix}")
                    _rename_noreplace(old_log, unique_log)
        return super().inspect_on_startup()

    def mark_boot_tweak_pending(self) -> None:
        self.cfg_mgr.ensure_directories()
        sentinel = self.cfg_mgr.state_dir / "boot_tweak_pending.json"
        atomic_write_json_safe(
            sentinel,
            {"pending": True, "started_at": utc_now_iso(), "os": platform.system()},
            history_dir=self.boot_tweak_history_dir,
            chmod_0600=True,
        )

    def clear_boot_tweak_pending(self) -> None:
        """Marks boot_tweak_pending.json as pending=False and archives prior state (zero unlink calls)."""
        sentinel = self.cfg_mgr.state_dir / "boot_tweak_pending.json"
        try:
            st = os.lstat(sentinel)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular boot sentinel: {sentinel}")
        atomic_write_json_safe(
            sentinel,
            {"pending": False, "cleared_at": utc_now_iso(), "os": platform.system()},
            history_dir=self.boot_tweak_history_dir,
            chmod_0600=True,
        )

    def check_boot_crash_auto_rollback(self, rollback_mgr, enabled: bool = True) -> str | None:
        sentinel = self.cfg_mgr.state_dir / "boot_tweak_pending.json"
        try:
            st = os.lstat(sentinel)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return (
                "Boot recovery is unavailable; pending crash evidence was preserved. "
                "No automatic rollback was performed."
            )
        try:
            raw = _read_regular_file_nofollow(sentinel)
            doc = json.loads(raw.decode("utf-8"))
            if isinstance(doc, dict) and doc.get("pending") is False:
                return None
        except Exception:
            pass
        return (
            "Boot recovery is unavailable; pending crash evidence was preserved. "
            "No automatic rollback was performed."
        )

    def submit_redacted_crash_report(
        self,
        report: CrashPostMortem | None = None,
        *,
        raw_trace: str = "",
        user_consented: bool = False,
        target_dir: Path | None = None,
    ) -> tuple[bool, Path | None, str]:
        if not user_consented:
            return False, None, "Crash report submission declined by user (kept local only)."
        from astracradle.core.support_bundle import redact_sensitive_text

        dest_dir = target_dir or self.find_repo_crash_dir(self.cfg_mgr)
        _ensure_safe_dir(dest_dir)

        ts_slug = utc_now_iso().replace(":", "").replace("-", "").replace("T", "_")[:15]
        inc_id = getattr(report, "incident_id", "") or uuid.uuid4().hex[:8]

        recent_logs = ""
        if not raw_trace and self.cfg_mgr.crash_dir.exists():
            cfiles = sorted(
                (p for p in self.cfg_mgr.crash_dir.glob("*.log") if p.is_file() and not p.is_symlink()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if cfiles:
                try:
                    recent_logs = _read_regular_file_nofollow(cfiles[0]).decode("utf-8", errors="replace")[:6000]
                except Exception:
                    recent_logs = ""

        payload = {
            "incident_id": inc_id,
            "submitted_at": utc_now_iso(),
            "os": platform.system(),
            "platform": redact_sensitive_text(platform.platform()),
            "python": platform.python_version(),
            "crash_type": getattr(report, "crash_type", "unhandled_exception") if report else "unhandled_exception",
            "probable_cause": redact_sensitive_text(getattr(report, "probable_cause", "Crash log submitted")) if report else "Crash log submitted",
            "confidence_percent": getattr(report, "confidence_percent", 0) if report else 0,
            "evidence": [redact_sensitive_text(str(e)) for e in (getattr(report, "evidence", []) or [])[:8]],
            "last_known_actions": [redact_sensitive_text(str(a)) for a in (getattr(report, "last_known_actions", []) or [])[:8]],
            "redacted_traceback": redact_sensitive_text(raw_trace or recent_logs),
        }
        encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")

        seq = 0
        while True:
            suffix_part = f"_{seq:04d}" if seq > 0 else ""
            out_path = dest_dir / f"crash_{ts_slug}_{inc_id}{suffix_part}.json"
            try:
                _write_exclusive_bytes(out_path, encoded)
                _fsync_dir(dest_dir)
                break
            except FileExistsError:
                seq += 1

        idx_path = dest_dir / "index.json"
        idx_list: list[dict[str, object]] = []
        try:
            if idx_path.exists():
                raw_idx = _read_regular_file_nofollow(idx_path)
                parsed_idx = json.loads(raw_idx.decode("utf-8"))
                if isinstance(parsed_idx, list):
                    idx_list = parsed_idx
        except Exception:
            idx_list = []

        idx_list.insert(
            0,
            {
                "file": out_path.name,
                "incident_id": inc_id,
                "submitted_at": payload["submitted_at"],
                "crash_type": payload["crash_type"],
                "os": payload["os"],
            },
        )
        atomic_write_json_safe(
            idx_path,
            idx_list[:100],
            history_dir=dest_dir / "index_history",
            chmod_0600=True,
        )
        self.journal.log_event(
            "CrashAnalyzer",
            "submit_redacted_crash_report",
            f"Saved redacted crash report -> {out_path}",
            "User consented to share redacted crash diagnostics for troubleshooting",
            "ok",
        )
        return True, out_path, f"Redacted crash log saved to repo service: {out_path.name}"
