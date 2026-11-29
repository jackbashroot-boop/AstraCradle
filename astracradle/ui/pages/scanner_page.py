"""Full Multi-Drive File & Program Scanner + Known-Issues DB UI page extracted from ui/app.py."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ...core.system_catalog_scanner import KNOWN_ISSUES_DB


def build_scanner_page(app: Any) -> None:
    app.scanner_scroll = ctk.CTkScrollableFrame(app.pages["scanner"], fg_color="transparent")
    app.scanner_scroll.pack(fill="both", expand=True)


def render_scanner_page(app: Any) -> None:
    p = app.palette
    for c in app.scanner_scroll.winfo_children():
        c.destroy()

    stats = app.catalog_scanner.get_catalog_stats()
    drives = app.catalog_scanner.list_all_drives()
    summ = app._latest_catalog_summary

    hdr = ctk.CTkFrame(
        app.scanner_scroll, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    hdr.pack(fill="x", pady=(0, 8))
    top_r = ctk.CTkFrame(hdr, fg_color="transparent")
    top_r.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        top_r,
        text="System Scanner, Multi-Drive File Catalog & Known-Issues Intelligence DB",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    ctk.CTkButton(
        top_r,
        text="Quiet Auto-Fix Safe",
        height=28,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=app._on_autofix_catalog_safe,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        top_r,
        text="Passive Check Now",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_run_passive_catalog_batch,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        top_r,
        text="Scan All Drives & Programs",
        height=28,
        corner_radius=7,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=app._on_run_full_catalog_scan,
    ).pack(side="right", padx=4)

    s_row = ctk.CTkFrame(hdr, fg_color="transparent")
    s_row.pack(fill="x", padx=14, pady=(4, 8))
    cat_passive_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "catalog_passive_scan", True)))
    ctk.CTkSwitch(
        s_row,
        text="Passive Background File Scanner",
        variable=cat_passive_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_scanner_setting("catalog_passive_scan", bool(cat_passive_var.get()), "Passive File Scanner"),
    ).pack(side="left", padx=(0, 10))
    cat_autofix_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "catalog_quiet_autofix", True)))
    ctk.CTkSwitch(
        s_row,
        text="Quietly Auto-Fix Safe Bugs",
        variable=cat_autofix_var,
        font=app.fonts["caption"],
        progress_color=p.accent_cyan,
        command=lambda: app._on_toggle_scanner_setting("catalog_quiet_autofix", bool(cat_autofix_var.get()), "Quiet Auto-Fix"),
    ).pack(side="left", padx=(0, 10))
    cat_newapp_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "catalog_watch_new_apps", True)))
    ctk.CTkSwitch(
        s_row,
        text="Auto-Catalog Newly Installed Apps",
        variable=cat_newapp_var,
        font=app.fonts["caption"],
        progress_color=p.accent_brass,
        command=lambda: app._on_toggle_scanner_setting("catalog_watch_new_apps", bool(cat_newapp_var.get()), "New-App Watcher"),
    ).pack(side="left", padx=(0, 10))

    throt_var = tk.StringVar(value=str(getattr(app.config_obj, "catalog_throttle_mode", "Balanced")))
    ctk.CTkOptionMenu(
        s_row,
        values=["Low", "Balanced", "Fast"],
        variable=throt_var,
        width=100,
        height=24,
        font=app.fonts["caption"],
        command=lambda val: app._on_toggle_scanner_setting("catalog_throttle_mode", val, "Passive Scan Cadence"),
    ).pack(side="right")
    ctk.CTkLabel(s_row, text="Pace:", font=app.fonts["caption"], text_color=p.text_muted).pack(side="right", padx=(4, 4))

    ctk.CTkLabel(
        hdr,
        text=(
            f"Drives Detected ({len(drives)}): {', '.join(str(d) for d in drives[:6])}\n"
            f"Catalog DB: {stats['files_cataloged']:,} files · {stats['programs_cataloged']:,} programs · "
            f"{stats['known_rules_count']} Known Issue Rules · {stats['total_fixes_applied']} quiet fixes applied · "
            f"Open Issues: {stats['open_file_issues']}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        justify="left",
        wraplength=app._content_wrap(80),
    ).pack(anchor="w", padx=14, pady=(0, 10))

    new_apps = (summ.newly_installed_programs if summ else None) or stats.get("new_programs") or []
    if new_apps:
        ncard = ctk.CTkFrame(
            app.scanner_scroll, fg_color=p.bg_elevated, border_width=1, border_color=p.accent_brass, corner_radius=10
        )
        ncard.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            ncard,
            text=f"Newly Installed Programs Cataloged ({len(new_apps)}): {', '.join(new_apps[:8])}",
            font=app.fonts["body_bold"],
            text_color=p.accent_brass,
            wraplength=app._content_wrap(90),
            justify="left",
        ).pack(anchor="w", padx=14, pady=8)

    icard = ctk.CTkFrame(
        app.scanner_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    icard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        icard,
        text="Detected File, Config & Program Issues",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    issues = summ.issues_found if summ else []
    if not issues:
        ctk.CTkLabel(
            icard,
            text="Zero open issues in latest pass. Click 'Scan All Drives & Programs' to refresh full multi-drive catalog.",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        for item in issues[:16]:
            row = ctk.CTkFrame(icard, fg_color=p.bg_elevated, corner_radius=8)
            row.pack(fill="x", padx=14, pady=2)
            col = p.accent_jade if item.status in ("fixed", "auto_fixed") else p.accent_brass
            ctk.CTkLabel(
                row,
                text=f"[{item.status.upper()} · {int(item.confidence * 100)}%] {item.title}: {item.target_path}",
                font=app.fonts["mono_small"],
                text_color=col,
                wraplength=app._content_wrap(240),
                justify="left",
                anchor="w",
            ).pack(side="left", padx=10, pady=5)
            if item.status == "open":
                ctk.CTkButton(
                    row,
                    text="Fix (Yes/No)",
                    width=96,
                    height=22,
                    fg_color=p.accent_jade,
                    text_color="#071510",
                    font=app.fonts["caption"],
                    command=lambda it=item: app._on_fix_single_catalog_issue(it),
                ).pack(side="right", padx=8, pady=4)
    ctk.CTkFrame(icard, height=6, fg_color="transparent").pack()

    db_card = ctk.CTkFrame(
        app.scanner_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    db_card.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        db_card,
        text=f"Built-In Known Bugs & Issues Database ({len(KNOWN_ISSUES_DB)} Intelligence Signatures)",
        font=app.fonts["body_bold"],
        text_color=p.accent_jade,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    for rule in KNOWN_ISSUES_DB:
        rrow = ctk.CTkFrame(db_card, fg_color=p.bg_elevated, corner_radius=7)
        rrow.pack(fill="x", padx=14, pady=2)
        ctk.CTkLabel(
            rrow,
            text=f"[{rule.category.upper()} · {rule.safety_tier}] {rule.title} — {rule.explanation}",
            font=app.fonts["small"],
            text_color=p.text_secondary,
            wraplength=app._content_wrap(110),
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=10, pady=4)
    ctk.CTkFrame(db_card, height=6, fg_color="transparent").pack()
