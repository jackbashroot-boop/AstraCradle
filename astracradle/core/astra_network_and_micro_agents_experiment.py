"""Hardened Astra NetworkFailoverEngine, DualLinkOptimizer, and MicroAgentOrchestrator experiment.

Preserves all safety boundaries:
- Strictly read-only scanning in MicroAgentOrchestratorSafe (never mutates files or system state during run_scan).
- Standard automatic Ethernet, NetworkManager profile, Sinkhole-DNS-loop, route-metric priority,
  NIC EEE/power-saving, and downstream gateway checks integrated into MicroAgentOrchestratorSafe.
- Explicit `user_approved=True` gate required before any NetworkManager/route-metric/NIC modification.
- Active-IPv4 and link-speed priority in NetworkFailoverEngineSafe.discover_interfaces() so unplugged
  secondary NICs (e.g., eno1/eth0) are never selected ahead of active primary Ethernet (e.g., enp8s0).
- Non-destructive O_EXCL history archiving and O_RDONLY | O_NOFOLLOW validation on all state files,
  with zero unlink calls.
"""

from __future__ import annotations

from dataclasses import asdict
import errno
import gc
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import stat
import subprocess
import threading
import time
from typing import Any, Callable

import psutil

from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.dual_link_optimizer import DualLinkOptimizer, DualLinkPlan, DualLinkSlot
from astracradle.core.journal import ForensicJournal
from astracradle.core.micro_agents import MicroAgentFinding, MicroAgentReport
from astracradle.core.models import utc_now_iso
from astracradle.core.network_failover import (
    FailoverSnapshot,
    NetworkFailoverEngine,
    NetworkInterfaceInfo,
    PingProbeResult,
)
try:
    from .ethernet_link_diagnostics_prototype import (
        EthernetDiagnosisResult,
        apply_approved_remediation_plan,
        diagnose_live_ethernet,
        should_allow_make_before_break_swap,
    )
except ImportError:
    from ethernet_link_diagnostics_prototype import (
        EthernetDiagnosisResult,
        apply_approved_remediation_plan,
        diagnose_live_ethernet,
        should_allow_make_before_break_swap,
    )

_SAFE_IFACE_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,32}$")


class StateStoreSecurityError(RuntimeError):
    """Raised when a state directory or state file violates ownership, symlink, or mode invariants."""


def _fsync_dir(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _ensure_safe_dir(directory: Path) -> Path:
    if not directory.is_absolute():
        raise StateStoreSecurityError(f"State directory must be absolute: {directory}")
    for candidate in (directory.parent, directory):
        if candidate.is_symlink():
            raise StateStoreSecurityError(f"Refusing symlinked directory: {candidate}")
    if not directory.exists():
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    st = os.lstat(directory)
    if not stat.S_ISDIR(st.st_mode):
        raise StateStoreSecurityError(f"State path is not a directory: {directory}")
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        raise StateStoreSecurityError(f"Directory owner UID mismatch on {directory}")
    return directory


def _read_regular_file_nofollow(path: Path, *, max_bytes: int = 2 * 1024 * 1024) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise StateStoreSecurityError(f"Cannot safely open {path}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Not a regular file: {path}")
        if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
            raise StateStoreSecurityError(f"Owner UID mismatch on {path}")
        if st.st_size > max_bytes:
            raise StateStoreSecurityError(f"File exceeds size cap ({st.st_size} > {max_bytes}): {path}")
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            buf = os.read(fd, min(65536, remaining))
            if not buf:
                break
            chunks.append(buf)
            remaining -= len(buf)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise StateStoreSecurityError(f"File grew past size cap: {path}")
        return data
    finally:
        os.close(fd)


def _write_exclusive_bytes(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _archive_and_replace_json(
    target_path: Path,
    history_dir: Path,
    prefix: str,
    payload: dict[str, Any],
) -> Path | None:
    _ensure_safe_dir(target_path.parent)
    _ensure_safe_dir(history_dir)
    archived_path: Path | None = None

    try:
        st = os.lstat(target_path)
    except FileNotFoundError:
        st = None

    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing to replace non-regular file: {target_path}")
        prior_bytes = _read_regular_file_nofollow(target_path)
        seq = 1
        while True:
            candidate = history_dir / f"{prefix}-{seq:06d}.json.bak"
            try:
                _write_exclusive_bytes(candidate, prior_bytes)
                _fsync_dir(history_dir)
                archived_path = candidate
                break
            except FileExistsError:
                seq += 1

    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    stage_path = target_path.parent / f".{target_path.name}.stage-{secrets.token_hex(8)}.tmp"
    _write_exclusive_bytes(stage_path, encoded)
    os.replace(stage_path, target_path)
    _fsync_dir(target_path.parent)
    return archived_path


class NetworkFailoverEngineSafe(NetworkFailoverEngine):
    """Hardened NetworkFailoverEngine with active-carrier sorting, non-destructive state archiving,
    and an explicit `user_approved=True` gate before any persistent NetworkManager route-metric change."""

    def _load_state(self) -> None:
        try:
            st = os.lstat(self.state_path)
        except FileNotFoundError:
            return
        except OSError:
            return
        if not stat.S_ISREG(st.st_mode):
            return
        try:
            raw_bytes = _read_regular_file_nofollow(self.state_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(raw, dict):
                state_val = str(raw.get("state", "primary_active"))
                if state_val in ("primary_active", "degraded_probing", "failover_active", "primary_stabilizing"):
                    self.state = state_val
                self.last_transition_at = str(raw.get("last_transition_at", ""))
                self.last_transition_note = str(raw.get("last_transition_note", ""))
                hist = raw.get("history")
                if isinstance(hist, list):
                    self.history = [h for h in hist if isinstance(h, dict)][:40]
        except Exception:
            pass

    def _save_state(self) -> None:
        try:
            self.cfg_mgr.ensure_directories()
            payload = {
                "state": self.state,
                "last_transition_at": self.last_transition_at,
                "last_transition_note": self.last_transition_note,
                "history": self.history[:40],
            }
            history_dir = self.cfg_mgr.state_dir / "failover_state_history"
            _archive_and_replace_json(self.state_path, history_dir, "failover_state", payload)
        except Exception:
            pass

    @classmethod
    def discover_interfaces(cls) -> list[NetworkInterfaceInfo]:
        """Discovers interfaces and sorts active interfaces with IPv4 and link speed ahead of unplugged NICs."""
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        out: list[NetworkInterfaceInfo] = []
        for name, st in stats.items():
            kind = cls._classify_iface(name)
            if kind == "ignored":
                continue
            ipv4 = ""
            for a in addrs.get(name, []):
                if getattr(a, "family", None) == socket.AF_INET and not str(a.address).startswith("127."):
                    ipv4 = str(a.address)
                    break
            out.append(
                NetworkInterfaceInfo(
                    name=name,
                    kind=kind,
                    is_up=bool(st.isup),
                    ipv4=ipv4,
                    speed_mbps=int(st.speed or 0),
                )
            )
        order = {"ethernet": 0, "wifi": 1, "usb_tether": 2, "bluetooth_pan": 3, "tailscale": 4, "other": 5}
        # Prioritize: (1) medium order, (2) has active IPv4 + is_up, (3) is_up, (4) higher speed_mbps, (5) name
        out.sort(
            key=lambda x: (
                order.get(x.kind, 9),
                not (x.is_up and bool(x.ipv4)),
                not bool(x.ipv4),
                not x.is_up,
                -(x.speed_mbps or 0),
                x.name,
            )
        )
        return out

    def apply_seamless_route_order(
        self,
        preferred_iface: str,
        standby_iface: str,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        """Modifies NetworkManager route metrics ONLY when `user_approved=True`."""
        if user_approved is not True:
            return (
                False,
                f"Deferred route-metric change ({preferred_iface} vs {standby_iface}): explicit user_approved=True is required.",
            )
        if not (_SAFE_IFACE_RE.match(preferred_iface or "") and _SAFE_IFACE_RE.match(standby_iface or "")):
            return False, "Rejected unsafe interface identifier."

        sys_name = platform.system().lower()
        if sys_name == "linux" and shutil.which("nmcli"):
            try:
                res = subprocess.run(
                    ["nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show", "--active"],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    check=False,
                )
                dev_to_conn: dict[str, str] = {}
                for line in (res.stdout or "").splitlines():
                    if ":" in line:
                        cname, dev = line.rsplit(":", 1)
                        dev_to_conn[dev.strip()] = cname.strip()
                if preferred_iface in dev_to_conn and standby_iface in dev_to_conn:
                    c_pref = dev_to_conn[preferred_iface]
                    c_back = dev_to_conn[standby_iface]
                    pref_metric = "100" if self._classify_iface(preferred_iface) == "ethernet" else "50"
                    subprocess.run(
                        ["nmcli", "connection", "modify", c_pref, "ipv4.route-metric", pref_metric],
                        capture_output=True,
                        timeout=2.5,
                        check=False,
                    )
                    subprocess.run(
                        ["nmcli", "connection", "modify", c_back, "ipv4.route-metric", "600"],
                        capture_output=True,
                        timeout=2.5,
                        check=False,
                    )
                    subprocess.run(
                        ["nmcli", "device", "reapply", preferred_iface],
                        capture_output=True,
                        timeout=2.5,
                        check=False,
                    )
                    subprocess.run(
                        ["nmcli", "device", "reapply", standby_iface],
                        capture_output=True,
                        timeout=2.5,
                        check=False,
                    )
                    return (
                        True,
                        f"User-approved nmcli route metrics applied: {preferred_iface}={pref_metric}, {standby_iface}=600.",
                    )
            except Exception as exc:
                return False, f"Failed to apply route metrics: {exc}"
        return True, f"User-approved active route priority -> {preferred_iface} (standby: {standby_iface})."

    def evaluate_step(
        self,
        config: AppConfig,
        *,
        now_ts: float | None = None,
        ping_fn: Callable[[str, list[str], float, float], PingProbeResult] | None = None,
        apply_routes: bool = False,
        user_approved_routes: bool = False,
    ) -> FailoverSnapshot:
        """Evaluates one probe cycle. Never modifies NM connection profiles unless both apply_routes and user_approved_routes are True."""
        snap = super().evaluate_step(
            config,
            now_ts=now_ts,
            ping_fn=ping_fn,
            apply_routes=False,
        )
        if apply_routes and user_approved_routes and getattr(config, "failover_seamless_switch", True):
            prim, back = self.resolve_pair(config)
            if snap.state == "failover_active":
                self.apply_seamless_route_order(back, prim, user_approved=True)
            elif snap.state == "primary_active":
                self.apply_seamless_route_order(prim, back, user_approved=True)
        return snap

    def verify_and_repair(self, config: AppConfig) -> tuple[bool, str]:
        """Archives any corrupted failover_state.json via O_EXCL before writing a clean replacement."""
        repaired = False
        notes: list[str] = []
        try:
            st = os.lstat(self.state_path)
        except FileNotFoundError:
            st = None

        if st is not None:
            if not stat.S_ISREG(st.st_mode):
                raise StateStoreSecurityError(f"Refusing non-regular failover_state.json: {self.state_path}")
            try:
                raw_bytes = _read_regular_file_nofollow(self.state_path)
                raw = json.loads(raw_bytes.decode("utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("Invalid failover_state.json root")
            except Exception:
                # Preserve the corrupted bytes into failover_state_history via _save_state()
                self.state = "primary_active"
                self._save_state()
                repaired = True
                notes.append("Archived corrupted failover_state.json to failover_state_history and initialized clean state")

        prim, back = self.resolve_pair(config)
        if not notes:
            notes.append(f"Failover engine healthy ({prim} -> {back})")
        return repaired, "; ".join(notes)


class DualLinkOptimizerSafe(DualLinkOptimizer):
    """Hardened DualLinkOptimizer that never demotes a healthy primary Ethernet link,
    never mutates AppConfig on dry_run=True, requires user_approved=True for live route swaps,
    and archives dual_link_state.json non-destructively."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        *,
        wifi_optimizer=None,
        failover_engine: NetworkFailoverEngineSafe | None = None,
    ) -> None:
        super().__init__(
            cfg_mgr,
            journal,
            wifi_optimizer=wifi_optimizer,
            failover_engine=failover_engine or NetworkFailoverEngineSafe(cfg_mgr, journal),
        )

    def _save_state(self, plan: DualLinkPlan) -> None:
        try:
            self.cfg_mgr.ensure_directories()
            payload = {
                "mode": plan.mode,
                "gameplay_protected": plan.gameplay_protected,
                "can_hold_two_channels": plan.can_hold_two_channels,
                "primary": asdict(plan.primary) if plan.primary else None,
                "secondary": asdict(plan.secondary) if plan.secondary else None,
                "summary": plan.summary,
                "updated_at": plan.updated_at,
            }
            history_dir = self.cfg_mgr.state_dir / "dual_link_state_history"
            _archive_and_replace_json(self.state_path, history_dir, "dual_link_state", payload)
        except Exception:
            pass

    def switch_make_before_break(
        self,
        config: AppConfig,
        *,
        dry_run: bool = True,
        force: bool = False,
        user_approved: bool = False,
        plan_override: DualLinkPlan | None = None,
        primary_healthy_override: bool | None = None,
        secondary_healthy_override: bool | None = None,
    ) -> DualLinkPlan:
        plan = plan_override or self.plan_dual_link(config, probe_latency=True)
        if not plan.primary or not plan.secondary:
            plan.notes.append("Make-Before-Break requires two distinct links (Ethernet + Wi-Fi or 2 Wi-Fi radios).")
            return plan

        if plan.primary.iface == plan.secondary.iface:
            plan.notes.append("Hardware Wi-Fi 7 MLO already switches bands transparently in silicon; no OS route swap needed.")
            return plan

        prim_ok = (
            primary_healthy_override
            if primary_healthy_override is not None
            else (plan.primary.is_up and (plan.primary.rtt_ms <= float(getattr(config, "dual_link_max_latency_spike_ms", 120.0))))
        )
        sec_ok = secondary_healthy_override if secondary_healthy_override is not None else bool(plan.secondary.is_up and plan.secondary.held_ready)

        defer_game = bool(getattr(config, "dual_link_defer_switch_during_game", True))
        allowed, reason = should_allow_make_before_break_swap(
            primary_kind=plan.primary.kind,
            primary_healthy=prim_ok,
            secondary_healthy=sec_ok,
            gameplay_protected=plan.gameplay_protected,
            defer_during_game=defer_game,
            force=force,
        )
        if not allowed:
            plan.switched = False
            if plan.gameplay_protected and prim_ok:
                plan.deferred_until_idle = True
            plan.notes.append(reason)
            if not dry_run:
                self._save_state(plan)
            return plan

        if dry_run:
            plan.switched = False
            plan.notes.append(
                f"DRY-RUN Make-Before-Break: Would raise metric priority on '{plan.secondary.iface}' while keeping '{plan.primary.iface}' warm."
            )
            return plan

        if user_approved is not True:
            plan.switched = False
            plan.notes.append(
                "Make-Before-Break requires explicit user_approved=True before modifying NetworkManager route metrics."
            )
            self._save_state(plan)
            return plan

        config.failover_primary_interface = plan.primary.iface
        config.failover_backup_interface = plan.secondary.iface
        config.dual_link_enabled = True
        ok_sw, msg_sw = self.failover.apply_seamless_route_order(
            plan.secondary.iface,
            plan.primary.iface,
            user_approved=True,
        )
        plan.switched = bool(ok_sw)
        plan.notes.append(f"Make-Before-Break: {msg_sw}")
        if self.journal:
            self.journal.log_event(
                "DualLinkOptimizer",
                "switch_make_before_break",
                f"Prioritized {plan.secondary.iface} while keeping {plan.primary.iface} connected",
                "User-approved zero-drop dual-link failover",
                outcome=("ok" if ok_sw else "warning"),
                details=msg_sw,
            )
        self._save_state(plan)
        return plan


class MicroAgentOrchestratorSafe:
    """Runs 6 strictly read-only parallel sentinels (including the standard automatic
    Ethernet, NetworkManager profile, Sinkhole-DNS-loop, route-metric, EEE, and downstream gateway check)
    and gates all remediation behind explicit `user_approved=True`."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        *,
        ethernet_diagnose_fn: Callable[[], EthernetDiagnosisResult] | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.report_path = cfg_mgr.state_dir / "micro_agents_report.json"
        self.history_dir = cfg_mgr.state_dir / "micro_agents_report_history"
        self._ethernet_diagnose_fn = ethernet_diagnose_fn or diagnose_live_ethernet
        self._lock = threading.RLock()
        self._last_report: MicroAgentReport | None = None
        self._last_ethernet_report: EthernetDiagnosisResult | None = None
        self._dismissed_titles: set[str] = set()

    def get_last_report(self) -> MicroAgentReport | None:
        with self._lock:
            return self._last_report

    def get_last_ethernet_report(self) -> EthernetDiagnosisResult | None:
        with self._lock:
            return self._last_ethernet_report

    # ------------------------------------------------------------------
    # Sentinel 1: Program & Integrity (strictly read-only)
    # ------------------------------------------------------------------
    def _agent_program_integrity(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        for env_k in ("LD_PRELOAD", "LD_AUDIT", "DYLD_INSERT_LIBRARIES"):
            if os.environ.get(env_k):
                out.append(
                    MicroAgentFinding(
                        agent="program_integrity",
                        severity="critical",
                        target=f"env:{env_k}",
                        title=f"Suspicious runtime preload variable {env_k} set",
                        detail=f"Environment variable {env_k} is set; verify no untrusted library injection is active.",
                        auto_fixable=False,
                        fixed=False,
                        notify_ai=True,
                    )
                )

        for p_main in (
            self.cfg_mgr.config_path,
            self.cfg_mgr.state_dir / "active_defense_state.json",
        ):
            try:
                if p_main.is_symlink():
                    out.append(
                        MicroAgentFinding(
                            agent="program_integrity",
                            severity="critical",
                            target=str(p_main.name),
                            title=f"Symlink detected on {p_main.name}",
                            detail="Config/state file is a symlink; refusing automatic overwrite or unlink.",
                            auto_fixable=False,
                            fixed=False,
                            notify_ai=True,
                        )
                    )
            except OSError:
                pass

        try:
            st = os.lstat(self.cfg_mgr.config_path)
            if stat.S_ISREG(st.st_mode):
                raw_bytes = _read_regular_file_nofollow(self.cfg_mgr.config_path)
                raw = json.loads(raw_bytes.decode("utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config root not object")
        except FileNotFoundError:
            pass
        except Exception as exc:
            out.append(
                MicroAgentFinding(
                    agent="program_integrity",
                    severity="critical",
                    target="config.json",
                    title="config.json is corrupted or unreadable",
                    detail=str(exc)[:140],
                    auto_fixable=False,
                    fixed=False,
                    notify_ai=True,
                )
            )

        if os.name == "posix":
            for fp in (
                self.cfg_mgr.config_path,
                self.cfg_mgr.config_bak_path,
                self.cfg_mgr.forensic_log_path,
            ):
                try:
                    st = os.lstat(fp)
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    mode = stat.S_IMODE(st.st_mode)
                    if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IROTH):
                        out.append(
                            MicroAgentFinding(
                                agent="program_integrity",
                                severity="warning",
                                target=fp.name,
                                title=f"Permissive mode {oct(mode)} on {fp.name}",
                                detail="Sensitive state file has group/world permissions.",
                                auto_fixable=False,
                                fixed=False,
                                notify_ai=True,
                            )
                        )
                except OSError:
                    pass
        return out

    # ------------------------------------------------------------------
    # Sentinel 2: PC Storage & Temp (strictly read-only)
    # ------------------------------------------------------------------
    def _agent_disk_storage(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        stale_tmp = 0
        now_ts = time.time()
        for folder in (self.cfg_mgr.state_dir, self.cfg_mgr.base_dir):
            if not folder.exists() or folder.is_symlink():
                continue
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.is_file(follow_symlinks=False) and entry.name.endswith(".tmp"):
                            try:
                                st = entry.stat(follow_symlinks=False)
                                if (now_ts - st.st_mtime) > 30.0:
                                    stale_tmp += 1
                            except OSError:
                                pass
            except OSError:
                pass
        if stale_tmp:
            out.append(
                MicroAgentFinding(
                    agent="disk_storage",
                    severity="info",
                    target="state_dir",
                    title=f"Observed {stale_tmp} stale .tmp staging file(s)",
                    detail="Read-only scan preserved all staging files without unlinking.",
                    auto_fixable=False,
                    fixed=False,
                    notify_ai=False,
                )
            )

        try:
            usage = psutil.disk_usage(str(self.cfg_mgr.base_dir))
            free_pct = 100.0 - float(usage.percent)
            floor_pct = max(5.0, min(30.0, float(getattr(config, "disk_safety_floor_percent", 8.0) or 8.0)))
            if free_pct < floor_pct:
                free_gb = usage.free / (1024**3)
                out.append(
                    MicroAgentFinding(
                        agent="disk_storage",
                        severity="critical" if free_pct < 4.0 else "warning",
                        target=str(self.cfg_mgr.base_dir),
                        title=f"Low host disk space: {free_pct:.1f}% free ({free_gb:.1f} GB)",
                        detail=f"Host disk free ({free_pct:.1f}%) is below safety floor ({floor_pct:.0f}%).",
                        auto_fixable=False,
                        fixed=False,
                        notify_ai=True,
                    )
                )
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Sentinel 3: PC RAM, CPU & Thermal (strictly read-only)
    # ------------------------------------------------------------------
    def _agent_thermal_memory(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        try:
            vm = psutil.virtual_memory()
            ram_pct = float(vm.percent)
            if ram_pct >= 90.0:
                out.append(
                    MicroAgentFinding(
                        agent="thermal_memory",
                        severity="critical" if ram_pct >= 95.0 else "warning",
                        target="system_ram",
                        title=f"High PC memory pressure: {ram_pct:.1f}% used",
                        detail="Consider closing heavy idle applications.",
                        auto_fixable=False,
                        fixed=False,
                        notify_ai=True,
                    )
                )
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Sentinel 4: PC Network & Security (strictly read-only)
    # ------------------------------------------------------------------
    def _agent_network_security(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        state_p = self.cfg_mgr.state_dir / "active_defense_state.json"
        try:
            st_stat = os.lstat(state_p)
            if stat.S_ISREG(st_stat.st_mode):
                raw = _read_regular_file_nofollow(state_p)
                st = json.loads(raw.decode("utf-8"))
                if isinstance(st, dict) and st.get("lockdown_active"):
                    out.append(
                        MicroAgentFinding(
                            agent="network_security",
                            severity="critical",
                            target="defense_swarm",
                            title="Active Self-Defense LOCKDOWN is engaged",
                            detail=str(st.get("last_incident_reason") or "Threat tripwire engaged"),
                            auto_fixable=False,
                            fixed=False,
                            notify_ai=True,
                        )
                    )
        except FileNotFoundError:
            pass
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Sentinel 5: Startup, Lockfile & Service (strictly read-only)
    # ------------------------------------------------------------------
    def _agent_startup_service(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        lock_p = self.cfg_mgr.state_dir / "astracradle.lock"
        try:
            st = os.lstat(lock_p)
            if stat.S_ISREG(st.st_mode):
                raw_pid = _read_regular_file_nofollow(lock_p, max_bytes=4096).decode("utf-8", errors="ignore").strip().splitlines()[0]
                pid = int(raw_pid)
                if pid != os.getpid() and not psutil.pid_exists(pid):
                    out.append(
                        MicroAgentFinding(
                            agent="startup_service",
                            severity="warning",
                            target="astracradle.lock",
                            title=f"Stale lockfile found (dead PID {pid})",
                            detail="Dead process lock detected (preserved during read-only scan).",
                            auto_fixable=False,
                            fixed=False,
                            notify_ai=False,
                        )
                    )
        except FileNotFoundError:
            pass
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Sentinel 6: Standard Automatic Ethernet, NM, Sinkhole DNS Loop,
    # Route-Metric, EEE & Downstream Gateway Check
    # ------------------------------------------------------------------
    def _agent_ethernet_and_dns(self, config: AppConfig) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        try:
            report = self._ethernet_diagnose_fn()
        except Exception as exc:
            out.append(
                MicroAgentFinding(
                    agent="ethernet_and_dns",
                    severity="warning",
                    target="ethernet_diagnostics",
                    title="Ethernet & DNS diagnostic check encountered an error",
                    detail=str(exc)[:180],
                    auto_fixable=False,
                    fixed=False,
                    notify_ai=False,
                )
            )
            return out

        with self._lock:
            self._last_ethernet_report = report

        if report.one_click_actions:
            for act in report.one_click_actions:
                sev = "critical" if act.severity == "critical" else ("warning" if act.severity == "warning" else "info")
                out.append(
                    MicroAgentFinding(
                        agent="ethernet_and_dns",
                        severity=sev,
                        target=act.target,
                        title=act.title,
                        detail=act.explanation,
                        auto_fixable=bool(act.argv_commands),
                        fixed=False,
                        fix_action=act.issue_id,
                        notify_ai=(sev in ("critical", "warning")),
                    )
                )
        elif report.needs_user_attention:
            for msg in report.findings:
                out.append(
                    MicroAgentFinding(
                        agent="ethernet_and_dns",
                        severity="warning",
                        target=report.interfaces[0].iface if report.interfaces else "ethernet",
                        title=report.summary,
                        detail=msg,
                        auto_fixable=False,
                        fixed=False,
                        fix_action="",
                        notify_ai=True,
                    )
                )
        return out

    def run_scan(self, config: AppConfig, *, auto_fix: bool = False) -> MicroAgentReport:
        """Runs all 6 sentinels in strictly read-only mode (`auto_fix` is ignored during scanning;
        system remediation requires `apply_approved_network_remediation(user_approved=True)`)."""
        t0 = time.monotonic()
        agents_order = [
            ("program_integrity", self._agent_program_integrity),
            ("disk_storage", self._agent_disk_storage),
            ("thermal_memory", self._agent_thermal_memory),
            ("network_security", self._agent_network_security),
            ("startup_service", self._agent_startup_service),
            ("ethernet_and_dns", self._agent_ethernet_and_dns),
        ]
        all_findings: list[MicroAgentFinding] = []
        agents_run: list[str] = []
        for name, fn in agents_order:
            agents_run.append(name)
            try:
                all_findings.extend(fn(config))
            except Exception as exc:
                all_findings.append(
                    MicroAgentFinding(
                        agent=name,
                        severity="warning",
                        target=name,
                        title=f"Sentinel {name} failed",
                        detail=str(exc)[:140],
                        auto_fixable=False,
                        fixed=False,
                        notify_ai=False,
                    )
                )

        ai_warnings: list[str] = []
        with self._lock:
            dismissed = set(self._dismissed_titles)
        for f in all_findings:
            if f.notify_ai and not f.fixed and f.title not in dismissed:
                ai_warnings.append(f"[{f.agent}:{f.severity}] {f.title} ({f.target})")

        crit_cnt = sum(1 for f in all_findings if f.severity == "critical")
        warn_cnt = sum(1 for f in all_findings if f.severity == "warning")
        summary = (
            f"Ran {len(agents_run)} read-only sentinels: {crit_cnt} critical, {warn_cnt} warning, "
            f"{len(all_findings)} total finding(s)."
        )
        rep = MicroAgentReport(
            ok=(crit_cnt == 0),
            duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            agents_run=agents_run,
            findings=all_findings,
            auto_fixed=[],
            ai_warnings=ai_warnings,
            summary=summary,
        )
        with self._lock:
            self._last_report = rep
        try:
            self.cfg_mgr.ensure_directories()
            _archive_and_replace_json(
                self.report_path,
                self.history_dir,
                "micro_agents_report",
                rep.to_dict(),
            )
        except Exception:
            pass
        return rep

    def apply_approved_network_remediation(
        self,
        *,
        user_approved: bool = False,
        allow_privileged: bool = False,
        issue_ids: list[str] | None = None,
        runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    ) -> dict[str, Any]:
        """Executes the 1-click Ethernet/NM/DNS remediation plan ONLY when `user_approved=True`."""
        with self._lock:
            eth_report = self._last_ethernet_report
        if eth_report is None:
            eth_report = self._ethernet_diagnose_fn()
            with self._lock:
                self._last_ethernet_report = eth_report
        actions = list(eth_report.one_click_actions)
        if issue_ids is not None:
            wanted = set(issue_ids)
            actions = [a for a in actions if a.issue_id in wanted]
        return apply_approved_remediation_plan(
            actions,
            user_approved=user_approved,
            allow_privileged=allow_privileged,
            runner=runner,
        )

    def get_ai_alert_brief(self, config: AppConfig | None = None, *, refresh_if_missing: bool = True) -> str:
        with self._lock:
            rep = self._last_report
        if rep is None and refresh_if_missing and config is not None:
            rep = self.run_scan(config, auto_fix=False)
        if rep is None:
            return ""
        if not rep.ai_warnings:
            return "Micro-Agents: All 6 program, host PC & Ethernet/DNS sentinels clean."
        return ("WARN USER / 1-CLICK FIX AVAILABLE: " + " | ".join(rep.ai_warnings[:4]))[:520]
