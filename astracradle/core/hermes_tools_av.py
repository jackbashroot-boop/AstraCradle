"""Extracted Stephen AI A/V, Bluetooth, Peripheral Driver & Dry-Run tool handlers."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any, Callable

from .config import AppConfig
from .peripheral_drivers import PeripheralDriverIntegrator
from .runtime_utils import run_command


def execute_av_and_peripherals_tool(
    mgr: Any,
    args: dict[str, Any],
    config: AppConfig,
    perm: str,
    sudo_runner: Callable[[str, str], dict[str, Any]],
) -> dict[str, Any]:
    """Handles `astra_av_and_peripherals` with uniform `dry_run=True` preview & Level-4 sudo guards."""
    act = str(args.get("action") or "inspect").strip().lower()
    dry_run = bool(args.get("dry_run", False))
    pdi = PeripheralDriverIntegrator(mgr.cfg_mgr, mgr.journal, lan_tv_shield=mgr.lan_tv_shield)

    if act == "discover_drivers":
        return pdi.discover_devices_and_drivers(scan_nearby=bool(args.get("scan_nearby", False)))

    if act == "integrate_device":
        did = str(args.get("device_id") or "all")
        prof = str(args.get("profile") or "")
        if dry_run:
            rep = pdi.discover_devices_and_drivers(scan_nearby=False)
            matches = [
                m for m in rep.get("matches", [])
                if did.lower() == "all" or m["device_id"].upper() == did.upper() or m["device_id"] == did
            ]
            return {
                "ok": True,
                "dry_run": True,
                "target": did,
                "would_integrate": [m["device_name"] for m in matches],
                "preferred_audio_profile": prof or "auto (best A2DP/HFP)",
                "missing_packages": rep.get("missing_packages", []),
            }
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Peripheral integration blocked in Read-Only mode."}
        return pdi.integrate_device_natively(did, preferred_audio_profile=prof)

    if act == "connect_bt":
        did = str(args.get("device_id") or "").strip()
        conn = bool(args.get("connect", True))
        if dry_run:
            return {"ok": True, "dry_run": True, "device_id": did, "action": "connect" if conn else "disconnect"}
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Bluetooth connect/disconnect blocked in Read-Only mode."}
        if not did:
            bt_devs = pdi.lan_tv_shield.scan_bluetooth_devices()
            return {
                "ok": False,
                "error": "No device_id (Bluetooth MAC) specified. Inspect bluetooth_devices below instead of guessing or asking for a MAC.",
                "bluetooth_devices": [{"name": d.name, "mac": d.mac, "connected": d.connected} for d in bt_devs],
            }
        ok_c, msg_c = pdi.lan_tv_shield.connect_bluetooth_device(did, connect=conn)
        return {"ok": ok_c, "device_id": did, "message": msg_c}

    if act == "set_bt_audio_profile":
        did = str(args.get("device_id") or "").strip()
        prof = str(args.get("profile") or "")
        if dry_run:
            return {"ok": True, "dry_run": True, "device_id": did, "target_profile": prof or "auto (best A2DP)"}
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Bluetooth audio profile switch blocked in Read-Only mode."}
        if not did:
            cards = pdi.list_bluetooth_audio_cards()
            return {
                "ok": False,
                "error": "No Bluetooth device_id specified for profile switch.",
                "available_audio_cards": [{"mac": m, "active_profile": c.active_profile, "profiles": c.available_profiles} for m, c in cards.items()],
            }
        ok_p, msg_p = pdi.set_bluetooth_audio_profile(did, prof, set_default_sink=True)
        return {"ok": ok_p, "device_id": did, "message": msg_p}

    if act == "install_drivers":
        rep = pdi.discover_devices_and_drivers(scan_nearby=False)
        pkgs = list(args.get("packages") or rep.get("missing_packages") or [])
        mods = list(args.get("modules") or rep.get("missing_modules") or [])
        if dry_run:
            return pdi.install_driver_packages(pkgs, mods, dry_run=True)
        if not pkgs and not mods:
            return {"ok": True, "already_satisfied": True, "message": "All recommended peripheral drivers & kernel modules are already installed."}
        if perm != "sudo_with_prompt":
            preview = pdi.install_driver_packages(pkgs, mods, dry_run=True)
            return {
                "ok": False,
                "blocked": True,
                "missing_packages": pkgs,
                "missing_modules": mods,
                "suggested_command": preview.get("command", ""),
                "error": "Installing OS driver packages/modules requires Level 4 ('User Control + Sudo Only When You Type Password').",
            }
        return pdi.install_driver_packages(pkgs, mods, sudo_runner=sudo_runner)

    if act == "fix_usb_autosuspend":
        cmd = 'for f in /sys/bus/usb/devices/*/power/control; do echo on > "$f" 2>/dev/null || true; done'
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "command": cmd,
                "summary": "Dry-run preview: would set /sys/bus/usb/devices/*/power/control to 'on' to eliminate USB/audio stutter.",
            }
        if perm != "sudo_with_prompt":
            return {"ok": False, "blocked": True, "error": "Changing kernel USB autosuspend requires Level 4 (Sudo When Password Typed)."}
        return sudo_runner(cmd, "Disable USB autosuspend to prevent mouse/audio headset stutter")

    # Default: inspect
    audio_txt = ""
    for cmd in (["wpctl", "status"], ["pactl", "info"]):
        if shutil.which(cmd[0]):
            res = run_command(cmd, timeout=5.0, c_locale=True)
            audio_txt = (res.stdout or "")[:1200]
            if audio_txt:
                break
    disp_txt = ""
    for cmd in (["kscreen-doctor", "-o"], ["wlr-randr"], ["xrandr", "--query"]):
        if shutil.which(cmd[0]):
            res = run_command(cmd, timeout=5.0, c_locale=True)
            disp_txt = (res.stdout or "")[:1200]
            if disp_txt:
                break
    usb_auto: list[str] = []
    try:
        for ctl in sorted(Path("/sys/bus/usb/devices").glob("*/power/control"))[:20]:
            val = ctl.read_text(encoding="utf-8", errors="ignore").strip()
            if val == "auto":
                usb_auto.append(ctl.parent.parent.name)
    except Exception:
        pass
    driver_summary = pdi.discover_devices_and_drivers(scan_nearby=False)
    bt_list: list[dict[str, Any]] = []
    thresh = int(getattr(config, "bluetooth_low_battery_threshold", 20) or 20)
    for d in driver_summary.get("bluetooth_devices", []):
        bp = d.get("battery_pct")
        bt_list.append(
            {
                "name": d.get("name"),
                "mac": d.get("mac"),
                "kind": d.get("device_kind", "device"),
                "connected": d.get("connected", False),
                "battery_pct": bp,
                "low_battery": bool(bp is not None and int(bp) < thresh),
            }
        )
    return {
        "ok": True,
        "audio": audio_txt,
        "display": disp_txt,
        "usb_autosuspend_devices": usb_auto,
        "bluetooth_adapters": driver_summary.get("adapters", []),
        "bluetooth_devices": bt_list,
        "driver_matches": driver_summary.get("matches", [])[:15],
        "missing_packages": driver_summary.get("missing_packages", []),
    }
