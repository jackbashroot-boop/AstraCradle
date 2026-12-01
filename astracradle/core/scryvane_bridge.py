"""Full PC Diagnostic Orchestrator & Scryvane Command Center Telemetry/Trigger Bridge."""

from __future__ import annotations

import concurrent.futures
from dataclasses import asdict, dataclass, field
import ipaddress
import json
import os
from pathlib import Path
import platform
import socket
import threading
import time
from typing import Any
from urllib.parse import urlparse

import psutil

from .. import __version__
from .active_defense import ActiveSelfDefenseEngine
from .config import AppConfig, ConfigManager
from .diagnostics import DiagnosticsEngine
from .journal import ForensicJournal
from .micro_agents import MicroAgentOrchestrator
from .models import utc_now_iso
from .os_adapters import BaseOSAdapter, get_os_adapter
from .telemetry import TelemetryCollector, format_bytes
from .telemetry_history import GpuTelemetryCollector


@dataclass
class FullDiagnosticReport:
    schema_version: str
    generated_at: str
    trigger_source: str  # local_ai_agent | scryvane | cli | ui
    request_id: str
    duration_ms: float
    hostname: str
    os_platform: str
    astra_version: str
    overall_status: str  # healthy | warning | critical | lockdown
    health_score: int
    telemetry: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    micro_agents: dict[str, Any] = field(default_factory=dict)
    security_swarm: dict[str, Any] = field(default_factory=dict)
    storage: list[dict[str, Any]] = field(default_factory=list)
    network: dict[str, Any] = field(default_factory=dict)
    actions_taken: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommended_fixes: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ScryvaneCommandCenterBridge:
    """Runs comprehensive PC diagnostics & streams/receives triggers with Scryvane Command Center."""

    SCHEMA_VERSION = "scryvane.diagnostic.v1"

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        *,
        adapter: BaseOSAdapter | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.adapter = adapter or get_os_adapter(cfg_mgr.config_path.parent)
        self.scryvane_dir = cfg_mgr.base_dir / "scryvane"
        self.feed_path = self.scryvane_dir / "scryvane_command_center_feed.json"
        self.feed_bak_path = self.scryvane_dir / "scryvane_command_center_feed.json.bak"
        self.trigger_path = self.scryvane_dir / "trigger_diagnostic.json"
        self.responses_dir = self.scryvane_dir / "responses"
        self._lock = threading.RLock()
        self._last_report: FullDiagnosticReport | None = None

    def _ensure_dirs(self) -> None:
        self.scryvane_dir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def is_safe_scryvane_url(url: str) -> bool:
        """Allows only localhost/loopback HTTP, Tailscale CGNAT HTTP, or HTTPS endpoints (anti-SSRF)."""
        raw = str(url or "").strip()
        if not raw:
            return False
        try:
            parsed = urlparse(raw)
        except Exception:
            return False
        if parsed.scheme == "https" and parsed.hostname:
            return True
        if parsed.scheme == "http" and parsed.hostname:
            host = parsed.hostname.strip().lower()
            if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".ts.net"):
                return True
            try:
                addr = ipaddress.ip_address(host)
                return addr.is_loopback or (addr in ipaddress.ip_network("100.64.0.0/10"))
            except ValueError:
                return False
        return False

    def _atomic_write_json(self, path: Path, payload: dict[str, Any], bak_path: Path | None = None) -> None:
        self._ensure_dirs()
        raw = json.dumps(payload, indent=2).encode("utf-8")
        tid = threading.get_ident()
        tmp = path.with_name(f".{path.name}.{tid}.tmp")
        tmp.write_bytes(raw)
        tmp.replace(path)
        if bak_path is not None:
            tmp_b = bak_path.with_name(f".{bak_path.name}.{tid}.tmp")
            tmp_b.write_bytes(raw)
            tmp_b.replace(bak_path)
        if os.name == "posix":
            for p in (path, bak_path):
                if p is not None and p.exists():
                    try:
                        os.chmod(p, 0o600)
                    except OSError:
                        pass

    def _collect_storage(self) -> list[dict[str, Any]]:
        disks: list[dict[str, Any]] = []
        seen: set[str] = set()
        try:
            for part in psutil.disk_partitions(all=False):
                mp = str(part.mountpoint or "")
                if not mp or mp in seen:
                    continue
                if part.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay"):
                    continue
                seen.add(mp)
                try:
                    u = psutil.disk_usage(mp)
                    disks.append(
                        {
                            "device": part.device,
                            "mountpoint": mp,
                            "fstype": part.fstype,
                            "total_gb": round(u.total / (1024**3), 2),
                            "free_gb": round(u.free / (1024**3), 2),
                            "used_percent": round(float(u.percent), 1),
                        }
                    )
                except OSError:
                    continue
        except Exception:
            pass
        return disks[:12]

    def _collect_network(self, include_network: bool) -> dict[str, Any]:
        net_info: dict[str, Any] = {
            "hostname": socket.gethostname(),
            "interfaces": [],
            "tailscale_running": False,
            "tailscale_ip": "",
            "tailscale_dns": "",
        }
        try:
            addrs = psutil.net_if_addrs()
            stats = psutil.net_if_stats()
            for ifname, addr_list in addrs.items():
                if ifname == "lo":
                    continue
                is_up = bool(stats.get(ifname).isup) if ifname in stats else False
                ipv4 = [a.address for a in addr_list if a.family == socket.AF_INET]
                if ipv4 or is_up:
                    net_info["interfaces"].append(
                        {"name": ifname, "up": is_up, "ipv4": ipv4[:2]}
                    )
        except Exception:
            pass
        if include_network:
            try:
                from .astrabeam import TailscaleDiscovery

                ts = TailscaleDiscovery.get_status(timeout=1.0)
                net_info["tailscale_running"] = bool(ts.running)
                net_info["tailscale_ip"] = str(ts.self_ip or "")
                net_info["tailscale_dns"] = str(ts.magic_dns_name or "")
            except Exception:
                pass
        return net_info

    def push_to_scryvane(self, payload: dict[str, Any], config: AppConfig) -> tuple[bool, str]:
        """Pushes the diagnostic/command-center JSON feed to Scryvane's configured endpoint (if set)."""
        url = str(getattr(config, "scryvane_endpoint_url", "") or "").strip()
        if not url:
            return True, f"Saved local Scryvane feed at {self.feed_path}"
        if not self.is_safe_scryvane_url(url):
            return False, f"Blocked unsafe Scryvane endpoint URL: {url}"
        import urllib.request

        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"AstraCradle/{__version__}",
            "X-Astra-Schema": self.SCHEMA_VERSION,
        }
        tok = str(getattr(config, "scryvane_api_token", "") or "").strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                return (200 <= resp.status < 300), f"Pushed to Scryvane ({resp.status})"
        except Exception as exc:
            return False, f"Scryvane push failed: {exc}"

    def run_full_diagnostic(
        self,
        config: AppConfig,
        *,
        trigger_source: str = "local_ai_agent",
        request_id: str = "",
        auto_fix: bool = False,
        include_network: bool = True,
        push_remote: bool = True,
    ) -> FullDiagnosticReport:
        """Executes a complete multi-subsystem PC + Astra diagnostic check and updates the Scryvane feed."""
        t0 = time.perf_counter()
        req_id = str(request_id or f"diag_{int(time.time() * 1000)}")
        tc = TelemetryCollector(getattr(config, "excluded_processes", []))
        diag_engine = DiagnosticsEngine()
        micro_orch = MicroAgentOrchestrator(self.cfg_mgr, self.journal)
        defense = ActiveSelfDefenseEngine(self.cfg_mgr, self.journal)

        # Run independent diagnostic legs concurrently for speed
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            f_snap = pool.submit(tc.collect, self.adapter, include_dns=include_network, include_process_details=False)
            f_gpu = pool.submit(GpuTelemetryCollector.collect)
            f_micro = pool.submit(micro_orch.run_scan, config, auto_fix=auto_fix)
            f_def = pool.submit(defense.protect_self_and_system, config, auto_protect=auto_fix)
            f_net = pool.submit(self._collect_network, include_network)
            f_stor = pool.submit(self._collect_storage)

            snap = f_snap.result()
            gpu = f_gpu.result()
            micro_rep = f_micro.result()
            def_rep = f_def.result()
            net_info = f_net.result()
            storage_info = f_stor.result()

        diag_rep = diag_engine.run_scan(snap, self.adapter, config)
        swarm_st = defense.get_swarm_status()

        actions_taken: list[str] = list(micro_rep.auto_fixed) + list(def_rep.actions_taken)
        warnings: list[str] = list(micro_rep.ai_warnings) + list(def_rep.warnings)
        recommended_fixes: list[dict[str, Any]] = []
        for f in diag_rep.findings:
            if f.severity in ("medium", "high", "critical"):
                warnings.append(f"[OS:{f.severity.upper()}] {f.title}")
            manual_hint = f.manual_steps[0] if f.manual_steps else ""
            if manual_hint or f.can_auto_fix or f.action_id:
                recommended_fixes.append(
                    {
                        "source": f"os_diagnostics:{f.subsystem}",
                        "title": f.title,
                        "severity": f.severity,
                        "auto_fixable": bool(f.can_auto_fix),
                        "action": manual_hint or f.action_id or f.summary,
                    }
                )
        for mf in micro_rep.findings:
            if not mf.fixed and mf.auto_fixable:
                recommended_fixes.append(
                    {
                        "source": f"micro_agent:{mf.agent}",
                        "title": mf.title,
                        "severity": mf.severity,
                        "auto_fixable": True,
                        "action": mf.fix_action or mf.detail,
                    }
                )

        overall_status = "healthy"
        if swarm_st.get("lockdown_active"):
            overall_status = "lockdown"
        elif any(f.severity == "critical" for f in micro_rep.findings if not f.fixed) or diag_rep.health_score < 60:
            overall_status = "critical"
        elif warnings or diag_rep.health_score < 85:
            overall_status = "warning"

        reclaimable_bytes = sum(
            int(t.size_bytes) for t in diag_rep.cache_targets if t.exists and t.risk in ("zero", "low")
        )
        telemetry_dict = {
            "cpu_percent": round(float(snap.cpu_percent), 1),
            "ram_percent": round(float(snap.mem_percent), 1),
            "ram_used": format_bytes(snap.mem_used_bytes),
            "ram_total": format_bytes(snap.mem_total_bytes),
            "gpu_name": gpu.name if gpu.available else "Integrated",
            "gpu_temp_c": round(float(gpu.temperature_c), 1) if gpu.available else None,
            "gpu_util_percent": round(float(gpu.utilization_percent), 1) if gpu.available else None,
            "top_processes": [
                {
                    "pid": p.pid,
                    "name": p.name,
                    "cpu_percent": round(float(p.cpu_percent), 1),
                    "memory_mb": round(float(p.memory_mb), 1),
                }
                for p in snap.top_processes[:8]
            ],
        }
        diag_dict = {
            "health_score": diag_rep.health_score,
            "reclaimable_mb": round(reclaimable_bytes / (1024 * 1024), 1),
            "startup_items_count": len(diag_rep.startup_items),
            "findings_count": len(diag_rep.findings),
            "findings": [
                {
                    "title": f.title,
                    "severity": f.severity,
                    "subsystem": f.subsystem,
                    "summary": f.summary,
                    "can_auto_fix": bool(f.can_auto_fix),
                }
                for f in diag_rep.findings[:12]
            ],
        }

        dur_ms = (time.perf_counter() - t0) * 1000.0
        summary = (
            f"Full Diagnostic ({trigger_source}, {dur_ms:.0f}ms): status={overall_status.upper()} · "
            f"health={diag_rep.health_score}/100 · {len(warnings)} warning(s) · "
            f"{len(actions_taken)} auto-fix(es) · swarm={str(swarm_st.get('posture', 'normal')).upper()}"
        )
        report = FullDiagnosticReport(
            schema_version=self.SCHEMA_VERSION,
            generated_at=utc_now_iso(),
            trigger_source=str(trigger_source),
            request_id=req_id,
            duration_ms=round(dur_ms, 2),
            hostname=socket.gethostname(),
            os_platform=f"{platform.system()} {platform.release()}",
            astra_version=__version__,
            overall_status=overall_status,
            health_score=int(diag_rep.health_score),
            telemetry=telemetry_dict,
            diagnostics=diag_dict,
            micro_agents=micro_rep.to_dict(),
            security_swarm=swarm_st,
            storage=storage_info,
            network=net_info,
            actions_taken=actions_taken,
            warnings=warnings,
            recommended_fixes=recommended_fixes,
            summary=summary,
        )

        payload = report.to_dict()
        with self._lock:
            self._last_report = report
            try:
                self._atomic_write_json(self.feed_path, payload, self.feed_bak_path)
            except Exception:
                pass

        if push_remote and bool(getattr(config, "scryvane_enabled", True)) and str(getattr(config, "scryvane_endpoint_url", "") or "").strip():
            self.push_to_scryvane(payload, config)

        if self.journal is not None:
            try:
                self.journal.log_event(
                    component="ScryvaneBridge",
                    action="full_diagnostic",
                    how=summary,
                    why=f"Full PC diagnostic triggered by {trigger_source}",
                    outcome="warning" if warnings else "ok",
                )
            except Exception:
                pass
        return report

    def get_latest_feed(self) -> dict[str, Any] | None:
        with self._lock:
            if self._last_report is not None:
                return self._last_report.to_dict()
        for cand in (self.feed_path, self.feed_bak_path):
            if not cand.exists():
                continue
            try:
                raw = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                continue
        return None

    def consume_trigger_if_pending(self, config: AppConfig) -> FullDiagnosticReport | None:
        """Allows Scryvane to trigger a full diagnostic via local IPC file `scryvane/trigger_diagnostic.json`."""
        with self._lock:
            if not self.trigger_path.exists():
                return None
            try:
                req_obj = json.loads(self.trigger_path.read_text(encoding="utf-8"))
                if not isinstance(req_obj, dict):
                    req_obj = {}
            except Exception:
                req_obj = {}
            try:
                self.trigger_path.unlink(missing_ok=True)
            except OSError:
                pass

        req_id = str(req_obj.get("request_id") or f"scryvane_{int(time.time() * 1000)}")
        auto_fix = bool(req_obj.get("auto_fix", False))
        include_network = bool(req_obj.get("include_network", True))
        rep = self.run_full_diagnostic(
            config,
            trigger_source=str(req_obj.get("requested_by") or "scryvane"),
            request_id=req_id,
            auto_fix=auto_fix,
            include_network=include_network,
            push_remote=True,
        )
        safe_id = "".join(ch for ch in req_id if ch.isalnum() or ch in ("_", "-"))[:64] or "latest"
        try:
            self._atomic_write_json(self.responses_dir / f"{safe_id}.json", rep.to_dict())
        except Exception:
            pass
        return rep
