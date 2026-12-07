"""Extracted System, Process, Thermal, Storage & Safe-Fix Tool Handlers for HermesAgentManager."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

import psutil

from .config import AppConfig
from .hermes_action_gate import guard_handler_action
from .safe_fix_pipeline import SafeFixPipeline
from .telemetry import TelemetryCollector, format_bytes
from .telemetry_history import GpuTelemetryCollector


_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def handle_system_tool(
    mgr: Any,
    name: str,
    args: dict[str, Any],
    config: AppConfig,
    adapter: Any,
    perm: str,
) -> dict[str, Any] | None:
    """Executes system/process/storage tools. Returns None if `name` is not handled here."""
    blocked = guard_handler_action(mgr, name, args, config, domain="system")
    if blocked is not None:
        return blocked
    if name == "astra_system_status":
        tc = mgr.telemetry or TelemetryCollector(config.excluded_processes)
        snap = tc.collect(adapter, include_dns=False, include_process_details=False)
        gpu = GpuTelemetryCollector.collect()
        return {
            "ok": True,
            "os": f"{snap.os_family} {snap.os_release}",
            "cpu_percent": snap.cpu_percent,
            "ram_percent": snap.mem_percent,
            "ram_used": format_bytes(snap.mem_used_bytes),
            "ram_total": format_bytes(snap.mem_total_bytes),
            "gpu": gpu.name if gpu.available else "Integrated",
            "gpu_temp_c": gpu.temperature_c,
            "top_processes": [
                {"pid": p.pid, "name": p.name, "cpu": p.cpu_percent, "mem_mb": p.memory_mb}
                for p in snap.top_processes[:6]
            ],
        }

    if name == "astra_deep_scan":
        tc = mgr.telemetry or TelemetryCollector(config.excluded_processes)
        snap = tc.collect(adapter, include_dns=True, include_process_details=False)
        from .diagnostics import DiagnosticsEngine

        diag = mgr.diagnostics or DiagnosticsEngine()
        rep = diag.run_scan(snap, adapter, config)
        return {
            "ok": True,
            "health_score": rep.health_score,
            "findings_count": len(rep.findings),
            "findings": [
                {"title": f.title, "severity": f.severity, "summary": f.summary}
                for f in rep.findings[:8]
            ],
        }

    if name == "astra_full_diagnostic":
        act = str(args.get("action") or "run").strip().lower()
        auto_fix = bool(args.get("auto_fix", False)) and perm != "read_only"
        include_net = bool(args.get("include_network", True))
        bridge = mgr.get_scryvane_bridge()
        if act == "latest":
            latest = bridge.get_latest_feed()
            if latest is not None:
                return {"ok": True, **latest}
        rep = bridge.run_full_diagnostic(
            config,
            trigger_source="local_ai_agent",
            auto_fix=auto_fix,
            include_network=include_net,
            push_remote=(act in ("run", "push_scryvane")),
        )
        res = rep.to_dict()
        res["ok"] = True
        res["scryvane_feed_path"] = str(bridge.feed_path)
        if bool(args.get("auto_fix", False)) and perm == "read_only":
            res["read_only_note"] = "Read-Only mode active: ran non-mutating diagnostic; user approval needed for fixes."
        return res

    if name == "astra_fix_safe":
        dry = bool(args.get("dry_run", True))
        if perm == "read_only" and not dry:
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1). Preview with dry_run=true instead."}
        pipe = SafeFixPipeline(
            mgr.cfg_mgr,
            mgr.journal,
            executor=mgr.executor,
            rollback_mgr=mgr.rollback_mgr,
            safe_fixer=mgr.safe_fixer,
            ram_standby_mgr=mgr.ram_standby_mgr,
        )
        return pipe.run(adapter, config, dry_run=dry)

    if name == "astra_process_lookup":
        q = str(args.get("query", "")).strip()
        if not q:
            procs_list: list[dict[str, Any]] = []
            for pr in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
                try:
                    mi = pr.info.get("memory_info")
                    rss_mb = round((mi.rss / (1024 * 1024)) if mi else 0.0, 1)
                    procs_list.append(
                        {
                            "pid": pr.info.get("pid"),
                            "name": pr.info.get("name") or "",
                            "cpu_percent": round(float(pr.info.get("cpu_percent") or 0.0), 1),
                            "ram_mb": rss_mb,
                        }
                    )
                except Exception:
                    continue
            procs_list.sort(key=lambda x: (x["cpu_percent"], x["ram_mb"]), reverse=True)
            return {"ok": True, "top_processes": procs_list[:12], "total_sampled": len(procs_list)}
        if mgr.proc_lookup is not None:
            res = mgr.proc_lookup.lookup(q, allow_web=False)
            return {"ok": True, "name": res.name, "status": res.status, "description": res.brief_description}
        from .process_lookup import ProcessIntelligenceLookup

        res = ProcessIntelligenceLookup(mgr.cfg_mgr).lookup(q, allow_web=False)
        return {"ok": True, "name": res.name, "status": res.status, "description": res.brief_description}

    if name == "astra_probalance_and_profile":
        act = str(args.get("action", "status"))
        if act != "status" and perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
        from .probalance import ProBalanceEngine

        pb = mgr.probalance or ProBalanceEngine(mgr.cfg_mgr, mgr.journal)
        if act == "status":
            return {
                "ok": True,
                "active_profile": config.active_profile,
                "probalance_enabled": config.probalance_enabled,
                "restrained_count": len(pb.restrained),
                "recent_events": pb.recent_events[:6],
            }
        if act == "set_profile":
            target_prof = str(args.get("profile_name") or "Balanced Daily")
            if target_prof not in ("Balanced Daily", "Gaming / Low-Latency", "Silent / Battery", "Workstation / Render"):
                return {"ok": False, "error": f"Unknown profile '{target_prof}'."}
            config.apply_profile(target_prof)
            mgr.cfg_mgr.save(config)
            return {"ok": True, "active_profile": config.active_profile}
        if act == "restrain_hogs":
            tc = mgr.telemetry or TelemetryCollector(config.excluded_processes)
            snap = tc.collect(adapter, include_dns=False, include_process_details=False)
            prev_pb = config.probalance_enabled
            config.probalance_enabled = True
            notes = pb.evaluate_tick(snap.top_processes, "", config, dry_run=False)
            config.probalance_enabled = prev_pb
            return {"ok": True, "notes": notes[:8], "restrained_count": len(pb.restrained)}
        if act == "revert":
            ok_r, msg_r = pb.revert_all(config, dry_run=False)
            return {"ok": ok_r, "message": msg_r}
        return {"ok": False, "error": f"Unknown ProBalance action: {act}"}

    if name == "astra_process_manage":
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
        pid = int(args.get("pid", 0) or 0)
        act = str(args.get("action", "renice"))
        why = str(args.get("reason", "Hermes AI process management"))
        if pid <= 0:
            return {"ok": False, "error": "Valid positive PID required."}
        if mgr.executor is None:
            from .executor import GuardedExecutor
            from .rollback import RollbackManager

            ex = GuardedExecutor(mgr.cfg_mgr, mgr.rollback_mgr or RollbackManager(mgr.cfg_mgr), mgr.journal)
        else:
            ex = mgr.executor
        if act == "terminate":
            ok_ap, msg_ap = mgr._request_mutation_approval(
                f"Terminate Process PID {pid}",
                f"Hermes wants to terminate PID {pid}.\nReason: {why}",
                config,
            )
            if not ok_ap:
                return {"ok": False, "blocked": True, "error": msg_ap}
            mgr._record_hermes_rollback("process_terminate", f"Terminated PID {pid}", why)
            ok_p, msg_p = ex.safe_terminate_process(pid, config, why=why)
        else:
            ok_p, msg_p = ex.safe_renice_process(pid, config)
        return {"ok": ok_p, "pid": pid, "action": act, "message": msg_p}

    if name == "astra_startup_audit":
        act = str(args.get("action", "list"))
        if act == "disable" and perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
        from .autoruns_audit import AutorunsAndGhostAuditor
        from .rollback import RollbackManager

        aud = mgr.autoruns_auditor or AutorunsAndGhostAuditor(
            mgr.cfg_mgr, mgr.rollback_mgr or RollbackManager(mgr.cfg_mgr), mgr.journal, elevation=mgr.elevation
        )
        entries = aud.scan_autoruns(adapter, include_system=False)
        if act == "list":
            return {
                "ok": True,
                "count": len(entries),
                "entries": [
                    {
                        "id": e.entry_id,
                        "name": e.name,
                        "enabled": e.enabled,
                        "impact": e.impact,
                        "explanation": getattr(e, "explanation", ""),
                    }
                    for e in entries[:15]
                ],
            }
        eid = str(args.get("entry_id", "")).strip()
        target_e = next((e for e in entries if e.entry_id == eid), None)
        if target_e is None:
            return {"ok": False, "error": f"Startup entry '{eid}' not found among user entries."}
        ok_ap, msg_ap = mgr._request_mutation_approval(
            f"Disable Startup Item '{target_e.name}'",
            f"Hermes wants to disable startup autorun '{target_e.name}' ({eid}).",
            config,
        )
        if not ok_ap:
            return {"ok": False, "blocked": True, "error": msg_ap}
        ok_t, msg_t = aud.toggle_autorun_entry(target_e, enable=False, dry_run=False)
        return {"ok": ok_t, "entry_id": eid, "message": msg_t}

    if name == "astra_services_and_storage":
        failed_units: list[str] = []
        if shutil.which("systemctl"):
            for cmd in (["systemctl", "--user", "--failed", "--no-pager", "--plain"], ["systemctl", "--failed", "--no-pager", "--plain"]):
                try:
                    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=4, creationflags=_WIN_NO_WINDOW)
                    for ln in (pr.stdout or "").splitlines():
                        if "failed" in ln.lower() and not ln.strip().startswith("0 "):
                            failed_units.append(ln.strip()[:160])
                except Exception:
                    pass
        disks: list[dict[str, Any]] = []
        try:
            for part in psutil.disk_partitions(all=False):
                if any(skip in (part.fstype or "").lower() for skip in ("squashfs", "tmpfs", "devtmpfs", "overlay")):
                    continue
                try:
                    du = psutil.disk_usage(part.mountpoint)
                    disks.append({
                        "mount": part.mountpoint,
                        "fs": part.fstype,
                        "free_gb": round(du.free / (1024**3), 1),
                        "total_gb": round(du.total / (1024**3), 1),
                        "used_pct": du.percent,
                    })
                except Exception:
                    continue
        except Exception:
            pass
        ports_summary: list[str] = []
        if shutil.which("ss"):
            try:
                pr = subprocess.run(["ss", "-tuln"], capture_output=True, text=True, timeout=4, creationflags=_WIN_NO_WINDOW)
                ports_summary = [ln.strip()[:120] for ln in (pr.stdout or "").splitlines()[1:18]]
            except Exception:
                pass
        return {
            "ok": True,
            "failed_systemd_units": failed_units[:15],
            "disks": disks[:10],
            "listening_ports": ports_summary,
            "rocm_multi_gpu": mgr.detect_rocm_multi_gpu_conflict(),
        }

    if name == "astra_adaptive_storage":
        from .adaptive_storage import AdaptiveMeshStorageEngine
        from .chassis_profiles import ChassisProfileEngine

        act = str(args.get("action") or "status").strip().lower()
        if act in ("chassis_context", "apply_smart_profile"):
            cpe = ChassisProfileEngine(mgr.cfg_mgr, mgr.journal)
            if act == "apply_smart_profile":
                if perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Profile change blocked in Read-Only mode."}
                return cpe.apply_smart_profile(config, save=True)
            return {"ok": True, **cpe.detect_context(config).to_dict()}

        mesh = AdaptiveMeshStorageEngine(mgr.cfg_mgr, mgr.journal, rollback_mgr=mgr.rollback_mgr)
        if act in ("status", "discover", "setup_mesh"):
            drives = mesh.discover_drives()
            return mesh.ensure_virtual_mesh_layout(drives)
        if act == "verify":
            return mesh.verify_mesh_integrity()
        if act == "place_file":
            dry = bool(args.get("dry_run", False))
            if not dry and perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Mesh file placement blocked in Read-Only mode."}
            src_p = str(args.get("path") or "").strip()
            if not src_p:
                return {"ok": False, "error": "Missing source 'path' for place_file."}
            return mesh.place_file_safely(
                src_p,
                category=str(args.get("category") or "Documents"),
                move=bool(args.get("move", False)),
                mirror_copies=int(args.get("mirror_copies") or 1),
                dry_run=dry,
            )
        return mesh.ensure_virtual_mesh_layout()

    return None
