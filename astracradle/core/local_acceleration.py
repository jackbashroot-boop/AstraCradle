"""Read-only Linux GPU/CPU acceleration inventory and local Ollama placement probe."""
from __future__ import annotations

import json
import os
import platform
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_VENDOR_MAP = {
    "0x1002": "AMD",
    "0x10de": "NVIDIA",
    "0x8086": "Intel",
}


def _read_trimmed(path: Path, limit: int = 256) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            val = f.read(limit).strip()
        return val or None
    except OSError:
        return None


def _cpu_vendor(cpuinfo_path: Path) -> str:
    text = _read_trimmed(cpuinfo_path, 65536)
    if not text:
        return "unknown"
    for line in text.splitlines():
        key, sep, val = line.partition(":")
        if sep and key.strip() == "vendor_id":
            raw = val.strip()
            if raw == "AuthenticAMD":
                return "AMD"
            if raw == "GenuineIntel":
                return "Intel"
            return raw[:64] or "unknown"
    return "unknown"


def inventory(
    drm_root: Path = Path("/sys/class/drm"),
    cpuinfo_path: Path = Path("/proc/cpuinfo"),
) -> dict[str, Any]:
    cpu_ven = _cpu_vendor(Path(cpuinfo_path))
    arch = platform.machine() or "unknown"
    drm_dir = Path(drm_root)
    if not drm_dir.is_dir():
        return {
            "status": "unknown",
            "cpu_vendor": cpu_ven,
            "cpu_architecture": arch,
            "gpus": [],
        }

    gpus: list[dict[str, Any]] = []
    for entry in sorted(drm_dir.iterdir(), key=lambda p: p.name):
        if not re.fullmatch(r"card\d+", entry.name):
            continue
        dev_dir = entry / "device"
        if not dev_dir.is_dir():
            continue
        ven_raw = (_read_trimmed(dev_dir / "vendor") or "").lower()
        dev_raw = (_read_trimmed(dev_dir / "device") or "").lower()
        vendor = _VENDOR_MAP.get(ven_raw, ven_raw or "unknown")
        driver = "unknown"
        drv_link = dev_dir / "driver"
        try:
            if drv_link.is_symlink() or drv_link.exists():
                driver = Path(os.readlink(drv_link)).name or "unknown"
        except OSError:
            driver = "unknown"
        gpus.append(
            {
                "card": entry.name,
                "vendor": vendor,
                "vendor_id": ven_raw or None,
                "device_id": dev_raw or None,
                "driver": driver,
            }
        )

    return {
        "status": "ok" if gpus else "unknown",
        "cpu_vendor": cpu_ven,
        "cpu_architecture": arch,
        "gpus": gpus,
    }


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are not followed", headers, fp)


def loaded_models(base_url: str, timeout: float = 2.5) -> dict[str, Any]:
    """Query local Ollama /api/ps without following redirects or contacting non-loopback hosts."""
    try:
        parsed = urllib.parse.urlsplit(str(base_url or "").strip())
    except ValueError:
        return {"status": "unavailable", "models": [], "message": "Invalid local endpoint URL."}

    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return {
            "status": "unavailable",
            "models": [],
            "message": "Model placement check is restricted to local loopback endpoints.",
        }

    path_prefix = parsed.path.rstrip("/")
    if path_prefix.endswith("/v1"):
        path_prefix = path_prefix[:-3]
    ps_url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, f"{path_prefix}/api/ps", "", "")
    )

    opener = urllib.request.build_opener(_NoRedirectHandler)
    req = urllib.request.Request(ps_url, method="GET", headers={"Accept": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(262_144)
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {
            "status": "unavailable",
            "models": [],
            "message": "Local Ollama runtime is not reachable or did not report active models.",
        }

    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return {"status": "unavailable", "models": [], "message": "Unexpected /api/ps response format."}

    models_out: list[dict[str, Any]] = []
    for item in payload["models"][:32]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("model") or "unknown")
        size = item.get("size")
        size_vram = item.get("size_vram")
        placement = "unknown"
        gpu_pct: int | None = None
        if isinstance(size, int) and not isinstance(size, bool) and isinstance(size_vram, int) and not isinstance(size_vram, bool):
            if size > 0 and 0 <= size_vram <= size:
                if size_vram == 0:
                    placement = "CPU"
                    gpu_pct = 0
                elif size_vram == size:
                    placement = "GPU"
                    gpu_pct = 100
                else:
                    placement = "CPU + GPU"
                    gpu_pct = round((size_vram * 100) / size)
        models_out.append(
            {
                "name": name,
                "placement": placement,
                "gpu_memory_percent": gpu_pct,
            }
        )

    return {
        "status": "ok",
        "models": models_out,
        "message": "No models currently loaded in Ollama memory." if not models_out else "Active model placement read from local Ollama.",
    }
