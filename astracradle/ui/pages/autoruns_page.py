"""Autoruns, Ghost Driver Cleanup & Welford Thermal SPC UI page extracted from ui/app.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import customtkinter as ctk

from ..widgets import attach_tooltip, make_badge


def build_autoruns_page(app: Any) -> None:
    root = app.pages["autoruns"]
    root.grid_rowconfigure(1, weight=1)
    root.grid_columnconfigure(0, weight=1)

    bar = ctk.CTkFrame(root, fg_color="transparent")
    bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    app.auto_seg = ctk.CTkSegmentedButton(
        bar,
        values=["Autoruns & Services", "Ghost Driver Cleanup", "Thermal SPC Baselines"],
        font=app.fonts["small"],
        command=app._on_auto_tab,
    )
    app.auto_seg.set(app.current_auto_tab)
    app.auto_seg.pack(fill="x", expand=True)
    attach_tooltip(
        app.auto_seg,
        "Audit Startup/Scheduled Tasks/Services, clean Disconnected Ghost Drivers, and inspect Welford Thermal SPC Baselines.",
        app.palette,
    )
    app.auto_body = ctk.CTkScrollableFrame(root, fg_color="transparent")
    app.auto_body.grid(row=1, column=0, sticky="nsew")


def render_autoruns_page(app: Any) -> None:
    for c in app.auto_body.winfo_children():
        c.destroy()
    if app.current_auto_tab == "Autoruns & Services":
        _render_autoruns_tab(app)
    elif app.current_auto_tab == "Ghost Driver Cleanup":
        _render_ghosts_tab(app)
    else:
        _render_thermal_spc_tab(app)


def _render_autoruns_tab(app: Any) -> None:
    p = app.palette
    hdr = ctk.CTkFrame(
        app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    hdr.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        hdr, text="Autoruns Deep Audit (Startup, Scheduled Tasks, Services & Drivers)", font=app.fonts["body_bold"]
    ).pack(side="left", padx=14, pady=10)
    ctk.CTkButton(
        hdr,
        text="Refresh Audit",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=lambda: (
            setattr(app, "_last_autoruns", app.autoruns_auditor.scan_autoruns(app._active_adapter())),
            app._render_autoruns_page(),
        ),
    ).pack(side="right", padx=14, pady=8)

    if not app._last_autoruns:
        app._last_autoruns = app.autoruns_auditor.scan_autoruns(app._active_adapter())

    for ar in app._last_autoruns[:25]:
        row = ctk.CTkFrame(
            app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=9
        )
        row.pack(fill="x", pady=3)
        make_badge(row, ar.category.upper(), p.bg_elevated, p.accent_cyan, app.fonts["caption"]).pack(
            side="left", padx=(10, 6), pady=8
        )
        ctk.CTkLabel(
            row,
            text=f"{ar.name} ({ar.publisher_or_scope})\n{ar.plain_english}",
            font=app.fonts["small"],
            justify="left",
            wraplength=app._content_wrap(270),
            anchor="w",
        ).pack(side="left", padx=6, pady=6)
        if ar.can_toggle:
            ctk.CTkButton(
                row,
                text="Disable (Undoable)",
                width=124,
                height=26,
                fg_color=p.badge_warn_bg,
                text_color=p.badge_warn_fg,
                font=app.fonts["caption"],
                command=lambda e=ar: app._on_toggle_autorun(e, False),
            ).pack(side="right", padx=(4, 10))
            if getattr(ar, "command_or_path", "") and Path(str(ar.command_or_path)).exists():
                ctk.CTkButton(
                    row,
                    text="Delay 45s",
                    width=86,
                    height=26,
                    fg_color=p.bg_elevated,
                    font=app.fonts["caption"],
                    command=lambda p_str=str(ar.command_or_path): app.show_toast(
                        app.startup_file_delay.delay_startup_entry(Path(p_str), 45)[1]
                    ),
                ).pack(side="right", padx=2)
        else:
            make_badge(row, "READ-ONLY", p.bg_elevated, p.text_muted, app.fonts["caption"]).pack(side="right", padx=10)


def _render_ghosts_tab(app: Any) -> None:
    p = app.palette
    hdr = ctk.CTkFrame(
        app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    hdr.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        hdr, text="Ghost & Disconnected Device Driver Cleanup", font=app.fonts["body_bold"]
    ).pack(side="left", padx=14, pady=10)
    ctk.CTkButton(
        hdr,
        text="Scan Ghost Drivers",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=lambda: (
            setattr(app, "_last_ghosts", app.autoruns_auditor.scan_ghost_drivers()),
            app.show_toast(f"Ghost driver scan complete: {len(app._last_ghosts)} item(s)."),
            app._render_autoruns_page(),
        ),
    ).pack(side="right", padx=14, pady=8)

    if not app._last_ghosts:
        app._last_ghosts = app.autoruns_auditor.scan_ghost_drivers()

    if not app._last_ghosts:
        ctk.CTkLabel(
            app.auto_body,
            text="Zero disconnected or orphaned ghost drivers detected.",
            font=app.fonts["body"],
            text_color=p.accent_jade,
        ).pack(pady=24)
        return

    for gh in app._last_ghosts[:20]:
        row = ctk.CTkFrame(
            app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=9
        )
        row.pack(fill="x", pady=3)
        make_badge(row, gh.subsystem.upper(), p.badge_warn_bg, p.badge_warn_fg, app.fonts["caption"]).pack(
            side="left", padx=10, pady=8
        )
        ctk.CTkLabel(
            row,
            text=f"{gh.name} [{gh.status}]\n{gh.plain_english} ({gh.reclaimable_note})",
            font=app.fonts["small"],
            justify="left",
            wraplength=640,
            anchor="w",
        ).pack(side="left", padx=6, pady=6)
        ctk.CTkButton(
            row,
            text="Clean / Advise",
            width=110,
            height=26,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["caption"],
            command=lambda g=gh: (
                app.show_toast(
                    app.autoruns_auditor.clean_ghost_driver(
                        g, app._active_adapter(), dry_run=bool(app.dry_run_var.get())
                    )[1]
                ),
                app._render_autoruns_page(),
            ),
        ).pack(side="right", padx=10)


def _render_thermal_spc_tab(app: Any) -> None:
    p = app.palette
    card = ctk.CTkFrame(
        app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))
    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=14, pady=(10, 6))
    ctk.CTkLabel(
        hdr,
        text="Workload-Aware Thermal Baselines & Welford Online SPC (3-Sigma Drift)",
        font=app.fonts["body_bold"],
    ).pack(side="left")
    ctk.CTkButton(
        hdr,
        text="Reset Baselines",
        height=26,
        fg_color=p.badge_crit_bg,
        text_color=p.badge_crit_fg,
        font=app.fonts["caption"],
        command=lambda: (app.thermal_spc.reset_baselines(), app.show_toast("Reset thermal SPC baselines."), app._render_autoruns_page()),
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        hdr,
        text="Sample Current Tier",
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=app._on_sample_thermal_spc,
    ).pack(side="right", padx=4)

    baselines = app.thermal_spc.load_baselines()
    for tier, wb in baselines.items():
        row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=8)
        row.pack(fill="x", padx=14, pady=3)
        make_badge(row, tier.upper(), p.bg_card, p.accent_cyan, app.fonts["caption"]).pack(side="left", padx=10, pady=7)
        ctk.CTkLabel(
            row,
            text=(
                f"Samples: {wb.count} · Mean Temp: {wb.mean_temp_c:.1f} C (±{wb.std_temp_c:.2f} C) · "
                f"UCL: {wb.ucl_temp_c:.1f} C · Mean CPU: {wb.mean_cpu_pct:.1f}%"
            ),
            font=app.fonts["mono_small"],
        ).pack(side="left", padx=8)

    acard = ctk.CTkFrame(
        app.auto_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    acard.pack(fill="x")
    ctk.CTkLabel(acard, text="Detected Thermal / Power SPC Anomalies", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=14, pady=(10, 4)
    )
    if not app.thermal_spc.anomalies:
        ctk.CTkLabel(
            acard, text="All workloads operating within normal Welford SPC control limits.", font=app.fonts["small"], text_color=p.accent_jade
        ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        for an in app.thermal_spc.anomalies[:8]:
            ctk.CTkLabel(
                acard,
                text=f"  • [{an.severity.upper()}] {an.summary}",
                font=app.fonts["mono_small"],
                text_color=p.accent_coral if an.severity == "critical" else p.accent_brass,
            ).pack(anchor="w", padx=14, pady=2)
        ctk.CTkFrame(acard, height=8, fg_color="transparent").pack()
