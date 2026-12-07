"""Silent 7-Invariant Self-Checking & Self-Healing Safeguard Watchdog."""

from __future__ import annotations

from dataclasses import asdict
import json
import time
import uuid

import psutil

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import SelfAuditFinding, SelfHealEvent, utc_now_iso
from .os_adapters import BaseOSAdapter
from .rollback import RollbackManager
from .telemetry import format_bytes


class SelfHealEngine:
    """Continuously verifies & auto-repairs AstraCradle's own state, logs, and invariants."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        rollback_mgr: RollbackManager,
        journal: ForensicJournal,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.rollback_mgr = rollback_mgr
        self.journal = journal

    def load_ledger(self) -> list[SelfHealEvent]:
        path = self.cfg_mgr.self_heal_log_path
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            valid = {f.name for f in SelfHealEvent.__dataclass_fields__.values()}
            req = {"event_id", "timestamp", "check_name", "status", "details"}
            out: list[SelfHealEvent] = []
            for item in raw:
                if isinstance(item, dict) and req.issubset(item.keys()):
                    try:
                        out.append(SelfHealEvent(**{k: v for k, v in item.items() if k in valid}))
                    except Exception:
                        continue
            return out
        except Exception:
            return []

    def _save_ledger(self, events: list[SelfHealEvent]) -> None:
        self.cfg_mgr.ensure_directories()
        tmp = self.cfg_mgr.self_heal_log_path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(e) for e in events[:120]], indent=2), encoding="utf-8")
        tmp.replace(self.cfg_mgr.self_heal_log_path)

    def _record(self, check_name: str, status: str, details: str, repaired: bool = False) -> SelfHealEvent:
        ev = SelfHealEvent(
            event_id=f"sh-{uuid.uuid4().hex[:8]}",
            timestamp=utc_now_iso(),
            check_name=check_name,
            status=status,
            details=details,
            repaired_automatically=repaired,
        )
        ledger = self.load_ledger()
        ledger.insert(0, ev)
        self._save_ledger(ledger)
        return ev

    @staticmethod
    def _unavailable_event() -> SelfHealEvent:
        return SelfHealEvent(event_id=f"sh-{uuid.uuid4().hex[:8]}", timestamp=utc_now_iso(),
                             check_name="Self-Heal unavailable", status="warning",
                             details="Automatic self-repair and fault simulation are temporarily disabled to preserve state and recovery files; no repair was attempted.",
                             repaired_automatically=False)

    def run_self_check(
        self, adapter: BaseOSAdapter, config: AppConfig
    ) -> tuple[list[SelfHealEvent], list[SelfAuditFinding]]:
        """Temporarily refuse repairs while recovery metadata is not protected."""
        return [self._unavailable_event()], []

    def run_feature_self_heal(
        self,
        config: AppConfig,
        *,
        command_db=None,
        device_registry=None,
        companion=None,
        sunshine_conf_path=None,
    ) -> list[SelfHealEvent]:
        """Temporarily refuse feature repairs pending safe recovery."""
        return [self._unavailable_event()]

    def run_full_self_heal(
        self,
        adapter: BaseOSAdapter,
        config: AppConfig,
        *,
        command_db=None,
        device_registry=None,
        companion=None,
        sunshine_conf_path=None,
    ) -> tuple[list[SelfHealEvent], list[SelfAuditFinding]]:
        core_events, audits = self.run_self_check(adapter, config)
        feat_events = self.run_feature_self_heal(
            config,
            command_db=command_db,
            device_registry=device_registry,
            companion=companion,
            sunshine_conf_path=sunshine_conf_path,
        )
        return core_events + feat_events, audits

    def simulate_fault_and_heal(
        self, adapter: BaseOSAdapter, config: AppConfig
    ) -> tuple[list[SelfHealEvent], list[SelfAuditFinding]]:
        # Never deliberately corrupt a live config while restoration is unsafe.
        return [self._unavailable_event()], []
