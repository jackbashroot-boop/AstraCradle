"""Tests for Parallel Micro-Agents (Program + PC Scan, Auto-Fix & AI Alerts) and Boot/Runtime Speed."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.micro_agents import MicroAgentOrchestrator


def test_micro_agents_scan_autofix_and_ai_warning_bridge(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    cfg = AppConfig()
    cfg.hermes_permission_level = "standard_user"
    cm.save(cfg)

    # Inject 4 realistic program & PC issues:
    # 1) Permissive 0o644 permissions on config.json (auto-fixable -> 0600)
    os.chmod(cm.config_path, 0o644)
    # 2) Stale orphaned .tmp file older than 60s (auto-fixable -> unlinked)
    stale_tmp = cm.state_dir / "old_leftover.tmp"
    stale_tmp.write_text("stale", encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale_tmp, (old_ts, old_ts))
    # 3) Dead PID lockfile (auto-fixable -> unlinked)
    lock_p = cm.state_dir / "astracradle.lock"
    lock_p.write_text("999999\n", encoding="utf-8")
    # 4) Suspicious LD_PRELOAD env var (cannot be safely auto-fixed -> MUST warn the AI!)
    os.environ["LD_PRELOAD"] = "/tmp/suspicious_preload.so"
    try:
        orch = MicroAgentOrchestrator(cm, j)
        rep = orch.run_scan(cfg, auto_fix=True)
    finally:
        os.environ.pop("LD_PRELOAD", None)

    assert len(rep.agents_run) == 5
    assert rep.duration_ms < 2000.0
    assert stale_tmp.exists() is False
    assert lock_p.exists() is False
    assert (os.stat(cm.config_path).st_mode & 0o077) == 0
    assert any("LD_PRELOAD" in w for w in rep.ai_warnings)
    assert rep.ok is False  # Unresolved warning remains for AI to notify user

    # Verify Stephen AI receives the micro-agent alert brief in its system prompt & tool bridge
    hm = HermesAgentManager(cm, j)
    hm._micro_agents = orch
    prompt_txt = hm._build_system_prompt(cfg)
    assert "LD_PRELOAD" in prompt_txt
    assert "astra_micro_agents" in prompt_txt

    tool_res = hm.execute_tool("astra_micro_agents", {"action": "status"}, cfg)
    assert any("LD_PRELOAD" in w for w in tool_res.get("ai_warnings", []))

    dismissed = hm.execute_tool("astra_micro_agents", {"action": "dismiss"}, cfg)
    assert dismissed["ok"] is True and dismissed["dismissed"] >= 1

    # Verify CLI --micro-agents works cleanly
    proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--config-dir", str(tmp_path), "--micro-agents"],
        cwd=str(Path(__file__).resolve().parents[1]),
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0
    assert "Micro-Agents" in proc.stdout
    assert isinstance(json.loads(orch.report_path.read_text(encoding="utf-8")), dict)
