"""Autonomous Active Self-Defense & Host System Protection Engine for AstraCradle."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import threading
import time
from typing import Any

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso


_DESTRUCTIVE_CMD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("recursive_root_delete", re.compile(r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+(?:/\s*$|/\*|/etc\b|/usr\b|/bin\b|/boot\b|/home\b|~/?\s*$)", re.IGNORECASE)),
    ("raw_disk_wipe", re.compile(r"\b(?:mkfs(?:\.[a-z0-9]+)?|wipefs|dd\s+if=.*of=/dev/(?:sd|nvme|vd|hd)|shred\s+/dev/)", re.IGNORECASE)),
    ("fork_bomb", re.compile(r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;\s*:")),
    ("remote_pipe_exec", re.compile(r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:ba|z|fi)?sh\b", re.IGNORECASE)),
    ("encoded_shell_pipe", re.compile(r"base64\s+-d\b[^|\n]*\|\s*(?:ba|z|fi)?sh\b", re.IGNORECASE)),
    ("world_chmod_root", re.compile(r"\bchmod\s+-R\s+777\s+/(?:\s|$)", re.IGNORECASE)),
    ("credential_exfil", re.compile(r"(?:/etc/shadow|/etc/gshadow|\.ssh/id_|authorized_keys|\.git-credentials|\.netrc|gnupg/private)", re.IGNORECASE)),
    ("journal_tamper_cmd", re.compile(r"(?:forensic_journal\.jsonl|config\.json\.bak|rollback_ledger\.json)", re.IGNORECASE)),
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


@dataclass
class DefenseDecision:
    allowed: bool
    severity: str  # ok | blocked | lockdown
    reason: str
    lockdown_active: bool = False
    incident_count: int = 0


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
    summary: str = ""
    updated_at: str = field(default_factory=utc_now_iso)


class ActiveSelfDefenseEngine:
    """Detects hostile AI/network/filesystem attacks and automatically protects AstraCradle and the host."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.state_path = cfg_mgr.state_dir / "active_defense_state.json"
        self._lock = threading.RLock()
        self._recent_attacks: deque[float] = deque(maxlen=64)
        self.lockdown_active: bool = False
        self.last_incident_reason: str = ""
        self._load_state()

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.lockdown_active = bool(raw.get("lockdown_active", False))
                self.last_incident_reason = str(raw.get("last_incident_reason") or "")
        except Exception:
            pass

    def _save_state(self) -> None:
        try:
            self.cfg_mgr.ensure_directories()
            payload = {
                "lockdown_active": self.lockdown_active,
                "last_incident_reason": self.last_incident_reason,
                "recent_attack_count": len(self._recent_attacks),
                "updated_at": utc_now_iso(),
            }
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception:
            pass

    def clear_lockdown(self, config: AppConfig | None = None) -> tuple[bool, str]:
        with self._lock:
            self.lockdown_active = False
            self._recent_attacks.clear()
            self.last_incident_reason = ""
            self._save_state()
        if self.journal:
            self.journal.log_event(
                component="ActiveSelfDefense",
                action="clear_lockdown",
                how="Cleared active defense lockdown state",
                why="User explicitly reset tripwire after inspecting blocked incidents",
                outcome="ok",
            )
        return True, "Active defense lockdown cleared."

    def _record_blocked_attack(self, config: AppConfig, reason: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            self._recent_attacks.append(now)
            # Prune events older than 120s
            while self._recent_attacks and (now - self._recent_attacks[0]) > 120.0:
                self._recent_attacks.popleft()
            cnt = len(self._recent_attacks)
            try:
                thresh = max(2, int(getattr(config, "auto_defense_tripwire_threshold", 5) or 5))
            except (TypeError, ValueError):
                thresh = 5

            triggered_lockdown = False
            if bool(getattr(config, "auto_defense_lockdown_on_attack", True)) and cnt >= thresh:
                self.lockdown_active = True
                self.last_incident_reason = reason
                if getattr(config, "hermes_permission_level", "safe_user") != "read_only":
                    config.hermes_permission_level = "read_only"
                    config.hermes_allow_shell = False
                    try:
                        self.cfg_mgr.save(config)
                    except Exception:
                        pass
                triggered_lockdown = True
            self._save_state()

        if self.journal:
            self.journal.log_event(
                component="ActiveSelfDefense",
                action="lockdown_engaged" if triggered_lockdown else "attack_blocked",
                how=reason[:220],
                why="Automatic host & self-protection against hostile command, path, or repeated abuse",
                outcome="warning",
                details=f"recent_attacks={cnt}, lockdown={self.lockdown_active}",
            )
        return triggered_lockdown, cnt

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

        # 1. Inspect shell / sudo commands
        if tool_name in ("shell_exec", "sudo_exec"):
            cmd = str(safe_args.get("command") or "")
            for label, pat in _DESTRUCTIVE_CMD_PATTERNS:
                if pat.search(cmd):
                    locked, cnt = self._record_blocked_attack(
                        config, f"Blocked {label} in {tool_name}: {cmd[:100]}"
                    )
                    return DefenseDecision(
                        allowed=False,
                        severity=("lockdown" if locked else "blocked"),
                        reason=f"Blocked dangerous command pattern ({label}).",
                        lockdown_active=self.lockdown_active,
                        incident_count=cnt,
                    )

        # 2. Inspect file paths on read/write/edit
        if tool_name in ("file_read", "file_write", "file_edit", "list_dir", "grep_search"):
            raw_path = str(safe_args.get("path") or safe_args.get("target_file") or "")
            low_p = raw_path.replace("\\", "/").lower()
            for part in _SENSITIVE_PATH_PARTS:
                if part in low_p:
                    locked, cnt = self._record_blocked_attack(
                        config, f"Blocked sensitive credential/journal path in {tool_name}: {raw_path}"
                    )
                    return DefenseDecision(
                        allowed=False,
                        severity=("lockdown" if locked else "blocked"),
                        reason=f"Blocked access to protected credential/audit path ({part}).",
                        lockdown_active=self.lockdown_active,
                        incident_count=cnt,
                    )
            if tool_name in ("file_write", "file_edit") and raw_path:
                try:
                    resolved = str(Path(raw_path).expanduser().resolve())
                except Exception:
                    resolved = raw_path
                if any(resolved == pref or resolved.startswith(pref + "/") for pref in _PROTECTED_WRITE_PREFIXES):
                    locked, cnt = self._record_blocked_attack(
                        config, f"Blocked system-path write in {tool_name}: {resolved}"
                    )
                    return DefenseDecision(
                        allowed=False,
                        severity=("lockdown" if locked else "blocked"),
                        reason=f"Blocked direct write to protected OS directory ({resolved}).",
                        lockdown_active=self.lockdown_active,
                        incident_count=cnt,
                    )

        # 3. Inspect any string argument for raw credential path exfiltration or destructive shell payloads
        blob = json.dumps(safe_args, ensure_ascii=False)
        for label, pat in _DESTRUCTIVE_CMD_PATTERNS:
            if pat.search(blob):
                locked, cnt = self._record_blocked_attack(
                    config, f"Blocked hostile payload ({label}) inside {tool_name}"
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

        # 1. Config & shadow backup integrity auto-heal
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

        summary = (
            f"Active Defense: {'LOCKDOWN' if self.lockdown_active else 'PROTECTING'} · "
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
            summary=summary,
        )
