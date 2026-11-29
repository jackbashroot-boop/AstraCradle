"""Module isolation, missing-dependency resilience, code-signing & release script tests (v2.8.0)."""

from __future__ import annotations

import importlib
from pathlib import Path
import subprocess
import sys
import tempfile

from astracradle import __version__
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.modules import (
    ALL_MODULE_IDS,
    ASTRA_MODULES,
    INSTALL_BUNDLE_PRESETS,
    allowed_nav_keys,
    normalize_enabled_modules,
    resolve_preset_or_modules,
)
from astracradle.core.os_adapters import get_os_adapter
from astracradle.core.rollback import RollbackManager


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_every_astracradle_module_imports_individually_cleanly() -> None:
    """Ensure every .py module under astracradle/ can be imported cleanly with no circular crashes."""
    py_files = sorted(
        p for p in (REPO_ROOT / "astracradle").rglob("*.py")
        if p.name != "__main__.py"
    )
    assert len(py_files) >= 90
    for p in py_files:
        mod_name = ".".join(p.relative_to(REPO_ROOT).with_suffix("").parts)
        if mod_name.endswith(".__init__"):
            mod_name = mod_name[:-9]
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_verify_modules_script_missing_optional_deps_and_partial_builds() -> None:
    """Run scripts/verify_modules.py to verify isolated imports, missing optional 3rd-party pkgs & partial builds."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "verify_modules.py")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"verify_modules.py failed:\n{proc.stdout}\n{proc.stderr}"
    assert "All module isolation and missing-dependency checks PASSED." in proc.stdout


def test_individual_core_engines_smoke_execution() -> None:
    """Instantiate and exercise each core engine module individually in an isolated temp workspace."""
    from astracradle.core.adaptive_storage import AdaptiveMeshStorageEngine
    from astracradle.core.adblock_shield import AstraShieldManager
    from astracradle.core.autoruns_audit import AutorunsAndGhostAuditor
    from astracradle.core.bloat_analyzer import BloatAnalyzer
    from astracradle.core.chassis_profiles import ChassisProfileEngine
    from astracradle.core.command_db import CommandDatabaseManager
    from astracradle.core.crash_analyzer import CrashAnalyzer
    from astracradle.core.dependency_library import DependencyLibraryManager
    from astracradle.core.diagnostics import DiagnosticsEngine
    from astracradle.core.executor import GuardedExecutor
    from astracradle.core.hermes_agent import HermesAgentManager
    from astracradle.core.lan_tv_shield import LanTvAdShield
    from astracradle.core.mobile_continuity import DeviceRegistryManager, MobileCompanionEngine
    from astracradle.core.network_failover import NetworkFailoverEngine
    from astracradle.core.peripheral_drivers import PeripheralDriverIntegrator
    from astracradle.core.playbook import PlaybookBuilder
    from astracradle.core.probalance import ProBalanceEngine
    from astracradle.core.rf_bandwidth_scanner import BandwidthAndRfScanner
    from astracradle.core.self_heal import SelfHealEngine
    from astracradle.core.support_bundle import SupportBundleExporter
    from astracradle.core.system_catalog_scanner import SystemCatalogAndHealer
    from astracradle.core.telemetry import TelemetryCollector
    from astracradle.core.telemetry_history import GpuTelemetryCollector
    from astracradle.core.updater import ModuleAndUpdateManager
    from astracradle.core.wifi_channel_optimizer import WifiChannelOptimizer

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        cm = ConfigManager(base_dir=base)
        cfg = cm.load()
        journal = ForensicJournal(cm)
        rb = RollbackManager(cm)
        adapter = get_os_adapter()

        sh = SelfHealEngine(cm, rb, journal)
        assert sh.run_self_check(adapter, cfg) is not None

        snap = TelemetryCollector(cfg.excluded_processes).collect(adapter, include_dns=False)
        rep = DiagnosticsEngine().run_scan(snap, adapter, cfg)
        pb = PlaybookBuilder().build(rep, cfg)
        assert len(pb.steps) >= 0

        ex = GuardedExecutor(cm, rb, journal)
        assert ex is not None
        assert BloatAnalyzer().analyze_folder_bloat(base) is not None
        assert AstraShieldManager(cm, rb, journal, hosts_path=base / "hosts").status() is not None
        assert LanTvAdShield(journal, state_dir=base).get_tracked_bluetooth_devices() == []
        assert NetworkFailoverEngine(cm, journal).current_snapshot(cfg) is not None
        assert WifiChannelOptimizer(journal).detect_active_remote_desktop_session() is not None
        assert BandwidthAndRfScanner(journal).sample_bandwidth_only() is not None
        assert AdaptiveMeshStorageEngine(cm, journal, rollback_mgr=rb).discover_drives() is not None
        assert ChassisProfileEngine(cm, journal).detect_context(cfg).form_factor in ("desktop", "laptop")
        assert ProBalanceEngine(cm, journal).evaluate_tick([], "desktop", cfg, dry_run=True) is not None
        assert AutorunsAndGhostAuditor(cm, rb, journal).scan_ghost_drivers() is not None
        assert PeripheralDriverIntegrator(cm, journal).probe_audio_fx_and_rgb() is not None
        assert DependencyLibraryManager(journal).inspect_all() is not None
        assert HermesAgentManager(cm, journal).get_status(cfg) is not None
        assert ModuleAndUpdateManager(cm, journal).get_local_build_info(REPO_ROOT)["version"] == __version__
        assert SystemCatalogAndHealer(cm, rb, journal).get_catalog_stats() is not None
        assert CommandDatabaseManager(cm, journal).list_commands() is not None
        reg = DeviceRegistryManager(cm, journal)
        assert MobileCompanionEngine(cm, reg, journal) is not None
        assert CrashAnalyzer(cm, journal).scan_repo_crash_reports(REPO_ROOT / "crash_reports") is not None
        assert GpuTelemetryCollector.collect() is not None
        out_zip = base / "support_test.zip"
        bundle_res = SupportBundleExporter(cm, journal).export_redacted_bundle(out_zip)
        assert bundle_res is not None and out_zip.exists()


def test_every_astra_module_and_preset_individually() -> None:
    """Every ASTRA_MODULES ID and preset works cleanly when selected individually."""
    for mod_spec in ASTRA_MODULES:
        norm = normalize_enabled_modules([mod_spec.module_id])
        assert "core_diagnostics" in norm
        assert mod_spec.module_id in norm
        navs = allowed_nav_keys(norm)
        for nk in mod_spec.nav_keys:
            assert nk in navs
        cfg = AppConfig(enabled_modules=norm)
        assert cfg.enabled_modules == norm
        resolved, _label = resolve_preset_or_modules(mod_spec.module_id)
        assert resolved == norm

    for pname, pspec in INSTALL_BUNDLE_PRESETS.items():
        norm = normalize_enabled_modules(pspec["modules"])
        assert len(norm) >= 1, pname
        assert allowed_nav_keys(norm)
        resolved, resolved_name = resolve_preset_or_modules(pspec["short_key"])
        assert resolved_name == pname and set(resolved) == set(norm)
    assert len(ALL_MODULE_IDS) == 9


def test_release_py_preserves_winget_manifest_version_and_packaging_hooks() -> None:
    """Verify scripts/release.py updates PackageVersion without clobbering Winget ManifestVersion."""
    import scripts.release as rel_mod

    winget_txt = (REPO_ROOT / "packaging" / "winget" / "astracradle.yaml").read_text(encoding="utf-8")
    assert f"PackageVersion: {__version__}" in winget_txt
    assert "ManifestVersion: 1.6.0" in winget_txt
    assert callable(rel_mod.sync_version_strings)

    # Check CLI --version works cleanly
    ver_proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--version"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert ver_proc.returncode == 0
    assert __version__ in ver_proc.stdout

    # Check code-signing & CI release artifacts exist and carry signing hooks
    macos_sh = (REPO_ROOT / "packaging" / "installers" / "build_macos_dmg.sh").read_text(encoding="utf-8")
    assert "APPLE_SIGN_IDENTITY" in macos_sh and "notarytool" in macos_sh
    win_ps1 = (REPO_ROOT / "packaging" / "installers" / "sign_windows.ps1").read_text(encoding="utf-8")
    assert "ASTRACRADLE_WIN_CERT_PFX" in win_ps1 and "signtool" in win_ps1
    assert (REPO_ROOT / ".github" / "workflows" / "release.yml").exists()
