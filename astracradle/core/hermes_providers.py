from __future__ import annotations

import os
import ipaddress
from urllib.parse import urlsplit
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

import psutil

from .advanced_controls import GpuPowerAndFanController
from .config import AppConfig
from .hermes_catalog import CUSTOM_API_PROVIDERS, FREE_CLOUD_PROVIDERS
from .telemetry_history import GpuTelemetryCollector


def parse_float_safe(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().replace("%", "")
        if not s or s.lower() in ("n/a", "none", "unknown", "-"):
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def recommend_models_payload(gpu_collector=None, gpu_power=None) -> dict[str, Any]:
    """Inspects GPU VRAM, Apple Unified Memory, and System RAM to pick optimal local + free cloud models."""
    sys_name = platform.system()
    arch = platform.machine().lower()
    vm = psutil.virtual_memory()
    ram_gb = round(vm.total / (1024**3), 1)
    is_apple_silicon = sys_name == "Darwin" and ("arm" in arch or "aarch64" in arch)

    gpu = (gpu_collector or GpuTelemetryCollector).collect()
    gpu_live = (gpu_power or GpuPowerAndFanController).probe_live_power_and_fan()
    gpu_name = (
        str(gpu.name)
        if gpu and gpu.available and gpu.name
        else str(gpu_live.get("name") or ("Apple Silicon Unified GPU" if is_apple_silicon else "Integrated / CPU"))
    )
    vram_mb = parse_float_safe(getattr(gpu, "vram_total_mb", None))
    vram_gb = round((vram_mb / 1024.0), 1) if vram_mb and vram_mb > 0 else 0.0
    effective_vram = round(ram_gb * 0.70, 1) if (is_apple_silicon and vram_gb <= 0.0) else vram_gb

    if effective_vram >= 44.0:
        tier = "Enthusiast / Workstation (48GB+ VRAM)"
        local_model = "llama3.3:70b"
        alts = ["llama3.3:70b", "qwen3.6:35b", "qwen3.5:27b"]
        ctx = 65536
        viable = True
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB effective VRAM). "
            "Has full headroom for 70B-class tool calling or ultra-fast 35B MoE at 64K context."
        )
    elif effective_vram >= 21.0:
        tier = "High-End GPU (24GB+ VRAM · 20GB Non-Gaming / 12GB Gaming -> 8GB Stutter Fallback w/ 1GB Buffer)"
        local_model = "gemma4:26b"
        alts = ["gemma4:26b", "qwen3:14b", "gemma4:12b", "qwen3.5:9b"]
        ctx = 16000
        viable = True
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB VRAM). "
            "Uses Gemma 4 26B MoE (~16.9 GB w/ 16K Q8_0 KV cache) under the 19.0 GB ceiling (20 GB max - 1 GB buffer), "
            "steps to Qwen3 14B (~10.8 GB) under the 12 GB gaming cap, and drops to Qwen3.5 9B (~6.1 GB) if gaming stutters."
        )
    elif effective_vram >= 15.0:
        tier = "Performance GPU (16GB VRAM · 15GB Ceiling w/ 1GB Buffer)"
        local_model = "qwen3:14b"
        alts = ["qwen3:14b", "gemma4:12b", "qwen3.5:9b"]
        ctx = 16000
        viable = True
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB VRAM). "
            "Qwen3 14B (~10.8 GB at 16K context) fits cleanly inside the 15.0 GB ceiling (16 GB - 1 GB anti-stutter buffer)."
        )
    elif effective_vram >= 10.5:
        tier = "Gaming VRAM Cap / Sweet-Spot GPU (12GB Cap · 11GB Ceiling w/ 1GB Buffer)"
        local_model = "qwen3:14b"
        alts = ["qwen3:14b", "gemma4:12b", "qwen3.5:9b"]
        ctx = 16000
        viable = True
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB VRAM). "
            "Qwen3 14B / Gemma 4 12B (~9.5-10.8 GB w/ 16K Q8_0 KV) fits inside the 11.0 GB ceiling (12 GB - 1 GB buffer)."
        )
    elif effective_vram >= 7.0 or (effective_vram == 0.0 and ram_gb >= 24.0):
        tier = "Anti-Stutter Fallback / Mainstream GPU (8GB Cap · 7GB Ceiling w/ 1GB Buffer)"
        local_model = "qwen3.5:9b"
        alts = ["qwen3.5:9b", "qwen3:8b", "gemma4:e4b"]
        ctx = 16000
        viable = True
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB VRAM, {ram_gb:.0f} GB RAM). "
            "Qwen3.5 9B (~6.1 GB at 16K context) fits inside the 7.0 GB ceiling (8 GB - 1 GB anti-stutter buffer)."
        )
    else:
        tier = "Everyday Laptop / Integrated GPU (<8GB VRAM)"
        local_model = "gemma4:e4b" if ram_gb >= 12.0 else "qwen3.5:4b"
        alts = ["gemma4:e4b", "qwen3.5:4b"]
        ctx = 16384
        viable = ram_gb >= 12.0
        reason = (
            f"Detected {gpu_name} ({effective_vram:.1f} GB VRAM, {ram_gb:.0f} GB RAM). "
            "Gemma 4 E4B / Qwen3.5 4B works offline for light tasks, while Free Cloud API gives full speed & intelligence with zero lag."
        )

    return {
        "gpu_name": gpu_name,
        "gpu_vram_gb": effective_vram,
        "system_ram_gb": ram_gb,
        "is_apple_silicon": is_apple_silicon,
        "tier_name": tier,
        "recommended_local_model": local_model,
        "local_alternatives": alts,
        "recommended_context_tokens": ctx,
        "local_reason": reason,
        "local_viable": viable,
        "optimal_free_provider": "openrouter_free",
        "optimal_free_model": "qwen/qwen3-coder:free",
        "free_reason": (
            "Runs on ANY PC with 0 GB VRAM and zero CPU/GPU slowdown — supports full multi-step tool calling via free API tiers "
            "(OpenRouter Free, Gemini 2.5 Flash Free, Groq Free, or Nous Portal)."
        ),
    }


def resolve_provider_spec(config: AppConfig, rec: dict[str, Any]) -> dict[str, Any]:
    local_only = bool(getattr(config, "hermes_local_only", False))
    mode = "local_gpu" if local_only else str(getattr(config, "hermes_mode", "free_cloud") or "free_cloud")
    prov = "ollama" if local_only else str(getattr(config, "hermes_provider", "openrouter_free") or "openrouter_free")

    if mode == "local_gpu" or prov == "ollama":
        model = str(getattr(config, "hermes_model", "") or "").strip() or rec["recommended_local_model"]
        base_url = str(getattr(config, "hermes_base_url", "") or "").strip() or "http://127.0.0.1:11434/v1"
        if local_only:
            # Prefix checks accept attacker-controlled names like localhost.evil.
            try:
                parsed = urlsplit(base_url)
                host = parsed.hostname or ""
                parsed.port  # force validation
                is_loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
                safe = (parsed.scheme == "http" and is_loopback and
                        parsed.username is None and parsed.password is None and
                        not parsed.query and not parsed.fragment)
            except ValueError:
                safe = False
            if not safe:
                base_url = "http://127.0.0.1:11434/v1"
        return {
            "mode": "local_gpu",
            "provider": "ollama",
            "local_only": local_only,
            "label": f"100% Local-Only GPU ({model} via Ollama)" if local_only else f"Local GPU ({model} via Ollama)",
            "base_url": base_url.rstrip("/"),
            "model": model,
            "env_var": "OLLAMA_API_KEY",
            "api_style": "openai",
            "requires_key": False,
            "context_tokens": int(getattr(config, "hermes_context_tokens", rec["recommended_context_tokens"]) or rec["recommended_context_tokens"]),
        }

    if prov in FREE_CLOUD_PROVIDERS:
        spec = dict(FREE_CLOUD_PROVIDERS[prov])
        model = str(getattr(config, "hermes_model", "") or "").strip() or spec["model"]
        base_url = str(getattr(config, "hermes_base_url", "") or "").strip() or spec["base_url"]
        return {
            "mode": "free_cloud",
            "provider": prov,
            "label": spec["label"],
            "base_url": base_url.rstrip("/"),
            "model": model,
            "env_var": spec["env_var"],
            "api_style": spec["api_style"],
            "requires_key": True,
            "context_tokens": int(getattr(config, "hermes_context_tokens", 32768) or 32768),
        }

    spec = dict(CUSTOM_API_PROVIDERS.get(prov, CUSTOM_API_PROVIDERS["custom"]))
    model = str(getattr(config, "hermes_model", "") or "").strip() or spec["model"]
    base_url = str(getattr(config, "hermes_base_url", "") or "").strip() or spec["base_url"]
    return {
        "mode": "custom_api",
        "provider": prov,
        "label": spec["label"],
        "base_url": base_url.rstrip("/"),
        "model": model,
        "env_var": spec["env_var"],
        "api_style": spec["api_style"],
        "requires_key": (not base_url.startswith("http://127.0.0.1") and not base_url.startswith("http://localhost")),
        "context_tokens": int(getattr(config, "hermes_context_tokens", 32768) or 32768),
    }


def find_ollama_bin() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    if platform.system() == "Windows":
        cands = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
            Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Ollama" / "ollama.exe",
        ]
        for c in cands:
            if c.exists():
                return str(c)
    elif platform.system() == "Darwin":
        for c in (Path("/opt/homebrew/bin/ollama"), Path("/usr/local/bin/ollama")):
            if c.exists():
                return str(c)
    return None


def model_tag_matches(candidate: str, existing: list[str]) -> str | None:
    want = (candidate or "").strip().lower()
    if not want:
        return None
    for prefix in ("registry.ollama.ai/library/", "library/"):
        if want.startswith(prefix):
            want = want[len(prefix):]
    for raw in existing:
        cur = (raw or "").strip()
        low = cur.lower()
        for prefix in ("registry.ollama.ai/library/", "library/"):
            if low.startswith(prefix):
                low = low[len(prefix):]
        if (
            low == want or low == f"{want}:latest" or ":" not in want and low.split(":", 1)[0] == want or low.startswith((want + "-", want + ":"))
        ):
            return cur
    return None


def scan_ollama_disk_manifests() -> list[str]:
    roots: list[Path] = []
    env_models = os.environ.get("OLLAMA_MODELS", "").strip()
    if env_models:
        roots.append(Path(env_models).expanduser() / "manifests")
    roots.extend(
        [
            Path.home() / ".ollama" / "models" / "manifests",
            Path("/var/lib/ollama/models/manifests"),
            Path("/usr/share/ollama/.ollama/models/manifests"),
        ]
    )
    found: list[str] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        try:
            for tag_file in root.rglob("*"):
                if not tag_file.is_file():
                    continue
                rel = tag_file.relative_to(root).parts
                if len(rel) >= 2:
                    model_name = rel[-2]
                    tag_name = rel[-1]
                    full_tag = f"{model_name}:{tag_name}" if tag_name != "latest" else f"{model_name}:latest"
                    if len(rel) >= 4 and rel[-3] != "library":
                        full_tag = f"{rel[-3]}/{full_tag}"
                    if full_tag not in seen:
                        seen.add(full_tag)
                        found.append(full_tag)
        except Exception:
            continue
    return found


def list_ollama_cli_models() -> list[str]:
    obin = find_ollama_bin()
    if not obin:
        return []
    try:
        env = dict(os.environ)
        env["OLLAMA_HOST"] = "127.0.0.1:11434"
        env["NO_PROXY"] = "127.0.0.1,localhost,::1"
        env["no_proxy"] = "127.0.0.1,localhost,::1"
        p = subprocess.run(
            [obin, "list"],
            capture_output=True,
            text=True,
            timeout=3,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if p.returncode != 0:
            return []
        out: list[str] = []
        for ln in (p.stdout or "").splitlines()[1:]:
            parts = ln.strip().split()
            if parts:
                out.append(parts[0].strip())
        return out
    except Exception:
        return []
