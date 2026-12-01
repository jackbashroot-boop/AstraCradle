"""Verified User Settings Profile: pre-load issue/error scanner and post-GitHub-update auto-reloader."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any

from .. import __version__
from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso
from .modules import normalize_enabled_modules

_HOST_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
_SHELL_INJECT_RE = re.compile(r"[;&|`$\n\r\x00]")
_VALID_HERMES_PERMS = {"read_only", "safe_user", "standard_user", "sudo_with_prompt"}
_MAX_SETTINGS_BYTES = 2 * 1024 * 1024  # 2 MiB sanity ceiling


@dataclass
class SettingsScanReport:
    """Result of scanning user_settings_profile.json for syntax, schema, type, or safety issues."""

    ok: bool
    safe_to_load: bool
    source_path: str
    recovered_from_backup: bool = False
    checksum_verified: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)
    sanitized_config: AppConfig | None = None

    def summary(self) -> str:
        if not self.safe_to_load:
            return f"BLOCKED ({len(self.errors)} error(s)): {'; '.join(self.errors[:3])}"
        parts = ["CLEAN" if not self.warnings and not self.repairs else "SANITIZED"]
        if self.checksum_verified:
            parts.append("SHA-256 verified")
        if self.recovered_from_backup:
            parts.append("recovered from .bak")
        if self.repairs:
            parts.append(f"{len(self.repairs)} auto-repair(s)")
        if self.warnings:
            parts.append(f"{len(self.warnings)} warning(s)")
        return " · ".join(parts)


class UserSettingsProfileManager:
    """Manages ~/.astracradle/user_settings_profile.json with pre-load error scanning & post-update auto-reload."""

    SCHEMA_VERSION = 1

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.profile_path = self.cfg_mgr.base_dir / "user_settings_profile.json"
        self.profile_bak_path = self.cfg_mgr.base_dir / "user_settings_profile.json.bak"
        self.reload_marker_path = self.cfg_mgr.state_dir / "post_update_reload.json"
        self.last_scan_path = self.cfg_mgr.state_dir / "last_settings_scan.json"

    @staticmethod
    def _canonical_sha256(settings_dict: dict[str, Any]) -> str:
        payload = json.dumps(settings_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _chmod_private(path: Path) -> bool:
        if os.name != "posix" or not path.exists():
            return False
        try:
            mode = path.stat().st_mode & 0o777
            if (mode & 0o077) != 0:
                os.chmod(path, 0o600)
                return True
        except Exception:
            pass
        return False

    def save_profile(
        self,
        cfg: AppConfig,
        *,
        source: str = "user_save",
        mark_post_update_reload: bool = False,
        build_sha: str = "",
    ) -> Path:
        """Atomically persists the complete sanitized user settings file (+ .bak & SHA-256)."""
        self.cfg_mgr.ensure_directories()
        clean_cfg = self.cfg_mgr._sanitize_config(asdict(cfg))
        settings_dict = asdict(clean_cfg)
        digest = self._canonical_sha256(settings_dict)
        envelope = {
            "schema_version": self.SCHEMA_VERSION,
            "app_version": __version__,
            "build_sha": str(build_sha or "")[:40],
            "saved_at": utc_now_iso(),
            "source": str(source or "user_save"),
            "sha256": digest,
            "pending_post_update_reload": bool(mark_post_update_reload),
            "settings": settings_dict,
        }
        payload = json.dumps(envelope, indent=2).encode("utf-8")

        tid = threading.get_ident()
        tmp = self.profile_path.with_name(f".{self.profile_path.name}.{tid}.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, self.profile_path)
        self._chmod_private(self.profile_path)

        tmp_bak = self.profile_bak_path.with_name(f".{self.profile_bak_path.name}.{tid}.tmp")
        tmp_bak.write_bytes(payload)
        os.replace(tmp_bak, self.profile_bak_path)
        self._chmod_private(self.profile_bak_path)

        if mark_post_update_reload:
            marker = {
                "pending": True,
                "marked_at": utc_now_iso(),
                "profile_path": str(self.profile_path),
                "expected_sha256": digest,
                "source": str(source or "github_update"),
            }
            m_tmp = self.reload_marker_path.with_name(f".{self.reload_marker_path.name}.{tid}.tmp")
            m_tmp.write_text(json.dumps(marker, indent=2), encoding="utf-8")
            os.replace(m_tmp, self.reload_marker_path)
            self._chmod_private(self.reload_marker_path)

        return self.profile_path

    def has_pending_post_update_reload(self) -> bool:
        if not self.reload_marker_path.exists():
            return False
        try:
            data = json.loads(self.reload_marker_path.read_text(encoding="utf-8"))
            return isinstance(data, dict) and bool(data.get("pending"))
        except Exception:
            return False

    def clear_post_update_reload_marker(self) -> None:
        try:
            self.reload_marker_path.unlink(missing_ok=True)
        except Exception:
            pass

    def scan_settings_file(
        self,
        path: Path | None = None,
        *,
        reference_cfg: AppConfig | None = None,
        strict_checksum: bool = False,
    ) -> SettingsScanReport:
        """Scans a user settings file thoroughly for syntax, type, schema, and security errors before loading."""
        target = Path(path) if path is not None else self.profile_path
        errors: list[str] = []
        warnings: list[str] = []
        repairs: list[str] = []

        if not target.exists():
            errors.append(f"Settings file not found: {target}")
            return SettingsScanReport(
                ok=False,
                safe_to_load=False,
                source_path=str(target),
                errors=errors,
            )

        try:
            size = target.stat().st_size
            if size <= 0:
                errors.append("Settings file is empty (0 bytes).")
                return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)
            if size > _MAX_SETTINGS_BYTES:
                errors.append(f"Settings file exceeds safe size limit ({size} bytes > {_MAX_SETTINGS_BYTES}).")
                return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)
        except OSError as exc:
            errors.append(f"Cannot stat settings file: {exc}")
            return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)

        if self._chmod_private(target):
            repairs.append("Tightened file permissions to 0600 (owner-only)")

        try:
            raw_text = target.read_text(encoding="utf-8")
        except Exception as exc:
            errors.append(f"UTF-8 read error: {exc}")
            return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)

        if "\x00" in raw_text:
            errors.append("Null byte detected inside settings file.")
            return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)

        try:
            parsed = json.loads(raw_text)
        except Exception as exc:
            errors.append(f"JSON syntax error: {exc}")
            return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)

        if not isinstance(parsed, dict):
            errors.append("Root JSON value must be an object/dictionary.")
            return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)

        checksum_verified = False
        if "settings" in parsed:
            if not isinstance(parsed.get("settings"), dict):
                errors.append("Envelope 'settings' field is not a JSON object.")
                return SettingsScanReport(ok=False, safe_to_load=False, source_path=str(target), errors=errors)
            raw_settings = dict(parsed["settings"])
            declared_sha = str(parsed.get("sha256") or "").strip().lower()
            if declared_sha:
                actual_sha = self._canonical_sha256(raw_settings)
                if actual_sha == declared_sha:
                    checksum_verified = True
                else:
                    msg = f"SHA-256 mismatch ({actual_sha[:10]} != {declared_sha[:10]})"
                    if strict_checksum:
                        errors.append(msg)
                        return SettingsScanReport(
                            ok=False,
                            safe_to_load=False,
                            source_path=str(target),
                            errors=errors,
                        )
                    warnings.append(f"{msg}; running full field & safety validation")
        else:
            raw_settings = dict(parsed)
            warnings.append("Unwrapped legacy settings format (will upgrade to signed profile envelope)")

        defaults = AppConfig()
        valid_fields = AppConfig.__dataclass_fields__
        unknown_keys = sorted(k for k in raw_settings if k not in valid_fields)
        if unknown_keys:
            warnings.append(f"Removed unknown key(s): {', '.join(unknown_keys[:8])}")
            for uk in unknown_keys:
                raw_settings.pop(uk, None)
            repairs.append(f"Stripped {len(unknown_keys)} unknown key(s)")

        # Type checks against AppConfig defaults before sanitizing
        for k, val in list(raw_settings.items()):
            def_val = getattr(defaults, k)
            if isinstance(def_val, bool) and not isinstance(val, bool):
                warnings.append(f"Invalid boolean type for '{k}' ({type(val).__name__}); reset to default")
                raw_settings[k] = def_val
                repairs.append(f"Reset invalid bool '{k}'")
            elif isinstance(def_val, int) and not isinstance(def_val, bool):
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    warnings.append(f"Invalid integer type for '{k}'; reset to default")
                    raw_settings[k] = def_val
                    repairs.append(f"Reset invalid int '{k}'")
            elif isinstance(def_val, float) and isinstance(val, bool):
                warnings.append(f"Invalid float type for '{k}'; reset to default")
                raw_settings[k] = def_val
                repairs.append(f"Reset invalid float '{k}'")
            elif isinstance(def_val, str) and not isinstance(val, str):
                warnings.append(f"Invalid string type for '{k}'; reset to default")
                raw_settings[k] = def_val
                repairs.append(f"Reset invalid str '{k}'")
            elif isinstance(def_val, list) and not isinstance(val, list):
                warnings.append(f"Invalid list type for '{k}'; reset to default")
                raw_settings[k] = list(def_val)
                repairs.append(f"Reset invalid list '{k}'")
            elif isinstance(def_val, dict) and not isinstance(val, dict):
                warnings.append(f"Invalid dict type for '{k}'; reset to default")
                raw_settings[k] = dict(def_val)
                repairs.append(f"Reset invalid dict '{k}'")

        # Security & host-safety checks
        for url_key in ("update_repo_url", "update_manifest_url"):
            if url_key in raw_settings:
                uval = str(raw_settings[url_key] or "").strip()
                allowed_scheme = (
                    uval.startswith("https://")
                    or (url_key == "update_manifest_url" and uval.startswith("local://"))
                )
                if uval and (not allowed_scheme or _SHELL_INJECT_RE.search(uval) or any(ch.isspace() for ch in uval)):
                    warnings.append(f"Unsafe '{url_key}' rejected ({uval[:48]}); restored default")
                    raw_settings[url_key] = getattr(defaults, url_key)
                    repairs.append(f"Sanitized '{url_key}'")

        if "failover_ping_targets" in raw_settings and isinstance(raw_settings["failover_ping_targets"], list):
            clean_targets: list[str] = []
            bad_targets: list[str] = []
            for item in raw_settings["failover_ping_targets"]:
                tok = str(item or "").strip()
                if tok and _HOST_TOKEN_RE.match(tok) and not _SHELL_INJECT_RE.search(tok):
                    clean_targets.append(tok)
                elif tok:
                    bad_targets.append(tok[:32])
            if bad_targets:
                warnings.append(f"Blocked unsafe failover_ping_targets: {', '.join(bad_targets)}")
                raw_settings["failover_ping_targets"] = clean_targets or list(defaults.failover_ping_targets)
                repairs.append("Removed unsafe failover ping target(s)")

        for path_list_key in ("custom_protected_paths", "excluded_processes"):
            if path_list_key in raw_settings and isinstance(raw_settings[path_list_key], list):
                cleaned_items: list[str] = []
                dropped = 0
                for item in raw_settings[path_list_key]:
                    s = str(item or "").strip()
                    if not s or _SHELL_INJECT_RE.search(s) or ".." in Path(s).parts:
                        dropped += 1
                    else:
                        cleaned_items.append(s)
                if dropped:
                    warnings.append(f"Dropped {dropped} unsafe entry(ies) from '{path_list_key}'")
                    raw_settings[path_list_key] = cleaned_items
                    repairs.append(f"Sanitized '{path_list_key}'")

        if "astrashield_upstream_dns" in raw_settings:
            dns_tok = str(raw_settings["astrashield_upstream_dns"] or "").strip()
            if not dns_tok or not _HOST_TOKEN_RE.match(dns_tok) or _SHELL_INJECT_RE.search(dns_tok):
                warnings.append(f"Unsafe astrashield_upstream_dns '{dns_tok[:48]}'; restored default")
                raw_settings["astrashield_upstream_dns"] = defaults.astrashield_upstream_dns
                repairs.append("Sanitized 'astrashield_upstream_dns'")

        if "hermes_permission_level" in raw_settings:
            perm = str(raw_settings["hermes_permission_level"] or "")
            if perm not in _VALID_HERMES_PERMS:
                warnings.append(f"Unknown hermes_permission_level '{perm}'; reset to '{defaults.hermes_permission_level}'")
                raw_settings["hermes_permission_level"] = defaults.hermes_permission_level
                repairs.append("Reset invalid hermes_permission_level")
            elif reference_cfg is not None and reference_cfg.hermes_permission_level == "read_only" and perm != "read_only":
                warnings.append(
                    f"Blocked unexpected AI permission escalation ('read_only' -> '{perm}') during settings reload"
                )
                raw_settings["hermes_permission_level"] = "read_only"
                raw_settings["hermes_allow_shell"] = False
                repairs.append("Preserved read_only AI lockdown")

        if "enabled_modules" in raw_settings and isinstance(raw_settings["enabled_modules"], list):
            raw_settings["enabled_modules"] = normalize_enabled_modules(
                [str(m) for m in raw_settings["enabled_modules"] if str(m).strip()]
            )

        # Range checks (report clamps before delegating final normalization to ConfigManager._sanitize_config)
        int_bounds = {
            "astrabeam_port": (1024, 65535),
            "astrabeam_fps": (5, 120),
            "astrabeam_quality": (20, 95),
            "astrabeam_scale_pct": (25, 100),
            "astrabeam_lockout_seconds": (30, 3600),
            "auto_defense_tripwire_threshold": (1, 20),
        }
        for k, (lo, hi) in int_bounds.items():
            if k in raw_settings and isinstance(raw_settings[k], (int, float)) and not isinstance(raw_settings[k], bool):
                try:
                    iv = int(raw_settings[k])
                except (ValueError, OverflowError):
                    warnings.append(f"Non-finite '{k}'; reset to default")
                    raw_settings[k] = getattr(defaults, k)
                    repairs.append(f"Reset '{k}'")
                    continue
                if iv < lo or iv > hi:
                    warnings.append(f"Out-of-range '{k}={iv}' clamped to [{lo}, {hi}]")
                    repairs.append(f"Clamped '{k}'")

        if "dual_link_max_latency_spike_ms" in raw_settings and isinstance(raw_settings["dual_link_max_latency_spike_ms"], (int, float)):
            fv = float(raw_settings["dual_link_max_latency_spike_ms"])
            if fv < 10.0 or fv > 5000.0:
                warnings.append(f"Out-of-range 'dual_link_max_latency_spike_ms={fv}' clamped to [10.0, 5000.0]")
                repairs.append("Clamped 'dual_link_max_latency_spike_ms'")

        if "astrabeam_pin" in raw_settings:
            pin_s = str(raw_settings["astrabeam_pin"] or "")
            if _SHELL_INJECT_RE.search(pin_s):
                warnings.append("Removed control characters from 'astrabeam_pin'")
                raw_settings["astrabeam_pin"] = re.sub(r"[^0-9A-Za-z]", "", pin_s)[:12]
                repairs.append("Cleaned 'astrabeam_pin'")

        try:
            sanitized = self.cfg_mgr._sanitize_config(raw_settings)
        except Exception as exc:
            errors.append(f"Sanitization failed: {exc}")
            return SettingsScanReport(
                ok=False,
                safe_to_load=False,
                source_path=str(target),
                errors=errors,
                warnings=warnings,
                repairs=repairs,
            )

        return SettingsScanReport(
            ok=True,
            safe_to_load=True,
            source_path=str(target),
            checksum_verified=checksum_verified,
            errors=errors,
            warnings=warnings,
            repairs=repairs,
            sanitized_config=sanitized,
        )

    def _quarantine_corrupt_profile(self, bad_path: Path) -> None:
        if not bad_path.exists():
            return
        try:
            self.cfg_mgr.ensure_directories()
            dest = self.cfg_mgr.quarantine_dir / f"corrupt_settings_{utc_now_iso().replace(':', '-')}.json"
            shutil.copy2(bad_path, dest)
        except Exception:
            pass

    @staticmethod
    def _copy_config_into(src: AppConfig, dst: AppConfig) -> None:
        for f_name in AppConfig.__dataclass_fields__:
            setattr(dst, f_name, getattr(src, f_name))

    def _record_last_scan(self, report: SettingsScanReport) -> None:
        try:
            payload = {
                "timestamp": utc_now_iso(),
                "ok": report.ok,
                "safe_to_load": report.safe_to_load,
                "source_path": report.source_path,
                "recovered_from_backup": report.recovered_from_backup,
                "checksum_verified": report.checksum_verified,
                "errors": list(report.errors),
                "warnings": list(report.warnings),
                "repairs": list(report.repairs),
                "summary": report.summary(),
            }
            tmp = self.last_scan_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.last_scan_path)
        except Exception:
            pass

    def load_last_scan_status(self) -> dict[str, Any] | None:
        if not self.last_scan_path.exists():
            return None
        try:
            data = json.loads(self.last_scan_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def scan_and_reload_after_update(
        self,
        current_cfg: AppConfig | None = None,
        *,
        force: bool = False,
        keep_startup_reload_marker: bool = False,
        strict_checksum: bool = False,
    ) -> tuple[bool, AppConfig, SettingsScanReport]:
        """Scans user_settings_profile.json for issues/errors first, recovers from .bak if broken, then reloads."""
        base_cfg = current_cfg if current_cfg is not None else self.cfg_mgr.load()
        pending = self.has_pending_post_update_reload()
        if not force and not pending:
            # Ensure profile file exists even on fresh installs
            if not self.profile_path.exists():
                self.save_profile(base_cfg, source="init_profile")
            rep = self.scan_settings_file(self.profile_path, reference_cfg=base_cfg, strict_checksum=strict_checksum)
            self._record_last_scan(rep)
            return True, base_cfg, rep

        if not self.profile_path.exists() and not self.profile_bak_path.exists():
            self.save_profile(base_cfg, source="post_update_init")
            if not keep_startup_reload_marker:
                self.clear_post_update_reload_marker()
            rep = self.scan_settings_file(self.profile_path, reference_cfg=base_cfg)
            self._record_last_scan(rep)
            return True, base_cfg, rep

        report = self.scan_settings_file(
            self.profile_path, reference_cfg=base_cfg, strict_checksum=strict_checksum
        )
        if not report.safe_to_load and self.profile_bak_path.exists():
            # Primary file failed pre-load scan -> quarantine and scan shadow backup before loading
            primary_errs = list(report.errors)
            self._quarantine_corrupt_profile(self.profile_path)
            bak_report = self.scan_settings_file(
                self.profile_bak_path, reference_cfg=base_cfg, strict_checksum=False
            )
            if bak_report.safe_to_load and bak_report.sanitized_config is not None:
                bak_report.recovered_from_backup = True
                bak_report.warnings = [
                    f"Primary user_settings_profile.json failed pre-load scan ({'; '.join(primary_errs)}); recovered from .bak",
                    *bak_report.warnings,
                ]
                bak_report.repairs.append("Restored user_settings_profile.json from verified .bak")
                report = bak_report
            else:
                report.errors.extend(bak_report.errors)

        if report.safe_to_load and report.sanitized_config is not None:
            reloaded = report.sanitized_config
            if current_cfg is not None:
                self._copy_config_into(reloaded, current_cfg)
                out_cfg = current_cfg
            else:
                out_cfg = reloaded
            self.cfg_mgr.save(out_cfg)
            self.save_profile(
                out_cfg,
                source="post_update_reload",
                mark_post_update_reload=keep_startup_reload_marker,
            )
            if not keep_startup_reload_marker:
                self.clear_post_update_reload_marker()
            self._record_last_scan(report)
            if self.journal is not None:
                self.journal.log_event(
                    component="SettingsProfileGuard",
                    action="scan_and_reload_after_update",
                    how=f"Pre-load scan passed ({report.summary()}); reloaded user settings",
                    why="Verify user settings file for issues/errors before reloading after GitHub update",
                    outcome=("warning" if report.warnings else "ok"),
                )
            return True, out_cfg, report

        # Both primary and backup failed pre-load scan -> refuse corrupt settings & keep safe active config
        if not keep_startup_reload_marker:
            self.clear_post_update_reload_marker()
        self._record_last_scan(report)
        if self.journal is not None:
            self.journal.log_event(
                component="SettingsProfileGuard",
                action="scan_and_reload_after_update",
                how=f"Blocked corrupt user settings reload ({'; '.join(report.errors[:3])}); kept safe active config",
                why="Pre-load scan prevented corrupted settings from loading after update",
                outcome="error",
            )
        return False, base_cfg, report
