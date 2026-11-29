"""One-Click Redacted Support & Diagnostics Bundle Exporter for AstraCradle."""

from __future__ import annotations

from dataclasses import asdict
import getpass
import json
from pathlib import Path
import platform
import re
import socket
import time
from typing import Any
import zipfile

from .config import ConfigManager
from .journal import ForensicJournal


_MAC_RE = re.compile(r"\b([0-9A-Fa-f]{2}:){3}([0-9A-Fa-f]{2}:){2}[0-9A-Fa-f]{2}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET_RE = re.compile(
    r"(?:(?:sk-|github_pat_|ghp_|AIza|gsk_|xai-)[A-Za-z0-9_\-]{10,}|Bearer\s+[A-Za-z0-9._\-]{8,})",
    re.IGNORECASE,
)


def redact_sensitive_text(text: str, *, extra_tokens: list[str] | None = None) -> str:
    """Strips MAC addresses, API keys, emails, local usernames, and hostnames before export."""
    out = str(text or "")
    out = _SECRET_RE.sub("[REDACTED_SECRET]", out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = _MAC_RE.sub(lambda m: m.group(0)[:8] + ":**:**:**", out)
    try:
        user = getpass.getuser()
        if user and len(user) >= 2:
            out = out.replace(f"/{user}", "/[USER]").replace(f"\\{user}", "\\[USER]")
    except Exception:
        pass
    try:
        host = socket.gethostname()
        if host and len(host) >= 3:
            out = out.replace(host, "[HOST]")
    except Exception:
        pass
    for tok in extra_tokens or []:
        if tok and len(tok) >= 3:
            out = out.replace(tok, "[REDACTED]")
    return out


class SupportBundleExporter:
    """Packages system health, redacted config, forensic journal tail, peripherals & mesh status into a safe zip."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal

    def export_redacted_bundle(
        self,
        output_dir: Path | str | None = None,
        *,
        peripheral_report: dict[str, Any] | None = None,
        mesh_report: dict[str, Any] | None = None,
        chassis_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        dest_dir = Path(output_dir) if output_dir else (self.cfg_mgr.base_dir / "support_bundles")
        dest_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        zip_path = dest_dir / f"astracradle_support_{ts}.zip"

        cfg = self.cfg_mgr.load()
        cfg_dict = asdict(cfg)
        for k in list(cfg_dict.keys()):
            low = k.lower()
            if any(s in low for s in ("pin", "key", "token", "secret", "password", "ssid")):
                if cfg_dict[k]:
                    cfg_dict[k] = "[REDACTED]"

        extra_redact: list[str] = []
        if getattr(cfg, "wifi_mesh_ssid", ""):
            extra_redact.append(str(cfg.wifi_mesh_ssid))

        entries = self.journal.read_entries(limit=120) if hasattr(self.journal, "read_entries") else []
        journal_tail = [asdict(e) if hasattr(e, "__dataclass_fields__") else e for e in entries]
        audit_ok, audit_msg = self.journal.verify_chain() if hasattr(self.journal, "verify_chain") else (True, "OK")

        meta = {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "forensic_chain_ok": audit_ok,
            "forensic_chain_summary": audit_msg,
            "exported_at": ts,
        }

        payloads = {
            "system_summary.json": json.dumps(meta, indent=2),
            "config_redacted.json": json.dumps(cfg_dict, indent=2, default=str),
            "forensic_journal_tail.json": json.dumps(journal_tail, indent=2, default=str),
            "chassis_context.json": json.dumps(chassis_context or {}, indent=2, default=str),
            "peripherals_and_drivers.json": json.dumps(peripheral_report or {}, indent=2, default=str),
            "adaptive_mesh_storage.json": json.dumps(mesh_report or {}, indent=2, default=str),
        }

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname, raw_txt in payloads.items():
                zf.writestr(fname, redact_sensitive_text(raw_txt, extra_tokens=extra_redact))

        self.journal.log_event(
            "SupportBundleExporter",
            "export_redacted_bundle",
            f"Exported redacted diagnostics bundle -> {zip_path.name}",
            "Safe user support export",
            "ok",
        )
        return {"ok": True, "bundle_path": str(zip_path), "files": list(payloads.keys())}
