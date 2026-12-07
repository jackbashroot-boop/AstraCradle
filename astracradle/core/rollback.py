"""Quarantine Vault and Rollback Ledger for 100% reversible system actions."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import uuid

from .config import ConfigManager
from .models import RollbackEntry, utc_now_iso


class RollbackLedgerError(RuntimeError):
    """Ledger cannot be safely read; preserve primary and backup for review."""


class RollbackManager:
    """Stores reversible action history and manages the Quarantine Vault."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr

    @staticmethod
    def _parse_entries(raw: object) -> list[RollbackEntry]:
        # Never silently discard a record: a skipped quarantine mapping could
        # make irreplaceable files impossible to locate after a later write.
        if not isinstance(raw, list):
            raise RollbackLedgerError("Rollback ledger root is not a list")
        valid_fields = {f.name for f in RollbackEntry.__dataclass_fields__.values()}
        required = {"entry_id", "timestamp", "action_id", "title", "dry_run", "status", "summary"}
        out = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict) or not required.issubset(item):
                raise RollbackLedgerError("Rollback ledger contains an invalid record")
            if not isinstance(item["entry_id"], str) or not item["entry_id"] or item["entry_id"] in seen:
                raise RollbackLedgerError("Rollback ledger has an invalid or duplicate identifier")
            if type(item["dry_run"]) is not bool or not isinstance(item.get("quarantine_paths", []), list):
                raise RollbackLedgerError("Rollback ledger contains invalid recovery metadata")
            # Unknown fields could carry recovery data from a newer version.
            if set(item) - valid_fields:
                raise RollbackLedgerError("Rollback ledger contains unsupported fields")
            try:
                entry = RollbackEntry(**item)
            except (TypeError, ValueError) as exc:
                raise RollbackLedgerError("Rollback ledger contains an invalid record") from exc
            seen.add(entry.entry_id)
            out.append(entry)
        return out

    def load_entries(self) -> list[RollbackEntry]:
        """Read only; never auto-replace broken or missing primary with backup.

        Any damaged/unsupported ledger is an explicit error, not an empty
        history. This prevents callers from saving over recovery evidence.
        """
        path = self.cfg_mgr.rollback_path
        if not getattr(os, "O_NOFOLLOW", 0):
            raise RollbackLedgerError("Safe ledger reading is unavailable on this platform")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        except FileNotFoundError:
            if os.path.lexists(self.cfg_mgr.rollback_bak_path):
                raise RollbackLedgerError("Primary ledger missing; backup preserved for review")
            return []
        except OSError as exc:
            raise RollbackLedgerError("Primary ledger cannot be safely opened") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > 16 * 1024 * 1024:
                raise RollbackLedgerError("Primary ledger is not an eligible regular file")
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                raw = stream.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise RollbackLedgerError("Primary ledger exceeds the safe reading limit")
            try:
                value = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise RollbackLedgerError("Primary ledger is corrupt; backup preserved for review") from exc
            return self._parse_entries(value)
        finally:
            if fd != -1:
                os.close(fd)

    def save_entries(self, entries: list[RollbackEntry]) -> None:
        self.cfg_mgr.ensure_directories()
        payload = json.dumps([asdict(e) for e in entries], indent=2).encode("utf-8")
        tmp = self.cfg_mgr.rollback_path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, self.cfg_mgr.rollback_path)
        tmp_bak = self.cfg_mgr.rollback_bak_path.with_suffix(".tmp")
        tmp_bak.write_bytes(payload)
        os.replace(tmp_bak, self.cfg_mgr.rollback_bak_path)
        self.cfg_mgr._write_checksum("rollback_ledger.json", self.cfg_mgr.sha256_bytes(payload))

    def record(self, entry: RollbackEntry) -> RollbackEntry:
        entries = self.load_entries()
        if len(entries) >= 200:
            raise RollbackLedgerError("Ledger capacity reached; existing recovery history preserved")
        if any(old.entry_id == entry.entry_id for old in entries):
            raise RollbackLedgerError("Duplicate rollback entry; existing history preserved")
        entries.insert(0, entry)
        self.save_entries(entries)
        return entry

    def quarantine_file(self, entry_id: str, src: Path) -> tuple[bool, dict[str, str] | None, int]:
        """Do not move new files into a vault that cannot safely restore them."""
        return False, None, 0

    def rollback_entry(self, entry_id: str) -> tuple[bool, str]:
        entries = self.load_entries()
        target: RollbackEntry | None = None
        for e in entries:
            if e.entry_id == entry_id:
                target = e
                break
        if target is None:
            return False, f"Rollback entry '{entry_id}' not found."
        if target.dry_run:
            return False, "Dry-run simulation entries made no disk modifications."
        if target.status == "rolled_back":
            return False, "This action has already been rolled back."

        # Do not trust ledger-provided paths with shutil.move: it may
        # overwrite unrelated files, and partial batches can lose recovery
        # metadata. Refuse until a coordinated no-overwrite protocol exists.
        if target.quarantine_paths:
            return False, "Quarantine restoration is temporarily disabled to protect existing files; no quarantine files were moved."

        # Preserve prior metadata-only rollback behavior for entries that did
        # not quarantine files; do not derive or remove a directory from an
        # untrusted ledger identifier.
        target.status = "rolled_back"
        target.reverted_at = utc_now_iso()
        self.save_entries(entries)
        return True, "Marked metadata-only entry rolled back; no files restored."

    def quarantine_stats(self) -> tuple[int, int]:
        total_bytes = 0
        total_files = 0
        if not self.cfg_mgr.quarantine_dir.exists():
            return 0, 0
        for p in self.cfg_mgr.quarantine_dir.rglob("*"):
            if p.is_file():
                try:
                    total_bytes += p.stat().st_size
                    total_files += 1
                except OSError:
                    pass
        return total_bytes, total_files

    def prune_quarantine(self, retention_days: int = 14, max_mb: int = 2048) -> tuple[int, int]:
        """Refuse irreversible cleanup while restore and accounting are unsafe."""
        raise RuntimeError("Quarantine pruning is temporarily disabled; vault size limits are not enforced.")

    def shred_quarantine_entry(self, entry_id: str, confirm_irreversible: bool = False) -> tuple[bool, str]:
        """Refuse unconfined ledger-derived writes and irreversible deletion."""
        return False, "Quarantine shredding is temporarily disabled to protect files."
