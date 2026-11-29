"""Hardware Affinity Presets, Multi-Stage Pipelines, GPU Fan Curves & Blended Thermal Policy UI page."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ...core.advanced_controls import GpuPowerAndFanController, GpuThermalProfile
from ...core.hardware_library import PriorityPreset
from ...core.pipelines import OptimizationPipeline, PipelineStage
from ..widgets import FanCurveCanvas, attach_tooltip


def render_hardware_presets_module(app: Any, parent: Any = None) -> None:
    p = app.palette
    host = parent or app.mod_body
    passport = app.hw_mgr.detect_passport()
    lib = app.hw_mgr.load_component_library()

    # 1. Hardware Passport & Component Library Selector
    hcard = ctk.CTkFrame(
        host, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    hcard.pack(fill="x", pady=(0, 8))
    hhdr = ctk.CTkFrame(hcard, fg_color="transparent")
    hhdr.pack(fill="x", padx=14, pady=(10, 4))
    ctk.CTkLabel(
        hhdr, text="Know Your PC — Hardware Passport & Component Library", font=app.fonts["body_bold"]
    ).pack(side="left")
    ctk.CTkButton(
        hhdr,
        text="Copy Spec Passport",
        height=28,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=lambda: app._copy_text(passport.to_clipboard_summary()),
    ).pack(side="right")

    ctk.CTkLabel(
        hcard,
        text=(
            f"CPU: {passport.cpu_model} ({passport.cpu_physical_cores}C/{passport.cpu_logical_cores}T · "
            f"Profile: {passport.detected_cpu_profile_id})\n"
            f"GPU: {passport.gpu_summary} · RAM: {passport.ram_total_gb:.1f} GB · Storage: {passport.storage_summary}\n"
            f"OS: {passport.os_platform}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.accent_cyan,
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=14, pady=(2, 8))

    tier_row = ctk.CTkFrame(hcard, fg_color="transparent")
    tier_row.pack(fill="x", padx=14, pady=(0, 10))

    def _build_map(entries: list[dict], fallback_id: str) -> tuple[dict[str, str], dict[str, str]]:
        id_to_lbl = {str(x["id"]): str(x.get("name") or x["id"]) for x in entries if isinstance(x, dict) and x.get("id")}
        if not id_to_lbl:
            id_to_lbl = {fallback_id: fallback_id}
        lbl_to_id = {v: k for k, v in id_to_lbl.items()}
        return id_to_lbl, lbl_to_id

    cpu_i2l, cpu_l2i = _build_map(lib.get("cpus", []), passport.detected_cpu_profile_id)
    gpu_i2l, gpu_l2i = _build_map(lib.get("gpus", []), passport.detected_gpu_profile_id)
    stor_i2l, stor_l2i = _build_map(lib.get("storage", []), passport.detected_storage_id)
    ram_i2l, ram_l2i = _build_map(lib.get("ram_tiers", []), passport.detected_ram_tier_id)

    custom_t = app.config_obj.hardware_custom_tiers
    cur_cpu_id = custom_t.get("cpu_tier") if custom_t.get("cpu_tier") in cpu_i2l else passport.detected_cpu_profile_id
    cur_gpu_id = custom_t.get("gpu_tier") if custom_t.get("gpu_tier") in gpu_i2l else passport.detected_gpu_profile_id
    cur_stor_id = custom_t.get("storage_tier") if custom_t.get("storage_tier") in stor_i2l else passport.detected_storage_id
    cur_ram_id = custom_t.get("ram_tier") if custom_t.get("ram_tier") in ram_i2l else passport.detected_ram_tier_id

    cpu_v = tk.StringVar(value=cpu_i2l.get(cur_cpu_id, next(iter(cpu_i2l.values()))))
    gpu_v = tk.StringVar(value=gpu_i2l.get(cur_gpu_id, next(iter(gpu_i2l.values()))))
    stor_v = tk.StringVar(value=stor_i2l.get(cur_stor_id, next(iter(stor_i2l.values()))))
    ram_v = tk.StringVar(value=ram_i2l.get(cur_ram_id, next(iter(ram_i2l.values()))))

    for lbl_t, var, vals, w in (
        ("CPU:", cpu_v, list(cpu_i2l.values()), 205),
        ("GPU:", gpu_v, list(gpu_i2l.values()), 195),
        ("Disk:", stor_v, list(stor_i2l.values()), 155),
        ("RAM:", ram_v, list(ram_i2l.values()), 145),
    ):
        ctk.CTkLabel(tier_row, text=lbl_t, font=app.fonts["caption"]).pack(side="left", padx=(0, 3))
        ctk.CTkOptionMenu(tier_row, values=vals, variable=var, width=w).pack(side="left", padx=(0, 6))

    def _save_hw_tiers() -> None:
        app.config_obj.hardware_custom_tiers = {
            "cpu_tier": cpu_l2i.get(cpu_v.get(), cur_cpu_id),
            "gpu_tier": gpu_l2i.get(gpu_v.get(), cur_gpu_id),
            "storage_tier": stor_l2i.get(stor_v.get(), cur_stor_id),
            "ram_tier": ram_l2i.get(ram_v.get(), cur_ram_id),
        }
        app.cfg_mgr.save(app.config_obj)
        app.show_toast("Saved custom Hardware Component Library tiers.")
        app._refresh_hw_or_mod()

    ctk.CTkButton(
        tier_row,
        text="Save PC Profile",
        height=28,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=_save_hw_tiers,
    ).pack(side="right")

    # 2. Savable Priority & Affinity Presets
    pcard = ctk.CTkFrame(
        host, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    pcard.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(
        pcard,
        text="Hardware Priority & Affinity Presets (P-Core/CCD0 Pinning + Background I/O Throttling)",
        font=app.fonts["body_bold"],
    ).pack(anchor="w", padx=14, pady=(10, 6))

    for pr in app.hw_mgr.load_presets():
        row = ctk.CTkFrame(pcard, fg_color=p.bg_elevated, corner_radius=9)
        row.pack(fill="x", padx=14, pady=3)
        active_tag = " [ACTIVE]" if pr.preset_id == app.config_obj.active_preset_id else ""
        ctk.CTkLabel(
            row,
            text=(
                f"{pr.name}{active_tag}\n{pr.description} "
                f"(E-Core Pin: {pr.pin_background_to_efficiency_cores} · BG I/O: {pr.background_io_class})"
            ),
            font=app.fonts["small"],
            justify="left",
            wraplength=610,
            anchor="w",
        ).pack(side="left", padx=10, pady=6)
        if not pr.built_in:
            ctk.CTkButton(
                row,
                text="Delete",
                width=64,
                height=26,
                fg_color=p.badge_crit_bg,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda pid=pr.preset_id: (app.hw_mgr.delete_preset(pid), app._refresh_hw_or_mod()),
            ).pack(side="right", padx=(2, 8))
        ctk.CTkButton(
            row,
            text="Apply Preset",
            width=102,
            height=26,
            fg_color=p.accent_cyan,
            text_color="#071217",
            font=app.fonts["caption"],
            command=lambda preset=pr: app._on_apply_preset(preset),
        ).pack(side="right", padx=6, pady=6)

    # Quick Custom Preset Saver
    creator = ctk.CTkFrame(pcard, fg_color="transparent")
    creator.pack(fill="x", padx=14, pady=(8, 12))
    name_ent = ctk.CTkEntry(creator, placeholder_text="New Custom Preset Name (e.g., My 9950X3D Flight Sim)", width=270)
    name_ent.pack(side="left", padx=(0, 6))
    io_mode = tk.StringVar(value="idle")
    ctk.CTkOptionMenu(creator, values=["idle", "best_effort", "normal"], variable=io_mode, width=120).pack(side="left", padx=4)
    pin_var = tk.BooleanVar(value=True)
    ctk.CTkCheckBox(creator, text="Pin BG to E-Cores/CCD1", variable=pin_var, font=app.fonts["caption"]).pack(side="left", padx=6)

    def _save_new_preset() -> None:
        nm = name_ent.get().strip() or "Custom Hardware Preset"
        c_id = cpu_l2i.get(cpu_v.get(), cur_cpu_id)
        pr = PriorityPreset(
            preset_id=f"custom_{nm.lower().replace(' ', '_')[:20]}",
            name=nm,
            description=f"User-saved affinity & I/O ({io_mode.get()}) preset for {cpu_v.get()}.",
            cpu_profile_id=c_id,
            gpu_profile_id=gpu_l2i.get(gpu_v.get(), cur_gpu_id),
            storage_id=stor_l2i.get(stor_v.get(), cur_stor_id),
            ram_tier_id=ram_l2i.get(ram_v.get(), cur_ram_id),
            background_io_class=io_mode.get(),
            pin_background_to_efficiency_cores=bool(pin_var.get()),
            built_in=False,
        )
        app.hw_mgr.save_custom_preset(pr)
        app.show_toast(f"Saved custom preset '{pr.name}'.")
        app._refresh_hw_or_mod()

    ctk.CTkButton(
        creator,
        text="+ Save Preset",
        height=28,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=_save_new_preset,
    ).pack(side="right")

def _refresh_hw_or_mod(app) -> None:
    if app.current_nav == "hardware":
        app._render_hardware_page()
    else:
        app._render_modules()

def _on_apply_preset(app, preset: PriorityPreset) -> None:
    ok, msg = app.hw_mgr.apply_preset(preset, app.config_obj, dry_run=bool(app.dry_run_var.get()))
    if not app.dry_run_var.get():
        app.config_obj.active_preset_id = preset.preset_id
        app.cfg_mgr.save(app.config_obj)
    app.show_toast(msg)
    app._refresh_hw_or_mod()



def render_pipelines_module(app: Any, parent: Any = None) -> None:
    p = app.palette
    host = parent or app.mod_body
    card = ctk.CTkFrame(
        host, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))
    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=14, pady=(10, 6))
    ctk.CTkLabel(
        hdr, text="Customizable Optimization Pipelines & Local File/CLI Connectors", font=app.fonts["body_bold"]
    ).pack(side="left")
    ctk.CTkButton(
        hdr,
        text="Import Pack",
        height=28,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=app._on_import_pack,
    ).pack(side="right", padx=(4, 0))
    ctk.CTkButton(
        hdr,
        text="Export Pack (.astracradle-pack.json)",
        height=28,
        fg_color=p.bg_elevated,
        font=app.fonts["caption"],
        command=app._on_export_pack,
    ).pack(side="right", padx=4)

    for pipe in app.pipe_mgr.load_pipelines():
        prow = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=9)
        prow.pack(fill="x", padx=14, pady=4)
        stage_names = " -> ".join(
            f"{s.label}" + (f" [{s.condition}]" if getattr(s, "condition", "always") != "always" else "")
            for s in pipe.stages if s.enabled
        )
        ctk.CTkLabel(
            prow,
            text=f"{pipe.name} [{pipe.trigger_mode}]\n{pipe.description}\nStages: {stage_names}",
            font=app.fonts["small"],
            justify="left",
            wraplength=600,
            anchor="w",
        ).pack(side="left", padx=10, pady=8)
        ctk.CTkButton(
            prow,
            text="Run Pipeline",
            width=102,
            height=28,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["caption"],
            command=lambda pid=pipe.pipeline_id: app._on_run_pipeline(pid),
        ).pack(side="right", padx=(4, 10), pady=8)
        if not pipe.built_in:
            ctk.CTkButton(
                prow,
                text="Delete",
                width=64,
                height=28,
                fg_color=p.badge_crit_bg,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda pid=pipe.pipeline_id: (app.pipe_mgr.delete_pipeline(pid), app._refresh_hw_or_mod()),
            ).pack(side="right", padx=2, pady=8)
        ctk.CTkButton(
            prow,
            text="Edit Stages",
            width=92,
            height=28,
            fg_color=p.bg_card,
            font=app.fonts["caption"],
            command=lambda pl=pipe: app._open_pipeline_editor(pl),
        ).pack(side="right", padx=4, pady=8)

    # Quick Custom Pipeline Builder + Local Hook Info
    b_row = ctk.CTkFrame(card, fg_color="transparent")
    b_row.pack(fill="x", padx=14, pady=(8, 6))
    pname_ent = ctk.CTkEntry(b_row, placeholder_text="Custom Pipeline Name (e.g., Nightly Hygiene)", width=260)
    pname_ent.pack(side="left", padx=(0, 6))
    preset_ids = [pr.preset_id for pr in app.hw_mgr.load_presets()]
    p_choice = tk.StringVar(value=preset_ids[0] if preset_ids else "preset_intel_hybrid_gaming")
    ctk.CTkOptionMenu(b_row, values=preset_ids or ["preset_intel_hybrid_gaming"], variable=p_choice, width=210).pack(
        side="left", padx=4
    )

    def _create_pipe() -> None:
        nm = pname_ent.get().strip() or "My Custom Pipeline"
        pl = OptimizationPipeline(
            pipeline_id=f"pipe_{nm.lower().replace(' ', '_')[:20]}",
            name=nm,
            description="User-defined multi-stage preset + cache + self-heal pipeline.",
            trigger_mode="local_hook",
            stages=[
                PipelineStage("preflight_snapshot", "Pre-Flight OS Snapshot Check"),
                PipelineStage("apply_preset", "Apply Hardware Preset", {"preset_id": p_choice.get()}),
                PipelineStage("clean_caches", "Quarantine Stale Temp Caches", condition="if_ram_above", condition_value=75.0),
                PipelineStage("self_heal", "7-Invariant Self-Heal Check"),
            ],
            built_in=False,
        )
        app.pipe_mgr.save_custom_pipeline(pl)
        app.show_toast(f"Saved custom pipeline '{pl.name}'.")
        app._refresh_hw_or_mod()

    ctk.CTkButton(
        b_row,
        text="+ Save Custom Pipeline",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=_create_pipe,
    ).pack(side="right")

    ctk.CTkLabel(
        card,
        text=(
            f"Local Connector Hook: Drop JSON {{\"pipeline_id\": \"pipe_smooth_gaming\"}} into {app.pipe_mgr.hook_trigger_path} "
            "or run `astracradle --run-pipeline pipe_smooth_gaming` from any external game launcher or hotkey."
        ),
        font=app.fonts["mono_small"],
        text_color=p.text_muted,
        wraplength=app._content_wrap(160),
        justify="left",
    ).pack(anchor="w", padx=14, pady=(4, 12))



def render_gpu_power_fan_panel(app: Any, parent: Any = None) -> None:
    p = app.palette
    host = parent or app.hw_body
    live = app.gpu_pwr.probe_live_power_and_fan()

    card = ctk.CTkFrame(
        host, fg_color=p.bg_card, border_width=1, border_color=p.border_subtle, corner_radius=12
    )
    card.pack(fill="x", pady=(0, 8))
    ctk.CTkLabel(card, text="GPU Power-Limit & Thermal Fan-Curve Profiles", font=app.fonts["body_bold"]).pack(
        anchor="w", padx=14, pady=(10, 4)
    )
    ctk.CTkLabel(
        card,
        text=(
            f"Detected GPU Controller: {live['name']} · Power Draw: {live['power_draw_w']} W / Limit: {live['power_limit_w']} W · "
            f"Fan: {live['fan_percent']}% · Temp: {live['temp_c']} C"
        ),
        font=app.fonts["mono_small"],
        text_color=p.accent_cyan,
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 8))

    # Interactive Draft-vs-Applied Fan Curve Editor
    _, applied_pts = app.gpu_pwr.get_applied_curve()
    try:
        live_t = float(live["temp_c"]) if live.get("temp_c") not in (None, "N/A", "") else None
    except Exception:
        live_t = None
    curve_box = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=10)
    curve_box.pack(fill="x", padx=14, pady=(0, 10))
    curve_hdr = ctk.CTkFrame(curve_box, fg_color="transparent")
    curve_hdr.pack(fill="x", padx=12, pady=(8, 4))
    ctk.CTkLabel(
        curve_hdr,
        text="Interactive Draft-vs-Applied Fan Curve (Drag Nodes on Heat Gradient)",
        font=app.fonts["small"],
        text_color=p.text_primary,
    ).pack(side="left")
    curve_readout = ctk.CTkLabel(
        curve_hdr,
        text="Draft: " + ", ".join(f"{t}C:{f}%" for t, f in app._draft_fan_curve),
        font=app.fonts["mono_small"],
        text_color=p.accent_cyan,
    )
    curve_readout.pack(side="right")

    def _on_curve_drag(pts: list[list[int]]) -> None:
        app._draft_fan_curve = [list(x) for x in pts]
        curve_readout.configure(text="Draft: " + ", ".join(f"{t}C:{f}%" for t, f in pts))

    app.fan_curve_canvas = FanCurveCanvas(
        curve_box,
        p,
        applied_points=applied_pts,
        draft_points=app._draft_fan_curve,
        live_temp_c=live_t,
        width=640,
        height=175,
        on_change=_on_curve_drag,
    )
    app.fan_curve_canvas.pack(fill="x", padx=12, pady=(0, 6))

    c_btns = ctk.CTkFrame(curve_box, fg_color="transparent")
    c_btns.pack(fill="x", padx=12, pady=(0, 10))

    def _apply_draft() -> None:
        _, msg, pts = app.gpu_pwr.apply_draft_curve(
            app._draft_fan_curve, dry_run=bool(app.dry_run_var.get())
        )
        app._draft_fan_curve = pts
        app.show_toast(msg)
        app._refresh_hw_or_mod()

    def _reset_draft() -> None:
        _, ap = app.gpu_pwr.get_applied_curve()
        app._draft_fan_curve = [list(x) for x in ap]
        app.fan_curve_canvas.set_curves(ap, app._draft_fan_curve)
        curve_readout.configure(text="Draft: " + ", ".join(f"{t}C:{f}%" for t, f in app._draft_fan_curve))
        app.show_toast("Reset draft curve to applied curve.")

    ctk.CTkButton(
        c_btns,
        text="Apply Draft Curve",
        height=26,
        fg_color=p.accent_jade,
        text_color="#071510",
        font=app.fonts["caption"],
        command=_apply_draft,
    ).pack(side="right", padx=(6, 0))
    ctk.CTkButton(
        c_btns,
        text="Reset Draft to Applied",
        height=26,
        fg_color=p.bg_card,
        font=app.fonts["caption"],
        command=_reset_draft,
    ).pack(side="right")

    for gp in app.gpu_pwr.load_profiles():
        row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=9)
        row.pack(fill="x", padx=14, pady=3)
        ctk.CTkLabel(
            row,
            text=f"{gp.name}\n{gp.description} (Power {gp.power_limit_percent}% · Fan {gp.fan_target_percent}% · Target <={gp.target_temp_c}C)",
            font=app.fonts["small"],
            justify="left",
            wraplength=app._content_wrap(270),
            anchor="w",
        ).pack(side="left", padx=10, pady=6)
        if not gp.built_in:
            ctk.CTkButton(
                row,
                text="Delete",
                width=64,
                height=26,
                fg_color=p.badge_crit_bg,
                text_color=p.badge_crit_fg,
                font=app.fonts["caption"],
                command=lambda gpid=gp.profile_id: (app.gpu_pwr.delete_profile(gpid), app._refresh_hw_or_mod()),
            ).pack(side="right", padx=(2, 6), pady=6)
        ctk.CTkButton(
            row,
            text="Apply / Copy Cmd",
            width=126,
            height=26,
            fg_color=p.accent_jade,
            text_color="#071510",
            font=app.fonts["caption"],
            command=lambda prof=gp: app._on_apply_gpu_profile(prof),
        ).pack(side="right", padx=(4, 10), pady=6)

    # Custom GPU Thermal Profile Creator
    crow = ctk.CTkFrame(card, fg_color="transparent")
    crow.pack(fill="x", padx=14, pady=(8, 12))
    g_name = ctk.CTkEntry(crow, placeholder_text="Custom Thermal Name (e.g., Quiet Render)", width=230)
    g_name.pack(side="left", padx=(0, 6))
    ctk.CTkLabel(crow, text="Power %:", font=app.fonts["caption"], text_color=p.text_muted).pack(side="left", padx=(4, 2))
    g_pwr = ctk.CTkEntry(crow, placeholder_text="85", width=68)
    g_pwr.insert(0, "85")
    g_pwr.pack(side="left", padx=4)
    ctk.CTkLabel(crow, text="Fan %:", font=app.fonts["caption"], text_color=p.text_muted).pack(side="left", padx=(4, 2))
    g_fan = ctk.CTkEntry(crow, placeholder_text="55", width=68)
    g_fan.insert(0, "55")
    g_fan.pack(side="left", padx=4)

    def _save_gpu() -> None:
        nm = g_name.get().strip() or "Custom Thermal Curve"
        try:
            pwr = max(50, min(115, int(g_pwr.get().strip() or "85")))
            fan = max(25, min(100, int(g_fan.get().strip() or "55")))
        except ValueError:
            pwr, fan = 85, 55
        gp = GpuThermalProfile(
            profile_id=f"gpu_{nm.lower().replace(' ', '_')[:18]}",
            name=nm,
            power_limit_percent=pwr,
            fan_target_percent=fan,
            target_temp_c=76,
            description=f"User-defined GPU power ({pwr}%) and fan curve ({fan}%).",
            built_in=False,
        )
        app.gpu_pwr.save_custom_profile(gp)
        app.show_toast(f"Saved GPU thermal profile '{gp.name}'.")
        app._refresh_hw_or_mod()

    ctk.CTkButton(
        crow,
        text="+ Save Curve",
        height=28,
        fg_color=p.accent_cyan,
        text_color="#071217",
        font=app.fonts["caption"],
        command=_save_gpu,
    ).pack(side="right")


    # v2.8.0 Multi-Sensor Blended Fan Target, AIO Pump Header Probe & GPU Tuning Policy
    adv_row = ctk.CTkFrame(card, fg_color=p.bg_elevated, corner_radius=8)
    adv_row.pack(fill="x", padx=14, pady=(2, 10))
    snap = getattr(app, "_last_snapshot", None)
    cpu_t = getattr(snap, "cpu_temp_c", None)
    gpu_t = live.get("temp_c")
    blend = GpuPowerAndFanController.evaluate_blended_fan_target(
        cpu_t if isinstance(cpu_t, (int, float)) else None,
        float(gpu_t) if isinstance(gpu_t, (int, float)) else None,
        app._draft_fan_curve,
    )
    pol = GpuPowerAndFanController.build_gpu_tuning_policy(undervolt_mv=-25)
    pumps = GpuPowerAndFanController.probe_aio_pump_headers()
    pump_txt = ", ".join(f"{h['label']}:{h['rpm']}rpm" for h in pumps[:3]) or "No AIO/hwmon fan sensors exposed"
    lbl_adv = ctk.CTkLabel(
        adv_row,
        text=(
            f"Blended Thermal Target: {blend['blended_temp_c']}C -> {blend['target_fan_percent']}% fan  |  "
            f"amdgpu.ppfeaturemask={'ON' if pol['amdgpu_ppfeaturemask_enabled'] else 'default'}  |  Headers: {pump_txt}"
        ),
        font=app.fonts["mono_small"],
        text_color=p.text_secondary,
        wraplength=app._content_wrap(160),
        justify="left",
    )
    lbl_adv.pack(side="left", padx=10, pady=6)
    attach_tooltip(
        lbl_adv,
        "Combines CPU + GPU temperatures into one smooth fan curve and probes Linux hwmon AIO pump/chassis headers.",
        p,
    )
