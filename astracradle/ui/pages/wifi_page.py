"""Wi-Fi Channel Optimizer UI page extracted from ui/app.py."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from .dual_link_section import render_dual_link_section
from .network_failover import render_failover_section
from .wifi_mesh import render_wifi_mesh_section


def build_wifi_page(app: Any) -> None:
    app.wifi_scroll = ctk.CTkScrollableFrame(app.pages["wifi"], fg_color="transparent")
    app.wifi_scroll.pack(fill="both", expand=True)


def render_wifi_page(app: Any) -> None:
    p = app.palette
    for c in app.wifi_scroll.winfo_children():
        c.destroy()

    res = app._latest_wifi_res
    ist = app.wifi_optimizer.integration_status()

    # Header & 1-Click Actions
    hdr = ctk.CTkFrame(
        app.wifi_scroll, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    hdr.pack(fill="x", pady=(0, 8))
    top_r = ctk.CTkFrame(hdr, fg_color="transparent")
    top_r.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        top_r,
        text="Wi-Fi Channel Optimizer — Best Channel Auto-Selector (CachyOS + Fish)",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    ctk.CTkButton(
        top_r,
        text="Restore Defaults",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_restore_wifi,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        top_r,
        text="Install CachyOS + Fish Auto-Hooks",
        height=28,
        corner_radius=7,
        fg_color=p.accent_brass,
        hover_color="#B8934F",
        text_color="#120E06",
        font=app.fonts["caption"],
        command=app._on_install_cachyos_fish_wifi,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        top_r,
        text="Optimize Now",
        height=28,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=app._on_optimize_wifi_now,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        top_r,
        text="Scan Spectrum",
        height=28,
        corner_radius=7,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=app._on_scan_wifi_channels,
    ).pack(side="right", padx=4)

    sw_r = ctk.CTkFrame(hdr, fg_color="transparent")
    sw_r.pack(fill="x", padx=14, pady=(2, 8))
    w_auto_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "wifi_auto_optimize", True)))
    ctk.CTkSwitch(
        sw_r,
        text="Auto-Optimize on Connect & Periodic Traffic Checks",
        variable=w_auto_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_wifi_auto(bool(w_auto_var.get())),
    ).pack(side="left", padx=(0, 12))
    w_5g_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "wifi_prefer_5ghz", True)))
    ctk.CTkSwitch(
        sw_r,
        text="Prefer 5 GHz / 6 GHz",
        variable=w_5g_var,
        font=app.fonts["caption"],
        progress_color=p.accent_cyan,
        command=lambda: app._on_toggle_wifi_5ghz(bool(w_5g_var.get())),
    ).pack(side="left", padx=(0, 12))
    w_ps_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "wifi_disable_powersave", True)))
    ctk.CTkSwitch(
        sw_r,
        text="Disable Wi-Fi Power-Save (Low Jitter)",
        variable=w_ps_var,
        font=app.fonts["caption"],
        progress_color=p.accent_brass,
        command=lambda: app._on_toggle_wifi_ps(bool(w_ps_var.get())),
    ).pack(side="left", padx=(0, 12))
    w_ask_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "wifi_prompt_before_apply", True)))
    ctk.CTkSwitch(
        sw_r,
        text="Yes/No Prompt Before Switching",
        variable=w_ask_var,
        font=app.fonts["caption"],
        progress_color=p.accent_cyan,
        command=lambda: app._on_toggle_wifi_prompt(bool(w_ask_var.get())),
    ).pack(side="left")

    rec = app._latest_wifi_rec
    if rec and rec.get("has_recommendation"):
        rec_card = ctk.CTkFrame(
            app.wifi_scroll, fg_color=p.bg_elevated, border_width=1, border_color=p.accent_jade, corner_radius=10
        )
        rec_card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            rec_card,
            text=f"Recommended Low-Traffic Wi-Fi Channel: {rec['summary']}",
            font=app.fonts["body_bold"],
            text_color=p.accent_jade,
            wraplength=app._content_wrap(260),
            justify="left",
        ).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(
            rec_card,
            text="No",
            width=60,
            height=28,
            fg_color=p.bg_card,
            font=app.fonts["caption"],
            command=app._on_dismiss_wifi_rec,
        ).pack(side="right", padx=(4, 12), pady=8)
        ctk.CTkButton(
            rec_card,
            text="Yes — Apply Channel",
            height=28,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["body_bold"],
            command=app._on_apply_wifi_rec_now,
        ).pack(side="right", padx=4, pady=8)

    if res is None:
        ctk.CTkLabel(
            hdr,
            text=(
                f"CachyOS / Fish Integration: Fish={'YES' if ist['fish_installed'] else 'Not yet'} · "
                f"Systemd Timer={'YES' if ist['systemd_timer_installed'] else 'Not yet'} · "
                f"NM On-Connect Hook={'YES' if ist['nm_dispatcher_installed'] else 'Not yet'}\n"
                "Click 'Scan Spectrum' or 'Optimize Now' to evaluate 2.4 GHz / 5 GHz / 6 GHz channel congestion."
            ),
            font=app.fonts["small"],
            text_color=p.text_secondary,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 10))
        render_failover_section(app, app.wifi_scroll)
        render_wifi_mesh_section(app, app.wifi_scroll)
        return

    min_hold_sec = max(600.0, float(getattr(app.config_obj, "wifi_min_channel_hold_min", 10)) * 60.0)
    hold_st = app.wifi_optimizer.get_channel_hold_status(
        ssid=res.connected_ssid,
        current_channel=res.connected_channel,
        min_hold_sec=min_hold_sec,
    )
    hold_txt = (
        f"Channel Hold Lock: Active ({hold_st['remaining_min_str']} remaining of {int(hold_st['min_hold_sec'] // 60)}m min hold)"
        if hold_st.get("active")
        else f"Channel Hold Lock: Ready (keeps auto-selected channel for min {int(min_hold_sec // 60)}m)"
    )
    perm_txt = (
        "Auto-Select Permitted (switches automatically & holds >= 10m)"
        if getattr(app.config_obj, "consent_wifi_auto_channel", False)
        else "Prompt Mode (grant Wi-Fi permission in Permissions to auto-select)"
    )
    link_txt = (
        f"Interface: {res.interface} · Connected: {res.connected_ssid or 'Not associated'} "
        f"({res.connected_band} Ch {res.connected_channel or '--'} · {res.connected_signal}% signal)\n"
        f"Cleanest Channels -> 2.4 GHz: Ch {res.best_24_channel} | 5 GHz: Ch {res.best_5_channel} | 6 GHz: Ch {res.best_6_channel}\n"
        f"{hold_txt} · {perm_txt}\n"
        f"Status: {res.action_taken}"
    )
    ctk.CTkLabel(
        hdr,
        text=link_txt,
        font=app.fonts["mono_small"],
        text_color=p.accent_jade if res.switched else p.text_secondary,
        justify="left",
        wraplength=app._content_wrap(80),
    ).pack(anchor="w", padx=14, pady=(0, 10))

    ccard = ctk.CTkFrame(
        app.wifi_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    ccard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        ccard,
        text="CachyOS + Fish Shell + Systemd + NetworkManager Integration",
        font=app.fonts["body_bold"],
        text_color=p.accent_brass,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        ccard,
        text=(
            f"• Fish functions (wifi-best, wifi-scan, wifi-watch, wifi-restore): "
            f"{'Installed (~/.config/fish/conf.d/astracradle_wifi.fish)' if ist['fish_installed'] else 'Click Install CachyOS + Fish Auto-Hooks'}\n"
            f"• Periodic Traffic Watchdog Timer (every {app.config_obj.wifi_check_interval_min}m): "
            f"{'Installed (~/.config/systemd/user/astracradle-wifi-opt.timer)' if ist['systemd_timer_installed'] else 'Pending'}\n"
            f"• NetworkManager On-Connect Auto-Hook: "
            f"{'Active (/etc/NetworkManager/dispatcher.d/90-astracradle-wifi-channel)' if ist['nm_dispatcher_installed'] else 'Generated script ready (click Install CachyOS + Fish Auto-Hooks)'}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 10))

    scard = ctk.CTkFrame(
        app.wifi_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    scard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        scard,
        text="Channel Interference & Congestion Scores (Lower Score = Cleaner Spectrum)",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    for band_lbl in ("2.4GHz", "5GHz", "6GHz"):
        b_scores = [s for s in res.channel_scores if s.band == band_lbl]
        if band_lbl == "2.4GHz":
            shown = [s for s in b_scores if s.channel in (1, 6, 11) or s.recommended]
        elif band_lbl == "5GHz":
            shown = sorted(b_scores, key=lambda x: x.interference_score)[:8]
        else:
            shown = sorted(b_scores, key=lambda x: x.interference_score)[:4]
        if not shown:
            continue
        row = ctk.CTkFrame(scard, fg_color=p.bg_elevated, corner_radius=8)
        row.pack(fill="x", padx=14, pady=3)
        chips = "  |  ".join(
            f"{'★ ' if s.recommended else ''}Ch {s.channel}: {s.grade} ({s.interference_score:.0f}, {s.ap_count} AP)"
            for s in shown
        )
        ctk.CTkLabel(
            row,
            text=f"[{band_lbl}]  {chips}",
            font=app.fonts["mono_small"],
            text_color=p.text_primary,
            wraplength=app._content_wrap(95),
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=10, pady=6)
    ctk.CTkFrame(scard, height=6, fg_color="transparent").pack()

    acard = ctk.CTkFrame(
        app.wifi_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    acard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        acard,
        text=f"Nearby Wi-Fi Access Points ({len(res.aps)} detected)",
        font=app.fonts["body_bold"],
    ).pack(anchor="w", padx=14, pady=(10, 4))
    if not res.aps:
        ctk.CTkLabel(
            acard,
            text="No wireless interface / nearby APs reported in this environment.",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        for ap in res.aps[:18]:
            ar = ctk.CTkFrame(acard, fg_color=p.bg_elevated, corner_radius=7)
            ar.pack(fill="x", padx=14, pady=2)
            col = p.accent_jade if ap.in_use else (p.accent_cyan if ap.bssid == res.best_bssid_for_ssid else p.text_secondary)
            tag = "ACTIVE" if ap.in_use else ("BEST ALT" if ap.bssid == res.best_bssid_for_ssid else ap.band)
            ctk.CTkLabel(
                ar,
                text=f"[{tag}] {ap.ssid} · Ch {ap.channel} ({ap.freq_mhz} MHz) · {ap.signal_pct}% · {ap.bssid}",
                font=app.fonts["mono_small"],
                text_color=col,
                anchor="w",
            ).pack(side="left", padx=10, pady=4)
    ctk.CTkFrame(acard, height=6, fg_color="transparent").pack()
    render_dual_link_section(app, app.wifi_scroll)
    render_failover_section(app, app.wifi_scroll)
    render_wifi_mesh_section(app, app.wifi_scroll)
