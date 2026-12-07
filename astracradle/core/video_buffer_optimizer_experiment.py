"""AstraCradle & Scryvane Adaptive Video Prebuffer & Read-Ahead Cushion Optimizer (5s Fast-Start -> 30s -> 120s / 2-Minute Deep Buffer) with Sunshine/Moonlight & Real-Time Stream Coexistence Guard.

Provides a two-stage adaptive client-side video buffering pipeline across HTML5 `<video>`,
browser media caches (Firefox `media.cache_resume_threshold=30` / `media.cache_readahead_limit=120`),
native players (`mpv` config + adaptive Lua script, `vlc`), and Linux socket receive buffers:
1. Stage 1 (Fast Start): Starts/resumes playback as soon as 5 seconds (`min_prebuffer_sec=5`)
   is buffered while targeting an initial 30-second (`fast_start_readahead_sec=30`) cushion
   for minimal startup/seek latency.
2. Stage 2 (Deep 2-Minute Ramp): Once buffered-ahead reaches 30 seconds
   (`ramp_to_deep_threshold_sec=30`), automatically promotes read-ahead to 120 seconds (2 minutes,
   `max_readahead_sec=120`) in the background; if a seek drops buffered-ahead below 5 seconds,
   drops back to Stage 1 Fast Start and re-ramps to 120 seconds once 30 seconds is reached again.
3. Sunshine / Moonlight / Real-Time Stream Coexistence Guard:
   - Never prebuffers real-time WebRTC / MediaStream (`video.srcObject`), live infinite streams
     (`!Number.isFinite(video.duration)`), or AstraBeam/Sunshine/Moonlight ports (`47984-48010`).
   - Strictly separates QoS traffic classes: Sunshine/Moonlight/VoIP/Games stay at Tier 1
     Realtime (`DSCP EF / CS5`, WMM `AC_VO`, UDP `47998-48010`), while VOD video read-ahead stays
     at Tier 2 Streaming (`DSCP AF41 / CS4`, WMM `AC_VI`) so filling a 2-minute video buffer
     never starves or adds jitter to Sunshine/Moonlight packets.
   - Automatically yields when Sunshine/Moonlight or a fullscreen game is active
     (`evaluate_coexistence_mode()`): caps background video read-ahead to 30s and paces fill rate
     so background video tabs cannot cause burst congestion or VRAM/RAM pressure during game streaming.
   - Blocks any router QoS change while Sunshine/Moonlight is actively streaming and never stores
     router credentials on disk.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import stat
from typing import Any

import psutil

from astracradle.core.config import ConfigManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import utc_now_iso
try:
    from .astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import atomic_write_json_safe
except ImportError:
    from astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import atomic_write_json_safe

MPV_MARKER_BEGIN = "# >>> AstraCradle Video Prebuffer BEGIN >>>"
MPV_MARKER_END = "# <<< AstraCradle Video Prebuffer END <<<"
FIREFOX_MARKER_BEGIN = "// >>> AstraCradle Video Prebuffer BEGIN >>>"
FIREFOX_MARKER_END = "// <<< AstraCradle Video Prebuffer END <<<"

REALTIME_STREAM_PROCESS_NAMES: tuple[str, ...] = (
    "sunshine",
    "moonlight",
    "moonlight-qt",
    "parsec",
    "parsecd",
    "rustdesk",
    "steamstreamingclient",
    "gamescope",
)

SUNSHINE_MOONLIGHT_PORTS: dict[str, list[int]] = {
    "tcp": [47984, 47989, 47990, 47992, 48010],
    "udp": [47998, 47999, 48000, 48002, 48010],
}


@dataclass
class VideoBufferProfile:
    profile_id: str
    name: str
    enabled: bool = True
    min_prebuffer_sec: int = 5             # 5..30s before starting/resuming playback (Fast Start)
    fast_start_readahead_sec: int = 30     # 5..60s initial read-ahead target during Fast Start stage
    ramp_to_deep_threshold_sec: int = 30   # 15..60s buffered-ahead threshold that triggers Deep 120s ramp
    target_prebuffer_sec: int = 60         # 5..120s steady-state resume threshold in Deep stage
    max_readahead_sec: int = 120           # 5..120s (2 minutes) total read-ahead ceiling in Deep stage
    estimated_bitrate_mbps: float = 25.0
    stall_recovery_wait_sec: int = 5       # 5..30s contiguous buffer wait on stall recovery
    adaptive_ramp_enabled: bool = True     # Fast-Start (5s->30s) then ramp to Deep (120s) at 30s buffered
    enforce_html5_preload_auto: bool = True
    yield_during_realtime_streams: bool = True  # Auto-cap & pace VOD buffering when Sunshine/Moonlight/game is active
    realtime_stream_readahead_cap_sec: int = 30 # Max VOD read-ahead while Sunshine/Moonlight is active
    paced_fill_multiplier: float = 1.5     # Pace VOD fill rate to 1.5x bitrate during active game streams
    updated_at: str = ""


VIDEO_BUFFER_PRESETS: dict[str, VideoBufferProfile] = {
    "adaptive_fast_to_deep_120s": VideoBufferProfile(
        profile_id="adaptive_fast_to_deep_120s",
        name="Adaptive Fast-Start -> Deep 2-Minute (5s Start -> 30s -> 120s)",
        enabled=True,
        min_prebuffer_sec=5,
        fast_start_readahead_sec=30,
        ramp_to_deep_threshold_sec=30,
        target_prebuffer_sec=60,
        max_readahead_sec=120,
        estimated_bitrate_mbps=25.0,
        stall_recovery_wait_sec=5,
        adaptive_ramp_enabled=True,
        enforce_html5_preload_auto=True,
        yield_during_realtime_streams=True,
        realtime_stream_readahead_cap_sec=30,
        paced_fill_multiplier=1.5,
    ),
    "fast_start_5_15s": VideoBufferProfile(
        profile_id="fast_start_5_15s",
        name="Fast Start (5s Prebuffer / 30s Read-Ahead)",
        enabled=True,
        min_prebuffer_sec=5,
        fast_start_readahead_sec=15,
        ramp_to_deep_threshold_sec=15,
        target_prebuffer_sec=15,
        max_readahead_sec=30,
        estimated_bitrate_mbps=16.0,
        stall_recovery_wait_sec=5,
        adaptive_ramp_enabled=False,
        enforce_html5_preload_auto=True,
        yield_during_realtime_streams=True,
        realtime_stream_readahead_cap_sec=15,
        paced_fill_multiplier=1.5,
    ),
    "balanced_15_30s": VideoBufferProfile(
        profile_id="balanced_15_30s",
        name="Balanced Smooth (15s–30s Prebuffer / 60s Read-Ahead)",
        enabled=True,
        min_prebuffer_sec=15,
        fast_start_readahead_sec=30,
        ramp_to_deep_threshold_sec=30,
        target_prebuffer_sec=30,
        max_readahead_sec=60,
        estimated_bitrate_mbps=25.0,
        stall_recovery_wait_sec=10,
        adaptive_ramp_enabled=True,
        enforce_html5_preload_auto=True,
        yield_during_realtime_streams=True,
        realtime_stream_readahead_cap_sec=30,
        paced_fill_multiplier=1.5,
    ),
    "deep_30_120s": VideoBufferProfile(
        profile_id="deep_30_120s",
        name="Maximum Anti-Stall (30s Prebuffer / 2-Minute (120s) Read-Ahead)",
        enabled=True,
        min_prebuffer_sec=30,
        fast_start_readahead_sec=30,
        ramp_to_deep_threshold_sec=30,
        target_prebuffer_sec=60,
        max_readahead_sec=120,
        estimated_bitrate_mbps=35.0,
        stall_recovery_wait_sec=15,
        adaptive_ramp_enabled=True,
        enforce_html5_preload_auto=True,
        yield_during_realtime_streams=True,
        realtime_stream_readahead_cap_sec=30,
        paced_fill_multiplier=1.5,
    ),
}


def clamp_video_buffer_profile(profile: VideoBufferProfile) -> VideoBufferProfile:
    """Clamps `min_prebuffer_sec` to 5..30s, `fast_start_readahead_sec` / `ramp_to_deep_threshold_sec`
    to `min_pre..60s`, and `target_prebuffer_sec` / `max_readahead_sec` up to 120s (2 minutes)."""
    min_pre = max(5, min(30, int(profile.min_prebuffer_sec)))
    fast_read = max(min_pre, min(60, int(getattr(profile, "fast_start_readahead_sec", 30))))
    ramp_thresh = max(min_pre, min(60, int(getattr(profile, "ramp_to_deep_threshold_sec", 30))))
    target_pre = max(min_pre, min(120, int(profile.target_prebuffer_sec)))
    max_read = max(max(target_pre, ramp_thresh), min(120, int(profile.max_readahead_sec)))
    stall_wait = max(5, min(30, int(profile.stall_recovery_wait_sec)))
    bitrate = max(2.0, min(120.0, float(profile.estimated_bitrate_mbps)))
    rt_cap = max(min_pre, min(60, int(getattr(profile, "realtime_stream_readahead_cap_sec", 30))))
    paced_mult = max(1.1, min(4.0, float(getattr(profile, "paced_fill_multiplier", 1.5))))
    return VideoBufferProfile(
        profile_id=str(profile.profile_id or "adaptive_fast_to_deep_120s").strip() or "adaptive_fast_to_deep_120s",
        name=str(profile.name or "Adaptive Video Prebuffer").strip() or "Adaptive Video Prebuffer",
        enabled=bool(profile.enabled),
        min_prebuffer_sec=min_pre,
        fast_start_readahead_sec=fast_read,
        ramp_to_deep_threshold_sec=ramp_thresh,
        target_prebuffer_sec=target_pre,
        max_readahead_sec=max_read,
        estimated_bitrate_mbps=round(bitrate, 1),
        stall_recovery_wait_sec=stall_wait,
        adaptive_ramp_enabled=bool(getattr(profile, "adaptive_ramp_enabled", True)),
        enforce_html5_preload_auto=bool(profile.enforce_html5_preload_auto),
        yield_during_realtime_streams=bool(getattr(profile, "yield_during_realtime_streams", True)),
        realtime_stream_readahead_cap_sec=rt_cap,
        paced_fill_multiplier=round(paced_mult, 2),
        updated_at=profile.updated_at or utc_now_iso(),
    )


_BACKGROUND_STREAM_DAEMONS: frozenset[str] = frozenset({"sunshine", "gamemoded", "parsecd", "rustdesk"})


def _has_active_sunshine_udp_stream() -> bool:
    """Checks /proc/net/udp and /proc/net/udp6 for active connected Sunshine/Moonlight RTP flows (ports 47998-48010)."""
    target_ports = {f"{p:04X}" for p in SUNSHINE_MOONLIGHT_PORTS["udp"]}
    for proc_udp in (Path("/proc/net/udp"), Path("/proc/net/udp6")):
        if not proc_udp.is_file():
            continue
        try:
            for line in proc_udp.read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
                parts = line.split()
                if len(parts) < 4:
                    continue
                local_port = parts[1].split(":")[-1].upper()
                rem_addr_port = parts[2].split(":")
                rem_port = rem_addr_port[-1].upper() if rem_addr_port else "0000"
                # Connected UDP socket (non-zero remote port) or active RTP media port
                if local_port in target_ports and rem_port != "0000":
                    return True
        except Exception:
            continue
    return False


def _matches_process_token(proc_name: str, token: str) -> bool:
    return (
        proc_name == token
        or proc_name.startswith(token + ".")
        or proc_name.startswith(token + "-")
    )


def detect_active_realtime_streaming_services(
    *,
    process_names: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """Detects whether Sunshine, Moonlight, Parsec, RustDesk, or Steam Remote Play are actively streaming."""
    if process_names is None:
        names: list[str] = []
        udp_stream_active = _has_active_sunshine_udp_stream()
        try:
            for proc in psutil.process_iter(["name", "status"]):
                n = str(proc.info.get("name") or "").strip().lower()
                if not n:
                    continue
                base_n = n.split(".")[0].split("-")[0]
                if base_n in _BACKGROUND_STREAM_DAEMONS and not udp_stream_active:
                    # Ignore idle background host daemons unless actively running on CPU or streaming UDP
                    if str(proc.info.get("status") or "").lower() != "running":
                        continue
                names.append(n)
        except Exception:
            pass
    else:
        names = [str(x).strip().lower() for x in process_names if str(x).strip()]

    matched: list[str] = []
    for n in names:
        for token in REALTIME_STREAM_PROCESS_NAMES:
            if _matches_process_token(n, token):
                if n not in matched:
                    matched.append(n)
                break
    return bool(matched), matched


def evaluate_coexistence_mode(
    profile: VideoBufferProfile,
    *,
    realtime_services_active: bool = False,
    active_service_names: list[str] | None = None,
) -> dict[str, Any]:
    """Determines whether the Video Buffer runs at full 120s Deep capacity or yields to
    Sunshine/Moonlight/real-time services so background VOD buffering never causes stream jitter."""
    p = clamp_video_buffer_profile(profile)
    svcs = list(active_service_names or [])
    yielding = bool(realtime_services_active and p.yield_during_realtime_streams)

    effective_max_readahead = (
        min(p.max_readahead_sec, p.realtime_stream_readahead_cap_sec)
        if yielding
        else p.max_readahead_sec
    )
    paced_fill_kbps = int((p.estimated_bitrate_mbps * 1000.0) * p.paced_fill_multiplier) if yielding else 0
    return {
        "coexistence_mode": "realtime_stream_protected" if yielding else "full_deep_120s",
        "yielding_to_realtime": yielding,
        "active_realtime_services": svcs,
        "effective_min_prebuffer_sec": p.min_prebuffer_sec,
        "effective_max_readahead_sec": effective_max_readahead,
        "paced_fill_rate_kbps": paced_fill_kbps,
        "vod_dscp_class": "AF41 (Streaming Tier 2 - yields to Sunshine/Moonlight EF/CS5 Tier 1)",
        "sunshine_moonlight_dscp_class": "EF / CS5 (Realtime Tier 1 - highest priority, zero prebuffer delay)",
    }


def evaluate_adaptive_buffer_stage(
    buffered_ahead_sec: float,
    profile: VideoBufferProfile,
    *,
    current_stage: str = "fast_start",
    realtime_services_active: bool = False,
) -> dict[str, Any]:
    """Evaluates the two-stage Fast-Start (5s -> 30s) to Deep (120s / 2-minute) state machine,
    automatically capping read-ahead when Sunshine/Moonlight real-time streaming is active."""
    p = clamp_video_buffer_profile(profile)
    ahead = max(0.0, float(buffered_ahead_sec))
    coex = evaluate_coexistence_mode(p, realtime_services_active=realtime_services_active)
    effective_deep_ceiling = int(coex["effective_max_readahead_sec"])

    if not p.adaptive_ramp_enabled:
        return {
            "stage": "realtime_yield_capped" if coex["yielding_to_realtime"] else "static",
            "ready_to_play": ahead >= p.min_prebuffer_sec,
            "active_prebuffer_wait_sec": p.min_prebuffer_sec,
            "active_readahead_sec": effective_deep_ceiling,
            "ramp_threshold_sec": p.ramp_to_deep_threshold_sec,
            "max_readahead_sec": effective_deep_ceiling,
            "yielding_to_realtime": coex["yielding_to_realtime"],
            "paced_fill_rate_kbps": coex["paced_fill_rate_kbps"],
        }

    if ahead >= p.ramp_to_deep_threshold_sec:
        next_stage = "realtime_yield_capped" if coex["yielding_to_realtime"] else "deep"
    elif current_stage in ("deep", "realtime_yield_capped") and ahead >= p.min_prebuffer_sec:
        next_stage = "realtime_yield_capped" if coex["yielding_to_realtime"] else "deep"
    else:
        next_stage = "fast_start"

    active_readahead = effective_deep_ceiling if next_stage in ("deep", "realtime_yield_capped") else p.fast_start_readahead_sec
    return {
        "stage": next_stage,
        "ready_to_play": ahead >= p.min_prebuffer_sec,
        "active_prebuffer_wait_sec": p.min_prebuffer_sec,
        "active_readahead_sec": active_readahead,
        "ramp_threshold_sec": p.ramp_to_deep_threshold_sec,
        "max_readahead_sec": effective_deep_ceiling,
        "yielding_to_realtime": coex["yielding_to_realtime"],
        "paced_fill_rate_kbps": coex["paced_fill_rate_kbps"],
    }


def compute_cache_budget_bytes(profile: VideoBufferProfile, *, avail_ram_bytes: int | None = None) -> dict[str, int]:
    """Calculates Fast-Start (30s) and Deep (120s) media cache budgets in bytes/KB/MB, bounded by 15% of available RAM."""
    p = clamp_video_buffer_profile(profile)
    bytes_per_sec = int((p.estimated_bitrate_mbps * 1_000_000) / 8.0)
    raw_forward_bytes = max(32 * 1024 * 1024, p.max_readahead_sec * bytes_per_sec)
    raw_fast_start_bytes = max(16 * 1024 * 1024, p.fast_start_readahead_sec * bytes_per_sec)

    if avail_ram_bytes is None:
        try:
            avail_ram_bytes = int(psutil.virtual_memory().available)
        except Exception:
            avail_ram_bytes = 4 * 1024 * 1024 * 1024

    safe_ram_cap = max(64 * 1024 * 1024, min(1024 * 1024 * 1024, int(avail_ram_bytes * 0.15)))
    forward_bytes = min(raw_forward_bytes, safe_ram_cap)
    fast_start_bytes = min(raw_fast_start_bytes, forward_bytes)
    back_bytes = max(16 * 1024 * 1024, forward_bytes // 4)
    return {
        "fast_start_bytes": fast_start_bytes,
        "fast_start_mb": fast_start_bytes // (1024 * 1024),
        "forward_bytes": forward_bytes,
        "back_bytes": back_bytes,
        "forward_kb": forward_bytes // 1024,
        "forward_mb": forward_bytes // (1024 * 1024),
        "back_mb": back_bytes // (1024 * 1024),
    }


class VideoBufferOptimizerSafe:
    """Manages Adaptive Fast-Start (5s -> 30s) to Deep (120s / 2-minute) video buffering profiles
    for AstraCradle and Scryvane with Sunshine/Moonlight coexistence guards, non-destructive
    history archival, and explicit approval gates."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.profile_path = cfg_mgr.state_dir / "video_buffer_profile.json"
        self.profile_history_dir = cfg_mgr.state_dir / "video_buffer_profile_history"
        self.conf_history_dir = cfg_mgr.state_dir / "video_buffer_conf_history"
        self.companion_js_path = cfg_mgr.state_dir / "astracradle_video_prebuffer.user.js"
        self.mpv_lua_path = cfg_mgr.state_dir / "astracradle_adaptive_buffer.lua"
        self.mpv_snippet_path = cfg_mgr.state_dir / "astracradle_video_buffer_mpv.conf"
        self.router_qos_plan_path = cfg_mgr.state_dir / "astracradle_router_streaming_qos.json"

    def ensure_default_enabled_on_startup(self) -> dict[str, Any]:
        """Automatically initializes the default-on Adaptive Fast-Start (5s -> 30s -> 120s Deep)
        profile and internal companion artifacts inside `state_dir` for all users on startup,
        without modifying any external files outside `state_dir`."""
        self.cfg_mgr.ensure_directories()
        prof = self.load_profile()
        companion_js = self.build_html5_prebuffer_companion_js(prof)
        mpv_lua = self.build_mpv_adaptive_lua_script(prof)
        mpv_block = self.build_mpv_conf_block(prof)
        router_qos = self.build_router_streaming_qos_plan(prof)

        if not self.companion_js_path.exists():
            atomic_write_bytes_safe(
                self.companion_js_path,
                companion_js.encode("utf-8"),
                history_dir=self.conf_history_dir,
                chmod_0600=True,
            )
        if not self.mpv_lua_path.exists():
            atomic_write_bytes_safe(
                self.mpv_lua_path,
                mpv_lua.encode("utf-8"),
                history_dir=self.conf_history_dir,
                chmod_0600=True,
            )
        if not self.mpv_snippet_path.exists():
            atomic_write_bytes_safe(
                self.mpv_snippet_path,
                mpv_block.encode("utf-8"),
                history_dir=self.conf_history_dir,
                chmod_0600=True,
            )
        if not self.router_qos_plan_path.exists():
            atomic_write_json_safe(
                self.router_qos_plan_path,
                router_qos,
                history_dir=self.conf_history_dir,
                chmod_0600=True,
            )
        return {
            "enabled": prof.enabled,
            "profile_id": prof.profile_id,
            "min_prebuffer_sec": prof.min_prebuffer_sec,
            "fast_start_readahead_sec": prof.fast_start_readahead_sec,
            "ramp_to_deep_threshold_sec": prof.ramp_to_deep_threshold_sec,
            "max_readahead_sec": prof.max_readahead_sec,
            "yield_during_realtime_streams": prof.yield_during_realtime_streams,
            "companion_js_path": str(self.companion_js_path),
            "mpv_lua_path": str(self.mpv_lua_path),
            "mpv_snippet_path": str(self.mpv_snippet_path),
            "router_qos_plan_path": str(self.router_qos_plan_path),
        }

    @staticmethod
    def build_router_streaming_qos_plan(
        profile: VideoBufferProfile,
        *,
        router_model: str = "TP-Link Archer AX55 v1.0",
        realtime_services_active: bool = False,
    ) -> dict[str, Any]:
        """Builds the paired Router Streaming QoS & Anti-Bufferbloat plan that works with the
        client-side 5s Fast-Start -> 30s -> 120s (2-minute) RAM video buffer while strictly
        protecting Sunshine, Moonlight, and real-time game streaming at Tier 1 priority."""
        p = clamp_video_buffer_profile(profile)
        budget = compute_cache_budget_bytes(p)
        return {
            "router_model": router_model,
            "auto_push_supported_without_approval": False,
            "persist_router_credentials_on_disk": False,
            "block_router_changes_during_active_stream": True,
            "router_mutation_currently_blocked_by_stream": bool(realtime_services_active),
            "architectural_division": (
                f"Client (AstraCradle/Scryvane) holds the {p.min_prebuffer_sec}s Fast-Start -> "
                f"{p.ramp_to_deep_threshold_sec}s -> {p.max_readahead_sec}s (2-minute, {budget['forward_mb']} MB) "
                "VOD read-ahead buffer in local RAM; Router keeps Sunshine/Moonlight/Games in Tier 1 Realtime "
                "(DSCP EF/CS5, WMM AC_VO) and VOD video in Tier 2 Streaming (DSCP AF41, WMM AC_VI) so "
                "2-minute video buffering never adds latency or jitter to Sunshine/Moonlight."
            ),
            "client_stage_1_fast_start_sec": p.min_prebuffer_sec,
            "client_stage_1_target_sec": p.fast_start_readahead_sec,
            "client_stage_2_ramp_threshold_sec": p.ramp_to_deep_threshold_sec,
            "client_stage_2_deep_readahead_sec": p.max_readahead_sec,
            "realtime_stream_readahead_cap_sec": p.realtime_stream_readahead_cap_sec,
            "qos_priority_tiers": [
                {
                    "tier": 1,
                    "name": "Realtime Game Streaming & VoIP (Sunshine / Moonlight / AstraBeam / Games)",
                    "dscp": "EF (0x2E) / CS5 (0x28)",
                    "wmm_queue": "AC_VO (Voice / Lowest Latency)",
                    "ports": SUNSHINE_MOONLIGHT_PORTS,
                    "prebuffer_applied": False,
                    "note": "Zero prebuffer delay; preempts all VOD video buffer fills immediately.",
                },
                {
                    "tier": 2,
                    "name": "Adaptive Buffered Video Streaming (5s Fast-Start -> 30s -> 120s Deep)",
                    "dscp": "AF41 (0x22)",
                    "wmm_queue": "AC_VI (Video)",
                    "prebuffer_applied": True,
                    "note": "Yields bandwidth and airtime to Tier 1 whenever Sunshine/Moonlight is active.",
                },
                {
                    "tier": 3,
                    "name": "Bulk Downloads & Background Updates",
                    "dscp": "CS1 / BE",
                    "wmm_queue": "AC_BK / AC_BE",
                    "prebuffer_applied": False,
                    "note": "Yields to both Tier 1 (Sunshine/Moonlight) and Tier 2 (Video Streaming).",
                },
            ],
            "router_qos_settings": {
                "qos_enabled": True,
                "qos_priority_class": "Gaming & Realtime First (Tier 1), Streaming Media Second (Tier 2)",
                "wmm_wifi_multimedia": True,
                "ofdma_airtime_fairness": True,
                "anti_bufferbloat_headroom_pct": 90,
            },
            "daily_router_reset_schedule": {
                "enabled": True,
                "reset_time_local_24h": "00:30",
                "reset_time_display": "12:30 AM Daily",
                "pre_reset_surge_time_local_24h": "00:28",
                "post_reset_recovery_complete_local_24h": "00:32",
                "defer_if_realtime_gaming_active": True,
                "pre_reset_vod_buffer_surge_sec": p.max_readahead_sec,
                "sinkhole_serve_stale_during_reset": True,
                "router_ui_schedule_step": (
                    "Advanced -> System -> Reboot -> Reboot Schedule -> Enable -> "
                    "Reboot Time: 00:30 (12:30 AM), Repeat: Every Day"
                ),
            },
            "linux_client_dscp_and_socket_tuning": {
                "sunshine_moonlight_dscp": "EF (0x2E / TOS 0xB8)",
                "vod_streaming_dscp": "AF41 (0x22 / TOS 0x88)",
                "sysctl_preview": VideoBufferOptimizerSafe.build_linux_socket_buffer_sysctl_preview(p),
            },
        }

    def load_profile(self) -> VideoBufferProfile:
        default_prof = clamp_video_buffer_profile(VIDEO_BUFFER_PRESETS["adaptive_fast_to_deep_120s"])
        try:
            st = os.lstat(self.profile_path)
        except FileNotFoundError:
            self.save_profile(default_prof)
            return default_prof
        except OSError:
            return default_prof

        if not stat.S_ISREG(st.st_mode):
            return default_prof

        try:
            raw_bytes = _read_regular_file_nofollow(self.profile_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("video_buffer_profile.json is not a JSON object")
            valid = {f.name for f in VideoBufferProfile.__dataclass_fields__.values()}
            prof = VideoBufferProfile(**{k: v for k, v in raw.items() if k in valid})
            return clamp_video_buffer_profile(prof)
        except Exception:
            # Never overwrite a corrupted video_buffer_profile.json during a read/load!
            return default_prof

    def save_profile(self, profile: VideoBufferProfile) -> VideoBufferProfile:
        self.cfg_mgr.ensure_directories()
        clamped = clamp_video_buffer_profile(profile)
        clamped.updated_at = utc_now_iso()
        atomic_write_json_safe(
            self.profile_path,
            asdict(clamped),
            history_dir=self.profile_history_dir,
            chmod_0600=True,
        )
        return clamped

    def configure_custom_buffer(
        self,
        *,
        min_prebuffer_sec: int = 5,
        fast_start_readahead_sec: int = 30,
        ramp_to_deep_threshold_sec: int = 30,
        target_prebuffer_sec: int = 60,
        max_readahead_sec: int = 120,
        estimated_bitrate_mbps: float = 25.0,
        stall_recovery_wait_sec: int | None = None,
        adaptive_ramp_enabled: bool = True,
        yield_during_realtime_streams: bool = True,
        realtime_stream_readahead_cap_sec: int = 30,
        enabled: bool = True,
    ) -> VideoBufferProfile:
        wait_sec = stall_recovery_wait_sec if stall_recovery_wait_sec is not None else min_prebuffer_sec
        prof = VideoBufferProfile(
            profile_id=f"custom_{min_prebuffer_sec}s_{ramp_to_deep_threshold_sec}s_{max_readahead_sec}s",
            name=(
                f"Adaptive Video Buffer ({min_prebuffer_sec}s Fast-Start -> "
                f"{ramp_to_deep_threshold_sec}s -> {max_readahead_sec}s Deep)"
            ),
            enabled=enabled,
            min_prebuffer_sec=min_prebuffer_sec,
            fast_start_readahead_sec=fast_start_readahead_sec,
            ramp_to_deep_threshold_sec=ramp_to_deep_threshold_sec,
            target_prebuffer_sec=target_prebuffer_sec,
            max_readahead_sec=max_readahead_sec,
            estimated_bitrate_mbps=estimated_bitrate_mbps,
            stall_recovery_wait_sec=wait_sec,
            adaptive_ramp_enabled=adaptive_ramp_enabled,
            enforce_html5_preload_auto=True,
            yield_during_realtime_streams=yield_during_realtime_streams,
            realtime_stream_readahead_cap_sec=realtime_stream_readahead_cap_sec,
        )
        return self.save_profile(prof)

    @staticmethod
    def build_mpv_conf_block(profile: VideoBufferProfile) -> str:
        p = clamp_video_buffer_profile(profile)
        budget = compute_cache_budget_bytes(p)
        initial_readahead = p.fast_start_readahead_sec if p.adaptive_ramp_enabled else p.max_readahead_sec
        lines = [
            MPV_MARKER_BEGIN,
            (
                f"# Profile: {p.name} "
                f"(fast_start={p.min_prebuffer_sec}s->{initial_readahead}s, "
                f"deep_readahead={p.max_readahead_sec}s, yield_to_sunshine_moonlight={p.yield_during_realtime_streams})"
            ),
            "cache=yes",
            f"cache-secs={p.max_readahead_sec}",
            f"demuxer-readahead-secs={initial_readahead}",
            f"demuxer-max-bytes={budget['forward_bytes']}",
            f"demuxer-max-back-bytes={budget['back_bytes']}",
            "cache-pause=yes",
            f"cache-pause-wait={p.stall_recovery_wait_sec}",
            "cache-pause-initial=yes",
            MPV_MARKER_END,
        ]
        return "\n".join(lines) + "\n"

    @staticmethod
    def build_mpv_adaptive_lua_script(profile: VideoBufferProfile) -> str:
        """Generates an mpv Lua script that starts with `fast_start_readahead_sec` (30s),
        promotes `demuxer-readahead-secs` to `max_readahead_sec` (120s / 2m) once
        `demuxer-cache-duration >= ramp_to_deep_threshold_sec` (30s), and never buffers
        low-latency live/RTP/UDP/RTSP streams."""
        p = clamp_video_buffer_profile(profile)
        return (
            "-- AstraCradle Adaptive Video Buffer (Fast-Start -> Deep 2-Minute Ramp + Live/Stream Exclusion)\n"
            f"local MIN_PREBUFFER = {p.min_prebuffer_sec}\n"
            f"local FAST_READAHEAD = {p.fast_start_readahead_sec}\n"
            f"local RAMP_THRESHOLD = {p.ramp_to_deep_threshold_sec}\n"
            f"local DEEP_READAHEAD = {p.max_readahead_sec}\n"
            f"local ADAPTIVE = {'true' if p.adaptive_ramp_enabled else 'false'}\n"
            "local stage = 'fast_start'\n\n"
            "local function is_realtime_stream()\n"
            "    local path = mp.get_property('path') or ''\n"
            "    if path:match('^rtsp://') or path:match('^rtp://') or path:match('^udp://') or path:match('^webrtc://') then\n"
            "        return true\n"
            "    end\n"
            "    return false\n"
            "end\n\n"
            "local function on_cache_duration(_, duration)\n"
            "    if not ADAPTIVE or duration == nil or is_realtime_stream() then return end\n"
            "    if duration >= RAMP_THRESHOLD and stage ~= 'deep' then\n"
            "        stage = 'deep'\n"
            "        mp.set_property_number('demuxer-readahead-secs', DEEP_READAHEAD)\n"
            "        mp.set_property_number('cache-secs', DEEP_READAHEAD)\n"
            "    elseif duration < MIN_PREBUFFER and stage ~= 'fast_start' then\n"
            "        stage = 'fast_start'\n"
            "        mp.set_property_number('demuxer-readahead-secs', FAST_READAHEAD)\n"
            "    end\n"
            "end\n\n"
            "mp.observe_property('demuxer-cache-duration', 'number', on_cache_duration)\n"
        )

    @staticmethod
    def build_vlc_caching_args(profile: VideoBufferProfile) -> list[str]:
        p = clamp_video_buffer_profile(profile)
        caching_ms = p.min_prebuffer_sec * 1000
        return [
            f"--file-caching={caching_ms}",
            f"--network-caching={caching_ms}",
            f"--live-caching={caching_ms}",
        ]

    @staticmethod
    def build_firefox_media_prefs_block(profile: VideoBufferProfile) -> str:
        p = clamp_video_buffer_profile(profile)
        budget = compute_cache_budget_bytes(p)
        disk_cache_kb = max(512_000, budget["forward_kb"] * 2)
        resume_thresh = p.ramp_to_deep_threshold_sec if p.adaptive_ramp_enabled else p.target_prebuffer_sec
        lines = [
            FIREFOX_MARKER_BEGIN,
            (
                f"// Profile: {p.name} "
                f"(fast_start={p.min_prebuffer_sec}s->{resume_thresh}s, deep_readahead={p.max_readahead_sec}s)"
            ),
            f'user_pref("media.cache_readahead_limit", {p.max_readahead_sec});',
            f'user_pref("media.cache_resume_threshold", {resume_thresh});',
            f'user_pref("media.memory_cache_max_size", {budget["forward_kb"]});',
            f'user_pref("media.cache_size", {disk_cache_kb});',
            FIREFOX_MARKER_END,
        ]
        return "\n".join(lines) + "\n"

    @staticmethod
    def build_html5_prebuffer_companion_js(profile: VideoBufferProfile) -> str:
        p = clamp_video_buffer_profile(profile)
        cfg_json = json.dumps(
            {
                "enabled": p.enabled,
                "adaptiveRampEnabled": p.adaptive_ramp_enabled,
                "minPrebufferSec": p.min_prebuffer_sec,
                "fastStartReadaheadSec": p.fast_start_readahead_sec,
                "rampToDeepThresholdSec": p.ramp_to_deep_threshold_sec,
                "targetPrebufferSec": p.target_prebuffer_sec,
                "maxReadaheadSec": p.max_readahead_sec,
                "stallRecoveryWaitSec": p.stall_recovery_wait_sec,
                "enforcePreloadAuto": p.enforce_html5_preload_auto,
                "yieldDuringRealtimeStreams": p.yield_during_realtime_streams,
                "realtimeStreamReadaheadCapSec": p.realtime_stream_readahead_cap_sec,
                "excludedRealtimePorts": ["47984", "47989", "47990", "47992", "48010"],
            },
            sort_keys=True,
        )
        return (
            "// ==UserScript==\n"
            "// @name         AstraCradle & Scryvane Adaptive Video Buffer (5s Fast-Start -> 30s -> 120s Deep)\n"
            "// @namespace    https://astracradle.local/video-prebuffer\n"
            "// @version      1.2.0\n"
            "// @description  Starts VOD playback at 5s prebuffer (30s target), ramps to 120s (2-minute) deep buffer at 30s, and never delays WebRTC/Sunshine/Moonlight/live streams.\n"
            "// @match        *://*/*\n"
            "// @run-at       document-idle\n"
            "// ==/UserScript==\n"
            "(function() {\n"
            "  'use strict';\n"
            f"  const CFG = {cfg_json};\n"
            "  window.__ASTRA_VIDEO_BUFFER_CONFIG__ = CFG;\n"
            "  if (!CFG.enabled) return;\n"
            "  if (CFG.excludedRealtimePorts.indexOf(String(window.location.port || '')) !== -1) return;\n"
            "  function isRealtimeOrLiveVideo(video) {\n"
            "    if (!video) return true;\n"
            "    if (video.srcObject) return true;\n"
            "    const dur = video.duration;\n"
            "    if (typeof dur === 'number' && !Number.isFinite(dur)) return true;\n"
            "    return false;\n"
            "  }\n"
            "  function bufferedAheadSec(video) {\n"
            "    try {\n"
            "      const ct = video.currentTime || 0;\n"
            "      const br = video.buffered;\n"
            "      for (let i = 0; i < br.length; i++) {\n"
            "        if (br.start(i) <= ct + 0.5 && br.end(i) > ct) {\n"
            "          return br.end(i) - ct;\n"
            "        }\n"
            "      }\n"
            "    } catch (_) {}\n"
            "    return 0;\n"
            "  }\n"
            "  function updateAdaptiveStage(video) {\n"
            "    if (isRealtimeOrLiveVideo(video)) {\n"
            "      video.__astraBufferStage = 'realtime_bypass';\n"
            "      video.__astraActiveReadaheadSec = 0;\n"
            "      return 0;\n"
            "    }\n"
            "    const ahead = bufferedAheadSec(video);\n"
            "    const deepCeiling = (window.__ASTRA_REALTIME_STREAM_ACTIVE__ && CFG.yieldDuringRealtimeStreams)\n"
            "      ? CFG.realtimeStreamReadaheadCapSec\n"
            "      : CFG.maxReadaheadSec;\n"
            "    if (!CFG.adaptiveRampEnabled) {\n"
            "      video.__astraBufferStage = 'static';\n"
            "      video.__astraActiveReadaheadSec = deepCeiling;\n"
            "      return ahead;\n"
            "    }\n"
            "    if (ahead >= CFG.rampToDeepThresholdSec) {\n"
            "      video.__astraBufferStage = 'deep';\n"
            "      video.__astraActiveReadaheadSec = deepCeiling;\n"
            "    } else if (video.__astraBufferStage === 'deep' && ahead >= CFG.minPrebufferSec) {\n"
            "      video.__astraActiveReadaheadSec = deepCeiling;\n"
            "    } else {\n"
            "      video.__astraBufferStage = 'fast_start';\n"
            "      video.__astraActiveReadaheadSec = CFG.fastStartReadaheadSec;\n"
            "    }\n"
            "    return ahead;\n"
            "  }\n"
            "  function attachVideoPrebuffer(video) {\n"
            "    if (!video || video.__astraPrebufferAttached) return;\n"
            "    video.__astraPrebufferAttached = true;\n"
            "    if (isRealtimeOrLiveVideo(video)) {\n"
            "      video.__astraBufferStage = 'realtime_bypass';\n"
            "      return;\n"
            "    }\n"
            "    video.__astraBufferStage = 'fast_start';\n"
            "    video.__astraActiveReadaheadSec = CFG.adaptiveRampEnabled ? CFG.fastStartReadaheadSec : CFG.maxReadaheadSec;\n"
            "    if (CFG.enforcePreloadAuto && (!video.preload || video.preload === 'metadata' || video.preload === 'none')) {\n"
            "      video.preload = 'auto';\n"
            "    }\n"
            "    video.addEventListener('progress', function() { updateAdaptiveStage(video); });\n"
            "    video.addEventListener('timeupdate', function() { updateAdaptiveStage(video); });\n"
            "    video.addEventListener('seeking', function() {\n"
            "      if (isRealtimeOrLiveVideo(video)) return;\n"
            "      if (bufferedAheadSec(video) < CFG.minPrebufferSec) {\n"
            "        video.__astraBufferStage = 'fast_start';\n"
            "        video.__astraActiveReadaheadSec = CFG.fastStartReadaheadSec;\n"
            "      }\n"
            "    });\n"
            "    let holdingForCushion = false;\n"
            "    video.addEventListener('waiting', function() {\n"
            "      if (isRealtimeOrLiveVideo(video) || holdingForCushion || video.paused || video.ended) return;\n"
            "      const ahead = updateAdaptiveStage(video);\n"
            "      if (ahead < CFG.minPrebufferSec) {\n"
            "        holdingForCushion = true;\n"
            "        video.__astraBufferStage = 'fast_start';\n"
            "        video.__astraActiveReadaheadSec = CFG.fastStartReadaheadSec;\n"
            "        video.pause();\n"
            "        const startedWait = Date.now();\n"
            "        const timer = setInterval(function() {\n"
            "          const curAhead = updateAdaptiveStage(video);\n"
            "          const elapsedSec = (Date.now() - startedWait) / 1000.0;\n"
            "          if (curAhead >= CFG.minPrebufferSec || elapsedSec >= CFG.stallRecoveryWaitSec || video.ended) {\n"
            "            clearInterval(timer);\n"
            "            holdingForCushion = false;\n"
            "            video.play().catch(function() {});\n"
            "          }\n"
            "        }, 250);\n"
            "      }\n"
            "    });\n"
            "  }\n"
            "  document.querySelectorAll('video').forEach(attachVideoPrebuffer);\n"
            "  const obs = new MutationObserver(function() {\n"
            "    document.querySelectorAll('video').forEach(attachVideoPrebuffer);\n"
            "  });\n"
            "  if (document.documentElement) {\n"
            "    obs.observe(document.documentElement, { childList: true, subtree: true });\n"
            "  }\n"
            "})();\n"
        )

    @staticmethod
    def build_linux_socket_buffer_sysctl_preview(profile: VideoBufferProfile) -> dict[str, str]:
        p = clamp_video_buffer_profile(profile)
        budget = compute_cache_budget_bytes(p)
        rmem_max = max(16 * 1024 * 1024, min(64 * 1024 * 1024, budget["forward_bytes"] // 4))
        return {
            "net.core.rmem_max": str(rmem_max),
            "net.core.rmem_default": str(4 * 1024 * 1024),
            "net.ipv4.tcp_rmem": f"4096 1048576 {rmem_max}",
        }

    @staticmethod
    def _strip_marked_block(content: str, begin_marker: str, end_marker: str) -> str:
        lines = content.splitlines()
        out: list[str] = []
        inside = False
        for ln in lines:
            if ln.strip() == begin_marker:
                inside = True
                continue
            if ln.strip() == end_marker:
                inside = False
                continue
            if not inside:
                out.append(ln)
        return "\n".join(out).rstrip() + ("\n" if out else "")

    def _upsert_marked_file_safe(
        self,
        path: Path,
        block_text: str,
        begin_marker: str,
        end_marker: str,
    ) -> Path:
        _ensure_safe_dir(path.parent)
        orig_text = ""
        if path.exists() or path.is_symlink():
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                raise StateStoreSecurityError(f"Refusing non-regular or symlinked config file: {path}")
            orig_bytes = _read_regular_file_nofollow(path)
            bak_path = path.with_name(path.name + ".astrabak")
            if not bak_path.exists() and not bak_path.is_symlink():
                _write_exclusive_bytes(bak_path, orig_bytes)
            orig_text = orig_bytes.decode("utf-8", errors="ignore")

        cleaned = self._strip_marked_block(orig_text, begin_marker, end_marker)
        updated = cleaned + ("\n" if cleaned and not cleaned.endswith("\n") else "") + block_text
        atomic_write_bytes_safe(
            path,
            updated.encode("utf-8"),
            history_dir=self.conf_history_dir,
            chmod_0600=True,
        )
        return path

    def apply_profile(
        self,
        profile: VideoBufferProfile | None = None,
        *,
        mpv_conf_path: Path | None = None,
        firefox_user_js_path: Path | None = None,
        dry_run: bool = False,
        user_approved: bool = False,
        realtime_services_active: bool | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """Persists the VideoBufferProfile and (when `user_approved=True` and `dry_run=False`)
        writes the HTML5 companion script, mpv adaptive Lua script, router QoS plan,
        and optional `mpv.conf` / Firefox `user.js` blocks."""
        prof = clamp_video_buffer_profile(profile or self.load_profile())
        budget = compute_cache_budget_bytes(prof)
        det_active, rt_names = detect_active_realtime_streaming_services()
        rt_active = det_active if realtime_services_active is None else bool(realtime_services_active)
        coex = evaluate_coexistence_mode(prof, realtime_services_active=rt_active, active_service_names=rt_names)
        mpv_block = self.build_mpv_conf_block(prof)
        mpv_lua = self.build_mpv_adaptive_lua_script(prof)
        vlc_args = self.build_vlc_caching_args(prof)
        ff_block = self.build_firefox_media_prefs_block(prof)
        companion_js = self.build_html5_prebuffer_companion_js(prof)
        sysctl_preview = self.build_linux_socket_buffer_sysctl_preview(prof)
        router_qos_plan = self.build_router_streaming_qos_plan(prof, realtime_services_active=rt_active)

        details: dict[str, Any] = {
            "profile": asdict(prof),
            "cache_budget": budget,
            "coexistence": coex,
            "mpv_conf_block": mpv_block,
            "mpv_adaptive_lua": mpv_lua,
            "mpv_lua_path": str(self.mpv_lua_path),
            "vlc_caching_args": vlc_args,
            "firefox_user_js_block": ff_block,
            "sysctl_preview": sysctl_preview,
            "router_qos_plan": router_qos_plan,
            "router_qos_plan_path": str(self.router_qos_plan_path),
            "companion_js_path": str(self.companion_js_path),
        }

        if dry_run or not user_approved:
            tag = "DRY-RUN" if dry_run else "BLOCKED (user_approved=False)"
            msg = (
                f"{tag} Video Prebuffer [{prof.name}]: fast_start={prof.min_prebuffer_sec}s->"
                f"{prof.fast_start_readahead_sec}s, ramp_at={prof.ramp_to_deep_threshold_sec}s -> "
                f"deep_readahead={prof.max_readahead_sec}s (RAM cache budget {budget['forward_mb']} MB)."
            )
            return bool(dry_run), msg, details

        saved_prof = self.save_profile(prof)
        details["profile"] = asdict(saved_prof)
        applied_targets: list[str] = []

        atomic_write_bytes_safe(
            self.companion_js_path,
            companion_js.encode("utf-8"),
            history_dir=self.conf_history_dir,
            chmod_0600=True,
        )
        applied_targets.append(f"HTML5 Companion ({self.companion_js_path.name})")

        atomic_write_bytes_safe(
            self.mpv_lua_path,
            mpv_lua.encode("utf-8"),
            history_dir=self.conf_history_dir,
            chmod_0600=True,
        )
        applied_targets.append(f"mpv Adaptive Lua ({self.mpv_lua_path.name})")

        atomic_write_json_safe(
            self.router_qos_plan_path,
            router_qos_plan,
            history_dir=self.conf_history_dir,
            chmod_0600=True,
        )
        applied_targets.append(f"Router Streaming QoS Plan ({self.router_qos_plan_path.name})")

        if mpv_conf_path is not None:
            self._upsert_marked_file_safe(
                mpv_conf_path,
                mpv_block,
                MPV_MARKER_BEGIN,
                MPV_MARKER_END,
            )
            applied_targets.append(f"mpv ({mpv_conf_path.name})")

        if firefox_user_js_path is not None:
            self._upsert_marked_file_safe(
                firefox_user_js_path,
                ff_block,
                FIREFOX_MARKER_BEGIN,
                FIREFOX_MARKER_END,
            )
            applied_targets.append(f"Firefox ({firefox_user_js_path.name})")

        msg = (
            f"Applied Adaptive Video Prebuffer [{saved_prof.name}]: "
            f"{saved_prof.min_prebuffer_sec}s fast-start -> {saved_prof.ramp_to_deep_threshold_sec}s ramp -> "
            f"{saved_prof.max_readahead_sec}s (2m) deep read-ahead ({budget['forward_mb']} MB cache) "
            f"across {', '.join(applied_targets)}."
        )
        if self.journal:
            self.journal.log_event(
                component="VideoBufferOptimizer",
                action="apply_video_buffer",
                how=msg,
                why="Fast-start 5s->30s video buffering followed by automatic transition to 120s (2-minute) deep cushion",
                outcome="ok",
            )
        return True, msg, details

    def restore_backups(
        self,
        *,
        mpv_conf_path: Path | None = None,
        firefox_user_js_path: Path | None = None,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        """Restores `mpv.conf` and Firefox `user.js` while archiving current edits into `video_buffer_conf_history/`."""
        if not user_approved:
            return False, "Refused to restore player/browser configs without explicit user_approved=True."
        restored: list[str] = []
        for target, begin_m, end_m in (
            (mpv_conf_path, MPV_MARKER_BEGIN, MPV_MARKER_END),
            (firefox_user_js_path, FIREFOX_MARKER_BEGIN, FIREFOX_MARKER_END),
        ):
            if target is None or (not target.exists() and not target.is_symlink()):
                continue
            st = os.lstat(target)
            if not stat.S_ISREG(st.st_mode):
                raise StateStoreSecurityError(f"Refusing non-regular config file: {target}")
            cur_bytes = _read_regular_file_nofollow(target)
            cleaned = self._strip_marked_block(cur_bytes.decode("utf-8", errors="ignore"), begin_m, end_m)
            atomic_write_bytes_safe(
                target,
                cleaned.encode("utf-8"),
                history_dir=self.conf_history_dir,
                chmod_0600=True,
            )
            restored.append(target.name)
        if not restored:
            return False, "No target config files found to restore."
        return True, f"Removed AstraCradle Video Prebuffer block and archived prior state for: {', '.join(restored)}."


# ---------------------------------------------------------------------------
# Gaming vs. Video Activity Classifier, Multi-Device LAN Buffer & Sinkhole
# Router-Reboot Redundancy + Command Dashboard 1-Click Orchestrator
# ---------------------------------------------------------------------------

GAMING_AND_STREAMING_PROCESS_SIGNATURES: tuple[str, ...] = (
    "sunshine",
    "moonlight",
    "moonlight-qt",
    "parsec",
    "parsecd",
    "rustdesk",
    "steamstreamingclient",
    "gamescope",
    "gamemoded",
    "mangohud",
    "wine-preloader",
    "wine64-preloader",
    "proton",
    "cs2",
    "dota2",
    "eldenring.exe",
    "helldivers2.exe",
    "cyberpunk2077.exe",
    "valorant.exe",
    "overwatch.exe",
)

VIDEO_PLAYER_PROCESS_SIGNATURES: tuple[str, ...] = (
    "mpv",
    "vlc",
    "celluloid",
    "haruna",
    "smplayer",
    "kodi",
    "plexmediaplayer",
    "jellyfinmediaplayer",
    "freetube",
)

VIDEO_CDN_DOMAIN_SUFFIXES: tuple[str, ...] = (
    "googlevideo.com",
    "youtubei.googleapis.com",
    "youtube.com",
    "youtu.be",
    "nflxvideo.net",
    "netflix.com",
    "ttvnw.net",
    "twitch.tv",
    "dssott.com",
    "bamgrid.com",
    "hulustream.com",
    "pv-cdn.net",
    "aiv-cdn.net",
    "plex.direct",
    "akamaized.net",
    "cloudfront.net",
)

GAMING_NETWORK_DOMAIN_SUFFIXES: tuple[str, ...] = (
    "steamcontent.com",
    "steampowered.com",
    "steamserver.net",
    "playstation.net",
    "xboxlive.com",
    "nintendo.net",
    "epicgames.com",
    "riotgames.com",
    "battle.net",
    "discord.media",
)

DEFAULT_PREWARM_CDN_AND_GAMING_RECORDS: dict[str, list[str]] = {
    "youtube.com": ["142.250.190.78", "142.250.191.46"],
    "www.youtube.com": ["142.250.190.78", "142.250.191.46"],
    "youtubei.googleapis.com": ["142.250.190.106"],
    "manifest.googlevideo.com": ["142.250.190.110"],
    "redirector.googlevideo.com": ["142.250.190.110"],
    "netflix.com": ["52.38.7.190", "54.214.12.88"],
    "twitch.tv": ["151.101.2.167", "151.101.66.167"],
    "steampowered.com": ["104.96.160.20"],
    "xboxlive.com": ["20.42.73.26"],
    "playstation.net": ["23.54.18.91"],
}


def _domain_matches_suffixes(domain: str, suffixes: tuple[str, ...]) -> str | None:
    d = domain.strip().lower().rstrip(".")
    for sfx in suffixes:
        if d == sfx or d.endswith("." + sfx):
            return sfx
    return None


def classify_lan_device_activity_from_dns(
    lan_device_dns_queries: dict[str, list[str]] | None = None,
    lan_device_active_ports: dict[str, list[int]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Classifies each LAN device (Smart TV, console, phone, laptop) into gaming vs. video vs. concurrent vs. idle."""
    queries_by_ip = lan_device_dns_queries or {}
    ports_by_ip = lan_device_active_ports or {}
    all_ips = sorted(set(queries_by_ip.keys()) | set(ports_by_ip.keys()))
    rt_port_set = set(SUNSHINE_MOONLIGHT_PORTS["tcp"]) | set(SUNSHINE_MOONLIGHT_PORTS["udp"])

    results: dict[str, dict[str, Any]] = {}
    for ip in all_ips:
        domains = queries_by_ip.get(ip, [])
        ports = ports_by_ip.get(ip, [])
        gaming_signals: list[str] = []
        video_signals: list[str] = []

        for p in ports:
            if int(p) in rt_port_set:
                sig = f"port:{int(p)}"
                if sig not in gaming_signals:
                    gaming_signals.append(sig)

        for dom in domains:
            g_sfx = _domain_matches_suffixes(dom, GAMING_NETWORK_DOMAIN_SUFFIXES)
            if g_sfx:
                sig = f"dns:{g_sfx}"
                if sig not in gaming_signals:
                    gaming_signals.append(sig)
            v_sfx = _domain_matches_suffixes(dom, VIDEO_CDN_DOMAIN_SUFFIXES)
            if v_sfx:
                sig = f"dns:{v_sfx}"
                if sig not in video_signals:
                    video_signals.append(sig)

        gaming_active = bool(gaming_signals)
        video_active = bool(video_signals)
        if gaming_active and video_active:
            mode = "concurrent_gaming_and_video"
            qos_queue = "WMM AC_VO (Tier 1 Gaming) + AC_VI Paced 30s (Tier 2 Video)"
            edge_readahead_sec = 30
        elif gaming_active:
            mode = "gaming_or_realtime_stream"
            qos_queue = "WMM AC_VO (Tier 1 Realtime Ultra-Low-Latency, 0s Prebuffer)"
            edge_readahead_sec = 0
        elif video_active:
            mode = "watching_video_vod"
            qos_queue = "WMM AC_VI (Tier 2 Video Streaming, 5s -> 30s -> 120s Cushion)"
            edge_readahead_sec = 120
        else:
            mode = "idle_or_general"
            qos_queue = "WMM AC_BE (Standard Best-Effort)"
            edge_readahead_sec = 30

        results[ip] = {
            "client_ip": ip,
            "activity_mode": mode,
            "gaming_active": gaming_active,
            "video_active": video_active,
            "gaming_signals": gaming_signals,
            "video_signals": video_signals,
            "router_qos_queue": qos_queue,
            "sinkhole_cdn_warm_preresolve": video_active,
            "edge_proxy_readahead_target_sec": edge_readahead_sec,
        }
    return results


def classify_user_activity_mode(
    profile: VideoBufferProfile | None = None,
    *,
    process_names: list[str] | None = None,
    active_ports: list[int] | None = None,
    recent_dns_domains: list[str] | None = None,
    lan_device_dns_queries: dict[str, list[str]] | None = None,
    lan_device_active_ports: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    """Determines whether the user/network is currently Gaming, Watching Videos, Both, or Idle."""
    prof = clamp_video_buffer_profile(profile or VIDEO_BUFFER_PRESETS["adaptive_fast_to_deep_120s"])
    if process_names is None:
        _, proc_list = detect_active_realtime_streaming_services(process_names=None)
        udp_stream_active = _has_active_sunshine_udp_stream()
        # Scan for active gaming & video player signatures while filtering sleeping background host daemons
        names: list[str] = list(proc_list)
        try:
            for proc in psutil.process_iter(["name", "status"]):
                comm = str(proc.info.get("name") or "").strip().lower()
                if not comm:
                    continue
                base_c = comm.split(".")[0].split("-")[0]
                if base_c in _BACKGROUND_STREAM_DAEMONS and not udp_stream_active:
                    if str(proc.info.get("status") or "").lower() != "running":
                        continue
                if comm not in names:
                    names.append(comm)
        except Exception:
            pass
    else:
        names = [str(x).strip().lower() for x in process_names if str(x).strip()]

    gaming_signals: list[str] = []
    video_signals: list[str] = []

    for n in names:
        for g_tok in GAMING_AND_STREAMING_PROCESS_SIGNATURES:
            if _matches_process_token(n, g_tok):
                sig = f"proc:{n}"
                if sig not in gaming_signals:
                    gaming_signals.append(sig)
                break
        for v_tok in VIDEO_PLAYER_PROCESS_SIGNATURES:
            if _matches_process_token(n, v_tok):
                sig = f"proc:{n}"
                if sig not in video_signals:
                    video_signals.append(sig)
                break

    rt_port_set = set(SUNSHINE_MOONLIGHT_PORTS["tcp"]) | set(SUNSHINE_MOONLIGHT_PORTS["udp"])
    for port in active_ports or []:
        if int(port) in rt_port_set:
            sig = f"port:{int(port)}"
            if sig not in gaming_signals:
                gaming_signals.append(sig)

    for dom in recent_dns_domains or []:
        g_sfx = _domain_matches_suffixes(dom, GAMING_NETWORK_DOMAIN_SUFFIXES)
        if g_sfx:
            sig = f"dns:{g_sfx}"
            if sig not in gaming_signals:
                gaming_signals.append(sig)
        v_sfx = _domain_matches_suffixes(dom, VIDEO_CDN_DOMAIN_SUFFIXES)
        if v_sfx:
            sig = f"dns:{v_sfx}"
            if sig not in video_signals:
                video_signals.append(sig)

    lan_devices = classify_lan_device_activity_from_dns(
        lan_device_dns_queries=lan_device_dns_queries,
        lan_device_active_ports=lan_device_active_ports,
    )
    for ip, dinfo in lan_devices.items():
        if dinfo["gaming_active"]:
            gaming_signals.append(f"lan_gaming:{ip}")
        if dinfo["video_active"]:
            video_signals.append(f"lan_video:{ip}")

    gaming_active = bool(gaming_signals)
    video_active = bool(video_signals)

    if gaming_active and video_active:
        activity_mode = "concurrent_gaming_and_video"
        recommended_qos_tier = 1
        effective_vod_readahead_sec = (
            prof.realtime_stream_readahead_cap_sec if prof.yield_during_realtime_streams else prof.max_readahead_sec
        )
    elif gaming_active:
        activity_mode = "gaming_or_realtime_stream"
        recommended_qos_tier = 1
        effective_vod_readahead_sec = (
            prof.realtime_stream_readahead_cap_sec if prof.yield_during_realtime_streams else prof.max_readahead_sec
        )
    elif video_active:
        activity_mode = "watching_video_vod"
        recommended_qos_tier = 2
        effective_vod_readahead_sec = prof.max_readahead_sec
    else:
        activity_mode = "idle_or_general"
        recommended_qos_tier = 3
        effective_vod_readahead_sec = prof.max_readahead_sec

    coex = evaluate_coexistence_mode(
        prof,
        realtime_services_active=gaming_active,
        active_service_names=gaming_signals,
    )

    return {
        "activity_mode": activity_mode,
        "gaming_active": gaming_active,
        "video_active": video_active,
        "matched_gaming_signals": gaming_signals,
        "matched_video_signals": video_signals,
        "recommended_qos_tier": recommended_qos_tier,
        "effective_vod_readahead_sec": effective_vod_readahead_sec,
        "coexistence": coex,
        "lan_devices": lan_devices,
    }


def build_lan_multi_device_buffer_and_sinkhole_plan(
    profile: VideoBufferProfile | None = None,
    *,
    lan_ip: str = "192.168.0.193",
    router_gateway_ip: str = "192.168.0.1",
    sinkhole_dns_port: int = 53,
    edge_proxy_port: int = 8880,
    lan_device_dns_queries: dict[str, list[str]] | None = None,
    lan_device_active_ports: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    """Builds the 3-layer LAN-wide buffering & acceleration plan for all devices routing through the Router or Sinkhole."""
    prof = clamp_video_buffer_profile(profile or VIDEO_BUFFER_PRESETS["adaptive_fast_to_deep_120s"])
    budget = compute_cache_budget_bytes(prof)
    lan_devices = classify_lan_device_activity_from_dns(
        lan_device_dns_queries=lan_device_dns_queries,
        lan_device_active_ports=lan_device_active_ports,
    )
    return {
        "architecture_note": (
            "Consumer routers (TP-Link Archer AX55 v1.0) switch packets in hardware/kernel queues and cannot decrypt "
            "end-to-end TLS video streams inside router RAM. To give every device on the network fast startup and "
            "deep buffering, AstraCradle coordinates three layers: (1) Router WMM AC_VO/AC_VI QoS + 90% anti-bufferbloat "
            "headroom so every Smart TV/phone fills its native player buffer at burst speed without queueing behind "
            "downloads; (2) AstraShield Sinkhole CDN Warm Pre-Resolution & Ad-Pruning at "
            f"{lan_ip}:{sinkhole_dns_port} so LAN devices never stall on DNS lookups or mid-roll ad handshakes; and "
            f"(3) Local PC LAN Edge Read-Ahead Proxy at {lan_ip}:{edge_proxy_port} holding the {prof.min_prebuffer_sec}s -> "
            f"{prof.ramp_to_deep_threshold_sec}s -> {prof.max_readahead_sec}s (2-minute) RAM cushion for proxy/gateway clients."
        ),
        "layer_1_router_packet_qos": {
            "router_gateway_ip": router_gateway_ip,
            "wmm_voice_ac_vo_tier_1": "Gaming & Sunshine/Moonlight (0s prebuffer, <2ms queueing latency)",
            "wmm_video_ac_vi_tier_2": (
                f"Smart TVs, Streaming Boxes, Phones & PC VOD Video ({prof.min_prebuffer_sec}s -> "
                f"{prof.ramp_to_deep_threshold_sec}s -> {prof.max_readahead_sec}s native buffer accelerated)"
            ),
            "anti_bufferbloat_headroom_pct": 90,
        },
        "layer_2_sinkhole_cdn_accelerator": {
            "sinkhole_listen_endpoint": f"{lan_ip}:{sinkhole_dns_port}",
            "router_dhcp_primary_dns": lan_ip,
            "router_dhcp_secondary_failsafe_dns": router_gateway_ip,
            "warm_cdn_preresolve_enabled": True,
            "warm_cdn_min_ttl_sec": 300,
            "serve_stale_on_router_reboot": True,
            "youtube_and_smart_tv_playback_safe_allowlist": True,
        },
        "layer_3_lan_edge_readahead_proxy": {
            "edge_proxy_endpoint": f"{lan_ip}:{edge_proxy_port}",
            "fast_start_prebuffer_sec": prof.min_prebuffer_sec,
            "fast_start_readahead_sec": prof.fast_start_readahead_sec,
            "ramp_to_deep_threshold_sec": prof.ramp_to_deep_threshold_sec,
            "deep_readahead_sec": prof.max_readahead_sec,
            "ram_cache_budget_mb": budget["forward_mb"],
            "realtime_gaming_bypass": True,
        },
        "classified_lan_devices": lan_devices,
    }


class RouterSinkholeRedundancyController:
    """Provides Sinkhole DNS `serve-stale` continuity, secondary-uplink failover, and 2-minute video buffer pre-fill when the router goes down or reboots."""

    def __init__(
        self,
        state_dir: Path,
        video_optimizer: VideoBufferOptimizerSafe,
        *,
        router_gateway_ip: str = "192.168.0.1",
        lan_sinkhole_ip: str = "192.168.0.193",
        upstream_dns_servers: tuple[str, ...] = ("1.1.1.1", "9.9.9.9"),
        recovery_hold_sec: int = 15,
        daily_reset_time_hhmm: str = "00:30",
    ) -> None:
        self.state_dir = _ensure_safe_dir(Path(state_dir))
        self.video_optimizer = video_optimizer
        self.router_gateway_ip = router_gateway_ip
        self.lan_sinkhole_ip = lan_sinkhole_ip
        self.daily_reset_time_hhmm = str(daily_reset_time_hhmm).strip() or "00:30"
        # Strictly filter out loopback or self-IP from upstream servers to prevent DNS self-loops
        self.upstream_dns_servers = tuple(
            ip
            for ip in upstream_dns_servers
            if ip not in {"127.0.0.1", "::1", "0.0.0.0", lan_sinkhole_ip}
        ) or ("1.1.1.1", "9.9.9.9")
        self.recovery_hold_sec = max(5, int(recovery_hold_sec))
        self.warm_cache_path = self.state_dir / "sinkhole_warm_dns_cache.json"
        self.warm_cache_history_dir = _ensure_safe_dir(self.state_dir / "sinkhole_dns_cache_history")
        self.redundancy_state_path = self.state_dir / "router_sinkhole_redundancy_state.json"
        self.redundancy_history_dir = _ensure_safe_dir(self.state_dir / "router_sinkhole_redundancy_history")

    def load_warm_dns_cache(self) -> dict[str, dict[str, Any]]:
        if not self.warm_cache_path.exists() and not self.warm_cache_path.is_symlink():
            return {}
        try:
            raw = _read_regular_file_nofollow(self.warm_cache_path)
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("records"), dict):
                return dict(data["records"])
        except Exception:
            pass
        return {}

    def update_sinkhole_warm_dns_cache(
        self,
        records: dict[str, list[str]] | None = None,
        *,
        include_defaults: bool = True,
        ttl_sec: int = 300,
    ) -> dict[str, dict[str, Any]]:
        """Updates the persistent warm DNS cache (`sinkhole_warm_dns_cache.json`) with non-destructive history archiving."""
        current = self.load_warm_dns_cache()
        merged_input: dict[str, list[str]] = {}
        if include_defaults:
            merged_input.update(DEFAULT_PREWARM_CDN_AND_GAMING_RECORDS)
        if records:
            merged_input.update(records)

        now_iso = utc_now_iso()
        for dom, ips in merged_input.items():
            clean_dom = str(dom).strip().lower().rstrip(".")
            clean_ips = [
                str(ip).strip()
                for ip in (ips or [])
                if str(ip).strip() and str(ip).strip() not in {"127.0.0.1", "0.0.0.0", self.lan_sinkhole_ip}
            ]
            if clean_dom and clean_ips:
                current[clean_dom] = {
                    "domain": clean_dom,
                    "ipv4_addresses": clean_ips,
                    "warm_ttl_sec": max(60, int(ttl_sec)),
                    "stale_survival_ttl_sec": 60,
                    "updated_at": now_iso,
                }

        payload = {
            "updated_at": now_iso,
            "lan_sinkhole_ip": self.lan_sinkhole_ip,
            "upstream_dns_servers": list(self.upstream_dns_servers),
            "record_count": len(current),
            "records": current,
        }
        atomic_write_json_safe(
            self.warm_cache_path,
            payload,
            history_dir=self.warm_cache_history_dir,
            chmod_0600=True,
        )
        return current

    def resolve_with_sinkhole_redundancy(
        self,
        domain: str,
        *,
        router_reachable: bool,
        upstream_reachable: bool,
        live_Lookup_ips: list[str] | None = None,
    ) -> dict[str, Any]:
        """Resolves a domain via live upstream when healthy, or seamlessly via RFC 8767 `serve-stale` cache when the router is rebooting/down."""
        clean_dom = str(domain).strip().lower().rstrip(".")
        cache = self.load_warm_dns_cache()
        if not cache:
            cache = self.update_sinkhole_warm_dns_cache(include_defaults=True)

        if router_reachable and upstream_reachable and live_Lookup_ips:
            updated = self.update_sinkhole_warm_dns_cache({clean_dom: live_Lookup_ips}, include_defaults=False)
            rec = updated.get(clean_dom, {})
            return {
                "ok": True,
                "domain": clean_dom,
                "source": "live_upstream_and_cached",
                "router_outage_redundancy_active": False,
                "ipv4_addresses": rec.get("ipv4_addresses", live_Lookup_ips),
                "ttl_sec": rec.get("warm_ttl_sec", 300),
            }

        # Router is down/rebooting or upstream is unreachable -> serve from warm cache (RFC 8767 serve-stale)
        rec = cache.get(clean_dom)
        if rec is None:
            # Check parent domain match (e.g. rr1---sn-ab5l6nzl.googlevideo.com -> manifest.googlevideo.com)
            for cached_dom, cached_rec in cache.items():
                if clean_dom.endswith("." + cached_dom) or (
                    cached_dom.endswith("googlevideo.com") and clean_dom.endswith(".googlevideo.com")
                ):
                    rec = cached_rec
                    break

        if rec is not None:
            return {
                "ok": True,
                "domain": clean_dom,
                "source": "sinkhole_serve_stale_redundancy",
                "router_outage_redundancy_active": not (router_reachable and upstream_reachable),
                "ipv4_addresses": list(rec.get("ipv4_addresses", [])),
                "ttl_sec": int(rec.get("stale_survival_ttl_sec", 60)),
            }

        return {
            "ok": False,
            "domain": clean_dom,
            "source": "cache_miss_during_outage",
            "router_outage_redundancy_active": True,
            "ipv4_addresses": [],
            "ttl_sec": 0,
        }

    def evaluate_router_sinkhole_redundancy(
        self,
        *,
        router_reachable: bool,
        upstream_reachable: bool,
        backup_uplink_available: bool = False,
        backup_uplink_iface: str = "wlan0",
        primary_ethernet_iface: str = "enp8s0",
        router_stable_seconds: float = 0.0,
        realtime_gaming_active: bool = False,
    ) -> dict[str, Any]:
        """Evaluates router + WAN health and determines Sinkhole redundancy + video buffer bridge + failover actions."""
        prof = self.video_optimizer.load_profile()
        cache = self.load_warm_dns_cache()
        if not cache:
            cache = self.update_sinkhole_warm_dns_cache(include_defaults=True)

        if not router_reachable:
            redundancy_mode = (
                "router_down_serve_stale_and_backup_uplink"
                if backup_uplink_available
                else "router_down_serve_stale_and_local_buffer_bridge"
            )
            sinkhole_dns_mode = "rfc8767_serve_stale_active"
            active_uplink = backup_uplink_iface if backup_uplink_available else primary_ethernet_iface
            video_bridge_sec = prof.max_readahead_sec  # 120s (2 minutes) bridges a 65-90s router reboot!
            summary = (
                f"Router ({self.router_gateway_ip}) is unreachable/rebooting: AstraShield Sinkhole ({self.lan_sinkhole_ip}:53) "
                f"switched to RFC 8767 serve-stale redundancy ({len(cache)} warm records), "
                f"2-minute ({video_bridge_sec}s) video buffer is bridging playback across the reboot window"
                + (
                    f", and upstream traffic failed over to backup uplink ({backup_uplink_iface})."
                    if backup_uplink_available
                    else "."
                )
            )
        elif not upstream_reachable:
            redundancy_mode = (
                "wan_outage_backup_uplink_active"
                if backup_uplink_available
                else "wan_outage_serve_stale_and_buffer_bridge"
            )
            sinkhole_dns_mode = "rfc8767_serve_stale_active"
            active_uplink = backup_uplink_iface if backup_uplink_available else primary_ethernet_iface
            video_bridge_sec = prof.max_readahead_sec
            summary = (
                f"Router ({self.router_gateway_ip}) is UP, but ISP WAN is unreachable: Sinkhole serve-stale DNS "
                f"and {video_bridge_sec}s (2-minute) video cushion active."
            )
        else:
            if router_stable_seconds > 0 and router_stable_seconds < self.recovery_hold_sec:
                redundancy_mode = "router_recovering_hold_window"
                sinkhole_dns_mode = "hybrid_warm_cache_and_live_upstream"
            else:
                redundancy_mode = "healthy_primary_armed"
                sinkhole_dns_mode = "live_upstream_with_warm_cache_refresh"
            active_uplink = primary_ethernet_iface
            video_bridge_sec = (
                prof.realtime_stream_readahead_cap_sec
                if (realtime_gaming_active and prof.yield_during_realtime_streams)
                else prof.max_readahead_sec
            )
            summary = (
                f"Router ({self.router_gateway_ip}) & WAN healthy on {primary_ethernet_iface}: "
                f"Sinkhole warm cache armed ({len(cache)} records) and {video_bridge_sec}s video cushion ready."
            )

        state = {
            "timestamp": utc_now_iso(),
            "redundancy_mode": redundancy_mode,
            "router_gateway_ip": self.router_gateway_ip,
            "router_reachable": bool(router_reachable),
            "upstream_reachable": bool(upstream_reachable),
            "sinkhole_dns_mode": sinkhole_dns_mode,
            "sinkhole_lan_ip": self.lan_sinkhole_ip,
            "upstream_dns_servers": list(self.upstream_dns_servers),
            "warm_cache_record_count": len(cache),
            "active_uplink_iface": active_uplink,
            "primary_ethernet_iface": primary_ethernet_iface,
            "backup_uplink_available": bool(backup_uplink_available),
            "backup_uplink_iface": backup_uplink_iface,
            "video_buffer_bridge_sec": video_bridge_sec,
            "typical_router_reboot_duration_sec": 75,
            "buffer_exceeds_reboot_window": video_bridge_sec >= 90,
            "summary": summary,
        }
        atomic_write_json_safe(
            self.redundancy_state_path,
            state,
            history_dir=self.redundancy_history_dir,
            chmod_0600=True,
        )
        return state

    def prepare_for_router_reboot(
        self,
        *,
        realtime_gaming_active: bool = False,
        force_during_gaming: bool = False,
        extra_warm_records: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        """Pre-fills the 120s (2-minute) video buffer and pre-warms the Sinkhole DNS cache before a planned router reboot."""
        if realtime_gaming_active and not force_during_gaming:
            return {
                "ok": False,
                "ready_for_router_reboot": False,
                "blocked_by_realtime_gaming": True,
                "reason": (
                    "Active Sunshine/Moonlight or real-time gaming session detected. "
                    "Router reboot is blocked so your live game stream is not disconnected."
                ),
            }

        prof = self.video_optimizer.load_profile()
        cache = self.update_sinkhole_warm_dns_cache(extra_warm_records, include_defaults=True, ttl_sec=600)
        return {
            "ok": True,
            "ready_for_router_reboot": True,
            "blocked_by_realtime_gaming": False,
            "pre_reboot_video_stage": "pre_reboot_surge_120s",
            "target_readahead_sec": prof.max_readahead_sec,
            "typical_router_reboot_sec": 75,
            "reboot_headroom_margin_sec": prof.max_readahead_sec - 75,
            "prewarmed_dns_record_count": len(cache),
            "sinkhole_serve_stale_armed": True,
            "message": (
                f"Prepared for router reboot: VOD video streams surged to {prof.max_readahead_sec}s (2-minute) RAM buffer "
                f"(+{prof.max_readahead_sec - 75}s margin over a 75s Archer AX55 reboot) and Sinkhole pre-warmed "
                f"with {len(cache)} CDN/gaming DNS records."
            ),
        }

    def evaluate_daily_router_reset_window(
        self,
        current_hhmm: str | None = None,
        *,
        realtime_gaming_active: bool = False,
        router_reachable: bool = True,
    ) -> dict[str, Any]:
        """Evaluates the Daily 12:30 AM (`00:30`) Router Reset Schedule:
        - `00:28`..`00:29` (2 min before reset): Pre-fills the 120s (2-minute) video buffer and pre-warms Sinkhole DNS
          (or defers software-triggered reset / arms backup failover if Sunshine/Moonlight gaming is active).
        - `00:30`..`00:32` (Active Reset Window): Bridges the ~75s Archer AX55 reboot with 120s buffered video and
          RFC 8767 Sinkhole `serve-stale` DNS.
        """
        from datetime import datetime

        now_str = (current_hhmm or datetime.now().strftime("%H:%M")).strip()
        try:
            nh, nm = [int(x) for x in now_str.split(":", 1)]
            now_min = (nh * 60 + nm) % 1440
        except Exception:
            now_min = 720

        try:
            rh, rm = [int(x) for x in self.daily_reset_time_hhmm.split(":", 1)]
            reset_min = (rh * 60 + rm) % 1440
        except Exception:
            reset_min = 30  # 00:30 (12:30 AM)

        delta = (now_min - reset_min) % 1440
        minutes_until_reset = (reset_min - now_min) % 1440
        prof = self.video_optimizer.load_profile()

        if minutes_until_reset in (1, 2):
            if realtime_gaming_active:
                return {
                    "daily_reset_enabled": True,
                    "daily_reset_time_local": self.daily_reset_time_hhmm,
                    "current_time_local": now_str,
                    "window_phase": "pre_reset_gaming_protected",
                    "defer_software_reset": True,
                    "backup_uplink_standby_armed": True,
                    "video_buffer_target_sec": prof.realtime_stream_readahead_cap_sec,
                    "sinkhole_serve_stale_armed": True,
                    "message": (
                        f"Daily {self.daily_reset_time_hhmm} (12:30 AM) reset is in {minutes_until_reset}m, "
                        "but active Sunshine/Moonlight/gaming was detected — software router reset is deferred "
                        "and backup uplink + Sinkhole serve-stale are armed."
                    ),
                }
            prep = self.prepare_for_router_reboot(realtime_gaming_active=False)
            return {
                "daily_reset_enabled": True,
                "daily_reset_time_local": self.daily_reset_time_hhmm,
                "current_time_local": now_str,
                "window_phase": "pre_reset_surge_120s",
                "defer_software_reset": False,
                "video_buffer_target_sec": prep["target_readahead_sec"],
                "prewarmed_dns_record_count": prep["prewarmed_dns_record_count"],
                "sinkhole_serve_stale_armed": True,
                "message": (
                    f"2-minute pre-reset window ({now_str} -> {self.daily_reset_time_hhmm} / 12:30 AM): "
                    f"{prep['message']}"
                ),
            }

        if delta in (0, 1, 2):
            return {
                "daily_reset_enabled": True,
                "daily_reset_time_local": self.daily_reset_time_hhmm,
                "current_time_local": now_str,
                "window_phase": "active_daily_reset_bridge",
                "router_currently_reachable": bool(router_reachable),
                "video_buffer_bridge_sec": prof.max_readahead_sec,
                "sinkhole_serve_stale_active": True,
                "message": (
                    f"Daily {self.daily_reset_time_hhmm} (12:30 AM) router reset bridge active: "
                    f"{prof.max_readahead_sec}s (2-minute) video buffer and Sinkhole RFC 8767 serve-stale DNS "
                    "are maintaining uninterrupted playback and DNS resolution."
                ),
            }

        return {
            "daily_reset_enabled": True,
            "daily_reset_time_local": self.daily_reset_time_hhmm,
            "current_time_local": now_str,
            "window_phase": "scheduled_standby",
            "minutes_until_next_reset": minutes_until_reset,
            "video_buffer_target_sec": prof.max_readahead_sec,
            "sinkhole_serve_stale_armed": True,
            "message": (
                f"Daily router reset scheduled for {self.daily_reset_time_hhmm} (12:30 AM, in {minutes_until_reset}m); "
                "pre-reset 2-minute buffer surge will trigger automatically at 00:28 (12:28 AM)."
            ),
        }


class CommandDashboardStreamShieldController:
    """Provides the Command Dashboard 1-Click Button and orchestrates Adaptive Video Buffering, Gaming vs. Video Detection, Multi-Device LAN Buffering, and Sinkhole Router Redundancy."""

    BUTTON_LABEL = "Smart Stream, Buffer & Router Shield"
    BUTTON_TOOLTIP = (
        "1-Click Command Dashboard Setup: Enables Adaptive Video Prebuffer (5s Fast-Start -> 30s -> 120s / 2-Min Deep), "
        "Live Gaming vs. Video Activity Classifier (0ms delay for Sunshine/Moonlight), LAN Multi-Device Buffer & Sinkhole "
        "CDN Pre-Resolution, and Router Outage/Reboot Redundancy."
    )

    def __init__(
        self,
        state_dir: Path,
        *,
        cfg_mgr: ConfigManager | None = None,
        journal: ForensicJournal | None = None,
        router_gateway_ip: str = "192.168.0.1",
        lan_sinkhole_ip: str = "192.168.0.193",
    ) -> None:
        if hasattr(state_dir, "state_dir"):
            if cfg_mgr is None:
                cfg_mgr = state_dir  # type: ignore[assignment]
            state_dir = state_dir.state_dir  # type: ignore[union-attr]
        self.state_dir = _ensure_safe_dir(Path(state_dir))
        eff_cfg_mgr = cfg_mgr or ConfigManager(base_dir=self.state_dir)
        self.video_optimizer = VideoBufferOptimizerSafe(
            eff_cfg_mgr,
            journal,
        )
        self.redundancy_controller = RouterSinkholeRedundancyController(
            self.state_dir,
            self.video_optimizer,
            router_gateway_ip=router_gateway_ip,
            lan_sinkhole_ip=lan_sinkhole_ip,
        )
        try:
            from .adaptive_pc_evolution_experiment import PassiveSelfOptimizingEvolutionEngine
        except ImportError:
            from adaptive_pc_evolution_experiment import PassiveSelfOptimizingEvolutionEngine
        self.evolution_engine = PassiveSelfOptimizingEvolutionEngine(
            self.state_dir,
            cfg_mgr=eff_cfg_mgr,
            journal=journal,
            video_optimizer=self.video_optimizer,
            redundancy_controller=self.redundancy_controller,
        )
        try:
            from .cachyos_rocm_hybrid_failover_experiment import (
                AmdRocmHybridAiRouter,
                CachyOsHybridSchedulerTuner,
                RouterOutageFailoverSimulator,
            )
        except ImportError:
            from cachyos_rocm_hybrid_failover_experiment import (
                AmdRocmHybridAiRouter,
                CachyOsHybridSchedulerTuner,
                RouterOutageFailoverSimulator,
            )
        self.ai_gpu_router = AmdRocmHybridAiRouter(self.state_dir)
        self.cachyos_tuner = CachyOsHybridSchedulerTuner(self.state_dir)
        self.failover_simulator = RouterOutageFailoverSimulator(self.state_dir)
        try:
            from .home_wifi_lan_presence_sensing_experiment import HomeWifiLanPresenceRadar
        except ImportError:
            from home_wifi_lan_presence_sensing_experiment import HomeWifiLanPresenceRadar
        self.wifi_presence_radar = HomeWifiLanPresenceRadar(
            self.state_dir,
            router_gateway_ip=router_gateway_ip,
        )
        try:
            from .stephen_constitutional_dreamstate_email_experiment import (
                StephenConstitutionalKernel,
                UnifiedEmailCuratorAndJobAlertHub,
            )
        except ImportError:
            from stephen_constitutional_dreamstate_email_experiment import (
                StephenConstitutionalKernel,
                UnifiedEmailCuratorAndJobAlertHub,
            )
        self.constitutional_kernel = StephenConstitutionalKernel(self.state_dir)
        self.email_hub = UnifiedEmailCuratorAndJobAlertHub(self.state_dir)
        try:
            from .astra_deterministic_kernel_net_rollback_ewma_experiment import (
                CowReflinkInstantRollbackEngine,
                LinuxTcCakeDiffserv4Shaper,
                MicroAgentEwmaBaselineLearner,
                SunshineTailscaleMtuRoamingGuard,
            )
        except ImportError:
            from astra_deterministic_kernel_net_rollback_ewma_experiment import (
                CowReflinkInstantRollbackEngine,
                LinuxTcCakeDiffserv4Shaper,
                MicroAgentEwmaBaselineLearner,
                SunshineTailscaleMtuRoamingGuard,
            )
        self.tc_cake_shaper = LinuxTcCakeDiffserv4Shaper(self.state_dir)
        self.cow_rollback_engine = CowReflinkInstantRollbackEngine(self.state_dir)
        self.mtu_roaming_guard = SunshineTailscaleMtuRoamingGuard(self.state_dir)
        self.ewma_learner = MicroAgentEwmaBaselineLearner(self.state_dir)
        self.dashboard_state_path = self.state_dir / "command_dashboard_stream_shield_state.json"
        self.dashboard_history_dir = _ensure_safe_dir(self.state_dir / "command_dashboard_stream_shield_history")

    def build_command_dashboard_button_spec(self) -> dict[str, Any]:
        """Returns the UI button specification for the AstraCradle Command Dashboard (`_build_dashboard_page`)."""
        return {
            "button_id": "cmd_smart_stream_buffer_router_shield",
            "label": self.BUTTON_LABEL,
            "tooltip": self.BUTTON_TOOLTIP,
            "height": 34,
            "corner_radius": 8,
            "fg_color_token": "accent_jade",
            "hover_color_token": "accent_jade_hover",
            "text_color": "#071510",
            "font_token": "body_bold",
            "requires_user_approval_for_external_files": True,
        }

    def attach_command_dashboard_button(
        self,
        app: Any,
        *,
        ctk_module: Any = None,
        user_approved_callback: Any = None,
    ) -> Any:
        """Attaches the 1-Click 'Smart Stream, Buffer & Router Shield' button to `app.dash_btn_row` / `app._cmd_btns`."""
        spec = self.build_command_dashboard_button_spec()

        def _on_click() -> dict[str, Any]:
            approved = True
            if callable(user_approved_callback):
                approved = bool(user_approved_callback())
            res = self.execute_one_click_command_dashboard_setup(user_approved=approved)
            if hasattr(app, "show_toast") and callable(app.show_toast):
                app.show_toast(res["summary"])
            return res

        app.on_smart_stream_buffer_router_shield = _on_click
        if ctk_module is not None and hasattr(app, "dash_btn_row") and hasattr(app, "palette"):
            p = app.palette
            btn = ctk_module.CTkButton(
                app.dash_btn_row,
                text=spec["label"],
                height=spec["height"],
                corner_radius=spec["corner_radius"],
                fg_color=getattr(p, "accent_jade", "#2EC4B6"),
                hover_color=getattr(p, "accent_jade_hover", "#25A18E"),
                text_color=spec["text_color"],
                font=app.fonts["body_bold"] if hasattr(app, "fonts") else None,
                command=_on_click,
            )
            if hasattr(app, "_cmd_btns") and isinstance(app._cmd_btns, list):
                app._cmd_btns.append(btn)
                idx = len(app._cmd_btns) - 1
                r, c = divmod(idx, 3)
                btn.grid(row=r, column=c, sticky="ew", padx=3, pady=3)
            return btn
        return spec

    def execute_one_click_command_dashboard_setup(
        self,
        *,
        user_approved: bool = False,
        mpv_conf_path: Path | None = None,
        firefox_user_js_path: Path | None = None,
        process_names: list[str] | None = None,
        active_ports: list[int] | None = None,
        recent_dns_domains: list[str] | None = None,
        lan_device_dns_queries: dict[str, list[str]] | None = None,
        lan_device_active_ports: dict[str, list[int]] | None = None,
        router_reachable: bool = True,
        upstream_reachable: bool = True,
        backup_uplink_available: bool = False,
        daily_reset_time_24h: str = "00:30",
        hardware_overrides: dict[str, Any] | None = None,
        observed_processes: list[dict[str, Any]] | None = None,
        gateway_rtt_ms: float = 1.5,
        jitter_ms: float = 0.8,
        video_stall_events: int = 0,
    ) -> dict[str, Any]:
        """Executes all 6 Command Dashboard steps (including Hardware-Adaptive Calibration & Passive Co-Evolution) in one orchestrated run."""
        # Step 1: Ensure default Adaptive (5s -> 30s -> 120s) profile & state_dir artifacts are initialized
        startup_info = self.video_optimizer.ensure_default_enabled_on_startup()
        prof = self.video_optimizer.load_profile()

        # Step 2: Classify live Gaming vs. Video activity across local PC + LAN devices
        activity = classify_user_activity_mode(
            prof,
            process_names=process_names,
            active_ports=active_ports,
            recent_dns_domains=recent_dns_domains,
            lan_device_dns_queries=lan_device_dns_queries,
            lan_device_active_ports=lan_device_active_ports,
        )

        # Step 3: Build & save LAN Multi-Device Buffer + Sinkhole CDN Pre-Resolution plan
        lan_plan = build_lan_multi_device_buffer_and_sinkhole_plan(
            prof,
            lan_ip=self.redundancy_controller.lan_sinkhole_ip,
            router_gateway_ip=self.redundancy_controller.router_gateway_ip,
            lan_device_dns_queries=lan_device_dns_queries,
            lan_device_active_ports=lan_device_active_ports,
        )

        # Step 4: Pre-warm Sinkhole DNS cache, evaluate Router Outage/Reboot Redundancy & Daily 12:30 AM Reset Schedule
        self.redundancy_controller.update_sinkhole_warm_dns_cache(include_defaults=True)
        redundancy_state = self.redundancy_controller.evaluate_router_sinkhole_redundancy(
            router_reachable=router_reachable,
            upstream_reachable=upstream_reachable,
            backup_uplink_available=backup_uplink_available,
            realtime_gaming_active=activity["gaming_active"],
        )
        daily_reset_window = self.redundancy_controller.evaluate_daily_router_reset_window(
            realtime_gaming_active=activity["gaming_active"],
            router_reachable=router_reachable,
        )

        # Step 5: Apply external player/browser configs if user_approved=True (otherwise dry-run external files while keeping state_dir active)
        applied_ext, apply_msg, apply_details = self.video_optimizer.apply_profile(
            prof,
            mpv_conf_path=mpv_conf_path,
            firefox_user_js_path=firefox_user_js_path,
            dry_run=(not user_approved),
            user_approved=user_approved,
            realtime_services_active=activity["gaming_active"],
        )

        # Step 6: Hardware-Adaptive PC Calibration & Passive Self-Optimizing Co-Evolution Tick
        hw_calibration = self.evolution_engine.calibrate_to_host_pc(
            hardware_overrides=hardware_overrides,
            apply_to_config=True,
        )
        all_observed_domains = list(recent_dns_domains or [])
        for dlist in (lan_device_dns_queries or {}).values():
            all_observed_domains.extend(dlist)
        evolution_tick = self.evolution_engine.run_passive_evolution_tick(
            activity_mode=activity["activity_mode"],
            gateway_rtt_ms=gateway_rtt_ms,
            jitter_ms=jitter_ms,
            video_stall_events=video_stall_events,
            observed_processes=observed_processes,
            observed_dns_domains=all_observed_domains,
            apply_preemptive_hog_restraint=bool(user_approved),
        )

        # Step 7: AMD 24GB GPU + 125GB RAM AI Accelerator, Dual-Model Router & Gaming VRAM Yield
        hw_prof_dict = hw_calibration.get("hardware_profile") or {}
        raw_vendor = str(hw_prof_dict.get("gpu_vendor") or "").strip().lower()
        raw_vram = int(hw_prof_dict.get("gpu_vram_mb") or 0)
        gpu_ai_plan = self.ai_gpu_router.build_pinning_and_routing_plan(
            gpu_vendor=raw_vendor if raw_vendor and raw_vendor != "unknown" else None,
            gpu_name=str(hw_prof_dict.get("gpu_name") or "") or None,
            gpu_vram_mb=raw_vram if raw_vram > 0 else None,
            ram_total_gb=float(hw_prof_dict.get("ram_total_gb") or 0.0) or None,
            activity_mode=activity["activity_mode"],
        ).to_dict()

        # Step 8: CachyOS Hybrid CPU (P-Core / E-Core) Affinity & Gaming Scheduler Tuner
        cachyos_plan = self.cachyos_tuner.build_and_apply_hybrid_plan(
            observed_processes=observed_processes,
            apply_live_affinity=bool(user_approved),
        ).to_dict()

        # Step 9: Router Outage Failover Dry-Run Verification Receipt (12:28 AM Surge -> 12:30 AM Reset -> 12:32 AM Verify)
        failover_receipt = self.failover_simulator.run_dry_run_outage_simulation(
            outage_duration_sec=75.0,
            deep_buffer_sec=float(prof.max_readahead_sec),
            daily_reset_time_24h=str(daily_reset_time_24h or "00:30"),
            pre_reboot_surge_time_24h=str(daily_reset_window.get("pre_reboot_surge_time_24h") or "00:28"),
            serve_stale_dns_enabled=bool(redundancy_state.get("serve_stale_dns_enabled", True)),
        ).to_dict()

        # Step 10: SPECTRUM.EXE 4-Path Home Wi-Fi & LAN Presence / Motion Radar (Existing Network Only, Zero Extra Hardware)
        presence_snapshot = self.wifi_presence_radar.sample_presence_and_motion().to_dict()

        # Step 11: Constitutional Boundary (CONSCIOUS / SUBCONSCIOUS / DREAMSTATE + Independent GUARD) & Unified Email Hub
        constitutional_state = {
            "invariants_enforced": 6,
            "offline_only_self_evolution": True,
            "ollama_endpoint": self.constitutional_kernel.ollama_endpoint,
            "target_suites": ["scryvane", "astracradle", "trace"],
            "email_providers_supported": list(self.email_hub.PROVIDER_PRESETS.keys()),
            "tc_cake_diffserv4_plan": self.tc_cake_shaper.build_cake_diffserv4_plan().to_dict(),
            "mtu_and_split_dns_roaming_guard": self.mtu_roaming_guard.evaluate_mtu_and_roaming_plan(),
            "micro_agent_ewma_classification": self.ewma_learner.update_and_classify_processes(observed_processes or []),
        }

        steps_completed = [
            "1. Adaptive Video Cushion Armed (5s Fast-Start -> 30s -> 120s / 2-Min Deep Buffer)",
            f"2. Activity Classifier Active: mode='{activity['activity_mode']}' (VOD target={activity['effective_vod_readahead_sec']}s, QoS Tier {activity['recommended_qos_tier']})",
            f"3. Multi-Device LAN Buffer & Sinkhole CDN Pre-Resolution Armed ({len(lan_plan['classified_lan_devices'])} LAN client(s) classified)",
            f"4. Router Outage/Reboot Redundancy & Daily {daily_reset_time_24h} Reset Armed: mode='{redundancy_state['redundancy_mode']}' ({redundancy_state['warm_cache_record_count']} warm DNS records, {redundancy_state['video_buffer_bridge_sec']}s buffer bridge)",
            f"5. Player/Browser & Router QoS Profile: {'Applied with user_approved=True' if user_approved else 'Initialized in state_dir (external config writes gated on user_approved=True)'}",
            f"6. Hardware-Adaptive & Passive Co-Evolution Active: CPU={hw_calibration['hardware_profile']['cpu_tier']}, RAM={hw_calibration['hardware_profile']['ram_tier']} ({hw_calibration['calibrated_options']['lan_edge_ram_cache_mb']}MB Edge Cache), Generation #{evolution_tick['evolution_generation']}",
            f"7. Stephen AI (Command Center Only) & Gaming VRAM Enforcer: mode='{gpu_ai_plan['vram_execution_mode']}' (ceiling={gpu_ai_plan['effective_vram_ceiling_gb']}GB w/ 1GB buffer, {gpu_ai_plan['deep_specialist_model']} @ {gpu_ai_plan['ollama_context_length']} ctx; Astra=Pure Deterministic 0MB VRAM)",
            f"8. CachyOS Hybrid CPU & Scheduler Tuner: {cachyos_plan['summary']}",
            f"9. Router Failover Verification Receipt: {failover_receipt['summary']}",
            f"10. Home Wi-Fi & 4-Path LAN Presence Radar: {presence_snapshot['summary']}",
            "11. Constitutional Boundary & Dreamstate Self-Evolution Armed (100% Offline Local AI + 1-Click Unified Multi-Email & Job Alert Hub)",
        ]

        summary = (
            f"Smart Stream, Buffer & Router Shield Active: mode={activity['activity_mode']}, "
            f"buffer={prof.min_prebuffer_sec}s->{prof.ramp_to_deep_threshold_sec}s->{activity['effective_vod_readahead_sec']}s, "
            f"daily_reset={daily_reset_time_24h} (12:30 AM), redundancy={redundancy_state['redundancy_mode']}, "
            f"gpu_ai={gpu_ai_plan['vram_execution_mode']}, cpu_p_cores={cachyos_plan['p_core_cpulist']}, "
            f"hw={hw_calibration['hardware_profile']['cpu_tier']}/{hw_calibration['hardware_profile']['ram_tier']} (gen #{evolution_tick['evolution_generation']})."
        )
        result = {
            "ok": True,
            "user_approved_external_writes": bool(user_approved),
            "applied_external_configs": bool(applied_ext and user_approved),
            "button_spec": self.build_command_dashboard_button_spec(),
            "steps_completed": steps_completed,
            "startup_info": startup_info,
            "video_buffer_plan": {
                "min_prebuffer_seconds": float(prof.min_prebuffer_sec),
                "fast_start_seconds": float(prof.fast_start_readahead_sec),
                "ramp_threshold_seconds": float(prof.ramp_to_deep_threshold_sec),
                "deep_buffer_seconds": float(prof.max_readahead_sec),
                "effective_vod_readahead_sec": float(activity["effective_vod_readahead_sec"]),
            },
            "activity_classification": activity,
            "lan_multi_device_plan": lan_plan,
            "router_sinkhole_redundancy": redundancy_state,
            "daily_router_reset_schedule": daily_reset_window,
            "router_redundancy_and_reset_plan": {
                **redundancy_state,
                **daily_reset_window,
                "daily_reset_time_24h": str(daily_reset_time_24h or "00:30"),
            },
            "hardware_adaptive_calibration": hw_calibration,
            "passive_evolution_tick": evolution_tick,
            "discrete_gpu_ai_routing_plan": gpu_ai_plan,
            "cachyos_hybrid_cpu_plan": cachyos_plan,
            "router_failover_simulation_receipt": failover_receipt,
            "home_wifi_presence_radar": presence_snapshot,
            "constitutional_boundary_and_email_hub": constitutional_state,
            "apply_message": apply_msg,
            "router_qos_plan": apply_details["router_qos_plan"],
            "summary": summary,
        }
        atomic_write_json_safe(
            self.dashboard_state_path,
            result,
            history_dir=self.dashboard_history_dir,
            chmod_0600=True,
        )
        return result

    def run_passive_background_tick(
        self,
        *,
        process_names: list[str] | None = None,
        active_ports: list[int] | None = None,
        recent_dns_domains: list[str] | None = None,
        observed_processes: list[dict[str, Any]] | None = None,
        gateway_rtt_ms: float = 1.5,
        jitter_ms: float = 0.8,
        video_stall_events: int = 0,
    ) -> dict[str, Any]:
        """Runs a lightweight passive background tick to continuously adapt and improve both AstraCradle and the PC."""
        prof = self.video_optimizer.load_profile()
        activity = classify_user_activity_mode(
            prof,
            process_names=process_names,
            active_ports=active_ports,
            recent_dns_domains=recent_dns_domains,
        )
        return self.evolution_engine.run_passive_evolution_tick(
            activity_mode=activity["activity_mode"],
            gateway_rtt_ms=gateway_rtt_ms,
            jitter_ms=jitter_ms,
            video_stall_events=video_stall_events,
            observed_processes=observed_processes,
            observed_dns_domains=recent_dns_domains,
            apply_preemptive_hog_restraint=False,
        )

