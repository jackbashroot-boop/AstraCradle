"""Settings, Themes, Permissions, Packaging & Seamless Updater UI page."""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Any

import customtkinter as ctk

from ... import __app_name__, __tagline__
from ...core.advanced_controls import StandaloneBuildRunner
from ...core.i18n import SUPPORTED_LANGUAGES
from ...core.library_reporting import research_status
from ...core.modules import ASTRA_MODULES, INSTALL_BUNDLE_PRESETS, normalize_enabled_modules
from ..widgets import AnimatedGifLabel, InteractiveFluidSolarCanvas, attach_tooltip, make_badge
from .custom_rules_benchmarks import render_benchmarks_section, render_custom_rules_section


def build_settings_page(app: Any) -> None:
    p = app.palette
    for child in app.pages["settings"].winfo_children():
        try:
            child.destroy()
        except Exception:
            pass
    scroll = ctk.CTkScrollableFrame(app.pages["settings"], fg_color="transparent")
    scroll.pack(fill="both", expand=True)

    # Hero Brand Showcase with Animated Dyson Sphere GIF
    about = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    about.pack(fill="x", pady=(0, 10))
    full_gif = app.assets_dir / "astracradle_animated.gif"
    if full_gif.exists():
        app.about_gif = AnimatedGifLabel(about, full_gif, bg=p.bg_card, size=92)
        app.about_gif.pack(side="left", padx=16, pady=12)
    ab_txt = ctk.CTkFrame(about, fg_color="transparent")
    ab_txt.pack(side="left", fill="x", expand=True, pady=12)
    build_info = app.updater.get_local_build_info()
    app.settings_ver_lbl = ctk.CTkLabel(
        ab_txt,
        text=f"{__app_name__} · {build_info['display_version']}",
        font=app.fonts["section"],
    )
    app.settings_ver_lbl.pack(anchor="w")
    cached_gh = getattr(app, "_last_gh_sync_state", None)
    gh_txt = cached_gh[0] if cached_gh else "GitHub Sync: Checking latest pushed version automatically..."
    gh_col = cached_gh[1] if cached_gh else p.accent_cyan
    app.settings_gh_ver_lbl = ctk.CTkLabel(
        ab_txt,
        text=gh_txt,
        font=app.fonts["mono_small"],
        text_color=gh_col,
    )
    app.settings_gh_ver_lbl.pack(anchor="w", pady=(2, 2))
    ctk.CTkLabel(
        ab_txt,
        text=f"{__tagline__} · Workspace: {app.cfg_mgr.base_dir}",
        font=app.fonts["small"],
        text_color=p.text_secondary,
    ).pack(anchor="w")

    # Seamless Auto-Updater & Modular Plugin Registry Card
    upd_card = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    upd_card.pack(fill="x", pady=(0, 10))
    uhdr = ctk.CTkFrame(upd_card, fg_color="transparent")
    uhdr.pack(fill="x", padx=16, pady=(12, 6))
    ctk.CTkLabel(uhdr, text="Seamless Auto-Updater & GitHub Version Sync", font=app.fonts["section"]).pack(
        side="left"
    )
    ctk.CTkButton(
        uhdr,
        text="Install Update Bundle (.zip)...",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app.on_install_update_bundle,
    ).pack(side="right", padx=(6, 0))
    app.upd_btn = ctk.CTkButton(
        uhdr,
        text="Check & Update Now",
        height=28,
        corner_radius=7,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=app.on_check_updates,
    )
    app.upd_btn.pack(side="right")
    ctk.CTkButton(
        uhdr,
        text="View Changelog",
        height=28,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["small"],
        command=app.on_open_changelog,
    ).pack(side="right", padx=(0, 8))

    cached_upd_txt = getattr(app, "_last_upd_status_text", None)
    app.upd_status_lbl = ctk.CTkLabel(
        upd_card,
        text=cached_upd_txt or app.updater.check_for_updates(app.config_obj, check_remote=False).status_message,
        font=app.fonts["small"],
        text_color=p.accent_jade,
        anchor="w",
    )
    app.upd_status_lbl.pack(fill="x", padx=16, pady=(0, 6))

    repo_row = ctk.CTkFrame(upd_card, fg_color="transparent")
    repo_row.pack(fill="x", padx=16, pady=(0, 8))
    ctk.CTkLabel(
        repo_row,
        text="Default GitHub Repo (Checked First, Local Fallback):",
        font=app.fonts["caption"],
        text_color=p.text_secondary,
    ).pack(side="left", padx=(0, 8))
    app.set_update_repo_var = ctk.StringVar(value=app.config_obj.update_repo_url)
    ctk.CTkEntry(
        repo_row,
        textvariable=app.set_update_repo_var,
        height=28,
        font=app.fonts["caption"],
    ).pack(side="left", fill="x", expand=True)

    mem_row = ctk.CTkFrame(upd_card, fg_color=p.bg_elevated, corner_radius=8)
    mem_row.pack(fill="x", padx=16, pady=(0, 8))
    app.machine_mem_lbl = ctk.CTkLabel(
        mem_row,
        text=app._format_install_memory_summary(),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        justify="left",
        wraplength=app._content_wrap(280),
        anchor="w",
    )
    app.machine_mem_lbl.pack(side="left", fill="x", expand=True, padx=10, pady=8)
    ctk.CTkButton(
        mem_row,
        text="Clear Memory",
        width=98,
        height=26,
        fg_color=p.bg_card,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_clear_install_memory,
    ).pack(side="right", padx=(4, 10), pady=6)
    ctk.CTkButton(
        mem_row,
        text="Re-Apply Remembered Steps",
        width=180,
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=app._on_reapply_install_memory,
    ).pack(side="right", padx=4, pady=6)

    prof_row = ctk.CTkFrame(upd_card, fg_color=p.bg_elevated, corner_radius=8)
    prof_row.pack(fill="x", padx=16, pady=(0, 8))
    app.settings_profile_lbl = ctk.CTkLabel(
        prof_row,
        text=app._format_settings_profile_summary(),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        justify="left",
        wraplength=app._content_wrap(280),
        anchor="w",
    )
    app.settings_profile_lbl.pack(side="left", fill="x", expand=True, padx=10, pady=8)
    ctk.CTkButton(
        prof_row,
        text="Scan & Reload Settings",
        width=172,
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=app.on_scan_and_reload_settings_profile,
    ).pack(side="right", padx=10, pady=6)

    for mod in app.updater.list_modules():
        mrow = ctk.CTkFrame(upd_card, fg_color=p.bg_elevated, corner_radius=8)
        mrow.pack(fill="x", padx=16, pady=2)
        make_badge(mrow, mod.kind.upper(), p.bg_card, p.accent_cyan, app.fonts["caption"]).pack(
            side="left", padx=8, pady=5
        )
        ctk.CTkLabel(mrow, text=f"{mod.name} (v{mod.version})", font=app.fonts["small"]).pack(side="left", padx=6)
        ctk.CTkLabel(mrow, text=mod.description, font=app.fonts["caption"], text_color=p.text_muted).pack(
            side="right", padx=10
        )
    ctk.CTkFrame(upd_card, height=10, fg_color="transparent").pack()

    # Packaging & Standalone Installer Pipeline Card
    bld_st = StandaloneBuildRunner.status()
    bld_card = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    app.settings_advanced_cards = [bld_card]
    if not bool(getattr(app.config_obj, "simple_mode", True)):
        bld_card.pack(fill="x", pady=(0, 10))
    bhdr = ctk.CTkFrame(bld_card, fg_color="transparent")
    bhdr.pack(fill="x", padx=16, pady=(12, 6))
    ctk.CTkLabel(bhdr, text="Standalone Binary & OS Installer Pipeline (.exe / .dmg / .AppImage)", font=app.fonts["section"]).pack(
        side="left"
    )
    ctk.CTkButton(
        bhdr,
        text="Regenerate Installer Recipes",
        height=28,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=lambda: app.show_toast(StandaloneBuildRunner.generate_installer_scripts()[1]),
    ).pack(side="right")
    ctk.CTkLabel(
        bld_card,
        text=(
            f"Host OS: {bld_st['os']} · PyInstaller Ready: {'YES' if bld_st['pyinstaller_installed'] else 'Optional (pip install pyinstaller)'} · "
            f"Spec Ready: {'YES' if bld_st['spec_exists'] else 'NO'}\n"
            f"Installer Scripts: {', '.join(bld_st['installer_scripts']) or 'None yet'}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        justify="left",
    ).pack(anchor="w", padx=16, pady=(0, 12))

    # Organized Studio Settings Cards + Comprehensive Setup Bar
    setup_bar = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    setup_bar.pack(fill="x", pady=(0, 10))
    ctk.CTkLabel(
        setup_bar,
        text="Quick Studio Setup & Forensic Diagnostics",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left", padx=16, pady=12)
    ctk.CTkButton(
        setup_bar,
        text="Export Crash & Forensic Log (Paste-Ready)",
        height=30,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=lambda: app.on_export_forensic_crash_log(save_as=False),
    ).pack(side="right", padx=(4, 14), pady=10)
    ctk.CTkButton(
        setup_bar,
        text="Run Modular Setup Wizard",
        height=30,
        corner_radius=7,
        fg_color=p.accent_cyan,
        hover_color=p.accent_cyan_hover,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=lambda: app.open_setup_wizard(first_run=False),
    ).pack(side="right", padx=4, pady=10)
    ctk.CTkButton(
        setup_bar,
        text="Comprehensive Presets",
        height=30,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=app.open_comprehensive_setup,
    ).pack(side="right", padx=4, pady=10)

    app.set_theme_var = tk.StringVar(value=app.config_obj.theme)
    app.set_scale_var = tk.StringVar(value=app.config_obj.ui_scale)
    app.set_lang_var = tk.StringVar(value=app.config_obj.language)
    app.set_motion_style_var = tk.StringVar(
        value=str(getattr(app.config_obj, "motion_style", "Hybrid Solar + Fluid"))
    )
    app.set_animations_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "animations_enabled", True))
    )
    app.set_boot_splash_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "boot_star_gather_splash", True))
    )
    app.set_floating_orb_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "floating_orb_on_minimize", False))
    )
    app.set_hover_icon_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "hover_icon_animation", True))
    )
    app.set_solar_backdrop_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "solar_backdrop_enabled", True))
    )
    app.set_desktop_widget_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "desktop_widget_enabled", False))
    )
    app.set_widget_top_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "desktop_widget_always_on_top", True))
    )
    app.set_widget_mode_var = tk.StringVar(
        value=str(getattr(app.config_obj, "desktop_widget_mode", "Balanced"))
    )
    app.set_reboot_persist_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "reboot_persistence_enabled", False))
    )
    app.set_auto_triggers_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "auto_trigger_rules_enabled", True))
    )
    app.set_crash_rb_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "crash_auto_rollback_on_boot", True))
    )
    app.set_global_hotkeys_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "global_hotkeys_enabled", True))
    )
    app.set_doh_enabled_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "upstream_doh_enabled", True))
    )
    app.set_doh_provider_var = tk.StringVar(
        value=str(getattr(app.config_obj, "upstream_doh_provider", "cloudflare"))
    )
    app.set_simple_mode_var = tk.BooleanVar(value=bool(app.config_obj.simple_mode))
    app.set_os_var = tk.StringVar(value=app.config_obj.os_adapter_override)
    app.set_upd_var = tk.StringVar(value=app.config_obj.auto_update_mode)
    app.set_gh_hourly_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "github_hourly_update_check", True)))
    app.set_q_enabled = tk.BooleanVar(value=app.config_obj.quarantine_enabled)
    app.set_self_heal = tk.BooleanVar(value=app.config_obj.auto_self_heal)
    app.set_low_power = tk.BooleanVar(value=app.config_obj.low_power_ui_mode)
    app.set_tray_icon_var = tk.BooleanVar(value=app.config_obj.show_tray_icon)
    app.set_tray_var = tk.BooleanVar(value=app.config_obj.minimize_to_tray)
    app.set_start_min_var = tk.BooleanVar(value=app.config_obj.start_minimized)
    app.set_login_var = tk.BooleanVar(value=app.config_obj.launch_at_login)
    app.set_ram_guard_var = tk.BooleanVar(value=app.config_obj.ram_guard_enabled)
    app.set_sched_var = tk.BooleanVar(value=app.config_obj.background_schedule_enabled)
    app.set_privacy_var = tk.BooleanVar(value=app.config_obj.consent_privacy_scan)
    app.set_quiet = tk.BooleanVar(value=app.config_obj.quiet_hours_enabled)
    app.set_auto_shield_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "astrashield_auto_start", True)))
    app.set_tv_failsafe_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "astrashield_tv_auto_failsafe", True)))
    app.set_bt_battery_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "bluetooth_battery_monitor_enabled", True))
    )
    app.set_wifi_auto_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "wifi_auto_optimize", True)))
    app.set_confirm_prompts_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "confirm_important_prompts", True)))
    app.set_badusb_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "badusb_guard_enabled", True)))
    app.set_probalance_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "probalance_enabled", False)))

    def _make_section_card(title: str, accent: str, subtitle: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
        )
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=title, font=app.fonts["section"], text_color=accent).pack(
            anchor="w", padx=16, pady=(12, 2)
        )
        ctk.CTkLabel(card, text=subtitle, font=app.fonts["small"], text_color=p.text_muted).pack(
            anchor="w", padx=16, pady=(0, 8)
        )
        grid_f = ctk.CTkFrame(card, fg_color="transparent")
        grid_f.pack(fill="x", padx=8, pady=(0, 10))
        grid_f.grid_columnconfigure(1, weight=1)
        return grid_f

    def _populate_rows(grid_f: ctk.CTkFrame, rows_spec: list[tuple[str, object, str]]) -> None:
        for r_idx, (label, widget, tip_text) in enumerate(rows_spec):
            lbl_w = ctk.CTkLabel(grid_f, text=label, font=app.fonts["body"], anchor="w")
            lbl_w.grid(row=r_idx, column=0, sticky="w", padx=10, pady=5)
            widget.grid(row=r_idx, column=1, sticky="w", padx=12, pady=5)
            attach_tooltip(widget, tip_text, p)
            attach_tooltip(lbl_w, tip_text, p)

    # Card 0: Modular Features & Setup Wizard
    mod_card = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    mod_card.pack(fill="x", pady=(0, 10))
    mod_hdr = ctk.CTkFrame(mod_card, fg_color="transparent")
    mod_hdr.pack(fill="x", padx=16, pady=(12, 4))
    ctk.CTkLabel(
        mod_hdr,
        text="0. Modular Features & Install Bundle",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")
    app.set_bundle_preset_var = tk.StringVar(
        value=str(getattr(app.config_obj, "install_bundle_preset", "Full Suite (Everything)"))
    )
    ctk.CTkOptionMenu(
        mod_hdr,
        values=list(INSTALL_BUNDLE_PRESETS.keys()),
        variable=app.set_bundle_preset_var,
        command=app._on_apply_bundle_preset_from_settings,
        width=230,
    ).pack(side="right")
    ctk.CTkLabel(
        mod_card,
        text=(
            "Enable or disable individual AstraCradle modules. Disabled modules are hidden from the sidebar "
            "and their background watchers stay completely off."
        ),
        font=app.fonts["small"],
        text_color=p.text_muted,
        wraplength=760,
        justify="left",
    ).pack(anchor="w", padx=16, pady=(0, 8))

    active_mod_set = set(normalize_enabled_modules(getattr(app.config_obj, "enabled_modules", None)))
    app.set_module_vars: dict[str, tk.BooleanVar] = {}
    mod_grid = ctk.CTkFrame(mod_card, fg_color="transparent")
    mod_grid.pack(fill="x", padx=12, pady=(0, 8))
    mod_grid.grid_columnconfigure((0, 1), weight=1)
    for idx, spec in enumerate(ASTRA_MODULES):
        var = tk.BooleanVar(value=(True if spec.locked else (spec.module_id in active_mod_set)))
        app.set_module_vars[spec.module_id] = var
        cb = ctk.CTkCheckBox(
            mod_grid,
            text=f"{spec.name} ({spec.footprint_label})",
            variable=var,
            font=app.fonts["small"],
            text_color=p.text_primary,
        )
        if spec.locked:
            cb.configure(state="disabled")
        cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=8, pady=4)
        attach_tooltip(cb, spec.summary, p)

    mod_btns = ctk.CTkFrame(mod_card, fg_color="transparent")
    mod_btns.pack(fill="x", padx=16, pady=(2, 12))
    ctk.CTkButton(
        mod_btns,
        text="Apply Module Selection",
        height=30,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["body_bold"],
        command=app._on_apply_settings_modules,
    ).pack(side="left", padx=(0, 8))
    ctk.CTkButton(
        mod_btns,
        text="Launch Step-by-Step Setup Wizard...",
        height=30,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["small"],
        command=lambda: app.open_setup_wizard(first_run=False),
    ).pack(side="left")

    # Card 1: Interface & Accessibility
    sec_ui = _make_section_card(
        "1. Interface, Theme & Accessibility",
        p.accent_cyan,
        "Customize visual clarity, monitor scaling from laptop to 4K, language, and Simple/Advanced workspace.",
    )
    _populate_rows(
        sec_ui,
        [
            (
                "Simple Mode (Beginner-Friendly)",
                ctk.CTkSwitch(sec_ui, text="Hide advanced power-user studios & knobs", variable=app.set_simple_mode_var),
                "Recommended for everyday users: hides complex expert tabs and keeps 1-click safe fixes front and center.",
            ),
            (
                "Visual Theme Scheme",
                ctk.CTkOptionMenu(sec_ui, values=["Obsidian Horology", "Atelier Alabaster", "High Contrast"], variable=app.set_theme_var),
                "Choose Dark Titanium, Light Studio, or WCAG High Contrast mode.",
            ),
            (
                "UI Scale Factor",
                ctk.CTkOptionMenu(
                    sec_ui,
                    values=["Auto (Monitor)", "90%", "100%", "110%", "125%", "150%", "175%"],
                    variable=app.set_scale_var,
                ),
                "Scale interface fonts & widget spacing from laptop screens up to 4K monitors.",
            ),
            (
                "Interface Language",
                ctk.CTkOptionMenu(sec_ui, values=list(SUPPORTED_LANGUAGES.keys()), variable=app.set_lang_var),
                "Switch localized interface labels (en = English, es = Español, fr = Français).",
            ),
            (
                "Interactive Motion & Hero Design",
                ctk.CTkOptionMenu(sec_ui, values=list(InteractiveFluidSolarCanvas.MODES), variable=app.set_motion_style_var),
                "Choose Solar System Orrery, Black & White-inspired mouse Fluid Particle Crest, Hybrid, or Reduced Motion.",
            ),
            (
                "Smooth Category & Chart Animations",
                ctk.CTkSwitch(sec_ui, text="Enable smooth 30 FPS category emblems & wave motion", variable=app.set_animations_var),
                "Toggles per-category topbar animations, wave chart ripples, and dashboard fluid physics.",
            ),
            (
                "Boot-Up Star-Gather Splash (Option A)",
                ctk.CTkSwitch(sec_ui, text="Swirl luminous stars into Dyson Crest on launch", variable=app.set_boot_splash_var),
                "Plays the Black & White-inspired Dyson Star-Gather particle animation at boot.",
            ),
            (
                "Floating Mini-Orb When Minimized (Off by Default)",
                ctk.CTkSwitch(
                    sec_ui,
                    text="Show optional floating Mini-Orb shortcut when minimized to tray",
                    variable=app.set_floating_orb_var,
                    command=app._on_toggle_floating_orb_setting,
                ),
                "Optional circular desktop shortcut that floats when AstraCradle is minimized (default is OFF).",
            ),
            (
                "Taskbar / Tray Hover GIF Animation",
                ctk.CTkSwitch(sec_ui, text="Animate live window & tray icon smoothly on hover", variable=app.set_hover_icon_var),
                "Cycles animated Solar-Orrery frames in the taskbar & tray icon while hovering or active.",
            ),
            (
                "Moving Solar System Backdrop",
                ctk.CTkSwitch(sec_ui, text="Drift subtle planetary orbits & parallax stars behind workspace", variable=app.set_solar_backdrop_var),
                "Adds a calm dark-mode Solar System starfield that responds with glass parallax when moving the window.",
            ),
            (
                "Cross-OS Desktop Telemetry Widget",
                ctk.CTkSwitch(
                    sec_ui,
                    text="Show floating desktop widget (Linux, Windows & macOS)",
                    variable=app.set_desktop_widget_var,
                    command=app._on_toggle_desktop_widget_setting,
                ),
                "Toggle the floating desktop telemetry widget on or off (off by default). Remembers position across reboots.",
            ),
            (
                "Desktop Widget Always on Top",
                ctk.CTkSwitch(sec_ui, text="Pin desktop widget above other windows", variable=app.set_widget_top_var),
                "Keeps the floating desktop widget pinned above other apps across Linux, Windows, and macOS.",
            ),
            (
                "Desktop Widget Skin / Mode",
                ctk.CTkOptionMenu(sec_ui, values=["Balanced", "Gaming", "Network", "Minimal"], variable=app.set_widget_mode_var),
                "Choose Balanced telemetry, Gaming (GPU Temp + CPU), Network (RX/TX + Shield Blocked), or Minimal Equilibrium.",
            ),
        ],
    )

    # Card 2: AstraShield, Smart TV Failsafe & Hardware Security
    sec_shield = _make_section_card(
        "2. AstraShield, Smart TV Failsafe & Hardware Guard",
        p.accent_jade,
        "Keep host/TV ad-blocking active automatically, protect TVs with automatic DNS reset, and guard against BadUSB.",
    )
    _populate_rows(
        sec_shield,
        [
            (
                "Auto-Start AstraShield Sinkhole",
                ctk.CTkSwitch(sec_shield, text="Start host/LAN sinkhole automatically at launch", variable=app.set_auto_shield_var),
                "Automatically activates your saved AstraShield sinkhole & watchdog whenever AstraCradle starts.",
            ),
            (
                "Encrypted Upstream DNS (DoH)",
                ctk.CTkSwitch(sec_shield, text="Encrypt upstream DNS lookups over HTTPS (RFC 8484)", variable=app.set_doh_enabled_var),
                "Protects DNS queries from ISP snooping via Cloudflare/Quad9/Google DoH with automatic UDP fallback.",
            ),
            (
                "DoH Upstream Provider",
                ctk.CTkOptionMenu(sec_shield, values=["cloudflare", "quad9", "google"], variable=app.set_doh_provider_var),
                "Choose encrypted DNS-over-HTTPS resolver when AstraShield forwards allowed domains.",
            ),
            (
                "TV Failsafe Auto-Reset",
                ctk.CTkSwitch(sec_shield, text="Reset TV DNS/rules if AstraCradle fails or closes", variable=app.set_tv_failsafe_var),
                "Automatically reverts connected Smart TV overrides back to stock router/DHCP DNS if sinkhole stops.",
            ),
            (
                "Bluetooth Battery Alerts (<20%)",
                ctk.CTkSwitch(sec_shield, text="Track Bluetooth devices & send important alert below 20%", variable=app.set_bt_battery_var),
                "Monitors connected/paired Bluetooth headphones, controllers & remotes and sends an important alert below 20%.",
            ),
            (
                "Wi-Fi Best-Channel Auto-Optimizer",
                ctk.CTkSwitch(sec_shield, text="Auto-pick cleanest Wi-Fi channel/BSSID on connect & periodically", variable=app.set_wifi_auto_var),
                "Monitors 2.4/5/6 GHz congestion on connect and periodically for CachyOS/Fish & Linux Wi-Fi.",
            ),
            (
                "BadUSB Hardware Guard",
                ctk.CTkSwitch(sec_shield, text="Block/quarantine spoofed HID keyboard USB devices", variable=app.set_badusb_var),
                "Inspects every plugged-in USB device for hidden BadUSB / HID injection risks.",
            ),
            (
                "OS Adapter Mode",
                ctk.CTkOptionMenu(sec_shield, values=["auto", "Linux", "Darwin", "Windows"], variable=app.set_os_var),
                "Auto-detect host OS or simulate another OS playbook adapter.",
            ),
            (
                "Auto-Update Policy",
                ctk.CTkOptionMenu(sec_shield, values=["silent_auto", "notify", "manual"], variable=app.set_upd_var),
                "Controls whether SHA-256 + Ed25519 verified updates apply automatically.",
            ),
            (
                "Hourly GitHub Update Check",
                ctk.CTkSwitch(sec_shield, text="Check GitHub every hour & ask to update if out of date", variable=app.set_gh_hourly_var),
                "Automatically checks your GitHub repo once per hour in the background and prompts you to update when a newer commit or release is live.",
            ),
        ],
    )

    # Card 3: Automation, System Tray & Power Efficiency
    sec_auto = _make_section_card(
        "3. Automation, Tray & Power Tuning",
        p.accent_brass,
        "Configure background RAM protection, ProBalance CPU smoothing, login autostart, and bottom-right tray behavior.",
    )
    sched_status = app.scheduler.schedule_status()
    sched_btn = ctk.CTkButton(
        sec_auto,
        text=("Remove Background Schedule" if sched_status.installed else "Install Background Schedule"),
        height=28,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        command=app.on_toggle_background_schedule,
    )
    app.sched_btn = sched_btn
    rb_installed, rb_target = app.lifecycle.reboot_persistence_status()
    app.reboot_persist_btn = ctk.CTkButton(
        sec_auto,
        text=("Remove Root Reboot Service" if rb_installed else "Setup Root Reboot Persistence (Sudo / Admin)"),
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        hover_color=p.accent_cyan_hover,
        font=app.fonts["body_bold"],
        command=app.on_setup_reboot_persistence,
    )
    _populate_rows(
        sec_auto,
        [
            (
                "Smart RAM Pressure Guard (>85%)",
                ctk.CTkSwitch(sec_auto, text="Auto-trim standby RAM under pressure", variable=app.set_ram_guard_var),
                "Automatically performs a safe working-set/standby RAM trim whenever RAM usage exceeds 85%.",
            ),
            (
                "ProBalance CPU Background Guard",
                ctk.CTkSwitch(sec_auto, text="Gently deprioritize runaway background hogs", variable=app.set_probalance_var),
                "Keeps foreground apps and games responsive by restraining CPU-heavy background spikes.",
            ),
            (
                "Bottom-Right System Tray Icon",
                ctk.CTkSwitch(sec_auto, text="Show live icon in bottom-right tray / menu bar", variable=app.set_tray_icon_var),
                "Displays AstraCradle's icon in the bottom-right notification tray (Windows/Linux) or menu bar (macOS).",
            ),
            (
                "Minimize to System Tray (Hide from Taskbar)",
                ctk.CTkSwitch(sec_auto, text="Minimize & close into tray instead of taskbar", variable=app.set_tray_var),
                "When ON, minimizing or closing hides AstraCradle into the bottom-right tray icon instead of keeping it in the taskbar.",
            ),
            (
                "Start Minimized to Tray",
                ctk.CTkSwitch(sec_auto, text="Open straight into bottom-right tray", variable=app.set_start_min_var),
                "Starts AstraCradle quietly in the bottom-right system tray without popping up the main window.",
            ),
            (
                "Launch AstraCradle at OS Login",
                ctk.CTkSwitch(sec_auto, text="Auto-start when computer turns on", variable=app.set_login_var),
                "Registers (or cleanly removes) AstraCradle in your OS login autostart folder.",
            ),
            (
                "Low-Power UI Mode",
                ctk.CTkSwitch(sec_auto, text="Reduce telemetry polling cadence", variable=app.set_low_power),
                "Slows sensor refresh rate to save battery on laptops.",
            ),
            (
                "Quiet Hours Guard",
                ctk.CTkSwitch(sec_auto, text="Suppress non-critical auto tasks", variable=app.set_quiet),
                "Pause background automation during your Quiet Hours window.",
            ),
            (
                "Background Equilibrium Schedule Toggle",
                ctk.CTkSwitch(sec_auto, text="Persist periodic background self-checks across reboots", variable=app.set_sched_var),
                "Keeps periodic systemd --user / launchd / Task Scheduler equilibrium checks active across reboots.",
            ),
            (
                f"Native Background Schedule ({sched_status.mechanism})",
                sched_btn,
                f"Current status: {sched_status.details} ({sched_status.target_path}).",
            ),
            (
                "Survive Reboot (Root / Sudo Boot Persistence)",
                ctk.CTkSwitch(sec_auto, text="Re-apply AstraShield, Wi-Fi & active Scripts on every boot", variable=app.set_reboot_persist_var),
                f"Installs OS boot unit ({rb_target}) using your sudo/admin password so all enabled toggles survive rebooting.",
            ),
            (
                "Automated Reboot Service Setup",
                app.reboot_persist_btn,
                "Prompts for your root/sudo password (or Windows UAC) to install/remove the automated boot persistence service.",
            ),
            (
                "Smart Rule-Based Auto-Triggers",
                ctk.CTkSwitch(sec_auto, text="Auto-react to high temps, Wi-Fi congestion & low battery", variable=app.set_auto_triggers_var),
                "Automatically switches to Battery Endurance below 25% battery and alerts/mitigates high GPU temps or congested Wi-Fi.",
            ),
            (
                "Crash-Safe Boot Auto-Rollback",
                ctk.CTkSwitch(sec_auto, text="Auto-revert last boot tweak if crash detected", variable=app.set_crash_rb_var),
                "If a boot-applied tweak causes an unclean shutdown, automatically rolls back the latest RollbackVault entry on startup.",
            ),
            (
                "System-Wide Global Hotkeys",
                ctk.CTkSwitch(sec_auto, text="Enable Ctrl+Alt+A/S/W & Ctrl+Shift+B globally", variable=app.set_global_hotkeys_var),
                "Summon the Desktop Widget, toggle AstraShield, or run Fix Everything Safe even while inside full-screen apps.",
            ),
        ],
    )

    # Card 4: Safety Vault, Self-Heal & Privacy Consent
    sec_safe = _make_section_card(
        "4. Quarantine Vault, Self-Heal & Privacy Consent",
        p.accent_cyan,
        "Control reversible soft-delete storage caps, automatic 7-invariant self-healing, and browser cache consent.",
    )
    app.set_q_days = ctk.CTkEntry(sec_safe, width=100)
    app.set_q_days.insert(0, str(app.config_obj.quarantine_retention_days))
    app.set_q_max = ctk.CTkEntry(sec_safe, width=100)
    app.set_q_max.insert(0, str(app.config_obj.quarantine_max_mb))
    app.set_disk_floor = ctk.CTkEntry(sec_safe, width=100)
    app.set_disk_floor.insert(0, str(app.config_obj.disk_safety_floor_percent))
    _populate_rows(
        sec_safe,
        [
            (
                "Enable Reversible Quarantine Vault",
                ctk.CTkSwitch(sec_safe, text="Soft-move instead of delete", variable=app.set_q_enabled),
                "Keep cleaned items recoverable inside ~/.astracradle/quarantine.",
            ),
            (
                "Silent Self-Heal & Forensic Audit",
                ctk.CTkSwitch(sec_safe, text="Automatically verify & repair state", variable=app.set_self_heal),
                "Self-check 7 state/journal invariants on launch and periodically.",
            ),
            (
                "Consent: Privacy Cache Scan",
                ctk.CTkSwitch(sec_safe, text="Allow non-credential browser cache scan", variable=app.set_privacy_var),
                "Scans browser caches while strictly preserving passwords, bookmarks, and login cookies.",
            ),
            (
                "Yes/No Prompts for Important Changes",
                ctk.CTkSwitch(sec_safe, text="Ask 1-click Yes/No before applying major changes", variable=app.set_confirm_prompts_var),
                "Shows a clear Yes/No prompt for recommended Wi-Fi channels, hosts edits, and system fixes.",
            ),
            (
                "Quarantine Retention (Days)",
                app.set_q_days,
                "Days to retain quarantined files before automatic expiration sweep.",
            ),
            (
                "Quarantine Size Cap (MB)",
                app.set_q_max,
                "Maximum disk space allowed for Quarantine Vault backups.",
            ),
            (
                "System Disk Safety Floor (% Free)",
                app.set_disk_floor,
                "Alert threshold when free disk space drops below this percentage.",
            ),
        ],
    )

    # Card 5: Astra Agent Skill & Knowledge Library (1 GB – 200 GB)
    sec_lib = _make_section_card(
        "5. Astra Agent Skill & Knowledge Library (1 GB – 200 GB)",
        p.accent_jade,
        "Cleanup is unavailable and the storage target is not enforced; actual disk usage may exceed the indexed document total.",
    )
    cur_lib_gb = max(1, min(200, int(getattr(app.config_obj, "hermes_library_max_gb", 10) or 10)))
    app.set_hermes_lib_gb_var = tk.IntVar(value=cur_lib_gb)
    app.set_hermes_lib_prefetch_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "hermes_library_auto_prefetch", True))
    )
    app.set_hermes_lib_prune_var = tk.BooleanVar(
        value=bool(getattr(app.config_obj, "hermes_library_auto_prune", True))
    )
    lib_stats = app.hermes_mgr.get_library_stats(app.config_obj)
    lib_slider_box = ctk.CTkFrame(sec_lib, fg_color="transparent")
    lib_val_lbl = ctk.CTkLabel(
        lib_slider_box,
        text=f"{cur_lib_gb} GB target, not enforced (Indexed: {lib_stats['total_mb']} MB · {lib_stats['skills_count']} Skills · {lib_stats['total_items']} Ref Items)",
        font=app.fonts["small_bold"],
        text_color=p.accent_cyan,
    )

    def _on_lib_slider(val: float) -> None:
        gb = max(1, min(200, int(round(val))))
        app.set_hermes_lib_gb_var.set(gb)
        lib_val_lbl.configure(
            text=f"{gb} GB target, not enforced (Indexed: {lib_stats['total_mb']} MB · {lib_stats['skills_count']} Skills · {lib_stats['total_items']} Ref Items)"
        )

    lib_slider = ctk.CTkSlider(
        lib_slider_box,
        from_=1,
        to=200,
        number_of_steps=199,
        width=260,
        command=_on_lib_slider,
    )
    lib_slider.set(cur_lib_gb)
    lib_slider.pack(side="left", padx=(0, 10))
    lib_val_lbl.pack(side="left")

    lib_actions_box = ctk.CTkFrame(sec_lib, fg_color="transparent")

    def _settings_refresh_lib() -> None:
        app.show_toast("Downloading fresh reference topics into Knowledge Library...")

        def _rw() -> None:
            try:
                res = app.hermes_mgr.prefetch_library_topics(app.config_obj)
            except Exception:
                res = None
            message, important = research_status(res)
            app.after(0, lambda: (app.show_toast(message, important=important), app._build_settings_page()))

        threading.Thread(target=_rw, daemon=True).start()

    def _settings_prune_lib() -> None:
        pr = app.hermes_mgr.prune_library(app.config_obj, aggressive=True)
        app.show_toast(f"Pruned {pr.get('removed', 0)} item(s)." if pr.get('ok') else "Library cleanup is unavailable.")
        app._build_settings_page()

    ctk.CTkButton(lib_actions_box, text="Update Library Now", height=28, width=155, fg_color=p.accent_cyan, text_color="#071217", font=app.fonts["small_bold"], command=_settings_refresh_lib).pack(side="left", padx=(0, 8))
    ctk.CTkButton(lib_actions_box, text="Prune Old / Incorrect", height=28, width=165, fg_color=p.bg_elevated, font=app.fonts["small"], command=_settings_prune_lib).pack(side="left")

    _populate_rows(
        sec_lib,
        [
            (
                "Library size target (not enforced)",
                lib_slider_box,
                "This target is not enforced; cleanup is unavailable and stored files can grow without limit.",
            ),
            (
                "Auto-Download Useful References",
                ctk.CTkSwitch(sec_lib, text="Download & cache relevant web docs automatically", variable=app.set_hermes_lib_prefetch_var),
                "Quietly caches verified OS/GPU/Python/AstraCradle findings from web search into the local library.",
            ),
            (
                "Auto-Prune Old / Unused / Wrong Data",
                ctk.CTkSwitch(sec_lib, text="Auto-prune unavailable", variable=app.set_hermes_lib_prune_var, state="disabled"),
                "Cleanup is disabled; the library size target is not enforced.",
            ),
            (
                "Library Maintenance",
                lib_actions_box,
                "Refresh common topics from the web. Pruning is unavailable.",
            ),
        ],
    )

    prot_card = ctk.CTkFrame(
        scroll, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    prot_card.pack(fill="x", pady=(0, 10))
    ctk.CTkLabel(prot_card, text="Protected Process Allow-List (comma-separated)", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=16, pady=(10, 4)
    )
    app.set_proc_box = ctk.CTkTextbox(prot_card, height=58, font=app.fonts["mono_small"])
    app.set_proc_box.insert("1.0", ", ".join(app.config_obj.excluded_processes))
    app.set_proc_box.pack(fill="x", padx=16, pady=(0, 8))

    ctk.CTkLabel(prot_card, text="Custom Protected Folders (one per line)", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=16, pady=(4, 4)
    )
    app.set_paths_box = ctk.CTkTextbox(prot_card, height=54, font=app.fonts["mono_small"])
    app.set_paths_box.insert("1.0", "\n".join(app.config_obj.custom_protected_paths))
    app.set_paths_box.pack(fill="x", padx=16, pady=(0, 12))

    render_custom_rules_section(app, scroll)
    render_benchmarks_section(app, scroll)

    act_bar = ctk.CTkFrame(scroll, fg_color="transparent")
    act_bar.pack(fill="x", pady=(0, 14))
    ctk.CTkButton(
        act_bar,
        text="Save & Apply Settings",
        height=34,
        corner_radius=8,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["body_bold"],
        command=app.on_save_settings,
    ).pack(side="left", padx=(0, 8))
    ctk.CTkButton(
        act_bar,
        text="Export Config JSON",
        height=34,
        corner_radius=8,
        fg_color=p.bg_elevated,
        font=app.fonts["body"],
        command=app.on_export_config,
    ).pack(side="left", padx=4)
    ctk.CTkButton(
        act_bar,
        text="Export Portable Profile",
        height=34,
        corner_radius=8,
        fg_color=p.bg_elevated,
        font=app.fonts["body"],
        command=app._on_export_portable_profile,
    ).pack(side="left", padx=4)
    ctk.CTkButton(
        act_bar,
        text="Import Portable Profile",
        height=34,
        corner_radius=8,
        fg_color=p.bg_elevated,
        font=app.fonts["body"],
        command=app._on_import_portable_profile,
    ).pack(side="left", padx=4)
    ctk.CTkButton(
        act_bar,
        text="Create Desktop Shortcut",
        height=34,
        corner_radius=8,
        fg_color=p.bg_elevated,
        font=app.fonts["body"],
        command=app.on_create_shortcuts,
    ).pack(side="left", padx=4)
    ctk.CTkButton(
        act_bar,
        text="Uninstall AstraCradle...",
        height=34,
        corner_radius=8,
        fg_color=p.badge_crit_bg,
        hover_color=p.accent_coral,
        text_color=p.badge_crit_fg,
        font=app.fonts["body_bold"],
        command=app.open_uninstall_wizard,
    ).pack(side="right", padx=4)

# ------------------------------------------------------------------
# Async Telemetry, Actions & Events
# ------------------------------------------------------------------
