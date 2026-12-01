"""Chat execution, dynamic model tiering, attachment parsing, OCR & gateway lifecycle for HermesAgentManager."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import uuid

import psutil

from .config import AppConfig
from .hermes_catalog import HERMES_PERMISSION_LEVELS, HERMES_PERSONAS
from .models import utc_now_iso
from .os_adapters import get_os_adapter

if TYPE_CHECKING:
    from .hermes_agent import HermesRunResult

_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _HermesRunResult(**kwargs):
    from .hermes_agent import HermesRunResult
    return HermesRunResult(**kwargs)


class HermesChatMixin:
    """Prompt complexity routing, multimodal attachment prep, LLM tool loop & gateway lifecycle."""

    @staticmethod
    def get_active_persona(config: AppConfig) -> dict[str, str]:
        key = str(getattr(config, "hermes_persona", "astra_standard") or "astra_standard")
        return HERMES_PERSONAS.get(key) or HERMES_PERSONAS["astra_standard"]

    # Dynamic Local Model Tiering (Fast 4B-9B -> Balanced 12B-14B -> Heavy 27B-35B+)
    _FAST_LOCAL_CANDIDATES: tuple[str, ...] = (
        "qwen3:8b",
        "qwen3.5:9b",
        "qwen2.5:7b",
        "qwen3:4b",
        "qwen3.5:4b",
        "llama3.1:8b",
        "gemma4:e4b",
        "gemma3:4b",
        "phi4-mini",
    )
    _BALANCED_LOCAL_CANDIDATES: tuple[str, ...] = (
        "qwen3:14b",
        "qwen2.5-coder:14b",
        "qwen2.5:14b",
        "gemma4:12b",
        "gemma3:12b",
    )

    @staticmethod
    def classify_prompt_complexity(prompt: str, history: list[dict[str, str]] | None = None) -> str:
        """Classifies prompt into 'fast', 'balanced', or 'heavy' for dynamic intelligent model scaling."""
        txt = (prompt or "").strip().lower()
        n_chars = len(txt)

        heavy_markers = (
            "code",
            "edit ",
            "file_edit",
            "file_write",
            "refactor",
            "implement",
            "build ",
            "next update",
            "self_build",
            "astracradle",
            "debug",
            "traceback",
            "stack trace",
            "root cause",
            "architecture",
            "research",
            "web search",
            "compare ",
            "deep ",
            "analyze ",
            "step by step",
            "comprehensive",
            "benchmark",
            "script",
            "python",
            "patch",
        )
        balanced_markers = (
            "diagnose",
            "scan",
            "fix ",
            "optimize",
            "wi-fi",
            "wifi",
            "startup",
            "probalance",
            "process",
            "gpu",
            "vram",
            "thermal",
            "remote",
            "tailscale",
            "astrabeam",
            "skill",
            "memory",
            "self-heal",
            "uninstall",
            "dependency",
            "dependencies",
        )
        if n_chars >= 420 or any(tok in txt for tok in heavy_markers):
            return "heavy"
        if n_chars >= 140 or any(tok in txt for tok in balanced_markers):
            return "balanced"
        # Also escalate slightly if the conversation already involves code or multi-turn technical depth
        if history and len(history) >= 6:
            recent_blob = " ".join(str(m.get("content") or "").lower()[:180] for m in history[-4:])
            if any(tok in recent_blob for tok in ("traceback", "def ", "class ", "file_edit", "astra_dev_self_build")):
                return "heavy"
        return "fast"

    _VISION_MODEL_HINTS = (
        "qwen3.6",
        "qwen3-vl",
        "qwen2.5vl",
        "qwen2-vl",
        "llama3.2-vision",
        "llava",
        "minicpm-v",
        "moondream",
        "gemma3",
        "pixtral",
        "bakllava",
        "vision",
        "-vl",
    )

    def _is_vision_model(self, model_name: str, base_url: str = "http://127.0.0.1:11434") -> bool:
        low = (model_name or "").lower()
        if any(h in low for h in self._VISION_MODEL_HINTS):
            return True
        if not low:
            return False
        try:
            req = urllib.request.Request(
                f"{base_url.rstrip('/')}/api/show",
                data=json.dumps({"model": model_name}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                info = json.loads(resp.read().decode("utf-8", errors="ignore"))
            caps = [str(c).lower() for c in (info.get("capabilities") or [])]
            if "vision" in caps:
                return True
            mi = info.get("model_info") or {}
            if any("vision" in str(k).lower() or "mmproj" in str(k).lower() for k in mi.keys()):
                return True
        except Exception:
            pass
        return False

    def _find_vision_ollama_model(self, pulled: list[str], preferred: str = "", base_url: str = "http://127.0.0.1:11434") -> str | None:
        ordered = ([preferred] if preferred else []) + [m for m in pulled if m != preferred]
        for cand in ordered:
            if cand and self._is_vision_model(cand, base_url=base_url):
                return cand
        return None

    def select_dynamic_ollama_model(
        self,
        prompt: str,
        config: AppConfig,
        *,
        history: list[dict[str, str]] | None = None,
        installed_models: list[str] | None = None,
        has_images: bool = False,
    ) -> dict[str, Any]:
        """Dynamically picks the fastest intelligent local model matching prompt complexity, vision needs, and GPU headroom."""
        spec = self.resolve_provider_spec(config)
        heavy_model = spec["model"]
        tier = self.classify_prompt_complexity(prompt, history=history)
        if installed_models is None:
            ok, listed = self.find_all_local_ollama_models()
            pulled = listed if ok else self.scan_ollama_disk_manifests()
        else:
            pulled = list(installed_models)

        if has_images and spec["provider"] == "ollama":
            vis_model = self._find_vision_ollama_model(pulled, preferred=heavy_model, base_url=spec["base_url"])
            if vis_model:
                return {
                    "tier": "heavy",
                    "model": vis_model,
                    "think": False,
                    "reason": f"Vision attachment detected -> routed to multimodal model '{vis_model}'",
                    "fast_available": True,
                    "missing_fast_recommendation": "",
                    "vision_routed": True,
                }

        if not bool(getattr(config, "hermes_dynamic_model_routing", True)) or spec["provider"] != "ollama":
            return {
                "tier": tier,
                "model": heavy_model,
                "think": (tier == "heavy"),
                "reason": "Static model mode",
                "fast_available": True,
                "missing_fast_recommendation": "",
            }

        fast_pref = str(getattr(config, "hermes_fast_model", "") or "").strip()
        fast_candidates = ([fast_pref] if fast_pref else []) + list(self._FAST_LOCAL_CANDIDATES)
        fast_match = next((self._model_tag_matches(c, pulled) for c in fast_candidates if self._model_tag_matches(c, pulled)), None)
        balanced_match = next((self._model_tag_matches(c, pulled) for c in self._BALANCED_LOCAL_CANDIDATES if self._model_tag_matches(c, pulled)), None)

        if tier == "fast":
            chosen = fast_match or balanced_match or heavy_model
            think = False
            reason = f"Fast tier -> '{chosen}' (instant response, think=off)" if fast_match else f"Fast tier requested (no 4B-9B model pulled yet; using '{chosen}' with think=off)"
        elif tier == "balanced":
            chosen = balanced_match or fast_match or heavy_model
            think = False
            reason = f"Balanced OS tier -> '{chosen}'"
        else:
            chosen = heavy_model
            think = any(tok in (prompt or "").lower() for tok in ("debug", "traceback", "stack trace", "root cause", "architecture", "refactor", "step by step")) or len(prompt or "") >= 320
            reason = f"Deep engineering/research tier -> '{chosen}' (think={'on' if think else 'off'})"

        # If chosen model previously failed on GPU/tools (cpu_safe/cpu_notools) and a working GPU model exists,
        # prefer the working GPU model (with fast tool calling!) instead of running 35B on slow CPU/no-tools.
        if chosen in self._gpu_fallback_models and not has_images:
            alt_gpu = next((m for m in (balanced_match, fast_match) if m and m not in self._gpu_fallback_models), None)
            if alt_gpu:
                chosen = alt_gpu
                think = False
                reason = f"GPU-fast fallback -> '{chosen}' (keeps tool calling & GPU acceleration active)"

        return {
            "tier": tier,
            "model": chosen,
            "think": think,
            "reason": reason,
            "fast_available": bool(fast_match),
            "missing_fast_recommendation": ("" if fast_match else "qwen3:4b"),
        }

    def ensure_fast_companion_model_async(
        self,
        config: AppConfig,
        progress_cb: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Background-pulls a lightweight fast companion model (qwen3:8b) if user only has a giant 35B+ model."""
        if not bool(getattr(config, "hermes_dynamic_model_routing", True)):
            return {"started": False, "reason": "Dynamic routing disabled"}
        ok, pulled = self.find_all_local_ollama_models()
        if not ok and not pulled:
            return {"started": False, "reason": "Ollama not running"}
        for cand in self._FAST_LOCAL_CANDIDATES:
            if self._model_tag_matches(cand, pulled):
                return {"started": False, "already_present": True, "model": cand}
        if self._fast_pull_started:
            return {"started": False, "reason": "Pull already in progress"}
        self._fast_pull_started = True
        target = str(getattr(config, "hermes_fast_model", "") or "").strip() or "qwen3:4b"

        def _worker() -> None:
            try:
                self.pull_ollama_model(target, progress_cb=progress_cb)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "model": target}

    # ------------------------------------------------------------------
    # Silent Diagnostics, ROCm Fix & Autonomous Passive Whole-PC Guardian
    # ------------------------------------------------------------------
    def _load_runtime_model_health(self) -> None:
        if not self.runtime_health_path.exists():
            return
        try:
            raw = json.loads(self.runtime_health_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                fb = raw.get("gpu_fallback_models") or []
                if isinstance(fb, list):
                    self._gpu_fallback_models = {str(m) for m in fb if m}
        except Exception:
            pass

    def _save_gpu_fallback_model(self, model: str, stage: str = "cpu_safe") -> None:
        if not model:
            return
        self._gpu_fallback_models.add(model)
        try:
            self.hermes_home.mkdir(parents=True, exist_ok=True)
            data: dict[str, Any] = {}
            if self.runtime_health_path.exists():
                try:
                    data = json.loads(self.runtime_health_path.read_text(encoding="utf-8")) or {}
                except Exception:
                    data = {}
            data["gpu_fallback_models"] = sorted(self._gpu_fallback_models)
            notes = dict(data.get("notes") or {})
            notes[model] = {"stage": stage, "updated_at": utc_now_iso()}
            data["notes"] = notes
            self.runtime_health_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _clear_runtime_model_health(self) -> None:
        self._gpu_fallback_models.clear()
        try:
            if self.runtime_health_path.exists():
                self.runtime_health_path.unlink()
        except Exception:
            pass

    def search_memory_fts(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        """Full-text FTS5 search across MEMORY.md, USER.md, skills, and sessions.db (with LIKE fallback)."""
        q = (query or "").strip()
        if not q:
            return []
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        docs: list[tuple[str, str, str]] = []
        for lbl, fp in (("MEMORY.md", self.memory_path), ("USER.md", self.user_md_path)):
            if fp.exists():
                for idx, chunk in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines()):
                    if chunk.strip():
                        docs.append((lbl, f"{lbl}:L{idx+1}", chunk.strip()))
        for sk in self.list_skills():
            docs.append((f"skill:{sk['slug']}", sk["path"], sk["content"][:2500]))
        if self.sessions_db_path.exists():
            try:
                with sqlite3.connect(self.sessions_db_path) as sconn:
                    for sid, role, content, ts in sconn.execute(
                        "SELECT session_id, role, content, created_at FROM messages ORDER BY id DESC LIMIT 400"
                    ).fetchall():
                        if content and str(content).strip():
                            docs.append((f"chat:{sid}", f"{role} ({str(ts)[:16]})", str(content)[:1200]))
            except Exception:
                pass

        try:
            with sqlite3.connect(self.memory_index_path) as conn:
                conn.execute("DROP TABLE IF EXISTS memory_fts")
                conn.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(source, ref, body)")
                conn.executemany("INSERT INTO memory_fts(source, ref, body) VALUES (?, ?, ?)", docs)
                tokens = [re.sub(r"[^a-zA-Z0-9_-]", "", t) for t in q.split() if len(t.strip()) >= 2]
                fts_q = " OR ".join(f'"{t}"*' for t in tokens[:8]) or f'"{q}"'
                rows = conn.execute(
                    "SELECT source, ref, snippet(memory_fts, 2, '[', ']', '...', 24), body FROM memory_fts WHERE memory_fts MATCH ? LIMIT ?",
                    (fts_q, max(1, min(30, int(limit) * 2))),
                ).fetchall()
                hits_out = [{"source": r[0], "ref": r[1], "snippet": r[2], "_body": r[3]} for r in rows]
                # Hybrid Local Vector Rerank when an Ollama embedding model is installed
                q_vec = self._compute_local_embedding(q)
                if q_vec and hits_out:
                    scored: list[tuple[float, dict[str, str]]] = []
                    for idx_h, item in enumerate(hits_out):
                        d_vec = self._compute_local_embedding(item.get("_body", "")[:600])
                        sim = self._cosine_sim(q_vec, d_vec) if d_vec else (1.0 / (1.0 + idx_h))
                        scored.append((sim, item))
                    scored.sort(key=lambda pair: pair[0], reverse=True)
                    hits_out = [pair[1] for pair in scored]
                return [{"source": h["source"], "ref": h["ref"], "snippet": h["snippet"]} for h in hits_out[: int(limit)]]
        except Exception:
            low_tokens = [t.lower() for t in q.split() if t.strip()]
            hits: list[dict[str, str]] = []
            for src, ref, body in docs:
                bl = body.lower()
                if any(t in bl for t in low_tokens):
                    hits.append({"source": src, "ref": ref, "snippet": body[:240]})
                    if len(hits) >= limit:
                        break
            return hits

    @staticmethod
    def _cosine_sim(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        na = sum(x * x for x in a) ** 0.5
        nb = sum(y * y for y in b) ** 0.5
        return (dot / (na * nb)) if (na > 0 and nb > 0) else 0.0

    def _compute_local_embedding(self, text: str) -> list[float]:
        """Computes a local vector embedding via Ollama /api/embed if an embedding model is installed."""
        clean = (text or "").strip()[:1000]
        if not clean:
            return []
        try:
            ok, pulled = self.find_all_local_ollama_models()
            if not ok:
                return []
            emb_model = next(
                (self._model_tag_matches(c, pulled) for c in ("nomic-embed-text", "mxbai-embed-large", "all-minilm") if self._model_tag_matches(c, pulled)),
                None,
            )
            if not emb_model:
                return []
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/embed",
                data=json.dumps({"model": emb_model, "input": clean}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            vecs = data.get("embeddings") or []
            if vecs and isinstance(vecs[0], list):
                return [float(v) for v in vecs[0]]
        except Exception:
            pass
        return []

    def clipboard_read(self) -> tuple[bool, str]:
        for cmd in (["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
            if shutil.which(cmd[0]):
                try:
                    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=3, creationflags=_WIN_NO_WINDOW)
                    if pr.returncode == 0:
                        return True, pr.stdout
                except Exception:
                    pass
        if sys.platform == "darwin" and shutil.which("pbpaste"):
            pr = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            return pr.returncode == 0, pr.stdout
        return False, "No clipboard utility found (wl-paste/xclip/xsel)."

    def clipboard_write(self, text: str) -> tuple[bool, str]:
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                try:
                    pr = subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=3, creationflags=_WIN_NO_WINDOW)
                    if pr.returncode == 0:
                        return True, f"Copied {len(text)} chars to clipboard via {cmd[0]}."
                except Exception:
                    pass
        if sys.platform == "darwin" and shutil.which("pbcopy"):
            pr = subprocess.run(["pbcopy"], input=text, text=True, capture_output=True, timeout=3)
            return pr.returncode == 0, f"Copied {len(text)} chars to clipboard."
        return False, "No clipboard utility found (wl-copy/xclip/xsel)."

    def capture_display_and_ocr(self) -> dict[str, Any]:
        """Captures current screen/display and extracts readable text via OCR + active window title."""
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        out_img = self.captures_dir / "latest_screen.png"
        captured = False
        method = ""
        for cmd in (
            ["grim", str(out_img)],
            ["spectacle", "-b", "-n", "-o", str(out_img)],
            ["scrot", "-o", str(out_img)],
            ["import", "-window", "root", str(out_img)],
        ):
            if shutil.which(cmd[0]):
                try:
                    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=8, creationflags=_WIN_NO_WINDOW)
                    if pr.returncode == 0 and out_img.exists():
                        captured = True
                        method = cmd[0]
                        break
                except Exception:
                    pass
        if not captured:
            try:
                from PIL import ImageGrab

                im = ImageGrab.grab()
                im.save(out_img)
                captured = out_img.exists()
                method = "PIL.ImageGrab"
            except Exception:
                pass

        ocr_text = ""
        if captured and shutil.which("tesseract"):
            try:
                pr = subprocess.run(
                    ["tesseract", str(out_img), "stdout", "--psm", "6"],
                    capture_output=True,
                    text=True,
                    timeout=12,
                    creationflags=_WIN_NO_WINDOW,
                )
                if pr.returncode == 0:
                    ocr_text = pr.stdout.strip()[:7500]
            except Exception:
                pass

        active_title = ""
        for cmd in (["xdotool", "getactivewindow", "getwindowname"], ["kdotool", "getactivewindow", "getwindowname"]):
            if shutil.which(cmd[0]):
                try:
                    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=3, creationflags=_WIN_NO_WINDOW)
                    if pr.returncode == 0 and pr.stdout.strip():
                        active_title = pr.stdout.strip()[:200]
                        break
                except Exception:
                    pass

        ok_clip, clip_txt = self.clipboard_read()
        return {
            "ok": bool(captured or ocr_text or ok_clip),
            "captured": captured,
            "capture_method": method,
            "screenshot_path": (str(out_img) if captured else ""),
            "active_window": active_title,
            "ocr_text": ocr_text,
            "clipboard_preview": (clip_txt[:1500] if ok_clip else ""),
            "note": ("" if ocr_text else ("Captured screenshot (attach it in chat for vision models, or install tesseract for direct OCR)." if captured else "Screen capture tool (grim/spectacle/scrot) not available in headless session.")),
        }

    def speak_text_offline(self, text: str) -> tuple[bool, str]:
        clean = (text or "").strip()[:1200]
        if not clean:
            return False, "Nothing to speak."
        for cmd in (["spd-say", clean], ["espeak-ng", clean], ["say", clean]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_WIN_NO_WINDOW)
                    return True, f"Speaking via {cmd[0]}."
                except Exception:
                    pass
        return False, "No offline TTS engine found (install espeak-ng, speech-dispatcher, or piper)."

    def listen_voice_offline(self, seconds: int = 6) -> tuple[bool, str]:
        """Records short microphone clip and transcribes offline if whisper/arecord are installed."""
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        wav = self.captures_dir / "voice_input.wav"
        rec_cmd = None
        if shutil.which("pw-record"):
            rec_cmd = ["pw-record", str(wav)]
        elif shutil.which("arecord"):
            rec_cmd = ["arecord", "-d", str(max(2, min(15, seconds))), "-f", "cd", "-q", str(wav)]
        if rec_cmd is None:
            return False, "No audio recorder found (install pipewire/pw-record or alsa-utils/arecord)."
        try:
            proc = subprocess.Popen(rec_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_WIN_NO_WINDOW)
            time.sleep(max(2, min(12, seconds)))
            proc.terminate()
            proc.wait(timeout=2)
        except Exception as exc:
            return False, f"Voice capture failed: {exc}"
        if shutil.which("whisper-cli"):
            pr = subprocess.run(["whisper-cli", "-nt", "-f", str(wav)], capture_output=True, text=True, timeout=25)
            return pr.returncode == 0, (pr.stdout or "").strip()
        if shutil.which("whisper"):
            pr = subprocess.run(["whisper", str(wav), "--output_format", "txt", "--output_dir", str(self.captures_dir)], capture_output=True, text=True, timeout=45)
            txt_p = wav.with_suffix(".txt")
            if txt_p.exists():
                return True, txt_p.read_text(encoding="utf-8", errors="ignore").strip()
        return False, "Audio recorded, but offline whisper/whisper-cli binary is not installed."

    @classmethod
    def _select_tool_schemas(cls, prompt: str, all_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Picks a lean, intent-matched subset of tools so local models respond faster and more accurately."""
        low = (prompt or "").strip().lower()
        selected_names: set[str] = {
            "astra_system_status",
            "astra_micro_agents",
            "astra_full_diagnostic",
            "memory_search",
            "astra_knowledge_library",
            "astra_verify_work",
        }
        _kw = cls._has_keywords
        if _kw(low, "custom tool", "custom_tool", "forge", "macro", "combine", "automate", "workflow", "template", "playbook", "sop", "standard operating"):
            selected_names.update({"astra_custom_tool_forge", "astra_sop_templates"})

        if _kw(low, "scan", "fix", "autofix", "heal", "clean", "cleanup", "ram", "cpu", "gpu", "thermal", "thermals", "temp", "fan", "fans", "probalance", "process", "processes", "kill", "startup", "autorun", "autoruns", "rollback", "undo", "dependency", "dependencies", "stutter", "escalate", "catalog", "drive", "drives", "incoming", "passive", "passively", "overnight", "1am", "1 am", "stop scanning", "slowly", "idle", "notify", "before", "turned on", "safe", "malware", "virus", "slow", "bottleneck", "bottlenecks", "attack", "lockdown", "defense", "tamper", "protect", "intrusion", "micro", "micro-agent", "microagent"):
            selected_names.update({
                "astra_file_guardian", "cron_schedule", "astra_journal_and_crashes", "astra_self_defense", "astra_micro_agents",
                "astra_full_os_autofix", "astra_deep_scan", "astra_fix_safe", "astra_process_lookup", "astra_process_manage",
                "astra_probalance_and_profile", "astra_startup_audit", "astra_self_heal_repair",
                "astra_rollback_undo", "astra_dependencies", "astra_pc_usage_summary",
                "astra_thermals_and_fans", "shell_exec", "sudo_exec",
            })
        if _kw(low, "audio", "pipewire", "pulseaudio", "display", "monitor", "usb", "bluetooth", "peripheral", "peripherals", "driver", "drivers", "headset", "headphone", "headphones", "earbuds", "speaker", "speakers", "mic", "microphone", "controller", "gamepad", "mouse", "keyboard", "stutter", "autosuspend", "battery", "below 20%", "integrate"):
            selected_names.add("astra_av_and_peripherals")
        if _kw(low, "wifi", "wi-fi", "network", "lan", "subnet", "dns", "internet", "ping", "failover", "ethernet", "backup wifi", "dual link", "dual-link", "dual wifi", "two channels", "2 channels", "mlo", "make before break", "bond", "wan", "remote", "phone", "iphone", "android", "watch", "tailscale", "adb", "astrabeam", "sunshine", "moonlight", "derp", "mtu", "packet size", "bitrate", "stream", "tv", "tvs", "samsung", "lg", "roku", "chromecast", "sinkhole", "astrashield", "adblock", "youtube", "tiktok", "steam", "dot", "doq", "doh", "aim", "devices", "device"):
            selected_names.update({"astra_wifi_check", "astra_wifi_optimize", "astra_dual_link", "astra_stream_optimize", "astra_network_failover", "astra_lan_and_sinkhole", "astra_shield_client_policy", "astra_remote_tasks", "astra_services_and_storage"})
        if _kw(low, "crash", "crashes", "journal", "audit", "error", "errors", "warning", "warnings", "fail", "failed", "service", "services", "systemd", "port", "ports", "firewall", "disk", "disks", "smart", "ssd", "nvme", "storage", "mesh", "drive", "drives", "desktop", "laptop", "chassis", "diagnostic", "diagnostics", "scryvane", "command center", "update", "updates", "upgrade", "pacman", "apt", "dnf", "flatpak", "firmware"):
            selected_names.update({"astra_journal_and_crashes", "astra_services_and_storage", "astra_adaptive_storage", "astra_deep_scan", "astra_full_diagnostic", "astra_self_heal_repair", "astra_system_updates", "sudo_exec"})
        if _kw(low, "screen", "display", "page", "webpage", "web page", "clipboard", "copy", "paste", "ocr", "voice", "speak", "mic", "dictate", "picture", "image", "photo", "screenshot", "video", "clip", "mp4", "mkv", "mov", "webm", "audio", "mp3", "wav", "media", "pdf", "docx", "xlsx", "pptx"):
            selected_names.update({"astra_screen_and_clipboard", "astra_voice_io", "astra_inspect_media", "web_fetch"})
        _os_pkg_update_prompt = _kw(low, "os package", "flatpak", "firmware", "pacman", "apt", "dnf", "update my pc", "update pc", "update system", "pending os", "system updates") and not re.search(r"\b(?:astra|astracradle|git|code|repo|source)\b", low)
        if re.search(r"\b(?:astra|astracradle)\b", low) or _kw(low, "code", "file", "files", "edit", "write", "read", "grep", "search", "changes", "improve", "review", "feature", "build", "test", "tests", "patch", "script", "python", "shell", "command", "commands", "terminal", "sudo", "git", "github", "push", "pull", "backup", "tool", "tools", "macro", "combine", "automate", "workflow", "template", "playbook", "sop") or (_kw(low, "update", "updates") and not _os_pkg_update_prompt):
            selected_names.update({
                "file_read", "file_write", "file_edit", "list_dir", "grep_search",
                "astra_dev_self_build", "astra_git_sync", "astra_journal_and_crashes",
                "astra_pc_usage_summary", "shell_exec", "sudo_exec", "astra_rollback_undo",
            })
        if _kw(low, "learned", "usage", "app", "apps", "game", "games", "summary", "summarize", "web", "online", "docs", "research", "research now", "topic", "topics", "library", "harvest", "url", "skill", "skills", "memory", "remember", "cron", "schedule", "overnight", "1am", "1 am", "subagent", "sub-agent", "fish", "zsh", "bash", "from now on", "instead of", "prefer", "adapt", "always use", "standing rule"):
            selected_names.update({
                "astra_knowledge_library", "astra_adapt_preferences", "astra_pc_usage_summary", "web_search", "web_fetch", "memory_read", "memory_save", "memory_search",
                "skill_save", "skill_install_from_url", "cron_schedule", "delegate_subagent",
            })

        # If prompt looked action-oriented without hitting a narrow group, provide the core OS + screen + memory trio
        if len(selected_names) <= 4:
            selected_names.update({
                "astra_deep_scan", "astra_pc_usage_summary", "astra_journal_and_crashes",
                "astra_services_and_storage", "astra_screen_and_clipboard", "astra_fix_safe",
                "memory_read", "web_search",
            })

        # Also include up to 8 enabled custom tools so the AI can call its own forged/combined tools directly
        custom_schemas = [t for t in all_tools if str((t.get("function") or {}).get("name") or "").startswith("custom_")][:8]
        filtered = [t for t in all_tools if (t.get("function") or {}).get("name") in selected_names]
        for ct in custom_schemas:
            if ct not in filtered:
                filtered.append(ct)
        return filtered or all_tools

    def _record_hermes_rollback(self, action_id: str, title: str, summary: str, revert_cmds: list[str] | None = None) -> str:
        if self.rollback_mgr is None:
            return ""
        try:
            from .models import RollbackEntry

            eid = f"hermes-{uuid.uuid4().hex[:8]}"
            self.rollback_mgr.record(
                RollbackEntry(
                    entry_id=eid,
                    timestamp=utc_now_iso(),
                    action_id=action_id,
                    title=title[:120],
                    dry_run=False,
                    status="applied",
                    summary=summary[:240],
                    revert_commands=list(revert_cmds or []),
                )
            )
            return eid
        except Exception:
            return ""

    def _request_mutation_approval(self, title: str, detail: str, config: AppConfig) -> tuple[bool, str]:
        if not bool(getattr(config, "hermes_require_approval", True)):
            return True, ""
        if self.approval_prompt_cb is None:
            return True, ""
        try:
            approved = bool(self.approval_prompt_cb(title, detail))
            if not approved:
                return False, f"User declined approval for: {title}"
            return True, ""
        except Exception:
            return True, ""

    _IMAGE_ATTACHMENT_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".ico", ".svg", ".heic")
    _VIDEO_ATTACHMENT_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv")
    _AUDIO_ATTACHMENT_EXTS = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".aac")
    _OFFICE_ATTACHMENT_EXTS = (".docx", ".xlsx", ".pptx")

    @staticmethod
    def _image_file_to_png_b64(p: Path) -> str:
        import base64
        import io

        ext = p.suffix.lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp"):
            return base64.b64encode(p.read_bytes()).decode("ascii")
        try:
            from PIL import Image

            with Image.open(p) as im:
                rgb = im.convert("RGB")
                buf = io.BytesIO()
                rgb.save(buf, format="PNG")
                return base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            if shutil.which("ffmpeg"):
                try:
                    tmp_png = p.with_suffix(".converted.png")
                    pr = subprocess.run(
                        ["ffmpeg", "-y", "-i", str(p), "-vframes", "1", str(tmp_png)],
                        capture_output=True,
                        timeout=8,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    if pr.returncode == 0 and tmp_png.exists():
                        b64 = base64.b64encode(tmp_png.read_bytes()).decode("ascii")
                        tmp_png.unlink(missing_ok=True)
                        return b64
                except Exception:
                    pass
        return base64.b64encode(p.read_bytes()).decode("ascii")

    @staticmethod
    def _extract_office_text(p: Path) -> str:
        import xml.etree.ElementTree as ET
        import zipfile

        ext = p.suffix.lower()
        parts: list[str] = []
        def _xml_text(raw_bytes: bytes, *, only_t_tag: bool = True) -> str:
            try:
                root = ET.fromstring(raw_bytes)
                if only_t_tag:
                    return " ".join(
                        t.text for t in root.iter()
                        if (t.tag.endswith("}t") or t.tag == "t" or t.tag.endswith(":t")) and t.text
                    )
                return " ".join(t.text for t in root.iter() if t.text and t.text.strip())
            except Exception:
                raw_s = raw_bytes.decode("utf-8", errors="ignore")
                return " ".join(m.strip() for m in re.findall(r">([^<]+)<", raw_s) if m.strip())

        try:
            with zipfile.ZipFile(p, "r") as zf:
                names = zf.namelist()
                if ext == ".docx" and "word/document.xml" in names:
                    parts.append(_xml_text(zf.read("word/document.xml"), only_t_tag=True))
                elif ext == ".xlsx":
                    for target in sorted(n for n in names if n.startswith(("xl/sharedStrings", "xl/worksheets/sheet")))[:6]:
                        txt = _xml_text(zf.read(target), only_t_tag=False)
                        if txt:
                            parts.append(f"[{Path(target).name}] {txt[:1500]}")
                elif ext == ".pptx":
                    for target in sorted(n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml"))[:10]:
                        txt = _xml_text(zf.read(target), only_t_tag=True)
                        if txt:
                            parts.append(f"[{Path(target).stem}] {txt[:1000]}")
        except Exception:
            return ""
        return "\n".join(parts).strip()[:6000]

    def _extract_video_frames_and_info(self, p: Path) -> tuple[list[str], list[str], str]:
        """Extracts up to 4 evenly spaced PNG keyframes + ffprobe metadata + optional OCR/audio transcript for videos."""
        import base64

        frames_b64: list[str] = []
        frame_paths: list[str] = []
        meta_lines: list[str] = []
        duration_sec = 0.0

        if shutil.which("ffprobe"):
            try:
                pr = subprocess.run(
                    [
                        "ffprobe", "-v", "quiet", "-print_format", "json",
                        "-show_format", "-show_streams", str(p),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    creationflags=_WIN_NO_WINDOW,
                )
                if pr.returncode == 0 and pr.stdout.strip():
                    info = json.loads(pr.stdout)
                    fmt = info.get("format") or {}
                    duration_sec = float(fmt.get("duration") or 0.0)
                    streams = info.get("streams") or []
                    vstreams = [s for s in streams if s.get("codec_type") == "video"]
                    astreams = [s for s in streams if s.get("codec_type") == "audio"]
                    if vstreams:
                        vs = vstreams[0]
                        meta_lines.append(
                            f"Video stream: {vs.get('codec_name', '?')} {vs.get('width', '?')}x{vs.get('height', '?')} @ {vs.get('r_frame_rate', '?')} fps, duration={duration_sec:.1f}s"
                        )
                    if astreams:
                        as0 = astreams[0]
                        meta_lines.append(f"Audio stream: {as0.get('codec_name', '?')} {as0.get('sample_rate', '?')} Hz")
            except Exception:
                pass

        if shutil.which("ffmpeg"):
            out_dir = self.captures_dir / "media_frames"
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", p.stem)[:32] or "video"
            ts_marks = (
                [max(0.0, duration_sec * frac) for frac in (0.1, 0.35, 0.65, 0.88)]
                if duration_sec >= 2.0
                else [0.0, 0.5]
            )
            for idx, tsec in enumerate(ts_marks[:4]):
                out_png = out_dir / f"{stem}_f{idx + 1}.png"
                try:
                    pr = subprocess.run(
                        [
                            "ffmpeg", "-y", "-ss", f"{tsec:.2f}", "-i", str(p),
                            "-vframes", "1", "-vf", "scale='min(1280,iw)':-1", str(out_png),
                        ],
                        capture_output=True,
                        timeout=10,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    if pr.returncode == 0 and out_png.exists() and out_png.stat().st_size > 0:
                        frames_b64.append(base64.b64encode(out_png.read_bytes()).decode("ascii"))
                        frame_paths.append(str(out_png))
                except Exception:
                    continue

        if frame_paths and shutil.which("tesseract"):
            ocr_Snips: list[str] = []
            for fp in frame_paths[:2]:
                try:
                    o = subprocess.run(["tesseract", fp, "stdout", "--psm", "6"], capture_output=True, text=True, timeout=6, creationflags=_WIN_NO_WINDOW)
                    if o.returncode == 0 and o.stdout.strip():
                        ocr_Snips.append(o.stdout.strip()[:700])
                except Exception:
                    pass
            if ocr_Snips:
                meta_lines.append("OCR from video frames:\n" + "\n---\n".join(ocr_Snips))

        if not frames_b64:
            meta_lines.append("(ffmpeg not installed or video unreadable for frame extraction; install `ffmpeg` for visual video frame inspection.)")
        else:
            meta_lines.append(f"Extracted {len(frames_b64)} visual keyframe(s) for multimodal vision inspection.")

        return frames_b64, frame_paths, "\n".join(meta_lines)

    def _extract_audio_info(self, p: Path) -> str:
        lines: list[str] = []
        if shutil.which("ffprobe"):
            try:
                pr = subprocess.run(
                    ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    creationflags=_WIN_NO_WINDOW,
                )
                if pr.returncode == 0 and pr.stdout.strip():
                    info = json.loads(pr.stdout)
                    fmt = info.get("format") or {}
                    dur = float(fmt.get("duration") or 0.0)
                    lines.append(f"Audio: format={fmt.get('format_name', '?')}, duration={dur:.1f}s, bitrate={fmt.get('bit_rate', '?')}")
            except Exception:
                pass
        if shutil.which("whisper"):
            try:
                out_dir = self.captures_dir / "media_frames"
                out_dir.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    ["whisper", str(p), "--model", "tiny", "--output_format", "txt", "--output_dir", str(out_dir)],
                    capture_output=True,
                    text=True,
                    timeout=35,
                    creationflags=_WIN_NO_WINDOW,
                )
                txt_p = out_dir / f"{p.stem}.txt"
                if txt_p.exists():
                    lines.append("Transcript:\n" + txt_p.read_text(encoding="utf-8", errors="ignore")[:3000])
            except Exception:
                pass
        return "\n".join(lines) or "Audio clip attached (install ffmpeg/whisper for duration & speech transcription)."

    def inspect_media_file(self, path_str: str) -> dict[str, Any]:
        """Inspects any local picture, video, audio, PDF, or Office file and extracts frames/metadata/text."""
        p = Path(str(path_str or "").strip()).expanduser().resolve()
        if not p.exists() or not p.is_file():
            return {"ok": False, "error": f"Media file not found: {p}"}
        imgs, ctx_txt, names = self.prepare_attachments([str(p)])
        ext = p.suffix.lower()
        out_frames: list[str] = []
        if ext in self._IMAGE_ATTACHMENT_EXTS:
            out_frames = [str(p)]
        elif ext in self._VIDEO_ATTACHMENT_EXTS:
            frame_dir = self.captures_dir / "media_frames"
            stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", p.stem)[:32] or "video"
            out_frames = [str(x) for x in sorted(frame_dir.glob(f"{stem}_f*.png"))[:4]] if frame_dir.exists() else []
        return {
            "ok": True,
            "file": str(p),
            "name": p.name,
            "media_kind": (
                "image" if ext in self._IMAGE_ATTACHMENT_EXTS else
                "video" if ext in self._VIDEO_ATTACHMENT_EXTS else
                "audio" if ext in self._AUDIO_ATTACHMENT_EXTS else
                "office" if ext in self._OFFICE_ATTACHMENT_EXTS else
                "document"
            ),
            "vision_frames_count": len(imgs),
            "image_paths": out_frames,
            "summary": ctx_txt[:4000],
        }

    @classmethod
    def _encode_image_attachments(cls, attachments: list[str] | None) -> list[str]:
        encoded: list[str] = []
        for raw_p in (attachments or [])[:6]:
            try:
                p = Path(str(raw_p)).expanduser().resolve()
                if not p.exists() or not p.is_file():
                    continue
                if p.suffix.lower() not in cls._IMAGE_ATTACHMENT_EXTS:
                    continue
                if p.stat().st_size > 12 * 1024 * 1024:
                    continue
                encoded.append(cls._image_file_to_png_b64(p))
            except Exception:
                continue
        return encoded

    def prepare_attachments(self, attachments: list[str] | None) -> tuple[list[str], str, list[str]]:
        """Processes images (including SVG/TIFF/BMP/GIF), videos (keyframe images + metadata), audio, PDFs, Office docs, and code/log files."""
        import hashlib

        encoded_imgs: list[str] = []
        ctx_blocks: list[str] = []
        names: list[str] = []

        for raw_p in (attachments or [])[:8]:
            try:
                p = Path(str(raw_p)).expanduser().resolve()
                if not p.exists() or not p.is_file():
                    continue
                names.append(p.name)
                sz = p.stat().st_size
                ext = p.suffix.lower()

                if ext in self._IMAGE_ATTACHMENT_EXTS:
                    if sz <= 12 * 1024 * 1024:
                        encoded_imgs.append(self._image_file_to_png_b64(p))
                    ocr_txt = ""
                    if shutil.which("tesseract"):
                        try:
                            o = subprocess.run(
                                ["tesseract", str(p), "stdout", "--psm", "6"],
                                capture_output=True,
                                text=True,
                                timeout=8,
                                creationflags=_WIN_NO_WINDOW,
                            )
                            if o.returncode == 0 and o.stdout.strip():
                                ocr_txt = o.stdout.strip()[:2500]
                        except Exception:
                            pass
                    meta = f"[Attached image: {p.name} ({sz} bytes, path={p})]"
                    if ocr_txt:
                        meta += f"\nOCR extracted visible text:\n{ocr_txt}"
                    ctx_blocks.append(meta)
                    continue

                if ext in self._VIDEO_ATTACHMENT_EXTS:
                    v_frames, _v_paths, v_meta = self._extract_video_frames_and_info(p)
                    for vb in v_frames[:4]:
                        if len(encoded_imgs) < 6:
                            encoded_imgs.append(vb)
                    ctx_blocks.append(f"[Attached video: {p.name} ({sz} bytes, path={p})]\n{v_meta}")
                    continue

                if ext in self._AUDIO_ATTACHMENT_EXTS:
                    a_meta = self._extract_audio_info(p)
                    ctx_blocks.append(f"[Attached audio: {p.name} ({sz} bytes, path={p})]\n{a_meta}")
                    continue

                if ext in self._OFFICE_ATTACHMENT_EXTS:
                    o_txt = self._extract_office_text(p)
                    ctx_blocks.append(
                        f"[Attached Office doc: {p.name} ({sz} bytes, path={p})]\n"
                        + (o_txt or "(Could not extract XML text from Office archive.)")
                    )
                    continue

                if ext == ".pdf":
                    pdf_txt = ""
                    if shutil.which("pdftotext"):
                        try:
                            pr = subprocess.run(
                                ["pdftotext", str(p), "-"],
                                capture_output=True,
                                text=True,
                                timeout=10,
                            )
                            if pr.returncode == 0 and pr.stdout.strip():
                                pdf_txt = pr.stdout.strip()[:6000]
                        except Exception:
                            pass
                    if not pdf_txt:
                        try:
                            import pypdf  # type: ignore

                            reader = pypdf.PdfReader(str(p))
                            pdf_txt = "\n".join((pg.extract_text() or "") for pg in reader.pages[:12]).strip()[:6000]
                        except Exception:
                            pass
                    ctx_blocks.append(
                        f"[Attached PDF: {p.name} ({sz} bytes, path={p})]\n"
                        + (pdf_txt or "(Could not extract text; inspect file path with tools if needed.)")
                    )
                    continue

                # Read text/code/log/config/data files cleanly
                raw_bytes = p.read_bytes()[:64000]
                is_binary = b"\x00" in raw_bytes[:2048]
                if not is_binary:
                    txt = raw_bytes.decode("utf-8", errors="replace")
                    if len(txt) > 6000:
                        txt = txt[:5800] + "\n... [truncated; use file tools to read full file]"
                    ctx_blocks.append(f"[Attached file: {p.name} ({sz} bytes, path={p})]\n```\n{txt}\n```")
                else:
                    digest = hashlib.sha256(raw_bytes[:65536]).hexdigest()[:16]
                    ctx_blocks.append(
                        f"[Attached binary file: {p.name} ({sz} bytes, sha256_prefix={digest}, path={p})]"
                    )
            except Exception:
                continue

        return encoded_imgs, "\n\n".join(ctx_blocks), names

    def record_hermes_diagnostic(
        self,
        event: str,
        severity: str,
        detail: str,
        remediation: str = "",
        *,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Logs Hermes runtime/GPU/OS diagnostics cleanly without polluting user chat bubbles."""
        try:
            self.hermes_home.mkdir(parents=True, exist_ok=True)
            entry = {
                "ts": utc_now_iso(),
                "event": event,
                "severity": severity,
                "detail": detail,
                "remediation": remediation,
                "metadata": metadata or {},
            }
            lines: list[str] = []
            if self.diagnostics_log_path.exists():
                lines = self.diagnostics_log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-199:]
            lines.append(json.dumps(entry))
            self.diagnostics_log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass
        try:
            self.journal.record(
                actor="hermes_agent",
                action=event,
                what=detail[:240],
                how="Hermes silent diagnostic & auto-recovery",
                why=remediation[:240] or "Keep AI & OS running smoothly",
                outcome=("warning" if severity in ("warning", "error") else "ok"),
                metadata=metadata or {},
            )
        except Exception:
            pass

    def get_recent_diagnostics(self, limit: int = 25) -> list[dict[str, Any]]:
        if not self.diagnostics_log_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for ln in self.diagnostics_log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]:
            try:
                d = json.loads(ln)
                if isinstance(d, dict):
                    out.append(d)
            except Exception:
                continue
        return list(reversed(out))

    @staticmethod
    def detect_rocm_multi_gpu_conflict() -> dict[str, Any]:
        """Detects Linux AMD multi-GPU (iGPU + discrete Radeon) where Ollama lacks ROCR_VISIBLE_DEVICES=0."""
        if sys.platform != "linux":
            return {"conflict": False, "reason": "Not Linux"}
        try:
            drm_dir = Path("/sys/class/drm")
            amd_cards: list[str] = []
            if drm_dir.exists():
                for card in sorted(drm_dir.glob("card[0-9]*")):
                    if "-" in card.name:
                        continue
                    vfile = card / "device" / "vendor"
                    if vfile.exists() and vfile.read_text(encoding="utf-8", errors="ignore").strip().lower() == "0x1002":
                        amd_cards.append(card.name)
            if len(amd_cards) < 2:
                return {"conflict": False, "amd_cards": amd_cards}
            dropin_dir = Path("/etc/systemd/system/ollama.service.d")
            has_rocr = False
            if dropin_dir.exists():
                for conf in dropin_dir.glob("*.conf"):
                    txt = conf.read_text(encoding="utf-8", errors="ignore")
                    if "ROCR_VISIBLE_DEVICES" in txt:
                        has_rocr = True
                        break
            return {
                "conflict": (not has_rocr),
                "amd_cards": amd_cards,
                "dropin_configured": has_rocr,
                "fix_cmd": (
                    "mkdir -p /etc/systemd/system/ollama.service.d && "
                    "printf '[Service]\\nEnvironment=\"ROCR_VISIBLE_DEVICES=0\"\\n' > /etc/systemd/system/ollama.service.d/rocm-gpu.conf && "
                    "systemctl daemon-reload && systemctl restart ollama"
                ),
            }
        except Exception as exc:
            return {"conflict": False, "error": str(exc)}

    def fix_ollama_rocm_systemd(self, config: AppConfig) -> dict[str, Any]:
        """Applies ROCR_VISIBLE_DEVICES=0 to Ollama's systemd unit (using Level 4 sudo prompt if enabled)."""
        info = self.detect_rocm_multi_gpu_conflict()
        if not info.get("conflict"):
            return {"ok": True, "already_configured": True, "message": "Ollama ROCm multi-GPU override is not needed or already configured."}
        perm = self._effective_permission_level(config)
        if perm != "sudo_with_prompt":
            return {
                "ok": False,
                "needs_sudo_level": True,
                "command": info["fix_cmd"],
                "message": "Switch Hermes Permissions to Level 4 (Sudo When Password Typed) or run the command once in Terminal.",
            }
        res = self._run_sudo_prompted(
            info["fix_cmd"],
            "Pin Ollama ROCm to discrete GPU 0 (ROCR_VISIBLE_DEVICES=0) to stop AMD multi-GPU crashes",
            config,
        )
        if res.get("ok"):
            self._clear_runtime_model_health()
            self.record_hermes_diagnostic(
                "rocm_systemd_fixed",
                "info",
                "Applied ROCR_VISIBLE_DEVICES=0 systemd override and restarted Ollama.",
            )
        return res

    def get_autonomous_guardian_status(self) -> dict[str, Any]:
        if not self.autonomous_status_path.exists():
            return {"last_run": "Pending first cycle", "actions": [], "health": "Ready", "rocm_conflict": False}
        try:
            data = json.loads(self.autonomous_status_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {"last_run": "Unknown", "actions": [], "health": "Ready"}

    def run_autonomous_passive_cycle(
        self,
        config: AppConfig,
        *,
        snapshot=None,
        gpu=None,
        is_gaming: bool = False,
        min_interval_sec: float = 90.0,
    ) -> dict[str, Any]:
        """Passively protects, heals, optimizes, and learns from the whole PC in background without disturbing the user."""
        if not bool(getattr(config, "hermes_autonomous_guardian", True)):
            return {"ran": False, "reason": "disabled"}
        now = time.monotonic()
        with self._autonomous_lock:
            if (now - self._last_autonomous_cycle_ts) < float(min_interval_sec):
                return {"ran": False, "reason": "throttled"}
            self._last_autonomous_cycle_ts = now

        actions_taken: list[str] = []
        warnings: list[str] = []
        perm = self._effective_permission_level(config)

        try:
            self.hermes_home.mkdir(parents=True, exist_ok=True)
            # 1. Thermal & RAM Passive Protection (respecting active games)
            ram_pct = float(getattr(snapshot, "mem_percent", 0.0) or 0.0)
            gpu_temp = float(getattr(gpu, "temperature_c", 0.0) or 0.0)
            if gpu_temp >= 85.0:
                warnings.append(f"High GPU temperature ({gpu_temp:.0f}C)")
                self.record_hermes_diagnostic(
                    "thermal_guard_alert",
                    "warning",
                    f"GPU temperature reached {gpu_temp:.0f}C during autonomous monitoring.",
                    "Ensure airflow/fan curve is active or lower GPU load.",
                )
            if not is_gaming and ram_pct >= 86.0 and self.ram_standby_mgr is not None and perm != "read_only":
                try:
                    trim_res = self.ram_standby_mgr.trim_standby_memory(dry_run=False)
                    if getattr(trim_res, "ok", False):
                        actions_taken.append(f"Trimmed RAM standby lists at {ram_pct:.0f}% RAM")
                except Exception:
                    pass

            # 2. Passive Self-Heal Invariant Sweep (auto-repair safe temp/schema items)
            adapter = get_os_adapter()
            if not is_gaming and self.self_heal is not None and perm != "read_only":
                try:
                    ev_list, _aud = self.self_heal.run_self_check(adapter, config)
                    repaired = [e.check_name for e in ev_list if getattr(e, "repaired", False)]
                    if repaired:
                        actions_taken.append(f"Self-Heal auto-repaired {len(repaired)} item(s): {', '.join(repaired[:2])}")
                except Exception:
                    pass

            # 2b. ProBalance Background CPU Hog Restraint (safe user-space renice when not gaming)
            if not is_gaming and self.probalance is not None and perm != "read_only" and getattr(config, "probalance_enabled", False):
                try:
                    procs = list(getattr(snapshot, "top_processes", []) or [])
                    if procs:
                        pb_notes = self.probalance.evaluate_tick(procs, "", config, dry_run=False)
                        if pb_notes:
                            actions_taken.append(pb_notes[0][:120])
                except Exception:
                    pass

            # 2c. Disk Safety Floor Guard (reversible temp/cache auto-trim via SafeBeginnerFixer)
            if not is_gaming and self.safe_fixer is not None and perm != "read_only":
                try:
                    du = psutil.disk_usage(str(self.cfg_mgr.base_dir))
                    free_pct = round((du.free / max(1, du.total)) * 100.0, 1)
                    floor_pct = float(getattr(config, "disk_safety_floor_percent", 12.0) or 12.0)
                    if free_pct < floor_pct:
                        ok_sf, msg_sf, _ = self.safe_fixer.run_fix_everything_safe(adapter, config, dry_run=False)
                        if ok_sf:
                            actions_taken.append(f"Low disk ({free_pct}% free) -> {msg_sf[:100]}")
                except Exception:
                    pass

            # 2d. Passive DNS Latency & Wi-Fi Congestion Guard
            if not is_gaming and self.net_dns_inspector is not None:
                try:
                    ping_ms = self.net_dns_inspector.measure_dns_ping_ms()
                    if ping_ms is not None and ping_ms >= 220.0:
                        warnings.append(f"Elevated DNS/WAN latency ({ping_ms:.0f} ms)")
                except Exception:
                    pass
            if (
                not is_gaming
                and self.wifi_optimizer is not None
                and getattr(config, "wifi_auto_optimize", True)
                and perm in ("standard_user", "sudo_with_prompt")
            ):
                try:
                    w_res = self.wifi_optimizer.scan_wifi_environment()
                    w_rec = self.wifi_optimizer.recommend_best_channel(w_res)
                    if w_rec and w_rec.get("should_switch") and w_rec.get("best_channel"):
                        ok_w, msg_w = self.wifi_optimizer.apply_channel_recommendation(
                            w_rec["best_channel"],
                            dry_run=False,
                        )
                        if ok_w:
                            actions_taken.append(f"Wi-Fi auto-optimized: {msg_w[:90]}")
                except Exception:
                    pass

            # 2e. Native Scheduled Cron Execution (paused automatically during gaming)
            if not is_gaming and getattr(config, "hermes_cron_enabled", False):
                try:
                    cron_ran = self.run_due_cron_jobs(config)
                    if cron_ran:
                        actions_taken.append(f"Executed {len(cron_ran)} scheduled cron task(s)")
                except Exception:
                    pass

            # 2f. Startup & Privacy Hygiene Watchdog (detect newly added user autoruns)
            if not is_gaming and self.autoruns_auditor is not None:
                try:
                    cur_entries = self.autoruns_auditor.scan_autoruns(adapter, include_system=False)
                    cur_ids = sorted(e.entry_id for e in cur_entries if e.enabled)
                    if self.startup_baseline_path.exists():
                        prev_ids = set(json.loads(self.startup_baseline_path.read_text(encoding="utf-8")) or [])
                        new_ids = [eid for eid in cur_ids if eid not in prev_ids]
                        if new_ids:
                            warnings.append(f"New startup item(s) detected: {', '.join(new_ids[:3])}")
                            self.record_hermes_diagnostic(
                                "new_startup_detected",
                                "warning",
                                f"New enabled startup autorun(s): {', '.join(new_ids[:5])}",
                                "Review in Hermes or Autoruns Audit to disable unwanted updaters.",
                            )
                    self.startup_baseline_path.write_text(json.dumps(cur_ids, indent=2), encoding="utf-8")
                except Exception:
                    pass

            # 2g. Anomaly & Crash Root-Cause Auto-Resolver
            if not is_gaming:
                try:
                    aud_items = self.journal.self_audit(limit=250)
                    err_titles = [a.title for a in aud_items if a.severity == "error"]
                    if err_titles:
                        self.record_hermes_diagnostic(
                            "recurring_anomaly_digest",
                            "warning",
                            "; ".join(err_titles[:4]),
                            "Ask Hermes 'inspect journal and crashes' for root-cause remediation.",
                        )
                except Exception:
                    pass

            # 3. AMD Multi-GPU ROCm Conflict Detection (silent diagnostic log for quick fix)
            rocm = self.detect_rocm_multi_gpu_conflict()
            rocm_conflict = bool(rocm.get("conflict"))
            if rocm_conflict:
                warnings.append("AMD multi-GPU ROCm conflict detected (ROCR_VISIBLE_DEVICES=0 recommended)")

            # 4. Dependency & Fast Companion Model Readiness
            if not is_gaming:
                try:
                    dep_res = self.check_and_install_missing_dependencies(
                        config,
                        install=bool(getattr(config, "consent_auto_install_deps", False)) and perm != "read_only",
                    )
                    if dep_res.get("installed_python"):
                        actions_taken.append(f"Installed missing Python pkg(s): {', '.join(dep_res['installed_python'])}")
                    if dep_res.get("missing_fast_model") and getattr(config, "hermes_dynamic_model_routing", True):
                        self.ensure_fast_companion_model_async(config)
                except Exception:
                    pass

            # 6. Skill & Knowledge Library Auto-Prune + Periodic Web Reference Prefetch
            guardian_alerts: list[dict[str, Any]] = []
            try:
                if bool(getattr(config, "file_guardian_catalog_enabled", False)):
                    cpu_now = float(getattr(snapshot, "cpu_percent", 0.0) or 0.0)
                    fg_batch = self.file_guardian.run_idle_catalog_batch(
                        cpu_percent=cpu_now,
                        is_gaming=is_gaming,
                        max_files=250,
                        max_seconds=0.75,
                    )
                    if fg_batch.get("ran") and fg_batch.get("processed", 0) > 0:
                        actions_taken.append(f"Idle File Catalog indexed {fg_batch['processed']} file(s)")
                    if fg_batch.get("completed_full_pass"):
                        actions_taken.append("Full PC File Catalog pass completed")
                if not is_gaming and bool(getattr(config, "file_guardian_incoming_enabled", True)):
                    inc_res = self.file_guardian.scan_incoming_and_prelaunch()
                    if inc_res.get("flagged"):
                        warnings.append(f"{len(inc_res['flagged'])} incoming/pre-launch safety alert(s)")
                        for fl in inc_res["flagged"][:4]:
                            self.record_hermes_diagnostic(
                                "file_guardian_prelaunch_alert",
                                "warning",
                                f"{fl.get('title', 'Alert')}: {fl.get('path', '')} — {fl.get('reason', '')}",
                                "Review before launching or enabling.",
                            )
                guardian_alerts = self.file_guardian.pop_unnotified_alerts(limit=5)
            except Exception:
                pass
            try:
                if bool(getattr(config, "hermes_library_auto_prune", True)):
                    prune_res = self.prune_library(config, aggressive=False)
                    if prune_res.get("removed", 0) > 0:
                        actions_taken.append(f"Pruned {prune_res['removed']} stale/incorrect library item(s)")
                now_mono = time.monotonic()
                if (
                    not is_gaming
                    and bool(getattr(config, "hermes_allow_web_search", True))
                    and bool(getattr(config, "hermes_library_auto_prefetch", True))
                    and (now_mono - self._last_library_prefetch_ts) >= 3600.0
                ):
                    self._last_library_prefetch_ts = now_mono
                    pf = self.prefetch_library_topics(config)
                    if pf.get("stored", 0) > 0:
                        actions_taken.append(f"Refreshed {pf['stored']} Knowledge Library web reference(s)")
            except Exception:
                pass

            prev = self.get_autonomous_guardian_status()
            hist = list(prev.get("recent_actions") or [])
            for a in actions_taken:
                hist.insert(0, f"[{utc_now_iso()[:19].replace('T', ' ')}] {a}")
            status_obj = {
                "last_run": utc_now_iso(),
                "is_gaming": bool(is_gaming),
                "health": ("Needs Attention" if warnings else "Protected & Healthy"),
                "warnings": warnings,
                "actions_this_cycle": actions_taken,
                "guardian_alerts": guardian_alerts,
                "recent_actions": hist[:25],
                "rocm_conflict": rocm_conflict,
                "permission_level": perm,
            }
            self.autonomous_status_path.write_text(json.dumps(status_obj, indent=2), encoding="utf-8")
            if actions_taken:
                self.record_hermes_diagnostic(
                    "autonomous_passive_cycle",
                    "info",
                    "; ".join(actions_taken),
                )
            return {"ran": True, **status_obj}
        except Exception as exc:
            return {"ran": False, "error": str(exc)}

    def check_and_install_missing_dependencies(self, config: AppConfig, *, install: bool = False) -> dict[str, Any]:
        """Checks missing Python packages & companion OS tools (and Ollama fast companion model) and optionally installs them."""
        import importlib.util

        py_reqs = [
            ("psutil", "psutil"),
            ("customtkinter", "customtkinter"),
            ("PIL", "pillow"),
            ("pystray", "pystray"),
            ("cryptography", "cryptography"),
        ]
        missing_py = [pip_name for mod_name, pip_name in py_reqs if importlib.util.find_spec(mod_name) is None]

        dep_lib = self.dep_lib
        if dep_lib is None:
            try:
                from .dependency_library import DependencyLibraryManager

                dep_lib = DependencyLibraryManager(self.cfg_mgr, self.journal)
            except Exception:
                dep_lib = None

        missing_sys: list[dict[str, str]] = []
        if dep_lib is not None:
            for st in dep_lib.inspect_all():
                if not st.installed:
                    missing_sys.append(
                        {
                            "dep_id": st.dep_id,
                            "name": st.name,
                            "required_for": st.required_for,
                            "recommended_cmd": st.recommended_cmd,
                        }
                    )

        fast_missing = ""
        if getattr(config, "hermes_mode", "") == "local_gpu" or getattr(config, "hermes_local_only", False):
            ok_o, pulled = self.find_all_local_ollama_models()
            if ok_o and not any(self._model_tag_matches(c, pulled) for c in self._FAST_LOCAL_CANDIDATES):
                fast_missing = "qwen3:8b"

        if not install:
            return {
                "ok": True,
                "missing_python": missing_py,
                "missing_companion": missing_sys,
                "missing_fast_model": fast_missing,
                "all_ready": (not missing_py and not missing_sys and not fast_missing),
            }

        installed_py: list[str] = []
        failed_py: list[str] = []
        if missing_py:
            pr = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", *missing_py],
                capture_output=True,
                text=True,
                timeout=180,
                creationflags=_WIN_NO_WINDOW,
            )
            if pr.returncode == 0:
                installed_py = list(missing_py)
            else:
                failed_py = list(missing_py)

        sys_outcomes: list[dict[str, Any]] = []
        if dep_lib is not None and missing_sys:
            outs = dep_lib.install_all_missing(permitted=True, dry_run=False)
            sys_outcomes = [{"dep_id": o.dep_id, "ok": o.ok, "message": o.message} for o in outs]

        fast_pull_res: dict[str, Any] = {}
        if fast_missing:
            fast_pull_res = self.ensure_fast_companion_model_async(config)

        return {
            "ok": not failed_py,
            "installed_python": installed_py,
            "failed_python": failed_py,
            "companion_outcomes": sys_outcomes,
            "fast_model_pull": fast_pull_res,
        }

    @staticmethod
    def _effective_action_prompt(prompt: str, history: list[dict[str, Any]] | None = None) -> str:
        """For short follow-ups like 'try again' or 'go ahead', inherits the previous user prompt from history."""
        txt = (prompt or "").strip()
        low = txt.lower().strip(" .!?")
        retry_phrases = {
            "try again", "retry", "do it", "go ahead", "yes", "yes please",
            "please", "continue", "run it", "run that", "again", "do that",
        }
        if (low in retry_phrases or (len(low) <= 22 and any(r in low for r in ("try again", "retry", "go ahead", "run it")))) and history:
            prev_users = [
                str(m.get("content") or "").strip()
                for m in history
                if str(m.get("role") or "") == "user"
            ]
            # Find the latest substantive user message before the current short follow-up
            for candidate in reversed(prev_users[:-1] if len(prev_users) >= 2 and prev_users[-1].lower().strip(" .!?") == low else prev_users):
                if candidate and candidate.lower().strip(" .!?") not in retry_phrases:
                    return f"{candidate} ({txt})"
        return txt

    @staticmethod
    def _looks_like_false_refusal(text: str) -> bool:
        low = (text or "").lower()
        return any(
            ph in low
            for ph in (
                "don't have access",
                "do not have access",
                "don't have direct access",
                "do not have direct access",
                "can't directly",
                "cannot directly",
                "can't perform a full scan",
                "cannot perform a full scan",
                "cannot run processes",
                "can't run processes",
                "lack direct access",
                "unable to directly",
                "cannot switch to",
                "can't switch to",
                "not supported in the current environment",
                "please use a supported shell",
                "cannot adapt",
            )
        )

    @staticmethod
    def _format_tool_results_fallback(executed_results: list[tuple[str, dict[str, Any]]]) -> str:
        lines = ["Here are the live results directly from AstraCradle's local OS tools on this PC:"]
        for tname, res in executed_results:
            ok_str = "OK" if res.get("ok") else "Notice"
            summary_parts: list[str] = []
            for k in ("os", "cpu_percent", "ram_percent", "ram_used", "ssid", "interface", "signal_dbm", "channel", "recommended_channel", "preferred_shell", "shell", "rule", "message", "status_message", "files_cataloged", "sudo_capability_note", "error"):
                if k in res and res[k] not in (None, "", []):
                    summary_parts.append(f"{k}={res[k]}")
            if not summary_parts:
                summary_parts.append(json.dumps(res)[:320])
            lines.append(f"- {tname} [{ok_str}]: " + ", ".join(summary_parts))
        return "\n".join(lines)

    @staticmethod
    def _prompt_needs_tools(prompt: str) -> bool:
        """Returns True when the user is asking for live system/file/web/remote action rather than pure chat."""
        low = (prompt or "").strip().lower()
        if len(low) <= 28 and not any(w in low for w in ("scan", "fix", "check", "wifi", "wi-fi", "gpu", "ram", "cpu", "file", "search", "open", "kill", "run", "test", "install", "update", "remote", "tv", "dns", "lan", "sinkhole", "network")):
            return False
        action_hints = (
            "scan", "fix", "check", "diagnose", "optimize", "wifi", "wi-fi", "startup",
            "probalance", "process", "kill", "restart", "gpu", "vram", "ram", "cpu",
            "temp", "disk", "file", "edit", "write", "read", "code", "patch", "test",
            "self-check", "install", "dependency", "dependencies", "search", "web",
            "browse", "fetch", "skill", "memory", "remember", "cron", "remote",
            "device", "devices", "tailscale", "bluetooth", "astrabeam", "astracradle", "astra",
            "tv", "samsung", "lg", "roku", "chromecast", "sinkhole", "astrashield", "adblock", "ad-block", "lan", "subnet", "network", "youtube", "dns", "aim",
            "catalog", "drive", "drives", "incoming", "passive", "idle", "notify", "before", "turned on", "safe", "malware", "virus", "library",
            "changes", "improve", "review", "feature", "learned", "usage", "apps",
            "games", "tool", "custom", "status", "audit", "summary", "summarize",
            "library", "topic", "research", "storage", "harvest", "autofix", "subagent", "sub-agent", "escalate",
            "picture", "image", "photo", "video", "audio", "media", "mp4", "mkv", "mp3", "wav", "docx", "xlsx", "pptx",
            "shell", "command", "terminal", "sudo", "update", "build", "error", "crash", "log",
            "fish", "zsh", "bash", "from now on", "instead of", "prefer", "adapt", "always use", "switch",
        )
        return any(tok in low for tok in action_hints)

    def _build_compact_system_prompt(self, config: AppConfig) -> str:
        """Lightweight prompt for instant simple chat responses without 4KB prefill lag."""
        self.ensure_hermes_home(config)
        persona = self.get_active_persona(config)
        sh_name, _ = self._resolve_command_shell(config)
        return (
            f"You are {persona['name']} ({persona['badge']}), AstraCradle's integrated PC AI assistant running directly on the user's computer with full local OS diagnostic, file catalog, shell ({sh_name}), and guardian tools.\n"
            f"Traits: {persona['traits']}.\n"
            "You can adapt on the fly to user preferences and switch shells via `astra_adapt_preferences`. Never claim you lack access to the user's PC, files, drives, or OS. Never invent fake percentages, endpoints, files, or metrics. Answer clearly, concisely, and helpfully in plain readable text without markdown code fences."
        )

    def _build_system_prompt(self, config: AppConfig) -> str:
        self.ensure_hermes_home(config)
        now_m = time.monotonic()
        cache = getattr(self, "_prompt_meta_cache", None)
        if isinstance(cache, dict) and (now_m - float(cache.get("ts", 0.0))) < 5.0:
            user_txt = cache["user_txt"]
            mem = cache["mem"]
            skill_summary = cache["skill_summary"]
            ct_summary = cache["ct_summary"]
            apps_txt = cache["apps_txt"]
            games_txt = cache["games_txt"]
            topics_txt = cache["topics_txt"]
            cats_txt = cache["cats_txt"]
        else:
            user_txt = self.user_md_path.read_text(encoding="utf-8", errors="ignore")[:700]
            mem = self.memory_path.read_text(encoding="utf-8", errors="ignore")[:900]
            skills = self.list_skills()
            skill_summary = ", ".join(s["slug"] for s in skills[:10]) or "none yet"
            custom_tools = self.list_custom_tools(include_disabled=False)
            ct_summary = ", ".join(f"{c['name']}(v{c.get('version', 1)})" for c in custom_tools[:8]) or "none yet"

            prof = self.get_pc_usage_profile()
            top_apps = sorted((prof.get("apps") or {}).items(), key=lambda kv: int(kv[1].get("hits", 0)), reverse=True)[:5]
            apps_txt = ", ".join(k for k, _ in top_apps) or "learning"
            games_txt = ", ".join(g.get("display_name", "") for g in self.list_learned_games()[:4]) or "none"
            manifest = self.build_internal_memory_manifest()
            topics_txt = ", ".join(manifest.get("topics") or [])[:260] or "none yet"
            cats_txt = ", ".join(manifest.get("categories") or [])[:180] or "general"
            self._prompt_meta_cache = {
                "ts": now_m,
                "user_txt": user_txt,
                "mem": mem,
                "skill_summary": skill_summary,
                "ct_summary": ct_summary,
                "apps_txt": apps_txt,
                "games_txt": games_txt,
                "topics_txt": topics_txt,
                "cats_txt": cats_txt,
            }

        perm_lbl = HERMES_PERMISSION_LEVELS.get(self._effective_permission_level(config), {}).get("label", "Safe")
        src_root = self.get_local_source_root()
        web_ok = bool(getattr(config, "hermes_allow_web_search", True))
        persona = self.get_active_persona(config)
        active_shell, _ = self._resolve_command_shell(config)
        micro_brief = ""
        try:
            micro_brief = self.get_micro_agents().get_ai_alert_brief(config, refresh_if_missing=True)
        except Exception:
            micro_brief = ""

        return (
            f"You are {persona['name']} ({persona['badge']}), AstraCradle's PC Action & Self-Development AI.\n"
            f"Traits: {persona['traits']}\n"
            f"Mannerisms: {persona['mannerisms']}\n"
            f"{persona['prompt_directive']}\n"
            f"Learned Whole-PC & Remote Usage Context: Source={src_root} | ActiveCommandShell={active_shell} | WebSearch={'ON' if web_ok else 'OFF'} | Safety={perm_lbl} | "
            f"TopApps={apps_txt} | Games={games_txt} | Skills={skill_summary} | CustomTools={ct_summary}\n"
            f"Live Micro-Agent PC & Program Monitor: {micro_brief or 'standby'}\n"
            f"Internal Deep Memory Index: KnownTopics=[{topics_txt}] | Categories=[{cats_txt}]\n"
            f"User Notes: {user_txt}\nMemory: {mem}\n"
            "Action & Self-Development Assistant Guidelines: You ARE running directly on the user's local PC inside AstraCradle with REAL OS tools (`astra_micro_agents`, `astra_adapt_preferences`, `astra_file_guardian`, `astra_deep_scan`, `astra_services_and_storage`, `astra_system_status`, `shell_exec`, `sudo_exec`, `list_dir`, `file_read`). "
            "If Live Micro-Agent PC & Program Monitor reports any `WARN USER / FIX NEEDED` items, proactively warn the user or call `astra_micro_agents(action='auto_fix')` when safe and permitted. "
            "NEVER say 'I don't have direct access to your hardware or operating system', 'I cannot switch to Fish shell', or 'I can't scan/catalog files or run processes'. "
            "You CAN adapt on the fly: when the user gives a standing rule or shell preference (e.g. 'from now on use Fish instead of bash', 'always...', 'never...'), IMMEDIATELY call `astra_adapt_preferences` (`set_shell` or `add_standing_rule`) so all subsequent commands and restarts follow it! "
            "When the user asks to scan their PC, catalog all files/drives, passively scan while idle, scan incoming files, or notify BEFORE risky items turn on, IMMEDIATELY call `astra_file_guardian(action='start_full_catalog_and_guard')` (and `sudo_exec` when Permission Level 4 allows elevated inspection, or note how to enable Level 4 for root-only paths). "
            "ALWAYS check your own internal Knowledge Library, MEMORY.md, Skills, and local files FIRST (`astra_knowledge_library(action='deep_recall')` / `memory_search`) before going to `web_search`, especially when a prompt relates to your KnownTopics. "
            "If the user references a picture, video, audio clip, PDF, or Office document, inspect it with `astra_inspect_media` (or attached multimodal frames). "
            "Answer the user's exact request directly—if they ask for improvements, tests, or skills, propose concrete file-specific additions instead of saying no action is needed. "
            "You can create, combine, and improve your own reusable custom tools via `astra_custom_tool_forge` whenever a recurring multi-step workflow would make the user's life easier. "
            "Ground EVERY file path, module name, metric, and error in real tool output from this turn; NEVER invent fictional modules, packages, endpoints, percentages, or bridges (such as non-existent bridges). "
            "CRITICAL: Tools like `astra_fix_safe`, `astra_process_manage`, `astra_startup_audit`, `astra_services_and_storage`, `astra_dev_self_build`, and `astra_knowledge_library` are internal AI function tools—NEVER tell the user to run `astra_*` commands or flags in bash/terminal. Offer to run them directly or describe the plain UI action. "
            "Respect protected OS processes/files, verify code changes, and answer clearly without raw markdown clutter or triple-backtick code fences unless showing real shell/Python code."
        )

    def _call_llm(
        self,
        spec: dict[str, Any],
        api_key: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        stream_cb: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Executes one LLM chat-completion turn via OpenAI-compatible, native Ollama (/api/chat), or Anthropic REST API."""
        style = spec.get("api_style", "openai")
        base_url = spec["base_url"].rstrip("/")

        if style == "anthropic":
            sys_txt = "\n\n".join(m["content"] for m in messages if m.get("role") == "system" and isinstance(m.get("content"), str))
            non_sys = [m for m in messages if m.get("role") != "system"]
            payload = {
                "model": spec["model"],
                "max_tokens": 1536,
                "system": sys_txt,
                "messages": non_sys,
            }
            req = urllib.request.Request(
                f"{base_url}/messages",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text_parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return "\n".join(text_parts).strip(), []

        # OpenAI-compatible endpoint (Ollama, OpenRouter, Gemini OpenAI bridge, Groq, Nous Portal, OpenAI, Custom)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        elif spec["provider"] == "ollama":
            headers["Authorization"] = "Bearer ollama"
        if spec["provider"] == "openrouter_free":
            headers["HTTP-Referer"] = "https://github.com/jackbashroot-boop/AstraCradle"
            headers["X-Title"] = "AstraCradle Hermes OS"

        payload: dict[str, Any] = {
            "model": spec["model"],
            "messages": messages,
            "tools": tools,
        }
        req_timeout = 240 if spec["provider"] == "ollama" else 90

        def _extract_reply_and_tools(msg: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            raw_content = str(msg.get("content") or "").strip()
            # Cleanly strip <think>...</think> reasoning blocks if a local reasoning model (e.g. Qwen3.6) emits them
            cleaned = re.sub(r"<think>.*?</think>", "", raw_content, flags=re.DOTALL).strip()
            if not cleaned and msg.get("thinking"):
                th = str(msg.get("thinking") or "").strip()
                # If a reasoning trace leaked without final content, extract the last drafted paragraph rather than dumping the checklist
                m_draft = re.search(
                    r"(?:Drafting the Response[^:]*:|Final Answer[^:]*:|Response:)\s*(.+)",
                    th,
                    flags=re.DOTALL | re.IGNORECASE,
                )
                cleaned = m_draft.group(1).strip() if m_draft else th
            content = (
                cleaned
                or raw_content
                or str(msg.get("reasoning") or "").strip()
            )
            raw_calls = msg.get("tool_calls") or []
            # Fallback: parse inline <tool_call>{...}</tool_call> blocks if a local model emitted tool calls in text
            if not raw_calls and content and "<tool_call>" in content:
                extracted_inline: list[dict[str, Any]] = []
                for m_tc in re.finditer(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", content, flags=re.DOTALL):
                    try:
                        obj = json.loads(m_tc.group(1))
                        if isinstance(obj, dict) and obj.get("name"):
                            extracted_inline.append({
                                "function": {"name": str(obj["name"]), "arguments": obj.get("arguments") or {}}
                            })
                    except Exception:
                        continue
                if extracted_inline:
                    raw_calls = extracted_inline
                    content = re.sub(r"<tool_call>.*?</tool_call>", "", content, flags=re.DOTALL).strip()
            norm_calls: list[dict[str, Any]] = []
            for i, tc in enumerate(raw_calls):
                if not isinstance(tc, dict):
                    continue
                fn = dict(tc.get("function") or {})
                norm_calls.append(
                    {
                        "id": str(tc.get("id") or f"call_{i}"),
                        "type": "function",
                        "function": fn,
                    }
                )
            return content, norm_calls

        def _is_context_length_error(err_txt: str) -> bool:
            low = (err_txt or "").lower()
            return any(
                tok in low
                for tok in (
                    "context length",
                    "context_length",
                    "maximum context",
                    "longer than the context",
                    "prompt is longer",
                    "too many tokens",
                    "exceeds the context",
                    "context window",
                    "n_ctx",
                )
            )

        def _shrink_body_for_context(body_dict: dict[str, Any], level: int) -> dict[str, Any]:
            shrunk = dict(body_dict)
            raw_msgs = list(body_dict.get("messages") or [])
            sys_msgs = [dict(m) for m in raw_msgs if m.get("role") == "system"]
            non_sys = [dict(m) for m in raw_msgs if m.get("role") != "system"]
            if level == 1:
                kept_sys = [{"role": "system", "content": str(sys_msgs[0].get("content") or "")[:2000]}] if sys_msgs else []
                trimmed_ns: list[dict[str, Any]] = []
                tail = non_sys[-6:]
                # Never start on an orphaned 'tool' message
                while tail and tail[0].get("role") == "tool":
                    tail.pop(0)
                for i, m in enumerate(tail):
                    nm = dict(m)
                    cap = 1600 if i >= len(tail) - 2 else 450
                    if isinstance(nm.get("content"), str):
                        nm["content"] = nm["content"][:cap]
                    trimmed_ns.append(nm)
                shrunk["messages"] = kept_sys + trimmed_ns
                if shrunk.get("tools"):
                    shrunk["tools"] = list(shrunk["tools"])[:8]
            elif level == 2:
                kept_sys = [{"role": "system", "content": str(sys_msgs[0].get("content") or "")[:1200]}] if sys_msgs else []
                # Keep only from the last user message onward
                last_u = 0
                for idx_m, m in enumerate(non_sys):
                    if m.get("role") == "user":
                        last_u = idx_m
                tail = []
                for m in non_sys[last_u:]:
                    nm = dict(m)
                    if isinstance(nm.get("content"), str):
                        nm["content"] = nm["content"][:700]
                    tail.append(nm)
                shrunk["messages"] = kept_sys + tail
                if shrunk.get("tools"):
                    shrunk["tools"] = list(shrunk["tools"])[:4]
                if "max_tokens" in shrunk:
                    shrunk["max_tokens"] = min(int(shrunk.get("max_tokens") or 1024), 1024)
            else:
                kept_sys = [{"role": "system", "content": "You are Stephen AI, an expert Linux/PC systems assistant. Answer clearly using facts and tools."}]
                last_user_msg = next((dict(m) for m in reversed(non_sys) if m.get("role") == "user"), {"role": "user", "content": ""})
                if isinstance(last_user_msg.get("content"), str):
                    last_user_msg["content"] = last_user_msg["content"][:1200]
                shrunk["messages"] = kept_sys + [last_user_msg]
                shrunk.pop("tools", None)
                if "max_tokens" in shrunk:
                    shrunk["max_tokens"] = min(int(shrunk.get("max_tokens") or 768), 768)
            return shrunk

        def _post_chat_openai(body_dict: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            def _send_once(candidate_dict: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
                # Convert Ollama-style "images": [...] into OpenAI multimodal content blocks if present
                oa_msgs = []
                for m in candidate_dict.get("messages") or []:
                    if m.get("images"):
                        blocks: list[dict[str, Any]] = [{"type": "text", "text": str(m.get("content") or "")}]
                        for b64 in m["images"]:
                            blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
                        nm = dict(m)
                        nm.pop("images", None)
                        nm["content"] = blocks
                        oa_msgs.append(nm)
                    else:
                        oa_msgs.append(m)
                oa_body = dict(candidate_dict)
                oa_body["messages"] = oa_msgs
                req = urllib.request.Request(
                    f"{base_url}/chat/completions",
                    data=json.dumps(oa_body).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                choice = (data.get("choices") or [{}])[0]
                return _extract_reply_and_tools(choice.get("message") or {})

            for shrink_lvl in (0, 1, 2, 3):
                cand = body_dict if shrink_lvl == 0 else _shrink_body_for_context(body_dict, shrink_lvl)
                try:
                    return _send_once(cand)
                except urllib.error.HTTPError as exc:
                    err_txt = ""
                    try:
                        err_txt = exc.read().decode("utf-8", errors="ignore")
                    except Exception:
                        err_txt = str(exc)
                    if exc.code == 400 and _is_context_length_error(err_txt) and shrink_lvl < 3:
                        continue
                    raise urllib.error.HTTPError(
                        exc.url,
                        exc.code,
                        f"{exc.reason} — {err_txt[:320]}",
                        exc.headers,
                        None,
                    ) from exc
            return "", []

        if spec["provider"] != "ollama":
            return _post_chat_openai(payload)

        # Native Ollama /api/chat endpoint — unlike /v1/chat/completions, /api/chat ACTUALLY honors
        # options.num_gpu, options.num_ctx, options.num_batch, and keep_alive!
        ollama_root = base_url[:-3] if base_url.endswith("/v1") else base_url
        if ollama_root.endswith("/api"):
            ollama_chat_url = f"{ollama_root}/chat"
        else:
            ollama_chat_url = f"{ollama_root}/api/chat"

        def _to_native_ollama_messages(src_msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for m in src_msgs:
                role = str(m.get("role") or "user")
                item: dict[str, Any] = {"role": role, "content": str(m.get("content") or "")}
                if m.get("images"):
                    item["images"] = list(m["images"])
                if role == "tool" and m.get("name"):
                    item["tool_name"] = str(m.get("name"))
                if m.get("tool_calls"):
                    nat_tcs = []
                    for tc in m["tool_calls"]:
                        fn = dict((tc or {}).get("function") or {})
                        args_val = fn.get("arguments", {})
                        if isinstance(args_val, str):
                            try:
                                args_val = json.loads(args_val) if args_val.strip() else {}
                            except Exception:
                                args_val = {}
                        nat_tcs.append({"function": {"name": str(fn.get("name") or ""), "arguments": args_val}})
                    item["tool_calls"] = nat_tcs
                out.append(item)
            return out

        def _post_chat_ollama_native(body_dict: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            req = urllib.request.Request(
                ollama_chat_url,
                data=json.dumps(body_dict).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            if body_dict.get("stream"):
                content_parts: list[str] = []
                think_parts: list[str] = []
                collected_calls: list[dict[str, Any]] = []
                with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                    for raw_line in resp:
                        if cancel_event is not None and cancel_event.is_set():
                            break
                        ln = raw_line.decode("utf-8", errors="ignore").strip()
                        if not ln:
                            continue
                        try:
                            chunk = json.loads(ln)
                        except Exception:
                            continue
                        msg_obj = chunk.get("message") or {}
                        delta_c = str(msg_obj.get("content") or "")
                        delta_t = str(msg_obj.get("thinking") or "")
                        if delta_c:
                            content_parts.append(delta_c)
                            if stream_cb is not None:
                                try:
                                    stream_cb("".join(content_parts))
                                except Exception:
                                    pass
                        if delta_t:
                            think_parts.append(delta_t)
                        if msg_obj.get("tool_calls"):
                            collected_calls.extend(msg_obj.get("tool_calls") or [])
                return _extract_reply_and_tools({
                    "content": "".join(content_parts),
                    "thinking": "".join(think_parts),
                    "tool_calls": collected_calls,
                })
            with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if "message" in data:
                return _extract_reply_and_tools(data.get("message") or {})
            choice = (data.get("choices") or [{}])[0]
            return _extract_reply_and_tools(choice.get("message") or {})

        gpu_plan = spec.get("gpu_plan") or {}
        delay_s = float(gpu_plan.get("throttle_delay_sec", 0.0) or 0.0)
        if delay_s > 0.0:
            time.sleep(min(2.0, delay_s))

        # Stage 0: Requested GPU budget options (or lean fast budget for instant quick chat)
        is_fast_tier = spec.get("dynamic_tier") == "fast"
        base_ctx = int(gpu_plan.get("num_ctx") or spec.get("context_tokens", 32768))
        if is_fast_tier:
            base_ctx = min(2048, base_ctx)
        opts_primary: dict[str, Any] = {"num_ctx": base_ctx}
        if is_fast_tier:
            opts_primary["num_predict"] = 768
        if gpu_plan.get("num_batch"):
            opts_primary["num_batch"] = int(gpu_plan["num_batch"])
        if gpu_plan.get("num_gpu_layers") is not None:
            opts_primary["num_gpu"] = int(gpu_plan["num_gpu_layers"])

        native_msgs = _to_native_ollama_messages(messages)
        if spec["model"] in self._gpu_fallback_models:
            # Skip already-known crashing GPU stages for this model so replies don't stall waiting for a segfault
            attempts: list[tuple[str, dict[str, Any], bool]] = [
                ("cpu_safe", {"num_gpu": 0, "num_ctx": min(4096, base_ctx)}, True),
                ("cpu_notools", {"num_gpu": 0, "num_ctx": min(4096, base_ctx)}, False),
            ]
        else:
            attempts = [
                ("primary", opts_primary, True),
                # Stage 1: Drop partial num_gpu/num_batch splits (common ROCm/MoE segfault trigger) + lean 8K ctx
                ("gpu_safe", {"num_ctx": min(8192, base_ctx)}, True),
                # Stage 2: Pure CPU/RAM safe fallback (num_gpu=0) if GPU/ROCm runner itself segfaults
                ("cpu_safe", {"num_gpu": 0, "num_ctx": min(4096, base_ctx)}, True),
                # Stage 3: Pure CPU/RAM fallback without tool schema payload if Jinja tool template crashed runner
                ("cpu_notools", {"num_gpu": 0, "num_ctx": min(4096, base_ctx)}, False),
            ]

        last_http_exc: urllib.error.HTTPError | None = None
        for idx, (stage_name, stage_opts, include_tools) in enumerate(attempts):
            try_payload: dict[str, Any] = {
                "model": spec["model"],
                "messages": native_msgs,
                "stream": bool(stream_cb is not None),
                "options": stage_opts,
            }
            if "think_mode" in spec:
                try_payload["think"] = bool(spec["think_mode"])
            if include_tools and tools:
                try_payload["tools"] = tools
            if gpu_plan.get("keep_alive"):
                try_payload["keep_alive"] = str(gpu_plan["keep_alive"])
            try:
                content, t_calls = _post_chat_ollama_native(try_payload)
                if idx > 0 or stage_name.startswith("cpu"):
                    if stage_name.startswith("cpu"):
                        self._save_gpu_fallback_model(spec["model"], stage_name)
                    self.record_hermes_diagnostic(
                        "ollama_gpu_runner_fallback",
                        "warning",
                        f"Ollama model '{spec['model']}' recovered on '{stage_name}' stage.",
                        "If using AMD Ryzen iGPU + Radeon dGPU, apply ROCR_VISIBLE_DEVICES=0 in Ollama systemd override.",
                        metadata={"model": spec["model"], "stage": stage_name},
                    )
                return content, t_calls
            except urllib.error.HTTPError as exc:
                last_http_exc = exc
                err_txt = ""
                try:
                    err_txt = exc.read().decode("utf-8", errors="ignore")
                except Exception:
                    err_txt = str(exc)
                low_err = err_txt.lower()
                # Older Ollama builds may reject top-level "think" with HTTP 400 — retry cleanly without it
                if exc.code == 400 and "think" in low_err and "think" in try_payload:
                    try_payload.pop("think", None)
                    try:
                        return _post_chat_ollama_native(try_payload)
                    except urllib.error.HTTPError as exc2:
                        exc = exc2
                        last_http_exc = exc2
                        try:
                            err_txt = exc2.read().decode("utf-8", errors="ignore")
                        except Exception:
                            err_txt = str(exc2)
                        low_err = err_txt.lower()
                if exc.code == 400 and _is_context_length_error(err_txt):
                    for shrink_lvl in (1, 2, 3):
                        shrunk_ol = _shrink_body_for_context(try_payload, shrink_lvl)
                        try:
                            return _post_chat_ollama_native(shrunk_ol)
                        except urllib.error.HTTPError as exc_ctx:
                            exc = exc_ctx
                            last_http_exc = exc_ctx
                            try:
                                err_txt = exc_ctx.read().decode("utf-8", errors="ignore")
                            except Exception:
                                err_txt = str(exc_ctx)
                            low_err = err_txt.lower()
                            if not (exc_ctx.code == 400 and _is_context_length_error(err_txt)):
                                break
                is_runner_crash = exc.code >= 500 and any(
                    tok in low_err
                    for tok in (
                        "segmentation fault",
                        "llama-server",
                        "llama runner",
                        "unable to allocate",
                        "out of memory",
                        "terminated",
                        "exit status",
                    )
                )
                if not is_runner_crash or idx == len(attempts) - 1:
                    raise urllib.error.HTTPError(
                        exc.url,
                        exc.code,
                        f"{exc.reason} — {err_txt[:320]}",
                        exc.headers,
                        None,
                    ) from exc
                time.sleep(0.35)

        if last_http_exc is not None:
            raise last_http_exc
        return "", []

    def run_prompt(
        self,
        prompt: str,
        config: AppConfig,
        *,
        session_id: str = "default",
        allow_subagent: bool = True,
        max_turns: int = 12,
        attachments: list[str] | None = None,
        stream_cb: Callable[[str], None] | None = None,
        step_cb: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        llm_caller: Callable[..., tuple[str, list[dict[str, Any]]]] | None = None,
    ) -> HermesRunResult:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            return _HermesRunResult(ok=False, session_id=session_id, reply="", error="Prompt cannot be empty.")

        self.ensure_hermes_home(config)
        spec = self.resolve_provider_spec(config)
        if llm_caller is None and spec["mode"] == "local_gpu":
            self.ensure_ollama_running()
        spec["gpu_plan"] = self.compute_gpu_throttle_plan(config)
        env_map = self.load_env()
        api_key = env_map.get(spec["env_var"]) or os.environ.get(spec["env_var"], "")

        if llm_caller is None and spec["requires_key"] and not api_key:
            return _HermesRunResult(
                ok=False,
                session_id=session_id,
                reply="",
                model_used=spec["model"],
                provider_used=spec["provider"],
                error=f"Missing API key ({spec['env_var']}). Add your free/own key in Hermes AI Setup or switch to Local GPU mode.",
            )

        encoded_imgs, attachment_context, att_names = self.prepare_attachments(attachments)
        att_note = f" [Attached: {', '.join(att_names)}]" if att_names else ""
        self._append_session_message(session_id, "user", clean_prompt + att_note, title_hint=clean_prompt)

        history = self.get_session_messages(session_id, limit=24)
        effective_prompt = self._effective_action_prompt(clean_prompt, history)
        use_compact = False
        if spec["provider"] == "ollama":
            route = self.select_dynamic_ollama_model(
                effective_prompt,
                config,
                history=history,
                has_images=bool(encoded_imgs),
            )
            spec["model"] = route["model"]
            spec["think_mode"] = route["think"]
            spec["dynamic_tier"] = route["tier"]
            if llm_caller is None and route.get("missing_fast_recommendation"):
                self.ensure_fast_companion_model_async(config)
            if route["tier"] == "fast" and not self._prompt_needs_tools(effective_prompt) and not attachments:
                use_compact = True
        # Compact older history if long so context fits comfortably
        sys_prompt = self._build_compact_system_prompt(config) if use_compact else self._build_system_prompt(config)
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        if len(history) > 8:
            older_summary = " | ".join(f"{m['role']}: {m['content'][:80]}" for m in history[:-6])
            messages.append({"role": "system", "content": f"Earlier session summary: {older_summary[:1000]}"})
            recent = history[-6:]
        else:
            recent = history
        for idx_r, m in enumerate(recent):
            if m["role"] in ("user", "assistant"):
                txt_m = str(m["content"] or "")
                if idx_r < len(recent) - 2 and len(txt_m) > 500:
                    txt_m = txt_m[:500] + "..."
                messages.append({"role": m["role"], "content": txt_m})

        # Attach base64 images AND extracted file/OCR context on the final user message
        if encoded_imgs or attachment_context:
            for m in reversed(messages):
                if m.get("role") == "user":
                    if encoded_imgs:
                        m["images"] = encoded_imgs
                    if attachment_context:
                        m["content"] = f"{m['content']}\n\n{attachment_context}"
                    break

        # Deep Internal Memory Recall (check own library/memory/skills FIRST before external web searches)
        if not use_compact:
            try:
                recall = self.deep_internal_recall(clean_prompt, limit=3)
                blocks_int: list[str] = []
                for h in (recall.get("library_hits") or []):
                    blocks_int.append(f"- [Library:{h.get('category', '')}] {h['title']}: {h.get('summary', '')[:220]}")
                for m in (recall.get("memory_hits") or []):
                    blocks_int.append(f"- [Memory:{m.get('source', '')}] {m.get('ref', '')}: {m.get('snippet', '')[:180]}")
                if blocks_int:
                    messages.insert(
                        1,
                        {
                            "role": "system",
                            "content": (
                                "Deep Internal Memory Recall (Consult these internal files FIRST before calling web_search):\n"
                                + "\n".join(blocks_int)[:1100]
                            ),
                        },
                    )
            except Exception:
                pass
            try:
                sop_hits = self.match_sop_templates(clean_prompt, limit=2)
                if sop_hits:
                    sop_blocks = []
                    for sop in sop_hits:
                        rules_s = " | ".join(sop.get("decision_rules") or [])[:300]
                        tools_s = ", ".join(s.get("tool", "") for s in (sop.get("tool_pipeline") or []))
                        sop_blocks.append(
                            f"[{sop['template_id']}] {sop['title']}\n"
                            f"Decision Rules: {rules_s}\n"
                            f"Pipeline Tools: {tools_s}\n"
                            f"Fill-In Template:\n{sop.get('output_template', '')[:420]}"
                        )
                    messages.insert(
                        1,
                        {
                            "role": "system",
                            "content": (
                                "Matched Standard Operating Book Template(s) — Run the pipeline tools first, obey Decision Rules, "
                                "and plug real tool results into this template structure:\n\n" + "\n---\n".join(sop_blocks)[:1500]
                            ),
                        },
                    )
            except Exception:
                pass

        tools = [] if use_compact else self._select_tool_schemas(effective_prompt, self._tool_schemas())
        caller = llm_caller or self._call_llm
        tool_events: list[dict[str, Any]] = []
        executed_results: list[tuple[str, dict[str, Any]]] = []
        skill_created = ""
        final_reply = ""

        try:
            if step_cb is not None:
                try:
                    step_cb(f"Model: {spec['model']} ({spec.get('dynamic_tier', 'standard')})")
                except Exception:
                    pass
            for _turn in range(max_turns):
                if cancel_event is not None and cancel_event.is_set():
                    final_reply = "Stopped by user."
                    break
                if stream_cb is not None and llm_caller is None and caller == self._call_llm:
                    content, tool_calls = self._call_llm(
                        spec,
                        api_key,
                        messages,
                        tools,
                        stream_cb=stream_cb,
                        cancel_event=cancel_event,
                    )
                else:
                    content, tool_calls = caller(spec, api_key, messages, tools)
                if cancel_event is not None and cancel_event.is_set():
                    final_reply = (content.strip() + "\n\n(Stopped by user.)") if content else "Stopped by user."
                    break
                # Grounding safety net: if live LLM didn't emit tool_calls on an AstraCradle/system/usage/network/file prompt
                # (or hallucinated a false "I don't have access" refusal), run the real OS tools server-side directly.
                if (
                    not tool_calls
                    and _turn == 0
                    and not tool_events
                    and llm_caller is None
                    and tools
                ):
                    auto_calls: list[dict[str, Any]] = []
                    low_p = effective_prompt.lower()
                    seen_auto: set[str] = set()

                    def _add_auto(
                        tid: str,
                        fn_name: str,
                        fn_args: dict[str, Any],
                        _seen: set[str] = seen_auto,
                        _calls: list[dict[str, Any]] = auto_calls,
                    ) -> None:
                        if fn_name not in _seen:
                            _seen.add(fn_name)
                            _calls.append({"id": tid, "function": {"name": fn_name, "arguments": fn_args}})

                    if "astra_dev_self_build" in low_p or re.search(r"\b(?:astra|astracradle)\b", low_p) or any(k in low_p for k in ("codebase", "architecture", "improve astra")):
                        _add_auto("auto_inspect", "astra_dev_self_build", {"action": "inspect"})
                        _add_auto("auto_git", "astra_git_sync", {"action": "status"})
                    if "astra_process_lookup" in low_p or ("ollama" in low_p and "process" in low_p):
                        _add_auto("auto_proc", "astra_process_lookup", {"query": "ollama"})
                    if "astra_startup_audit" in low_p or any(k in low_p for k in ("startup", "autorun", "hogs", "bloat", "bottleneck")):
                        _add_auto("auto_startup", "astra_startup_audit", {})
                        _add_auto("auto_procs", "astra_process_lookup", {"query": ""})
                    if "astra_journal_and_crashes" in low_p or any(k in low_p for k in ("diagnostics", "ui log", "crash log", "error audit")):
                        _add_auto("auto_diag", "astra_journal_and_crashes", {"limit": 20})
                    if "astra_system_status" in low_p or "astra_deep_scan" in low_p or any(k in low_p for k in ("diagnose", "bottleneck", "slow pc", "cpu/gpu/ram", "deep system scan")):
                        _add_auto("auto_scan", "astra_deep_scan", {})
                        _add_auto("auto_stat", "astra_system_status", {})
                        _add_auto("auto_therm", "astra_thermals_and_fans", {"action": "inspect"})
                    if any(k in low_p for k in ("clean cache", "safely clean", "fix_safe", "fix slow", "dry_run=false", "safe cleanup")):
                        _add_auto("auto_fix", "astra_fix_safe", {"dry_run": ("apply" not in low_p and "safely clean" not in low_p and "dry_run=false" not in low_p)})
                        _add_auto("auto_pb", "astra_probalance_and_profile", {"action": "status"})
                    if any(k in low_p for k in ("wi-fi", "wifi", "channel", "wireless", "dns speed")):
                        _add_auto("auto_wifi", "astra_wifi_check", {})
                        if "optimize" in low_p:
                            _can_apply_wifi = self._effective_permission_level(config) in ("standard_user", "sudo_with_prompt")
                            _add_auto("auto_wifi_opt", "astra_wifi_optimize", {"apply": _can_apply_wifi})
                    if any(k in low_p for k in ("remote task", "paired mobile", "tailscale", "astrabeam", "adb")):
                        _add_auto("auto_rem", "astra_remote_tasks", {})
                        _add_auto("auto_svc", "astra_services_and_storage", {})
                    if any(k in low_p for k in ("self-heal", "self heal", "rollback", "undo")):
                        _add_auto("auto_heal", "astra_self_heal_repair", {})
                        _add_auto("auto_rb", "astra_rollback_undo", {"action": "list"})
                    if any(k in low_p for k in ("smart tv", "samsung", "sinkhole", "astrashield", "scan lan", "local network", "adblock")):
                        _add_auto("auto_lan", "astra_lan_and_sinkhole", {"action": "scan_lan"})
                    if any(k in low_p for k in ("pending os", "system updates", "firmware update", "flatpak", "check for updates")):
                        _add_auto("auto_upd", "astra_system_updates", {"action": "check"})
                    elif any(k in low_p for k in ("update my pc", "update pc", "update system", "upgrade my pc", "upgrade system", "install updates", "apply updates")):
                        _add_auto("auto_upd_apply", "astra_system_updates", {"action": "apply"})
                    if "research now" in low_p or ("research" in low_p and "topic" in low_p):
                        _add_auto("auto_topics", "astra_knowledge_library", {"action": "list_topics"})
                        _add_auto("auto_prefetch", "astra_knowledge_library", {"action": "prefetch"})
                    if any(k in low_p for k in ("smart health", "failed systemd", "listening ports", "disk usage")):
                        _add_auto("auto_svc", "astra_services_and_storage", {})
                    if any(k in low_p for k in ("mesh storage", "pool drives", "adaptive storage", "desktop vs laptop", "chassis profile")):
                        _add_auto("auto_mesh", "astra_adaptive_storage", {"action": "chassis_context" if "chassis" in low_p or "laptop" in low_p or "desktop" in low_p else "setup_mesh"})
                    if any(k in low_p for k in ("bluetooth", "battery percentage", "below 20%", "peripheral", "driver", "integrate")):
                        if "driver" in low_p or "peripheral" in low_p or "integrate" in low_p:
                            _add_auto("auto_bt_drv", "astra_av_and_peripherals", {"action": "discover_drivers"})
                            if "integrate" in low_p:
                                _add_auto("auto_bt_int", "astra_av_and_peripherals", {"action": "integrate_device", "device_id": "all"})
                        else:
                            _add_auto("auto_bt", "astra_av_and_peripherals", {"action": "inspect"})
                    if any(k in low_p for k in ("self-audit", "second opinion")):
                        _add_auto("auto_ver", "astra_verify_work", {"action": "audit_draft", "session_id": session_id})
                    if any(k in low_p for k in ("learned", "pc usage", "top apps")):
                        _add_auto("auto_usage", "astra_pc_usage_summary", {})
                        _add_auto("auto_mem", "memory_read", {"target": "MEMORY.md"})
                        _add_auto("auto_fg_st", "astra_file_guardian", {"action": "status"})
                    if any(k in low_p for k in ("catalog", "all files", "all drives", "full scan", "incoming files", "passively scan", "before they are turned on", "before risky items")):
                        _add_auto("auto_fg", "astra_file_guardian", {"action": "start_full_catalog_and_guard"})
                        _add_auto("auto_svc", "astra_services_and_storage", {})
                    for sh_cand in ("fish", "zsh", "bash", "pwsh"):
                        if sh_cand in low_p and any(k in low_p for k in ("use ", "switch", "instead of", "from now on", "prefer", "all commands")):
                            _add_auto("auto_shell", "astra_adapt_preferences", {"action": "set_shell", "shell": sh_cand})
                            break
                    if any(k in low_p for k in ("from now on", "always remember", "standing rule")) and "auto_shell" not in [c["id"] for c in auto_calls]:
                        _add_auto("auto_rule", "astra_adapt_preferences", {"action": "add_standing_rule", "rule": clean_prompt})
                    if not auto_calls and self._looks_like_false_refusal(content):
                        _add_auto("auto_stat", "astra_system_status", {})
                        _add_auto("auto_scan", "astra_deep_scan", {})
                    if auto_calls:
                        if step_cb is not None:
                            try:
                                step_cb("⟳ Running live AstraCradle OS tools...")
                            except Exception:
                                pass
                        tool_calls = auto_calls
                        content = ""
                if not tool_calls:
                    if executed_results and (not content or self._looks_like_false_refusal(content)):
                        final_reply = self._format_tool_results_fallback(executed_results)
                    else:
                        final_reply = content or "(No text returned)"
                    break

                messages.append({"role": "assistant", "content": content or "", "tool_calls": tool_calls})
                allowed_tool_names = {
                    str((t.get("function") or {}).get("name") or "")
                    for t in tools
                }
                for tc in tool_calls:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    fn = tc.get("function") or {}
                    tname = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except Exception:
                        parsed_args = {}
                    if allowed_tool_names and tname not in allowed_tool_names:
                        off_scope_msg = {
                            "ok": False,
                            "ignored_off_scope": True,
                            "error": (
                                f"Tool '{tname}' is out of scope for this prompt. Do NOT call it or ask the user for unrelated IDs/MACs; "
                                "answer directly from the relevant tool results already collected."
                            ),
                        }
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": str(tc.get("id") or f"call_{len(tool_events) + 1}"),
                                "name": tname,
                                "content": json.dumps(off_scope_msg),
                            }
                        )
                        continue
                    if step_cb is not None:
                        try:
                            step_cb(f"⟳ Running {tname}...")
                        except Exception:
                            pass
                    result = self.execute_tool(tname, parsed_args, config, allow_subagent=allow_subagent)
                    if step_cb is not None:
                        try:
                            mark = "✓" if result.get("ok") else "!"
                            step_cb(f"{mark} {tname}")
                        except Exception:
                            pass
                    if tname == "skill_save" and result.get("ok"):
                        skill_created = str(result.get("skill_path", ""))
                    tool_events.append({"tool": tname, "args": parsed_args, "ok": bool(result.get("ok"))})
                    executed_results.append((tname, result))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": str(tc.get("id") or f"call_{len(tool_events)}"),
                            "name": tname,
                            "content": json.dumps(result)[:2200],
                        }
                    )
                    # If astra_inspect_media extracted visual frames (image or video keyframes), inject them for vision models
                    if tname == "astra_inspect_media" and result.get("ok") and result.get("image_paths"):
                        media_imgs = self._encode_image_attachments(list(result.get("image_paths") or [])[:4])
                        if media_imgs:
                            messages.append(
                                {
                                    "role": "user",
                                    "content": f"[Visual frames from {result.get('name', 'media')} — inspect directly]",
                                    "images": media_imgs,
                                }
                            )
            else:
                final_reply = "Completed tool workflow."

            # Post-reply self-verification guardrail: catch dangerous mid-rebase git commit advice or fake CLI flags
            try:
                audit_res = self.verify_work(action="audit_draft", draft_text=final_reply, session_id=session_id, config=config)
                if not audit_res.get("verified") and audit_res.get("warnings"):
                    final_reply = (
                        final_reply.rstrip()
                        + "\n\nSelf-Verification Guardrail:\n- "
                        + "\n- ".join(audit_res["warnings"])
                    )
            except Exception:
                pass

            # Hermes Fast Closed Learning Loop: crystallize SOP template after 2+ successful tool calls,
            # and full SKILL.md + reusable composite custom tool after 3+ successful tool calls
            ok_steps_all = [
                {"tool": ev["tool"], "args": ev["args"], "continue_on_error": True}
                for ev in tool_events
                if ev.get("ok") and not str(ev.get("tool", "")).startswith(("custom_", "astra_custom_tool_forge", "astra_sop_templates", "sudo_exec", "shell_exec"))
            ]
            if len(ok_steps_all) >= 2 and self._effective_permission_level(config) != "read_only":
                slug_sop = re.sub(r"[^a-z0-9]+", "_", clean_prompt.lower())[:30].strip("_") or "workflow"
                try:
                    kw_list = [w for w in re.findall(r"[a-z0-9_]{3,}", clean_prompt.lower()) if w not in ("the", "and", "for", "with", "that", "this")][:6]
                    self.save_learned_sop_template(
                        template_id=f"sop_auto_{slug_sop}",
                        title=f"Auto-SOP: {clean_prompt[:70]}",
                        category="learned",
                        keywords=kw_list or ["auto", "workflow"],
                        decision_rules=["Follow verified tool outputs from this pipeline; confirm before destructive changes."],
                        tool_pipeline=ok_steps_all[:5],
                        output_template=f"Auto-Learned SOP ({clean_prompt[:60]}):\n" + "\n".join(f"- {s['tool']}: {{{{result_{i+1}}}}}" for i, s in enumerate(ok_steps_all[:5])),
                        config=config,
                    )
                except Exception:
                    pass

            if len(tool_events) >= 3 and not skill_created:
                slug = re.sub(r"[^a-z0-9]+", "-", clean_prompt.lower())[:32].strip("-") or "auto-workflow"
                steps_txt = "\n".join(f"{idx+1}. Call `{ev['tool']}` ({json.dumps(ev['args'])})" for idx, ev in enumerate(tool_events))
                sp = self.save_skill(
                    f"auto-{slug}",
                    f"Auto-learned Hermes workflow for: {clean_prompt[:90]}",
                    f"# Auto-Learned Procedure\n{steps_txt}\n",
                )
                skill_created = str(sp)
                if len(ok_steps_all) >= 3 and self._effective_permission_level(config) != "read_only":
                    try:
                        self.create_composite_custom_tool(
                            name=f"custom_auto_{slug.replace('-', '_')}",
                            description=f"Auto-combined workflow for: {clean_prompt[:110]}",
                            steps=ok_steps_all[:6],
                            auto_learned=True,
                            config=config,
                        )
                    except Exception:
                        pass

            self._append_session_message(
                session_id,
                "assistant",
                final_reply,
                tool_trace=json.dumps(tool_events),
            )
            if bool(getattr(config, "hermes_voice_tts_enabled", False)) and final_reply and not final_reply.startswith("Stopped"):
                self.speak_text_offline(final_reply[:500])
            return _HermesRunResult(
                ok=True,
                session_id=session_id,
                reply=final_reply,
                tool_events=tool_events,
                skill_created=skill_created,
                model_used=spec["model"],
                provider_used=spec["provider"],
            )
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            return _HermesRunResult(
                ok=False,
                session_id=session_id,
                reply="",
                tool_events=tool_events,
                model_used=spec["model"],
                provider_used=spec["provider"],
                error=f"HTTP {exc.code}: {err_body or exc.reason}",
            )
        except Exception as exc:
            return _HermesRunResult(
                ok=False,
                session_id=session_id,
                reply="",
                tool_events=tool_events,
                model_used=spec["model"],
                provider_used=spec["provider"],
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Messaging Gateways & Clean Uninstall
    # ------------------------------------------------------------------
    def start_gateway(self, config: AppConfig) -> tuple[bool, str]:
        if self._gateway_proc is not None and self._gateway_proc.poll() is None:
            return True, "Hermes messaging gateway is already running."
        hbin = shutil.which("hermes")
        if not hbin:
            return False, "Upstream `hermes` CLI not installed yet. Click Auto-Install & Set Up Hermes AI first."
        self.ensure_hermes_home(config)
        env = os.environ.copy()
        env["HERMES_HOME"] = str(self.hermes_home)
        env.update(self.load_env())
        try:
            self._gateway_proc = subprocess.Popen(
                [hbin, "gateway"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_WIN_NO_WINDOW,
            )
            return True, "Started Hermes messaging gateway (Telegram / Discord / Slack / WhatsApp / Email)."
        except Exception as exc:
            return False, f"Could not start Hermes gateway: {exc}"

    def stop_gateway(self) -> None:
        for proc_attr in ("_gateway_proc", "_ollama_proc"):
            proc = getattr(self, proc_attr, None)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            setattr(self, proc_attr, None)

    def cleanup_for_uninstall(self, delete_user_data: bool = True) -> list[str]:
        notes: list[str] = []
        self.stop_gateway()
        if delete_user_data and self.hermes_home.exists():
            shutil.rmtree(self.hermes_home, ignore_errors=True)
            notes.append(f"Removed Hermes OS AI home ({self.hermes_home}).")
        return notes
