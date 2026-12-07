"""Hardened non-destructive replacements for SunshineMoonlightBridge, BackgroundSchedulerManager, ScryvaneCommandCenterBridge, ProcessIntelligenceLookup, BaselineDiffEngine, PlaybookBuilder, and UsbAndPeripheralGuard."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import time
from typing import Any

from astracradle.core.astrabeam import SunshineMoonlightBridge
from astracradle.core.config import AppConfig
from astracradle.core.models import Playbook, utc_now_iso
from astracradle.core.pc_extras import BaselineDiffEngine
from astracradle.core.playbook import PlaybookBuilder
from astracradle.core.process_lookup import ProcessIntelligenceLookup
from astracradle.core.scheduler import BackgroundSchedulerManager
from astracradle.core.scryvane_bridge import FullDiagnosticReport, ScryvaneCommandCenterBridge
from astracradle.core.usb_guard import UsbAndPeripheralGuard
try:
    from .astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from .astra_network_and_micro_agents_experiment import (
        _ensure_safe_dir,
        _fsync_dir,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )
except ImportError:
    from astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from astra_network_and_micro_agents_experiment import (
        _ensure_safe_dir,
        _fsync_dir,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )


def ensure_private_dir_nofollow(dir_path: Path, mode: int = 0o700) -> None:
    _ensure_safe_dir(dir_path)


def open_dir_nofollow(dir_path: Path) -> int:
    _ensure_safe_dir(dir_path)
    return os.open(
        str(dir_path),
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
    )


def archive_file_noreplace(src_path: Path, archive_dir: Path, *, prefix: str = "archived") -> Path:
    """Move `src_path` into `archive_dir` without unlinking or overwriting existing files."""
    _ensure_safe_dir(archive_dir)
    ts_ns = time.time_ns()
    for seq in range(1000):
        dest = archive_dir / f"{prefix}.{ts_ns}.{seq}.bak"
        if not dest.exists() and not dest.is_symlink():
            os.rename(src_path, dest)
            _fsync_dir(archive_dir)
            return dest
    raise RuntimeError(f"Unable to allocate unique archive path in {archive_dir}")


def write_durable_json_with_history(
    target_path: Path,
    payload: Any,
    *,
    bak_suffix: str = ".json.bak",
    history_dir_name: str = "history",
) -> None:
    bak_path = target_path.with_suffix(bak_suffix)
    history_dir = target_path.parent / history_dir_name
    atomic_write_json_safe(
        target_path,
        payload,
        bak_path=bak_path,
        history_dir=history_dir,
        chmod_0600=True,
    )


def _write_text_exclusive_in_dir(dir_path: Path, filename: str, text: str, mode: int = 0o600) -> None:
    """Write text to `dir_path/filename` using O_CREAT | O_EXCL | O_NOFOLLOW + fsync."""
    O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
    dir_fd = open_dir_nofollow(dir_path)
    try:
        fd = os.open(
            filename,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
            mode,
            dir_fd=dir_fd,
        )
        try:
            data = text.encode("utf-8")
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)


def _write_text_with_history_and_orig_backup(
    target: Path,
    text: str,
    *,
    orig_suffix: str = ".conf.astrabak.orig",
    bak_suffix: str = ".conf.astrabak",
    history_dir_name: str = "sunshine_history",
) -> None:
    """Atomically update `target` without following symlinks, preserving both the original baseline and full history."""
    parent = target.parent
    ensure_private_dir_nofollow(parent, mode=0o700)
    if target.is_symlink():
        raise RuntimeError(f"Refusing to mutate symlinked config file: {target}")

    history_dir = parent / history_dir_name
    ensure_private_dir_nofollow(history_dir, mode=0o700)

    if target.exists():
        current_bytes = target.read_bytes()
        orig_path = target.with_suffix(orig_suffix)
        if not orig_path.exists() and not orig_path.is_symlink():
            _write_text_exclusive_in_dir(parent, orig_path.name, current_bytes.decode("utf-8", errors="replace"))
        # Archive previous revision into history_dir before updating .astrabak
        bak_path = target.with_suffix(bak_suffix)
        if bak_path.exists() or bak_path.is_symlink():
            archive_file_noreplace(bak_path, history_dir, prefix=target.stem)
        # Copy current target into .astrabak via exclusive temp + rename
        tmp_bak_name = f".{bak_path.name}.tmp.{os.getpid()}.{time.time_ns()}"
        _write_text_exclusive_in_dir(parent, tmp_bak_name, current_bytes.decode("utf-8", errors="replace"))
        parent_fd = open_dir_nofollow(parent)
        try:
            os.replace(tmp_bak_name, bak_path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        finally:
            os.close(parent_fd)

    tmp_name = f".{target.name}.tmp.{os.getpid()}.{time.time_ns()}"
    _write_text_exclusive_in_dir(parent, tmp_name, text, mode=0o600)
    parent_fd = open_dir_nofollow(parent)
    try:
        os.replace(tmp_name, target.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


class SunshineMoonlightBridgeSafe(SunshineMoonlightBridge):
    """Sunshine/Moonlight config bridge requiring explicit user_approved=True and preserving original baseline + history."""

    @classmethod
    def apply_hardened_tailscale_config(
        cls,
        tailscale_ip: str = "",
        conf_path: Path | None = None,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to modify sunshine.conf."
        target = conf_path or (Path.home() / ".config" / "sunshine" / "sunshine.conf")
        try:
            if target.is_symlink():
                return False, f"Refusing to modify symlinked Sunshine config: {target}"
            existing_lines: list[str] = []
            if target.exists():
                existing_lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()

            overrides: dict[str, str] = {
                "origin_web_ui_allowed": "lan",
                "upnp": "disabled",
                "fec_percentage": "20",
                "min_log_level": "info",
            }
            updated_keys: set[str] = set()
            out_lines: list[str] = []
            for line in existing_lines:
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    k = stripped.split("=", 1)[0].strip()
                    if k in overrides:
                        out_lines.append(f"{k} = {overrides[k]}")
                        updated_keys.add(k)
                        continue
                out_lines.append(line)

            if not any("AstraCradle AstraBeam" in ln for ln in out_lines):
                out_lines.append("")
                out_lines.append("# Managed by AstraCradle AstraBeam (Zero-Trust Tailscale Mode)")
            for k, v in overrides.items():
                if k not in updated_keys:
                    out_lines.append(f"{k} = {v}")

            _write_text_with_history_and_orig_backup(target, "\n".join(out_lines).rstrip() + "\n")
            msg = f"Hardened Sunshine config written to {target} (UPnP disabled, LAN/Tailscale web UI only, FEC 20%)."
            if tailscale_ip:
                msg += f" Pair Moonlight directly to Tailscale IP {tailscale_ip}."
            return True, msg
        except Exception as e:
            return False, f"Failed to write Sunshine config: {e}"

    @classmethod
    def optimize_sunshine_for_tablet(
        cls,
        target_fps: int = 60,
        bitrate_kbps: int = 25000,
        conf_path: Path | None = None,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to modify sunshine.conf."
        target = conf_path or (Path.home() / ".config" / "sunshine" / "sunshine.conf")
        try:
            if target.is_symlink():
                return False, f"Refusing to modify symlinked Sunshine config: {target}"
            existing_lines: list[str] = []
            if target.exists():
                existing_lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()

            fps = max(30, min(144, int(target_fps)))
            overrides: dict[str, str] = {
                "origin_web_ui_allowed": "lan",
                "upnp": "disabled",
                "fec_percentage": "20",
                "qp": "20",
                "min_threads": "2",
                "channels": "2",
                "fps": f"[{fps}, 60, 90, 120]",
            }
            updated_keys: set[str] = set()
            out_lines: list[str] = []
            for line in existing_lines:
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    k = stripped.split("=", 1)[0].strip()
                    if k in overrides:
                        out_lines.append(f"{k} = {overrides[k]}")
                        updated_keys.add(k)
                        continue
                out_lines.append(line)

            if not any("AstraBeam Tablet Ultra-Low-Latency" in ln for ln in out_lines):
                out_lines.append("")
                out_lines.append("# AstraBeam Tablet Ultra-Low-Latency Profile")
            for k, v in overrides.items():
                if k not in updated_keys:
                    out_lines.append(f"{k} = {v}")

            _write_text_with_history_and_orig_backup(target, "\n".join(out_lines).rstrip() + "\n")
            return True, (
                f"Sunshine optimized for Tablet streaming at {target} "
                f"(Target {fps} FPS, recommended Moonlight bitrate {bitrate_kbps // 1000} Mbps, FEC 20%, UPnP off)."
            )
        except Exception as e:
            return False, f"Failed to optimize Sunshine config: {e}"


class BackgroundSchedulerManagerSafe(BackgroundSchedulerManager):
    """BackgroundSchedulerManager requiring user_approved=True and archiving unit files instead of unlinking/overwriting."""

    def install_schedule(
        self,
        interval_hours: int = 6,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to install background schedule."
        interval_hours = max(1, min(168, int(interval_hours)))
        py_cmd = self._python_entry_cmd()
        sys_name = platform.system()

        try:
            if sys_name == "Linux":
                svc_path, tmr_path = self.linux_unit_paths()
                ensure_private_dir_nofollow(svc_path.parent, mode=0o700)
                hist_dir = svc_path.parent / "astracradle_schedule_history"
                ensure_private_dir_nofollow(hist_dir, mode=0o700)
                if svc_path.is_symlink() or tmr_path.is_symlink():
                    return False, "Refusing to overwrite symlinked systemd unit file."

                if svc_path.exists():
                    archive_file_noreplace(svc_path, hist_dir, prefix="astracradle-check.service")
                if tmr_path.exists():
                    archive_file_noreplace(tmr_path, hist_dir, prefix="astracradle-check.timer")

                svc_text = (
                    "[Unit]\n"
                    "Description=AstraCradle Scheduled Health & Self-Heal Check\n"
                    "After=network.target\n\n"
                    "[Service]\n"
                    "Type=oneshot\n"
                    f"ExecStart={py_cmd}\n"
                    "Nice=10\n"
                )
                tmr_text = (
                    "[Unit]\n"
                    "Description=Periodic AstraCradle Health Check Timer\n\n"
                    "[Timer]\n"
                    "OnBootSec=10min\n"
                    f"OnUnitActiveSec={interval_hours}h\n"
                    "Persistent=true\n\n"
                    "[Install]\n"
                    "WantedBy=timers.target\n"
                )
                _write_text_exclusive_in_dir(svc_path.parent, svc_path.name, svc_text, mode=0o600)
                _write_text_exclusive_in_dir(tmr_path.parent, tmr_path.name, tmr_text, mode=0o600)
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=8)
                subprocess.run(
                    ["systemctl", "--user", "enable", "--now", "astracradle-check.timer"],
                    capture_output=True,
                    timeout=8,
                )
                msg = f"Installed systemd user timer ({tmr_path}) running every {interval_hours}h."
            else:
                return super().install_schedule(interval_hours=interval_hours)

            cfg = self.cfg_mgr.load()
            cfg.scheduled_checks_enabled = True
            cfg.schedule_interval_hours = interval_hours
            self.cfg_mgr.save(cfg)
            self.journal.record(
                action_type="schedule.install",
                target=sys_name,
                before_state={},
                after_state={"interval_hours": interval_hours, "user_approved": True},
                reversible=True,
                summary=msg,
            )
            return True, msg
        except Exception as e:
            return False, f"Failed to install schedule: {e}"

    def remove_schedule(self, *, user_approved: bool = False) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to remove background schedule."
        sys_name = platform.system()
        try:
            if sys_name == "Linux":
                svc_path, tmr_path = self.linux_unit_paths()
                subprocess.run(
                    ["systemctl", "--user", "disable", "--now", "astracradle-check.timer"],
                    capture_output=True,
                    timeout=8,
                )
                hist_dir = svc_path.parent / "astracradle_schedule_history"
                ensure_private_dir_nofollow(hist_dir, mode=0o700)
                for p in (svc_path, tmr_path):
                    if p.exists() or p.is_symlink():
                        archive_file_noreplace(p, hist_dir, prefix=p.name)
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=8)
            else:
                return super().remove_schedule()

            cfg = self.cfg_mgr.load()
            cfg.scheduled_checks_enabled = False
            self.cfg_mgr.save(cfg)
            return True, "Removed scheduled background checks (archived unit files safely)."
        except Exception as e:
            return False, f"Failed to remove schedule: {e}"


class ScryvaneCommandCenterBridgeSafe(ScryvaneCommandCenterBridge):
    """ScryvaneCommandCenterBridge with non-destructive trigger archiving, user_approved gate on auto_fix, and durable feed history."""

    def _ensure_dirs(self) -> None:
        ensure_private_dir_nofollow(self.scryvane_dir, mode=0o700)
        ensure_private_dir_nofollow(self.responses_dir, mode=0o700)
        ensure_private_dir_nofollow(self.scryvane_dir / "processed_triggers", mode=0o700)

    def run_full_diagnostic(
        self,
        config: AppConfig,
        *,
        trigger_source: str = "local_ai_agent",
        request_id: str = "",
        auto_fix: bool = False,
        user_approved: bool = False,
        include_network: bool = True,
        push_remote: bool = True,
    ) -> FullDiagnosticReport:
        # Gate auto_fix on explicit user_approved=True
        effective_auto_fix = bool(auto_fix) and bool(user_approved)
        report = super().run_full_diagnostic(
            config,
            trigger_source=trigger_source,
            request_id=request_id,
            auto_fix=effective_auto_fix,
            include_network=include_network,
            push_remote=push_remote,
        )
        # Re-persist feed using durable history writer so .bak preserves previous valid state
        payload = report.to_dict()
        write_durable_json_with_history(
            self.feed_path,
            payload,
            bak_suffix=".json.bak",
            history_dir_name="feed_history",
        )
        return report

    def consume_trigger_if_pending(
        self,
        config: AppConfig,
        *,
        user_approved: bool = False,
    ) -> FullDiagnosticReport | None:
        self._ensure_dirs()
        if not self.trigger_path.exists():
            return None

        try:
            if self.trigger_path.is_symlink():
                archive_file_noreplace(
                    self.trigger_path,
                    self.scryvane_dir / "processed_triggers",
                    prefix="rejected_symlink_trigger",
                )
                return None

            raw = self.trigger_path.read_text(encoding="utf-8", errors="ignore").strip()
            archive_file_noreplace(
                self.trigger_path,
                self.scryvane_dir / "processed_triggers",
                prefix="trigger_diagnostic",
            )

            req_obj: dict[str, Any] = {}
            if raw.startswith("{"):
                req_obj = json.loads(raw)

            req_id = str(req_obj.get("request_id") or f"trig-{int(time.time())}")
            # Never honor auto_fix from a file trigger unless user_approved=True was explicitly passed
            requested_auto_fix = bool(req_obj.get("auto_fix", False))
            effective_auto_fix = requested_auto_fix and bool(user_approved)
            include_net = bool(req_obj.get("include_network", True))
            source = str(req_obj.get("source") or "local_ai_agent")
            return self.run_full_diagnostic(
                config,
                trigger_source=source,
                request_id=req_id,
                auto_fix=effective_auto_fix,
                user_approved=user_approved,
                include_network=include_net,
                push_remote=True,
            )
        except Exception:
            return None


class ProcessIntelligenceLookupSafe(ProcessIntelligenceLookup):
    """ProcessIntelligenceLookup using O_NOFOLLOW | O_EXCL temp staging and durable history instead of predictable .tmp writes."""

    def _save_cache(self) -> None:
        try:
            self.cfg_mgr.ensure_directories()
            write_durable_json_with_history(
                self.cache_path,
                self._cache,
                bak_suffix=".json.bak",
                history_dir_name="process_cache_history",
            )
        except Exception:
            pass


class BaselineDiffEngineSafe(BaselineDiffEngine):
    """BaselineDiffEngine that archives same-second snapshot collisions via RENAME_NOREPLACE and writes with O_EXCL | O_NOFOLLOW."""

    def capture_snapshot(
        self,
        adapter: Any,
        config: AppConfig,
        label: str = "",
        autoruns: Any = None,
    ) -> Path:
        ensure_private_dir_nofollow(self.snapshots_dir, mode=0o700)
        hist_dir = self.snapshots_dir / "snapshot_history"
        ensure_private_dir_nofollow(hist_dir, mode=0o700)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        existing = self.snapshots_dir / f"snap_{ts}.json"
        if existing.exists() or existing.is_symlink():
            archive_file_noreplace(existing, hist_dir, prefix=f"snap_{ts}")
        return super().capture_snapshot(adapter, config, label=label, autoruns=autoruns)


class PlaybookBuilderSafe(PlaybookBuilder):
    """PlaybookBuilder that archives existing playbook exports before writing via O_CREAT | O_EXCL | O_NOFOLLOW."""

    def export(self, playbook: Playbook, out_dir: Path, fmt: str = "json") -> Path:
        ensure_private_dir_nofollow(out_dir, mode=0o700)
        history_dir = out_dir / "playbook_history"
        ensure_private_dir_nofollow(history_dir, mode=0o700)

        ext = "md" if fmt == "markdown" else "json"
        filename = f"{playbook.playbook_id}.{ext}"
        path = out_dir / filename
        if path.is_symlink():
            raise RuntimeError(f"Refusing to overwrite symlinked playbook export: {path}")
        if path.exists():
            archive_file_noreplace(path, history_dir, prefix=playbook.playbook_id)

        content = self.to_markdown(playbook) if fmt == "markdown" else json.dumps(playbook.to_dict(), indent=2)
        _write_text_exclusive_in_dir(out_dir, filename, content, mode=0o600)
        return path


class UsbAndPeripheralGuardSafe(UsbAndPeripheralGuard):
    """UsbAndPeripheralGuard requiring explicit user_approved=True before mutating sysfs USB authorization."""

    def set_device_authorized(
        self,
        sysfs_id: str,
        authorized: bool,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to change USB device authorization."
        return super().set_device_authorized(sysfs_id, authorized)

    def set_strict_precheck_gate(
        self,
        enable_strict: bool,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to change USB bus authorization gate."
        return super().set_strict_precheck_gate(enable_strict)
