"""Standard Red-Team Adversarial Attack Suite for AstraCradle.

Runs on every pytest / CI pass to continuously attack config parsing, journal concurrency,
shell command builders, shield domain validation, updater archive extraction,
Stephen AI permission gates, and CLI entrypoints.
"""

from __future__ import annotations

import concurrent.futures
import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from astracradle.core.adblock_shield import AstraShieldManager
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.dual_link_optimizer import DualLinkOptimizer
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.network_failover import NetworkFailoverEngine, NetworkInterfaceInfo
from astracradle.core.rollback import RollbackManager
from astracradle.core.sunshine_moonlight_optimizer import SunshineMoonlightOptimizer
from astracradle.core.updater import ModuleAndUpdateManager


def test_red_team_config_and_memory_corruption(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text(
        '{"astrabeam_port": "not_an_int", "failover_ping_targets": "1.1.1.1", '
        '"enabled_modules": 999, "dual_link_max_latency_spike_ms": "oops"}',
        encoding="utf-8",
    )
    cm = ConfigManager(base_dir=tmp_path)
    cfg = cm.load()
    j = ForensicJournal(cm)

    dl = DualLinkOptimizer(cm, j)
    plan = dl.plan_dual_link(cfg, probe_latency=False)
    assert isinstance(plan.mode, str)

    sm = SunshineMoonlightOptimizer(cm, j)
    audit = sm.audit_connections(cfg, probe_endpoints=False)
    ok, _msg, _ = sm.apply_optimizations(cfg, dry_run=True, audit_override=audit)
    assert ok is True

    (tmp_path / "config.json").write_bytes(b"\xff\xfe\x00\x01NOTJSON")
    (tmp_path / "machine_install_memory.json").write_text('["not", "a", "dict"]', encoding="utf-8")
    cm2 = ConfigManager(base_dir=tmp_path)
    _ = cm2.load()
    up = ModuleAndUpdateManager(cm2, ForensicJournal(cm2))
    mem = up.load_install_memory()
    assert isinstance(mem, dict)


def test_red_team_journal_concurrent_hash_chain_integrity(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)

    def _spam(tid: int) -> None:
        for i in range(25):
            j.log_event(f"RedTeam{tid}", "fuzz", f"step {i}", "concurrency attack")

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        list(ex.map(_spam, range(12)))

    findings = j.verify_and_audit()
    entries = j.read_entries(limit=1000)
    assert len(entries) == 300
    assert len(findings) == 1 and findings[0].severity == "ok"


def test_red_team_shell_injection_and_hostile_configs(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    cfg = AppConfig()
    j = ForensicJournal(cm)
    dl = DualLinkOptimizer(cm, j)
    sm = SunshineMoonlightOptimizer(cm, j)

    hostile_ifaces = [
        NetworkInterfaceInfo(name="eth0; rm -rf /", kind="ethernet", is_up=True, ipv4="192.168.1.2", speed_mbps=-1),
        NetworkInterfaceInfo(name="$(whoami)", kind="wifi", is_up=True, ipv4="bad_ip", speed_mbps=0),
    ]
    plan = dl.plan_dual_link(cfg, interfaces_override=hostile_ifaces, probe_latency=False)
    for cmd in plan.bond_commands_bash + plan.bond_commands_fish:
        assert "; rm -rf /" not in cmd
        assert "$(whoami)" not in cmd

    for bad_iw in ["", "\x00\x01\x02", "link x: freq: abc", "link 0: freq: 0\nlink 1: freq: -500"]:
        mlo = dl.detect_wifi7_mlo_links("wlan0", iw_link_out=bad_iw)
        assert all(item.get("freq_mhz", 0) > 0 for item in mlo)

    bash_k, fish_k, fw_k = sm.build_kernel_and_firewall_commands(
        primary_iface="enp5s0; rm -rf /",
        tailscale_iface="ts0`id`",
    )
    for cmd in bash_k + fish_k + fw_k:
        assert "; rm -rf /" not in cmd
        assert "`id`" not in cmd

    s_conf = tmp_path / "nested" / "sunshine.conf"
    s_conf.parent.mkdir(parents=True, exist_ok=True)
    s_conf.write_bytes(b"\xef\xbb\xbfupnp = enabled\n# comment\nbinary=\xff\xfe\nweird = a=b=c\n")
    ok, _msg, _ = sm.apply_optimizations(
        cfg,
        profile="'; DROP TABLE--",
        sunshine_conf_path=s_conf,
        moonlight_conf_path=tmp_path / "Moonlight.conf",
        dry_run=False,
    )
    assert ok is True


def test_red_team_failover_corrupt_state_and_shield_domain_injection(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    (cm.state_dir / "failover_state.json").write_text('{"state": 123, "history": "bad"}', encoding="utf-8")
    nfe = NetworkFailoverEngine(cm, j)
    snap = nfe.current_snapshot(AppConfig())
    assert isinstance(snap.state, str)

    rb = RollbackManager(cm)
    sh = AstraShieldManager(cm, rb, j)
    for bad_dom in ["", "   ", "evil.com\n0.0.0.0 good.com", "http://bad.example/foo?a=1", "not a domain!!", "a" * 400]:
        ok, _msg = sh.add_custom_domain(bad_dom)
        if ok:
            assert "\n" not in bad_dom
            assert " " not in bad_dom.strip()


def test_red_team_updater_zip_and_tar_traversal_blocked(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    up = ModuleAndUpdateManager(cm, j)

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside_zip.txt", "pwned")
    ok_z, _ = up.install_update_bundle(evil_zip, AppConfig(), run_pip=False)
    assert ok_z is False
    assert not (tmp_path.parent / "outside_zip.txt").exists()

    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        info = tarfile.TarInfo("../../outside_tar.txt")
        payload = b"pwned"
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    ok_t, _ = up.install_update_bundle(evil_tar, AppConfig(), run_pip=False)
    assert ok_t is False
    assert not (tmp_path.parent / "outside_tar.txt").exists()


def test_red_team_hermes_readonly_gates_and_cli_fuzzing(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    cfg = AppConfig()
    cfg.hermes_permission_level = "read_only"
    j = ForensicJournal(cm)
    mgr = HermesAgentManager(cm, j)

    # Read-only permission gates must hold across all mutating actions and weird args
    for tname, targs in [
        ("astra_dual_link", {}),
        ("astra_dual_link", {"action": "INVALID_ACTION", "prefer_ethernet": "yes_string"}),
        ("astra_dual_link", {"action": "switch", "dry_run": False}),
        ("astra_stream_optimize", {"action": "apply", "profile": "bad_prof", "dry_run": False}),
        ("astra_stream_optimize", {"action": "restore"}),
        ("astra_network_failover", {"action": "test_failover"}),
        ("file_write", {"path": str(tmp_path / "blocked.txt"), "content": "x"}),
        ("shell_exec", {"command": "id"}),
        ("astra_system_status", None),
    ]:
        res = mgr.execute_tool(tname, targs, cfg)  # type: ignore[arg-type]
        assert isinstance(res, dict)
        if tname in ("astra_dual_link", "astra_stream_optimize", "astra_network_failover", "file_write", "shell_exec") and (
            not targs or targs.get("action") in ("switch", "apply", "restore", "test_failover", None)
        ):
            if tname == "astra_dual_link" and targs == {}:
                continue
            assert res.get("ok") is False

    assert not (tmp_path / "blocked.txt").exists()
    schemas = mgr._select_tool_schemas("wifi " * 5000, mgr._tool_schemas())
    assert len(schemas) >= 4

    root_dir = Path(__file__).resolve().parents[1]
    for cli_args in [
        ["--version"],
        ["--dual-link"],
        ["--stream-optimize"],
        ["--modules", "nonexistent_preset_xyz"],
        ["--hermes-ask", ""],
    ]:
        sub_dir = tmp_path / ("cli_" + "_".join(a.strip("-") for a in cli_args if a))
        sub_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [sys.executable, "-m", "astracradle", "--config-dir", str(sub_dir), *cli_args],
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert "Traceback (most recent call last)" not in proc.stderr
        assert "Traceback (most recent call last)" not in proc.stdout
