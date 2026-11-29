"""Integration tests for Part 1 features, 3s idle tooltips, 4K art/GIF parity, repo crash service, and dynamic AI failover."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import urllib.request

from PIL import Image, ImageSequence

from astracradle.core.adblock_shield import AstraShieldManager
from astracradle.core.advanced_controls import GpuPowerAndFanController
from astracradle.core.astrabeam import AstraBeamServer
from astracradle.core.autoruns_audit import AutorunsAndGhostAuditor
from astracradle.core.config import ConfigManager
from astracradle.core.crash_analyzer import CrashAnalyzer
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import ProcessInfo
from astracradle.core.network_failover import NetworkFailoverEngine
from astracradle.core.peripheral_drivers import PeripheralDriverIntegrator
from astracradle.core.probalance import ProBalanceEngine
from astracradle.core.rollback import RollbackManager
from astracradle.core.storage_deep import BrowserAndMediaHygiene
from astracradle.ui.controllers import ClipboardHistoryTracker, eval_inline_math
from astracradle.ui.widgets import HoverTooltip, attach_tooltip


def test_4k_artwork_and_synced_gifs() -> None:
    repo = Path(__file__).resolve().parents[1]
    for d in (repo / "astracradle" / "assets", repo / "assets"):
        for bg_name in ("bg_command.png", "bg_vault.png"):
            with Image.open(d / bg_name) as im:
                assert im.size == (3840, 2160), f"{bg_name} should be 4K 3840x2160"
        with Image.open(d / "astracradle_emblem_256.png") as emb:
            assert emb.size == (256, 256) and emb.mode == "RGBA"
        assert (d / "astracradle.ico").exists() and (d / "astracradle.icns").exists()

    for gname in ("astracradle_hover.gif", "astracradle_animated.gif", "astracradle_badge_animated.gif"):
        p1 = repo / "astracradle" / "assets" / gname
        p2 = repo / "assets" / gname
        assert p1.read_bytes() == p2.read_bytes()
        with Image.open(p1) as im:
            frames = [fr.convert("RGBA") for fr in ImageSequence.Iterator(im)]
            durs = [int(fr.info.get("duration", im.info.get("duration", 0))) for fr in ImageSequence.Iterator(im)]
            assert len(frames) == 48
            assert set(durs) == {30}


def test_3sec_idle_tooltip_defaults() -> None:
    import inspect

    sig_cls = inspect.signature(HoverTooltip.__init__)
    sig_fn = inspect.signature(attach_tooltip)
    assert sig_cls.parameters["delay_ms"].default == 3000
    assert sig_fn.parameters["delay_ms"].default == 3000


def test_repo_crash_log_service_consent_and_redaction() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg_mgr = ConfigManager(base_dir=td)
        jn = ForensicJournal(cfg_mgr)
        ca = CrashAnalyzer(cfg_mgr, jn)
        inbox = Path(td) / "repo_crash_reports"

        # Declined consent must NEVER write to repo dropbox
        ok_no, p_no, _ = ca.submit_redacted_crash_report(
            raw_trace="Authorization: Bearer sk-supersecret1234567890",
            user_consented=False,
            target_dir=inbox,
        )
        assert ok_no is False and p_no is None

        # Approved consent writes redacted JSON and scan_repo_crash_reports indexes it
        ok_yes, p_yes, _ = ca.submit_redacted_crash_report(
            raw_trace="Authorization: Bearer sk-supersecret1234567890 MAC aa:bb:cc:dd:ee:ff user@example.com",
            user_consented=True,
            target_dir=inbox,
        )
        assert ok_yes is True and p_yes is not None and p_yes.exists()
        txt = p_yes.read_text(encoding="utf-8")
        assert "sk-supersecret" not in txt
        assert "aa:bb:cc:dd:ee:ff" not in txt
        assert "user@example.com" not in txt

        scanned = CrashAnalyzer.scan_repo_crash_reports(target_dir=inbox)
        assert len(scanned) == 1


def test_dynamic_failover_and_stephen_ai_routing() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg_mgr = ConfigManager(base_dir=td)
        cfg = cfg_mgr.load()
        rb = RollbackManager(cfg_mgr)
        jn = ForensicJournal(cfg_mgr)
        nfe = NetworkFailoverEngine(cfg_mgr, jn)

        snap, msg, ifaces = nfe.configure_dynamic_failover(cfg, primary="eth0", backup="wlan0")
        assert "Dynamic failover configured" in msg
        assert snap.primary_iface == "eth0" and snap.backup_iface == "wlan0"
        assert cfg.failover_enabled is True and cfg.failover_seamless_switch is True
        assert isinstance(ifaces, list)

        hm = HermesAgentManager(cfg_mgr, jn, rollback_mgr=rb)
        schemas = hm._select_tool_schemas("set up ethernet and backup wifi failover dynamically", hm._tool_schemas())
        names = {s["function"]["name"] for s in schemas}
        assert "astra_network_failover" in names

        res = hm.execute_tool("astra_network_failover", {"action": "setup_dynamic", "primary": "eth0", "backup": "wlan0"}, cfg)
        assert res["ok"] is True and res["primary"] == "eth0" and res["backup"] == "wlan0"


def test_part1_integrated_capabilities() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg_mgr = ConfigManager(base_dir=td)
        cfg_mgr.load()
        rb = RollbackManager(cfg_mgr)
        jn = ForensicJournal(cfg_mgr)

        # 1. ProBalance I/O nice, instance caps, watchdog restarts (dry-run)
        pb = ProBalanceEngine(cfg_mgr, jn)
        assert pb.set_io_priority(1234, "idle", dry_run=True)[0] is True
        p1 = ProcessInfo(101, "worker", "u", 5.0, 20.0, 0.5, "running", False)
        p2 = ProcessInfo(102, "worker", "u", 5.0, 20.0, 0.5, "running", False)
        cap_notes = pb.enforce_instance_caps([p1, p2], {"worker": 1}, dry_run=True)
        assert len(cap_notes) == 1 and "DRY RUN" in cap_notes[0]
        wd_notes = pb.check_watchdog_restarts([p1], {"critical_app": ["/bin/true"]}, dry_run=True)
        assert len(wd_notes) == 1 and "DRY RUN" in wd_notes[0]

        # 2. Browser SQLite VACUUM & dHash image similarity
        vac = BrowserAndMediaHygiene.vacuum_browser_databases([Path(td)], dry_run=True)
        assert vac["dry_run"] is True
        img_a = Path(td) / "a.png"
        img_b = Path(td) / "b.png"
        Image.new("RGB", (32, 32), (40, 120, 200)).save(img_a)
        Image.new("RGB", (32, 32), (42, 122, 198)).save(img_b)
        sim = BrowserAndMediaHygiene.find_similar_images([Path(td)], max_hamming_distance=6)
        assert len(sim) == 1

        # 3. CoolerControl / LACT / CoreCtrl GPU & fan policy + Stacer orphan scanner
        blend = GpuPowerAndFanController.evaluate_blended_fan_target(55.0, 75.0, [[30, 25], [60, 50], [85, 95]])
        assert 55.0 <= blend["target_fan_percent"] <= 85.0
        pol = GpuPowerAndFanController.build_gpu_tuning_policy(core_clock_offset_mhz=90, mem_clock_offset_mhz=250, undervolt_mv=-35)
        assert pol["core_clock_offset_mhz"] == 90 and pol["undervolt_mv"] == -35
        orph = AutorunsAndGhostAuditor.scan_orphan_packages()
        assert "orphan_count" in orph
        au = AutorunsAndGhostAuditor(cfg_mgr, rb, jn)
        assert au.toggle_systemd_service("systemd-journald.service", False, user_scope=False, dry_run=True)[0] is False

        # 4. Raycast inline math & secret-safe clipboard history
        assert eval_inline_math("= 1920 * 1080") == "2,073,600"
        assert eval_inline_math("__import__('os').system('id')") is None
        clip = ClipboardHistoryTracker()
        assert clip.record("Bearer sk-secret1234567890") is False
        assert clip.record("my password", source_app="KeePassXC") is False
        assert clip.record("sudo pacman -Syu", source_app="terminal") is True
        assert len(clip.search("pacman")) == 1

        # 5. AdGuard per-client service schedules & EasyEffects/OpenRGB probe
        sh = AstraShieldManager(cfg_mgr, rb, jn, hosts_path=Path(td) / "hosts")
        sh.set_client_service_schedule("192.168.1.50", ["tiktok"], schedule_hours="21:00-23:00")
        assert sh.is_client_service_blocked("192.168.1.50", "api.tiktok.com", hour_24=22)[0] is True
        assert sh.is_client_service_blocked("192.168.1.50", "api.tiktok.com", hour_24=14)[0] is False
        up = sh.configure_encrypted_dns_upstream("dot", "tls://1.1.1.1")
        assert up["mode"] == "dot"

        pdi = PeripheralDriverIntegrator(cfg_mgr, jn)
        fx_probe = pdi.probe_audio_fx_and_rgb()
        assert "easyeffects_installed" in fx_probe and "openrgb_installed" in fx_probe
        fx_apply = pdi.apply_audio_fx_or_rgb(openrgb_color_hex="#38E2F4", dry_run=True)
        assert fx_apply["dry_run"] is True and len(fx_apply["commands"]) == 1

        # 6. Cockpit-lite JSON telemetry endpoint on AstraBeamServer
        srv = AstraBeamServer(jn, host="127.0.0.1", port=0, pin="123456", tls_enabled=False, tailscale_only=False)
        ok_s, _ = srv.start()
        assert ok_s is True
        try:
            tok = srv.issue_token("127.0.0.1")
            with urllib.request.urlopen(f"http://127.0.0.1:{srv.port}/api/cockpit?token={tok}", timeout=3.0) as r:
                data = json.loads(r.read().decode("utf-8"))
                assert data["ok"] is True and "cpu_percent" in data and "ram_percent" in data
        finally:
            srv.stop()
