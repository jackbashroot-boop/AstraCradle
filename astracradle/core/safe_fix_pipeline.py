"""Unified Safe-Fix Pipeline shared by Command Deck, Playbook, System Catalog, and Stephen AI."""

from __future__ import annotations

from typing import Any

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal


class SafeFixPipeline:
    """Single canonical 1-click safe maintenance pipeline (caches, DNS, standby RAM, rollback)."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal,
        *,
        executor: Any = None,
        rollback_mgr: Any = None,
        safe_fixer: Any = None,
        ram_standby_mgr: Any = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.executor = executor
        self.rollback_mgr = rollback_mgr
        self.safe_fixer = safe_fixer
        self.ram_standby_mgr = ram_standby_mgr

    def run(
        self,
        adapter: Any,
        config: AppConfig,
        *,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        from .executor import GuardedExecutor
        from .pc_extras import MemoryStandbyManager, SafeBeginnerFixer
        from .rollback import RollbackManager

        rb = self.rollback_mgr or RollbackManager(self.cfg_mgr)
        ex = self.executor or GuardedExecutor(self.cfg_mgr, rb, self.journal)
        fixer = self.safe_fixer or SafeBeginnerFixer(self.cfg_mgr, ex, rb, self.journal)
        ram_mgr = self.ram_standby_mgr or MemoryStandbyManager(self.journal)

        ok_f, summary, notes = fixer.run_fix_everything_safe(adapter, config, dry_run=dry_run)
        extra: list[str] = []
        if not dry_run:
            try:
                dns_res = ex.execute_action("flush_dns", adapter, config, dry_run=False)
                extra.append(dns_res.summary)
            except Exception:
                pass
            try:
                _, ram_msg = ram_mgr.trim_standby(dry_run=False)
                extra.append(ram_msg)
            except Exception:
                pass

        return {
            "ok": bool(ok_f),
            "dry_run": bool(dry_run),
            "summary": summary,
            "notes": (list(notes) + extra)[:12],
        }
