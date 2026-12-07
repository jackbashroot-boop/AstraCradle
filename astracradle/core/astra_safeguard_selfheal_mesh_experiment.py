"""Hardened non-destructive replacements for SelfHealEngine, AdaptiveMeshStorageEngine, StartupDelayManager, ConfigIntegrityShield, AIDiagnosticArchiveExporter, and PortableProfileBackup."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import time
from typing import Any
import zipfile

from astracradle.core.adaptive_storage import AdaptiveMeshStorageEngine, MeshDriveNode
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import SelfHealEvent, StartupItem, utc_now_iso
from astracradle.core.safeguard_plus import (
    AIDiagnosticArchiveExporter,
    ConfigIntegrityShield,
    IntegrityShieldFinding,
    PortableProfileBackup,
    StartupDelayManager,
)
from astracradle.core.self_heal import SelfHealEngine

try:
    from .astra_beam_scheduler_bridge_experiment import (
        _write_text_exclusive_in_dir,
        _write_text_with_history_and_orig_backup,
        archive_file_noreplace,
        ensure_private_dir_nofollow,
        write_durable_json_with_history,
    )
    from .astra_db_and_custom_tools_experiment import (
        _validate_sqlite_path_before_open,
        atomic_write_bytes_safe,
    )
except ImportError:
    from astra_beam_scheduler_bridge_experiment import (
        _write_text_exclusive_in_dir,
        _write_text_with_history_and_orig_backup,
        archive_file_noreplace,
        ensure_private_dir_nofollow,
        write_durable_json_with_history,
    )
    from astra_db_and_custom_tools_experiment import (
        _validate_sqlite_path_before_open,
        atomic_write_bytes_safe,
    )


class SelfHealEngineSafe(SelfHealEngine):
    """SelfHealEngine using O_EXCL | O_NOFOLLOW temp staging and durable history instead of predictable .tmp writes."""

    def _save_ledger(self, events: list[SelfHealEvent]) -> None:
        self.cfg_mgr.ensure_directories()
        payload = [asdict(e) for e in events[:120]]
        write_durable_json_with_history(
            self.cfg_mgr.self_heal_log_path,
            payload,
            bak_suffix=".json.bak",
            history_dir_name="self_heal_history",
        )


class AdaptiveMeshStorageEngineSafe(AdaptiveMeshStorageEngine):
    """AdaptiveMeshStorageEngine closing SQLite connections via contextlib.closing and hardening PRAGMAs."""

    def _connect(self) -> sqlite3.Connection:
        ensure_private_dir_nofollow(self.cfg_mgr.base_dir)
        _validate_sqlite_path_before_open(self.db_path)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS mesh_items (
                        item_id TEXT PRIMARY KEY,
                        category TEXT NOT NULL,
                        logical_name TEXT NOT NULL,
                        drive_id TEXT NOT NULL,
                        physical_path TEXT NOT NULL,
                        virtual_path TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        sha256 TEXT NOT NULL,
                        mirrored_paths TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS mesh_drives (
                        drive_id TEXT PRIMARY KEY,
                        mountpoint TEXT NOT NULL,
                        tier TEXT NOT NULL,
                        total_bytes INTEGER NOT NULL,
                        free_bytes INTEGER NOT NULL,
                        last_seen TEXT NOT NULL
                    )
                    """
                )

    def discover_drives(self, *, min_free_pct: float | None = None) -> list[MeshDriveNode]:
        nodes = super().discover_drives(min_free_pct=min_free_pct)
        with closing(self._connect()) as conn:
            with conn:
                now_s = utc_now_iso()
                for n in nodes:
                    conn.execute(
                        """
                        INSERT INTO mesh_drives (drive_id, mountpoint, tier, total_bytes, free_bytes, last_seen)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(drive_id) DO UPDATE SET
                            mountpoint=excluded.mountpoint,
                            tier=excluded.tier,
                            total_bytes=excluded.total_bytes,
                            free_bytes=excluded.free_bytes,
                            last_seen=excluded.last_seen
                        """,
                        (n.drive_id, n.mountpoint, n.tier, n.total_bytes, n.free_bytes, now_s),
                    )
        return nodes

    def list_mesh_items(self, category: str = "") -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            if category:
                rows = conn.execute(
                    "SELECT * FROM mesh_items WHERE category=? ORDER BY created_at DESC",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM mesh_items ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]


class StartupDelayManagerSafe(StartupDelayManager):
    """StartupDelayManager requiring user_approved=True and preserving original + history backups."""

    @staticmethod
    def apply_delay_to_item(
        item: StartupItem,
        delay_seconds: int = 60,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to modify startup item."
        if item.scope != "user":
            return False, "System-wide startup items require manual admin review."
        p = Path(item.location)
        if p.is_symlink():
            return False, f"Refusing to modify symlinked startup descriptor '{p}'."
        if not p.exists():
            return False, f"Startup descriptor '{p}' not found."
        if item.os_family == "Linux" and p.suffix == ".desktop":
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
                new_lines: list[str] = []
                updated = False
                for ln in lines:
                    if ln.startswith("Exec=") and "sleep " not in ln:
                        orig = ln.split("=", 1)[1].strip()
                        new_lines.append(
                            f"Exec={StartupDelayManager.build_delayed_command(orig, delay_seconds, 'Linux')}"
                        )
                        updated = True
                    else:
                        new_lines.append(ln)
                if updated:
                    _write_text_with_history_and_orig_backup(
                        p,
                        "\n".join(new_lines) + "\n",
                        orig_suffix=f"{p.suffix}.astrabak.orig",
                        bak_suffix=f"{p.suffix}.astrabak",
                        history_dir_name="startup_delay_history",
                    )
                    return True, f"Delayed '{item.name}' by {delay_seconds}s on login (original backup preserved)."
                return True, f"'{item.name}' already has a login delay configured."
            except Exception as exc:
                return False, str(exc)
        return True, f"Prepared +{delay_seconds}s boot-delay command for '{item.name}'."

    def delay_startup_entry(
        self,
        entry_path: Path,
        delay_seconds: int = 45,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to delay startup entry."
        p = entry_path.expanduser()
        if p.is_symlink():
            return False, f"Refusing to modify symlinked startup file: {p}"
        return super().delay_startup_entry(entry_path, delay_seconds=delay_seconds)


class ConfigIntegrityShieldSafe(ConfigIntegrityShield):
    """ConfigIntegrityShield with durable history and user_approved gate on accept_new_baseline."""

    def check_or_init(self, watch_paths: list[Path] | None = None) -> list[IntegrityShieldFinding]:
        targets = watch_paths or self.default_watch_paths()
        baseline: dict[str, str] = {}
        if self.baseline_path.exists():
            try:
                raw = json.loads(self.baseline_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    baseline = {str(k): str(v) for k, v in raw.items()}
            except Exception:
                baseline = {}

        findings: list[IntegrityShieldFinding] = []
        changed_baseline = False
        for p in targets:
            key = str(p)
            cur = self._hash_target(p)
            if key not in baseline:
                baseline[key] = cur
                changed_baseline = True
                findings.append(IntegrityShieldFinding(key, "baseline_created", cur))
            elif baseline[key] == cur:
                findings.append(IntegrityShieldFinding(key, "ok", cur))
            else:
                findings.append(IntegrityShieldFinding(key, "missing" if cur == "MISSING" else "modified", cur))
                self.journal.log_event(
                    component="IntegrityShield",
                    action="persistence_path_changed",
                    how=f"SHA-256 changed on monitored file '{key}' ({baseline[key][:10]} -> {cur[:10]})",
                    why="Alert user to unexpected changes in hosts or SSH/persistence files",
                    outcome="warning",
                )
        if changed_baseline:
            write_durable_json_with_history(
                self.baseline_path,
                baseline,
                bak_suffix=".json.bak",
                history_dir_name="integrity_shield_history",
            )
        return findings

    def accept_new_baseline(
        self,
        watch_paths: list[Path] | None = None,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to accept a new integrity baseline."
        targets = watch_paths or self.default_watch_paths()
        data = {str(p): self._hash_target(p) for p in targets}
        write_durable_json_with_history(
            self.baseline_path,
            data,
            bak_suffix=".json.bak",
            history_dir_name="integrity_shield_history",
        )
        return True, "Accepted new integrity baseline and archived previous baseline."


class AIDiagnosticArchiveExporterSafe(AIDiagnosticArchiveExporter):
    """AIDiagnosticArchiveExporter that archives old snapshots via RENAME_NOREPLACE instead of unlinking."""

    def consolidate_historical_data(self, keep_recent_snapshots: int = 10) -> tuple[int, Path | None]:
        self.cfg_mgr.ensure_directories()
        ensure_private_dir_nofollow(self.archives_dir)
        archived_items_dir = self.archives_dir / "consolidated_originals"
        ensure_private_dir_nofollow(archived_items_dir)

        to_archive: list[Path] = []
        if self.cfg_mgr.snapshots_dir.exists():
            snaps = sorted(
                self.cfg_mgr.snapshots_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            to_archive.extend(snaps[keep_recent_snapshots:])
        if self.cfg_mgr.playbooks_dir.exists():
            digests = sorted(
                self.cfg_mgr.playbooks_dir.glob("weekly_digest_*.html"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            to_archive.extend(digests[5:])

        if not to_archive:
            return 0, None

        archive_zip = self.archives_dir / f"consolidated_history_{int(time.time())}_{time.time_ns() % 100000}.zip"
        archived_count = 0
        with zipfile.ZipFile(archive_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in to_archive:
                if item.exists() and not item.is_symlink():
                    zf.write(item, arcname=f"{item.parent.name}/{item.name}")
                    archived_count += 1
        for item in to_archive:
            if item.exists() or item.is_symlink():
                archive_file_noreplace(item, archived_items_dir, prefix=item.stem)
        if archived_count:
            self.journal.log_event(
                "AIDiagnostics",
                "consolidate_archives",
                f"Consolidated {archived_count} older snapshot/digest file(s) into {archive_zip.name} (originals preserved in consolidated_originals/)",
                "Keep local AstraCradle data folder tidy while preserving full history",
                "ok",
            )
        return archived_count, archive_zip


class PortableProfileBackupSafe(PortableProfileBackup):
    """PortableProfileBackup requiring user_approved=True on import and archiving existing config files before replacement."""

    @staticmethod
    def import_profile_archive(
        archive_path: Path,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Confirmation required: pass user_approved=True to import profile archive."
        ap = Path(archive_path)
        if not ap.exists() or ap.is_symlink():
            return False, f"Profile archive not found or symlinked: {ap}"
        cfg_mgr.ensure_directories()
        target_map = {
            "config.json": cfg_mgr.config_path,
            "scripts.json": cfg_mgr.scripts_path,
            "astrashield_rules.json": cfg_mgr.base_dir / "astrashield_rules.json",
            "hardware_presets.json": cfg_mgr.state_dir / "hardware_presets.json",
        }
        pre_import_history = cfg_mgr.base_dir / "profile_import_history"
        ensure_private_dir_nofollow(pre_import_history)

        try:
            staged_payloads: list[tuple[str, Path, bytes, str]] = []
            with zipfile.ZipFile(ap, "r") as zf:
                names = set(zf.namelist())
                if "manifest.json" not in names:
                    return False, "Invalid profile archive: missing manifest.json."
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                hashes = manifest.get("sha256") or {}
                for arc_name, expected_sha in hashes.items():
                    if arc_name not in target_map or ".." in arc_name:
                        continue
                    target = target_map[arc_name]
                    if target.is_symlink():
                        return False, f"Refusing to overwrite symlinked target: {target}"
                    raw = zf.read(arc_name)
                    if hashlib.sha256(raw).hexdigest() != expected_sha:
                        return False, f"Checksum mismatch on {arc_name} — aborted import before writing any files."
                    staged_payloads.append((arc_name, target, raw, expected_sha))

            # Commit only after every file in the archive has passed SHA-256 verification
            for arc_name, target, raw, expected_sha in staged_payloads:
                if target.exists():
                    prior_bytes = target.read_bytes()
                    atomic_write_bytes_safe(
                        target.with_suffix(target.suffix + ".bak"),
                        prior_bytes,
                        history_dir=pre_import_history,
                        chmod_0600=True,
                    )
                atomic_write_bytes_safe(
                    target,
                    raw,
                    history_dir=pre_import_history,
                    chmod_0600=True,
                )
                if arc_name == "config.json":
                    cfg_mgr._write_checksum("config.json", expected_sha)
                    cfg_mgr.save(cfg_mgr.load())

            if journal:
                journal.log_event(
                    "ProfileBackup",
                    "import_profile",
                    f"Imported {len(staged_payloads)} file(s) from {ap.name} (prior files archived)",
                    "Portable profile restore",
                    "ok",
                )
            return True, f"Imported {len(staged_payloads)} verified configuration file(s) from {ap.name}."
        except Exception as exc:
            return False, f"Failed to import profile archive: {exc}"
