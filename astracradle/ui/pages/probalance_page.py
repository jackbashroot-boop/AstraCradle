"""ProBalance, Auto-Revert App Rules & Interrupt/DPC Guard UI Page."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk

from ...core.config import SITUATION_PROFILES
from ..widgets import attach_tooltip

if TYPE_CHECKING:
    from ..app import AstraCradleApp


def build_probalance_page(app: AstraCradleApp) -> None:
    root = app.pages["probalance"]
    root.grid_rowconfigure(1, weight=1)
    root.grid_columnconfigure(0, weight=1)

    bar = ctk.CTkFrame(root, fg_color="transparent")
    bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    app.pb_seg = ctk.CTkSegmentedButton(
        bar,
        values=["ProBalance Engine", "Auto-Revert App Rules", "Interrupt & DPC Guard"],
        font=app.fonts["small"],
        command=app._on_pb_tab,
    )
    app.pb_seg.set(app.current_pb_tab)
    app.pb_seg.pack(fill="x", expand=True)
    attach_tooltip(
        app.pb_seg,
        "Switch between ProBalance CPU Hog Restraint, Auto-Reverted App Profiles, and Interrupt/DPC Latency Guard.",
        app.palette,
    )
    app.pb_body = ctk.CTkScrollableFrame(root, fg_color="transparent")
    app.pb_body.grid(row=1, column=0, sticky="nsew")


def render_probalance_page(app: AstraCradleApp) -> None:
    for c in app.pb_body.winfo_children():
        c.destroy()
    if app.current_pb_tab == "ProBalance Engine":
        _render_probalance_tab(app)
    elif app.current_pb_tab == "Auto-Revert App Rules":
        _render_app_rules_tab(app)
    else:
        _render_latency_guard_tab(app)


def _render_probalance_tab(app: AstraCradleApp) -> None:
    p = app.palette
    card = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))
    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=14, pady=(10, 6))
    ctk.CTkLabel(
        hdr,
        text="ProBalance Foreground Boost & Dynamic Background Restraint",
        font=app.fonts["body_bold"],
    ).pack(side="left")

    pb_on_var = tk.BooleanVar(value=app.config_obj.probalance_enabled)
    ctk.CTkSwitch(
        hdr,
        text="Enable ProBalance",
        variable=pb_on_var,
        progress_color=p.accent_jade,
        font=app.fonts["caption"],
        command=lambda: (
            setattr(app.config_obj, "probalance_enabled", bool(pb_on_var.get())),
            app.cfg_mgr.save(app.config_obj),
            app.show_toast(f"ProBalance {'ENABLED' if pb_on_var.get() else 'DISABLED'}."),
            app._render_probalance_page(),
        ),
    ).pack(side="right")

    ctrl = ctk.CTkFrame(card, fg_color="transparent")
    ctrl.pack(fill="x", padx=14, pady=(0, 10))
    ctk.CTkLabel(ctrl, text="Restrain non-protected background hogs above CPU %:", font=app.fonts["small"]).pack(
        side="left"
    )
    thresh_ent = ctk.CTkEntry(ctrl, width=68)
    thresh_ent.insert(0, str(int(app.config_obj.probalance_cpu_threshold)))
    thresh_ent.pack(side="left", padx=8)
    fg_var = tk.BooleanVar(value=app.config_obj.probalance_boost_foreground)
    ctk.CTkCheckBox(ctrl, text="Boost Foreground App Priority", variable=fg_var, font=app.fonts["caption"]).pack(
        side="left", padx=8
    )

    def _save_pb_cfg() -> None:
        try:
            val = max(10.0, min(95.0, float(thresh_ent.get().strip() or "35")))
        except ValueError:
            val = 35.0
        app.config_obj.probalance_cpu_threshold = val
        app.config_obj.probalance_boost_foreground = bool(fg_var.get())
        app.cfg_mgr.save(app.config_obj)
        app.show_toast(f"Saved ProBalance threshold ({val:.0f}% CPU).")

    ctk.CTkButton(
        ctrl,
        text="Save Policy",
        width=96,
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=_save_pb_cfg,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        ctrl,
        text="Revert All Restraints",
        width=136,
        height=26,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=lambda: (
            app.show_toast(app.probalance.revert_all(app.config_obj, dry_run=bool(app.dry_run_var.get()))[1]),
            app._render_probalance_page(),
        ),
    ).pack(side="right", padx=4)

    rcard = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    rcard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        rcard,
        text=f"Currently Restrained Background Processes ({len(app.probalance.restrained)})",
        font=app.fonts["body_bold"],
    ).pack(anchor="w", padx=14, pady=(10, 4))
    if not app.probalance.restrained:
        ctk.CTkLabel(
            rcard,
            text="Zero background processes currently restrained (protected OS processes are strictly immune).",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        for rec in app.probalance.restrained.values():
            rrow = ctk.CTkFrame(rcard, fg_color=p.bg_elevated, corner_radius=8)
            rrow.pack(fill="x", padx=14, pady=2)
            ctk.CTkLabel(
                rrow,
                text=f"{rec.name} (PID {rec.pid}) · CPU {rec.cpu_percent:.1f}% · nice {rec.original_nice} -> {rec.applied_nice} · {rec.reason}",
                font=app.fonts["mono_small"],
            ).pack(side="left", padx=10, pady=6)

    ecard = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    ecard.pack(fill="x")
    ctk.CTkLabel(ecard, text="Recent ProBalance & Auto-Revert Activity", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=14, pady=(10, 4)
    )
    for ev in (app.probalance.recent_events or ["No ProBalance events recorded yet."])[:10]:
        ctk.CTkLabel(
            ecard,
            text=f"  • {ev}",
            font=app.fonts["mono_small"],
            text_color=p.text_secondary,
            wraplength=app._content_wrap(160),
            justify="left",
        ).pack(anchor="w", padx=14, pady=1)
    ctk.CTkFrame(ecard, height=8, fg_color="transparent").pack()


def _render_app_rules_tab(app: AstraCradleApp) -> None:
    p = app.palette
    card = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        card,
        text="Auto-Reverted Per-App Profiles (Escalate on Launch -> Cleanly Revert on Exit)",
        font=app.fonts["body_bold"],
    ).pack(anchor="w", padx=14, pady=(10, 4))

    esc = app.probalance.active_escalation
    esc_txt = (
        f"ACTIVE ESCALATION: '{esc.matched_app}' (will revert to '{esc.prior_power_profile}' on exit)"
        if esc
        else "No temporary app escalation active right now."
    )
    ctk.CTkLabel(
        card,
        text=esc_txt,
        font=app.fonts["mono_small"],
        text_color=p.accent_jade if esc else p.text_muted,
    ).pack(anchor="w", padx=14, pady=(0, 8))

    for rule in app.probalance.load_rules():
        row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=9)
        row.pack(fill="x", padx=14, pady=3)
        ctk.CTkLabel(
            row,
            text=f"App '{rule.app_pattern}' -> {rule.target_power_profile} (FG Boost: {rule.boost_foreground})\n{rule.notes}",
            font=app.fonts["small"],
            justify="left",
            wraplength=app._content_wrap(260),
            anchor="w",
        ).pack(side="left", padx=10, pady=6)
        if not rule.built_in:
            ctk.CTkButton(
                row,
                text="Delete",
                width=64,
                height=26,
                fg_color=p.badge_crit_bg,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda rid=rule.rule_id: (app.probalance.delete_rule(rid), app._render_probalance_page()),
            ).pack(side="right", padx=(4, 10), pady=6)

    add_row = ctk.CTkFrame(card, fg_color="transparent")
    add_row.pack(fill="x", padx=14, pady=(8, 12))
    pat_ent = ctk.CTkEntry(add_row, placeholder_text="Process name/keyword (e.g., obs, cyberpunk)", width=240)
    pat_ent.pack(side="left", padx=(0, 6))
    prof_var = tk.StringVar(value="Gaming / Low-Latency")
    ctk.CTkOptionMenu(add_row, values=list(SITUATION_PROFILES.keys()), variable=prof_var, width=210).pack(
        side="left", padx=4
    )
    fg_b = tk.BooleanVar(value=True)
    ctk.CTkCheckBox(add_row, text="Boost FG", variable=fg_b, font=app.fonts["caption"]).pack(side="left", padx=6)

    def _add_app_rule() -> None:
        pat = pat_ent.get().strip() or "custom_game"
        app.probalance.save_custom_rule(pat, prof_var.get(), boost_foreground=bool(fg_b.get()))
        app.show_toast(f"Saved auto-revert rule for '{pat}'.")
        app._render_probalance_page()

    ctk.CTkButton(
        add_row,
        text="+ Save App Rule",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=_add_app_rule,
    ).pack(side="right")


def _render_latency_guard_tab(app: AstraCradleApp) -> None:
    p = app.palette
    rep = app._last_latency_report or app.latency_guard.measure_dpc_latency(samples=16)
    app._last_latency_report = rep

    lcard = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    lcard.pack(fill="x", pady=(0, 8))
    lhdr = ctk.CTkFrame(lcard, fg_color="transparent")
    lhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(lhdr, text="DPC & Scheduler Timer Jitter Probe", font=app.fonts["body_bold"]).pack(side="left")
    ctk.CTkButton(
        lhdr,
        text="Run DPC Latency Probe",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=lambda: (
            setattr(app, "_last_latency_report", app.latency_guard.measure_dpc_latency(samples=24)),
            app.show_toast(f"Latency probe: p95={app._last_latency_report.p95_us} us ({app._last_latency_report.grade})"),
            app._render_probalance_page(),
        ),
    ).pack(side="right")

    ctk.CTkLabel(
        lcard,
        text=(
            f"Grade: {rep.grade} · p50: {rep.p50_us} us · p95: {rep.p95_us} us · "
            f"p99: {rep.p99_us} us · Max: {rep.max_us} us\n{rep.notes}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.accent_jade if rep.grade == "Clean" else p.accent_brass,
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 8))

    rcard = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    rcard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        rcard, text="Interrupt Affinity Policies (Move Noisy USB/NIC/Audio IRQs off Core 0)", font=app.fonts["body_bold"]
    ).pack(anchor="w", padx=14, pady=(10, 6))
    for rule in app.latency_guard.load_rules():
        row = ctk.CTkFrame(rcard, fg_color=p.bg_elevated, corner_radius=8)
        row.pack(fill="x", padx=14, pady=3)
        ctk.CTkLabel(
            row,
            text=f"{rule.device_label} [{rule.irq_or_bus.upper()} -> Cores {rule.target_core_mask}]\n{rule.reason}",
            font=app.fonts["small"],
            justify="left",
            wraplength=620,
            anchor="w",
        ).pack(side="left", padx=10, pady=6)
        if not rule.built_in:
            ctk.CTkButton(
                row,
                text="Delete",
                width=64,
                height=26,
                fg_color=p.badge_crit_bg,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda rid=rule.rule_id: (app.latency_guard.delete_rule(rid), app._render_probalance_page()),
            ).pack(side="right", padx=(2, 8), pady=6)
        ctk.CTkButton(
            row,
            text="Apply / Copy Cmd",
            width=126,
            height=26,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["caption"],
            command=lambda rl=rule: app._on_apply_irq_rule(rl),
        ).pack(side="right", padx=6, pady=6)

    add_irq = ctk.CTkFrame(rcard, fg_color="transparent")
    add_irq.pack(fill="x", padx=14, pady=(8, 12))
    d_ent = ctk.CTkEntry(add_irq, placeholder_text="Device (e.g., USB DAC, Wi-Fi 7 NIC)", width=230)
    d_ent.pack(side="left", padx=(0, 6))
    bus_v = tk.StringVar(value="usb")
    ctk.CTkOptionMenu(add_irq, values=["usb", "nic", "audio", "gpu", "nvme"], variable=bus_v, width=92).pack(
        side="left", padx=4
    )
    mask_ent = ctk.CTkEntry(add_irq, placeholder_text="Cores (2-3)", width=90)
    mask_ent.insert(0, "2-3")
    mask_ent.pack(side="left", padx=4)

    def _save_irq() -> None:
        rl = app.latency_guard.save_custom_rule(d_ent.get() or "Custom Device", bus_v.get(), mask_ent.get() or "2-3")
        app.show_toast(f"Saved IRQ policy '{rl.device_label}'.")
        app._render_probalance_page()

    ctk.CTkButton(
        add_irq,
        text="+ Save IRQ Policy",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=_save_irq,
    ).pack(side="right")

    icard = ctk.CTkFrame(
        app.pb_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    icard.pack(fill="x")
    ctk.CTkLabel(icard, text="Detected Hardware Interrupt Sources", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=14, pady=(10, 4)
    )
    for src in rep.irq_sources[:8]:
        ctk.CTkLabel(
            icard,
            text=f"  • IRQ {src.irq} [{src.bus_hint.upper()}] {src.device} — {src.total_count:,} interrupts",
            font=app.fonts["mono_small"],
            text_color=p.text_secondary,
        ).pack(anchor="w", padx=14, pady=1)
    ctk.CTkFrame(icard, height=8, fg_color="transparent").pack()
