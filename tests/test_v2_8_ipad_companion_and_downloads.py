from __future__ import annotations

import io
import json
import socket
import ssl
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from astracradle.core.astrabeam import AstraBeamServer
from astracradle.core.config import ConfigManager
from astracradle.core.journal import ForensicJournal


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_ipad_studio_web_app_downloads_and_ai_bridge(tmp_path: Path) -> None:
    cm = ConfigManager(base_dir=tmp_path)
    j = ForensicJournal(cm)
    actions_seen: list[tuple[str, str]] = []

    def _on_action(act: str, val: str) -> tuple[bool, str]:
        actions_seen.append((act, val))
        return True, f"Ran {act}"

    def _on_ask(prompt: str) -> tuple[bool, str]:
        return True, f"Stephen iPad Reply: {prompt}"

    port = _free_port()
    srv = AstraBeamServer(
        j,
        host="127.0.0.1",
        port=port,
        pin="482913",
        tailscale_only=False,
        tls_enabled=True,
        cert_dir=tmp_path / "certs",
        watch_action_handler=_on_action,
        ai_ask_handler=_on_ask,
    )
    ok_s, _ = srv.start()
    assert ok_s is True
    ctx = ssl._create_unverified_context()

    try:
        # 1. /ipad & manifest load cleanly
        with urllib.request.urlopen(f"https://127.0.0.1:{port}/ipad", context=ctx, timeout=4) as r:
            html = r.read().decode("utf-8")
            assert r.status == 200
            assert "AstraCradle iPad Studio" in html
            assert "moonlight://" in html
            assert "astracradle-source.zip" in html
            assert "astracradle-ipad-swift.zip" in html

        with urllib.request.urlopen(f"https://127.0.0.1:{port}/ipad-manifest.webmanifest", context=ctx, timeout=4) as rm:
            manifest = json.loads(rm.read().decode("utf-8"))
            assert manifest["start_url"] == "/ipad"

        # 2. Downloads & AI ask must require auth before pairing
        for url in (
            f"https://127.0.0.1:{port}/api/download/astracradle-source.zip",
            f"https://127.0.0.1:{port}/api/download/astracradle-ipad-swift.zip",
        ):
            try:
                urllib.request.urlopen(url, context=ctx, timeout=4)
                raise AssertionError(f"Expected 401 on {url}")
            except urllib.error.HTTPError as exc:
                assert exc.code == 401

        # 3. Pair with PIN
        pair_req = urllib.request.Request(
            f"https://127.0.0.1:{port}/api/pair",
            data=json.dumps({"pin": "482913"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(pair_req, context=ctx, timeout=4) as rp:
            token = json.loads(rp.read().decode("utf-8"))["token"]

        # 4. Authenticated iPad downloads return valid zips with expected files
        with urllib.request.urlopen(
            f"https://127.0.0.1:{port}/api/download/astracradle-ipad-swift.zip?token={token}",
            context=ctx,
            timeout=10,
        ) as rz1:
            with zipfile.ZipFile(io.BytesIO(rz1.read()), "r") as zf1:
                names1 = set(zf1.namelist())
                assert "AstraCradleCompanion/ContentView.swift" in names1
                assert "AstraCradleCompanion/AstraBeamClient.swift" in names1
                assert "AstraCradleCompanion/project.yml" in names1
                assert "AstraCradleCompanion/AstraCradleCompanion.xcodeproj/project.pbxproj" in names1
                assert "AstraCradleCompanion/AstraCradleCompanion.xcodeproj/xcshareddata/xcschemes/AstraCradleCompanion.xcscheme" in names1
                assert "AstraCradleCompanion/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png" in names1

        with urllib.request.urlopen(
            f"https://127.0.0.1:{port}/api/download/astracradle-source.zip?token={token}",
            context=ctx,
            timeout=15,
        ) as rz2:
            with zipfile.ZipFile(io.BytesIO(rz2.read()), "r") as zf2:
                names2 = set(zf2.namelist())
                assert "AstraCradle/astracradle/__init__.py" in names2
                assert "AstraCradle/pyproject.toml" in names2
                assert "AstraCradle/mobile/ios/AstraCradleCompanion/ContentView.swift" in names2

        # 5. Stephen AI iPad ask & Sunshine/Moonlight/Improve actions work
        ask_req = urllib.request.Request(
            f"https://127.0.0.1:{port}/api/ipad/ask",
            data=json.dumps({"prompt": "How can I improve Moonlight latency?"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-AstraBeam-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(ask_req, context=ctx, timeout=4) as ra:
            ares = json.loads(ra.read().decode("utf-8"))
            assert ares["ok"] is True
            assert "Stephen iPad Reply:" in ares["reply"]

        act_req = urllib.request.Request(
            f"https://127.0.0.1:{port}/api/watch/action",
            data=json.dumps({"action": "optimize_stream_tailscale", "value": ""}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-AstraBeam-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(act_req, context=ctx, timeout=4) as rac:
            assert json.loads(rac.read().decode("utf-8"))["ok"] is True
        assert ("optimize_stream_tailscale", "") in actions_seen
    finally:
        srv.stop()
