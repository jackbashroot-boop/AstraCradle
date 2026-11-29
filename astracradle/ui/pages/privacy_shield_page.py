"""AstraShield DNS Sinkhole, Client Policies, Encrypted DNS & Privacy Sweeper UI page."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ...core.telemetry import format_bytes
from ..widgets import attach_tooltip, make_badge


def render_privacy_shield_module(app: Any) -> None:
    p = app.palette
    # 0. AstraShield: Pi-hole-Style Local Ad / Tracker / Telemetry Blocker
    shield_st = app.adblock_shield.status()
    ab_card = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    ab_card.pack(fill="x", pady=(0, 8))
    abh = ctk.CTkFrame(ab_card, fg_color="transparent")
    abh.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        abh,
        text="AstraShield — Local Pi-hole-Style Ad, Tracker & Telemetry Blocker",
        font=app.fonts["section"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    hosts_sw_var = tk.BooleanVar(value=shield_st.hosts_active)
    ctk.CTkSwitch(
        abh,
        text="System Hosts Sinkhole",
        variable=hosts_sw_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_astrashield_hosts(bool(hosts_sw_var.get())),
    ).pack(side="right", padx=(8, 0))

    dns_sw_var = tk.BooleanVar(value=shield_st.dns_server_running)
    ctk.CTkSwitch(
        abh,
        text=f"Local DNS ({app.config_obj.astrashield_dns_port})",
        variable=dns_sw_var,
        font=app.fonts["caption"],
        progress_color=p.accent_cyan,
        command=lambda: app._on_toggle_astrashield_dns(bool(dns_sw_var.get())),
    ).pack(side="right", padx=8)

    if yt_row := getattr(app, "_last_yt_row_ref", None):
        pass
    ctrl_row = ctk.CTkFrame(ab_card, fg_color="transparent")
    ctrl_row.pack(fill="x", padx=14, pady=(0, 8))
    auto_sw_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "astrashield_auto_start", True)))
    ctk.CTkSwitch(
        ctrl_row,
        text="Auto-Start Sinkhole on Startup",
        variable=auto_sw_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_astrashield_autostart(bool(auto_sw_var.get())),
    ).pack(side="left", padx=(0, 10))
    fs_sw_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "astrashield_tv_auto_failsafe", True)))
    ctk.CTkSwitch(
        ctrl_row,
        text="TV Failsafe Auto-Reset",
        variable=fs_sw_var,
        font=app.fonts["caption"],
        progress_color=p.accent_brass,
        command=lambda: app._on_toggle_tv_failsafe(bool(fs_sw_var.get())),
    ).pack(side="left")
    ctk.CTkButton(
        ctrl_row,
        text="Setup Sinkhole & Restart Program",
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=app.on_setup_and_restart_astrashield,
    ).pack(side="right")

    ctk.CTkLabel(
        ab_card,
        text=(
            f"Domains Blocked: {shield_st.blocked_domain_count:,} (Pi-hole Feed Cache: {shield_st.pihole_cached_count:,}) · "
            f"Queries: {shield_st.total_queries} · Blocked: {shield_st.blocked_queries} ({shield_st.blocked_percent:.1f}%) · "
            f"DNS: {shield_st.dns_listen_addr} · Hosts Active: {'YES' if shield_st.hosts_active else 'NO'}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.accent_jade if (shield_st.hosts_active or shield_st.dns_server_running) else p.text_secondary,
    ).pack(anchor="w", padx=14, pady=(0, 6))

    cat_row = ctk.CTkFrame(ab_card, fg_color="transparent")
    cat_row.pack(fill="x", padx=14, pady=(0, 6))
    ctk.CTkLabel(cat_row, text="Filter Lists:", font=app.fonts["caption"], text_color=p.text_muted).pack(side="left", padx=(0, 8))
    rules_data = app.adblock_shield.load_rules()
    active_cats = set(rules_data.get("categories", []))
    for cname, clabel in [
        ("ads", "Ads"),
        ("youtube_ads", "YouTube Ad Endpoints"),
        ("trackers", "Trackers"),
        ("telemetry", "Telemetry"),
        ("malware", "Malware"),
    ]:
        cvar = tk.BooleanVar(value=cname in active_cats)

        def _toggle_cat(cat_id=cname, var=cvar) -> None:
            rd = app.adblock_shield.load_rules()
            cats = set(rd.get("categories", []))
            if var.get():
                cats.add(cat_id)
            else:
                cats.discard(cat_id)
            rd["categories"] = sorted(cats)
            app.adblock_shield.save_rules(rd)
            app.config_obj.astrashield_categories = rd["categories"]
            app.cfg_mgr.save(app.config_obj)
            app._render_modules()

        ctk.CTkCheckBox(cat_row, text=clabel, variable=cvar, font=app.fonts["caption"], command=_toggle_cat).pack(
            side="left", padx=6
        )

    yt_row = ctk.CTkFrame(ab_card, fg_color="transparent")
    yt_row.pack(fill="x", padx=14, pady=(0, 6))
    yt_safe_var = tk.BooleanVar(value=bool(rules_data.get("youtube_safe_prune", True)))
    ctk.CTkSwitch(
        yt_row,
        text="YouTube Safe Ad-Prune (Never Breaks googlevideo Playback)",
        variable=yt_safe_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_youtube_safe_prune(bool(yt_safe_var.get())),
    ).pack(side="left")
    ctk.CTkButton(
        yt_row,
        text="Sync Standard Pi-hole Lists",
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=app._on_sync_pihole_lists,
    ).pack(side="right", padx=(6, 0))
    ctk.CTkButton(
        yt_row,
        text="Export YouTube Browser Ad-Pruner (.user.js)",
        height=26,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=app._on_export_youtube_adprune,
    ).pack(side="right", padx=4)

    browsers = app.adblock_shield.detect_installed_browsers()
    if browsers:
        b_summary = ", ".join(
            f"{b['name']} ({'uBlock OK' if b['has_ublock'] else 'no uBlock detected'})" for b in browsers[:5]
        )
        ctk.CTkLabel(
            ab_card,
            text=f"Detected Browsers: {b_summary}",
            font=app.fonts["caption"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=14, pady=(0, 6))

    dom_row = ctk.CTkFrame(ab_card, fg_color="transparent")
    dom_row.pack(fill="x", padx=14, pady=(0, 10))
    dom_ent = ctk.CTkEntry(dom_row, placeholder_text="Domain (e.g. doubleclick.net or trusted-site.com)", width=300)
    dom_ent.pack(side="left", padx=(0, 6))
    ctk.CTkButton(
        dom_row,
        text="Test Lookup",
        height=26,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=lambda: (
            app.show_toast(app.adblock_shield.test_query_domain(dom_ent.get() or "ads.doubleclick.net")[1]),
            app._render_modules(),
        ),
    ).pack(side="left", padx=3)
    ctk.CTkButton(
        dom_row,
        text="+ Block Domain",
        height=26,
        fg_color=p.badge_crit_bg,
        text_color=p.badge_crit_fg,
        font=app.fonts["caption"],
        command=lambda: (
            app.show_toast(app.adblock_shield.add_custom_domain(dom_ent.get(), allow=False)[1]),
            app._render_modules(),
        ),
    ).pack(side="left", padx=3)
    ctk.CTkButton(
        dom_row,
        text="+ Allowlist",
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=lambda: (
            app.show_toast(app.adblock_shield.add_custom_domain(dom_ent.get(), allow=True)[1]),
            app._render_modules(),
        ),
    ).pack(side="left", padx=3)

    # Live AstraShield Query Feed with 1-Click Allowlist
    qfeed = app.adblock_shield.recent_query_feed(limit=8)
    qbox = ctk.CTkFrame(ab_card, fg_color=p.bg_elevated, corner_radius=8)
    qbox.pack(fill="x", padx=14, pady=(0, 10))
    ctk.CTkLabel(
        qbox,
        text=f"Live DNS Query Feed ({len(qfeed)} recent)",
        font=app.fonts["caption"],
        text_color=p.accent_cyan,
    ).pack(anchor="w", padx=10, pady=(6, 2))
    if not qfeed:
        ctk.CTkLabel(
            qbox,
            text="No DNS queries captured yet — start Local DNS Sinkhole or test a domain above.",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=10, pady=(0, 6))
    else:
        for qev in qfeed[:6]:
            qrow = ctk.CTkFrame(qbox, fg_color="transparent")
            qrow.pack(fill="x", padx=10, pady=1)
            col_q = p.accent_coral if qev.action == "blocked" else p.accent_jade
            rtt_tag = f" · {qev.rtt_ms:.1f}ms" if getattr(qev, "rtt_ms", None) is not None else ""
            ctk.CTkLabel(
                qrow,
                text=f"[{qev.action.upper()}] {qev.domain} ({qev.reason}{rtt_tag})",
                font=app.fonts["mono_small"],
                text_color=col_q,
            ).pack(side="left")
            if qev.action == "blocked":
                ctk.CTkButton(
                    qrow,
                    text="Allow Domain",
                    width=96,
                    height=22,
                    fg_color=p.accent_jade,
                    text_color="#071510",
                    font=app.fonts["caption"],
                    command=lambda d=qev.domain: (
                        app.show_toast(app.adblock_shield.allow_domain_live(d, dry_run=bool(app.dry_run_var.get()))[1]),
                        app._render_modules(),
                    ),
                ).pack(side="right", padx=2)
        ctk.CTkFrame(qbox, height=4, fg_color="transparent").pack()

    # 0.5 BadUSB Guard (ON by Default) & Attached Hardware Monitor
    ucard = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.accent_jade, corner_radius=12
    )
    ucard.pack(fill="x", pady=(0, 8))
    uhdr = ctk.CTkFrame(ucard, fg_color="transparent")
    uhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        uhdr,
        text="BadUSB Pre-Connection Guard & Live Peripheral Ping (ON by Default)",
        font=app.fonts["body_bold"],
        text_color=p.accent_jade,
    ).pack(side="left")

    badusb_var = tk.BooleanVar(value=bool(app.config_obj.badusb_guard_enabled))
    ctk.CTkSwitch(
        uhdr,
        text="BadUSB Guard",
        variable=badusb_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_badusb_guard(bool(badusb_var.get())),
    ).pack(side="right", padx=(8, 0))

    ctk.CTkButton(
        uhdr,
        text="Enforce Kernel USB Gate",
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=lambda: app._on_toggle_usb_strict_gate(True),
    ).pack(side="right", padx=4)

    periphs = app._latest_peripherals or app.usb_guard.scan_all_peripherals()
    ctk.CTkLabel(
        ucard,
        text=(
            f"Detected {len(periphs)} hardware/peripheral device(s). Newly plugged USB devices are pinged, "
            "inspected for composite HID/Storage/Microcontroller BadUSB signatures, and allowed ONLY after clearing."
        ),
        font=app.fonts["small"],
        text_color=p.text_secondary,
        wraplength=app._content_wrap(120),
        justify="left",
    ).pack(anchor="w", padx=14, pady=(0, 6))
    for dev in periphs[:8]:
        drow = ctk.CTkFrame(ucard, fg_color=p.bg_elevated, corner_radius=8)
        drow.pack(fill="x", padx=14, pady=(0, 4))
        ctk.CTkLabel(
            drow,
            text=f"[{dev.bus.upper()} · {dev.status.upper()}] {dev.vendor} {dev.name} ({dev.plain_description})",
            font=app.fonts["mono_small"],
            text_color=p.accent_coral if dev.status == "blocked" else p.text_secondary,
        ).pack(side="left", padx=10, pady=5)
        if dev.bus == "usb" and dev.status == "blocked":
            ctk.CTkButton(
                drow,
                text="Trust & Allow",
                width=96,
                height=22,
                fg_color=p.accent_jade,
                text_color="#071510",
                font=app.fonts["caption"],
                command=lambda d=dev: app._on_trust_usb(d),
            ).pack(side="right", padx=8, pady=4)
    ctk.CTkFrame(ucard, height=4, fg_color="transparent").pack()

    # 0c. Smart TV & Network Devices YouTube Ad-Shield (LAN DNS + TV Setup)
    tvcard = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    tvcard.pack(fill="x", pady=(0, 8))
    tvhdr = ctk.CTkFrame(tvcard, fg_color="transparent")
    tvhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        tvhdr,
        text="Smart TV, Bluetooth & Network Devices YouTube Ad-Shield (Failsafe Enabled)",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    lan_tv_var = tk.BooleanVar(value=bool(getattr(app.config_obj, "astrashield_lan_tv_mode", False)))
    ctk.CTkSwitch(
        tvhdr,
        text="LAN TV DNS",
        variable=lan_tv_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_lan_tv_dns(bool(lan_tv_var.get())),
    ).pack(side="right", padx=(8, 0))
    ctk.CTkButton(
        tvhdr,
        text="Reset TV DNS (Failsafe)",
        height=26,
        fg_color=p.badge_crit_bg,
        text_color=p.badge_crit_fg,
        font=app.fonts["caption"],
        command=app._on_restore_tv_failsafe,
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        tvhdr,
        text="Scan Network, TVs & Bluetooth",
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=app._on_scan_lan_tvs,
    ).pack(side="right", padx=4)

    lan_ip = app.adblock_shield.get_lan_ipv4()
    router_ip = app.lan_tv_shield.get_default_gateway_ip()
    dns_listen = app.adblock_shield.dns_listen_addr or "stopped"
    tv_fs = app.lan_tv_shield.load_failsafe_state()
    fs_note = (
        f" · Active TV Failsafe: {tv_fs.get('tv_brand')} ({tv_fs.get('tv_ip')}) -> Reset to {tv_fs.get('router_failsafe_dns', router_ip)} on exit/failure"
        if tv_fs and tv_fs.get("active")
        else ""
    )
    ctk.CTkLabel(
        tvcard,
        text=(
            f"PC LAN IP: {lan_ip} · Router Failsafe Secondary DNS: {router_ip} · Sinkhole: {dns_listen}{fs_note}\n"
            f"Set TV Primary DNS = {lan_ip} and Secondary DNS = {router_ip}. If AstraCradle stops or fails, TV resets cleanly."
        ),
        font=app.fonts["small"],
        text_color=p.text_secondary,
        justify="left",
        wraplength=820,
    ).pack(anchor="w", padx=14, pady=(0, 6))

    tv_devs = app._latest_lan_devices
    bt_devs = app._latest_bt_devices
    if not tv_devs and not bt_devs:
        ctk.CTkLabel(
            tvcard,
            text="Click 'Scan Network, TVs & Bluetooth' to discover Smart TVs, Wi-Fi devices & Bluetooth TVs/audio to connect.",
            font=app.fonts["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        for dev in tv_devs[:10]:
            trow = ctk.CTkFrame(tvcard, fg_color=p.bg_elevated, corner_radius=8)
            trow.pack(fill="x", padx=14, pady=2)
            tcol = p.accent_jade if dev.dns_queries > 0 else (p.accent_cyan if dev.device_type in ("smart_tv", "streaming_box") else p.text_secondary)
            ctk.CTkLabel(
                trow,
                text=f"[{dev.brand}] {dev.ip} ({dev.mac}) — {dev.protection_status}",
                font=app.fonts["mono_small"],
                text_color=tcol,
                anchor="w",
            ).pack(side="left", padx=10, pady=5)
            ctk.CTkButton(
                trow,
                text="Connect & Protect TV",
                width=136,
                height=22,
                fg_color=p.accent_jade,
                text_color="#071510",
                font=app.fonts["caption"],
                command=lambda d=dev: app._on_connect_protect_tv(d),
            ).pack(side="right", padx=8, pady=4)
        tracked_bt = app.lan_tv_shield.get_tracked_bluetooth_devices()
        if bt_devs or tracked_bt:
            bt_show = bt_devs[:8] if bt_devs else []
            ctk.CTkLabel(
                tvcard,
                text=(
                    f"Bluetooth Devices & Battery Tracker ({len(bt_show)} live, {len(tracked_bt)} tracked):"
                ),
                font=app.fonts["body_bold"],
                text_color=p.accent_cyan,
            ).pack(anchor="w", padx=14, pady=(6, 2))
            live_macs = {str(getattr(b, "mac", "")).upper() for b in bt_show}
            for bt in bt_show:
                brow = ctk.CTkFrame(tvcard, fg_color=p.bg_elevated, corner_radius=8)
                brow.pack(fill="x", padx=14, pady=2)
                bpct = getattr(bt, "battery_pct", None)
                is_low = bpct is not None and int(bpct) < int(getattr(app.config_obj, "bluetooth_low_battery_threshold", 20))
                bcol = p.accent_coral if is_low else (p.accent_jade if bt.connected else p.text_secondary)
                st_txt = "Connected" if bt.connected else ("Paired" if bt.paired else "Available")
                batt_txt = (
                    f" · 🪫 {bpct}% LOW!"
                    if is_low
                    else (f" · 🔋 {bpct}%" if bpct is not None else "")
                )
                ctk.CTkLabel(
                    brow,
                    text=f"[BT · {bt.device_kind.upper()}] {bt.name} ({bt.mac}) — {st_txt}{batt_txt}",
                    font=app.fonts["mono_small"],
                    text_color=bcol,
                    anchor="w",
                ).pack(side="left", padx=10, pady=5)
                ctk.CTkButton(
                    brow,
                    text=("Disconnect" if bt.connected else "Connect"),
                    width=96,
                    height=22,
                    fg_color=p.bg_card if bt.connected else p.accent_cyan,
                    text_color=p.text_primary if bt.connected else "#071217",
                    font=app.fonts["caption"],
                    command=lambda b=bt: app._on_connect_bluetooth(b),
                ).pack(side="right", padx=8, pady=4)
            for rec_bt in [r for r in tracked_bt if str(r.get("mac") or "").upper() not in live_macs][:6]:
                brow = ctk.CTkFrame(tvcard, fg_color=p.bg_elevated, corner_radius=8)
                brow.pack(fill="x", padx=14, pady=2)
                bpct = rec_bt.get("battery_pct")
                is_low = bpct is not None and int(bpct) < int(getattr(app.config_obj, "bluetooth_low_battery_threshold", 20))
                bcol = p.accent_coral if is_low else p.text_muted
                batt_txt = (
                    f" · Last Battery: 🪫 {bpct}% LOW!"
                    if is_low
                    else (f" · Last Battery: 🔋 {bpct}%" if bpct is not None else " · Battery n/a")
                )
                ctk.CTkLabel(
                    brow,
                    text=f"[BT · {str(rec_bt.get('device_kind', 'device')).upper()}] {rec_bt.get('name')} ({rec_bt.get('mac')}) — Tracked (Offline){batt_txt}",
                    font=app.fonts["mono_small"],
                    text_color=bcol,
                    anchor="w",
                ).pack(side="left", padx=10, pady=5)
    ctk.CTkFrame(tvcard, height=4, fg_color="transparent").pack()

    # 1. Privacy Trace Sweeper (Consent-Gated)
    pcard = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    pcard.pack(fill="x", pady=(0, 8))
    phdr = ctk.CTkFrame(pcard, fg_color="transparent")
    phdr.pack(fill="x", padx=14, pady=10)
    ctk.CTkLabel(
        phdr,
        text="Privacy Cache Sweeper (Strictly Preserves Passwords, Bookmarks & Login Cookies)",
        font=app.fonts["body_bold"],
    ).pack(side="left")
    if app.config_obj.consent_privacy_scan:
        ctk.CTkButton(
            phdr,
            text="Quarantine Browser Caches",
            height=28,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["caption"],
            command=app._quarantine_privacy_traces,
        ).pack(side="right")
        traces = app.privacy_sweeper.scan(app.config_obj)
        if traces:
            for tr in traces:
                trow = ctk.CTkFrame(pcard, fg_color=p.bg_elevated, corner_radius=8)
                trow.pack(fill="x", padx=14, pady=(0, 5))
                ctk.CTkLabel(trow, text=f"{tr.name} — {tr.protected_data_excluded}", font=app.fonts["small"]).pack(
                    side="left", padx=10, pady=6
                )
                ctk.CTkLabel(trow, text=format_bytes(tr.size_bytes), font=app.fonts["mono_small"], text_color=p.accent_cyan).pack(
                    side="right", padx=10
                )
        else:
            ctk.CTkLabel(
                pcard, text="Zero browser/thumbnail privacy cache bloat detected.", font=app.fonts["small"], text_color=p.text_muted
            ).pack(anchor="w", padx=14, pady=(0, 10))
    else:
        ctk.CTkLabel(
            pcard,
            text="Privacy trace scanning is opt-in. Enable 'Consent: Privacy Cache Scan' in Settings to activate.",
            font=app.fonts["small"],
            text_color=p.accent_brass,
        ).pack(anchor="w", padx=14, pady=(0, 10))

    # 2. Critical Config Integrity Shield & Hosts Audit
    scard = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    scard.pack(fill="x", pady=(0, 8))
    shdr = ctk.CTkFrame(scard, fg_color="transparent")
    shdr.pack(fill="x", padx=14, pady=10)
    ctk.CTkLabel(shdr, text="Integrity Shield (hosts & SSH Watchdog) + Hosts Safety Audit", font=app.fonts["body_bold"]).pack(
        side="left"
    )
    ctk.CTkButton(
        shdr,
        text="Re-Baseline Shield",
        height=28,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=app._rebaseline_shield,
    ).pack(side="right")
    for f in app.integrity_shield.check_or_init():
        srow = ctk.CTkFrame(scard, fg_color=p.bg_elevated, corner_radius=8)
        srow.pack(fill="x", padx=14, pady=(0, 4))
        make_badge(
            srow,
            f.status.upper(),
            p.badge_warn_bg if f.status == "modified" else p.badge_safe_bg,
            p.badge_warn_fg if f.status == "modified" else p.badge_safe_fg,
            app.fonts["caption"],
        ).pack(side="left", padx=8, pady=5)
        ctk.CTkLabel(srow, text=f"{f.path} (sha256:{f.sha256[:12]})", font=app.fonts["mono_small"]).pack(side="left", padx=6)

    hosts_res = app.net_advisor.audit_hosts_file()
    ctk.CTkLabel(
        scard,
        text=f"Hosts File ({hosts_res.hosts_path}): {hosts_res.entry_count} entries · Status: {hosts_res.status.upper()}",
        font=app.fonts["small"],
        text_color=p.accent_jade if hosts_res.status == "clean" else p.accent_coral,
    ).pack(anchor="w", padx=14, pady=(4, 10))

    # 3. Network Activity, Per-App Hogs, Fast-DNS & Smart RAM Purge
    ncard = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    ncard.pack(fill="x", pady=(0, 8))
    nhdr = ctk.CTkFrame(ncard, fg_color="transparent")
    nhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(nhdr, text="Per-App Network/Ping Hogs, Reversible Fast-DNS & Standby RAM Trim", font=app.fonts["body_bold"]).pack(
        side="left"
    )
    ctk.CTkButton(
        nhdr,
        text="Free Standby RAM",
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=lambda: app.show_toast(
            app.ram_standby_mgr.trim_standby_ram(
                dry_run=bool(app.dry_run_var.get()),
                elevation=app.elevation,
            )[1]
        ),
    ).pack(side="right", padx=(6, 0))
    dns_preset_var = tk.StringVar(value="Cloudflare (1.1.1.1)")
    ctk.CTkButton(
        nhdr,
        text="Apply Fast-DNS",
        height=26,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=lambda: app.show_toast(
            app.net_dns_inspector.apply_dns_preset(
                dns_preset_var.get(),
                dry_run=bool(app.dry_run_var.get()),
                elevation=app.elevation,
            )[1]
        ),
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        nhdr,
        text="Copy Fast-DNS Cmd",
        height=26,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=lambda: app._copy_text(app.net_dns_inspector.apply_dns_preset_command(dns_preset_var.get())),
    ).pack(side="right", padx=4)
    ctk.CTkOptionMenu(
        nhdr,
        values=list(app.net_dns_inspector.DNS_PRESETS.keys()),
        variable=dns_preset_var,
        width=190,
    ).pack(side="right", padx=4)

    for hog in app.net_dns_inspector.scan_network_hogs(limit=6):
        ctk.CTkLabel(
            ncard,
            text=f"  • {hog.name} (PID {hog.pid}): {hog.connection_count} socket(s), {hog.established_count} active -> {hog.remote_sample}",
            font=app.fonts["mono_small"],
            text_color=p.text_secondary,
        ).pack(anchor="w", padx=14, pady=1)
    for dc in app.device_advisor.inspect():
        ctk.CTkLabel(
            ncard,
            text=f"  • [{dc.status.upper()}] {dc.title}: {dc.details}",
            font=app.fonts["small"],
            text_color=p.accent_cyan if dc.status == "ok" else p.accent_brass,
        ).pack(anchor="w", padx=14, pady=3)
    ctk.CTkFrame(ncard, height=8, fg_color="transparent").pack()


    # v2.8.0 Per-Client Scheduled Service Blocks & Encrypted DNS Upstream (DoH / DoT / DoQ)
    pol_card = ctk.CTkFrame(
        app.mod_body, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    pol_card.pack(fill="x", pady=(6, 4))
    ctk.CTkLabel(
        pol_card,
        text="Per-Client Service Schedules & Encrypted DNS Upstream (DoH / DoT / DoQ)",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(anchor="w", padx=14, pady=(10, 4))
    p_row = ctk.CTkFrame(pol_card, fg_color="transparent")
    p_row.pack(fill="x", padx=14, pady=(0, 10))
    cip_var = tk.StringVar(value="192.168.1.50")
    svc_var = tk.StringVar(value="tiktok,youtube")
    sched_var = tk.StringVar(value="21:00-07:00")
    dns_mode_var = tk.StringVar(value=str(app.adblock_shield.load_rules().get("encrypted_upstream_mode", "doh")))
    dns_ep_var = tk.StringVar(
        value=str(app.adblock_shield.load_rules().get("encrypted_upstream_endpoint", "https://1.1.1.1/dns-query"))
    )

    ctk.CTkEntry(p_row, textvariable=cip_var, width=115, placeholder_text="Client IP").pack(side="left", padx=(0, 4))
    ctk.CTkEntry(p_row, textvariable=svc_var, width=130, placeholder_text="Services").pack(side="left", padx=4)
    ctk.CTkEntry(p_row, textvariable=sched_var, width=95, placeholder_text="HH:MM-HH:MM").pack(side="left", padx=4)

    def _save_client_pol() -> None:
        svcs = [s.strip() for s in svc_var.get().split(",") if s.strip()]
        ok_p, pols = app.adblock_shield.set_client_service_schedule(
            cip_var.get(), svcs, schedule_hours=sched_var.get()
        )
        app.show_toast(f"Saved client service schedule ({len(pols)} active LAN rule(s))." if ok_p else "Save failed.")

    b_pol = ctk.CTkButton(p_row, text="Apply Client Rule", height=26, fg_color=p.bg_elevated, command=_save_client_pol)
    b_pol.pack(side="left", padx=4)
    attach_tooltip(b_pol, "Pause distracting services (tiktok, youtube, steam, twitch, reddit) for a LAN IP on a 24h schedule.", p)

    ctk.CTkOptionMenu(p_row, values=["doh", "dot", "doq"], variable=dns_mode_var, width=72).pack(side="left", padx=(10, 4))
    ctk.CTkEntry(p_row, textvariable=dns_ep_var, width=185).pack(side="left", padx=4)

    def _save_enc_dns() -> None:
        res = app.adblock_shield.configure_encrypted_dns_upstream(dns_mode_var.get(), dns_ep_var.get())
        app.show_toast(f"Saved encrypted DNS upstream: {res['mode'].upper()} -> {res['endpoint']}")

    b_enc = ctk.CTkButton(p_row, text="Save Encrypted DNS", height=26, fg_color=p.accent_jade, text_color="#071510", command=_save_enc_dns)
    b_enc.pack(side="left", padx=4)
    attach_tooltip(b_enc, "Configure DoH, DNS-over-TLS (DoT), or DNS-over-QUIC (DoQ) upstream endpoint.", p)
