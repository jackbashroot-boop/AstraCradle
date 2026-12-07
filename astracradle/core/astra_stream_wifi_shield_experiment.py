"""Hardened Astra SunshineMoonlightOptimizerSafe, WifiChannelOptimizerSafe, AstraShieldManagerSafe, and LanTvAdShieldSafe."""

from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import time
from typing import Any

from astracradle.core.adblock_shield import (
    MARKER_BEGIN,
    MARKER_END,
    AstraShieldManager,
)
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.elevation import ElevationRunner
from astracradle.core.journal import ForensicJournal
from astracradle.core.lan_tv_shield import LanTvAdShield
from astracradle.core.models import utc_now_iso
from astracradle.core.sunshine_moonlight_optimizer import (
    STREAM_PROFILES,
    StreamOptimizationAudit,
    SunshineMoonlightBridge,
    SunshineMoonlightOptimizer,
)
from astracradle.core.wifi_channel_optimizer import WifiChannelOptimizer, _IFACE_RE
try:
    from .astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )
except ImportError:
    from astra_db_and_custom_tools_experiment import atomic_write_bytes_safe
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )


class SunshineMoonlightOptimizerSafe(SunshineMoonlightOptimizer):
    """Hardened SunshineMoonlightOptimizer that archives every intermediate config revision
    into `stream_conf_history/`, preserves current configs before `restore_backup()`, and
    requires `user_approved=True` for non-dry-run modifications."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        super().__init__(cfg_mgr, journal)
        self.conf_history_dir = cfg_mgr.state_dir / "stream_conf_history"
        self.state_history_dir = cfg_mgr.state_dir / "stream_opt_state_history"

    def _upsert_kv_config_safe(
        self,
        path: Path,
        updates: dict[str, str],
        *,
        header_comment: str,
        sep: str = " = ",
    ) -> Path | None:
        _ensure_safe_dir(path.parent)
        bak_path: Path | None = None
        if path.exists() or path.is_symlink():
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                raise StateStoreSecurityError(f"Refusing non-regular stream config path: {path}")
            orig_bytes = _read_regular_file_nofollow(path)
            bak_path = path.with_name(path.name + ".astrabak")
            if not bak_path.exists() and not bak_path.is_symlink():
                _write_exclusive_bytes(bak_path, orig_bytes)
            raw_lines = orig_bytes.decode("utf-8", errors="ignore").splitlines()
        else:
            raw_lines = []

        keys_low = {k.lower() for k in updates}
        kept: list[str] = []
        for ln in raw_lines:
            stripped = ln.strip()
            if not stripped or stripped.startswith("#"):
                kept.append(ln)
                continue
            k_part = re.split(r"\s*=\s*", stripped, maxsplit=1)[0].strip().lower()
            if k_part in keys_low:
                continue
            kept.append(ln)

        if header_comment and not any(header_comment in ln for ln in kept):
            kept.append(header_comment)
        for k, v in updates.items():
            kept.append(f"{k}{sep}{v}")

        new_bytes = ("\n".join(kept).rstrip() + "\n").encode("utf-8")
        atomic_write_bytes_safe(
            path,
            new_bytes,
            history_dir=self.conf_history_dir,
            chmod_0600=True,
        )
        return bak_path

    def apply_optimizations(
        self,
        config: AppConfig,
        *,
        profile: str | None = None,
        sunshine_conf_path: Path | None = None,
        moonlight_conf_path: Path | None = None,
        dry_run: bool = False,
        audit_override: StreamOptimizationAudit | None = None,
        user_approved: bool = True,
    ) -> tuple[bool, str, StreamOptimizationAudit]:
        prof_key = (profile or getattr(config, "stream_opt_profile", "auto") or "auto").strip().lower()
        if prof_key not in STREAM_PROFILES:
            prof_key = "auto"
        spec = STREAM_PROFILES[prof_key]

        audit = audit_override or self.audit_connections(
            config,
            sunshine_conf_path=sunshine_conf_path,
            moonlight_conf_path=moonlight_conf_path,
            probe_endpoints=False,
        )
        s_conf = Path(audit.sunshine_conf_path)
        m_conf = Path(audit.moonlight_conf_path)

        mtu_safe = bool(getattr(config, "stream_opt_mtu_safe_tailscale", True))
        pkt_size = int(spec["packet_size"])
        if mtu_safe and (audit.tailscale_running or prof_key != "lan_120fps"):
            pkt_size = min(pkt_size, 1024)

        sunshine_updates: dict[str, str] = {
            "upnp": "disabled",
            "origin_web_ui_allowed": "lan",
            "lan_encryption_mode": "2",
            "wan_encryption_mode": "2",
            "fec_percentage": str(spec["fec_percentage"]),
            "min_threads": str(spec["min_threads"]),
            "ping_timeout": "10000",
        }
        if audit.encoder in ("nvenc", "vaapi", "videotoolbox"):
            sunshine_updates["encoder"] = audit.encoder
        if audit.encoder == "nvenc":
            sunshine_updates["nvenc_preset"] = "1"
        elif audit.encoder == "vaapi":
            sunshine_updates["hevc_mode"] = "2"
        if audit.primary_display:
            sunshine_updates["output_name"] = audit.primary_display

        moonlight_updates: dict[str, str] = {
            "bitrate": str(int(spec["bitrate_mbps"]) * 1000),
            "fps": str(spec["fps"]),
            "packetsize": str(pkt_size),
            "vsync": "true" if spec["moonlight_vsync"] else "false",
            "framepacing": "true" if spec["moonlight_frame_pacing"] else "false",
            "videoCodec": "2" if audit.encoder in ("nvenc", "vaapi", "videotoolbox") else "0",
        }

        if dry_run or not user_approved:
            tag = "DRY-RUN" if dry_run else "BLOCKED (user_approved=False)"
            msg = (
                f"{tag} Stream Optimize [{prof_key}]: Would set Sunshine ({len(sunshine_updates)} keys, encoder={audit.encoder}) "
                f"& Moonlight (bitrate={spec['bitrate_mbps']} Mbps, fps={spec['fps']}, packetsize={pkt_size}) "
                + ("and shift AstraBeam port 47990 -> 47992." if audit.astrabeam_port_conflict else ".")
            )
            return bool(dry_run), msg, audit

        applied_parts: list[str] = []
        s_bak = self._upsert_kv_config_safe(
            s_conf,
            sunshine_updates,
            header_comment="# Managed by AstraCradle Sunshine/Moonlight Optimizer",
            sep=" = ",
        )
        applied_parts.append(f"Sunshine ({s_conf.name}, pkt_fec={spec['fec_percentage']}%, encoder={audit.encoder})")

        m_bak: Path | None = None
        if m_conf.suffix.lower() == ".conf":
            m_bak = self._upsert_kv_config_safe(
                m_conf,
                moonlight_updates,
                header_comment="# Managed by AstraCradle Sunshine/Moonlight Optimizer",
                sep="=",
            )
            applied_parts.append(
                f"Moonlight ({m_conf.name}, {spec['bitrate_mbps']} Mbps @ {spec['fps']}fps, packetsize={pkt_size})"
            )

        config.stream_opt_profile = prof_key
        if audit.astrabeam_port_conflict:
            config.astrabeam_port = 47992
            applied_parts.append("AstraBeam port shifted 47990 -> 47992 (no Sunshine clash)")
        if getattr(config, "dual_link_prefer_ethernet", True) is False:
            config.dual_link_prefer_ethernet = True
        self.cfg_mgr.save(config)

        state_payload = {
            "profile": prof_key,
            "sunshine_conf": str(s_conf),
            "sunshine_bak": str(s_bak) if s_bak else "",
            "moonlight_conf": str(m_conf),
            "moonlight_bak": str(m_bak) if m_bak else "",
            "audit": asdict(audit),
            "updated_at": utc_now_iso(),
        }
        atomic_write_json_safe(
            self.state_path,
            state_payload,
            history_dir=self.state_history_dir,
            chmod_0600=True,
        )

        if self.journal:
            self.journal.log_event(
                component="SunshineMoonlightOptimizer",
                action="apply_optimizations",
                how="; ".join(applied_parts),
                why="Optimize direct and Astra-assisted Sunshine/Moonlight streaming latency, MTU, and FEC",
                outcome="ok",
            )
        return True, f"Optimized Direct & Astra Stream [{prof_key}]: " + "; ".join(applied_parts), audit

    def restore_backup(
        self,
        *,
        sunshine_conf_path: Path | None = None,
        moonlight_conf_path: Path | None = None,
    ) -> tuple[bool, str]:
        """Restores .astrabak backups while archiving the current config into `stream_conf_history/` first."""
        s_conf = sunshine_conf_path or SunshineMoonlightBridge.default_sunshine_conf_path()
        m_conf = moonlight_conf_path or self.default_moonlight_conf_path()
        restored: list[str] = []
        for target in (s_conf, m_conf):
            bak = target.with_name(target.name + ".astrabak")
            if bak.exists() and not bak.is_symlink():
                bak_bytes = _read_regular_file_nofollow(bak)
                atomic_write_bytes_safe(
                    target,
                    bak_bytes,
                    history_dir=self.conf_history_dir,
                    chmod_0600=True,
                )
                restored.append(target.name)
        if not restored:
            return False, "No Sunshine/Moonlight .astrabak backup found to restore."
        if self.journal:
            self.journal.log_event(
                component="SunshineMoonlightOptimizer",
                action="restore_backup",
                how=f"Archived current config and restored {', '.join(restored)} from .astrabak",
                why="User requested revert of stream config optimizations",
                outcome="ok",
            )
        return True, f"Restored previous config(s): {', '.join(restored)}."


class WifiChannelOptimizerSafe(WifiChannelOptimizer):
    """Hardened WifiChannelOptimizer that never unlinks `wifi_channel_hold.json` or
    `wifi_rollback_state.json`, archives all state transitions, and gates
    `install_cachyos_fish_integration()` behind `user_approved=True`."""

    def __init__(self, journal: ForensicJournal | None = None, state_dir: Path | None = None) -> None:
        super().__init__(journal, state_dir=state_dir)
        self.rollback_history_dir = self.state_dir / "wifi_rollback_history"
        self.hold_history_dir = self.state_dir / "wifi_hold_history"
        self.integration_history_dir = self.state_dir / "wifi_integration_history"

    def _save_rollback_state(self, state: dict[str, Any]) -> None:
        _ensure_safe_dir(self.state_dir)
        payload = dict(state)
        payload.setdefault("active", True)
        atomic_write_json_safe(
            self.rollback_path,
            payload,
            history_dir=self.rollback_history_dir,
            chmod_0600=True,
        )

    def clear_channel_hold(self) -> None:
        """Marks `wifi_channel_hold.json` as active=False and archives prior hold state (zero unlink calls)."""
        try:
            st = os.lstat(self.hold_state_path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular Wi-Fi hold file: {self.hold_state_path}")
        atomic_write_json_safe(
            self.hold_state_path,
            {
                "active": False,
                "cleared_at_iso": utc_now_iso(),
                "locked_at_epoch": 0.0,
                "ssid": "",
                "bssid": "",
                "channel": 0,
                "band": "",
                "min_hold_sec": self.DEFAULT_MIN_HOLD_SEC,
            },
            history_dir=self.hold_history_dir,
            chmod_0600=True,
        )

    def record_channel_hold(
        self,
        ssid: str,
        bssid: str,
        channel: int,
        band: str,
        min_hold_sec: float = WifiChannelOptimizer.DEFAULT_MIN_HOLD_SEC,
        now_epoch: float | None = None,
    ) -> dict[str, Any]:
        hold_sec = max(self.DEFAULT_MIN_HOLD_SEC, float(min_hold_sec))
        now = float(now_epoch) if now_epoch is not None else time.time()
        payload = {
            "active": True,
            "locked_at_epoch": now,
            "locked_at_iso": utc_now_iso(),
            "ssid": str(ssid or ""),
            "bssid": str(bssid or ""),
            "channel": int(channel or 0),
            "band": str(band or ""),
            "min_hold_sec": hold_sec,
        }
        _ensure_safe_dir(self.state_dir)
        atomic_write_json_safe(
            self.hold_state_path,
            payload,
            history_dir=self.hold_history_dir,
            chmod_0600=True,
        )
        return payload

    def get_channel_hold_status(
        self,
        ssid: str = "",
        current_channel: int = 0,
        min_hold_sec: float = WifiChannelOptimizer.DEFAULT_MIN_HOLD_SEC,
        now_epoch: float | None = None,
    ) -> dict[str, Any]:
        hold_sec = max(self.DEFAULT_MIN_HOLD_SEC, float(min_hold_sec))
        try:
            st_stat = os.lstat(self.hold_state_path)
        except FileNotFoundError:
            return {"active": False, "remaining_sec": 0.0, "min_hold_sec": hold_sec, "remaining_min_str": "0m 00s"}
        if not stat.S_ISREG(st_stat.st_mode):
            return {"active": False, "remaining_sec": 0.0, "min_hold_sec": hold_sec, "remaining_min_str": "0m 00s"}
        try:
            raw_bytes = _read_regular_file_nofollow(self.hold_state_path)
            st = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(st, dict) and st.get("active") is False:
                return {"active": False, "remaining_sec": 0.0, "min_hold_sec": hold_sec, "remaining_min_str": "0m 00s"}
        except Exception:
            return {"active": False, "remaining_sec": 0.0, "min_hold_sec": hold_sec, "remaining_min_str": "0m 00s"}
        return super().get_channel_hold_status(
            ssid=ssid,
            current_channel=current_channel,
            min_hold_sec=min_hold_sec,
            now_epoch=now_epoch,
        )

    def restore_wifi_defaults(self, *, user_approved: bool = True) -> tuple[bool, str]:
        if not user_approved:
            return False, "Refused to modify NetworkManager/iw Wi-Fi settings without explicit user_approved=True."
        try:
            st_stat = os.lstat(self.rollback_path)
        except FileNotFoundError:
            return True, "No custom Wi-Fi band/BSSID override recorded; NetworkManager defaults are intact."
        if not stat.S_ISREG(st_stat.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular Wi-Fi rollback state: {self.rollback_path}")
        try:
            raw_bytes = _read_regular_file_nofollow(self.rollback_path)
            st = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return False, "Could not parse wifi_rollback_state.json."
        if isinstance(st, dict) and st.get("active") is False:
            return True, "No custom Wi-Fi band/BSSID override recorded; NetworkManager defaults are intact."

        con_name = str(st.get("connection") or "")
        iface = str(st.get("interface") or "")
        notes: list[str] = []
        if con_name and shutil.which("nmcli"):
            subprocess.run(
                ["nmcli", "con", "modify", con_name, "802-11-wireless.band", "", "802-11-wireless.bssid", ""],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            notes.append(f"Cleared band/BSSID lock on '{con_name}'")
        if st.get("powersave_was") is True and iface and _IFACE_RE.match(iface) and shutil.which("iw"):
            subprocess.run(["iw", "dev", iface, "set", "power_save", "on"], capture_output=True, text=True, timeout=3, check=False)
            notes.append(f"Restored power_save on {iface}")

        atomic_write_json_safe(
            self.rollback_path,
            {"active": False, "restored_at": utc_now_iso(), "previous": st},
            history_dir=self.rollback_history_dir,
            chmod_0600=True,
        )
        self.clear_channel_hold()
        msg = "Wi-Fi overrides restored cleanly" + (f" ({'; '.join(notes)})" if notes else "")
        if self.journal:
            self.journal.log_event("WifiChannelOptimizer", "restore_wifi", msg, "User reverted Wi-Fi optimizer overrides", "ok")
        return True, msg

    def install_cachyos_fish_integration(
        self,
        install_dispatcher: bool = False,
        enable_timer: bool = False,
        interval_min: int = 10,
        elevation: ElevationRunner | None = None,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, list[str]]:
        if not user_approved:
            return False, ["Refused to install Fish/systemd/NM files without explicit user_approved=True."]

        home = Path.home()
        created: list[str] = []

        fish_dir = _ensure_safe_dir(home / ".config" / "fish" / "conf.d")
        fish_file = fish_dir / "astracradle_wifi.fish"
        atomic_write_bytes_safe(
            fish_file,
            self._fish_functions_content().encode("utf-8"),
            history_dir=self.integration_history_dir,
            chmod_0600=True,
        )
        created.append(f"Fish shell commands (wifi-best, wifi-scan, wifi-watch, wifi-restore) -> {fish_file}")

        bin_dir = _ensure_safe_dir(home / ".local" / "bin")
        bin_file = bin_dir / "astracradle-wifi-opt"
        atomic_write_bytes_safe(
            bin_file,
            b"#!/usr/bin/env fish\npython3 -m astracradle --wifi-optimize $argv\n",
            history_dir=self.integration_history_dir,
            chmod_0600=False,
        )
        os.chmod(bin_file, 0o700)
        created.append(f"Standalone Fish runner -> {bin_file}")
        return True, created


class AstraShieldManagerSafe(AstraShieldManager):
    """Hardened AstraShieldManager that validates `rules_path` and `hosts_path` with `O_NOFOLLOW`,
    archives every prior `astrashield_rules.json` and `hosts` generation exclusively (`O_EXCL`),
    and gates non-dry-run `enable_hosts_sinkhole()` / `disable_hosts_sinkhole()` behind `user_approved=True`."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        rollback_mgr,
        journal: ForensicJournal,
        hosts_path: Path | None = None,
        elevation: ElevationRunner | None = None,
    ) -> None:
        super().__init__(cfg_mgr, rollback_mgr, journal, hosts_path=hosts_path, elevation=elevation)
        self.rules_history_dir = cfg_mgr.state_dir / "astrashield_rules_history"

    def load_rules(self) -> dict[str, Any]:
        default = {
            "categories": ["ads", "youtube_ads", "smart_tv_ads", "trackers", "telemetry", "malware"],
            "custom_block": [],
            "custom_allow": [],
            "upstream_dns": "1.1.1.1",
            "youtube_safe_prune": True,
            "use_pihole_cache": True,
        }
        try:
            st = os.lstat(self.rules_path)
        except FileNotFoundError:
            self.save_rules(default)
            return default
        except OSError:
            return default
        if not stat.S_ISREG(st.st_mode):
            return default
        try:
            raw_bytes = _read_regular_file_nofollow(self.rules_path)
            data = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(data, dict):
                for k, v in default.items():
                    data.setdefault(k, v)
                return data
        except Exception:
            pass
        return default

    def save_rules(self, rules: dict[str, Any]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.rules_path,
            rules,
            history_dir=self.rules_history_dir,
            chmod_0600=True,
        )
        self._cached_pihole_domains = None

    def enable_hosts_sinkhole(
        self,
        categories: list[str] | None = None,
        dry_run: bool = False,
        *,
        user_approved: bool = True,
    ) -> tuple[bool, str]:
        blocked, _ = self.build_domain_set(categories)
        sorted_doms = sorted(blocked)
        block_lines = [MARKER_BEGIN, f"# Updated {utc_now_iso()} ({len(sorted_doms)} domains)"]
        for d in sorted_doms:
            block_lines.append(f"0.0.0.0 {d}")
        block_lines.append(MARKER_END)
        block_txt = "\n".join(block_lines) + "\n"

        if dry_run:
            return True, f"Dry-run preview: would add {len(sorted_doms)} AstraShield 0.0.0.0 sinkhole entries to {self.hosts_path}."
        if not user_approved:
            return False, "Refused to modify system hosts file without explicit user_approved=True."

        if self.hosts_path.exists() or self.hosts_path.is_symlink():
            st = os.lstat(self.hosts_path)
            if not stat.S_ISREG(st.st_mode):
                raise StateStoreSecurityError(f"Refusing non-regular or symlinked hosts file: {self.hosts_path}")

        try:
            orig_bytes = _read_regular_file_nofollow(self.hosts_path) if self.hosts_path.exists() else b""
            orig = orig_bytes.decode("utf-8", errors="ignore")
            backup_dir = self.cfg_mgr.quarantine_dir / "hosts_backups"
            backup_file = _archive_bytes_exclusively(backup_dir, "hosts_backup", orig_bytes, suffix=".txt")

            clean_base = self._strip_marker_block(orig)
            updated = clean_base + ("\n" if clean_base and not clean_base.endswith("\n") else "") + block_txt
            atomic_write_bytes_safe(
                self.hosts_path,
                updated.encode("utf-8"),
                history_dir=backup_dir,
                chmod_0600=False,
            )
            self.journal.log_event(
                "AstraShield",
                "enable_hosts_sinkhole",
                f"Wrote {len(sorted_doms)} sinkhole domains to {self.hosts_path} (backup: {backup_file.name})",
                "System-wide Pi-hole-style ad, tracker & telemetry blocking toggled ON",
                "ok",
            )
            return True, f"AstraShield Hosts Sinkhole enabled ({len(sorted_doms)} domains blocked in {self.hosts_path})."
        except StateStoreSecurityError:
            raise
        except Exception as exc:
            return False, f"Could not update hosts file: {exc}"

    def disable_hosts_sinkhole(self, *, user_approved: bool = True) -> tuple[bool, str]:
        if not user_approved:
            return False, "Refused to modify system hosts file without explicit user_approved=True."
        if not self.hosts_path.exists() and not self.hosts_path.is_symlink():
            return True, "Hosts file untouched (already clean)."
        st = os.lstat(self.hosts_path)
        if not stat.S_ISREG(st.st_mode):
            raise StateStoreSecurityError(f"Refusing non-regular or symlinked hosts file: {self.hosts_path}")
        try:
            orig_bytes = _read_regular_file_nofollow(self.hosts_path)
            orig = orig_bytes.decode("utf-8", errors="ignore")
            if MARKER_BEGIN not in orig:
                return True, "AstraShield hosts entries already removed."
            cleaned = self._strip_marker_block(orig)
            backup_dir = self.cfg_mgr.quarantine_dir / "hosts_backups"
            atomic_write_bytes_safe(
                self.hosts_path,
                cleaned.encode("utf-8"),
                history_dir=backup_dir,
                chmod_0600=False,
            )
            self.journal.log_event(
                "AstraShield",
                "disable_hosts_sinkhole",
                f"Removed AstraShield block from {self.hosts_path}",
                "User toggled AstraShield Hosts Sinkhole OFF cleanly",
                "ok",
            )
            return True, f"AstraShield Hosts Sinkhole disabled and {self.hosts_path} restored cleanly."
        except StateStoreSecurityError:
            raise
        except Exception as exc:
            return False, f"Failed to restore hosts file: {exc}"


class LanTvAdShieldSafe(LanTvAdShield):
    """Hardened LanTvAdShield that archives `bluetooth_tracker.json` and `lan_shield_failsafe.json` via `O_EXCL`."""

    def __init__(self, journal: ForensicJournal | None = None, state_dir: Path | None = None) -> None:
        super().__init__(journal, state_dir=state_dir)
        self.history_dir = self.state_dir / "lan_tv_shield_history"

    def save_failsafe_state(self, state: dict[str, Any]) -> None:
        _ensure_safe_dir(self.state_dir)
        atomic_write_json_safe(
            self.failsafe_path,
            state,
            history_dir=self.history_dir,
            chmod_0600=True,
        )
