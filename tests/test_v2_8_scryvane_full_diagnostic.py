"""Tests for Full PC Diagnostic Check & Scryvane Command Center Integration (AI + HTTP + IPC + CLI)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading
import urllib.request

from astracradle.core.astrabeam import AstraBeamServer
from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hermes_agent import HermesAgentManager
from astracradle.core.journal import ForensicJournal
from astracradle.core.scryvane_bridge import ScryvaneCommandCenterBridge


def test_full_diagnostic_via_ai_agent_and_scryvane_ipc_and_webhook(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    cfg = AppConfig()
    cfg.hermes_permission_level = "standard_user"

    # Spin up a tiny local mock Scryvane receiver to verify push delivery + Bearer auth
    received_payloads: list[tuple[str, dict]] = []

    class _MockScryvaneHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            received_payloads.append((self.headers.get("Authorization", ""), body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    mock_srv = HTTPServer(("127.0.0.1", 0), _MockScryvaneHandler)
    mock_port = mock_srv.server_address[1]
    t_srv = threading.Thread(target=mock_srv.serve_forever, daemon=True)
    t_srv.start()

    try:
        cfg.scryvane_endpoint_url = f"http://127.0.0.1:{mock_port}/ingest"
        cfg.scryvane_api_token = "scryvane_secret_tok"
        cm.save(cfg)

        # 1. Local AI agent triggers full diagnostic
        hm = HermesAgentManager(cm, j)
        res = hm.execute_tool(
            "astra_full_diagnostic",
            {"action": "run", "auto_fix": True, "include_network": False},
            cfg,
        )
        assert res["ok"] is True
        assert res["schema_version"] == "scryvane.diagnostic.v1"
        assert res["trigger_source"] == "local_ai_agent"
        assert isinstance(res["health_score"], int)
        assert "micro_agents" in res and "security_swarm" in res and "telemetry" in res
        assert Path(res["scryvane_feed_path"]).exists()
        assert len(received_payloads) >= 1
        assert received_payloads[-1][0] == "Bearer scryvane_secret_tok"
        assert received_payloads[-1][1]["schema_version"] == "scryvane.diagnostic.v1"

        # 2. Scryvane IPC file trigger
        bridge = hm.get_scryvane_bridge()
        bridge.trigger_path.parent.mkdir(parents=True, exist_ok=True)
        bridge.trigger_path.write_text(
            json.dumps({"request_id": "scryvane_req_42", "auto_fix": False, "include_network": False}),
            encoding="utf-8",
        )
        ipc_rep = bridge.consume_trigger_if_pending(cfg)
        assert ipc_rep is not None
        assert ipc_rep.request_id == "scryvane_req_42"
        assert (bridge.responses_dir / "scryvane_req_42.json").exists()
        assert bridge.trigger_path.exists() is False

        # 3. Anti-SSRF check blocks arbitrary non-loopback/non-HTTPS URLs
        assert ScryvaneCommandCenterBridge.is_safe_scryvane_url("http://169.254.169.254/latest") is False
        assert ScryvaneCommandCenterBridge.is_safe_scryvane_url("http://127.0.0.1:9000/ingest") is True
        assert ScryvaneCommandCenterBridge.is_safe_scryvane_url("https://scryvane.tailnet.ts.net/hook") is True
    finally:
        mock_srv.shutdown()
        mock_srv.server_close()


def test_full_diagnostic_via_astrabeam_http_and_cli(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    cfg = AppConfig()
    cm.save(cfg)
    bridge = ScryvaneCommandCenterBridge(cm, j)

    srv = AstraBeamServer(
        j,
        host="127.0.0.1",
        port=0,
        pin="135791",
        tailscale_only=False,
        tls_enabled=False,
        scryvane_feed_provider=bridge.get_latest_feed,
        scryvane_diag_trigger_handler=lambda auto_fix, include_net: bridge.run_full_diagnostic(
            cfg,
            trigger_source="scryvane",
            auto_fix=auto_fix,
            include_network=include_net,
            push_remote=False,
        ).to_dict(),
    )
    srv.start()
    try:
        tok = srv.issue_token("127.0.0.1")

        # 1. Scryvane triggers diagnostic over authenticated HTTP POST
        req_post = urllib.request.Request(
            f"http://127.0.0.1:{srv.port}/api/scryvane/diagnostics",
            data=json.dumps({"auto_fix": False, "include_network": False}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
            method="POST",
        )
        with urllib.request.urlopen(req_post, timeout=5.0) as r:
            body = json.loads(r.read().decode("utf-8"))
        assert body["ok"] is True
        assert body["trigger_source"] == "scryvane"
        assert body["schema_version"] == "scryvane.diagnostic.v1"

        # 2. Scryvane pulls latest feed over HTTP GET
        req_get = urllib.request.Request(
            f"http://127.0.0.1:{srv.port}/api/scryvane/feed",
            headers={"Authorization": f"Bearer {tok}"},
        )
        with urllib.request.urlopen(req_get, timeout=3.0) as r2:
            feed = json.loads(r2.read().decode("utf-8"))
        assert feed["ok"] is True and feed["ready"] is True
        assert feed["schema_version"] == "scryvane.diagnostic.v1"
    finally:
        srv.stop()

    # 3. CLI --scryvane-feed outputs valid JSON payload
    proc = subprocess.run(
        [sys.executable, "-m", "astracradle", "--config-dir", str(tmp_path), "--scryvane-feed"],
        cwd=str(Path(__file__).resolve().parents[1]),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0
    cli_obj = json.loads(proc.stdout)
    assert cli_obj["schema_version"] == "scryvane.diagnostic.v1"
