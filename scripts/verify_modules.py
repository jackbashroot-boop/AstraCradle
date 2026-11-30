#!/usr/bin/env python3
"""Verify every AstraCradle module individually, including partial-build & missing-dependency resilience."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

OPTIONAL_THIRD_PARTY_PKGS = (
    "pystray",
    "requests",
    "cryptography",
    "keyring",
    "zeroconf",
    "sounddevice",
    "numpy",
    "qrcode",
    "fastapi",
    "uvicorn",
)

OPTIONAL_FEATURE_MODULES = (
    "astracradle.core.astrabeam",
    "astracradle.core.active_defense",
    "astracradle.core.dual_link_optimizer",
    "astracradle.core.sunshine_moonlight_optimizer",
    "astracradle.core.hermes_agent",
    "astracradle.core.wifi_mesh",
    "astracradle.core.wifi_channel_optimizer",
    "astracradle.core.rf_bandwidth_scanner",
    "astracradle.core.mobile_continuity",
    "astracradle.ui.pages.remote_beam",
    "astracradle.ui.pages.rf_waves",
    "astracradle.ui.pages.hermes_page",
    "astracradle.ui.pages.wifi_mesh",
    "astracradle.ui.pages.wifi_page",
    "astracradle.ui.pages.bloat_page",
    "astracradle.ui.pages.hardware_tuning_page",
    "astracradle.ui.pages.privacy_shield_page",
    "astracradle.ui.pages.command_vault",
    "astracradle.ui.pages.scanner_page",
    "astracradle.ui.pages.peripherals_page",
    "astracradle.ui.pages.monitoring",
)


def discover_modules() -> list[str]:
    mods = sorted(
        ".".join(p.relative_to(ROOT).with_suffix("").parts)
        for p in (ROOT / "astracradle").rglob("*.py")
        if p.name != "__main__.py"
    )
    return [m[:-9] if m.endswith(".__init__") else m for m in mods]


def _run_py(code: str, timeout: int = 20) -> tuple[bool, str]:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode == 0:
        return True, ""
    err_lines = (proc.stderr or proc.stdout).strip().splitlines()
    return False, (err_lines[-1] if err_lines else f"exit={proc.returncode}")


def verify_all(include_missing_feature_matrix: bool = True) -> int:
    mods = discover_modules()
    failures: list[str] = []

    # 1. Every module imported individually in isolation
    for mod in mods:
        ok, err = _run_py(f"import {mod}")
        if not ok:
            failures.append(f"isolated import {mod}: {err}")
    print(f"[1/4] Isolated individual module imports: {len(mods) - len(failures)}/{len(mods)} OK")

    # 2. Every module imported without optional 3rd-party packages
    opt_fails: list[str] = []
    blocker_hdr = (
        "import sys, importlib.abc\n"
        f"BLOCK = set({list(OPTIONAL_THIRD_PARTY_PKGS)!r})\n"
        "class _Blocker(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname.split('.')[0] in BLOCK:\n"
        "            raise ImportError(f'Simulated missing optional package: {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Blocker())\n"
    )
    for mod in mods:
        ok, err = _run_py(blocker_hdr + f"import {mod}")
        if not ok:
            opt_fails.append(f"{mod}: {err}")
    print(f"[2/4] All modules without optional 3rd-party packages: {len(mods) - len(opt_fails)}/{len(mods)} OK")
    failures.extend(f"missing-optional-pkg {x}" for x in opt_fails)

    # 3. Partial-build resilience: __main__ and ui.app when individual optional feature modules are missing
    feat_fails: list[str] = []
    if include_missing_feature_matrix:
        for target in ("astracradle.__main__", "astracradle.ui.app"):
            for blocked in OPTIONAL_FEATURE_MODULES:
                code = (
                    "import sys, importlib.abc\n"
                    "class _ModBlocker(importlib.abc.MetaPathFinder):\n"
                    "    def find_spec(self, fullname, path, target=None):\n"
                    f"        if fullname == {blocked!r}:\n"
                    "            raise ImportError(f'Simulated missing feature module: {fullname}')\n"
                    "        return None\n"
                    "sys.meta_path.insert(0, _ModBlocker())\n"
                    f"import {target}\n"
                )
                ok, err = _run_py(code)
                if not ok:
                    feat_fails.append(f"{target} without {blocked}: {err}")
        total_feat = 2 * len(OPTIONAL_FEATURE_MODULES)
        print(f"[3/4] Partial-build resilience (missing feature modules): {total_feat - len(feat_fails)}/{total_feat} OK")
        failures.extend(f"partial-build {x}" for x in feat_fails)
    else:
        print("[3/4] Partial-build resilience check skipped (--fast)")

    # 4. Individual ASTRA_MODULES gating & preset checks
    sys.path.insert(0, str(ROOT))
    from astracradle.core.modules import (
        ALL_MODULE_IDS,
        ASTRA_MODULES,
        INSTALL_BUNDLE_PRESETS,
        allowed_nav_keys,
        normalize_enabled_modules,
    )

    mod_fails: list[str] = []
    for m in ASTRA_MODULES:
        norm = normalize_enabled_modules([m.module_id])
        navs = allowed_nav_keys(norm)
        if "core_diagnostics" not in norm:
            mod_fails.append(f"{m.module_id}: core_diagnostics missing from normalized list")
        if m.module_id not in norm:
            mod_fails.append(f"{m.module_id}: module_id missing from normalized list")
        for nk in m.nav_keys:
            if nk not in navs:
                mod_fails.append(f"{m.module_id}: nav_key {nk} missing from allowed_nav_keys")
    for pkey, pspec in INSTALL_BUNDLE_PRESETS.items():
        norm = normalize_enabled_modules(pspec["modules"])
        navs = allowed_nav_keys(norm)
        if not navs:
            mod_fails.append(f"preset {pkey}: empty nav keys")
    print(f"[4/4] Modular feature specs ({len(ALL_MODULE_IDS)} modules, {len(INSTALL_BUNDLE_PRESETS)} presets): {len(ALL_MODULE_IDS) - len(mod_fails)}/{len(ALL_MODULE_IDS)} OK")
    failures.extend(mod_fails)

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print("  -", f)
        return 1
    print("\nAll module isolation and missing-dependency checks PASSED.")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Verify AstraCradle modules individually and under missing dependencies")
    p.add_argument("--fast", action="store_true", help="Skip the 36-subprocess partial-build feature matrix")
    args = p.parse_args()
    raise SystemExit(verify_all(include_missing_feature_matrix=not args.fast))
