"""Forensic Journal, Crash Post-Mortem, Self-Heal & Rollback Vault UI page extracted from ui/app.py."""

from __future__ import annotations

from typing import Any

import customtkinter as ctk
from PIL import Image

from ...core.telemetry import format_bytes
from ...core.rollback import RollbackLedgerError
from ..widgets import attach_tooltip, make_badge


def build_safeguards_page(app: Any) -> None:
    app.safeguards_scroll = ctk.CTkScrollableFrame(app.pages["safeguards"], fg_color="transparent")
    app.safeguards_scroll.pack(fill="both", expand=True)


def render_safeguards_page(app: Any) -> None:
    p = app.palette
    for c in app.safeguards_scroll.winfo_children():
        c.destroy()

    # 0. Paste-Ready Forensic & Crash Log Export Card
    exp_card = ctk.CTkFrame(
        app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    exp_card.pack(fill="x", pady=(0, 10))
    ehdr = ctk.CTkFrame(exp_card, fg_color="transparent")
    ehdr.pack(fill="x", padx=14, pady=(10, 4))
    badge_p = app.assets_dir / "astracradle_badge_64.png"
    if badge_p.exists():
        try:
            bim = Image.open(badge_p).convert("RGBA")
            bimg = ctk.CTkImage(light_image=bim, dark_image=bim, size=(28, 28))
            blbl = ctk.CTkLabel(ehdr, text="", image=bimg)
            blbl._img_ref = bimg  # type: ignore[attr-defined]
            blbl.pack(side="left", padx=(0, 8))
        except Exception:
            pass
    ctk.CTkLabel(
        ehdr,
        text="Forensic & Crash Vault Log Export (Paste-Ready for Fixes)",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")
    send_crash_btn = ctk.CTkButton(
        ehdr,
        text="Send Crash Log (Consent)",
        height=28,
        corner_radius=7,
        fg_color=p.accent_cyan,
        hover_color=p.accent_cyan_hover,
        text_color="#071217",
        font=app.fonts["caption"],
        command=app.on_submit_crash_report_with_prompt,
    )
    send_crash_btn.pack(side="right", padx=(4, 0))
    attach_tooltip(
        send_crash_btn,
        "Prompts for explicit permission, strips all secrets/PII, and submits a sanitized crash report to crash_reports/.",
        p,
    )
    ctk.CTkButton(
        ehdr,
        text="Export Full AI Zip Bundle",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app.on_export_ai_diagnostic_bundle,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        ehdr,
        text="Save Log File As...",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=lambda: app.on_export_forensic_crash_log(save_as=True),
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        ehdr,
        text="Export & Copy Paste-Ready Log",
        height=28,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=lambda: app.on_export_forensic_crash_log(save_as=False),
    ).pack(side="right", padx=4)

    latest_export_p = app.cfg_mgr.base_dir / "exports" / "AstraCradle_Crash_Forensic_Log_latest.txt"
    ctk.CTkLabel(
        exp_card,
        text=(
            f"Creates a clean, self-contained crash + forensic log at {latest_export_p} "
            "and copies it straight to your clipboard so you can paste it directly into chat for instant troubleshooting."
        ),
        font=app.fonts["small"],
        text_color=p.text_secondary,
        wraplength=app._content_wrap(90),
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 8))

    # 1. Self-Heal & Crash Post-Mortem Bar
    sh_hdr = ctk.CTkFrame(
        app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    sh_hdr.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        sh_hdr, text="7-Invariant Self-Heal & Crash Post-Mortem Analyzer", font=app.fonts["section"]
    ).pack(side="left", padx=14, pady=12)
    ctk.CTkButton(
        sh_hdr,
        text="Simulate Crash & Diagnose",
        height=30,
        corner_radius=7,
        fg_color=p.badge_crit_bg,
        hover_color=p.accent_coral,
        text_color=p.badge_crit_fg,
        font=app.fonts["small"],
        command=app.on_simulate_crash,
    ).pack(side="right", padx=(4, 14), pady=10)
    ctk.CTkButton(
        sh_hdr,
        text="Simulate Config Fault",
        height=30,
        corner_radius=7,
        fg_color=p.accent_brass,
        hover_color="#B8934F",
        text_color="#120E06",
        font=app.fonts["small"],
        command=app.on_simulate_self_heal,
    ).pack(side="right", padx=4, pady=10)
    ctk.CTkButton(
        sh_hdr,
        text="Verify & Self-Audit",
        height=30,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["small"],
        command=app.on_run_self_heal,
    ).pack(side="right", padx=4, pady=10)

    for ev in (app.latest_self_heal or app.self_heal.load_ledger()[:7])[:7]:
        row = ctk.CTkFrame(
            app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=9
        )
        row.pack(fill="x", pady=2)
        bg, fg = (p.badge_warn_bg, p.badge_warn_fg) if ev.repaired_automatically else (p.badge_safe_bg, p.badge_safe_fg)
        make_badge(row, ev.status.upper(), bg, fg, app.fonts["caption"]).pack(side="left", padx=10, pady=7)
        ctk.CTkLabel(row, text=ev.check_name, font=app.fonts["body_bold"]).pack(side="left", padx=6)
        ctk.CTkLabel(
            row, text=ev.details, font=app.fonts["small"], text_color=p.text_secondary, wraplength=500, justify="left"
        ).pack(side="right", padx=12, pady=7)

    # 2. Forensic Audit Findings & Log Stream (WHAT / HOW / WHY)
    fj_hdr = ctk.CTkFrame(
        app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    fj_hdr.pack(fill="x", pady=(12, 6))
    ctk.CTkLabel(
        fj_hdr, text="Forensic Journal (Everything Logged: What, How & Why + Self-Audit)", font=app.fonts["section"]
    ).pack(side="left", padx=14, pady=10)

    for af in app.latest_audit[:3]:
        arow = ctk.CTkFrame(
            app.safeguards_scroll, fg_color=p.bg_elevated, border_width=1, border_color=p.border_subtle, corner_radius=9
        )
        arow.pack(fill="x", pady=3)
        make_badge(
            arow,
            f"AUDIT: {af.severity.upper()}",
            p.badge_safe_bg if af.severity == "ok" else p.badge_warn_bg,
            p.badge_safe_fg if af.severity == "ok" else p.badge_warn_fg,
            app.fonts["caption"],
        ).pack(side="left", padx=10, pady=8)
        ctk.CTkLabel(
            arow,
            text=f"{af.title} — {af.explanation}",
            font=app.fonts["small"],
            wraplength=app._content_wrap(240),
            justify="left",
        ).pack(side="left", padx=6, pady=6)

    for fe in app.journal.read_entries(limit=10, newest_first=True):
        frow = ctk.CTkFrame(
            app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=8
        )
        frow.pack(fill="x", pady=2)
        ctk.CTkLabel(
            frow,
            text=f"[{fe.timestamp}] {fe.component}.{fe.action} ({fe.outcome.upper()})\nHOW: {fe.how}  |  WHY: {fe.why}",
            font=app.fonts["mono_small"],
            text_color=p.text_secondary,
            justify="left",
            wraplength=app._content_wrap(150),
            anchor="w",
        ).pack(fill="x", padx=12, pady=6)

    # 3. Rollback & Quarantine Vault
    q_bytes, q_files = app.rollback_mgr.quarantine_stats()
    rb_hdr = ctk.CTkFrame(
        app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    rb_hdr.pack(fill="x", pady=(12, 6))
    ctk.CTkLabel(
        rb_hdr, text=f"Quarantine & Rollback Vault ({q_files} files, {format_bytes(q_bytes)})", font=app.fonts["section"]
    ).pack(side="left", padx=14, pady=10)
    ctk.CTkButton(
        rb_hdr,
        text="Prune unavailable",
        state="disabled",
        height=28,
        corner_radius=6,
        fg_color=p.bg_elevated,
        font=app.fonts["small"],
        command=lambda: app._run_single_action("prune_quarantine"),
    ).pack(side="right", padx=14, pady=8)

    try:
        entries = app.rollback_mgr.load_entries()[:12]
    except RollbackLedgerError:
        entries = []
        ctk.CTkLabel(
            app.safeguards_scroll,
            text="Rollback ledger could not be safely read. Original and backup were preserved; recovery is unavailable.",
            font=app.fonts["small"], text_color=p.accent_coral,
        ).pack(fill="x", padx=12, pady=6)
    for entry in entries:
        erow = ctk.CTkFrame(
            app.safeguards_scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=9
        )
        erow.pack(fill="x", pady=2)
        make_badge(
            erow,
            "DRY RUN" if entry.dry_run else entry.status.upper(),
            p.badge_info_bg if entry.dry_run else p.badge_safe_bg,
            p.badge_info_fg if entry.dry_run else p.badge_safe_fg,
            app.fonts["caption"],
        ).pack(side="left", padx=10, pady=7)
        ctk.CTkLabel(erow, text=f"{entry.title} — {entry.summary}", font=app.fonts["small"]).pack(side="left", padx=6)
        if not entry.dry_run and entry.status == "applied" and entry.quarantine_paths:
            ctk.CTkButton(
                erow,
                text="Shred unavailable",
                state="disabled",
                width=64,
                height=26,
                corner_radius=6,
                fg_color=p.badge_crit_bg,
                hover_color=p.accent_coral,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda eid=entry.entry_id: app.on_shred_entry(eid),
            ).pack(side="right", padx=(2, 10), pady=6)
            ctk.CTkButton(
                erow,
                text="Restore unavailable",
                state="disabled",
                width=106,
                height=26,
                corner_radius=6,
                fg_color=p.accent_cyan,
                text_color="#071217",
                font=app.fonts["caption"],
                command=lambda eid=entry.entry_id: app.on_rollback_entry(eid),
            ).pack(side="right", padx=(6, 2), pady=6)
