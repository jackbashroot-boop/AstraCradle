"""Tests for v2.8 Sunshine & Moonlight Connection Optimizer (Direct + Astra-Assisted)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from astracradle.core.astrabeam import SunshineMoonlightStatus, TailscalePeer, TailscaleStatus
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.sunshine_moonlight_optimizer import SunshineMoonlightOptimizer


def _make_env(tmp_path: Path):
    cfg_mgr = ConfigManager(base_dir=tmp_path)
    cfg = AppConfig()
    cfg_mgr.save(cfg)
    journal = ForensicJournal(cfg_mgr)
    return cfg_mgr, cfg, journal


def test_audit_detects_derp_relay_port_47990_conflict_and_small_udp_buffers(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    cfg.astrabeam_port = 47990
    opt = SunshineMoonlightOptimizer(cfg_mgr, journal)

    ts = TailscaleStatus(
        installed=True,
        running=True,
        backend_state="Running",
        self_ip="100.88.12.5",
        self_hostname="cachy-pc",
        peers=[
            TailscalePeer("iphone-16", "iphone-16.ts.net", "100.88.12.9", "iOS", True, relay="nyc", direct_addr=""),
            TailscalePeer("steamdeck", "steamdeck.ts.net", "100.88.12.14", "linux", True, relay="", direct_addr="192.168.1.40:41641"),
        ],
    )
    sm = SunshineMoonlightStatus(
        sunshine_installed=True,
        sunshine_running=True,
        moonlight_installed=True,
        sunshine_path="/usr/bin/sunshine",
        moonlight_path="/usr/bin/moonlight-qt",
    )

    with (
        patch("astracradle.core.sunshine_moonlight_optimizer.SunshineMoonlightBridge.inspect", return_value=sm),
        patch("astracradle.core.sunshine_moonlight_optimizer.SunshineMoonlightBridge.detect_primary_display_output", return_value="DP-1"),
        patch.object(opt, "_detect_lan_ipv4s", return_value=[("enp5s0", "ethernet", "192.168.1.50")]),
        patch.object(opt, "_read_linux_sysctl_int", return_value=212992),
        patch.object(opt, "detect_best_encoder", return_value="vaapi"),
    ):
        audit = opt.audit_connections(cfg, ts_status=ts, probe_endpoints=False)

    assert audit.astrabeam_port_conflict is True
    assert any("iphone-16" in p for p in audit.derp_relayed_peers)
    assert any("steamdeck" in p for p in audit.direct_peers)
    assert any("DERP relay" in r for r in audit.recommendations)
    assert any("47990" in r for r in audit.recommendations)
    assert any(e.mode == "direct_lan" and not e.via_astra for e in audit.endpoints)
    assert any(e.mode == "direct_tailscale" and e.recommended_packet_size == 1024 for e in audit.endpoints)
    assert any(e.mode == "astra_beam" and e.via_astra and e.port == 47992 for e in audit.endpoints)


def test_apply_optimizations_writes_sunshine_and_moonlight_with_reversible_backup(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    cfg.astrabeam_port = 47990
    opt = SunshineMoonlightOptimizer(cfg_mgr, journal)

    s_conf = tmp_path / "sunshine.conf"
    m_conf = tmp_path / "Moonlight.conf"
    s_conf.write_text("upnp = enabled\nfec_percentage = 5\n", encoding="utf-8")
    m_conf.write_text("bitrate=20000\npacketsize=1392\n", encoding="utf-8")

    ts = TailscaleStatus(installed=True, running=True, backend_state="Running", self_ip="100.88.12.5")
    sm = SunshineMoonlightStatus(sunshine_installed=True, sunshine_running=True, moonlight_installed=True)

    with (
        patch("astracradle.core.sunshine_moonlight_optimizer.SunshineMoonlightBridge.inspect", return_value=sm),
        patch("astracradle.core.sunshine_moonlight_optimizer.SunshineMoonlightBridge.detect_primary_display_output", return_value="DP-2"),
        patch.object(opt, "detect_best_encoder", return_value="nvenc"),
        patch("astracradle.core.sunshine_moonlight_optimizer.TailscaleDiscovery.get_status", return_value=ts),
    ):
        ok, msg, _ = opt.apply_optimizations(
            cfg,
            profile="tailscale_direct",
            sunshine_conf_path=s_conf,
            moonlight_conf_path=m_conf,
            dry_run=False,
        )

    assert ok is True
    assert "47992" in msg
    assert cfg.astrabeam_port == 47992

    s_txt = s_conf.read_text(encoding="utf-8")
    m_txt = m_conf.read_text(encoding="utf-8")
    assert "upnp = disabled" in s_txt
    assert "encoder = nvenc" in s_txt
    assert "output_name = DP-2" in s_txt
    assert "fec_percentage = 20" in s_txt
    assert "packetsize=1024" in m_txt
    assert "bitrate=45000" in m_txt

    # Verify full reversible restore
    ok_r, _ = opt.restore_backup(sunshine_conf_path=s_conf, moonlight_conf_path=m_conf)
    assert ok_r is True
    assert s_conf.read_text(encoding="utf-8") == "upnp = enabled\nfec_percentage = 5\n"
    assert m_conf.read_text(encoding="utf-8") == "bitrate=20000\npacketsize=1392\n"


def test_hermes_stream_optimize_tool_and_cli_smoke(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    mgr = HermesAgentManager(cfg_mgr, journal)
    schemas = mgr._select_tool_schemas("Optimize my Sunshine and Moonlight connection over Tailscale", mgr._tool_schemas())
    names = {s["function"]["name"] for s in schemas}
    assert "astra_stream_optimize" in names

    out = mgr.execute_tool("astra_stream_optimize", {"action": "audit"}, cfg)
    assert out["ok"] is True
    assert "endpoints" in out

    proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--config-dir", str(tmp_path), "--stream-optimize"],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0
    assert "Stream Audit [" in proc.stdout


def test_adversarial_concurrency_and_injection_hardening(tmp_path: Path):
    import concurrent.futures
    from astracradle.core.dual_link_optimizer import DualLinkOptimizer

    cfg_mgr, cfg, journal = _make_env(tmp_path)

    # 1. Multi-threaded ForensicJournal must maintain an unbroken SHA-256 chain
    def _spam(tid: int) -> None:
        for i in range(20):
            journal.log_event(f"T{tid}", "fuzz", f"step {i}", "concurrent stress")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(_spam, range(8)))
    findings = journal.verify_and_audit()
    assert len(findings) == 1 and findings[0].severity == "ok"
    assert len(journal.read_entries(limit=500)) == 160

    # 2. Shell metacharacter interface names must never enter bond or tc commands
    dl = DualLinkOptimizer(cfg_mgr, journal)
    assert dl.build_shared_ip_bond_plan("eth0; rm -rf /", "wlan0") == ([], [], [])
    assert dl.build_shared_ip_bond_plan("eth0", "$(whoami)") == ([], [], [])

    opt = SunshineMoonlightOptimizer(cfg_mgr, journal)
    bash_k, fish_k, _ = opt.build_kernel_and_firewall_commands(primary_iface="enp5s0; id")
    assert all("; id" not in cmd for cmd in bash_k + fish_k)

    # 3. Corrupted astrabeam_port & empty --hermes-ask CLI must never crash
    cfg.astrabeam_port = "bad_port"  # type: ignore[assignment]
    audit = opt.audit_connections(cfg, probe_endpoints=False)
    assert audit.ok is True

    proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--config-dir", str(tmp_path), "--hermes-ask", ""],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
