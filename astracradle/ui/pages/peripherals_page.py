"""Bluetooth & Peripherals Page — Unified Bluetooth Discovery, Best-Driver Matching, Native Audio/HID Integration & Battery Monitor."""

from __future__ import annotations

import shutil
import threading
import tkinter as tk
from pathlib import Path
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from ..widgets import attach_tooltip

if TYPE_CHECKING:
    from ..app import AstraCradleApp


def _collect_audio_and_display_summary() -> tuple[list[str], list[str], list[str]]:
    """Reads live audio sinks/sources, active displays, and USB autosuspend nodes safely."""
    from ...core.runtime_utils import run_command

    audio_lines: list[str] = []
    for cmd in (["wpctl", "status"], ["pactl", "list", "short", "sinks"]):
        if shutil.which(cmd[0]):
            pr = run_command(cmd, timeout=4.0, c_locale=True)
            for ln in (pr.stdout or "").splitlines():
                st = ln.strip()
                if st and len(audio_lines) < 10:
                    audio_lines.append(st)
            if audio_lines:
                break

    display_lines: list[str] = []
    for cmd in (["kscreen-doctor", "-o"], ["wlr-randr"], ["xrandr", "--query"]):
        if shutil.which(cmd[0]):
            pr = run_command(cmd, timeout=4.0, c_locale=True)
            for ln in (pr.stdout or "").splitlines():
                st = ln.strip()
                if st and ("connected" in st.lower() or "output" in st.lower() or "mode" in st.lower() or "current" in st.lower()):
                    display_lines.append(st)
                if len(display_lines) >= 10:
                    break
            if display_lines:
                break

    usb_auto: list[str] = []
    try:
        for ctl in sorted(Path("/sys/bus/usb/devices").glob("*/power/control"))[:20]:
            if ctl.read_text(encoding="utf-8", errors="ignore").strip() == "auto":
                usb_auto.append(ctl.parent.parent.name)
    except Exception:
        pass
    return audio_lines, display_lines, usb_auto


def render_peripherals_page(app: AstraCradleApp) -> None:
    parent = getattr(app, "peripherals_scroll", None)
    if parent is None:
        return
    try:
        if not parent.winfo_exists():
            return
    except Exception:
        return
    for child in list(parent.winfo_children()):
        try:
            child.destroy()
        except Exception:
            pass

    p = app.palette
    f = app.fonts
    cfg = app.config_obj
    wrap_w = app._content_wrap(120)

    # ── Top Header Card ───────────────────────────────────────────────────
    hdr_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    hdr_card.pack(fill="x", pady=(0, 8))
    hdr_row = ctk.CTkFrame(hdr_card, fg_color="transparent")
    hdr_row.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        hdr_row,
        text="Bluetooth & Peripherals — Native Drivers & Devices",
        font=f["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    def _run_refresh(scan_nearby: bool = False) -> None:
        app.show_toast(
            "Scanning nearby Bluetooth & matching best drivers..." if scan_nearby else "Refreshing Bluetooth devices, drivers & peripherals...",
            important=False,
        )

        def _worker() -> None:
            bt_list: list[Any] = []
            periph_list: list[Any] = []
            driver_report: dict[str, Any] = {}
            try:
                bt_list = (
                    app.lan_tv_shield.scan_nearby_bluetooth_devices(4)
                    if scan_nearby
                    else app.lan_tv_shield.scan_bluetooth_devices()
                )
            except Exception:
                bt_list = []
            try:
                periph_list = app.usb_guard.scan_all_peripherals()
            except Exception:
                periph_list = []
            try:
                if hasattr(app, "peripheral_drivers"):
                    driver_report = app.peripheral_drivers.discover_devices_and_drivers(
                        scan_nearby=False, bt_devices=bt_list, peripherals=periph_list
                    )
            except Exception:
                driver_report = {}

            def _apply() -> None:
                app._latest_bt_devices = bt_list
                app._latest_peripherals = periph_list
                app._latest_driver_report = driver_report
                render_peripherals_page(app)
                app.show_toast(
                    f"Found {len(bt_list)} Bluetooth device(s) & {len(periph_list)} hardware peripheral(s)."
                )

            app.after(0, _apply)

        if hasattr(app, "task_runner"):
            app.task_runner.submit_unique("peripherals_scan", _worker)
        else:
            threading.Thread(target=_worker, daemon=True).start()

    def _integrate_all_now() -> None:
        if not hasattr(app, "peripheral_drivers"):
            return
        app.show_toast("Integrating Bluetooth & peripheral drivers natively...", important=False)

        def _wk() -> None:
            res = app.peripheral_drivers.integrate_device_natively("all")
            rep = app.peripheral_drivers.discover_devices_and_drivers(scan_nearby=False)

            def _done() -> None:
                app._latest_driver_report = rep
                render_peripherals_page(app)
                n_act = len(res.get("actions") or [])
                miss = len(res.get("missing_packages") or [])
                msg = f"Integrated {res.get('integrated_count', 0)} device(s) ({n_act} native step(s))."
                if miss:
                    msg += f" {miss} optional driver package(s) ready to install below."
                if hasattr(app, "record_recent_change"):
                    app.record_recent_change(
                        "Integrate Peripherals",
                        msg,
                        undo_cb=lambda: app.peripheral_drivers.save_integrations({}),
                    )
                app.show_toast(msg)

            app.after(0, _done)

        if hasattr(app, "task_runner"):
            app.task_runner.submit_unique("peripherals_integrate_all", _wk)
        else:
            threading.Thread(target=_wk, daemon=True).start()

    ctk.CTkButton(
        hdr_row,
        text="Ask Stephen AI",
        width=120,
        height=30,
        fg_color=p.bg_elevated,
        hover_color=p.accent_cyan,
        text_color=p.text_primary,
        font=f["small_bold"],
        command=lambda: app.switch_nav("hermes"),
    ).pack(side="right", padx=(6, 0))

    ctk.CTkButton(
        hdr_row,
        text="Integrate All Natively",
        width=160,
        height=30,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=f["small_bold"],
        command=_integrate_all_now,
    ).pack(side="right", padx=(6, 0))

    ctk.CTkButton(
        hdr_row,
        text="Scan Nearby BT",
        width=125,
        height=30,
        fg_color=p.bg_elevated,
        hover_color=p.accent_cyan,
        text_color=p.text_primary,
        font=f["small_bold"],
        command=lambda: _run_refresh(scan_nearby=True),
    ).pack(side="right", padx=(6, 0))

    ctk.CTkButton(
        hdr_row,
        text="↻ Scan All",
        width=105,
        height=30,
        fg_color=p.accent_cyan,
        text_color="#071216",
        font=f["small_bold"],
        command=lambda: _run_refresh(scan_nearby=False),
    ).pack(side="right", padx=(6, 0))

    ctk.CTkLabel(
        hdr_card,
        text=(
            "Discovers your PC's Bluetooth adapters and peripherals, matches the best native OS drivers & audio codecs, "
            "controls Connect/Trust/Audio Profiles right inside AstraCradle, and alerts on <20% Bluetooth batteries."
        ),
        font=f["small"],
        text_color=p.text_secondary,
        wraplength=wrap_w,
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 10))

    # ── Pull Live Snapshot / Driver Report ────────────────────────────────
    bt_devs: list[Any] = list(getattr(app, "_latest_bt_devices", None) or [])
    if not bt_devs:
        try:
            bt_devs = app.lan_tv_shield.scan_bluetooth_devices()
            app._latest_bt_devices = bt_devs
        except Exception:
            bt_devs = []

    periphs = list(getattr(app, "_latest_peripherals", None) or [])
    if not periphs:
        try:
            periphs = app.usb_guard.scan_all_peripherals()
            app._latest_peripherals = periphs
        except Exception:
            periphs = []

    driver_report: dict[str, Any] = dict(getattr(app, "_latest_driver_report", None) or {})
    if not driver_report and hasattr(app, "peripheral_drivers"):
        try:
            driver_report = app.peripheral_drivers.discover_devices_and_drivers(
                scan_nearby=False, bt_devices=bt_devs, peripherals=periphs
            )
            app._latest_driver_report = driver_report
        except Exception:
            driver_report = {}

    adapters = list(driver_report.get("adapters") or [])
    audio_cards = dict(driver_report.get("audio_cards") or {})
    matches = list(driver_report.get("matches") or [])

    # ── 1. Bluetooth Adapter & Radio Health ───────────────────────────────
    adp_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    adp_card.pack(fill="x", pady=(0, 8))
    adp_hdr = ctk.CTkFrame(adp_card, fg_color="transparent")
    adp_hdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        adp_hdr,
        text=f"Bluetooth Adapter & Stack ({len(adapters)} controller(s) · {driver_report.get('os', 'os')}/{driver_report.get('package_manager', 'pkg')})",
        font=f["body_bold"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    def _power_on_bt() -> None:
        ok, msg = app.lan_tv_shield.set_bluetooth_adapter_power(True)
        app.show_toast(msg if ok else f"BT radio note: {msg}")
        _run_refresh(scan_nearby=False)

    ctk.CTkButton(
        adp_hdr,
        text="Power On & Unblock BT",
        width=170,
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=f["caption"],
        command=_power_on_bt,
    ).pack(side="right")

    if not adapters:
        ctk.CTkLabel(
            adp_card,
            text="No active Bluetooth host adapter found in sysfs/USB yet (or headless sandbox). Plug in a BT dongle or click 'Power On & Unblock BT'.",
            font=f["small"],
            text_color=p.text_secondary,
            wraplength=wrap_w,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(2, 10))
    else:
        for adp in adapters:
            st_lbl = "POWERED ON" if adp.get("powered") else ("SOFT-BLOCKED" if adp.get("soft_blocked") else "POWERED OFF")
            col = p.accent_jade if adp.get("powered") else p.accent_brass
            ctk.CTkLabel(
                adp_card,
                text=(
                    f"• {adp.get('name', 'Bluetooth Radio')} [{adp.get('hci', 'hci0')}]  "
                    f"MAC: {adp.get('mac') or 'N/A'}  ·  Driver: {adp.get('driver', 'btusb')}  ·  Status: {st_lbl}"
                ),
                font=f["mono_small"],
                text_color=col,
                wraplength=wrap_w,
                justify="left",
            ).pack(anchor="w", padx=14, pady=(0, 8))

    # ── 2. Bluetooth Devices, Audio Profiles & Battery Tracker (<20% Alert)
    bt_thresh = int(getattr(cfg, "bluetooth_low_battery_threshold", 20) or 20)
    low_devs = [d for d in bt_devs if getattr(d, "battery_pct", None) is not None and int(d.battery_pct) < bt_thresh]

    bt_card = ctk.CTkFrame(
        parent,
        fg_color=p.bg_card,
        border_width=1,
        border_color=(p.accent_coral if low_devs else p.border_subtle),
        corner_radius=12,
    )
    bt_card.pack(fill="x", pady=(0, 8))
    bt_hdr = ctk.CTkFrame(bt_card, fg_color="transparent")
    bt_hdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        bt_hdr,
        text=f"Bluetooth Devices, Native Controls & Battery Monitor ({len(bt_devs)} found · Alert < {bt_thresh}%)",
        font=f["body_bold"],
        text_color=(p.accent_coral if low_devs else p.accent_jade),
    ).pack(side="left")

    bt_mon_var = tk.BooleanVar(value=bool(getattr(cfg, "bluetooth_battery_monitor_enabled", True)))

    def _toggle_bt_alert() -> None:
        val = bool(bt_mon_var.get())
        cfg.bluetooth_battery_monitor_enabled = val
        if hasattr(app, "set_bt_battery_var"):
            try:
                app.set_bt_battery_var.set(val)
            except Exception:
                pass
        app.cfg_mgr.save(cfg)
        app.show_toast(f"Bluetooth <{bt_thresh}% battery alerts {'ENABLED' if val else 'PAUSED'}.")

    ctk.CTkSwitch(
        bt_hdr,
        text=f"<{bt_thresh}% Low-Battery Alerts",
        variable=bt_mon_var,
        font=f["caption"],
        progress_color=p.accent_jade,
        command=_toggle_bt_alert,
    ).pack(side="right")

    if not bt_devs:
        ctk.CTkLabel(
            bt_card,
            text="No paired or connected Bluetooth peripherals detected right now. Click 'Scan Nearby BT' or pair a headset, controller, mouse, or keyboard.",
            font=f["small"],
            text_color=p.text_secondary,
            wraplength=wrap_w,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(2, 10))
    else:
        for d in bt_devs:
            row = ctk.CTkFrame(bt_card, fg_color=p.bg_elevated, corner_radius=8)
            row.pack(fill="x", padx=14, pady=(0, 4))
            batt = getattr(d, "battery_pct", None)
            is_low = batt is not None and int(batt) < bt_thresh
            batt_txt = f"{batt}%{' LOW!' if is_low else ''}" if batt is not None else "Batt N/A"
            conn_now = bool(getattr(d, "connected", False))
            conn_txt = "Connected" if conn_now else ("Paired" if getattr(d, "paired", False) else "Nearby")
            kind_txt = str(getattr(d, "device_kind", "") or "bluetooth")
            trust_txt = " · Trusted" if getattr(d, "trusted", False) else ""
            codec_lbl = ""
            if hasattr(app, "peripheral_drivers"):
                card_key = d.mac.replace(":", "_")
                cinfo = audio_cards.get(card_key) or {}
                prof = str(cinfo.get("active_profile") or "")
                if prof:
                    codec_lbl = app.peripheral_drivers.detect_codec_label(prof)

            ctk.CTkLabel(
                row,
                text=f"[{conn_txt} · {kind_txt}{trust_txt}] {d.name} ({d.mac}){'  ·  🎧 ' + codec_lbl if codec_lbl else ''}",
                font=f["small_bold"],
                text_color=(p.accent_coral if is_low else p.text_primary),
            ).pack(side="left", padx=10, pady=6)

            def _toggle_conn(mac_s: str = d.mac, want_conn: bool = not conn_now) -> None:
                ok, msg = app.lan_tv_shield.connect_bluetooth_device(mac_s, connect=want_conn)
                app.show_toast(msg if ok else f"BT connect note: {msg}")
                _run_refresh(scan_nearby=False)

            def _integrate_one(mac_s: str = d.mac) -> None:
                if hasattr(app, "peripheral_drivers"):
                    res = app.peripheral_drivers.integrate_device_natively(mac_s)
                    app.show_toast("; ".join(res.get("actions") or ["Integrated natively."])[:160])
                    _run_refresh(scan_nearby=False)

            ctk.CTkButton(
                row,
                text=("Disconnect" if conn_now else "Connect"),
                width=84,
                height=24,
                fg_color=(p.bg_card if conn_now else p.accent_cyan),
                text_color=(p.text_primary if conn_now else "#071216"),
                font=f["caption"],
                command=_toggle_conn,
            ).pack(side="right", padx=(4, 8), pady=4)

            ctk.CTkButton(
                row,
                text="Integrate",
                width=74,
                height=24,
                fg_color=p.accent_jade,
                text_color="#071510",
                font=f["caption"],
                command=_integrate_one,
            ).pack(side="right", padx=3, pady=4)

            card_info = audio_cards.get(d.mac.upper())
            if card_info and card_info.get("available_profiles"):
                profs = list(card_info["available_profiles"])[:8]
                prof_var = tk.StringVar(value=str(card_info.get("active_profile") or profs[0]))

                def _on_prof(choice: str, mac_s: str = d.mac) -> None:
                    if hasattr(app, "peripheral_drivers"):
                        ok_a, msg_a = app.peripheral_drivers.set_bluetooth_audio_profile(mac_s, choice, set_default_sink=True)
                        app.show_toast(msg_a if ok_a else f"Profile note: {msg_a}")

                ctk.CTkOptionMenu(
                    row,
                    values=profs,
                    variable=prof_var,
                    width=165,
                    height=24,
                    font=f["caption"],
                    command=_on_prof,
                ).pack(side="right", padx=4, pady=4)

            ctk.CTkLabel(
                row,
                text=batt_txt,
                font=f["mono_small"],
                text_color=(p.accent_coral if is_low else (p.accent_jade if batt is not None else p.text_muted)),
            ).pack(side="right", padx=6, pady=6)
        ctk.CTkFrame(bt_card, height=4, fg_color="transparent").pack()

    # ── 3. Best Drivers & Native Integration Advisor ──────────────────────
    drv_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    drv_card.pack(fill="x", pady=(0, 8))
    dhdr = ctk.CTkFrame(drv_card, fg_color="transparent")
    dhdr.pack(fill="x", padx=14, pady=(10, 4))
    miss_pkgs = list(driver_report.get("missing_packages") or [])
    miss_mods = list(driver_report.get("missing_modules") or [])
    ctk.CTkLabel(
        dhdr,
        text=f"Best Peripheral Drivers & Native Integration ({len(matches)} matched)",
        font=f["body_bold"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    if miss_pkgs or miss_mods:
        def _install_all_missing() -> None:
            if not hasattr(app, "_install_peripheral_drivers_guarded"):
                return
            app.show_toast("Requesting confirmation to install recommended peripheral drivers...", important=False)

            def _iw() -> None:
                res = app._install_peripheral_drivers_guarded(miss_pkgs, miss_mods)
                app.after(
                    0,
                    lambda: (
                        app.show_toast("Peripheral drivers installed cleanly!" if res.get("ok") else f"Driver install note: {res.get('error') or res.get('output', '')[:120]}"),
                        _run_refresh(scan_nearby=False),
                    ),
                )

            threading.Thread(target=_iw, daemon=True).start()

        ctk.CTkButton(
            dhdr,
            text=f"Install Missing Drivers ({len(miss_pkgs) + len(miss_mods)})",
            width=210,
            height=26,
            fg_color=p.accent_brass,
            text_color="#0E1117",
            font=f["caption"],
            command=_install_all_missing,
        ).pack(side="right")

    if not matches:
        ctk.CTkLabel(
            drv_card,
            text="Connect or pair a Bluetooth/USB peripheral to match optimal kernel modules, codecs & control tools.",
            font=f["small"],
            text_color=p.text_secondary,
        ).pack(anchor="w", padx=14, pady=(2, 10))
    else:
        for m in matches[:20]:
            mrow = ctk.CTkFrame(drv_card, fg_color=p.bg_elevated, corner_radius=8)
            mrow.pack(fill="x", padx=14, pady=(0, 4))
            st_m = str(m.get("driver_status") or "optimal")
            st_col = p.accent_jade if st_m == "optimal" else (p.accent_coral if st_m == "driver_missing" else p.accent_brass)
            rec_str = ", ".join((m.get("recommended_modules") or []) + (m.get("recommended_packages") or [])) or "kernel built-in"
            miss_str = ", ".join((m.get("missing_packages") or []) + (m.get("missing_modules") or []))
            desc = (
                f"[{st_m.upper()}] {m.get('device_name')} ({m.get('bus')})\n"
                f"  Active: {m.get('current_driver')}  ·  Best Driver Stack: {rec_str}"
                + (f"\n  Missing: {miss_str}  (Cmd: {m.get('install_command')})" if miss_str else "")
                + f"\n  {m.get('reason')}"
            )
            ctk.CTkLabel(
                mrow,
                text=desc,
                font=f["mono_small"],
                text_color=st_col,
                wraplength=wrap_w - 130,
                justify="left",
            ).pack(side="left", padx=10, pady=6)

            def _int_match(did: str = str(m.get("device_id") or "")) -> None:
                if hasattr(app, "peripheral_drivers"):
                    r = app.peripheral_drivers.integrate_device_natively(did)
                    app.show_toast("; ".join(r.get("actions") or ["Integrated."])[:150])
                    _run_refresh(scan_nearby=False)

            ctk.CTkButton(
                mrow,
                text=("Re-Sync" if m.get("native_integrated") else "Integrate"),
                width=86,
                height=26,
                fg_color=p.accent_jade,
                text_color="#071510",
                font=f["caption"],
                command=_int_match,
            ).pack(side="right", padx=8, pady=6)
        ctk.CTkFrame(drv_card, height=4, fg_color="transparent").pack()

    # ── 4. All USB, HID, PCIe & Input Peripherals (BadUSB Guard) ──────────
    usb_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    usb_card.pack(fill="x", pady=(0, 8))
    uhdr = ctk.CTkFrame(usb_card, fg_color="transparent")
    uhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        uhdr,
        text=f"All Hardware, USB & Input Peripherals ({len(periphs)} detected)",
        font=f["body_bold"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    strict_var = tk.BooleanVar(value=bool(getattr(cfg, "usb_strict_kernel_gate", False)))
    ctk.CTkSwitch(
        uhdr,
        text="Strict USB Kernel Gate",
        variable=strict_var,
        font=f["caption"],
        progress_color=p.accent_jade,
        command=lambda: (app._on_toggle_usb_strict_gate(bool(strict_var.get())), render_peripherals_page(app)),
    ).pack(side="right")

    if not periphs:
        ctk.CTkLabel(
            usb_card,
            text="No USB/HID hardware peripherals reported in this environment.",
            font=f["small"],
            text_color=p.text_secondary,
        ).pack(anchor="w", padx=14, pady=(2, 10))
    else:
        for dev in periphs[:30]:
            drow = ctk.CTkFrame(usb_card, fg_color=p.bg_elevated, corner_radius=8)
            drow.pack(fill="x", padx=14, pady=(0, 4))
            ctk.CTkLabel(
                drow,
                text=f"[{dev.bus.upper()} · {dev.status.upper()}] {dev.vendor} {dev.name} — {dev.plain_description}",
                font=f["mono_small"],
                text_color=(p.accent_coral if dev.status == "blocked" else p.text_secondary),
                wraplength=wrap_w - 130,
                justify="left",
            ).pack(side="left", padx=10, pady=5)
            if dev.bus == "usb" and dev.status == "blocked":
                ctk.CTkButton(
                    drow,
                    text="Trust & Allow",
                    width=102,
                    height=24,
                    fg_color=p.accent_jade,
                    text_color="#071510",
                    font=f["caption"],
                    command=lambda d=dev: (app._on_trust_usb(d), render_peripherals_page(app)),
                ).pack(side="right", padx=8, pady=4)
        ctk.CTkFrame(usb_card, height=4, fg_color="transparent").pack()

    # ── 5. Audio Sinks, Connected Displays & USB Power Control ────────────
    audio_lines, display_lines, usb_auto = _collect_audio_and_display_summary()
    av_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    av_card.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        av_card,
        text="Audio Outputs / Microphones, Displays & USB Power",
        font=f["body_bold"],
        text_color=p.text_primary,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    av_text = (
        "Audio Devices:\n  " + ("\n  ".join(audio_lines[:6]) if audio_lines else "None detected / headless")
        + "\n\nConnected Displays:\n  " + ("\n  ".join(display_lines[:6]) if display_lines else "None detected / headless")
        + f"\n\nUSB Autosuspend Nodes ('auto'): {', '.join(usb_auto[:10]) if usb_auto else 'None'}"
    )
    ctk.CTkLabel(
        av_card,
        text=av_text,
        font=f["mono_small"],
        text_color=p.text_secondary,
        wraplength=wrap_w,
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 10))

    # ── 6. Firmware & Gamepad/HID Center ──────────────────────────────────
    fw_card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    fw_card.pack(fill="x", pady=(0, 8))
    fw_hdr = ctk.CTkFrame(fw_card, fg_color="transparent")
    fw_hdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        fw_hdr,
        text="Firmware Updates (fwupdmgr) & Gamepad / HID Input Center",
        font=f["body_bold"],
        text_color=p.accent_brass,
    ).pack(side="left")

    def _check_fw_async() -> None:
        if not hasattr(app, "peripheral_drivers"):
            return
        app.show_toast("Checking firmware updates (fwupdmgr) & HID inputs...", important=False)

        def _fw_w() -> None:
            ups = app.peripheral_drivers.check_firmware_updates()
            hids = app.peripheral_drivers.probe_hid_inputs()
            app._latest_fw_updates = ups
            app._latest_hid_inputs = hids
            app.after(
                0,
                lambda: (
                    render_peripherals_page(app),
                    app.show_toast(
                        f"Firmware check complete: {len(ups)} update(s) available · {len(hids)} HID/gamepad node(s)."
                    ),
                ),
            )

        threading.Thread(target=_fw_w, daemon=True).start()

    ctk.CTkButton(
        fw_hdr,
        text="Check Firmware & HID",
        width=165,
        height=26,
        fg_color=p.bg_elevated,
        hover_color=p.accent_cyan,
        text_color=p.text_primary,
        font=f["caption"],
        command=_check_fw_async,
    ).pack(side="right")

    hid_items = list(getattr(app, "_latest_hid_inputs", None) or (driver_report.get("hid_inputs") or []))
    fw_items = list(getattr(app, "_latest_fw_updates", None) or [])
    fw_lines = [f"• {u.get('device')}: {u.get('current_version')} -> {u.get('available_version')}" for u in fw_items]
    hid_lines = [f"• [{h.get('kind', 'hid').upper()}] {h.get('name')} ({h.get('node')})" for h in hid_items]
    ctk.CTkLabel(
        fw_card,
        text=(
            "Pending Firmware Updates:\n  " + ("\n  ".join(fw_lines[:5]) if fw_lines else "Click 'Check Firmware & HID' to query fwupdmgr (0 pending cached).")
            + "\n\nActive Gamepads & Gaming HID Nodes:\n  " + ("\n  ".join(hid_lines[:6]) if hid_lines else "No gamepads/HID gaming nodes active right now.")
        ),
        font=f["mono_small"],
        text_color=p.text_secondary,
        wraplength=wrap_w,
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 10))

    # ── 7. Smart Chassis Profile (Desktop vs Laptop) & Adaptive Mesh Storage ─
    try:
        from ...core.adaptive_storage import AdaptiveMeshStorageEngine
        from ...core.chassis_profiles import ChassisProfileEngine

        cpe = ChassisProfileEngine(app.cfg_mgr, app.journal)
        ctx = cpe.detect_context(cfg, bt_devices=bt_devs)
        mesh = AdaptiveMeshStorageEngine(app.cfg_mgr, app.journal, rollback_mgr=getattr(app, "rollback_mgr", None))
        drives = mesh.discover_drives()
        mesh_card = ctk.CTkFrame(
            parent, fg_color=p.bg_card, border_width=1, border_color=p.accent_jade, corner_radius=12
        )
        mesh_card.pack(fill="x", pady=(0, 8))
        mh = ctk.CTkFrame(mesh_card, fg_color="transparent")
        mh.pack(fill="x", padx=14, pady=(10, 4))
        ctk.CTkLabel(
            mh,
            text=f"Smart Chassis ({ctx.form_factor.upper()}) & Adaptive Mesh Storage ({len(drives)} drive(s))",
            font=f["body_bold"],
            text_color=p.accent_jade,
        ).pack(side="left")

        if hasattr(app, "on_sync_adaptive_mesh"):
            ctk.CTkButton(
                mh,
                text="Sync Mesh Pool",
                width=130,
                height=26,
                fg_color=p.accent_jade,
                text_color="#071510",
                font=f["caption"],
                command=lambda: (app.on_sync_adaptive_mesh(), render_peripherals_page(app)),
            ).pack(side="right", padx=(6, 0))
        if hasattr(app, "on_apply_smart_chassis_profile"):
            ctk.CTkButton(
                mh,
                text="Auto-Tune Chassis",
                width=140,
                height=26,
                fg_color=p.bg_elevated,
                hover_color=p.accent_cyan,
                text_color=p.text_primary,
                font=f["caption"],
                command=lambda: (app.on_apply_smart_chassis_profile(), render_peripherals_page(app)),
            ).pack(side="right")

        drv_lines = [
            f"• {d.mountpoint} [{d.tier.upper()} · {d.role}] — {d.free_bytes / (1024**3):.1f} GB free / {d.total_bytes / (1024**3):.1f} GB ({d.used_pct:.0f}% used)"
            for d in drives[:6]
        ]
        ctk.CTkLabel(
            mesh_card,
            text=(
                f"Chassis Context: {ctx.form_factor.title()} · Power: {ctx.power_source.upper()}"
                + (f" ({ctx.battery_pct:.0f}%)" if ctx.battery_pct is not None else "")
                + f" · Recommended Profile: {ctx.recommended_profile}\n"
                + f"Reason: {ctx.reason}\n\n"
                + f"Physical Drives (Safe Non-Destructive Mesh Pool — {mesh.mesh_root}):\n  "
                + ("\n  ".join(drv_lines) if drv_lines else "No eligible drives discovered.")
            ),
            font=f["mono_small"],
            text_color=p.text_secondary,
            wraplength=wrap_w,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 10))
    except Exception:
        pass

    # Audio FX (EasyEffects / RNNoise) & OpenRGB ARGB Profile Bridge
    try:
        pdi_mod = app.peripheral_drivers
        fx = pdi_mod.probe_audio_fx_and_rgb()
        fx_card = ctk.CTkFrame(
            parent, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
        )
        fx_card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            fx_card,
            text="PipeWire Audio FX (EasyEffects / RNNoise) & OpenRGB Lighting Bridge",
            font=f["body_bold"],
            text_color=p.accent_cyan,
        ).pack(anchor="w", padx=14, pady=(10, 4))
        fx_row = ctk.CTkFrame(fx_card, fg_color="transparent")
        fx_row.pack(fill="x", padx=14, pady=(0, 10))
        ee_presets = fx.get("easyeffects_presets") or ["(none found)"]
        orgb_profs = fx.get("openrgb_profiles") or ["(none found)"]
        ee_var = tk.StringVar(value=str(ee_presets[0]))
        orgb_var = tk.StringVar(value=str(orgb_profs[0]))
        rgb_hex_var = tk.StringVar(value="#38E2F4")

        ctk.CTkLabel(
            fx_row,
            text=f"EasyEffects: {'Ready' if fx['easyeffects_installed'] else 'Not installed'}",
            font=f["caption"],
            text_color=p.accent_jade if fx["easyeffects_installed"] else p.text_muted,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkOptionMenu(fx_row, values=[str(x) for x in ee_presets], variable=ee_var, width=140).pack(side="left", padx=4)
        ctk.CTkLabel(
            fx_row,
            text=f"OpenRGB: {'Ready' if fx['openrgb_installed'] else 'Not installed'}",
            font=f["caption"],
            text_color=p.accent_jade if fx["openrgb_installed"] else p.text_muted,
        ).pack(side="left", padx=(8, 4))
        ctk.CTkOptionMenu(fx_row, values=[str(x) for x in orgb_profs], variable=orgb_var, width=130).pack(side="left", padx=4)
        ctk.CTkEntry(fx_row, textvariable=rgb_hex_var, width=78).pack(side="left", padx=4)

        def _apply_fx_rgb() -> None:
            dry = bool(app.dry_run_var.get()) if hasattr(app, "dry_run_var") else True
            ee_p = "" if ee_var.get().startswith("(") else ee_var.get()
            or_p = "" if orgb_var.get().startswith("(") else orgb_var.get()
            res = pdi_mod.apply_audio_fx_or_rgb(
                easyeffects_preset=ee_p,
                openrgb_profile=or_p,
                openrgb_color_hex=rgb_hex_var.get(),
                dry_run=dry,
            )
            app.show_toast(
                f"Audio FX / OpenRGB ({'DRY RUN' if dry else 'APPLIED'}): "
                + ", ".join(res.get("commands") or res.get("executed") or ["No command selected"])
            )

        b_fx = ctk.CTkButton(fx_row, text="Apply FX / RGB", height=26, fg_color=p.bg_elevated, command=_apply_fx_rgb)
        b_fx.pack(side="right")
        attach_tooltip(b_fx, "Loads selected EasyEffects PipeWire preset or OpenRGB ARGB profile/color cleanly.", p)
    except Exception:
        pass
