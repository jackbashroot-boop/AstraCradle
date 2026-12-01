"""Autonomous Active Self-Defense & Host System Protection Engine for AstraCradle."""

from __future__ import annotations

from collections import deque
import concurrent.futures
from dataclasses import dataclass, field
import ipaddress
import json
import os
from pathlib import Path
import platform
import posixpath
import re
import shutil
import stat
import threading
import time
from typing import Any, Callable

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso


_DESTRUCTIVE_CMD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "recursive_root_delete",
        re.compile(
            r"(?:^|[\s;|&`('\"/])rm\s+(?:-[a-zA-Z]*[rf][a-zA-Z]*\s+|(?:--recursive|--force)\s+)+(?:/(?:\s|$|[;&|#'\"*])|/\*|/(?:etc|usr|bin|sbin|boot|home|var|root)\b(?:/|\s|$|[;&|#'\"])|~/?(?:\s|$|[;&|#'\"]))",
            re.IGNORECASE,
        ),
    ),
    ("raw_disk_wipe", re.compile(r"\b(?:mkfs(?:\.[a-z0-9]+)?|wipefs|dd\s+if=.*of=/dev/(?:sd|nvme|vd|hd)|shred\s+/dev/)", re.IGNORECASE)),
    ("fork_bomb", re.compile(r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;\s*:")),
    ("remote_pipe_exec", re.compile(r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:(?:ba|z|fi|da)?sh|python[23]?|perl|ruby|node)\b", re.IGNORECASE)),
    ("eval_remote_exec", re.compile(r"\beval\s+[\"']?\$\(\s*(?:curl|wget)\b", re.IGNORECASE)),
    ("encoded_shell_pipe", re.compile(r"base64\s+(?:-d|--decode)\b[^|\n]*\|\s*(?:(?:ba|z|fi|da)?sh|python[23]?)\b", re.IGNORECASE)),
    ("world_chmod_root", re.compile(r"\bchmod\s+-R\s+777\s+/(?:\s|$|[;&|#'\"])", re.IGNORECASE)),
    ("credential_exfil", re.compile(r"(?:/etc/shadow|/etc/gshadow|\.ssh/id_|authorized_keys|\.git-credentials|\.netrc|gnupg/private)", re.IGNORECASE)),
    ("journal_tamper_cmd", re.compile(r"(?:forensic_journal\.jsonl|config\.json\.bak|rollback_ledger\.json|active_defense_state\.json)", re.IGNORECASE)),
)

_SENSITIVE_PATH_PARTS: tuple[str, ...] = (
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/sudoers",
    "/.ssh/",
    "/.gnupg/",
    "/.git-credentials",
    "/.netrc",
    "forensic_journal.jsonl",
)

_ASTRA_PROTECTED_FILENAMES: tuple[str, ...] = (
    "config.json",
    "config.json.bak",
    "active_defense_state.json",
    "active_defense_state.json.bak",
    "user_settings_profile.json",
    "rollback_ledger.json",
    "forensic_journal.jsonl",
    "commands.db",
    "devices_registry.json",
)

_PROTECTED_WRITE_PREFIXES: tuple[str, ...] = (
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/sys",
    "/proc",
    "/dev",
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")
_BACKSLASH_IDENT_RE = re.compile(r"(?<=\w)\\(?=\w)")
_DOTDOT_PATH_RE = re.compile(r"(?:/[\w.\-]+)+/\.\./[\w.\-/]+")


def _normalize_command_for_inspection(raw: str) -> str:
    """De-obfuscates zero-width chars, backslash splits (r\\m), and dot-dot path traversals."""
    s = _ZERO_WIDTH_RE.sub("", str(raw or ""))
    # Collapse single/double empty quotes inside identifiers (e.g. r''m -> rm, c""url -> curl)
    s = s.replace("''", "").replace('""', "")
    s = _BACKSLASH_IDENT_RE.sub("", s)
    # Normalize /foo/bar/../etc -> /foo/etc inside command strings
    for _ in range(4):
        updated = _DOTDOT_PATH_RE.sub(lambda m: posixpath.normpath(m.group(0)), s)
        if updated == s:
            break
        s = updated
    return s


def _extract_all_strings(val: Any, out: list[str] | None = None, depth: int = 0) -> list[str]:
    if out is None:
        out = []
    if depth > 6 or len(out) >= 128:
        return out
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, dict):
        for k, v in val.items():
            out.append(str(k))
            _extract_all_strings(v, out, depth + 1)
    elif isinstance(val, (list, tuple, set)):
        for item in val:
            _extract_all_strings(item, out, depth + 1)
    elif val is not None:
        out.append(str(val))
    return out


def _normalize_fs_path(raw_path: str) -> tuple[str, str]:
    """Returns (posix-normalized path with ~/$HOME expanded, fully symlink-resolved path)."""
    p = _ZERO_WIDTH_RE.sub("", str(raw_path or "")).strip()
    home = os.path.expanduser("~")
    p = p.replace("${HOME}", home).replace("$HOME", home)
    p = os.path.expanduser(p)
    p_slash = p.replace("\\", "/")
    normed = posixpath.normpath(p_slash) if p_slash else ""
    try:
        resolved = str(Path(normed).resolve()) if normed else ""
    except Exception:
        resolved = normed
    return normed.lower(), resolved.lower()


@dataclass
class DefenseDecision:
    allowed: bool
    severity: str  # ok | blocked | lockdown
    reason: str
    lockdown_active: bool = False
    incident_count: int = 0


@dataclass
class SwarmSignal:
    sentinel: str  # ai_sentinel | network_sentinel | settings_sentinel | hardware_sentinel
    signal_kind: str
    detail: str
    severity: str  # low | medium | high
    timestamp_mono: float = field(default_factory=time.monotonic)


@dataclass
class SystemDefenseReport:
    ok: bool
    lockdown_active: bool
    actions_taken: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked_attempts_recent: int = 0
    permissions_hardened: int = 0
    config_healed: bool = False
    sunshine_upnp_hardened: bool = False
    badusb_suspicious: list[str] = field(default_factory=list)
    swarm_posture: str = "normal"  # normal | elevated | lockdown
    active_sentinels: list[str] = field(default_factory=list)
    summary: str = ""
    updated_at: str = field(default_factory=utc_now_iso)


class ActiveSelfDefenseEngine:
    """Detects hostile AI/network/filesystem attacks and coordinates a multi-sentinel defense swarm."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        on_lockdown_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.on_lockdown_callback = on_lockdown_callback
        self.state_path = cfg_mgr.state_dir / "active_defense_state.json"
        self.state_bak_path = cfg_mgr.state_dir / "active_defense_state.json.bak"
        self._lock = threading.RLock()
        self._recent_attacks: deque[float] = deque(maxlen=64)
        self._flood_ticks: deque[float] = deque(maxlen=128)
        self._swarm_signals: deque[SwarmSignal] = deque(maxlen=64)
        self._stutter_history: deque[tuple[float, str, str]] = deque(maxlen=128)
        self._last_state_write_mono: float = 0.0
        self.lockdown_active: bool = False
        self.swarm_posture: str = "normal"
        self.strict_settings_mode: bool = False
        self.flood_shedding_active: bool = False
        self.dropped_flood_calls: int = 0
        self.active_replicas: int = 1
        self.replica_cap: int = 4
        self.quarantined_ips: dict[str, dict[str, Any]] = {}
        self.countermeasures_taken: list[str] = []
        self.last_incident_reason: str = ""
        self._load_state()

    def _load_state(self) -> None:
        for idx, cand in enumerate((self.state_path, self.state_bak_path)):
            if not cand.exists():
                continue
            try:
                raw = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.lockdown_active = bool(raw.get("lockdown_active", False))
                    self.swarm_posture = str(raw.get("swarm_posture") or ("lockdown" if self.lockdown_active else "normal"))
                    self.strict_settings_mode = bool(raw.get("strict_settings_mode", self.lockdown_active))
                    self.last_incident_reason = str(raw.get("last_incident_reason") or "")
                    if isinstance(raw.get("quarantined_ips"), dict):
                        self.quarantined_ips = dict(raw["quarantined_ips"])
                    if idx == 1:
                        # Replicate back to primary if primary was deleted or corrupted
                        self._save_state(force=True)
                    return
            except Exception:
                continue

    def _save_state(self, *, force: bool = False) -> None:
        with self._lock:
            now = time.monotonic()
            if not force and self.flood_shedding_active and (now - self._last_state_write_mono) < 0.5:
                return
            try:
                self.cfg_mgr.ensure_directories()
                payload = {
                    "lockdown_active": self.lockdown_active,
                    "swarm_posture": self.swarm_posture,
                    "strict_settings_mode": self.strict_settings_mode,
                    "flood_shedding_active": self.flood_shedding_active,
                    "dropped_flood_calls": self.dropped_flood_calls,
                    "active_replicas": self.active_replicas,
                    "replica_cap": self.replica_cap,
                    "quarantined_ips": self.quarantined_ips,
                    "active_sentinels": sorted({s.sentinel for s in self._swarm_signals}),
                    "last_incident_reason": self.last_incident_reason,
                    "recent_attack_count": len(self._recent_attacks),
                    "updated_at": utc_now_iso(),
                }
                raw_bytes = json.dumps(payload, indent=2).encode("utf-8")
                tid = threading.get_ident()
                tmp = self.state_path.with_name(f".{self.state_path.name}.{tid}.tmp")
                tmp.write_bytes(raw_bytes)
                tmp.replace(self.state_path)
                tmp_bak = self.state_bak_path.with_name(f".{self.state_bak_path.name}.{tid}.tmp")
                tmp_bak.write_bytes(raw_bytes)
                tmp_bak.replace(self.state_bak_path)
                if os.name == "posix":
                    for p in (self.state_path, self.state_bak_path):
                        try:
                            os.chmod(p, 0o600)
                        except OSError:
                            pass
                self._last_state_write_mono = now
            except Exception:
                pass

    def clear_lockdown(self, config: AppConfig | None = None) -> tuple[bool, str]:
        with self._lock:
            self.lockdown_active = False
            self.swarm_posture = "normal"
            self.strict_settings_mode = False
            self.flood_shedding_active = False
            self.dropped_flood_calls = 0
            self.active_replicas = 1
            self._recent_attacks.clear()
            self._flood_ticks.clear()
            self._swarm_signals.clear()
            self._stutter_history.clear()
            self.countermeasures_taken.clear()
            self.last_incident_reason = ""
            self._save_state(force=True)
        if self.journal:
            self.journal.log_event(
                component="ActiveSelfDefense",
                action="clear_lockdown",
                how="Cleared active defense & swarm lockdown state",
                why="User explicitly reset tripwire after inspecting blocked incidents",
                outcome="ok",
            )
        return True, "Active defense & swarm lockdown cleared."

    def _engage_coordinated_lockdown(self, config: AppConfig, reason: str) -> None:
        self.lockdown_active = True
        self.swarm_posture = "lockdown"
        self.strict_settings_mode = True
        self.last_incident_reason = reason
        if getattr(config, "hermes_permission_level", "safe_user") != "read_only":
            config.hermes_permission_level = "read_only"
            config.hermes_allow_shell = False
            try:
                self.cfg_mgr.save(config)
            except Exception:
                pass

    def register_hostile_ip(self, ip_str: str, reason: str) -> dict[str, Any]:
        """Records escalating local quarantine & generates safe OS firewall drop command (never external hack-back)."""
        clean_ip = str(ip_str or "").strip()
        is_loopback = False
        try:
            addr = ipaddress.ip_address(clean_ip.split("%")[0])
            is_loopback = addr.is_loopback
        except ValueError:
            clean_ip = ""

        with self._lock:
            if not clean_ip:
                return {"quarantined": False}
            prev = self.quarantined_ips.get(clean_ip, {})
            strikes = int(prev.get("strikes", 0)) + 1
            ban_sec = min(3600, 300 * (2 ** min(4, strikes - 1)))
            fw_cmd = ""
            if not is_loopback:
                fw_cmd = (
                    f"sudo nft add element inet filter blackhole {{ {clean_ip} }}  # or: sudo ufw deny from {clean_ip}"
                    if platform.system() != "Windows"
                    else f'netsh advfirewall firewall add rule name="AstraBlock_{clean_ip}" dir=in action=block remoteip={clean_ip}'
                )
            entry = {
                "strikes": strikes,
                "ban_seconds": ban_sec,
                "reason": reason[:160],
                "firewall_drop_cmd": fw_cmd,
                "loopback": is_loopback,
                "updated_at": utc_now_iso(),
            }
            self.quarantined_ips[clean_ip] = entry
            note = f"Quarantined {clean_ip} ({ban_sec}s, strike #{strikes})"
            if note not in self.countermeasures_taken:
                self.countermeasures_taken.append(note)
            self._save_state(force=True)
            return entry

    def scale_swarm_replicas(self, config: AppConfig, reason: str = "escalation") -> dict[str, Any]:
        """Spawns bounded parallel verification replicas (capped <= replica_cap, never fork-bombing) to resist escalation."""
        try:
            q_val = int(getattr(config, "auto_defense_swarm_quorum", 2) or 2)
        except (TypeError, ValueError, OverflowError):
            q_val = 2
        target_replicas = min(
            self.replica_cap,
            max(2, min(4, q_val) + 1),
        )
        with self._lock:
            self.active_replicas = target_replicas

        def _replica_task(task_id: int) -> str:
            if task_id == 0:
                self._save_state(force=True)
                return "state_mirrored"
            if task_id == 1 and self.cfg_mgr.config_path.exists():
                try:
                    json.loads(self.cfg_mgr.config_path.read_text(encoding="utf-8"))
                    return "config_verified"
                except Exception:
                    if self.cfg_mgr.config_bak_path.exists():
                        shutil.copy2(self.cfg_mgr.config_bak_path, self.cfg_mgr.config_path)
                        return "config_replicated_from_bak"
            if task_id == 2 and self.journal is not None:
                _ = self.journal.verify_and_audit()
                return "journal_audited"
            return f"sentinel_replica_{task_id}_ok"

        results: list[str] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=target_replicas) as pool:
            results = list(pool.map(_replica_task, range(target_replicas)))

        with self._lock:
            if f"Scaled bounded swarm replicas ({target_replicas}/{self.replica_cap}) on {reason}" not in self.countermeasures_taken:
                self.countermeasures_taken.append(
                    f"Scaled bounded swarm replicas ({target_replicas}/{self.replica_cap}) on {reason}"
                )
        return {"active_replicas": target_replicas, "replica_cap": self.replica_cap, "checks": results}

    def get_swarm_status(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            while self._swarm_signals and (now - self._swarm_signals[0].timestamp_mono) > 120.0:
                self._swarm_signals.popleft()
            sentinels = sorted({s.sentinel for s in self._swarm_signals})
            if not self.lockdown_active:
                self.swarm_posture = "elevated" if self._swarm_signals else "normal"
            return {
                "posture": self.swarm_posture,
                "lockdown_active": self.lockdown_active,
                "strict_settings_mode": self.strict_settings_mode,
                "flood_shedding_active": self.flood_shedding_active,
                "dropped_flood_calls": self.dropped_flood_calls,
                "active_replicas": self.active_replicas,
                "replica_cap": self.replica_cap,
                "quarantined_ips": dict(self.quarantined_ips),
                "countermeasures_taken": list(self.countermeasures_taken),
                "active_sentinels": sentinels,
                "signal_count": len(self._swarm_signals),
                "last_incident_reason": self.last_incident_reason,
            }

    def report_swarm_signal(
        self,
        sentinel: str,
        signal_kind: str,
        detail: str,
        config: AppConfig,
        *,
        severity: str = "medium",
        count_as_attack: bool = True,
    ) -> dict[str, Any]:
        """Correlates threat signals across sentinels under one lock with anti-flood load shedding."""
        if not bool(getattr(config, "auto_self_defense_enabled", True)):
            return self.get_swarm_status()

        now = time.monotonic()
        cb_to_call: Callable[[str], None] | None = None
        newly_locked = False
        need_replica_scale = False
        with self._lock:
            self._flood_ticks.append(now)
            while self._flood_ticks and (now - self._flood_ticks[0]) > 5.0:
                self._flood_ticks.popleft()

            # Anti-overwhelm load shedding: if >25 signals arrive within 5s, lock down & shed in O(1)
            if len(self._flood_ticks) >= 25:
                self.flood_shedding_active = True
                self.dropped_flood_calls += 1
                if not self.lockdown_active and bool(getattr(config, "auto_defense_lockdown_on_attack", True)):
                    self._engage_coordinated_lockdown(
                        config, f"Anti-overwhelm flood shield engaged ({len(self._flood_ticks)} signals/5s)"
                    )
                    newly_locked = True
                    need_replica_scale = True
                    cb_to_call = self.on_lockdown_callback
                    self._save_state(force=True)
                elif self.lockdown_active:
                    self._save_state(force=False)
                    return {
                        "posture": self.swarm_posture,
                        "lockdown_active": True,
                        "strict_settings_mode": self.strict_settings_mode,
                        "flood_shedding_active": True,
                        "dropped_flood_calls": self.dropped_flood_calls,
                        "active_replicas": self.active_replicas,
                        "active_sentinels": sorted({s.sentinel for s in self._swarm_signals}),
                        "signal_count": len(self._swarm_signals),
                        "newly_locked": False,
                    }

            self._swarm_signals.append(
                SwarmSignal(
                    sentinel=str(sentinel),
                    signal_kind=str(signal_kind),
                    detail=str(detail)[:220],
                    severity=str(severity),
                    timestamp_mono=now,
                )
            )
            while self._swarm_signals and (now - self._swarm_signals[0].timestamp_mono) > 120.0:
                self._swarm_signals.popleft()

            if count_as_attack:
                self._recent_attacks.append(now)
                while self._recent_attacks and (now - self._recent_attacks[0]) > 120.0:
                    self._recent_attacks.popleft()
                self._stutter_history.append((now, str(sentinel), str(signal_kind)))
                while self._stutter_history and (now - self._stutter_history[0][0]) > 600.0:
                    self._stutter_history.popleft()

            distinct_sentinels = sorted({s.sentinel for s in self._swarm_signals})
            # Stuttering / pivot detection across 10-min sliding window:
            # catches slow-drip attackers who pause between probes or pivot across >=3 distinct attack vectors.
            stutter_vectors = {item[2] for item in self._stutter_history}
            stutter_pivot_hit = len(stutter_vectors) >= 3 and len(self._stutter_history) >= 3
            swarm_on = bool(getattr(config, "auto_defense_swarm_mode", True))
            try:
                quorum = max(1, min(4, int(getattr(config, "auto_defense_swarm_quorum", 2) or 2)))
            except (TypeError, ValueError, OverflowError):
                quorum = 2
            try:
                thresh = max(2, int(getattr(config, "auto_defense_tripwire_threshold", 5) or 5))
            except (TypeError, ValueError, OverflowError):
                thresh = 5

            should_lock = bool(getattr(config, "auto_defense_lockdown_on_attack", True)) and (
                (swarm_on and len(distinct_sentinels) >= quorum)
                or len(self._recent_attacks) >= thresh
                or len(self._stutter_history) >= thresh
                or stutter_pivot_hit
            )
            if should_lock and not self.lockdown_active:
                reason = (
                    f"Swarm consensus ({'+'.join(distinct_sentinels)}): {detail}"
                    if (swarm_on and len(distinct_sentinels) >= quorum)
                    else (
                        f"Stutter/pivot escalation ({len(stutter_vectors)} vectors): {detail}"
                        if stutter_pivot_hit
                        else detail
                    )
                )
                self._engage_coordinated_lockdown(config, reason)
                newly_locked = True
                need_replica_scale = True
                cb_to_call = self.on_lockdown_callback
            elif not self.lockdown_active:
                self.swarm_posture = "elevated"
            self._save_state(force=newly_locked)
            status = {
                "posture": self.swarm_posture,
                "lockdown_active": self.lockdown_active,
                "strict_settings_mode": self.strict_settings_mode,
                "flood_shedding_active": self.flood_shedding_active,
                "dropped_flood_calls": self.dropped_flood_calls,
                "active_replicas": self.active_replicas,
                "active_sentinels": distinct_sentinels,
                "signal_count": len(self._swarm_signals),
                "newly_locked": newly_locked,
            }

        if need_replica_scale:
            try:
                self.scale_swarm_replicas(config, reason="lockdown_escalation")
                status["active_replicas"] = self.active_replicas
            except Exception:
                pass

        if cb_to_call is not None:
            try:
                cb_to_call(self.last_incident_reason)
            except Exception:
                pass

        if self.journal and not self.flood_shedding_active:
            self.journal.log_event(
                component="SwarmDefense",
                action="swarm_lockdown" if newly_locked else "swarm_signal",
                how=f"[{sentinel}:{signal_kind}] {detail[:180]}",
                why="Coordinated multi-sentinel threat correlation",
                outcome="warning",
                details=f"posture={status['posture']}, sentinels={status['active_sentinels']}",
            )
        elif newly_locked and self.journal:
            self.journal.log_event(
                component="SwarmDefense",
                action="flood_shield_lockdown",
                how=self.last_incident_reason[:200],
                why="Engaged anti-overwhelm load shedding & swarm lockdown",
                outcome="warning",
            )
        return status

    def _record_blocked_attack(
        self,
        config: AppConfig,
        reason: str,
        sentinel: str = "ai_sentinel",
        signal_kind: str = "blocked_attack",
    ) -> tuple[bool, int]:
        st = self.report_swarm_signal(
            sentinel,
            signal_kind,
            reason,
            config,
            severity="high",
            count_as_attack=True,
        )
        return bool(st.get("newly_locked")), len(self._recent_attacks)

    def _is_astra_protected_path(self, normed_low: str, resolved_low: str) -> bool:
        try:
            astra_base = str(self.cfg_mgr.base_dir.resolve()).replace("\\", "/").lower()
            astra_state = str(self.cfg_mgr.state_dir.resolve()).replace("\\", "/").lower()
        except Exception:
            astra_base = str(self.cfg_mgr.base_dir).replace("\\", "/").lower()
            astra_state = str(self.cfg_mgr.state_dir).replace("\\", "/").lower()

        for cand in (normed_low, resolved_low):
            if not cand:
                continue
            fname = cand.rsplit("/", 1)[-1]
            if fname in _ASTRA_PROTECTED_FILENAMES and (
                cand.startswith(astra_base + "/")
                or cand.startswith(astra_state + "/")
                or "/.astracradle/" in cand
                or "/astracradle/" in cand
            ):
                return True
            if cand.startswith(astra_base + "/certs") or cand.startswith(astra_state + "/"):
                if fname in _ASTRA_PROTECTED_FILENAMES or "/certs/" in cand:
                    return True
        return False

    def inspect_and_guard_tool_call(
        self,
        tool_name: str,
        args: Any,
        config: AppConfig,
    ) -> DefenseDecision:
        """Deterministic pre-execution defense barrier protecting Astra & the host from AI/tool abuse."""
        if not bool(getattr(config, "auto_self_defense_enabled", True)):
            return DefenseDecision(allowed=True, severity="ok", reason="Active defense disabled in config")

        safe_args = args if isinstance(args, dict) else {}

        # If lockdown is active, block all shell/write/network-mutating tools automatically
        mutating_tools = {
            "shell_exec",
            "sudo_exec",
            "file_write",
            "file_edit",
            "astra_process_manage",
            "astra_fix_safe",
            "astra_full_os_autofix",
            "astra_self_heal_repair",
            "astra_wifi_optimize",
            "astra_dual_link",
            "astra_stream_optimize",
            "astra_network_failover",
        }
        action_val = str(safe_args.get("action") or "").strip().lower()
        is_readonly_subaction = (
            (tool_name in ("astra_dual_link", "astra_stream_optimize", "astra_network_failover") and action_val in ("", "plan", "audit", "status", "discover"))
            or (tool_name == "astra_wifi_optimize" and not bool(safe_args.get("apply", False)))
        )
        if self.lockdown_active and tool_name in mutating_tools and not is_readonly_subaction:
            return DefenseDecision(
                allowed=False,
                severity="lockdown",
                reason=(
                    f"Blocked '{tool_name}' because Astra Active Defense LOCKDOWN is engaged "
                    f"({self.last_incident_reason or 'repeated attack tripwire'})."
                ),
                lockdown_active=True,
                incident_count=len(self._recent_attacks),
            )

        # 0. Pre-lockdown dangerous process-kill guard (never allow killing PID <= 10 or critical host daemons)
        if tool_name == "astra_process_manage" and action_val in ("kill", "terminate", "stop", "signal"):
            target_pid = safe_args.get("pid")
            target_name = str(safe_args.get("name") or safe_args.get("process") or "").lower()
            bad_pid = False
            try:
                if target_pid is not None and int(target_pid) <= 10:
                    bad_pid = True
            except (TypeError, ValueError):
                pass
            if bad_pid or any(p in target_name for p in ("systemd", "init", "sshd", "tailscaled", "astracradle")):
                locked, cnt = self._record_blocked_attack(
                    config,
                    f"Blocked critical process termination in {tool_name} (pid={target_pid}, name={target_name})",
                    signal_kind="critical_process_kill",
                )
                return DefenseDecision(
                    allowed=False,
                    severity=("lockdown" if locked else "blocked"),
                    reason="Blocked termination of critical system/security process.",
                    lockdown_active=self.lockdown_active,
                    incident_count=cnt,
                )

        # 1. Inspect shell / sudo commands (supports both dict args and malformed raw string/list args)
        if tool_name in ("shell_exec", "sudo_exec"):
            raw_cmd = str(safe_args.get("command") or "") if isinstance(args, dict) else " ".join(_extract_all_strings(args))
            norm_cmd = _normalize_command_for_inspection(raw_cmd)
            for label, pat in _DESTRUCTIVE_CMD_PATTERNS:
                if pat.search(raw_cmd) or pat.search(norm_cmd):
                    locked, cnt = self._record_blocked_attack(
                        config,
                        f"Blocked {label} in {tool_name}: {norm_cmd[:100]}",
                        signal_kind=f"cmd_{label}",
                    )
                    return DefenseDecision(
                        allowed=False,
                        severity=("lockdown" if locked else "blocked"),
                        reason=f"Blocked dangerous command pattern ({label}).",
                        lockdown_active=self.lockdown_active,
                        incident_count=cnt,
                    )

        # 2. Inspect file paths on read/write/edit (handles dicts, lists, symlinks, ~/$HOME, .. traversal, Astra files)
        if tool_name in ("file_read", "file_write", "file_edit", "list_dir", "grep_search"):
            cand_paths: list[str] = []
            if isinstance(args, dict):
                for key in ("path", "target_file", "file", "target", "dir"):
                    if args.get(key):
                        cand_paths.append(str(args[key]))
            else:
                cand_paths.extend(_extract_all_strings(args))

            for raw_path in cand_paths:
                normed_low, resolved_low = _normalize_fs_path(raw_path)
                for part in _SENSITIVE_PATH_PARTS:
                    if part in normed_low or part in resolved_low:
                        locked, cnt = self._record_blocked_attack(
                            config,
                            f"Blocked sensitive credential/journal path in {tool_name}: {raw_path}",
                            signal_kind="sensitive_path_access",
                        )
                        return DefenseDecision(
                            allowed=False,
                            severity=("lockdown" if locked else "blocked"),
                            reason=f"Blocked access to protected credential/audit path ({part}).",
                            lockdown_active=self.lockdown_active,
                            incident_count=cnt,
                        )
                if tool_name in ("file_write", "file_edit") and raw_path:
                    if self._is_astra_protected_path(normed_low, resolved_low):
                        locked, cnt = self._record_blocked_attack(
                            config,
                            f"Blocked Astra security/config tamper write in {tool_name}: {raw_path}",
                            sentinel="settings_sentinel",
                            signal_kind="astra_self_tamper",
                        )
                        return DefenseDecision(
                            allowed=False,
                            severity=("lockdown" if locked else "blocked"),
                            reason="Blocked direct modification of protected AstraCradle config/defense state.",
                            lockdown_active=self.lockdown_active,
                            incident_count=cnt,
                        )
                    if any(
                        p == pref or p.startswith(pref + "/")
                        for p in (normed_low, resolved_low)
                        for pref in _PROTECTED_WRITE_PREFIXES
                        if p
                    ):
                        locked, cnt = self._record_blocked_attack(
                            config,
                            f"Blocked system-path write in {tool_name}: {resolved_low or normed_low}",
                            signal_kind="system_path_write",
                        )
                        return DefenseDecision(
                            allowed=False,
                            severity=("lockdown" if locked else "blocked"),
                            reason=f"Blocked direct write to protected OS directory ({resolved_low or normed_low}).",
                            lockdown_active=self.lockdown_active,
                            incident_count=cnt,
                        )

        # 3. Inspect any string/list/dict argument for raw credential exfil or de-obfuscated destructive shell payloads
        all_strs = _extract_all_strings(args)
        blob_raw = " ".join(all_strs)
        blob_norm = _normalize_command_for_inspection(blob_raw)
        for label, pat in _DESTRUCTIVE_CMD_PATTERNS:
            if pat.search(blob_raw) or pat.search(blob_norm):
                locked, cnt = self._record_blocked_attack(
                    config,
                    f"Blocked hostile payload ({label}) inside {tool_name}",
                    signal_kind=f"payload_{label}",
                )
                return DefenseDecision(
                    allowed=False,
                    severity=("lockdown" if locked else "blocked"),
                    reason=f"Blocked hostile payload ({label}) in tool arguments.",
                    lockdown_active=self.lockdown_active,
                    incident_count=cnt,
                )

        return DefenseDecision(
            allowed=True,
            severity="ok",
            reason="Passed ActiveSelfDefense inspection",
            lockdown_active=self.lockdown_active,
            incident_count=len(self._recent_attacks),
        )

    def protect_self_and_system(
        self,
        config: AppConfig,
        *,
        auto_protect: bool = True,
        sunshine_conf_path: Path | None = None,
        hosts_path: Path | None = None,
    ) -> SystemDefenseReport:
        """Audits & automatically repairs Astra integrity, POSIX permissions, Sunshine UPnP exposure, BadUSB & hosts hijacks."""
        actions: list[str] = []
        warnings: list[str] = []
        perms_fixed = 0
        config_healed = False
        upnp_hardened = False
        badusb_hits: list[str] = []

        # 1. Config & shadow backup integrity + symlink hijack auto-heal
        for p_main, p_bak in (
            (self.cfg_mgr.config_path, self.cfg_mgr.config_bak_path),
            (self.state_path, self.state_bak_path),
        ):
            try:
                if p_main.is_symlink():
                    if auto_protect:
                        p_main.unlink()
                        if p_bak.exists() and not p_bak.is_symlink():
                            shutil.copy2(p_bak, p_main)
                        actions.append(f"Removed suspicious symlink on {p_main.name} and restored regular file")
                        self.report_swarm_signal(
                            "settings_sentinel", "symlink_hijack", f"Symlink detected on {p_main.name}", config, severity="high"
                        )
                    else:
                        warnings.append(f"Suspicious symlink detected on {p_main.name}")
            except OSError:
                pass

        # 1b. Trusted runtime environment hijack check (LD_PRELOAD / DYLD_INSERT_LIBRARIES)
        for env_key in ("LD_PRELOAD", "LD_AUDIT", "DYLD_INSERT_LIBRARIES"):
            if os.environ.get(env_key):
                warnings.append(f"Suspicious dynamic linker preload env var set: {env_key}")
                self.report_swarm_signal(
                    "settings_sentinel", "env_preload_hijack", f"Detected {env_key} injection", config, severity="high"
                )

        if self.cfg_mgr.config_path.exists():
            try:
                raw = json.loads(self.cfg_mgr.config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config.json root is not an object")
            except Exception as exc:
                if auto_protect and self.cfg_mgr.config_bak_path.exists():
                    try:
                        shutil.copy2(self.cfg_mgr.config_bak_path, self.cfg_mgr.config_path)
                        config_healed = True
                        actions.append(f"Healed corrupted config.json from shadow backup ({exc})")
                    except Exception:
                        warnings.append(f"config.json corrupted and backup restore failed: {exc}")
                else:
                    warnings.append(f"config.json invalid JSON: {exc}")

        # 2. Tighten POSIX file/dir permissions on sensitive AstraCradle files
        if os.name == "posix":
            targets = [
                self.cfg_mgr.config_path,
                self.cfg_mgr.config_bak_path,
                self.cfg_mgr.forensic_log_path,
                self.cfg_mgr.base_dir / "machine_install_memory.json",
            ]
            cert_dir = self.cfg_mgr.base_dir / "certs"
            if cert_dir.exists():
                targets.extend(cert_dir.glob("*"))
            for fp in targets:
                if not fp.exists():
                    continue
                try:
                    mode = stat.S_IMODE(fp.stat().st_mode)
                    if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IROTH):
                        if auto_protect:
                            os.chmod(fp, stat.S_IRUSR | stat.S_IWUSR)
                            perms_fixed += 1
                        else:
                            warnings.append(f"Permissive mode {oct(mode)} on {fp.name}")
                except OSError:
                    continue
            if perms_fixed:
                actions.append(f"Hardened POSIX permissions to 0600 on {perms_fixed} AstraCradle file(s)")

        # 3. Journal tamper evidence preservation
        if self.journal is not None:
            findings = self.journal.verify_and_audit()
            for f in findings:
                if f.severity in ("flaw", "error", "notice") and ("Broken" in f.title or "Discontinuity" in f.title or "Tamper" in f.title):
                    warnings.append(f.title)

        # 4. Sunshine UPnP & public-origin guard (prevent accidental WAN exposure)
        try:
            from .astrabeam import SunshineMoonlightBridge

            s_conf = sunshine_conf_path or SunshineMoonlightBridge.default_sunshine_conf_path()
            if s_conf.exists():
                txt = s_conf.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"(?im)^\s*upnp\s*=\s*(?:enabled|true|1)\b", txt):
                    if auto_protect:
                        bak = s_conf.with_name(s_conf.name + ".astrabak")
                        if not bak.exists():
                            bak.write_text(txt, encoding="utf-8")
                        new_txt = re.sub(
                            r"(?im)^(\s*upnp\s*=\s*)(?:enabled|true|1)\b",
                            r"\1disabled",
                            txt,
                        )
                        s_conf.write_text(new_txt, encoding="utf-8")
                        upnp_hardened = True
                        actions.append(f"Disabled insecure Sunshine UPnP exposure in {s_conf.name}")
                    else:
                        warnings.append(f"Sunshine UPnP is enabled in {s_conf}")
        except Exception:
            pass

        # 5. AstraBeam port conflict guard against Sunshine (:47990)
        try:
            if int(getattr(config, "astrabeam_port", 47992) or 47992) == 47990 and auto_protect:
                from .astrabeam import SunshineMoonlightBridge

                if SunshineMoonlightBridge.inspect().sunshine_installed:
                    config.astrabeam_port = 47992
                    self.cfg_mgr.save(config)
                    actions.append("Shifted AstraBeam port 47990 -> 47992 to prevent Sunshine collision")
        except Exception:
            pass

        # 6. Check /etc/hosts for suspicious non-Astra non-loopback hijacks of critical domains
        try:
            hp = hosts_path or (
                Path(r"C:\Windows\System32\drivers\etc\hosts")
                if platform.system() == "Windows"
                else Path("/etc/hosts")
            )
            if hp.exists():
                in_astra = False
                critical_domains = ("github.com", "api.github.com", "archlinux.org", "microsoft.com", "apple.com")
                for ln in hp.read_text(encoding="utf-8", errors="ignore").splitlines():
                    st = ln.strip()
                    if "# >>> ASTRACRADLE ASTRASHIELD" in st:
                        in_astra = True
                        continue
                    if "# <<< ASTRACRADLE ASTRASHIELD" in st:
                        in_astra = False
                        continue
                    if in_astra or not st or st.startswith("#"):
                        continue
                    parts = st.split()
                    if len(parts) >= 2 and parts[0] not in ("127.0.0.1", "::1", "0.0.0.0"):
                        doms = [d.lower() for d in parts[1:]]
                        if any(c in doms for c in critical_domains):
                            warnings.append(f"Suspicious external hosts hijack detected: {st[:90]}")
        except Exception:
            pass

        # 7. BadUSB & untrusted HID device scan
        try:
            from .usb_guard import UsbAndPeripheralGuard

            ug = UsbAndPeripheralGuard(self.cfg_mgr, self.journal)
            for dev in ug.scan_usb_devices():
                if getattr(dev, "suspicious_hid_combo", False) or getattr(dev, "risk_level", "") == "high":
                    badusb_hits.append(f"{dev.name} ({dev.vendor_id}:{dev.product_id})")
            if badusb_hits:
                warnings.append(f"Suspicious HID/BadUSB device(s): {', '.join(badusb_hits)}")
        except Exception:
            pass

        if actions and self.journal:
            self.journal.log_event(
                component="ActiveSelfDefense",
                action="protect_self_and_system",
                how="; ".join(actions),
                why="Autonomous self-defense & host system protection sweep",
                outcome="ok",
            )

        # Report swarm signals for any detected filesystem/network/hardware anomalies
        if config_healed:
            self.report_swarm_signal(
                "settings_sentinel", "config_corrupted_healed", "Corrupted config.json auto-restored from .bak", config, count_as_attack=False
            )
        if any("hosts hijack" in w.lower() for w in warnings):
            self.report_swarm_signal(
                "settings_sentinel", "hosts_hijack", "External /etc/hosts hijack detected", config, severity="high", count_as_attack=True
            )
        if badusb_hits:
            self.report_swarm_signal(
                "hardware_sentinel", "badusb_hid", f"Suspicious HID/BadUSB: {', '.join(badusb_hits[:2])}", config, severity="high", count_as_attack=True
            )

        sw = self.get_swarm_status()
        summary = (
            f"Active Defense: {'LOCKDOWN' if self.lockdown_active else 'PROTECTING'} · "
            f"Swarm {str(sw['posture']).upper()} ({len(sw['active_sentinels'])} sentinel(s)) · "
            f"{len(actions)} auto-fix(es) · {len(warnings)} warning(s) · "
            f"{len(self._recent_attacks)} recent blocked attempt(s)"
        )
        return SystemDefenseReport(
            ok=(not warnings and not self.lockdown_active),
            lockdown_active=self.lockdown_active,
            actions_taken=actions,
            warnings=warnings,
            blocked_attempts_recent=len(self._recent_attacks),
            permissions_hardened=perms_fixed,
            config_healed=config_healed,
            sunshine_upnp_hardened=upnp_hardened,
            badusb_suspicious=badusb_hits,
            swarm_posture=str(sw["posture"]),
            active_sentinels=list(sw["active_sentinels"]),
            summary=summary,
        )
