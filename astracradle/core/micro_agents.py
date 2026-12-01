"""Lightweight Parallel Micro-Agents for Program Integrity & Host PC Scanning, Auto-Fix & AI Alerts."""

from __future__ import annotations

import concurrent.futures
from dataclasses import asdict, dataclass, field
import gc
import json
import os
from pathlib import Path
import shutil
import stat
import threading
import time
from typing import Any

import psutil

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso


@dataclass
class MicroAgentFinding:
    agent: str  # program_integrity | disk_storage | thermal_memory | network_security | startup_service
    severity: str  # info | warning | critical
    target: str
    title: str
    detail: str
    auto_fixable: bool = False
    fixed: bool = False
    fix_action: str = ""
    notify_ai: bool = True


@dataclass
class MicroAgentReport:
    ok: bool
    duration_ms: float
    agents_run: list[str] = field(default_factory=list)
    findings: list[MicroAgentFinding] = field(default_factory=list)
    auto_fixed: list[str] = field(default_factory=list)
    ai_warnings: list[str] = field(default_factory=list)
    summary: str = ""
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "duration_ms": round(self.duration_ms, 2),
            "agents_run": list(self.agents_run),
            "findings": [asdict(f) for f in self.findings],
            "auto_fixed": list(self.auto_fixed),
            "ai_warnings": list(self.ai_warnings),
            "summary": self.summary,
            "updated_at": self.updated_at,
        }


class MicroAgentOrchestrator:
    """Runs 5 fast parallel micro-agents that scan AstraCradle + the host PC, auto-fix safe issues & warn the AI."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.report_path = cfg_mgr.state_dir / "micro_agents_report.json"
        self._lock = threading.RLock()
        self._last_report: MicroAgentReport | None = None
        self._dismissed_titles: set[str] = set()

    # ------------------------------------------------------------------
    # Micro-Agent 1: Program & Integrity Sentinel
    # ------------------------------------------------------------------
    def _agent_program_integrity(self, config: AppConfig, auto_fix: bool) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []

        # Check preload env hijacks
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

        # Check config.json symlink / corruption
        for p_main, p_bak in (
            (self.cfg_mgr.config_path, self.cfg_mgr.config_bak_path),
            (self.cfg_mgr.state_dir / "active_defense_state.json", self.cfg_mgr.state_dir / "active_defense_state.json.bak"),
        ):
            try:
                if p_main.is_symlink():
                    fixed = False
                    if auto_fix:
                        p_main.unlink()
                        if p_bak.exists() and not p_bak.is_symlink():
                            shutil.copy2(p_bak, p_main)
                        fixed = True
                    out.append(
                        MicroAgentFinding(
                            agent="program_integrity",
                            severity="critical",
                            target=str(p_main.name),
                            title=f"Removed symlink trap on {p_main.name}" if fixed else f"Symlink detected on {p_main.name}",
                            detail="Replaced unexpected symlink with regular file from shadow backup." if fixed else "Config/state file is a symlink.",
                            auto_fixable=True,
                            fixed=fixed,
                            fix_action="unlink_symlink_and_restore_bak" if fixed else "",
                            notify_ai=True,
                        )
                    )
            except OSError:
                pass

        if self.cfg_mgr.config_path.exists():
            try:
                raw = json.loads(self.cfg_mgr.config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config root not object")
            except Exception as exc:
                fixed = False
                if auto_fix and self.cfg_mgr.config_bak_path.exists():
                    try:
                        shutil.copy2(self.cfg_mgr.config_bak_path, self.cfg_mgr.config_path)
                        fixed = True
                    except Exception:
                        pass
                out.append(
                    MicroAgentFinding(
                        agent="program_integrity",
                        severity="warning" if fixed else "critical",
                        target="config.json",
                        title="Auto-repaired corrupted config.json from backup" if fixed else "config.json is corrupted",
                        detail=str(exc)[:140],
                        auto_fixable=True,
                        fixed=fixed,
                        fix_action="restore_config_bak" if fixed else "",
                        notify_ai=True,
                    )
                )

        # Enforce 0600 POSIX permissions on sensitive state files
        if os.name == "posix":
            for fp in (
                self.cfg_mgr.config_path,
                self.cfg_mgr.config_bak_path,
                self.cfg_mgr.forensic_log_path,
                self.cfg_mgr.state_dir / "active_defense_state.json",
            ):
                if not fp.exists():
                    continue
                try:
                    mode = stat.S_IMODE(fp.stat().st_mode)
                    if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IROTH):
                        fixed = False
                        if auto_fix:
                            os.chmod(fp, 0o600)
                            fixed = True
                        out.append(
                            MicroAgentFinding(
                                agent="program_integrity",
                                severity="warning",
                                target=fp.name,
                                title=f"Tightened permissive mode {oct(mode)} -> 0600 on {fp.name}" if fixed else f"Permissive mode {oct(mode)} on {fp.name}",
                                detail="Restricted file permissions to owner-only read/write.",
                                auto_fixable=True,
                                fixed=fixed,
                                fix_action="chmod_0600" if fixed else "",
                                notify_ai=(not fixed),
                            )
                        )
                except OSError:
                    pass
        return out

    # ------------------------------------------------------------------
    # Micro-Agent 2: PC Storage & Temp Sentinel
    # ------------------------------------------------------------------
    def _agent_disk_storage(self, config: AppConfig, auto_fix: bool) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        # 1. Clean orphaned .tmp artifacts inside AstraCradle state/base dirs
        cleaned_tmp = 0
        now_ts = time.time()
        for folder in (self.cfg_mgr.state_dir, self.cfg_mgr.base_dir):
            if not folder.exists():
                continue
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.is_file(follow_symlinks=False) and entry.name.endswith(".tmp"):
                            try:
                                st = entry.stat(follow_symlinks=False)
                                if (now_ts - st.st_mtime) > 30.0 and auto_fix:
                                    Path(entry.path).unlink(missing_ok=True)
                                    cleaned_tmp += 1
                            except OSError:
                                pass
            except OSError:
                pass
        if cleaned_tmp:
            out.append(
                MicroAgentFinding(
                    agent="disk_storage",
                    severity="info",
                    target="state_dir",
                    title=f"Cleaned {cleaned_tmp} orphaned .tmp artifact(s)",
                    detail="Removed stale atomic write temp files.",
                    auto_fixable=True,
                    fixed=True,
                    fix_action="unlink_stale_tmp",
                    notify_ai=False,
                )
            )

        # 2. Check host OS disk free space against safety floor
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
                        detail=f"Host disk free ({free_pct:.1f}%) is below safety floor ({floor_pct:.0f}%). Recommend running safe cache/temp cleanup.",
                        auto_fixable=False,
                        fixed=False,
                        notify_ai=True,
                    )
                )
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Micro-Agent 3: PC RAM, CPU & Thermal Sentinel
    # ------------------------------------------------------------------
    def _agent_thermal_memory(self, config: AppConfig, auto_fix: bool) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        try:
            vm = psutil.virtual_memory()
            ram_pct = float(vm.percent)
            if ram_pct >= 90.0:
                fixed = False
                if auto_fix:
                    gc.collect()
                    fixed = True
                out.append(
                    MicroAgentFinding(
                        agent="thermal_memory",
                        severity="critical" if ram_pct >= 95.0 else "warning",
                        target="system_ram",
                        title=f"High PC memory pressure: {ram_pct:.1f}% used",
                        detail="Triggered Python GC in AstraCradle; consider closing heavy idle apps or enabling RAM Guard.",
                        auto_fixable=True,
                        fixed=fixed,
                        fix_action="gc_collect_self" if fixed else "",
                        notify_ai=True,
                    )
                )
        except Exception:
            pass

        # Thermal check (non-blocking if sensor exposed on Linux)
        try:
            if hasattr(psutil, "sensors_temperatures"):
                temps = psutil.sensors_temperatures() or {}
                hottest_lbl = ""
                hottest_c = 0.0
                for chip, entries in temps.items():
                    for ent in entries:
                        cur = float(getattr(ent, "current", 0.0) or 0.0)
                        if cur > hottest_c and cur < 140.0:
                            hottest_c = cur
                            hottest_lbl = f"{chip}:{ent.label or 'sensor'}"
                if hottest_c >= 88.0:
                    out.append(
                        MicroAgentFinding(
                            agent="thermal_memory",
                            severity="critical" if hottest_c >= 95.0 else "warning",
                            target=hottest_lbl,
                            title=f"High hardware temperature detected ({hottest_c:.0f}C on {hottest_lbl})",
                            detail="System thermals are elevated; notify user to check fan curve or heavy background load.",
                            auto_fixable=False,
                            fixed=False,
                            notify_ai=True,
                        )
                    )
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Micro-Agent 4: PC Network & Security Sentinel
    # ------------------------------------------------------------------
    def _agent_network_security(self, config: AppConfig, auto_fix: bool) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        # 1. Check active defense state file for lockdown / quarantined IPs
        state_p = self.cfg_mgr.state_dir / "active_defense_state.json"
        if state_p.exists():
            try:
                st = json.loads(state_p.read_text(encoding="utf-8"))
                if st.get("lockdown_active"):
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
                q_ips = st.get("quarantined_ips") or {}
                if isinstance(q_ips, dict) and q_ips:
                    out.append(
                        MicroAgentFinding(
                            agent="network_security",
                            severity="warning",
                            target="astrabeam_perimeter",
                            title=f"{len(q_ips)} hostile IP(s) quarantined locally",
                            detail=", ".join(list(q_ips.keys())[:4]),
                            auto_fixable=False,
                            fixed=False,
                            notify_ai=True,
                        )
                    )
            except Exception:
                pass

        # 2. Check Sunshine UPnP & AstraBeam port collision (47990)
        try:
            from .astrabeam import SunshineMoonlightBridge

            s_conf = SunshineMoonlightBridge.default_sunshine_conf_path()
            if s_conf.exists():
                txt = s_conf.read_text(encoding="utf-8", errors="ignore")
                if "upnp" in txt.lower():
                    for ln in txt.splitlines():
                        st_l = ln.strip().lower()
                        if st_l.startswith("upnp") and any(x in st_l for x in ("= enabled", "= true", "= 1")):
                            fixed = False
                            if auto_fix:
                                new_txt = txt.replace(ln, "upnp = disabled")
                                s_conf.write_text(new_txt, encoding="utf-8")
                                fixed = True
                            out.append(
                                MicroAgentFinding(
                                    agent="network_security",
                                    severity="warning",
                                    target=str(s_conf.name),
                                    title="Disabled insecure Sunshine UPnP exposure" if fixed else "Sunshine UPnP WAN exposure enabled",
                                    detail="Prevents external UPnP port forwarding of local stream server.",
                                    auto_fixable=True,
                                    fixed=fixed,
                                    fix_action="disable_sunshine_upnp" if fixed else "",
                                    notify_ai=True,
                                )
                            )
                            break
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Micro-Agent 5: Startup, Lockfile & Service Sentinel
    # ------------------------------------------------------------------
    def _agent_startup_service(self, config: AppConfig, auto_fix: bool) -> list[MicroAgentFinding]:
        out: list[MicroAgentFinding] = []
        # 1. Stale single-instance lockfile check
        lock_p = self.cfg_mgr.state_dir / "astracradle.lock"
        if lock_p.exists():
            try:
                raw_pid = lock_p.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0]
                pid = int(raw_pid)
                if pid != os.getpid() and not psutil.pid_exists(pid):
                    fixed = False
                    if auto_fix:
                        lock_p.unlink(missing_ok=True)
                        fixed = True
                    out.append(
                        MicroAgentFinding(
                            agent="startup_service",
                            severity="warning",
                            target="astracradle.lock",
                            title=f"Removed stale instance lockfile (dead PID {pid})" if fixed else f"Stale lockfile found (dead PID {pid})",
                            detail="Cleared dead process lock so future launches will not stall.",
                            auto_fixable=True,
                            fixed=fixed,
                            fix_action="remove_stale_lock" if fixed else "",
                            notify_ai=False,
                        )
                    )
            except Exception:
                pass

        # 2. Check recent crash history
        if self.cfg_mgr.crash_history_path.exists():
            try:
                hist = json.loads(self.cfg_mgr.crash_history_path.read_text(encoding="utf-8"))
                if isinstance(hist, list) and hist:
                    last = hist[-1]
                    if isinstance(last, dict) and last.get("unresolved"):
                        out.append(
                            MicroAgentFinding(
                                agent="startup_service",
                                severity="warning",
                                target="crash_history.json",
                                title="Unresolved recent AstraCradle crash report detected",
                                detail=str(last.get("summary") or last.get("exception") or "Inspect crash diagnostics")[:140],
                                auto_fixable=False,
                                fixed=False,
                                notify_ai=True,
                            )
                        )
            except Exception:
                pass
        return out

    # ------------------------------------------------------------------
    # Orchestration & AI Briefings
    # ------------------------------------------------------------------
    def run_scan(self, config: AppConfig, *, auto_fix: bool = True) -> MicroAgentReport:
        t0 = time.perf_counter()
        tasks = {
            "program_integrity": self._agent_program_integrity,
            "disk_storage": self._agent_disk_storage,
            "thermal_memory": self._agent_thermal_memory,
            "network_security": self._agent_network_security,
            "startup_service": self._agent_startup_service,
        }
        all_findings: list[MicroAgentFinding] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            futs = {pool.submit(fn, config, auto_fix): name for name, fn in tasks.items()}
            for fut, _name in futs.items():
                try:
                    all_findings.extend(fut.result(timeout=4.0))
                except Exception:
                    pass

        auto_fixed = [f.title for f in all_findings if f.fixed]
        ai_warnings = [
            f"[{f.severity.upper()}:{f.agent}] {f.title} ({f.detail})"
            for f in all_findings
            if f.notify_ai and not f.fixed and f.title not in self._dismissed_titles
        ]
        unresolved_warn = [f for f in all_findings if not f.fixed and f.severity in ("warning", "critical")]
        dur_ms = (time.perf_counter() - t0) * 1000.0
        summary = (
            f"Micro-Agents ({len(tasks)} active, {dur_ms:.1f}ms): "
            f"{len(auto_fixed)} auto-fixed · {len(ai_warnings)} AI warning(s) · "
            f"{'HEALTHY' if not unresolved_warn else 'ATTENTION NEEDED'}"
        )
        rep = MicroAgentReport(
            ok=(len(unresolved_warn) == 0),
            duration_ms=dur_ms,
            agents_run=list(tasks.keys()),
            findings=all_findings,
            auto_fixed=auto_fixed,
            ai_warnings=ai_warnings,
            summary=summary,
        )
        with self._lock:
            self._last_report = rep
            try:
                self.cfg_mgr.ensure_directories()
                tid = threading.get_ident()
                tmp = self.report_path.with_name(f".{self.report_path.name}.{tid}.tmp")
                tmp.write_bytes(json.dumps(rep.to_dict(), indent=2).encode("utf-8"))
                tmp.replace(self.report_path)
            except Exception:
                pass
        if (auto_fixed or ai_warnings) and self.journal is not None:
            try:
                self.journal.log_event(
                    component="MicroAgents",
                    action="micro_agent_sweep",
                    how=summary,
                    why="Continuous program + host PC micro-agent health & security scan",
                    outcome="warning" if ai_warnings else "ok",
                )
            except Exception:
                pass
        return rep

    def get_last_report(self) -> MicroAgentReport | None:
        with self._lock:
            return self._last_report

    def get_ai_alert_brief(self, config: AppConfig | None = None, *, refresh_if_missing: bool = True) -> str:
        """Compact alert summary injected into Stephen AI context so it can notify the user or auto-fix."""
        with self._lock:
            rep = self._last_report
        if rep is None and refresh_if_missing and config is not None:
            rep = self.run_scan(config, auto_fix=True)
        if rep is None:
            return ""
        if not rep.ai_warnings and not rep.auto_fixed:
            return "Micro-Agents: All 5 program & host PC sentinels clean."
        parts: list[str] = []
        if rep.auto_fixed:
            parts.append("Auto-fixed: " + "; ".join(rep.auto_fixed[:4]))
        if rep.ai_warnings:
            parts.append("WARN USER / FIX NEEDED: " + " | ".join(rep.ai_warnings[:4]))
        return " ; ".join(parts)[:520]

    def dismiss_alerts(self) -> int:
        with self._lock:
            if self._last_report is None:
                return 0
            cnt = len(self._last_report.ai_warnings)
            for f in self._last_report.findings:
                if f.notify_ai and not f.fixed:
                    self._dismissed_titles.add(f.title)
            self._last_report.ai_warnings.clear()
            return cnt
