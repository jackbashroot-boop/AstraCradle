"""Storage Bloat, Duplicate Finder, Browser SQLite VACUUM, dHash Media & Orphan Scanner UI page."""

from __future__ import annotations

from pathlib import Path
import tkinter as tk
from typing import Any

import customtkinter as ctk

from ...core.autoruns_audit import AutorunsAndGhostAuditor
from ...core.storage_deep import BrowserAndMediaHygiene, DiskSunburstBuilder
from ...core.telemetry import format_bytes
from ..widgets import DysonSunburstWidget, attach_tooltip, make_badge


def render_bloat_module(app: Any) -> None:
    p = app.palette
    if not app.config_obj.consent_bloat_scan:
        ctk.CTkLabel(
            app.mod_body,
            text="Duplicate & folder bloat scanning is disabled in Permissions.",
            font=app.fonts["body"],
            text_color=p.accent_brass,
        ).pack(pady=24)
        return

    ctrl = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    ctrl.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        ctrl,
        text="SHA-256 Exact Duplicate Finder & Folder Bloat Analyzer (Quarantine-Backed)",
        font=app.fonts["body_bold"],
    ).pack(anchor="w", padx=14, pady=(10, 4))

    row = ctk.CTkFrame(ctrl, fg_color="transparent")
    row.pack(fill="x", padx=14, pady=(0, 10))
    app._dup_dir_var = tk.StringVar(value=app._last_dup_scan_dir)
    dup_entry = ctk.CTkEntry(row, textvariable=app._dup_dir_var, font=app.fonts["mono_small"])
    dup_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
    attach_tooltip(dup_entry, "Folder path to scan for exact SHA-256 duplicate files.", p)

    browse_btn = ctk.CTkButton(
        row, text="Browse", width=76, height=30, fg_color=p.bg_elevated, command=app._pick_dup_folder
    )
    browse_btn.pack(side="left", padx=4)
    scan_btn = ctk.CTkButton(
        row,
        text="Scan SHA-256 Duplicates",
        height=30,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=app._run_duplicate_scan,
    )
    scan_btn.pack(side="left", padx=4)
    attach_tooltip(
        scan_btn,
        "Finds byte-for-byte duplicate files using size + 4KB pre-hash + full SHA-256 verification.",
        p,
    )
    clean_btn = ctk.CTkButton(
        row,
        text="Quarantine Extras",
        height=30,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=app._quarantine_found_duplicates,
    )
    clean_btn.pack(side="left", padx=4)
    attach_tooltip(
        clean_btn,
        "Keeps the original file and moves duplicate copies safely to Quarantine (100% undoable).",
        p,
    )

    if app._last_duplicate_groups:
        total_dup = sum(g.reclaimable_bytes for g in app._last_duplicate_groups)
        ctk.CTkLabel(
            app.mod_body,
            text=f"Found {len(app._last_duplicate_groups)} duplicate group(s) — {format_bytes(total_dup)} reclaimable",
            font=app.fonts["small"],
            text_color=p.accent_jade,
        ).pack(anchor="w", padx=4, pady=(2, 6))
        for g in app._last_duplicate_groups[:15]:
            gcard = ctk.CTkFrame(
                app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=9
            )
            gcard.pack(fill="x", pady=3)
            ctk.CTkLabel(
                gcard,
                text=f"Keep: {g.keep_path}  ({format_bytes(g.file_size_bytes)} each · sha256:{g.sha256[:12]})",
                font=app.fonts["body_bold"],
                anchor="w",
            ).pack(fill="x", padx=12, pady=(8, 2))
            for dp in g.duplicate_paths[:4]:
                ctk.CTkLabel(
                    gcard,
                    text=f"  Duplicate -> {dp}",
                    font=app.fonts["mono_small"],
                    text_color=p.text_secondary,
                    anchor="w",
                ).pack(fill="x", padx=12, pady=(0, 4))
    else:
        ctk.CTkLabel(
            app.mod_body,
            text="Click 'Scan SHA-256 Duplicates' to inspect a folder without modifying protected personal files.",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=4, pady=(2, 10))

    # Folder Bloat Breakdown + Animated Dyson Sunburst Visualizer
    folders = app.bloat_analyzer.analyze_folder_bloat(top_n=6)
    slices = DiskSunburstBuilder.build(folders)
    bloat_hdr = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    bloat_hdr.pack(fill="x", pady=(10, 6))
    ctk.CTkLabel(
        bloat_hdr, text="Dyson Disk Sunburst, SMART Health, AI/Dev Vault & Empty Sweeper", font=app.fonts["body_bold"]
    ).pack(anchor="w", padx=14, pady=(10, 4))

    vis_row = ctk.CTkFrame(bloat_hdr, fg_color="transparent")
    vis_row.pack(fill="x", padx=14, pady=(0, 12))
    sun = DysonSunburstWidget(
        vis_row,
        p,
        slices,
        size=200,
        on_select=lambda sl: app.show_toast(f"{sl.path}: {format_bytes(sl.size_bytes)}"),
    )
    sun.pack(side="left", padx=(0, 14))
    attach_tooltip(sun, "Hover or click any Dyson ring arc to inspect large directory space usage.", p)

    list_col = ctk.CTkFrame(vis_row, fg_color="transparent")
    list_col.pack(side="left", fill="both", expand=True)
    for item in folders:
        brow = ctk.CTkFrame(list_col, fg_color=p.bg_elevated, corner_radius=8)
        brow.pack(fill="x", pady=2)
        ctk.CTkLabel(brow, text=item.path, font=app.fonts["small"]).pack(side="left", padx=10, pady=5)
        ctk.CTkLabel(
            brow,
            text=f"{format_bytes(item.size_bytes)} ({item.file_count} files)",
            font=app.fonts["mono_small"],
            text_color=p.accent_cyan,
        ).pack(side="right", padx=10, pady=5)

    # SMART / NVMe Disk Health
    smart_card = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=10
    )
    smart_card.pack(fill="x", pady=(6, 4))
    ctk.CTkLabel(smart_card, text="SMART / NVMe Wear & Thermal Health", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=14, pady=(8, 4)
    )
    for sh in app.smart_monitor.inspect_disks():
        srow = ctk.CTkFrame(smart_card, fg_color=p.bg_elevated, corner_radius=8)
        srow.pack(fill="x", padx=14, pady=(0, 6))
        make_badge(
            srow,
            sh.status.upper(),
            p.badge_safe_bg if sh.status == "Healthy" else p.badge_warn_bg,
            p.badge_safe_fg if sh.status == "Healthy" else p.badge_warn_fg,
            app.fonts["caption"],
        ).pack(side="left", padx=8, pady=6)
        ctk.CTkLabel(srow, text=sh.summary, font=app.fonts["small"]).pack(side="left", padx=6)

    # Dev & AI Model Vault
    vault_items = app.dev_vault.scan(limit=8)
    if vault_items:
        vcard = ctk.CTkFrame(
            app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=10
        )
        vcard.pack(fill="x", pady=(6, 4))
        ctk.CTkLabel(
            vcard, text="AI Model & Developer Artifact Vault (Ollama / HuggingFace / node_modules / Cargo)", font=app.fonts["body_bold"]
        ).pack(anchor="w", padx=14, pady=(8, 4))
        for va in vault_items:
            vrow = ctk.CTkFrame(vcard, fg_color=p.bg_elevated, corner_radius=8)
            vrow.pack(fill="x", padx=14, pady=(0, 5))
            ctk.CTkLabel(vrow, text=f"{va.name} ({format_bytes(va.size_bytes)} · {va.age_days}d)", font=app.fonts["small"]).pack(
                side="left", padx=10, pady=6
            )
            ctk.CTkLabel(vrow, text=va.path, font=app.fonts["mono_small"], text_color=p.text_muted).pack(
                side="right", padx=10
            )

    # Empty Folders & Dead Symlinks Sweeper
    dead_card = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=10
    )
    dead_card.pack(fill="x", pady=(6, 4))
    dhdr = ctk.CTkFrame(dead_card, fg_color="transparent")
    dhdr.pack(fill="x", padx=14, pady=8)
    ctk.CTkLabel(dhdr, text="Empty Folders & Dangling Symlink Sweeper", font=app.fonts["body_bold"]).pack(
        side="left"
    )
    ctk.CTkButton(
        dhdr,
        text="Scan Empty & Dead Links",
        height=28,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._run_dead_sweep,
    ).pack(side="right")
    if app._last_dead_items:
        ctk.CTkLabel(
            dead_card,
            text=f"Found {len(app._last_dead_items)} empty/dangling items (latest: {app._last_dead_items[0].path})",
            font=app.fonts["small"],
            text_color=p.accent_brass,
        ).pack(anchor="w", padx=14, pady=(0, 8))


    # v2.8.0 Integrated Hygiene: Browser SQLite VACUUM, Similar Images (dHash) & Orphan OS Packages
    hyg = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    hyg.pack(fill="x", pady=(8, 4))
    ctk.CTkLabel(
        hyg,
        text="Browser Database Hygiene, Similar Media (dHash) & Orphan OS Packages",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    h_status = ctk.CTkLabel(
        hyg,
        text="Compact closed browser SQLite databases, detect visually similar photos, or audit orphaned packages.",
        font=app.fonts["small"],
        text_color=p.text_secondary,
        wraplength=app._content_wrap(120),
        justify="left",
    )
    h_status.pack(anchor="w", padx=14, pady=(0, 6))
    h_row = ctk.CTkFrame(hyg, fg_color="transparent")
    h_row.pack(fill="x", padx=14, pady=(0, 10))

    def _run_vacuum() -> None:
        dry = bool(app.dry_run_var.get())
        res = BrowserAndMediaHygiene.vacuum_browser_databases(dry_run=dry)
        cnt = len(res.get("compacted", []))
        reclaimed = format_bytes(int(res.get("reclaimed_bytes", 0) or 0))
        msg = f"Browser DB VACUUM ({'DRY RUN' if dry else 'APPLIED'}): {cnt} DB(s), reclaimed {reclaimed}."
        h_status.configure(text=msg)
        app.show_toast(msg)

    def _run_dhash() -> None:
        target = Path(app._dup_dir_var.get().strip() or str(Path.home() / "Pictures"))
        groups = BrowserAndMediaHygiene.find_similar_images([target], max_hamming_distance=5)
        reclaim = format_bytes(sum(int(g.get("reclaimable_bytes", 0) or 0) for g in groups))
        msg = f"Perceptual dHash scan in {target.name}: {len(groups)} similar-image group(s) (~{reclaim} reclaimable)."
        h_status.configure(text=msg)
        app.show_toast(msg)

    def _run_orphans() -> None:
        res = AutorunsAndGhostAuditor.scan_orphan_packages()
        msg = (
            f"Orphan scan ({res.get('manager', 'none')}): {res.get('orphan_count', 0)} unused package(s). "
            + (f"Cmd: {res.get('cleanup_cmd')}" if res.get("cleanup_cmd") else "")
        )
        h_status.configure(text=msg)
        app.show_toast(msg)

    b_vac = ctk.CTkButton(h_row, text="Compact Browser DBs (VACUUM)", height=28, fg_color=p.bg_elevated, command=_run_vacuum)
    b_vac.pack(side="left", padx=(0, 6))
    attach_tooltip(b_vac, "Safely runs SQLite VACUUM on closed Firefox/Chrome/Brave databases (respects Dry-Run).", p)

    b_dhash = ctk.CTkButton(h_row, text="Find Similar Images (dHash)", height=28, fg_color=p.bg_elevated, command=_run_dhash)
    b_dhash.pack(side="left", padx=4)
    attach_tooltip(b_dhash, "Detects resized or re-compressed near-duplicate photos via 64-bit perceptual dHash.", p)

    b_orph = ctk.CTkButton(h_row, text="Scan Orphan OS Packages", height=28, fg_color=p.bg_elevated, command=_run_orphans)
    b_orph.pack(side="left", padx=4)
    attach_tooltip(b_orph, "Finds orphaned system/Flatpak packages safe to review and prune.", p)
