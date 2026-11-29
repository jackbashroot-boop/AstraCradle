"""Tests for v2.7+ upgrades: ChassisProfileEngine, AdaptiveMeshStorageEngine, SupportBundleExporter, whole-word SOP/tool routing, codec/HID probes, and SessionTimeline."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from unittest.mock import patch

from astracradle.core.adaptive_storage import AdaptiveMeshStorageEngine, MeshDriveNode
from astracradle.core.chassis_profiles import ChassisProfileEngine
from astracradle.core.config import ConfigManager
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.peripheral_drivers import PeripheralDriverIntegrator
from astracradle.core.support_bundle import SupportBundleExporter, redact_sensitive_text
from astracradle.ui.controllers import SessionTimelineTracker


def _setup_env(tmp_path: Path) -> tuple[ConfigManager, ForensicJournal]:
    cfg_mgr = ConfigManager(base_dir=tmp_path / "cfg")
    cfg = cfg_mgr.load()
    cfg_mgr.save(cfg)
    journal = ForensicJournal(cfg_mgr)
    return cfg_mgr, journal


def test_chassis_desktop_never_throttled_and_laptop_battery_switches(tmp_path: Path) -> None:
    cfg_mgr, journal = _setup_env(tmp_path)
    cfg = cfg_mgr.load()
    cpe = ChassisProfileEngine(cfg_mgr, journal)

    # Desktop with AC should never get Battery Endurance
    ctx = cpe.detect_context(cfg, override_hw=("desktop", "ac", None, False))
    assert ctx.form_factor == "desktop"
    assert ctx.recommended_profile in ("Balanced Daily", "Gaming / Low-Latency")
    assert ctx.recommended_profile != "Battery Endurance"

    # Laptop on 24% battery switches cleanly to Battery Endurance
    res = cpe.apply_smart_profile(cfg, override_hw=("laptop", "battery", 24.0, True), save=False)
    assert res["ok"] is True
    assert res["active_profile"] == "Battery Endurance"


def test_adaptive_mesh_storage_safe_placement_verify_and_floor(tmp_path: Path) -> None:
    cfg_mgr, journal = _setup_env(tmp_path)
    mesh = AdaptiveMeshStorageEngine(cfg_mgr, journal)

    d1 = tmp_path / "drive_nvme"
    d2 = tmp_path / "drive_hdd"
    d1.mkdir()
    d2.mkdir()
    nodes = [
        MeshDriveNode(
            drive_id="nvme:0",
            device="/dev/nvme0n1p1",
            mountpoint=str(d1),
            fstype="ext4",
            tier="nvme",
            total_bytes=500 * 1024**3,
            used_bytes=250 * 1024**3,
            free_bytes=250 * 1024**3,
            used_pct=50.0,
            safety_floor_pct=15.0,
            allocatable_bytes=175 * 1024**3,
            healthy=True,
            role="warm_pool",
        ),
        MeshDriveNode(
            drive_id="hdd:1",
            device="/dev/sda1",
            mountpoint=str(d2),
            fstype="ext4",
            tier="hdd",
            total_bytes=2000 * 1024**3,
            used_bytes=800 * 1024**3,
            free_bytes=1200 * 1024**3,
            used_pct=40.0,
            safety_floor_pct=15.0,
            allocatable_bytes=900 * 1024**3,
            healthy=True,
            role="cold_archive",
        ),
    ]

    with patch.object(mesh, "discover_drives", return_value=nodes):
        layout = mesh.ensure_virtual_mesh_layout(nodes)
        assert layout["ok"] is True
        assert layout["drive_count"] == 2
        assert Path(layout["mesh_root"]).exists()

        src_file = tmp_path / "model_weights.bin"
        src_file.write_bytes(b"ASTRA_MESH_PAYLOAD_" * 100)

        # Dry run makes zero modifications
        dry = mesh.place_file_safely(str(src_file), category="Models_AI", mirror_copies=2, dry_run=True)
        assert dry["ok"] is True and dry["dry_run"] is True
        assert dry["target_drive"] == "nvme:0"

        # Real mirrored placement copies + SHA-256 verifies across both drives
        placed = mesh.place_file_safely(str(src_file), category="Models_AI", mirror_copies=2, dry_run=False)
        assert placed["ok"] is True
        assert len(placed["mirrored_paths"]) == 1
        assert Path(placed["virtual_path"]).is_symlink()

        ver = mesh.verify_mesh_integrity()
        assert ver["ok"] is True
        assert ver["verified_ok"] >= 1
        assert ver["missing_or_corrupt"] == []

    # Drive exceeding safety floor (healthy=False) is excluded
    full_node = MeshDriveNode(
        drive_id="ssd:full",
        device="/dev/sdb1",
        mountpoint=str(tmp_path / "full_drive"),
        fstype="ext4",
        tier="ssd",
        total_bytes=100 * 1024**3,
        used_bytes=97 * 1024**3,
        free_bytes=3 * 1024**3,
        used_pct=97.0,
        safety_floor_pct=15.0,
        allocatable_bytes=0,
        healthy=False,
        role="near_floor",
    )
    assert mesh.select_target_drive("Documents", 1024, drives=[full_node]) is None


def test_support_bundle_redacts_secrets_in_zip(tmp_path: Path) -> None:
    cfg_mgr, journal = _setup_env(tmp_path)
    journal.log_event(
        "test_secret",
        "system",
        "OPENAI_API_KEY=sk-supersecret1234567890abcdef and ghp_1234567890abcdef123456",
        "test redaction",
        "ok",
    )

    sample = "Authorization: Bearer my-secret-token-xyz\ngithub_pat_abcdef1234567890\n"
    red = redact_sensitive_text(sample)
    assert "my-secret-token-xyz" not in red
    assert "github_pat_abcdef" not in red
    assert "[REDACTED_SECRET]" in red

    exp = SupportBundleExporter(cfg_mgr, journal)
    out = exp.export_redacted_bundle(output_dir=tmp_path / "bundles")
    assert out["ok"] is True
    zpath = Path(out["bundle_path"])
    assert zpath.exists()
    with zipfile.ZipFile(zpath, "r") as zf:
        names = set(zf.namelist())
        assert "config_redacted.json" in names
        assert "forensic_journal_tail.json" in names
        assert "chassis_context.json" in names
        assert "adaptive_mesh_storage.json" in names
        jtxt = zf.read("forensic_journal_tail.json").decode("utf-8")
        assert "sk-supersecret1234567890abcdef" not in jtxt
        assert "ghp_1234567890abcdef123456" not in jtxt
        assert "[REDACTED_SECRET]" in jtxt


def test_whole_word_routing_and_sop_matching_prevents_substring_leaks(tmp_path: Path) -> None:
    cfg_mgr, journal = _setup_env(tmp_path)
    hm = HermesAgentManager(cfg_mgr, journal)

    # "report" must NOT match "port"; "fancy" must NOT match "fan"; "claim" must NOT match "aim"
    assert HermesAgentManager._has_keywords("write a quarterly report on fancy claims", "port", "fan", "aim") is False
    assert HermesAgentManager._has_keywords("check open port 8080 and fan speed", "port", "fan") is True

    all_tools = hm._tool_schemas()
    schemas = hm._select_tool_schemas("Please write a report about my clean desk plan and fancy microphone setup.", all_tools)
    names = {s["function"]["name"] for s in schemas}
    # "plan" must NOT trigger LAN/WiFi
    assert "astra_lan_and_sinkhole" not in names
    assert "astra_wifi_check" not in names

    # Adaptive storage prompt routes cleanly to astra_adaptive_storage
    mesh_schemas = hm._select_tool_schemas("Set up adaptive mesh storage across my drives", all_tools)
    mesh_names = {s["function"]["name"] for s in mesh_schemas}
    assert "astra_adaptive_storage" in mesh_names

    # Whole-word SOP matching should not trigger gaming/port SOP on "quarterly report"
    sops = hm.match_sop_templates("quarterly report summary")
    assert all("port" not in json.dumps(s).lower() or s.get("score", 0) == 0 for s in sops)


def test_peripheral_codec_labels_and_session_timeline() -> None:
    assert PeripheralDriverIntegrator.detect_codec_label("a2dp-sink-ldac") == "LDAC Hi-Res"
    assert PeripheralDriverIntegrator.detect_codec_label("a2dp-sink-aptx_hd") == "aptX HD"
    assert PeripheralDriverIntegrator.detect_codec_label("headset-head-unit-msbc") == "mSBC Headset"

    tl = SessionTimelineTracker()
    tl.record("chassis", "Auto-Profile", before="Balanced", after="Deep Focus", detail="Docked monitor")
    evs = tl.events()
    assert len(evs) == 1
    assert evs[0]["before"] == "Balanced"
    assert evs[0]["after"] == "Deep Focus"
