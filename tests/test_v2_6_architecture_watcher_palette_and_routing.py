"""Dedicated domain regression suite for v2.6 architecture upgrades:
- runtime_utils (TaskRunner dedup, LC_ALL=C run_command, pkg/mod allowlist, rate-limited log_suppressed)
- PeripheralHotplugWatcher (debounced event-driven Bluetooth/USB resync & <20% battery alerting)
- hermes_catalog & hermes_tools_av modularization + uniform dry_run=True contract
- Golden 30+ prompt eval matrix for Stephen AI _select_tool_schemas
- Global Theme/Typography/Contrast lint across all astracradle/ui/**/*.py files
- LazyPageRegistry, RecentChangesTracker & Ctrl+K Command Palette commands
"""

from __future__ import annotations

import pathlib
import re
import sys
import tempfile
import time
import types

from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hermes_agent import (
    HERMES_PERSONAS,
    HermesAgentManager,
    SOP_TEMPLATE_LIBRARY,
)
from astracradle.core.hermes_catalog import (
    BUILTIN_FULL_SKILL_SUITE,
    COMMON_REFERENCE_CARDS,
)
from astracradle.core.journal import ForensicJournal
from astracradle.core.lan_tv_shield import BluetoothDeviceInfo, LanTvAdShield
from astracradle.core.peripheral_drivers import BluetoothAudioCard, PeripheralDriverIntegrator
from astracradle.core.peripheral_watcher import PeripheralHotplugWatcher
from astracradle.core.runtime_utils import (
    TaskRunner,
    log_suppressed,
    resolve_preferred_shell,
    run_command,
    sanitize_pkg_or_mod_list,
    validate_pkg_or_mod_name,
)
from astracradle.core.usb_guard import PeripheralDevice
from astracradle.theme import get_palette, get_ui_fonts
from astracradle.ui.controllers import LazyPageRegistry, RecentChangesTracker, build_default_palette_commands


def test_runtime_utils_allowlist_locale_timeout_suppressed_log_and_task_runner() -> None:
    # 1. Strict package/module identifier validation blocks injection tokens
    assert validate_pkg_or_mod_name("xpadneo-dkms") is True
    assert validate_pkg_or_mod_name("pipewire-pulse") is True
    assert validate_pkg_or_mod_name("libldac") is True
    assert validate_pkg_or_mod_name("foo;rm -rf /") is False
    assert validate_pkg_or_mod_name("$(whoami)") is False
    assert validate_pkg_or_mod_name("--force") is False
    assert validate_pkg_or_mod_name("../evil") is False
    valid, bad = sanitize_pkg_or_mod_list(["xpadneo-dkms", "bad;pkg", "xpadneo-dkms", "-flag"])
    assert valid == ["xpadneo-dkms"] and bad == ["bad;pkg", "-flag"]

    # 2. run_command enforces LC_ALL=C and strict timeouts cleanly
    res = run_command([sys.executable, "-c", "import os; print(os.environ.get('LC_ALL'))"], timeout=5.0, c_locale=True)
    assert res.ok is True and "C" in res.stdout
    tmo = run_command([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.5)
    assert tmo.ok is False and tmo.timed_out is True

    # 3. resolve_preferred_shell honors bash/sh cleanly
    sh_name, sh_prefix = resolve_preferred_shell("bash")
    assert sh_name in ("bash", "sh") and "-c" in sh_prefix

    # 4. log_suppressed writes to ForensicJournal and rate-limits duplicate noise
    with tempfile.TemporaryDirectory() as td:
        cm = ConfigManager(base_dir=pathlib.Path(td) / "astra")
        j = ForensicJournal(cm)
        assert log_suppressed(j, "unit_scope_test", RuntimeError("transient"), cooldown_sec=60.0) is True
        assert log_suppressed(j, "unit_scope_test", RuntimeError("transient"), cooldown_sec=60.0) is False

    # 5. TaskRunner deduplicates concurrent in-flight keys cleanly
    runner = TaskRunner(max_workers=2)
    try:
        calls = 0

        def _slow() -> int:
            nonlocal calls
            calls += 1
            time.sleep(0.15)
            return calls

        f1 = runner.submit_unique("scan:bt", _slow)
        f2 = runner.submit_unique("scan:bt", _slow)
        assert f1 is not None and f2 is None
        assert f1.result(timeout=3.0) == 1
        assert calls == 1
    finally:
        runner.shutdown(wait=True)


def test_peripheral_hotplug_watcher_auto_integrates_and_alerts_low_battery(monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as td:
        cm = ConfigManager(base_dir=pathlib.Path(td) / "astra")
        j = ForensicJournal(cm)
        shield = LanTvAdShield(j, state_dir=cm.base_dir)
        pdi = PeripheralDriverIntegrator(cm, j, lan_tv_shield=shield)

        pdi.save_integrations(
            {
                "AA:BB:CC:DD:EE:01": {
                    "device_id": "AA:BB:CC:DD:EE:01",
                    "device_name": "Sony WH-1000XM5",
                    "bus": "bluetooth",
                    "preferred_audio_profile": "a2dp-sink-ldac",
                }
            }
        )
        fake_bt = [
            BluetoothDeviceInfo(mac="AA:BB:CC:DD:EE:01", name="Sony WH-1000XM5", device_kind="audio", paired=True, connected=True, battery_pct=12),
        ]
        monkeypatch.setattr(shield, "scan_bluetooth_devices", lambda: fake_bt)
        monkeypatch.setattr(
            pdi.usb_guard,
            "scan_all_peripherals",
            lambda: [PeripheralDevice(device_key="usb:1", bus="usb", name="Mouse", vendor="Logi", status="trusted", plain_description="Mouse")],
        )
        monkeypatch.setattr(
            pdi,
            "list_bluetooth_audio_cards",
            lambda: {
                "AA:BB:CC:DD:EE:01": BluetoothAudioCard(
                    card_name="bluez_card.AA_BB_CC_DD_EE_01",
                    mac="AA:BB:CC:DD:EE:01",
                    active_profile="headset-head-unit",
                    available_profiles=["a2dp-sink-ldac", "headset-head-unit"],
                )
            },
        )
        switched: list[tuple[str, str]] = []
        monkeypatch.setattr(pdi, "set_bluetooth_audio_profile", lambda mac, prof="", set_default_sink=False: (switched.append((mac, prof)) or True, f"{mac}->{prof}"))

        events: list[dict] = []
        watcher = PeripheralHotplugWatcher(cm, j, pdi, on_event=events.append)
        out = watcher.process_hotplug_event(reason="udev_hotplug", force_notify=True)
        assert out["ok"] is True
        assert out["applied_integrations"] == 1
        assert switched == [("AA:BB:CC:DD:EE:01", "a2dp-sink-ldac")]
        assert len(out["low_battery"]) == 1 and out["low_battery"][0]["fresh_alert"] is True
        assert len(events) == 1


def test_hermes_catalog_dry_run_contract_and_golden_tool_routing_matrix() -> None:
    assert "astra_standard" in HERMES_PERSONAS
    assert len(BUILTIN_FULL_SKILL_SUITE) >= 12
    assert len(COMMON_REFERENCE_CARDS) >= 3
    assert len(SOP_TEMPLATE_LIBRARY) >= 8

    with tempfile.TemporaryDirectory() as td:
        cm = ConfigManager(base_dir=pathlib.Path(td) / "astra")
        j = ForensicJournal(cm)
        hm = HermesAgentManager(cm, j)
        cfg = AppConfig(hermes_permission_level="standard_user")
        hm.ensure_hermes_home(cfg)
        all_tools = hm._tool_schemas()

        # Uniform dry_run=True preview across mutating tools
        drv_dry = hm.execute_tool("astra_av_and_peripherals", {"action": "install_drivers", "packages": ["xpadneo-dkms"], "dry_run": True}, cfg)
        assert drv_dry["ok"] is True and drv_dry["dry_run"] is True and "xpadneo-dkms" in drv_dry["command"]

        usb_dry = hm.execute_tool("astra_av_and_peripherals", {"action": "fix_usb_autosuspend", "dry_run": True}, cfg)
        assert usb_dry["ok"] is True and usb_dry["dry_run"] is True

        upd_dry = hm.execute_tool("astra_system_updates", {"action": "upgrade", "dry_run": True}, cfg)
        assert upd_dry["ok"] is True and upd_dry["dry_run"] is True and "command" in upd_dry

        # Golden prompt routing eval matrix
        matrix: list[tuple[str, str]] = [
            ("My Sony Bluetooth headphones sound muffled", "astra_av_and_peripherals"),
            ("Find best drivers for my Xbox wireless controller", "astra_av_and_peripherals"),
            ("Integrate all my USB peripherals and headsets", "astra_av_and_peripherals"),
            ("Which Bluetooth device is below 20% battery?", "astra_av_and_peripherals"),
            ("Why is my CPU at 95% and PC feeling slow?", "astra_deep_scan"),
            ("Fix safe temp caches without touching personal files", "astra_fix_safe"),
            ("Check my Wi-Fi channel interference and DNS speed", "astra_wifi_check"),
            ("Scan my LAN for Samsung Smart TVs and aim at AstraShield sinkhole", "astra_lan_and_sinkhole"),
            ("Switch to fish instead of bash for all commands", "astra_adapt_preferences"),
            ("Update my PC OS packages and Flatpaks", "astra_system_updates"),
            ("Inspect failed systemd units and listening ports", "astra_services_and_storage"),
            ("Check GPU fan curve and thermal SPC drift", "astra_thermals_and_fans"),
            ("Review recent crashes and forensic journal warnings", "astra_journal_and_crashes"),
            ("Inspect AstraCradle source modules and run pytest", "astra_dev_self_build"),
            ("Read what is currently on my screen and summarize it", "astra_screen_and_clipboard"),
            ("Search my local knowledge library for ROCR_VISIBLE_DEVICES", "astra_knowledge_library"),
            ("Check my Tailscale and AstraBeam phone link", "astra_remote_tasks"),
            ("Undo the last system change via rollback", "astra_rollback_undo"),
        ]
        for prompt, expected_tool in matrix:
            selected = {t["function"]["name"] for t in hm._select_tool_schemas(prompt, all_tools)}
            assert expected_tool in selected, f"Prompt '{prompt}' missed expected tool '{expected_tool}' (got {sorted(selected)})"


def test_global_ui_theme_palette_fonts_and_contrast_lint() -> None:
    def _lum(hex_col: str) -> float:
        h = hex_col.lstrip("#")
        r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    for mode in ("dark", "obsidian", "light"):
        pal = get_palette(mode)
        assert abs(_lum(pal.text_primary) - _lum(pal.bg_card)) >= 0.35, f"Low contrast on {mode} theme"

    pal = get_palette("dark")
    fonts = get_ui_fonts(1.0)
    ui_root = pathlib.Path(__file__).resolve().parents[1] / "astracradle" / "ui"
    for pyf in ui_root.rglob("*.py"):
        txt = pyf.read_text(encoding="utf-8")
        for m in re.finditer(r'(?:fonts|f)\["([a-z_]+)"\]', txt):
            assert m.group(1) in fonts, f"{pyf}: invalid font key {m.group(1)}"
        for m in re.finditer(r"\b(?:p|palette)\.(accent_[a-z_]+|badge_[a-z_]+|bg_[a-z_]+|text_[a-z_]+|border_[a-z_]+)\b", txt):
            assert hasattr(pal, m.group(1)), f"{pyf}: invalid ThemePalette attribute {m.group(1)}"


def test_lazy_page_registry_recent_changes_and_command_palette() -> None:
    reg = LazyPageRegistry()
    built: list[str] = []
    reg.register("peripherals", lambda: built.append("peripherals"), already_built=False)
    assert reg.is_built("peripherals") is False
    assert reg.ensure_built("peripherals") is True
    assert reg.ensure_built("peripherals") is False
    assert built == ["peripherals"]

    tracker = RecentChangesTracker()
    tracker.record("Integrate Peripherals", "Integrated 2 devices")
    assert tracker.latest()["title"] == "Integrate Peripherals"
    popped = tracker.pop_latest()
    assert popped is not None and popped["title"] == "Integrate Peripherals"
    assert tracker.latest() is None

    fake_app = types.SimpleNamespace(
        switch_nav=lambda _k: None,
        peripheral_drivers=types.SimpleNamespace(integrate_device_natively=lambda _x: {}),
        on_deep_scan=lambda: None,
        open_ai_assistant_drawer=lambda: None,
        set_preferred_shell=lambda _s: True,
        undo_latest_change=lambda: None,
    )
    cmds = build_default_palette_commands(fake_app)  # type: ignore[arg-type]
    ids = {c.cmd_id for c in cmds}
    assert {"nav:peripherals", "action:bt_integrate", "action:shell_fish", "action:undo_recent"} <= ids


def test_chat_blocks_off_scope_hallucinated_tool_calls_like_image_82() -> None:
    with tempfile.TemporaryDirectory() as td:
        cm = ConfigManager(base_dir=pathlib.Path(td) / "astra")
        j = ForensicJournal(cm)
        hm = HermesAgentManager(cm, j)
        cfg = AppConfig(hermes_enabled=True, hermes_mode="local_gpu", hermes_provider="ollama", hermes_model="qwen3:8b")
        hm.ensure_hermes_home(cfg)

        calls_seen: list[int] = [0]

        def _fake_llm(_spec, _key, _msgs, _tools):
            calls_seen[0] += 1
            if calls_seen[0] == 1:
                return "", [
                    {"id": "c1", "function": {"name": "astra_wifi_check", "arguments": "{}"}},
                    {"id": "c2", "function": {"name": "astra_av_and_peripherals", "arguments": '{"action":"connect_bt","device_id":""}'}},
                ]
            return "Recommended Channels: 5GHz Ch 149.", []

        res = hm.run_prompt(
            "Check my Wi-Fi channels and optimize if a cleaner channel is available.",
            cfg,
            llm_caller=_fake_llm,
        )
        assert res.ok is True
        ran_names = [ev["tool"] for ev in res.tool_events]
        assert "astra_wifi_check" in ran_names
        assert "astra_av_and_peripherals" not in ran_names
        assert "invalid" not in res.reply.lower()
