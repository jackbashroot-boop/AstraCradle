"""Tests for v2.8 Dual-Link Hold (Ethernet + Wi-Fi / Dual-Radio / Wi-Fi 7 MLO) & Gameplay-Safe Switching."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.dual_link_optimizer import DualLinkOptimizer
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.network_failover import NetworkFailoverEngine, NetworkInterfaceInfo, PingProbeResult
from astracradle.core.wifi_channel_optimizer import WifiApObservation


def _make_env(tmp_path: Path):
    cfg_mgr = ConfigManager(base_dir=tmp_path)
    cfg = AppConfig()
    cfg_mgr.save(cfg)
    journal = ForensicJournal(cfg_mgr)
    return cfg_mgr, cfg, journal


def test_ethernet_primary_plus_wifi_hot_standby(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    nfe = NetworkFailoverEngine(cfg_mgr, journal)
    dl = DualLinkOptimizer(cfg_mgr, journal, failover_engine=nfe)

    fake_ifaces = [
        NetworkInterfaceInfo(name="enp5s0", kind="ethernet", is_up=True, ipv4="192.168.1.50", speed_mbps=2500),
        NetworkInterfaceInfo(name="wlan0", kind="wifi", is_up=True, ipv4="192.168.1.51", speed_mbps=866),
    ]
    fake_aps = [
        WifiApObservation(ssid="HomeNet-5G", bssid="aa:bb:cc:dd:ee:01", channel=149, freq_mhz=5745, band="5GHz", signal_pct=88, in_use=True),
        WifiApObservation(ssid="Neighbor-5G", bssid="aa:bb:cc:dd:ee:02", channel=36, freq_mhz=5180, band="5GHz", signal_pct=70, in_use=False),
    ]

    def _probe(iface: str, *_a, **_kw) -> PingProbeResult:
        return PingProbeResult(interface=iface, target="1.1.1.1", ok=True, rtt_ms=(2.4 if iface == "enp5s0" else 11.8))

    with (
        patch.object(nfe, "discover_interfaces", return_value=fake_ifaces),
        patch.object(nfe, "probe_interface", side_effect=_probe),
        patch.object(dl.wifi_opt, "scan_wifi_environment", return_value=(fake_aps, {})),
        patch.object(dl, "detect_wifi7_mlo_links", return_value=[]),
        patch.object(dl, "detect_gameplay_or_stream", return_value=(False, "idle")),
    ):
        plan = dl.plan_dual_link(cfg, probe_latency=True)

    assert plan.ok is True
    assert plan.mode == "ethernet_plus_wifi"
    assert plan.can_hold_two_channels is True
    assert plan.primary is not None and plan.primary.iface == "enp5s0"
    assert plan.secondary is not None and plan.secondary.iface == "wlan0"
    assert plan.secondary.channel == 149
    assert any("astra-bond0" in c for c in plan.bond_commands_bash)
    assert any("astra-bond0" in c for c in plan.bond_commands_fish)


def test_dual_wifi_radios_pick_two_cleanest_non_overlapping_channels(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    nfe = NetworkFailoverEngine(cfg_mgr, journal)
    dl = DualLinkOptimizer(cfg_mgr, journal, failover_engine=nfe)

    fake_ifaces = [
        NetworkInterfaceInfo(name="wlan0", kind="wifi", is_up=True, ipv4="192.168.1.51", speed_mbps=866),
        NetworkInterfaceInfo(name="wlan1", kind="wifi", is_up=True, ipv4="192.168.1.52", speed_mbps=600),
    ]
    fake_aps = [
        WifiApObservation(ssid="Main-5G", bssid="aa:bb:cc:dd:ee:01", channel=149, freq_mhz=5745, band="5GHz", signal_pct=90, in_use=True),
        WifiApObservation(ssid="Backup-2G", bssid="aa:bb:cc:dd:ee:03", channel=6, freq_mhz=2437, band="2.4GHz", signal_pct=78, in_use=False),
        WifiApObservation(ssid="Crowded-2G", bssid="aa:bb:cc:dd:ee:04", channel=1, freq_mhz=2412, band="2.4GHz", signal_pct=72, in_use=False),
        WifiApObservation(ssid="Crowded-2G-b", bssid="aa:bb:cc:dd:ee:05", channel=1, freq_mhz=2412, band="2.4GHz", signal_pct=68, in_use=False),
    ]

    with (
        patch.object(nfe, "discover_interfaces", return_value=fake_ifaces),
        patch.object(nfe, "probe_interface", side_effect=lambda iface, *_a, **_kw: PingProbeResult(iface, "1.1.1.1", True, 9.2)),
        patch.object(dl.wifi_opt, "scan_wifi_environment", return_value=(fake_aps, {})),
        patch.object(dl, "detect_wifi7_mlo_links", return_value=[]),
        patch.object(dl, "detect_gameplay_or_stream", return_value=(False, "idle")),
    ):
        plan = dl.plan_dual_link(cfg, probe_latency=True)

    assert plan.mode == "dual_wifi_channels"
    assert plan.can_hold_two_channels is True
    assert plan.primary is not None and plan.secondary is not None
    assert (plan.primary.band, plan.primary.channel) != (plan.secondary.band, plan.secondary.channel)


def test_wifi7_mlo_detection_when_single_radio_has_mld_links(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    nfe = NetworkFailoverEngine(cfg_mgr, journal)
    dl = DualLinkOptimizer(cfg_mgr, journal, failover_engine=nfe)

    fake_ifaces = [
        NetworkInterfaceInfo(name="wlan0", kind="wifi", is_up=True, ipv4="192.168.1.51", speed_mbps=2400),
    ]
    iw_mlo_out = """
Connected to 11:22:33:44:55:66 (on wlan0)
\tSSID: WiFi7-MLO
\tMLD address: 11:22:33:44:55:66
\tlink 0: freq: 5745 MHz
\tlink 1: freq: 6255 MHz
"""

    with (
        patch.object(nfe, "discover_interfaces", return_value=fake_ifaces),
        patch.object(nfe, "probe_interface", side_effect=lambda iface, *_a, **_kw: PingProbeResult(iface, "1.1.1.1", True, 7.0)),
        patch.object(dl.wifi_opt, "scan_wifi_environment", return_value=([], {})),
        patch.object(dl, "detect_gameplay_or_stream", return_value=(False, "idle")),
        patch("platform.system", return_value="Linux"),
        patch("shutil.which", return_value="/usr/sbin/iw"),
        patch("subprocess.run", return_value=subprocess.CompletedProcess(["iw"], 0, stdout=iw_mlo_out, stderr="")),
    ):
        plan = dl.plan_dual_link(cfg, probe_latency=True)

    assert plan.mode == "wifi7_mlo"
    assert plan.can_hold_two_channels is True
    assert len(plan.mlo_links) == 2


def test_gameplay_guard_defers_switch_when_primary_healthy_and_switches_when_spiking(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    nfe = NetworkFailoverEngine(cfg_mgr, journal)
    dl = DualLinkOptimizer(cfg_mgr, journal, failover_engine=nfe)

    ifaces = [
        NetworkInterfaceInfo(name="enp5s0", kind="ethernet", is_up=True, ipv4="192.168.1.50", speed_mbps=2500),
        NetworkInterfaceInfo(name="wlan0", kind="wifi", is_up=True, ipv4="192.168.1.51", speed_mbps=866),
    ]

    # Case 1: Active game + primary healthy (3 ms < 120 ms) -> DO NOT INTERRUPT!
    with (
        patch.object(nfe, "discover_interfaces", return_value=ifaces),
        patch.object(nfe, "probe_interface", side_effect=lambda iface, *_a, **_kw: PingProbeResult(iface, "1.1.1.1", True, 3.0)),
        patch.object(dl.wifi_opt, "scan_wifi_environment", return_value=([], {})),
        patch.object(dl, "detect_wifi7_mlo_links", return_value=[]),
        patch.object(dl, "detect_gameplay_or_stream", return_value=(True, "Active game/stream (cs2)")),
        patch.object(nfe, "apply_seamless_route_order") as mock_swap,
    ):
        deferred = dl.switch_make_before_break(cfg, dry_run=False, force=False)

    assert deferred.deferred_until_idle is True
    assert deferred.switched is False
    mock_swap.assert_not_called()

    # Case 2: Active game + primary spiking (280 ms > 120 ms) + backup held ready -> MAKE-BEFORE-BREAK to wlan0!
    def _spiking_probe(iface: str, *_a, **_kw) -> PingProbeResult:
        return PingProbeResult(interface=iface, target="1.1.1.1", ok=(iface != "enp5s0"), rtt_ms=(280.0 if iface == "enp5s0" else 14.0))

    with (
        patch.object(nfe, "discover_interfaces", return_value=ifaces),
        patch.object(nfe, "probe_interface", side_effect=_spiking_probe),
        patch.object(dl.wifi_opt, "scan_wifi_environment", return_value=([], {})),
        patch.object(dl, "detect_wifi7_mlo_links", return_value=[]),
        patch.object(dl, "detect_gameplay_or_stream", return_value=(True, "Active game/stream (cs2)")),
        patch.object(nfe, "apply_seamless_route_order", return_value=(True, "Switched route cleanly")) as mock_swap2,
    ):
        swapped = dl.switch_make_before_break(cfg, dry_run=False, force=False)

    assert swapped.switched is True
    assert swapped.deferred_until_idle is False
    mock_swap2.assert_called_once_with("wlan0", "enp5s0")


def test_hermes_dual_link_tool_and_cli_smoke(tmp_path: Path):
    cfg_mgr, cfg, journal = _make_env(tmp_path)
    mgr = HermesAgentManager(cfg_mgr, journal)
    schemas = mgr._select_tool_schemas("Use ethernet primary and hold 2 wifi channels without interrupting gaming", mgr._tool_schemas())
    names = {s["function"]["name"] for s in schemas}
    assert "astra_dual_link" in names

    out = mgr.execute_tool("astra_dual_link", {"action": "plan", "prefer_ethernet": True}, cfg)
    assert "mode" in out
    assert "can_hold_two_channels" in out

    proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--config-dir", str(tmp_path), "--dual-link"],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0
    assert "Dual-Link [" in proc.stdout
