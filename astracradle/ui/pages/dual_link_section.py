"""Dual-Link (Ethernet + Wi-Fi / Dual-Radio Wi-Fi / Wi-Fi 7 MLO) Hold & Gameplay-Safe Switcher UI section."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk


def render_dual_link_section(app: Any, parent: Any) -> None:
    p = app.palette
    cfg = app.config_obj
    dl = getattr(app, "dual_link_opt", None)
    if dl is None:
        return

    plan = getattr(app, "_latest_dual_link_plan", None)
    if plan is None:
        try:
            plan = dl.plan_dual_link(cfg, probe_latency=False)
            app._latest_dual_link_plan = plan
        except Exception:
            plan = None

    card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.accent_jade, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))

    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        hdr,
        text="Dual-Link Hold & Gameplay-Safe Switcher (Ethernet + Wi-Fi / Dual-Radio / Wi-Fi 7 MLO)",
        font=app.fonts["body_bold"],
        text_color=p.accent_jade,
    ).pack(side="left")

    ctk.CTkButton(
        hdr,
        text="Copy Bond Cmd",
        height=26,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_copy_dual_link_bond,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        hdr,
        text="Safe Switch (Make-Before-Break)",
        height=26,
        corner_radius=7,
        fg_color=p.accent_brass,
        hover_color="#B8934F",
        text_color="#120E06",
        font=app.fonts["caption"],
        command=app._on_switch_dual_link,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        hdr,
        text="Probe Dual Links",
        height=26,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["caption"],
        command=app._on_scan_dual_link,
    ).pack(side="right", padx=4)

    sw = ctk.CTkFrame(card, fg_color="transparent")
    sw.pack(fill="x", padx=14, pady=(2, 6))
    dl_eth_var = tk.BooleanVar(value=bool(getattr(cfg, "dual_link_prefer_ethernet", True)))
    ctk.CTkSwitch(
        sw,
        text="Use Ethernet Primary When Plugged In",
        variable=dl_eth_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_dual_link_pref("dual_link_prefer_ethernet", bool(dl_eth_var.get())),
    ).pack(side="left", padx=(0, 12))
    dl_two_var = tk.BooleanVar(value=bool(getattr(cfg, "dual_link_hold_two_channels", True)))
    ctk.CTkSwitch(
        sw,
        text="Hold 2nd Cleanest Wi-Fi Channel Ready",
        variable=dl_two_var,
        font=app.fonts["caption"],
        progress_color=p.accent_cyan,
        command=lambda: app._on_toggle_dual_link_pref("dual_link_hold_two_channels", bool(dl_two_var.get())),
    ).pack(side="left", padx=(0, 12))
    dl_game_var = tk.BooleanVar(value=bool(getattr(cfg, "dual_link_defer_switch_during_game", True)))
    ctk.CTkSwitch(
        sw,
        text="Never Interrupt Healthy Gameplay",
        variable=dl_game_var,
        font=app.fonts["caption"],
        progress_color=p.accent_brass,
        command=lambda: app._on_toggle_dual_link_pref("dual_link_defer_switch_during_game", bool(dl_game_var.get())),
    ).pack(side="left")

    if plan is not None:
        mode_labels = {
            "ethernet_plus_wifi": "ETHERNET PRIMARY + WI-FI HOT-STANDBY",
            "dual_wifi_channels": "DUAL WI-FI RADIOS (2 CLEAN CHANNELS HELD)",
            "wifi7_mlo": "WI-FI 7 MLO (MULTI-LINK HARDWARE)",
            "ethernet_only": "ETHERNET PRIMARY (NO WI-FI RADIO)",
            "single_radio_guarded": "SINGLE WI-FI RADIO (GAMEPLAY GUARDED)",
        }
        badge_col = p.accent_jade if plan.can_hold_two_channels else p.accent_brass
        ctk.CTkLabel(
            card,
            text=f"Mode: {mode_labels.get(plan.mode, plan.mode.upper())}  ·  Gameplay Lock: {'ACTIVE' if plan.gameplay_protected else 'IDLE'} ({plan.gameplay_reason})",
            font=app.fonts["small"],
            text_color=badge_col,
        ).pack(anchor="w", padx=14, pady=(0, 4))

        slots = [s for s in (plan.primary, plan.secondary) if s is not None]
        for slot in slots:
            row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=8)
            row.pack(fill="x", padx=14, pady=2)
            ch_txt = f" · {slot.band} Ch {slot.channel}" if slot.channel else ""
            rtt_txt = f" · {slot.rtt_ms:.1f} ms" if slot.rtt_ms > 0 else ""
            ctk.CTkLabel(
                row,
                text=f"[{slot.role.upper()}] {slot.iface} ({slot.kind}){ch_txt}{rtt_txt} — {slot.note}",
                font=app.fonts["mono_small"],
                text_color=(p.accent_jade if slot.held_ready else p.text_secondary),
                wraplength=app._content_wrap(95),
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=10, pady=5)

        if plan.notes:
            ctk.CTkLabel(
                card,
                text="\n".join(f"• {n}" for n in plan.notes[:3]),
                font=app.fonts["small"],
                text_color=p.text_secondary,
                wraplength=app._content_wrap(95),
                justify="left",
            ).pack(anchor="w", padx=14, pady=(4, 10))
    else:
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()
