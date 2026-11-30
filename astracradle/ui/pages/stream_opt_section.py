"""Sunshine & Moonlight Direct + Astra-Assisted Stream Optimizer UI section."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ...core.sunshine_moonlight_optimizer import STREAM_PROFILES


def render_stream_optimizer_section(app: Any, parent: Any) -> None:
    p = app.palette
    cfg = app.config_obj
    opt = getattr(app, "stream_opt", None)
    if opt is None:
        return

    audit = getattr(app, "_latest_stream_audit", None)
    if audit is None:
        try:
            audit = opt.audit_connections(cfg, probe_endpoints=False)
            app._latest_stream_audit = audit
        except Exception:
            audit = None

    card = ctk.CTkFrame(
        parent, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))

    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        hdr,
        text="Sunshine + Moonlight Stream Optimizer (Direct LAN/Tailscale & Astra-Assisted)",
        font=app.fonts["body_bold"],
        text_color=p.accent_cyan,
    ).pack(side="left")

    ctk.CTkButton(
        hdr,
        text="Copy Kernel/SQM Cmd",
        height=26,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_copy_stream_kernel_cmds,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        hdr,
        text="Restore Backup",
        height=26,
        corner_radius=7,
        fg_color=p.bg_elevated,
        hover_color=p.border_strong,
        font=app.fonts["caption"],
        command=app._on_restore_stream_opt,
    ).pack(side="right", padx=4)

    prof_labels = {v["label"]: k for k, v in STREAM_PROFILES.items()}
    cur_key = str(getattr(cfg, "stream_opt_profile", "auto") or "auto")
    cur_lbl = STREAM_PROFILES.get(cur_key, STREAM_PROFILES["auto"])["label"]
    prof_var = tk.StringVar(value=cur_lbl)

    ctk.CTkButton(
        hdr,
        text="Optimize Direct + Astra",
        height=26,
        corner_radius=7,
        fg_color=p.accent_jade,
        hover_color=p.accent_jade_hover,
        text_color="#071510",
        font=app.fonts["caption"],
        command=lambda: app._on_apply_stream_opt(prof_labels.get(prof_var.get(), "auto")),
    ).pack(side="right", padx=4)
    ctk.CTkButton(
        hdr,
        text="Audit Paths",
        height=26,
        corner_radius=7,
        fg_color=p.accent_cyan,
        hover_color="#5CC8D8",
        text_color="#071216",
        font=app.fonts["caption"],
        command=app._on_audit_stream_paths,
    ).pack(side="right", padx=4)

    ctrl = ctk.CTkFrame(card, fg_color="transparent")
    ctrl.pack(fill="x", padx=14, pady=(2, 6))
    ctk.CTkLabel(ctrl, text="Stream Profile:", font=app.fonts["small"], text_color=p.text_muted).pack(side="left", padx=(0, 6))
    ctk.CTkOptionMenu(
        ctrl,
        variable=prof_var,
        values=list(prof_labels.keys()),
        width=310,
        height=26,
    ).pack(side="left", padx=(0, 12))

    mtu_var = tk.BooleanVar(value=bool(getattr(cfg, "stream_opt_mtu_safe_tailscale", True)))
    ctk.CTkSwitch(
        ctrl,
        text="WireGuard MTU-Safe Packet Size (1024B)",
        variable=mtu_var,
        font=app.fonts["caption"],
        progress_color=p.accent_jade,
        command=lambda: app._on_toggle_stream_opt_flag("stream_opt_mtu_safe_tailscale", bool(mtu_var.get())),
    ).pack(side="left")

    if audit is not None:
        ctk.CTkLabel(
            card,
            text=audit.summary,
            font=app.fonts["small"],
            text_color=p.text_primary,
        ).pack(anchor="w", padx=14, pady=(0, 4))

        for ep in audit.endpoints:
            row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=8)
            row.pack(fill="x", padx=14, pady=2)
            tag = "ASTRA" if ep.via_astra else "DIRECT"
            rtt_txt = f" · {ep.rtt_ms:.1f} ms" if ep.rtt_ms > 0 else ""
            status_txt = "READY" if ep.reachable else "STANDBY"
            ctk.CTkLabel(
                row,
                text=(
                    f"[{tag} · {ep.transport.upper()}] {ep.address}:{ep.port} · {status_txt}{rtt_txt} · "
                    f"{ep.recommended_bitrate_mbps} Mbps · pkt {ep.recommended_packet_size}B — {ep.note}"
                ),
                font=app.fonts["mono_small"],
                text_color=(p.accent_jade if ep.reachable else p.text_secondary),
                wraplength=app._content_wrap(95),
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=10, pady=4)

        if audit.recommendations:
            ctk.CTkLabel(
                card,
                text="\n".join(f"• {r}" for r in audit.recommendations[:4]),
                font=app.fonts["small"],
                text_color=(p.accent_brass if (audit.derp_relayed_peers or audit.astrabeam_port_conflict) else p.text_secondary),
                wraplength=app._content_wrap(95),
                justify="left",
            ).pack(anchor="w", padx=14, pady=(4, 10))
    else:
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()
