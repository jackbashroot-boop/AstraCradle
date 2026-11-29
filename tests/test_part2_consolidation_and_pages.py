"""Tests for Part 2 consolidation, modular page extraction, SafeFixPipeline, and unified GPU probing."""

from __future__ import annotations

import inspect
import tempfile
from unittest.mock import patch

from astracradle.core.config import ConfigManager
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.hermes_tools_net import handle_network_tool
from astracradle.core.hermes_tools_sys import handle_system_tool
from astracradle.core.journal import ForensicJournal
from astracradle.core.os_adapters import get_os_adapter
from astracradle.core.rollback import RollbackManager
from astracradle.core.safe_fix_pipeline import SafeFixPipeline
from astracradle.core.telemetry import TelemetryCollector
from astracradle.core.telemetry_history import GpuTelemetry, GpuTelemetryCollector


def test_safe_fix_pipeline_dry_run() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg_mgr = ConfigManager(base_dir=td)
        cfg = cfg_mgr.load()
        rb = RollbackManager(cfg_mgr)
        jn = ForensicJournal(cfg_mgr)
        pipe = SafeFixPipeline(cfg_mgr, jn, rollback_mgr=rb)
        res = pipe.run(get_os_adapter(), cfg, dry_run=True)
        assert res["ok"] is True
        assert res["dry_run"] is True
        assert isinstance(res["notes"], list)
        assert isinstance(res["summary"], str) and len(res["summary"]) > 0


def test_hermes_tools_sys_and_net_dispatch() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg_mgr = ConfigManager(base_dir=td)
        cfg = cfg_mgr.load()
        rb = RollbackManager(cfg_mgr)
        jn = ForensicJournal(cfg_mgr)
        hm = HermesAgentManager(cfg_mgr, jn, rollback_mgr=rb)
        adapter = get_os_adapter()

        # Direct system & network handler pass-through check
        assert handle_system_tool(hm, "unknown_tool", {}, cfg, adapter, "safe_write") is None
        assert handle_network_tool(hm, "unknown_tool", {}, cfg, "safe_write") is None

        # Dispatch via HermesAgentManager.execute_tool
        sys_res = hm.execute_tool("astra_system_status", {}, cfg)
        assert sys_res["ok"] is True
        assert "cpu_percent" in sys_res and "ram_percent" in sys_res

        proc_res = hm.execute_tool("astra_process_lookup", {"query": "python"}, cfg)
        assert proc_res["ok"] is True
        assert "description" in proc_res and proc_res.get("name") == "python"
        top_res = hm.execute_tool("astra_process_lookup", {}, cfg)
        assert top_res["ok"] is True and "top_processes" in top_res

        mesh_res = hm.execute_tool("astra_adaptive_storage", {"action": "status"}, cfg)
        assert mesh_res["ok"] is True
        assert "drives" in mesh_res

        wifi_res = hm.execute_tool("astra_wifi_check", {"action": "status"}, cfg)
        assert wifi_res["ok"] is True
        assert "summary" in wifi_res and "details" in wifi_res

        lan_res = hm.execute_tool("astra_lan_and_sinkhole", {"action": "sinkhole_status"}, cfg)
        assert lan_res["ok"] is True
        assert "blocked_domain_count" in lan_res


def test_unified_gpu_probe_delegated_from_telemetry() -> None:
    fake_gpu = GpuTelemetry(
        available=True,
        name="NVIDIA RTX Test",
        utilization_percent=42.0,
        vram_used_mb=2048.0,
        vram_total_mb=16384.0,
        temperature_c=61.0,
        throttling_reason=None,
        fan_percent=38.0,
        power_draw_w=115.4,
        gpu_clock_mhz=1980.0,
        mem_clock_mhz=9501.0,
    )
    live = fake_gpu.to_live_dict()
    assert live["available"] is True
    assert live["fan_percent"] == 38.0
    assert live["power_draw_w"] == 115.4
    assert live["gpu_clock_mhz"] == 1980.0

    with patch.object(GpuTelemetryCollector, "collect", return_value=fake_gpu) as mock_collect:
        sensors = TelemetryCollector.collect_detailed_sensors()
        mock_collect.assert_called_once()
        assert sensors["gpu_live"]["name"] == "NVIDIA RTX Test"
        assert sensors["gpu_live"]["power_draw_w"] == 115.4


def test_extracted_ui_pages_and_app_delegation() -> None:
    from astracradle.ui import app as app_mod
    from astracradle.ui.pages import (
        autoruns_page,
        probalance_page,
        safeguards_page,
        scanner_page,
        wifi_page,
    )

    for mod, build_fn, render_fn in (
        (probalance_page, "build_probalance_page", "render_probalance_page"),
        (autoruns_page, "build_autoruns_page", "render_autoruns_page"),
        (safeguards_page, "build_safeguards_page", "render_safeguards_page"),
        (wifi_page, "build_wifi_page", "render_wifi_page"),
        (scanner_page, "build_scanner_page", "render_scanner_page"),
    ):
        assert callable(getattr(mod, build_fn))
        assert callable(getattr(mod, render_fn))

    src = inspect.getsource(app_mod.AstraCradleApp) + "\n" + inspect.getsource(app_mod.AstraCradleActionsMixin)
    assert "_sidebar_group_labels" in src
    assert "SafeFixPipeline" in src
    assert "build_probalance_page" in src
    assert "build_autoruns_page" in src
    assert "build_safeguards_page" in src
    assert "build_wifi_page" in src
    assert "build_scanner_page" in src
