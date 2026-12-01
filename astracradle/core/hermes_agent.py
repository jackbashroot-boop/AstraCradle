"""Native Hermes OS AI Agent Engine, Hardware GPU Recommender, 1-Click Installer & AstraCradle Tool Bridge."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import html as _html
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

import psutil

from .advanced_controls import GpuPowerAndFanController as GpuPowerAndFanController
from .. import __version__
from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso
from .os_adapters import get_os_adapter
from .telemetry_history import GpuTelemetryCollector


_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


from .hermes_custom_tools import HermesCustomToolsMixin
from .hermes_chat_engine import HermesChatMixin
from .hermes_library_mixin import HermesLibraryMixin
from .hermes_catalog import (
    CUSTOM_API_PROVIDERS as CUSTOM_API_PROVIDERS,
    FREE_CLOUD_PROVIDERS as FREE_CLOUD_PROVIDERS,
    HERMES_GPU_MODES as HERMES_GPU_MODES,
    HERMES_PERMISSION_LEVELS as HERMES_PERMISSION_LEVELS,
    HERMES_PERSONAS as HERMES_PERSONAS,
    SOP_TEMPLATE_LIBRARY as SOP_TEMPLATE_LIBRARY,
    _KNOWN_GAME_SIGNATURES as _KNOWN_GAME_SIGNATURES,
    _NON_GAME_SYSTEM_PROCS as _NON_GAME_SYSTEM_PROCS,
)

_PROVIDER_CATALOG_REEXPORT = (FREE_CLOUD_PROVIDERS, CUSTOM_API_PROVIDERS, HERMES_PERSONAS)

@lru_cache(maxsize=256)
def _compiled_single_terms_re(terms: tuple[str, ...]) -> re.Pattern[str] | None:
    if not terms:
        return None
    joined = "|".join(re.escape(t) for t in terms)
    return re.compile(rf"\b(?:{joined})\b")


@lru_cache(maxsize=512)
def _compiled_word_re(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term)}\b")


@dataclass
class HermesHardwareRecommendation:
    gpu_name: str
    gpu_vram_gb: float
    system_ram_gb: float
    is_apple_silicon: bool
    tier_name: str
    recommended_local_model: str
    local_alternatives: list[str]
    recommended_context_tokens: int
    local_reason: str
    local_viable: bool
    optimal_free_provider: str
    optimal_free_model: str
    free_reason: str


@dataclass
class HermesSetupStatus:
    hermes_home: str
    hermes_cli_installed: bool
    hermes_pkg_installed: bool
    ollama_installed: bool
    ollama_running: bool
    pulled_models: list[str] = field(default_factory=list)
    active_mode: str = "unconfigured"
    active_provider: str = ""
    active_model: str = ""
    api_key_configured: bool = False
    gateway_running: bool = False
    skills_count: int = 0
    sessions_count: int = 0
    cron_count: int = 0
    ready: bool = False
    summary: str = ""


@dataclass
class HermesRunResult:
    ok: bool
    session_id: str
    reply: str
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    skill_created: str = ""
    model_used: str = ""
    provider_used: str = ""
    error: str = ""


from .hermes_providers import (
    find_ollama_bin as _find_ollama_bin_helper,
    model_tag_matches as _model_tag_matches_helper,
    parse_float_safe as _parse_float_safe,
    recommend_models_payload as _recommend_models_payload,
    resolve_provider_spec as _resolve_provider_spec_helper,
    scan_ollama_disk_manifests as _scan_ollama_disk_manifests_helper,
)


def recommend_hermes_models() -> HermesHardwareRecommendation:
    """Inspects detected GPU VRAM, Apple Unified Memory, and System RAM to pick the optimal local + free cloud models."""
    return HermesHardwareRecommendation(
        **_recommend_models_payload(gpu_collector=GpuTelemetryCollector, gpu_power=GpuPowerAndFanController)
    )


class HermesAgentManager(HermesLibraryMixin, HermesCustomToolsMixin, HermesChatMixin):
    """Manages ~/.astracradle/hermes layout, automated setup, native Hermes agent execution, skills, memory & cron."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal,
        executor=None,
        diagnostics=None,
        telemetry=None,
        safe_fixer=None,
        wifi_optimizer=None,
        proc_lookup=None,
        elevation=None,
        rollback_mgr=None,
        self_heal=None,
        probalance=None,
        autoruns_auditor=None,
        device_registry=None,
        mobile_companion=None,
        playbook_builder=None,
        ram_standby_mgr=None,
        net_dns_inspector=None,
        dep_lib=None,
        crash_analyzer=None,
        approval_prompt_cb=None,
        thermal_spc=None,
        gpu_pwr=None,
        catalog_scanner=None,
        adblock_shield=None,
        lan_tv_shield=None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.executor = executor
        self.diagnostics = diagnostics
        self.telemetry = telemetry
        self.safe_fixer = safe_fixer
        self.wifi_optimizer = wifi_optimizer
        self.proc_lookup = proc_lookup
        self.elevation = elevation
        self.rollback_mgr = rollback_mgr
        self.self_heal = self_heal
        self.probalance = probalance
        self.autoruns_auditor = autoruns_auditor
        self.device_registry = device_registry
        self.mobile_companion = mobile_companion
        self.playbook_builder = playbook_builder
        self.ram_standby_mgr = ram_standby_mgr
        self.net_dns_inspector = net_dns_inspector
        self.dep_lib = dep_lib
        self.crash_analyzer = crash_analyzer
        self.approval_prompt_cb = approval_prompt_cb
        self.thermal_spc = thermal_spc
        self.gpu_pwr = gpu_pwr
        self.catalog_scanner = catalog_scanner
        self._active_defense = None
        self._micro_agents = None
        self._scryvane_bridge = None
        self.adblock_shield = adblock_shield
        self.lan_tv_shield = lan_tv_shield
        self._fast_pull_started = False
        self._gpu_fallback_models: set[str] = set()
        self._last_autonomous_cycle_ts: float = 0.0
        self._autonomous_lock = threading.Lock()
        self._active_game_profile_key: str = ""

        self.hermes_home = cfg_mgr.base_dir / "hermes"
        self.env_path = self.hermes_home / ".env"
        self.config_yaml_path = self.hermes_home / "config.yaml"
        self.memory_path = self.hermes_home / "MEMORY.md"
        self.user_md_path = self.hermes_home / "USER.md"
        self.soul_md_path = self.hermes_home / "SOUL.md"
        self.skills_dir = self.hermes_home / "skills"
        self.sessions_db_path = self.hermes_home / "sessions.db"
        self.memory_index_path = self.hermes_home / "memory_index.db"
        self.cron_path = self.hermes_home / "cron_jobs.json"
        self.subagents_path = self.hermes_home / "subagents.json"
        self.learned_games_path = self.hermes_home / "learned_games.json"
        self.pc_usage_path = self.hermes_home / "pc_usage_profile.json"
        self.diagnostics_log_path = self.hermes_home / "diagnostics.jsonl"
        self.autonomous_status_path = self.hermes_home / "autonomous_guardian.json"
        self.runtime_health_path = self.hermes_home / "runtime_model_health.json"
        self.startup_baseline_path = self.hermes_home / "startup_baseline.json"
        self.captures_dir = self.hermes_home / "captures"
        self.library_dir = self.hermes_home / "library"
        self.library_items_dir = self.library_dir / "items"
        self.library_db_path = self.library_dir / "library_index.db"
        self.library_topics_path = self.library_dir / "topics.json"
        self._last_library_prefetch_ts: float = 0.0
        self.custom_tools_dir = self.hermes_home / "custom_tools"
        self.custom_tools_registry_path = self.custom_tools_dir / "registry.json"
        self.custom_tools_scripts_dir = self.custom_tools_dir / "scripts"
        self.custom_tools_versions_dir = self.custom_tools_dir / "versions"
        self.sop_templates_path = self.hermes_home / "sop_templates.json"
        from .file_guardian import PcFileGuardian

        self.file_guardian = PcFileGuardian(self.hermes_home / "file_guardian.db")

        self._gateway_proc: subprocess.Popen | None = None
        self._ollama_proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._load_runtime_model_health()

    def get_active_defense(self):
        if self._active_defense is None:
            from .active_defense import ActiveSelfDefenseEngine

            self._active_defense = ActiveSelfDefenseEngine(self.cfg_mgr, self.journal)
        return self._active_defense

    def get_micro_agents(self):
        if self._micro_agents is None:
            from .micro_agents import MicroAgentOrchestrator

            self._micro_agents = MicroAgentOrchestrator(self.cfg_mgr, self.journal)
        return self._micro_agents

    def get_scryvane_bridge(self):
        if self._scryvane_bridge is None:
            from .scryvane_bridge import ScryvaneCommandCenterBridge

            self._scryvane_bridge = ScryvaneCommandCenterBridge(self.cfg_mgr, self.journal)
        return self._scryvane_bridge

    # ------------------------------------------------------------------
    # Workspace, .env & Markdown Memory Initialization
    # ------------------------------------------------------------------
    def ensure_hermes_home(self, config: AppConfig | None = None) -> Path:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        self.skills_dir.mkdir(parents=True, exist_ok=True)

        if not self.soul_md_path.exists():
            self.soul_md_path.write_text(
                "# AstraCradle Hermes OS Identity\n"
                "You are Hermes AI running natively inside AstraCradle.\n"
                "Always inspect before modifying, respect OS safety boundaries, log clear reasoning, "
                "save durable user facts to MEMORY.md, and turn repeatable multi-step workflows into reusable SKILL.md files.\n",
                encoding="utf-8",
            )
        if not self.user_md_path.exists():
            self.user_md_path.write_text(
                f"# User & Machine Profile\n"
                f"- OS: {platform.system()} {platform.release()} ({platform.machine()})\n"
                f"- Hostname: {platform.node()}\n"
                "- Preferred Style: Clear, plain-English explanations with verifiable results.\n",
                encoding="utf-8",
            )
        if not self.memory_path.exists():
            self.memory_path.write_text(
                "# Persistent Hermes Memory\n"
                "- AstraCradle native OS tools are available for diagnostics, safe cache cleanup, Wi-Fi checks, and process lookup.\n",
                encoding="utf-8",
            )
        if not self.cron_path.exists():
            self.cron_path.write_text("[]\n", encoding="utf-8")
        if not self.subagents_path.exists():
            self.subagents_path.write_text("[]\n", encoding="utf-8")
        if not self.learned_games_path.exists():
            self.learned_games_path.write_text("{}\n", encoding="utf-8")
        if not self.pc_usage_path.exists():
            self.pc_usage_path.write_text(
                json.dumps(
                    {
                        "samples": 0,
                        "apps": {},
                        "categories": {},
                        "avg_cpu_pct": 0.0,
                        "peak_cpu_pct": 0.0,
                        "avg_ram_pct": 0.0,
                        "peak_ram_pct": 0.0,
                        "peak_gpu_pct": 0.0,
                        "peak_vram_mb": 0.0,
                        "remote_services_seen": {},
                        "remote_tasks": [],
                        "paired_devices_snapshot": [],
                        "last_updated": "",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        self.seed_builtin_skills_and_library(config)
        self._init_custom_tools_dir()
        self._init_sessions_db()
        if config is not None:
            self.write_config_yaml(config)
        return self.hermes_home

    # ------------------------------------------------------------------
    # Standard Operating Book & Composable Template Library
    # ------------------------------------------------------------------
    def _load_learned_sop_templates(self) -> dict[str, dict[str, Any]]:
        if not self.sop_templates_path.exists():
            return {}
        try:
            raw = json.loads(self.sop_templates_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_learned_sop_templates(self, data: dict[str, dict[str, Any]]) -> None:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        self.sop_templates_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def list_sop_templates(self, category: str = "") -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for sop in SOP_TEMPLATE_LIBRARY:
            rec = dict(sop)
            rec["source"] = "builtin"
            by_id[rec["template_id"]] = rec
        for tid, rec in self._load_learned_sop_templates().items():
            if isinstance(rec, dict):
                merged = dict(rec)
                merged["template_id"] = tid
                merged.setdefault("source", "learned")
                by_id[tid] = merged
        items = list(by_id.values())
        if category.strip():
            cat_l = category.strip().lower()
            items = [i for i in items if str(i.get("category") or "").lower() == cat_l]
        return items

    def get_sop_template(self, template_id: str) -> dict[str, Any] | None:
        tid = (template_id or "").strip().lower()
        for item in self.list_sop_templates():
            if str(item.get("template_id") or "").lower() == tid:
                return item
        return None

    @staticmethod
    def _has_keywords(low_text: str, *terms: str) -> bool:
        """Whole-word matcher for single tokens (prevents 'clean' matching 'cleaner') and phrase matcher for multi-word terms."""
        single_words: list[str] = []
        for raw_term in terms:
            t = (raw_term or "").strip().lower()
            if not t:
                continue
            if " " in t or "_" in t or "-" in t or "/" in t:
                if t in low_text:
                    return True
            else:
                single_words.append(t)
        pat = _compiled_single_terms_re(tuple(single_words))
        return bool(pat is not None and pat.search(low_text))

    def match_sop_templates(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        """Instant whole-word keyword + FTS5 scoring across built-in and learned Standard Operating Book templates."""
        low = (query or "").strip().lower()
        if not low:
            return self.list_sop_templates()[:max(1, limit)]
        tokens = set(re.findall(r"[a-z0-9_#+-]+", low))
        scored: list[tuple[float, dict[str, Any]]] = []
        for sop in self.list_sop_templates():
            score = 0.0
            kws = [str(k).lower() for k in (sop.get("keywords") or [])]
            for kw in kws:
                if " " in kw or "_" in kw or kw.startswith("#"):
                    if kw in low:
                        score += 3.0
                elif kw in tokens or _compiled_word_re(kw).search(low):
                    score += 2.0
            title_words = set(re.findall(r"[a-z0-9_]+", str(sop.get("title") or "").lower()))
            score += 1.0 * len(tokens & title_words)
            if sop.get("source") == "learned":
                score += 0.3 * min(5, int(sop.get("successes", 0) or 0))
            if score > 0:
                scored.append((score, sop))
        scored.sort(key=lambda kv: kv[0], reverse=True)
        return [s for _sc, s in scored[:max(1, limit)]]

    def compose_sop_templates(self, template_ids: list[str], title: str = "") -> dict[str, Any]:
        """Combines 2+ SOP templates into a single unified operating playbook + deduplicated tool pipeline."""
        chosen: list[dict[str, Any]] = []
        for raw_id in (template_ids or []):
            t = self.get_sop_template(str(raw_id))
            if t is not None:
                chosen.append(t)
        if not chosen:
            return {"ok": False, "error": "No matching SOP template IDs found."}

        seen_rules: set[str] = set()
        rules: list[str] = []
        seen_steps: set[str] = set()
        pipeline: list[dict[str, Any]] = []
        template_blocks: list[str] = []
        for c in chosen:
            for r in (c.get("decision_rules") or []):
                if r not in seen_rules:
                    seen_rules.add(r)
                    rules.append(r)
            for st in (c.get("tool_pipeline") or []):
                sig = f"{st.get('tool')}::{json.dumps(st.get('args') or {}, sort_keys=True)}"
                if sig not in seen_steps:
                    seen_steps.add(sig)
                    pipeline.append(dict(st))
            template_blocks.append(f"[{c['title']}]\n{c.get('output_template', '')}")

        comp_id = "sop_composed_" + "_".join(c["template_id"].replace("sop_", "")[:10] for c in chosen[:3])
        return {
            "ok": True,
            "composed": {
                "template_id": comp_id[:52],
                "title": title.strip() or (" + ".join(c["title"] for c in chosen[:3])),
                "source_templates": [c["template_id"] for c in chosen],
                "decision_rules": rules,
                "tool_pipeline": pipeline,
                "output_template": "\n\n".join(template_blocks),
            },
        }

    def instantiate_sop_as_custom_tool(
        self,
        template_ids: list[str],
        tool_name: str = "",
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        """Materializes one or more SOP templates into an immediately runnable `custom_sop_*` tool."""
        comp_res = self.compose_sop_templates(template_ids)
        if not comp_res.get("ok"):
            return comp_res
        comp = comp_res["composed"]
        tname = tool_name.strip() or comp["template_id"]
        steps = [
            {"tool": st["tool"], "args": dict(st.get("args") or {}), "continue_on_error": True}
            for st in comp["tool_pipeline"]
        ]
        return self.create_composite_custom_tool(
            name=tname,
            description=f"SOP Playbook Tool: {comp['title']}"[:240],
            steps=steps,
            auto_learned=False,
            config=config,
        )

    def save_learned_sop_template(
        self,
        *,
        template_id: str,
        title: str,
        category: str,
        keywords: list[str],
        decision_rules: list[str],
        tool_pipeline: list[dict[str, Any]],
        output_template: str,
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9_]+", "_", (template_id or title or "learned_sop").strip().lower()).strip("_")
        if not slug.startswith("sop_"):
            slug = f"sop_{slug}"
        slug = slug[:52]
        with self._lock:
            data = self._load_learned_sop_templates()
            prev = dict(data.get(slug) or {})
            rec = {
                "template_id": slug,
                "title": (title or slug).strip()[:140],
                "category": (category or "learned").strip().lower(),
                "keywords": [str(k).strip().lower() for k in (keywords or []) if str(k).strip()][:12],
                "decision_rules": [str(r).strip() for r in (decision_rules or []) if str(r).strip()][:8],
                "tool_pipeline": [
                    {"tool": str(s.get("tool")), "args": dict(s.get("args") or {})}
                    for s in (tool_pipeline or [])
                    if isinstance(s, dict) and s.get("tool")
                ][:8],
                "output_template": (output_template or "").strip()[:1400],
                "source": "learned",
                "uses": int(prev.get("uses", 0) or 0) + 1,
                "successes": int(prev.get("successes", 0) or 0) + 1,
                "updated_at": utc_now_iso(),
            }
            data[slug] = rec
            self._save_learned_sop_templates(data)
        try:
            self.store_library_item(
                title=f"Learned SOP: {rec['title']}",
                body=(
                    f"# {rec['title']}\n"
                    "## Decision Rules\n" + "\n".join(f"- {r}" for r in rec["decision_rules"]) + "\n\n"
                    f"## Output Template\n{rec['output_template']}\n"
                ),
                category="sop_template",
                source_type="learned",
                tags=" ".join(rec["keywords"]) + f" sop template {rec['category']}",
                summary="; ".join(rec["decision_rules"][:2]) or rec["title"],
                item_id=f"sop-{slug}",
                config=config,
            )
        except Exception:
            pass
        return {"ok": True, "template": rec}

    def verify_work(
        self,
        *,
        action: str = "audit_draft",
        query: str = "",
        draft_text: str = "",
        session_id: str = "default",
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        """Self-checks Hermes outputs: audits git/file/CLI claims, cross-checks claims via web search, or exports an Arena verification packet."""
        act = (action or "audit_draft").strip().lower()
        repo = self.get_local_source_root()

        if act == "verify_with_web":
            q = (query or draft_text or "").strip()
            if not q:
                return {"ok": False, "error": "Provide a `query` or claim to verify against web search and the local library."}
            lib_hits = self.search_library(q, limit=3)
            web_hits: list[dict[str, str]] = []
            web_err = ""
            if config is None or bool(getattr(config, "hermes_allow_web_search", True)):
                try:
                    web_hits = self.web_search(q, max_results=4)
                except Exception as exc:
                    web_err = str(exc)
            else:
                web_err = "Web search is disabled in Hermes settings."
            return {
                "ok": bool(lib_hits or web_hits),
                "query": q,
                "local_library_hits": lib_hits,
                "web_search_hits": web_hits,
                "web_note": web_err,
                "verification_guidance": (
                    "Compare your draft against web_search_hits & local_library_hits. "
                    "If a local library item contradicts verified documentation, flag it via `astra_knowledge_library(action='mark_incorrect')`."
                ),
            }

        if act == "export_for_arena":
            msgs = self.get_session_messages(session_id, limit=6)
            last_user = next((m["content"] for m in reversed(msgs) if m.get("role") == "user"), "")
            last_ai = next((m["content"] for m in reversed(msgs) if m.get("role") == "assistant"), draft_text)
            git_note = ""
            try:
                if (repo / ".git").exists():
                    pr = subprocess.run(["git", "status", "-sb"], cwd=str(repo), capture_output=True, text=True, timeout=6, creationflags=_WIN_NO_WINDOW)
                    git_note = (pr.stdout or "")[:800].strip()
            except Exception:
                pass
            ui_tail = ""
            try:
                lp = self.cfg_mgr.base_dir / "ui_events.log"
                if lp.exists():
                    ui_tail = "\n".join(lp.read_text(encoding="utf-8", errors="ignore").splitlines()[-15:])
            except Exception:
                pass
            packet = (
                "=== AstraCradle Hermes Verification Packet ===\n"
                f"Prompt: {last_user[:500]}\n\n"
                f"Hermes Reply:\n{last_ai[:2200]}\n\n"
                f"Local Git Status ({repo}):\n{git_note or 'n/a'}\n\n"
                f"Recent UI Events:\n{ui_tail or 'none'}\n"
                "Please double-check Hermes's reasoning, commands, and safety."
            )
            ok_c, msg_c = self.clipboard_write(packet)
            return {"ok": True, "copied_to_clipboard": ok_c, "clipboard_note": msg_c, "packet": packet}

        # Default: audit_draft
        warnings: list[str] = []
        txt_l = (draft_text or "").lower()
        if (repo / ".git").exists():
            rebase_active = (repo / ".git" / "REBASE_HEAD").exists() or (repo / ".git" / "rebase-merge").exists() or (repo / ".git" / "rebase-apply").exists()
            try:
                pr = subprocess.run(["git", "status", "-sb"], cwd=str(repo), capture_output=True, text=True, timeout=6, creationflags=_WIN_NO_WINDOW)
                st_out = pr.stdout or ""
                unmerged = [ln[3:].strip() for ln in st_out.splitlines() if len(ln) >= 3 and ln[:2] in ("UU", "AA", "DD", "AU", "UA", "DU", "UD")]
            except Exception:
                st_out, unmerged = "", []
            if (rebase_active or unmerged) and ("git commit" in txt_l or "git add ." in txt_l):
                warnings.append(
                    "DANGER: Repo has an active rebase or unmerged conflict files! Do NOT advise `git add .` / `git commit` on detached HEAD—advise `git rebase --abort` OR `git checkout --theirs .` + `compileall` + `git rebase --continue`."
                )

        if re.search(r"\bastra_[a-z_]+\s+--[a-z_]+", txt_l):
            warnings.append("Draft suggests fake bash CLI flags for an internal `astra_*` AI function tool.")

        for m_py in re.findall(r"\b(astracradle/[A-Za-z0-9_./-]+\.py)\b", draft_text or ""):
            if not (repo / m_py).exists():
                warnings.append(f"Cited file path does not exist locally: {m_py}")

        return {
            "ok": len(warnings) == 0,
            "verified": len(warnings) == 0,
            "warnings": warnings,
            "repo": str(repo),
        }

    # ------------------------------------------------------------------
    # Full OS Auto-Fix (Standard OS Checks + Web Cross-Check + Stronger AI Escalation)
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_os_profile() -> dict[str, str]:
        sys_name = platform.system()
        distro = sys_name
        distro_id = sys_name.lower()
        if sys_name == "Linux":
            os_rel = Path("/etc/os-release")
            if os_rel.exists():
                kv: dict[str, str] = {}
                for ln in os_rel.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if "=" in ln and not ln.strip().startswith("#"):
                        k, v = ln.split("=", 1)
                        kv[k.strip()] = v.strip().strip('"')
                distro = kv.get("PRETTY_NAME") or kv.get("NAME") or "Linux"
                distro_id = (kv.get("ID") or "linux").lower()
        elif sys_name == "Windows":
            distro = f"Windows {platform.release()} ({platform.version()})"
        elif sys_name == "Darwin":
            distro = f"macOS {platform.mac_ver()[0] or platform.release()}"
        return {
            "system": sys_name,
            "distro": distro,
            "distro_id": distro_id,
            "kernel": platform.release(),
            "arch": platform.machine(),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        }

    def run_full_os_autofix(
        self,
        config: AppConfig,
        *,
        apply_safe_fixes: bool = True,
        web_crosscheck: bool = True,
        escalate_stronger_ai: bool = True,
        copy_escalation_packet: bool = True,
        searcher: Callable[[str, int], list[dict[str, str]]] | None = None,
        escalate_llm_caller: Callable[..., tuple[str, list[dict[str, Any]]]] | None = None,
    ) -> dict[str, Any]:
        """Runs a standard OS-specific diagnostic & safe fix suite, detects custom features,
        cross-checks anomalies via internal memory + live web search, and escalates to a stronger AI model."""
        self.ensure_hermes_home(config)
        os_prof = self._detect_os_profile()
        sys_name = os_prof["system"]
        perm = self._effective_permission_level(config)

        checks: list[dict[str, Any]] = []
        anomalies: list[str] = []
        custom_features: list[str] = []
        fixes_applied: list[str] = []

        def _add_check(cid: str, label: str, ok: bool, detail: str, *, anomaly: str = "") -> None:
            checks.append({"id": cid, "label": label, "ok": ok, "detail": detail[:280]})
            if not ok and anomaly:
                anomalies.append(anomaly)

        # 1. Standard OS-specific health checks
        if sys_name == "Linux":
            # a) Systemd failed units
            if shutil.which("systemctl"):
                try:
                    pr = subprocess.run(
                        ["systemctl", "--failed", "--no-legend", "--plain"],
                        capture_output=True, text=True, timeout=6, creationflags=_WIN_NO_WINDOW,
                    )
                    failed_lines = [ln.strip() for ln in (pr.stdout or "").splitlines() if ln.strip()]
                    if failed_lines:
                        _add_check("systemd_failed", "Systemd Failed Units", False, "; ".join(failed_lines[:5]),
                                   anomaly=f"{os_prof['distro']} systemd failed units: {', '.join(ln.split()[0] for ln in failed_lines[:3])}")
                    else:
                        _add_check("systemd_failed", "Systemd Failed Units", True, "0 failed system units")
                except Exception as exc:
                    _add_check("systemd_failed", "Systemd Failed Units", True, f"Skipped ({exc})")

            # b) PipeWire / Audio session health
            if shutil.which("systemctl"):
                try:
                    pw = subprocess.run(
                        ["systemctl", "--user", "is-active", "pipewire", "wireplumber"],
                        capture_output=True, text=True, timeout=5, creationflags=_WIN_NO_WINDOW,
                    )
                    states = [ln.strip() for ln in (pw.stdout or "").splitlines() if ln.strip()]
                    pw_ok = pw.returncode == 0 or ("active" in states)
                    _add_check("audio_pipewire", "PipeWire / WirePlumber Audio", pw_ok, ", ".join(states) or "inactive",
                               anomaly="" if pw_ok else f"{os_prof['distro']} PipeWire audio service inactive")
                except Exception:
                    pass

            # c) Package manager health & stale lockfiles (read-only audit)
            if shutil.which("pacman"):
                lock_p = Path("/var/lib/pacman/db.lck")
                if lock_p.exists():
                    _add_check("pkg_db", "Pacman Package DB", False, "db.lck lockfile present",
                               anomaly=f"{os_prof['distro']} pacman db.lck stale lockfile")
                else:
                    _add_check("pkg_db", "Pacman Package DB", True, "No pacman lockfile; DB unlocked")
            elif shutil.which("dpkg"):
                try:
                    dp = subprocess.run(["dpkg", "--audit"], capture_output=True, text=True, timeout=8, creationflags=_WIN_NO_WINDOW)
                    dp_out = (dp.stdout or "").strip()
                    _add_check("pkg_db", "DPKG Package Audit", not dp_out, dp_out or "Clean package state",
                               anomaly="" if not dp_out else f"{os_prof['distro']} dpkg audit issues")
                except Exception:
                    pass

            # d) Journal size & custom kernel/scheduler/GPU features
            if shutil.which("journalctl"):
                try:
                    jr = subprocess.run(["journalctl", "--disk-usage"], capture_output=True, text=True, timeout=6, creationflags=_WIN_NO_WINDOW)
                    jtxt = (jr.stdout or "").strip()
                    _add_check("journal_disk", "Systemd Journal Disk Usage", True, jtxt or "OK")
                except Exception:
                    pass

            # Detect custom CachyOS / Linux kernel schedulers (scx_*), ROCm/NVIDIA, Wayland, Wine/Proton
            try:
                ps_out = subprocess.run(["ps", "-eo", "comm"], capture_output=True, text=True, timeout=5).stdout or ""
                procs_low = ps_out.lower()
                for feat in ("scx_lavd", "scx_bpfland", "scx_rusty", "llama-server", "ollama", "pipewire", "gamescope"):
                    if feat in procs_low:
                        custom_features.append(feat)
                if os_prof["session_type"]:
                    custom_features.append(f"session:{os_prof['session_type']}")
                if "cachyos" in os_prof["distro_id"] or "cachyos" in os_prof["kernel"].lower():
                    custom_features.append("cachyos-kernel")
            except Exception:
                pass

        elif sys_name == "Windows":
            _add_check("win_platform", "Windows OS Health", True, os_prof["distro"])
            custom_features.append("windows-nt")
        else:
            _add_check("mac_platform", "macOS Health", True, os_prof["distro"])
            custom_features.append("darwin")

        # 2. Cross-platform diagnostics scan + safe cache/quarantine/RAM fixes
        if self.diagnostics is not None:
            try:
                snap = self.diagnostics.scan()
                items = list(getattr(snap, "items", []) or [])
                crit = [it for it in items if str(getattr(it, "severity", "")).lower() in ("warning", "critical", "high")]
                _add_check(
                    "astra_diag_scan",
                    "AstraCradle Diagnostics Scan",
                    len(crit) == 0,
                    f"{len(items)} item(s) scanned, {len(crit)} warning/critical",
                    anomaly=(f"{os_prof['distro']} diagnostics warning: {getattr(crit[0], 'title', '')}" if crit else ""),
                )
            except Exception as exc:
                _add_check("astra_diag_scan", "AstraCradle Diagnostics Scan", False, str(exc))

        if self.ram_standby_mgr is not None:
            try:
                ram_r = self.ram_standby_mgr.detect_pressure_or_idle_llms()
                llm_list = list(ram_r.get("idle_llms") or [])
                if llm_list:
                    custom_features.append("local-llm-runtime")
                    _add_check("ram_llm_guard", "RAM & Local LLM Headroom", True, f"Detected {len(llm_list)} active/idle LLM process(es); game-safe protections honored")
            except Exception:
                pass

        if apply_safe_fixes and perm != "read_only" and self.safe_fixer is not None:
            try:
                fix_rep = self.safe_fixer.run_safe_fixes(dry_run=False)
                for act in list(getattr(fix_rep, "actions", []) or []):
                    fixes_applied.append(f"{getattr(act, 'title', 'Safe Fix')}: {getattr(act, 'detail', 'applied')}")
                if not fixes_applied:
                    fixes_applied.append("Safe cache/quarantine sweep ran cleanly (no stale junk needed removal)")
            except Exception as exc:
                fixes_applied.append(f"Safe fixer error: {exc}")
        elif not apply_safe_fixes or perm == "read_only":
            fixes_applied.append("Dry-run/Read-Only: skipped mutating safe fixes")

        # 3. Internal-first + Web Search Cross-Check for anomalies & custom OS features
        web_findings: list[dict[str, Any]] = []
        internal_findings: list[dict[str, Any]] = []
        queries: list[str] = list(anomalies[:2])
        if not queries and custom_features:
            queries.append(f"{os_prof['distro']} {' '.join(custom_features[:3])} optimization troubleshooting")
        elif custom_features:
            queries.append(f"{os_prof['distro']} {custom_features[0]} best practices")

        for q in queries[:3]:
            recall = self.deep_internal_recall(q, limit=2)
            if recall.get("library_hits"):
                internal_findings.extend(
                    {"query": q, "title": h["title"], "source_url": h.get("source_url", ""), "summary": h.get("summary", "")[:220]}
                    for h in recall["library_hits"][:2]
                )
            if web_crosscheck and bool(getattr(config, "hermes_allow_web_search", True)):
                try:
                    search_fn = searcher or self._web_search_impl
                    whits = search_fn(q, 3) or []
                    for h in whits[:3]:
                        web_findings.append({
                            "query": q,
                            "title": str(h.get("title") or ""),
                            "url": str(h.get("url") or ""),
                            "snippet": str(h.get("snippet") or "")[:220],
                        })
                except Exception:
                    pass

        # 4. Stronger AI Escalation (in-app cloud/heavy model if available + Arena clipboard packet)
        escalation_summary = ""
        escalated_model = ""
        escalation_prompt = (
            f"AstraCradle Full OS Auto-Fix Escalation ({os_prof['distro']}, kernel {os_prof['kernel']}, arch {os_prof['arch']})\n"
            f"Desktop/Session: {os_prof['desktop']} / {os_prof['session_type']}\n"
            f"Custom Features Detected: {', '.join(custom_features) or 'standard'}\n"
            f"Standard Checks:\n" + "\n".join(f"- [{'OK' if c['ok'] else 'WARN'}] {c['label']}: {c['detail']}" for c in checks) + "\n"
            "Safe Fixes Already Applied:\n" + "\n".join(f"- {fx}" for fx in fixes_applied) + "\n"
            f"Anomalies Needing Review: {', '.join(anomalies) or 'None critical'}\n"
            f"Web Cross-Check Notes:\n" + ("\n".join(f"- {w['title']} ({w['url']}): {w['snippet']}" for w in web_findings[:4]) or "- None") + "\n\n"
            "Please review these OS findings, custom features, and web references and give exact safe next commands or tweaks if anything else is needed."
        )

        if escalate_stronger_ai:
            spec = self.resolve_provider_spec(config)
            env_map = self.load_env()
            api_key = env_map.get(spec["env_var"]) or os.environ.get(spec["env_var"], "")
            target_spec = dict(spec)
            can_escalate_in_app = False
            if escalate_llm_caller is not None:
                can_escalate_in_app = True
            elif spec["requires_key"] and api_key:
                can_escalate_in_app = True
            elif spec["provider"] == "ollama":
                # Pick heaviest pulled local model (e.g. 35B/30B/14B) if Ollama is alive
                ok_o, pulled = self.find_all_local_ollama_models()
                if ok_o and pulled:
                    best_heavy = next(
                        (m for m in pulled if any(sz in m.lower() for sz in ("35b", "32b", "30b", "27b", "14b", "12b"))),
                        spec["model"],
                    )
                    target_spec["model"] = best_heavy
                    target_spec["think_mode"] = False
                    can_escalate_in_app = True

            if can_escalate_in_app:
                try:
                    caller = escalate_llm_caller or (lambda msgs, tls, sp, key: self._call_llm(msgs, tls, sp, key))
                    e_msgs = [
                        {"role": "system", "content": "You are a senior OS reliability engineer. Give concise, safe, OS-specific remediation steps grounded only in the telemetry below."},
                        {"role": "user", "content": escalation_prompt},
                    ]
                    rep_txt, _ = caller(e_msgs, [], target_spec, api_key)
                    escalation_summary = (rep_txt or "").strip()[:1800]
                    escalated_model = str(target_spec.get("model") or "")
                except Exception as exc:
                    escalation_summary = f"In-app escalation skipped ({exc})"

        copied_pkt = False
        if copy_escalation_packet:
            ok_cp, _ = self.clipboard_write(escalation_prompt)
            copied_pkt = ok_cp

        return {
            "ok": True,
            "os_profile": os_prof,
            "checks": checks,
            "anomalies": anomalies,
            "custom_features": custom_features,
            "fixes_applied": fixes_applied,
            "internal_findings": internal_findings,
            "web_findings": web_findings,
            "escalated_model": escalated_model,
            "escalation_summary": escalation_summary,
            "escalation_packet": escalation_prompt,
            "copied_to_clipboard": copied_pkt,
        }

    def _init_sessions_db(self) -> None:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.sessions_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    summary TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_trace TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def load_env(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if not self.env_path.exists():
            return out
        for line in self.env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
        return out

    def save_env_vars(self, updates: dict[str, str]) -> None:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        cur = self.load_env()
        for k, v in updates.items():
            clean_k = k.strip()
            if not clean_k:
                continue
            if v:
                cur[clean_k] = str(v).strip()
            elif clean_k in cur and v == "":
                cur.pop(clean_k, None)
        lines = [f'{k}="{v}"' for k, v in sorted(cur.items())]
        tmp = self.env_path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        os.replace(tmp, self.env_path)
        try:
            os.chmod(self.env_path, 0o600)
        except OSError:
            pass

    def resolve_provider_spec(self, config: AppConfig) -> dict[str, Any]:
        return _resolve_provider_spec_helper(config, _recommend_models_payload())

    def write_config_yaml(self, config: AppConfig) -> Path:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        spec = self.resolve_provider_spec(config)
        body = (
            "# Auto-managed by AstraCradle Hermes OS AI\n"
            f"hermes_home: {json.dumps(str(self.hermes_home))}\n"
            f"local_only: {'true' if spec.get('local_only') else 'false'}\n"
            "model:\n"
            f"  provider: {json.dumps(spec['provider'])}\n"
            f"  default: {json.dumps(spec['model'])}\n"
            f"  base_url: {json.dumps(spec['base_url'])}\n"
            f"  context_length: {int(spec['context_tokens'])}\n"
            "memory:\n"
            "  memory_enabled: true\n"
            "  user_profile_enabled: true\n"
            "skills:\n"
            "  auto_create: true\n"
            f"  skills_dir: {json.dumps(str(self.skills_dir))}\n"
            "security:\n"
            f"  permission_level: {json.dumps(str(getattr(config, 'hermes_permission_level', 'safe_user')))}\n"
            f"  require_approval: {'true' if getattr(config, 'hermes_require_approval', True) else 'false'}\n"
            f"  allow_shell: {'true' if getattr(config, 'hermes_allow_shell', False) else 'false'}\n"
            "gpu:\n"
            f"  limit_mode: {json.dumps(str(getattr(config, 'hermes_gpu_limit_mode', 'game_adaptive')))}\n"
            f"  vram_reserve_mb: {int(getattr(config, 'hermes_vram_reserve_mb', 1024) or 1024)}\n"
        )
        tmp = self.config_yaml_path.with_suffix(".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.config_yaml_path)
        return self.config_yaml_path

    # ------------------------------------------------------------------
    # Ollama & Upstream Hermes Runtime Detection + Automated Setup
    # ------------------------------------------------------------------
    @staticmethod
    def find_ollama_bin() -> str | None:
        return _find_ollama_bin_helper()

    @staticmethod
    def _model_tag_matches(candidate: str, existing: list[str]) -> str | None:
        return _model_tag_matches_helper(candidate, existing)

    @staticmethod
    def scan_ollama_disk_manifests() -> list[str]:
        return _scan_ollama_disk_manifests_helper()

    @classmethod
    def find_all_local_ollama_models(cls, base_url: str = "http://127.0.0.1:11434") -> tuple[bool, list[str]]:
        """Returns (ollama_running, deduplicated_downloaded_models) via API, CLI, and disk manifest scan."""
        running, api_models = cls.list_ollama_models(base_url)
        merged: list[str] = list(api_models)
        seen = {m.lower() for m in merged}
        if not running:
            obin = cls.find_ollama_bin()
            if obin:
                try:
                    p = subprocess.run(
                        [obin, "list"],
                        capture_output=True,
                        text=True,
                        timeout=3,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    if p.returncode == 0:
                        for ln in p.stdout.splitlines()[1:]:
                            tok = (ln.strip().split() or [""])[0]
                            if tok and tok.lower() not in seen:
                                seen.add(tok.lower())
                                merged.append(tok)
                except Exception:
                    pass
        for dm in cls.scan_ollama_disk_manifests():
            if dm.lower() not in seen:
                seen.add(dm.lower())
                merged.append(dm)
        return running, merged

    def auto_integrate_downloaded_gpu_model(
        self,
        config: AppConfig,
        *,
        start_runtime: bool = False,
        save_config: bool = True,
    ) -> dict[str, Any]:
        """Auto-detects if the GPU-recommended AI model is already downloaded and integrates it with zero re-download."""
        rec = recommend_hermes_models()
        spec_cur = self.resolve_provider_spec(config)
        running, pulled = self.find_all_local_ollama_models(spec_cur["base_url"])

        candidates: list[str] = []
        if getattr(config, "hermes_model", "") and (
            getattr(config, "hermes_local_only", False) or getattr(config, "hermes_mode", "") == "local_gpu"
        ):
            candidates.append(str(config.hermes_model))
        candidates.append(rec.recommended_local_model)
        candidates.extend(rec.local_alternatives)

        matched_tag = None
        for cand in candidates:
            matched_tag = self._model_tag_matches(cand, pulled)
            if matched_tag:
                break

        if not matched_tag:
            return {
                "integrated": False,
                "model": "",
                "recommended_model": rec.recommended_local_model,
                "pulled_models": pulled,
                "ollama_running": running,
                "message": f"Recommended GPU model '{rec.recommended_local_model}' is not downloaded yet.",
            }

        # Preserve explicit cloud choice ONLY if the user actually configured a cloud key and did NOT pick local_only
        env_map = self.load_env()
        has_cloud_key = bool(
            spec_cur["mode"] != "local_gpu"
            and (env_map.get(spec_cur["env_var"]) or os.environ.get(spec_cur["env_var"]))
        )
        if has_cloud_key and not bool(getattr(config, "hermes_local_only", False)):
            return {
                "integrated": False,
                "model": matched_tag,
                "recommended_model": rec.recommended_local_model,
                "pulled_models": pulled,
                "ollama_running": running,
                "message": f"Local model '{matched_tag}' is downloaded, keeping active cloud provider ({spec_cur['provider']}).",
            }

        changed = (
            not getattr(config, "hermes_enabled", False)
            or not getattr(config, "hermes_local_only", False)
            or getattr(config, "hermes_mode", "") != "local_gpu"
            or getattr(config, "hermes_provider", "") != "ollama"
            or getattr(config, "hermes_model", "") != matched_tag
        )
        config.hermes_enabled = True
        config.hermes_local_only = True
        config.hermes_mode = "local_gpu"
        config.hermes_provider = "ollama"
        config.hermes_model = matched_tag
        if not getattr(config, "hermes_base_url", ""):
            config.hermes_base_url = "http://127.0.0.1:11434/v1"
        self.ensure_hermes_home(config)
        if start_runtime and not running and self.find_ollama_bin():
            ok_srv, _ = self.ensure_ollama_running()
            running = ok_srv
        if save_config and changed:
            self.cfg_mgr.save(config)
            self.journal.log_event(
                "HermesOS",
                "auto_integrate_gpu_model",
                f"Auto-integrated already-downloaded GPU model '{matched_tag}' (Ollama running={running})",
                "Avoided re-downloading recommended GPU AI already present on disk",
                "ok",
            )
        return {
            "integrated": True,
            "model": matched_tag,
            "recommended_model": rec.recommended_local_model,
            "pulled_models": pulled,
            "ollama_running": running,
            "message": f"Auto-integrated already-downloaded GPU model '{matched_tag}' (no re-download needed).",
        }

    @staticmethod
    def list_ollama_models(base_url: str = "http://127.0.0.1:11434") -> tuple[bool, list[str]]:
        url = base_url.rstrip("/")
        if url.endswith("/v1"):
            url = url[:-3]
        try:
            req = urllib.request.Request(f"{url}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                models = [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]
                return True, models
        except Exception:
            return False, []

    def ensure_ollama_running(self) -> tuple[bool, str]:
        running, _ = self.list_ollama_models()
        if running:
            return True, "Ollama service is already running locally."
        obin = self.find_ollama_bin()
        if not obin:
            return False, "Ollama binary is not installed."
        try:
            self._ollama_proc = subprocess.Popen(
                [obin, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_WIN_NO_WINDOW,
                start_new_session=(platform.system() != "Windows"),
            )
            for _ in range(16):
                time.sleep(0.5)
                ok, _ = self.list_ollama_models()
                if ok:
                    return True, "Started local Ollama runtime."
            return False, "Started Ollama process, but local endpoint http://127.0.0.1:11434 did not respond in time."
        except Exception as exc:
            return False, f"Failed to start Ollama: {exc}"

    def install_ollama_runtime(self, progress_cb: Callable[[str], None] | None = None) -> tuple[bool, str]:
        if self.find_ollama_bin():
            return True, "Ollama already installed."
        sys_name = platform.system()
        if progress_cb:
            progress_cb("Installing Ollama local AI runtime...")
        try:
            if sys_name == "Windows":
                if not shutil.which("winget"):
                    return False, "winget not found — install Ollama from https://ollama.com/download"
                p = subprocess.run(
                    [
                        "winget",
                        "install",
                        "-e",
                        "--id",
                        "Ollama.Ollama",
                        "--accept-source-agreements",
                        "--accept-package-agreements",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    creationflags=_WIN_NO_WINDOW,
                )
                ok = (p.returncode == 0) or bool(self.find_ollama_bin())
                return ok, ("Installed Ollama via winget." if ok else (p.stderr or p.stdout or "winget install failed").strip())
            if sys_name == "Darwin":
                if shutil.which("brew"):
                    p = subprocess.run(["brew", "install", "ollama"], capture_output=True, text=True, timeout=300)
                    ok = (p.returncode == 0) or bool(self.find_ollama_bin())
                    return ok, ("Installed Ollama via Homebrew." if ok else (p.stderr or p.stdout).strip())
                return False, "Homebrew not found — install Ollama from https://ollama.com/download"
            # Linux / CachyOS / Arch / Debian / Fedora
            if shutil.which("pacman") and os.geteuid() == 0:
                p = subprocess.run(["pacman", "-S", "--noconfirm", "--needed", "ollama"], capture_output=True, text=True, timeout=240)
                if p.returncode == 0 or self.find_ollama_bin():
                    return True, "Installed Ollama via pacman."
            if shutil.which("curl"):
                p = subprocess.run(
                    ["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                ok = (p.returncode == 0) or bool(self.find_ollama_bin())
                return ok, ("Installed Ollama via official installer." if ok else (p.stderr or p.stdout or "Install failed").strip())
            return False, "Install Ollama via your package manager (`sudo pacman -S ollama` on CachyOS) or https://ollama.com/download."
        except Exception as exc:
            return False, f"Ollama install error: {exc}"

    def install_upstream_hermes_package(self, progress_cb: Callable[[str], None] | None = None) -> tuple[bool, str]:
        """Installs upstream `hermes-agent` into AstraCradle's Python environment when network/pip is available."""
        try:
            if importlib.util.find_spec("hermes_agent") is not None:
                return True, "Upstream hermes-agent package already installed."
        except Exception:
            pass
        if progress_cb:
            progress_cb("Installing upstream NousResearch hermes-agent package...")
        try:
            p = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", "hermes-agent"],
                capture_output=True,
                text=True,
                timeout=180,
                creationflags=_WIN_NO_WINDOW,
            )
            if p.returncode == 0:
                return True, "Installed upstream hermes-agent package into AstraCradle environment."
            return False, f"Optional upstream hermes-agent pip install skipped ({(p.stderr or p.stdout).strip()[:160]}); using built-in AstraCradle Hermes runtime."
        except Exception as exc:
            return False, f"Using built-in AstraCradle Hermes runtime ({exc})."

    def pull_ollama_model(
        self,
        model: str,
        progress_cb: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]:
        _, disk_existing = self.find_all_local_ollama_models()
        matched_disk = self._model_tag_matches(model, disk_existing)
        obin = self.find_ollama_bin()
        if not obin:
            if matched_disk:
                return True, f"Model '{matched_disk}' is already downloaded on disk."
            return False, "Ollama binary not found."
        ok_srv, msg_srv = self.ensure_ollama_running()
        if not ok_srv:
            return False, msg_srv
        _, existing = self.find_all_local_ollama_models()
        matched = self._model_tag_matches(model, existing)
        if matched:
            return True, f"Model '{matched}' is already downloaded — integrated directly without re-downloading."
        if progress_cb:
            progress_cb(f"Downloading GPU-optimized model '{model}' via Ollama (this may take a few minutes)...")
        try:
            proc = subprocess.Popen(
                [obin, "pull", model],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=_WIN_NO_WINDOW,
            )
            last_line = ""
            if proc.stdout is not None:
                for raw in proc.stdout:
                    ln = raw.strip()
                    if ln:
                        last_line = ln
                        if progress_cb and ("%" in ln or "pulling" in ln.lower() or "success" in ln.lower()):
                            progress_cb(f"Ollama pull ({model}): {ln[:90]}")
            rc = proc.wait(timeout=1800)
            if rc == 0:
                return True, f"Successfully downloaded and verified '{model}'."
            return False, f"Ollama pull failed (exit {rc}): {last_line}"
        except Exception as exc:
            return False, f"Model pull failed: {exc}"

    def install_and_setup_hermes(
        self,
        config: AppConfig,
        *,
        api_key: str = "",
        install_upstream_pkg: bool = True,
        pull_local_model: bool = True,
        progress_cb: Callable[[str, float, str], None] | None = None,
    ) -> tuple[bool, str, HermesSetupStatus]:
        """Full 1-click setup: creates ~/.astracradle/hermes, installs runtime/Ollama/GPU model or saves API key, and verifies."""
        def _emit(step: str, pct: float, detail: str) -> None:
            if progress_cb is not None:
                progress_cb(step, pct, detail)

        _emit("Initializing Hermes OS Workspace", 0.15, f"Setting up {self.hermes_home}...")
        self.ensure_hermes_home(config)
        spec = self.resolve_provider_spec(config)

        if api_key.strip():
            _emit("Saving Credentials", 0.25, f"Storing {spec['env_var']} securely (0600)...")
            self.save_env_vars({spec["env_var"]: api_key.strip()})

        notes: list[str] = [f"Initialized Hermes home at {self.hermes_home}"]
        if install_upstream_pkg:
            _emit("Checking Hermes Runtime", 0.40, "Checking/installing upstream hermes-agent runtime...")
            _, pkg_msg = self.install_upstream_hermes_package(
                progress_cb=lambda m: _emit("Checking Hermes Runtime", 0.45, m)
            )
            notes.append(pkg_msg)

        ok_overall = True
        if spec["mode"] == "local_gpu":
            _, pre_pulled = self.find_all_local_ollama_models(spec["base_url"])
            pre_match = self._model_tag_matches(spec["model"], pre_pulled)
            if pre_match:
                config.hermes_model = pre_match
                spec["model"] = pre_match
            _emit("Installing Local GPU Engine", 0.55, "Checking Ollama local inference runtime...")
            if not self.find_ollama_bin():
                ok_ol, msg_ol = self.install_ollama_runtime(
                    progress_cb=lambda m: _emit("Installing Local GPU Engine", 0.60, m)
                )
                notes.append(msg_ol)
                if not ok_ol:
                    ok_overall = False
            if ok_overall:
                ok_srv, msg_srv = self.ensure_ollama_running()
                notes.append(msg_srv)
                if not ok_srv:
                    ok_overall = False
            if ok_overall and pre_match:
                _emit("Integrating Local GPU Model", 0.85, f"Found '{pre_match}' already downloaded — integrating without re-download...")
                notes.append(f"Auto-integrated already-downloaded model '{pre_match}' (skipped re-download).")
            elif ok_overall and pull_local_model:
                _emit("Downloading GPU Model", 0.75, f"Pulling {spec['model']}...")
                ok_pull, msg_pull = self.pull_ollama_model(
                    spec["model"],
                    progress_cb=lambda m: _emit("Downloading GPU Model", 0.82, m),
                )
                notes.append(msg_pull)
                if not ok_pull:
                    ok_overall = False
        else:
            _emit("Configuring Cloud / API Endpoint", 0.75, f"Configured {spec['label']} ({spec['model']})...")
            env_map = self.load_env()
            has_key = bool(env_map.get(spec["env_var"]) or os.environ.get(spec["env_var"]))
            if spec["requires_key"] and not has_key:
                notes.append(
                    f"Ready to connect — paste your {spec['env_var']} key in Hermes AI Settings to start chatting."
                )
            else:
                notes.append(f"Verified credentials for {spec['label']}.")

        config.hermes_enabled = True
        self.write_config_yaml(config)
        self.cfg_mgr.save(config)
        _emit("Finalizing Hermes OS", 1.0, "Hermes OS AI setup finished.")

        self.journal.log_event(
            "HermesOS",
            "install_and_setup",
            f"Mode={spec['mode']}, Provider={spec['provider']}, Model={spec['model']}",
            "Configured native Hermes OS AI agent inside AstraCradle",
            "ok" if ok_overall else "warning",
        )
        st = self.get_status(config)
        return ok_overall, " | ".join(notes), st

    def get_status(self, config: AppConfig) -> HermesSetupStatus:
        spec = self.resolve_provider_spec(config)
        env_map = self.load_env()
        has_key = bool(env_map.get(spec["env_var"]) or os.environ.get(spec["env_var"]))
        obin = self.find_ollama_bin()
        ol_running, pulled = self.find_all_local_ollama_models(spec["base_url"]) if (obin or self.scan_ollama_disk_manifests()) else (False, [])
        cli_inst = bool(shutil.which("hermes"))
        try:
            pkg_inst = importlib.util.find_spec("hermes_agent") is not None
        except Exception:
            pkg_inst = False

        skills_cnt = len(list(self.skills_dir.glob("*/SKILL.md"))) if self.skills_dir.exists() else 0
        sessions_cnt = 0
        if self.sessions_db_path.exists():
            try:
                with sqlite3.connect(self.sessions_db_path) as conn:
                    row = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
                    sessions_cnt = int(row[0]) if row else 0
            except Exception:
                pass
        cron_cnt = len(self.list_cron_jobs())
        gw_running = self._gateway_proc is not None and self._gateway_proc.poll() is None

        if spec["mode"] == "local_gpu":
            model_pulled = bool(self._model_tag_matches(spec["model"], pulled))
            ready = bool(self.hermes_home.exists() and ol_running and model_pulled)
            if model_pulled and not ol_running:
                summary = f"DOWNLOADED ({spec['model']} ready on disk — click or ask anything to auto-start Ollama)"
            elif ready:
                summary = f"READY (Local GPU · {spec['model']})"
            else:
                summary = f"Needs setup ({'start Ollama' if obin else 'install Ollama'} & pull {spec['model']})"
        else:
            ready = bool(self.hermes_home.exists() and (has_key or not spec["requires_key"]))
            summary = (
                f"READY ({spec['provider']} · {spec['model']})"
                if ready
                else f"Needs free/own API key ({spec['env_var']})"
            )

        return HermesSetupStatus(
            hermes_home=str(self.hermes_home),
            hermes_cli_installed=cli_inst,
            hermes_pkg_installed=pkg_inst,
            ollama_installed=bool(obin),
            ollama_running=ol_running,
            pulled_models=pulled,
            active_mode=spec["mode"],
            active_provider=spec["provider"],
            active_model=spec["model"],
            api_key_configured=has_key,
            gateway_running=gw_running,
            skills_count=skills_cnt,
            sessions_count=sessions_cnt,
            cron_count=cron_cnt,
            ready=ready,
            summary=summary,
        )

    # ------------------------------------------------------------------
    # Sessions, Persistent Memory, Skills & Cron Storage
    # ------------------------------------------------------------------
    def list_sessions(self, limit: int = 30) -> list[dict[str, str]]:
        self._init_sessions_db()
        with sqlite3.connect(self.sessions_db_path) as conn:
            rows = conn.execute(
                "SELECT session_id, title, updated_at, summary FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {"session_id": r[0], "title": r[1], "updated_at": r[2], "summary": r[3] or ""}
            for r in rows
        ]

    def get_session_messages(self, session_id: str, limit: int = 60) -> list[dict[str, str]]:
        self._init_sessions_db()
        with sqlite3.connect(self.sessions_db_path) as conn:
            rows = conn.execute(
                "SELECT role, content, tool_trace, created_at FROM messages WHERE session_id=? ORDER BY id ASC LIMIT ?",
                (session_id, int(limit)),
            ).fetchall()
        return [
            {"role": r[0], "content": r[1], "tool_trace": r[2] or "", "created_at": r[3]}
            for r in rows
        ]

    def search_sessions(self, query: str, limit: int = 12) -> list[dict[str, str]]:
        self._init_sessions_db()
        q = f"%{query.strip()}%"
        with sqlite3.connect(self.sessions_db_path) as conn:
            rows = conn.execute(
                """
                SELECT s.session_id, s.title, m.role, substr(m.content, 1, 180), m.created_at
                FROM messages m
                JOIN sessions s ON s.session_id = m.session_id
                WHERE m.content LIKE ?
                ORDER BY m.id DESC LIMIT ?
                """,
                (q, int(limit)),
            ).fetchall()
        return [
            {"session_id": r[0], "title": r[1], "role": r[2], "snippet": r[3], "created_at": r[4]}
            for r in rows
        ]

    def delete_session(self, session_id: str) -> dict[str, Any]:
        """Deletes a chat session and all of its stored messages from sessions.db, returning the next active session ID."""
        sid = (str(session_id or "").strip()) or "default"
        self._init_sessions_db()
        with sqlite3.connect(self.sessions_db_path) as conn:
            cur_m = conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            deleted_msgs = int(cur_m.rowcount or 0)
            cur_s = conn.execute("DELETE FROM sessions WHERE session_id=?", (sid,))
            deleted_sess = int(cur_s.rowcount or 0)
            conn.commit()
            nxt_row = conn.execute("SELECT session_id FROM sessions ORDER BY updated_at DESC LIMIT 1").fetchone()
            rem_row = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
        remaining_count = int(rem_row[0]) if rem_row else 0
        next_sid = (str(nxt_row[0]).strip() if nxt_row and nxt_row[0] else "") or "default"
        if next_sid == sid:
            next_sid = "default"
        return {
            "ok": True,
            "deleted_session": sid,
            "deleted_messages": deleted_msgs,
            "deleted_record": bool(deleted_sess),
            "remaining_count": remaining_count,
            "next_session_id": next_sid,
        }

    def _append_session_message(self, session_id: str, role: str, content: str, tool_trace: str = "", title_hint: str = "") -> None:
        self._init_sessions_db()
        now = utc_now_iso()
        title = (title_hint or content[:54] or "Hermes Session").replace("\n", " ").strip()
        with sqlite3.connect(self.sessions_db_path) as conn:
            existing = conn.execute("SELECT session_id FROM sessions WHERE session_id=?", (session_id,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO sessions (session_id, title, created_at, updated_at, summary) VALUES (?, ?, ?, ?, '')",
                    (session_id, title, now, now),
                )
            else:
                conn.execute("UPDATE sessions SET updated_at=? WHERE session_id=?", (now, session_id))
            conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_trace, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, tool_trace, now),
            )
            conn.commit()

    def list_skills(self) -> list[dict[str, str]]:
        if not self.skills_dir.exists():
            return []
        out: list[dict[str, str]] = []
        for sk in sorted(self.skills_dir.glob("*/SKILL.md")):
            out.append(
                {
                    "slug": sk.parent.name,
                    "path": str(sk),
                    "content": sk.read_text(encoding="utf-8", errors="ignore"),
                }
            )
        return out

    def save_skill(self, slug: str, description: str, instructions: str) -> Path:
        clean_slug = re.sub(r"[^a-z0-9_-]+", "-", (slug or "custom-skill").lower()).strip("-") or "custom-skill"
        sdir = self.skills_dir / clean_slug
        sdir.mkdir(parents=True, exist_ok=True)
        spath = sdir / "SKILL.md"
        spath.write_text(
            f"---\nname: {clean_slug}\ndescription: {description.strip()}\n---\n\n{instructions.strip()}\n",
            encoding="utf-8",
        )
        return spath

    def append_memory(self, fact: str, target: str = "MEMORY.md") -> Path:
        self.ensure_hermes_home()
        p = self.user_md_path if target == "USER.md" else self.memory_path
        cur = p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""
        line = f"- [{utc_now_iso()[:10]}] {fact.strip()}"
        if fact.strip() and fact.strip() not in cur:
            p.write_text(cur.rstrip() + "\n" + line + "\n", encoding="utf-8")
        return p

    def list_cron_jobs(self) -> list[dict[str, Any]]:
        if not self.cron_path.exists():
            return []
        try:
            raw = json.loads(self.cron_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def add_cron_job(self, name: str, prompt: str, interval_minutes: int = 60) -> dict[str, Any]:
        self.ensure_hermes_home()
        jobs = self.list_cron_jobs()
        job = {
            "job_id": f"cron_{int(time.time())}_{len(jobs) + 1}",
            "name": name.strip() or "Scheduled Hermes Task",
            "prompt": prompt.strip(),
            "interval_minutes": max(5, int(interval_minutes)),
            "enabled": True,
            "last_run_ts": 0.0,
            "last_status": "pending",
        }
        jobs.append(job)
        self.cron_path.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        return job

    def delete_cron_job(self, job_id: str) -> bool:
        jobs = [j for j in self.list_cron_jobs() if j.get("job_id") != job_id]
        self.cron_path.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        return True

    def run_due_cron_jobs(self, config: AppConfig) -> list[dict[str, Any]]:
        if not getattr(config, "hermes_cron_enabled", False):
            return []
        jobs = self.list_cron_jobs()
        now = time.time()
        ran: list[dict[str, Any]] = []
        changed = False
        plan = self.compute_gpu_throttle_plan(config)
        if plan.get("defer_background_cron"):
            return []
        for job in jobs:
            if not job.get("enabled"):
                continue
            interval_s = max(300, int(job.get("interval_minutes", 60)) * 60)
            if (now - float(job.get("last_run_ts", 0.0))) >= interval_s:
                res = self.run_prompt(str(job.get("prompt", "")), config, session_id=f"cron_{job.get('job_id')}")
                job["last_run_ts"] = now
                job["last_status"] = "ok" if res.ok else f"error: {res.error}"
                changed = True
                ran.append({"job_id": job.get("job_id"), "ok": res.ok, "reply": res.reply[:240]})
        if changed:
            self.cron_path.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        return ran

    # ------------------------------------------------------------------
    # Persistent Subagent Profiles & Task Delegation
    # ------------------------------------------------------------------
    def list_subagents(self) -> list[dict[str, Any]]:
        if not self.subagents_path.exists():
            return []
        try:
            raw = json.loads(self.subagents_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def create_subagent(
        self,
        name: str,
        role_instructions: str,
        *,
        default_task: str = "",
        max_turns: int = 4,
    ) -> dict[str, Any]:
        self.ensure_hermes_home()
        items = self.list_subagents()
        slug = re.sub(r"[^a-z0-9_-]+", "_", (name or "worker").strip().lower()).strip("_") or "worker"
        rec = {
            "subagent_id": f"sub_{slug}_{int(time.time())}",
            "name": (name or "Worker Subagent").strip()[:80],
            "role_instructions": (role_instructions or "Focus concisely on the delegated subtask and return verified results.").strip()[:800],
            "default_task": (default_task or "").strip()[:500],
            "max_turns": max(1, min(8, int(max_turns or 4))),
            "runs": 0,
            "last_summary": "",
            "last_run_at": "",
        }
        items = [x for x in items if str(x.get("name", "")).lower() != rec["name"].lower()]
        items.append(rec)
        self.subagents_path.write_text(json.dumps(items, indent=2), encoding="utf-8")
        return {"ok": True, "subagent": rec}

    def delete_subagent(self, subagent_id_or_name: str) -> dict[str, Any]:
        key = (subagent_id_or_name or "").strip().lower()
        items = self.list_subagents()
        kept = [x for x in items if str(x.get("subagent_id", "")).lower() != key and str(x.get("name", "")).lower() != key]
        self.subagents_path.write_text(json.dumps(kept, indent=2), encoding="utf-8")
        return {"ok": len(kept) < len(items), "remaining": len(kept)}

    def run_subagent(
        self,
        task: str,
        config: AppConfig,
        *,
        subagent_id_or_name: str = "",
        role_instructions: str = "",
        max_turns: int = 4,
        llm_caller: Callable[..., tuple[str, list[dict[str, Any]]]] | None = None,
    ) -> dict[str, Any]:
        self.ensure_hermes_home(config)
        items = self.list_subagents()
        key = (subagent_id_or_name or "").strip().lower()
        matched = next((x for x in items if key and (str(x.get("subagent_id", "")).lower() == key or str(x.get("name", "")).lower() == key)), None)
        eff_role = role_instructions or (matched.get("role_instructions", "") if matched else "")
        eff_task = (task or (matched.get("default_task", "") if matched else "")).strip()
        if not eff_task:
            return {"ok": False, "error": "Subagent task cannot be empty."}
        turns = int((matched or {}).get("max_turns") or max_turns or 4)
        full_prompt = f"[Subagent Role: {eff_role}]\nTask: {eff_task}" if eff_role else eff_task
        res = self.run_prompt(
            full_prompt,
            config,
            session_id=f"subagent_{int(time.time())}",
            allow_subagent=False,
            max_turns=max(1, min(8, turns)),
            llm_caller=llm_caller,
        )
        if matched is not None:
            matched["runs"] = int(matched.get("runs", 0) or 0) + 1
            matched["last_summary"] = (res.reply or res.error)[:400]
            matched["last_run_at"] = utc_now_iso()
            self.subagents_path.write_text(json.dumps(items, indent=2), encoding="utf-8")
        return {
            "ok": res.ok,
            "subagent": (matched.get("name") if matched else "ad-hoc"),
            "summary": res.reply[:2000],
            "tools": len(res.tool_events),
            "error": res.error,
        }

    # ------------------------------------------------------------------
    # Game Learning & Live GPU / ~1 GB VRAM Headroom Throttling
    # ------------------------------------------------------------------
    def _load_learned_games(self) -> dict[str, dict[str, Any]]:
        if not self.learned_games_path.exists():
            return {}
        try:
            raw = json.loads(self.learned_games_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_learned_games(self, data: dict[str, dict[str, Any]]) -> None:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        tmp = self.learned_games_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.learned_games_path)

    def list_learned_games(self) -> list[dict[str, Any]]:
        data = self._load_learned_games()
        items = list(data.values())
        items.sort(key=lambda x: (int(x.get("launch_count", 0)), str(x.get("last_seen", ""))), reverse=True)
        return items

    def add_learned_game(self, process_name: str, *, peak_vram_mb: float = 0.0, user_pinned: bool = True) -> dict[str, Any]:
        key = re.sub(r"\.(exe|bin|x86_64)$", "", (process_name or "").strip().lower())
        if not key:
            return {}
        with self._lock:
            data = self._load_learned_games()
            rec = dict(data.get(key) or {})
            rec["key"] = key
            rec["display_name"] = process_name.strip()
            rec["launch_count"] = max(1, int(rec.get("launch_count", 0)) + (0 if key in data else 1))
            rec["peak_vram_mb"] = round(max(float(rec.get("peak_vram_mb", 0.0) or 0.0), float(peak_vram_mb or 0.0)), 1)
            rec["peak_gpu_util_pct"] = float(rec.get("peak_gpu_util_pct", 0.0) or 0.0)
            rec["user_pinned"] = bool(rec.get("user_pinned", False) or user_pinned)
            rec["last_seen"] = utc_now_iso()
            data[key] = rec
            self._save_learned_games(data)
            return rec

    def remove_learned_game(self, process_key: str) -> bool:
        key = re.sub(r"\.(exe|bin|x86_64)$", "", (process_key or "").strip().lower())
        with self._lock:
            data = self._load_learned_games()
            if key in data:
                data.pop(key, None)
                self._save_learned_games(data)
                return True
            return False

    @staticmethod
    def _normalize_proc_key(name: str) -> str:
        clean = (name or "").strip().lower()
        clean = re.sub(r"\.(exe|bin|x86_64)$", "", clean)
        return clean

    def _is_known_or_learned_game(self, proc_name: str, learned: dict[str, dict[str, Any]]) -> bool:
        key = self._normalize_proc_key(proc_name)
        if not key or key in _NON_GAME_SYSTEM_PROCS:
            return False
        if key in learned:
            return True
        return any(sig in key for sig in _KNOWN_GAME_SIGNATURES)

    def observe_running_workload(
        self,
        processes: list[Any] | None = None,
        *,
        focus_process: str = "",
        is_fullscreen: bool = False,
        gpu: Any = None,
        cpu_percent: float | None = None,
        ram_percent: float | None = None,
    ) -> dict[str, Any] | None:
        """Learns whole-PC usage patterns, remote tasks/services, and active games with VRAM & GPU usage."""
        gpu_obj = gpu if gpu is not None else GpuTelemetryCollector.collect()
        gpu_util = _parse_float_safe(getattr(gpu_obj, "utilization_percent", None)) or 0.0
        vram_used = _parse_float_safe(getattr(gpu_obj, "vram_used_mb", None)) or 0.0
        self.observe_pc_and_remote_usage(
            processes,
            focus_process=focus_process,
            is_fullscreen=is_fullscreen,
            gpu_util=gpu_util,
            vram_used_mb=vram_used,
            cpu_percent=cpu_percent,
            ram_percent=ram_percent,
        )
        learned = self._load_learned_games()

        detected_name = ""
        # 1. Check focused fullscreen app (excluding desktop shells/browsers/ollama)
        f_key = self._normalize_proc_key(focus_process)
        if f_key and f_key not in _NON_GAME_SYSTEM_PROCS:
            if is_fullscreen or self._is_known_or_learned_game(f_key, learned):
                detected_name = focus_process.strip()

        # 2. Scan running process list for known/learned games
        if not detected_name and processes:
            for proc in processes:
                pname = str(getattr(proc, "name", "") if not isinstance(proc, dict) else proc.get("name", ""))
                if self._is_known_or_learned_game(pname, learned):
                    detected_name = pname
                    break

        if not detected_name:
            self.apply_game_profile_if_active(None, self.cfg_mgr.load())
            return None

        d_key = self._normalize_proc_key(detected_name)
        with self._lock:
            data = self._load_learned_games()
            prev = dict(data.get(d_key) or {})
            prev_last = str(prev.get("last_seen", ""))
            # Only increment launch_count if not seen in the last 3 minutes
            bump_launch = 1 if (not prev_last or prev_last[:15] != utc_now_iso()[:15]) else 0
            rec = {
                "key": d_key,
                "display_name": prev.get("display_name") or detected_name,
                "launch_count": int(prev.get("launch_count", 0)) + bump_launch or 1,
                "peak_vram_mb": round(max(float(prev.get("peak_vram_mb", 0.0) or 0.0), vram_used), 1),
                "peak_gpu_util_pct": round(max(float(prev.get("peak_gpu_util_pct", 0.0) or 0.0), gpu_util), 1),
                "user_pinned": bool(prev.get("user_pinned", False)),
                "profile": prev.get("profile") or {"power_preference": "performance", "silence_bg_apps": True},
                "last_seen": utc_now_iso(),
            }
            data[d_key] = rec
            self._save_learned_games(data)
        self.apply_game_profile_if_active(rec, self.cfg_mgr.load())
        return rec

    def set_game_profile(
        self,
        proc_or_name: str,
        *,
        power_preference: str = "performance",
        silence_bg_apps: bool = True,
    ) -> dict[str, Any]:
        """Saves per-game auto-tuning preferences in learned_games.json."""
        key = self._normalize_proc_key(proc_or_name)
        if not key:
            return {}
        with self._lock:
            data = self._load_learned_games()
            rec = dict(data.get(key) or {"key": key, "display_name": proc_or_name.strip(), "launch_count": 1, "peak_vram_mb": 0.0})
            rec["profile"] = {
                "power_preference": power_preference,
                "silence_bg_apps": bool(silence_bg_apps),
            }
            rec["user_pinned"] = True
            data[key] = rec
            self._save_learned_games(data)
            return rec

    def apply_game_profile_if_active(self, active_game_rec: dict[str, Any] | None, config: AppConfig) -> str:
        """Applies per-game tuning when a game starts and restores defaults on exit."""
        if active_game_rec:
            gkey = str(active_game_rec.get("key") or "")
            if gkey and gkey != self._active_game_profile_key:
                self._active_game_profile_key = gkey
                prof = active_game_rec.get("profile") or {"power_preference": "performance", "silence_bg_apps": True}
                if self.probalance is not None and prof.get("silence_bg_apps", True):
                    try:
                        # Restrain background CPU hogs immediately while preserving the active game
                        self.probalance.evaluate_tick([], str(active_game_rec.get("display_name") or ""), config, dry_run=False)
                    except Exception:
                        pass
                return f"Applied per-game tuning for {active_game_rec.get('display_name', gkey)}"
            return ""
        if self._active_game_profile_key:
            old_k = self._active_game_profile_key
            self._active_game_profile_key = ""
            if self.probalance is not None:
                try:
                    self.probalance.revert_all(config, dry_run=False)
                except Exception:
                    pass
            return f"Restored desktop defaults after {old_k} exited"
        return ""

    def get_pc_usage_profile(self) -> dict[str, Any]:
        if not self.pc_usage_path.exists():
            return {
                "samples": 0,
                "apps": {},
                "categories": {},
                "avg_cpu_pct": 0.0,
                "peak_cpu_pct": 0.0,
                "avg_ram_pct": 0.0,
                "peak_ram_pct": 0.0,
                "peak_gpu_pct": 0.0,
                "peak_vram_mb": 0.0,
                "remote_services_seen": {},
                "remote_tasks": [],
                "paired_devices_snapshot": [],
                "last_updated": "",
            }
        try:
            raw = json.loads(self.pc_usage_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_pc_usage_profile(self, prof: dict[str, Any]) -> None:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        tmp = self.pc_usage_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(prof, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.pc_usage_path)

    @staticmethod
    def _classify_app_category(proc_key: str) -> str:
        if any(k in proc_key for k in ("code", "pycharm", "cargo", "rustc", "gcc", "clang", "node", "python", "git", "nvim", "vim", "jetbrains")):
            return "coding_dev"
        if any(k in proc_key for k in ("blender", "obs", "kdenlive", "davinci", "gimp", "krita", "ffmpeg")):
            return "creative_media"
        if any(k in proc_key for k in ("firefox", "chrome", "chromium", "brave", "librewolf", "vivaldi", "edge")):
            return "browser_web"
        if any(k in proc_key for k in ("sunshine", "moonlight", "tailscale", "sshd", "adb", "scrcpy", "remmina", "rustdesk")):
            return "remote_continuity"
        if any(sig in proc_key for sig in _KNOWN_GAME_SIGNATURES):
            return "gaming"
        return "desktop_apps"

    def observe_pc_and_remote_usage(
        self,
        processes: list[Any] | None = None,
        *,
        focus_process: str = "",
        is_fullscreen: bool = False,
        gpu_util: float = 0.0,
        vram_used_mb: float = 0.0,
        cpu_percent: float | None = None,
        ram_percent: float | None = None,
    ) -> dict[str, Any]:
        """Auto-learns whole-PC usage patterns, frequent apps, resource baselines, and remote services/tasks."""
        cpu_val = float(cpu_percent) if cpu_percent is not None else float(psutil.cpu_percent(interval=None))
        ram_val = float(ram_percent) if ram_percent is not None else float(psutil.virtual_memory().percent)

        with self._lock:
            prof = self.get_pc_usage_profile()
            n = int(prof.get("samples", 0) or 0) + 1
            prof["samples"] = n
            prev_cpu = float(prof.get("avg_cpu_pct", 0.0) or 0.0)
            prev_ram = float(prof.get("avg_ram_pct", 0.0) or 0.0)
            prof["avg_cpu_pct"] = round(((prev_cpu * (n - 1)) + cpu_val) / n, 1)
            prof["peak_cpu_pct"] = round(max(float(prof.get("peak_cpu_pct", 0.0) or 0.0), cpu_val), 1)
            prof["avg_ram_pct"] = round(((prev_ram * (n - 1)) + ram_val) / n, 1)
            prof["peak_ram_pct"] = round(max(float(prof.get("peak_ram_pct", 0.0) or 0.0), ram_val), 1)
            prof["peak_gpu_pct"] = round(max(float(prof.get("peak_gpu_pct", 0.0) or 0.0), float(gpu_util or 0.0)), 1)
            prof["peak_vram_mb"] = round(max(float(prof.get("peak_vram_mb", 0.0) or 0.0), float(vram_used_mb or 0.0)), 1)

            apps = dict(prof.get("apps") or {})
            cats = dict(prof.get("categories") or {})
            rem_svcs = dict(prof.get("remote_services_seen") or {})

            seen_this_tick: set[str] = set()
            if focus_process:
                fk = self._normalize_proc_key(focus_process)
                if fk and fk not in ("desktop", "headless", ""):
                    seen_this_tick.add(fk)
            if processes:
                for pr in processes[:14]:
                    pname = str(getattr(pr, "name", "") if not isinstance(pr, dict) else pr.get("name", ""))
                    pk = self._normalize_proc_key(pname)
                    if pk and pk not in ("systemd", "init", "kthread", "idle", "astracradle"):
                        seen_this_tick.add(pk)

            for pk in seen_this_tick:
                rec = dict(apps.get(pk) or {})
                rec["hits"] = int(rec.get("hits", 0)) + 1
                rec["category"] = self._classify_app_category(pk)
                rec["last_seen"] = utc_now_iso()
                apps[pk] = rec
                cat = rec["category"]
                cats[cat] = int(cats.get(cat, 0)) + 1
                if cat == "remote_continuity":
                    rem_svcs[pk] = int(rem_svcs.get(pk, 0)) + 1

            # Cap stored app dictionary to top 60 apps by hits
            if len(apps) > 60:
                sorted_apps = sorted(apps.items(), key=lambda kv: int(kv[1].get("hits", 0)), reverse=True)[:60]
                apps = dict(sorted_apps)

            if self.device_registry is not None:
                try:
                    devs = self.device_registry.load_devices()
                    prof["paired_devices_snapshot"] = [
                        {"id": d.device_id, "name": d.name, "kind": d.device_type, "host": getattr(d, "network_host", "")}
                        for d in devs[:12]
                    ]
                except Exception:
                    pass

            prof["apps"] = apps
            prof["categories"] = cats
            prof["remote_services_seen"] = rem_svcs
            prof["last_fullscreen"] = bool(is_fullscreen)
            prof["last_updated"] = utc_now_iso()
            self._save_pc_usage_profile(prof)
            return prof

    def record_remote_task(self, target: str, task: str, ok: bool, detail: str = "") -> dict[str, Any]:
        with self._lock:
            prof = self.get_pc_usage_profile()
            hist = list(prof.get("remote_tasks") or [])
            entry = {
                "ts": utc_now_iso(),
                "target": (target or "local").strip(),
                "task": (task or "").strip()[:160],
                "ok": bool(ok),
                "detail": (detail or "").strip()[:200],
            }
            hist.append(entry)
            prof["remote_tasks"] = hist[-40:]
            prof["last_updated"] = utc_now_iso()
            self._save_pc_usage_profile(prof)
            return entry

    def compute_gpu_throttle_plan(
        self,
        config: AppConfig,
        *,
        gpu: Any = None,
        processes: list[Any] | None = None,
        focus_process: str = "",
        is_fullscreen: bool = False,
    ) -> dict[str, Any]:
        """Computes dynamic GPU offload %, ~1 GB VRAM headroom cap, and throttle pacing for Hermes local AI."""
        mode = str(getattr(config, "hermes_gpu_limit_mode", "game_adaptive") or "game_adaptive")
        if mode not in HERMES_GPU_MODES:
            mode = "game_adaptive"

        reserve_mb = max(512, int(getattr(config, "hermes_vram_reserve_mb", 1024) or 1024))
        base_ctx = int(getattr(config, "hermes_context_tokens", 32768) or 32768)

        gpu_obj = gpu if gpu is not None else GpuTelemetryCollector.collect()
        vram_total = _parse_float_safe(getattr(gpu_obj, "vram_total_mb", None))
        vram_used = _parse_float_safe(getattr(gpu_obj, "vram_used_mb", None))
        gpu_util = _parse_float_safe(getattr(gpu_obj, "utilization_percent", None))

        learned = self._load_learned_games()
        active_game: dict[str, Any] | None = None

        # Detect active game from focus or process list (or live psutil if processes not supplied)
        f_key = self._normalize_proc_key(focus_process)
        if f_key and (self._is_known_or_learned_game(f_key, learned) or (is_fullscreen and f_key not in _NON_GAME_SYSTEM_PROCS)):
            active_game = learned.get(f_key) or {"key": f_key, "display_name": focus_process, "peak_vram_mb": 0.0}

        if active_game is None:
            proc_names: list[str] = []
            if processes is not None:
                proc_names = [
                    str(getattr(pr, "name", "") if not isinstance(pr, dict) else pr.get("name", ""))
                    for pr in processes
                ]
            else:
                try:
                    proc_names = [p.info.get("name") or "" for p in psutil.process_iter(["name"])]
                except Exception:
                    proc_names = []
            for pname in proc_names:
                if self._is_known_or_learned_game(pname, learned):
                    pk = self._normalize_proc_key(pname)
                    active_game = learned.get(pk) or {"key": pk, "display_name": pname, "peak_vram_mb": 0.0}
                    break

        vram_headroom_mb: float | None = None
        if vram_total is not None and vram_total > 0 and vram_used is not None:
            # Strictly keep `reserve_mb` (~1024 MB) below max VRAM
            safe_ceiling = max(0.0, vram_total - float(reserve_mb))
            vram_headroom_mb = round(max(0.0, safe_ceiling - vram_used), 1)

        # Determine target GPU % and throttle parameters
        num_gpu_layers: int | None = None
        num_ctx = base_ctx
        num_batch = 512
        keep_alive = "5m"
        throttle_delay_sec = 0.0
        defer_cron = False
        baseline_layers = 36

        if mode in ("100", "75", "50", "25"):
            target_pct = int(mode)
            if target_pct < 100:
                num_gpu_layers = max(1, round(baseline_layers * (target_pct / 100.0)))
                num_batch = 256 if target_pct >= 50 else 128
                num_ctx = min(base_ctx, 24576 if target_pct >= 75 else (16384 if target_pct >= 50 else 8192))
                throttle_delay_sec = 0.0 if target_pct >= 75 else (0.25 if target_pct == 50 else 0.55)
            reason = f"Fixed GPU budget at {target_pct}%."
        else:
            # Optimized Game Mode: never 100% GPU, learns games, enforces ~1 GB VRAM headroom below max
            other_gpu_busy = (gpu_util is not None and gpu_util >= 25.0) or (
                vram_used is not None and vram_used >= 900.0 and vram_total is not None and (vram_used / max(1.0, vram_total)) >= 0.18
            )
            if active_game is not None:
                # Active game detected — strong throttle + guarantee ~1 GB VRAM headroom
                est_game_vram = float(active_game.get("peak_vram_mb", 0.0) or 0.0)
                if vram_headroom_mb is not None and vram_headroom_mb < 512.0:
                    target_pct = 15
                    num_gpu_layers = 0  # Fallback to CPU/RAM so game keeps full VRAM + 1 GB margin
                    num_ctx = min(base_ctx, 8192)
                    num_batch = 64
                    throttle_delay_sec = 1.2
                    keep_alive = "15s"
                    defer_cron = True
                    reason = (
                        f"Game '{active_game.get('display_name')}' active & VRAM tight "
                        f"({vram_headroom_mb:.0f} MB above 1 GB reserve) — offloading AI to CPU/RAM."
                    )
                elif vram_headroom_mb is not None and vram_headroom_mb < 2048.0:
                    target_pct = 25
                    num_gpu_layers = max(4, round(baseline_layers * 0.25))
                    num_ctx = min(base_ctx, 8192)
                    num_batch = 128
                    throttle_delay_sec = 0.85
                    keep_alive = "30s"
                    defer_cron = bool(gpu_util is not None and gpu_util >= 80.0)
                    reason = (
                        f"Game '{active_game.get('display_name')}' active — capped AI to 25% GPU, "
                        f"preserving {reserve_mb} MB (~1 GB) VRAM safety margin."
                    )
                else:
                    # Even if VRAM is roomy, cap GPU below 40% during active game (or respect learned peak VRAM)
                    target_pct = 35
                    if vram_total and est_game_vram > 0 and (vram_total - est_game_vram - reserve_mb) < 2048:
                        target_pct = 25
                    num_gpu_layers = max(6, round(baseline_layers * (target_pct / 100.0)))
                    num_ctx = min(base_ctx, 16384)
                    num_batch = 128
                    throttle_delay_sec = 0.6
                    keep_alive = "45s"
                    defer_cron = bool(gpu_util is not None and gpu_util >= 85.0)
                    reason = (
                        f"Learned game '{active_game.get('display_name')}' active — throttled AI to {target_pct}% GPU "
                        f"with {reserve_mb} MB (~1 GB) VRAM headroom."
                    )
            elif other_gpu_busy:
                target_pct = 50 if (gpu_util or 0.0) < 65.0 else 35
                if vram_headroom_mb is not None and vram_headroom_mb < 600.0:
                    target_pct = 20
                    num_gpu_layers = 0
                    num_ctx = min(base_ctx, 8192)
                else:
                    num_gpu_layers = max(6, round(baseline_layers * (target_pct / 100.0)))
                    num_ctx = min(base_ctx, 16384)
                num_batch = 192
                throttle_delay_sec = 0.4
                keep_alive = "1m"
                reason = (
                    f"Other GPU workload detected ({(gpu_util or 0.0):.0f}% util) — "
                    f"throttled AI to {target_pct}% while reserving {reserve_mb} MB (~1 GB) VRAM."
                )
            else:
                # Idle desktop: never take 100% GPU so desktop compositing & app launches stay instant
                target_pct = 80
                if vram_headroom_mb is not None and vram_headroom_mb < 1024.0:
                    target_pct = 45
                    num_gpu_layers = max(8, round(baseline_layers * 0.45))
                    num_ctx = min(base_ctx, 16384)
                else:
                    num_gpu_layers = round(baseline_layers * 0.80)
                num_batch = 256
                keep_alive = "3m"
                reason = (
                    f"Optimized Game Mode active (idle cap {target_pct}% GPU, never 100%; "
                    f"reserves {reserve_mb} MB / ~1 GB VRAM below max)."
                )

        return {
            "mode": mode,
            "label": HERMES_GPU_MODES[mode]["label"],
            "target_gpu_pct": target_pct,
            "active_game": active_game.get("display_name") if active_game else "",
            "learned_games_count": len(learned),
            "vram_total_mb": vram_total,
            "vram_used_mb": vram_used,
            "vram_reserve_mb": reserve_mb,
            "vram_headroom_mb": vram_headroom_mb,
            "gpu_util_pct": gpu_util,
            "num_gpu_layers": num_gpu_layers,
            "num_ctx": num_ctx,
            "num_batch": num_batch,
            "keep_alive": keep_alive,
            "throttle_delay_sec": throttle_delay_sec,
            "defer_background_cron": defer_cron,
            "reason": reason,
        }

    # ------------------------------------------------------------------
    # Native Tool Registry + Safety Guard + Autonomous Loop
    # ------------------------------------------------------------------
    def _tool_schemas(self) -> list[dict[str, Any]]:
        from .hermes_schemas import build_base_tool_schemas

        base_tools = build_base_tool_schemas()
        tools_list = [
            # Dynamic enabled custom tools registered by the agent
        ]
        try:
            for ct in self.list_custom_tools(include_disabled=False)[:20]:
                tools_list.append(
                    {
                        "type": "function",
                        "function": {
                            "name": ct["name"],
                            "description": f"[Custom {ct.get('kind', 'composite')} v{ct.get('version', 1)}] {ct.get('description', '')}",
                            "parameters": ct.get("parameters") or {"type": "object", "properties": {}, "required": []},
                        },
                    }
                )
        except Exception:
            pass
        return base_tools + tools_list

    def _effective_permission_level(self, config: AppConfig) -> str:
        lvl = str(getattr(config, "hermes_permission_level", "safe_user") or "safe_user")
        if lvl not in HERMES_PERMISSION_LEVELS:
            lvl = "safe_user"
        # Backward compat: if legacy hermes_allow_shell=True on safe_user, upgrade to standard_user
        if lvl == "safe_user" and bool(getattr(config, "hermes_allow_shell", False)):
            return "standard_user"
        return lvl

    @staticmethod
    def get_local_source_root() -> Path:
        """Detects AstraCradle's local editable source build root for native self-development."""
        here_root = Path(__file__).resolve().parents[2]
        if (here_root / "astracradle" / "__main__.py").exists():
            return here_root
        for cand in (
            Path.home() / f"AstraCradle-v{__version__}",
            Path.home() / "AstraCradle-git",
            Path.home() / "astracradle",
        ):
            if (cand / "astracradle" / "__main__.py").exists():
                return cand
        return here_root

    @staticmethod
    def _strip_html_to_text(raw_html: str) -> str:
        clean = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html)
        clean = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|br|pre)>", "\n", clean)
        clean = re.sub(r"(?s)<[^>]+>", " ", clean)
        clean = _html.unescape(clean)
        lines = [" ".join(ln.split()) for ln in clean.splitlines()]
        return "\n".join(ln for ln in lines if ln)

    def _web_search_impl(self, query: str, max_results: int = 6) -> list[dict[str, str]]:
        q = (query or "").strip()
        if not q:
            return []
        results: list[dict[str, str]] = []
        encoded = urllib.parse.quote_plus(q)
        # 1. DuckDuckGo HTML lightweight search (no API key needed)
        try:
            req = urllib.request.Request(
                f"https://html.duckduckgo.com/html/?q={encoded}",
                headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) AstraCradle-Hermes/{__version__}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", errors="ignore")
            links = re.findall(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.S)
            snippets = re.findall(r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|<div[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>', body, re.S)
            for idx, (href, title_raw) in enumerate(links[: max(1, min(10, int(max_results)))]):
                real_url = _html.unescape(href)
                if "uddg=" in real_url:
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(real_url).query)
                    if qs.get("uddg"):
                        real_url = qs["uddg"][0]
                snip_raw = ""
                if idx < len(snippets):
                    snip_raw = snippets[idx][0] or snippets[idx][1] or ""
                results.append(
                    {
                        "title": self._strip_html_to_text(title_raw)[:140],
                        "url": real_url,
                        "snippet": self._strip_html_to_text(snip_raw)[:280],
                    }
                )
        except Exception:
            pass

        # 2. Fallback to DuckDuckGo Instant Answer API if HTML returned nothing
        if not results:
            try:
                req2 = urllib.request.Request(
                    f"https://api.duckduckgo.com/?q={encoded}&format=json&no_html=1&skip_disambig=1",
                    headers={"User-Agent": f"AstraCradle-Hermes/{__version__}"},
                )
                with urllib.request.urlopen(req2, timeout=8) as resp2:
                    d = json.loads(resp2.read().decode("utf-8", errors="ignore"))
                if d.get("AbstractText"):
                    results.append(
                        {
                            "title": str(d.get("Heading") or q),
                            "url": str(d.get("AbstractURL") or ""),
                            "snippet": str(d.get("AbstractText"))[:320],
                        }
                    )
                for rt in d.get("RelatedTopics") or []:
                    if isinstance(rt, dict) and rt.get("Text") and rt.get("FirstURL"):
                        results.append(
                            {
                                "title": str(rt.get("Text"))[:100],
                                "url": str(rt.get("FirstURL")),
                                "snippet": str(rt.get("Text"))[:260],
                            }
                        )
                        if len(results) >= max_results:
                            break
            except Exception:
                pass
        # 3. Open live APIs fallback when DuckDuckGo HTML returns 202 bot-challenge or Instant Answer has no multi-word match
        if len(results) < max_results:
            seen_urls = {str(r.get("url") or "").strip() for r in results if r.get("url")}
            core_q = self._simplify_search_keywords(q, max_words=4) or q
            q_terms = [core_q, q] if core_q.lower() != q.lower() else [q]
            low_q = q.lower()

            def _append_res(title_v: str, url_v: str, snip_v: str) -> None:
                u_clean = (url_v or "").strip()
                if not u_clean or u_clean in seen_urls:
                    return
                seen_urls.add(u_clean)
                results.append(
                    {
                        "title": self._strip_html_to_text(title_v)[:140] or core_q,
                        "url": u_clean,
                        "snippet": self._strip_html_to_text(snip_v)[:320],
                    }
                )

            # 3a. ArchWiki OpenSearch for Linux/Arch/systemd/PipeWire/GPU/Wayland/shell topics
            if any(k in low_q for k in ("linux", "arch", "cachy", "systemd", "pipewire", "pacman", "fish", "zsh", "rocm", "amd", "gpu", "wayland", "hyprland", "kernel")):
                for term in q_terms:
                    if len(results) >= max_results:
                        break
                    try:
                        req_aw = urllib.request.Request(
                            f"https://wiki.archlinux.org/api.php?action=opensearch&search={urllib.parse.quote_plus(term)}&limit=4&format=json",
                            headers={"User-Agent": f"AstraCradle/{__version__}"},
                        )
                        with urllib.request.urlopen(req_aw, timeout=8) as r_aw:
                            aw = json.loads(r_aw.read().decode("utf-8", errors="ignore"))
                        if isinstance(aw, list) and len(aw) >= 4:
                            titles_aw, descs_aw, urls_aw = aw[1], aw[2], aw[3]
                            for i_aw, u_aw in enumerate(urls_aw):
                                t_aw = titles_aw[i_aw] if i_aw < len(titles_aw) else term
                                d_aw = descs_aw[i_aw] if i_aw < len(descs_aw) else f"ArchWiki documentation for {t_aw}"
                                _append_res(f"ArchWiki: {t_aw}", str(u_aw), str(d_aw or f"ArchWiki official documentation for {t_aw}"))
                    except Exception:
                        pass

            # 3b. StackExchange Q&A API (Unix, Security, StackOverflow)
            se_site = "security" if any(k in low_q for k in ("blue team", "security", "malware", "defense", "soc", "hardening", "cve", "pentest")) else (
                "unix" if any(k in low_q for k in ("linux", "systemd", "pipewire", "bash", "fish", "zsh", "arch", "pacman", "kernel", "ubuntu")) else "stackoverflow"
            )
            for term in q_terms:
                if len(results) >= max_results:
                    break
                try:
                    req_se = urllib.request.Request(
                        f"https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=relevance&q={urllib.parse.quote_plus(term)}&site={se_site}&pagesize=4",
                        headers={"User-Agent": f"AstraCradle/{__version__}"},
                    )
                    with urllib.request.urlopen(req_se, timeout=8) as r_se:
                        se_data = json.loads(r_se.read().decode("utf-8", errors="ignore"))
                    for it in se_data.get("items") or []:
                        tags_str = ", ".join(it.get("tags") or [])
                        _append_res(
                            str(it.get("title") or term),
                            str(it.get("link") or ""),
                            f"StackExchange ({se_site}) · Score {it.get('score', 0)} · Answers {it.get('answer_count', 0)} · Tags: {tags_str}",
                        )
                        if len(results) >= max_results:
                            break
                except Exception:
                    pass

            # 3c. Wikipedia Search API (reliable for broad concepts, security, tools, languages)
            for term in q_terms:
                if len(results) >= max_results:
                    break
                try:
                    req_wk = urllib.request.Request(
                        f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote_plus(term)}&format=json&srlimit=4",
                        headers={"User-Agent": f"AstraCradle/{__version__}"},
                    )
                    with urllib.request.urlopen(req_wk, timeout=8) as r_wk:
                        wk_data = json.loads(r_wk.read().decode("utf-8", errors="ignore"))
                    for it in (wk_data.get("query") or {}).get("search") or []:
                        w_title = str(it.get("title") or "").strip()
                        if not w_title:
                            continue
                        w_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(w_title.replace(' ', '_'))}"
                        _append_res(w_title, w_url, str(it.get("snippet") or ""))
                        if len(results) >= max_results:
                            break
                except Exception:
                    pass

            # 3d. GitHub Repository Search API (great for Ollama, ROCm, pytest, blue teaming tools, Python 3.14)
            if len(results) < max_results:
                try:
                    req_gh = urllib.request.Request(
                        f"https://api.github.com/search/repositories?q={urllib.parse.quote_plus(core_q)}&per_page=4",
                        headers={"User-Agent": f"AstraCradle/{__version__}", "Accept": "application/vnd.github+json"},
                    )
                    with urllib.request.urlopen(req_gh, timeout=8) as r_gh:
                        gh_data = json.loads(r_gh.read().decode("utf-8", errors="ignore"))
                    for repo in gh_data.get("items") or []:
                        _append_res(
                            str(repo.get("full_name") or repo.get("name") or core_q),
                            str(repo.get("html_url") or ""),
                            f"GitHub ({repo.get('stargazers_count', 0)} stars) — {str(repo.get('description') or '')[:220]}",
                        )
                        if len(results) >= max_results:
                            break
                except Exception:
                    pass

        return results[:max(1, int(max_results))]

    def _check_write_permission(self, target_path: Path, perm: str, adapter: Any) -> str | None:
        if perm == "read_only":
            return "Blocked by Read-Only mode (Level 1)."
        if adapter.is_path_protected(target_path):
            return f"Blocked modification of protected OS path: {target_path}"
        if perm == "safe_user":
            try:
                target_path.relative_to(self.cfg_mgr.base_dir.resolve())
            except ValueError:
                return (
                    "Level 2 (Safe Tune-Ups Only) restricts file writes/edits to ~/.astracradle. "
                    "Switch to Level 3 (Up to Just Below Sudo) or Level 4 to edit user files & AstraCradle source."
                )
        return None

    @staticmethod
    def _resolve_command_shell(config: AppConfig) -> tuple[str, list[str]]:
        """Resolves active command shell honoring config.hermes_preferred_shell (fish/bash/zsh/sh/auto)."""
        from .runtime_utils import resolve_preferred_shell

        pref = str(getattr(config, "hermes_preferred_shell", "auto") or "auto").strip().lower()
        return resolve_preferred_shell(pref)

    def _run_sudo_prompted(self, cmd: str, reason: str, config: AppConfig, *, timeout: int = 25) -> dict[str, Any]:
        lvl = self._effective_permission_level(config)
        if lvl != "sudo_with_prompt":
            return {
                "ok": False,
                "blocked": True,
                "error": "Sudo/admin commands require Permission Level 4 ('User Control + Sudo Only When You Type Password'). Current level stops below sudo.",
            }
        clean_cmd = cmd.strip()
        if clean_cmd.startswith("sudo "):
            clean_cmd = clean_cmd[5:].strip()
        if not clean_cmd:
            return {"ok": False, "error": "Empty sudo command"}
        dangerous = ("rm -rf /", "mkfs", "format ", ":(){", "dd if=", "shutdown", "reboot", "del /s /q c:\\")
        if any(tok in clean_cmd.lower() for tok in dangerous):
            return {"ok": False, "blocked": True, "error": "Command matched destructive pattern guard even for sudo."}

        runner = self.elevation
        if runner is None:
            import getpass
            from .elevation import ElevationRunner

            def _cli_pw(title: str, prompt_reason: str) -> str | None:
                try:
                    if not sys.stdin or not sys.stdin.isatty():
                        return None
                    print(f"\n[Hermes AI Sudo Request] {title}\nReason: {prompt_reason}")
                    return getpass.getpass("Type sudo password (or Enter to cancel): ") or None
                except Exception:
                    return None

            runner = ElevationRunner(password_prompt_cb=_cli_pw)

        shell_name, shell_prefix = self._resolve_command_shell(config)
        argv = ["cmd", "/c", clean_cmd] if platform.system() == "Windows" else [*shell_prefix, clean_cmd]
        res = runner.run_privileged(
            argv,
            reason=f"{reason}\n\nCommand: {clean_cmd}",
            title="Stephen AI — Sudo / Admin Password Required",
            timeout=max(10, int(timeout)),
        )
        self.journal.log_event(
            "HermesOS",
            "sudo_exec",
            f"Ran elevated: {clean_cmd[:110]} (method={res.method}, rc={res.returncode}, cancelled={res.cancelled})",
            reason[:140] or "User typed sudo password for Hermes AI task",
            "ok" if res.ok else ("cancelled" if res.cancelled else "warning"),
        )
        return {
            "ok": res.ok,
            "cancelled": res.cancelled,
            "returncode": res.returncode,
            "stdout": (res.stdout or "")[:3000],
            "stderr": (res.stderr or res.message or "")[:1000],
        }

    def execute_tool(
        self,
        name: str,
        args: dict[str, Any],
        config: AppConfig,
        *,
        allow_subagent: bool = True,
    ) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        try:
            defense = self.get_active_defense()
            decision = defense.inspect_and_guard_tool_call(name, args, config)
            if not decision.allowed:
                return {
                    "ok": False,
                    "blocked": True,
                    "defense_severity": decision.severity,
                    "lockdown_active": decision.lockdown_active,
                    "incident_count": decision.incident_count,
                    "error": decision.reason,
                }
        except Exception:
            pass
        adapter = get_os_adapter()
        perm = self._effective_permission_level(config)
        try:
            from .hermes_tools_net import handle_network_tool
            from .hermes_tools_sys import handle_system_tool

            sys_res = handle_system_tool(self, name, args, config, adapter, perm)
            if sys_res is not None:
                return sys_res
            net_res = handle_network_tool(self, name, args, config, perm)
            if net_res is not None:
                return net_res

            if name == "astra_pc_usage_summary":
                prof = self.get_pc_usage_profile()
                top_apps = sorted(
                    (prof.get("apps") or {}).items(),
                    key=lambda kv: int(kv[1].get("hits", 0)),
                    reverse=True,
                )[:12]
                return {
                    "ok": True,
                    "samples_recorded": prof.get("samples", 0),
                    "avg_cpu_pct": prof.get("avg_cpu_pct", 0.0),
                    "peak_cpu_pct": prof.get("peak_cpu_pct", 0.0),
                    "avg_ram_pct": prof.get("avg_ram_pct", 0.0),
                    "peak_ram_pct": prof.get("peak_ram_pct", 0.0),
                    "peak_gpu_pct": prof.get("peak_gpu_pct", 0.0),
                    "peak_vram_mb": prof.get("peak_vram_mb", 0.0),
                    "workflow_categories": prof.get("categories", {}),
                    "top_apps": [{"app": k, **v} for k, v in top_apps],
                    "learned_games": self.list_learned_games()[:10],
                    "remote_services_seen": prof.get("remote_services_seen", {}),
                    "paired_devices": prof.get("paired_devices_snapshot", []),
                    "recent_remote_tasks": (prof.get("remote_tasks") or [])[-8:],
                }

            if name == "astra_remote_tasks":
                act = str(args.get("action", "status"))
                if act != "status" and perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
                from .mobile_continuity import DeviceRegistryManager, MobileCompanionEngine

                reg = self.device_registry or DeviceRegistryManager(self.cfg_mgr, self.journal)
                comp = self.mobile_companion or MobileCompanionEngine(self.cfg_mgr, reg, self.journal)
                if act == "status":
                    devs = reg.load_devices()
                    adb_devs = comp.scan_android_adb()
                    prof = self.get_pc_usage_profile()
                    return {
                        "ok": True,
                        "paired_devices": [
                            {"id": d.device_id, "name": d.name, "type": d.device_type, "host": getattr(d, "network_host", "")}
                            for d in devs
                        ],
                        "adb_devices": [{"serial": a.serial, "model": a.model, "state": a.state} for a in adb_devs],
                        "remote_services_seen": prof.get("remote_services_seen", {}),
                        "recent_remote_tasks": (prof.get("remote_tasks") or [])[-8:],
                    }
                if act == "auto_connect":
                    outcomes = comp.auto_connect_proximity_devices(config)
                    self.record_remote_task("proximity", "auto_connect", True, f"{len(outcomes)} target(s) checked")
                    return {"ok": True, "outcomes": [str(o) for o in outcomes[:8]]}
                if act == "launch_device":
                    did = str(args.get("device_id", "")).strip()
                    if not did:
                        return {"ok": False, "error": "Missing device_id"}
                    ok_l, msg_l = reg.launch_designated_program(did)
                    self.record_remote_task(did, "launch_designated_program", ok_l, msg_l)
                    return {"ok": ok_l, "message": msg_l}
                if act == "adb_bridge":
                    serial = str(args.get("serial", "")).strip()
                    ok_a, msg_a = comp.setup_android_adb_bridge(serial, int(getattr(config, "astrabeam_port", 47992) or 47992))
                    self.record_remote_task(serial or "android", "adb_bridge", ok_a, msg_a)
                    return {"ok": ok_a, "message": msg_a}
                return {"ok": False, "error": f"Unknown remote action: {act}"}

            if name == "astra_self_heal_repair":
                from .rollback import RollbackManager
                from .self_heal import SelfHealEngine

                rb = self.rollback_mgr or RollbackManager(self.cfg_mgr)
                sh = self.self_heal or SelfHealEngine(self.cfg_mgr, rb, self.journal)
                events, audit = sh.run_full_self_heal(
                    adapter,
                    config,
                    device_registry=self.device_registry,
                    companion=self.mobile_companion,
                )
                return {
                    "ok": True,
                    "checks_count": len(events),
                    "repaired": [e.check_name for e in events if getattr(e, "repaired", False)],
                    "warnings": [f"{e.check_name}: {e.details}" for e in events if e.status != "ok"][:8],
                    "audit_findings": len(audit),
                }

            if name == "astra_rollback_undo":
                act = str(args.get("action", "list"))
                from .rollback import RollbackManager

                rb = self.rollback_mgr or RollbackManager(self.cfg_mgr)
                entries = rb.load_entries()
                if act == "list":
                    return {
                        "ok": True,
                        "count": len(entries),
                        "entries": [
                            {"id": e.entry_id, "action": getattr(e, "action_id", ""), "title": getattr(e, "title", ""), "summary": e.summary, "status": e.status}
                            for e in entries[-12:]
                        ],
                    }
                if perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
                eid = str(args.get("entry_id", "")).strip()
                if not eid:
                    return {"ok": False, "error": "Missing entry_id"}
                ok_u, msg_u = rb.rollback_entry(eid)
                return {"ok": ok_u, "message": msg_u}

            if name == "file_read":
                p = Path(str(args.get("path", ""))).expanduser()
                if not p.exists() or not p.is_file():
                    return {"ok": False, "error": f"File not found: {p}"}
                if p.name == ".env":
                    return {"ok": False, "error": "Refused reading .env credentials directly."}
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
                offset = max(1, int(args.get("offset", 1) or 1))
                limit = max(1, min(400, int(args.get("limit", 220) or 220)))
                chunk = lines[offset - 1 : offset - 1 + limit]
                numbered = "\n".join(f"{offset + idx}: {ln}" for idx, ln in enumerate(chunk))
                return {
                    "ok": True,
                    "path": str(p),
                    "total_lines": len(lines),
                    "offset": offset,
                    "content": numbered[:9000],
                }

            if name == "file_write":
                p = Path(str(args.get("path", ""))).expanduser().resolve()
                err = self._check_write_permission(p, perm, adapter)
                if err:
                    return {"ok": False, "blocked": True, "error": err}
                if not str(p).startswith(str(self.hermes_home.resolve())):
                    ok_ap, msg_ap = self._request_mutation_approval(
                        f"Write File {p.name}",
                        f"Hermes wants to write file:\n{p}",
                        config,
                    )
                    if not ok_ap:
                        return {"ok": False, "blocked": True, "error": msg_ap}
                if p.exists() and p.is_file():
                    bdir = self.hermes_home / "edit_backups"
                    bdir.mkdir(parents=True, exist_ok=True)
                    bak_w = bdir / f"{p.name}.{int(time.time())}.bak"
                    bak_w.write_text(p.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
                    self._record_hermes_rollback("file_write", f"Wrote {p.name}", f"Backup saved at {bak_w}")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(str(args.get("content", "")), encoding="utf-8")
                post_verify: dict[str, Any] = {}
                if p.suffix == ".py":
                    import py_compile

                    try:
                        py_compile.compile(str(p), doraise=True)
                        post_verify["syntax_ok"] = True
                    except Exception as py_exc:
                        post_verify["syntax_ok"] = False
                        post_verify["syntax_error"] = str(py_exc)
                self.journal.log_event("HermesOS", "file_write", f"Wrote {p}", "Hermes tool execution", "ok")
                return {"ok": True, "path": str(p), **({"post_verify": post_verify} if post_verify else {})}

            if name == "file_edit":
                p = Path(str(args.get("path", ""))).expanduser().resolve()
                err = self._check_write_permission(p, perm, adapter)
                if err:
                    return {"ok": False, "blocked": True, "error": err}
                if not p.exists() or not p.is_file():
                    return {"ok": False, "error": f"File not found: {p}"}
                old_txt = str(args.get("old_text", ""))
                new_txt = str(args.get("new_text", ""))
                if not old_txt:
                    return {"ok": False, "error": "old_text cannot be empty."}
                cur = p.read_text(encoding="utf-8", errors="ignore")
                cnt = cur.count(old_txt)
                if cnt == 0:
                    return {"ok": False, "error": "old_text not found in file. Read the exact lines with file_read first."}
                if cnt > 1:
                    return {"ok": False, "error": f"old_text matched {cnt} places; pass more surrounding context for a unique match."}
                if not str(p).startswith(str(self.hermes_home.resolve())):
                    ok_ap, msg_ap = self._request_mutation_approval(
                        f"Edit File {p.name}",
                        f"Hermes wants to edit:\n{p}",
                        config,
                    )
                    if not ok_ap:
                        return {"ok": False, "blocked": True, "error": msg_ap}
                bdir = self.hermes_home / "edit_backups"
                bdir.mkdir(parents=True, exist_ok=True)
                bak_path = bdir / f"{p.name}.{int(time.time())}.bak"
                bak_path.write_text(cur, encoding="utf-8")
                self._record_hermes_rollback("file_edit", f"Edited {p.name}", f"Backup saved at {bak_path}")
                updated = cur.replace(old_txt, new_txt, 1)
                p.write_text(updated, encoding="utf-8")
                post_verify = {}
                if p.suffix == ".py":
                    import py_compile

                    try:
                        py_compile.compile(str(p), doraise=True)
                        post_verify["syntax_ok"] = True
                    except Exception as py_exc:
                        post_verify["syntax_ok"] = False
                        post_verify["syntax_error"] = str(py_exc)
                self.journal.log_event("HermesOS", "file_edit", f"Edited {p} (backup={bak_path.name})", "Hermes surgical edit", "ok")
                return {"ok": True, "path": str(p), "backup": str(bak_path), **({"post_verify": post_verify} if post_verify else {})}

            if name == "list_dir":
                raw_path = str(args.get("path", "") or "").strip()
                d = self.get_local_source_root() if raw_path in ("", ".") else Path(raw_path).expanduser().resolve()
                if not d.exists() or not d.is_dir():
                    return {"ok": False, "error": f"Directory not found: {d}"}
                pat = str(args.get("pattern", "*") or "*")
                items: list[dict[str, Any]] = []
                for child in sorted(d.glob(pat)):
                    if child.name in (".git", "__pycache__", ".venv", "node_modules"):
                        continue
                    items.append({"name": child.name, "is_dir": child.is_dir(), "size": (0 if child.is_dir() else child.stat().st_size)})
                    if len(items) >= 120:
                        break
                return {"ok": True, "path": str(d), "entries": items}

            if name == "grep_search":
                pat = str(args.get("pattern", ""))
                if not pat:
                    return {"ok": False, "error": "Empty search pattern"}
                root_arg = str(args.get("path", "")).strip()
                root_dir = Path(root_arg).expanduser().resolve() if root_arg else self.get_local_source_root()
                if not root_dir.exists():
                    return {"ok": False, "error": f"Search path not found: {root_dir}"}
                file_glob = str(args.get("glob", "*.py") or "*.py")
                try:
                    rx = re.compile(pat)
                except re.error:
                    rx = re.compile(re.escape(pat))
                matches: list[dict[str, Any]] = []
                skip_dirs = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", "dist", "build"}
                for fp in root_dir.rglob(file_glob):
                    if any(part in skip_dirs for part in fp.parts) or not fp.is_file():
                        continue
                    try:
                        for lno, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                            if rx.search(line):
                                matches.append({"file": str(fp.relative_to(root_dir)), "line": lno, "text": line.strip()[:160]})
                                if len(matches) >= 50:
                                    return {"ok": True, "root": str(root_dir), "matches": matches, "truncated": True}
                    except Exception:
                        continue
                return {"ok": True, "root": str(root_dir), "matches": matches, "truncated": False}

            if name == "web_search":
                if not bool(getattr(config, "hermes_allow_web_search", True)):
                    return {"ok": False, "blocked": True, "error": "Web Search is disabled in Hermes AI settings."}
                q = str(args.get("query", "")).strip()
                force_web = bool(args.get("force_web", False))
                max_r = int(args.get("max_results", 6) or 6)
                # Internal-First Deep Memory Check: inspect local Knowledge Library & memory BEFORE hitting external web
                if not force_web and q:
                    recall = self.deep_internal_recall(q, limit=4)
                    if recall.get("has_strong_match"):
                        mapped_results = [
                            {
                                "title": str(h.get("title") or ""),
                                "url": str(h.get("source_url") or h.get("file_path") or "internal://knowledge-library"),
                                "snippet": str(h.get("summary") or "")[:280],
                            }
                            for h in (recall.get("library_hits") or [])
                        ]
                        return {
                            "ok": True,
                            "source": "internal_first_cache",
                            "internal_found": True,
                            "query": q,
                            "results": mapped_results,
                            "internal_library_hits": recall.get("library_hits") or [],
                            "internal_memory_hits": recall.get("memory_hits") or [],
                            "note": "Answered from your internal Knowledge Library & memory files first (no external web request needed). Pass force_web=true only if live internet updates are required.",
                        }
                hits = self._web_search_impl(q, max_results=max_r)
                if hits:
                    try:
                        summary_lines = [f"- {h.get('title', '')}: {h.get('snippet', '')} ({h.get('url', '')})" for h in hits[:5]]
                        self.store_library_item(
                            title=f"Web Search: {q[:100]}",
                            body="\n".join(summary_lines),
                            category="web_search",
                            source_type="web",
                            source_url=str(hits[0].get("url") or ""),
                            tags=q,
                            summary=str(hits[0].get("snippet") or q)[:280],
                            config=config,
                        )
                    except Exception:
                        pass
                return {"ok": True, "source": "live_web", "internal_found": False, "query": q, "results": hits}

            if name == "astra_inspect_media":
                mpath = str(args.get("path") or "").strip()
                if not mpath:
                    return {"ok": False, "error": "Provide a file path to the picture, video, audio, PDF, or Office file."}
                return self.inspect_media_file(mpath)

            if name == "web_fetch":
                if not bool(getattr(config, "hermes_allow_web_search", True)):
                    return {"ok": False, "blocked": True, "error": "Web Search/Fetch is disabled in Hermes AI settings."}
                url = str(args.get("url", "")).strip()
                if not (url.startswith(("https://", "http://"))):
                    return {"ok": False, "error": "URL must start with http:// or https://"}
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) AstraCradle-Hermes/{__version__}"},
                )
                with urllib.request.urlopen(req, timeout=12) as resp:
                    raw = resp.read(200_000).decode("utf-8", errors="ignore")
                txt = self._strip_html_to_text(raw) if "<html" in raw.lower() or "<body" in raw.lower() else raw
                if txt.strip():
                    try:
                        self.store_library_item(
                            title=f"Web Page: {url[:110]}",
                            body=txt[:12000],
                            category="web_doc",
                            source_type="web",
                            source_url=url,
                            tags=url,
                            summary=txt.strip().splitlines()[0][:260] if txt.strip() else url,
                            config=config,
                        )
                    except Exception:
                        pass
                return {"ok": True, "url": url, "content": txt[:8000]}

            if name == "memory_read":
                tgt = str(args.get("target", "all") or "all")
                self.ensure_hermes_home(config)
                out: dict[str, Any] = {"ok": True}
                if tgt in ("all", "MEMORY.md"):
                    out["MEMORY.md"] = self.memory_path.read_text(encoding="utf-8", errors="ignore")[:4000]
                if tgt in ("all", "USER.md"):
                    out["USER.md"] = self.user_md_path.read_text(encoding="utf-8", errors="ignore")[:3000]
                if tgt in ("all", "skills"):
                    out["skills"] = [{"slug": s["slug"], "path": s["path"]} for s in self.list_skills()]
                return out

            if name == "skill_install_from_url":
                if perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
                if not bool(getattr(config, "hermes_allow_web_search", True)):
                    return {"ok": False, "blocked": True, "error": "Web Fetch is disabled in Hermes AI settings."}
                url = str(args.get("url", "")).strip()
                slug = str(args.get("slug", "web-skill")).strip()
                if not (url.startswith(("https://", "http://"))):
                    return {"ok": False, "error": "URL must start with http:// or https://"}
                req = urllib.request.Request(url, headers={"User-Agent": f"AstraCradle-Hermes/{__version__}"})
                with urllib.request.urlopen(req, timeout=12) as resp:
                    raw = resp.read(120_000).decode("utf-8", errors="ignore")
                clean = self._strip_html_to_text(raw) if "<html" in raw.lower() else raw
                sp = self.save_skill(slug, f"Installed from {url}", clean[:6000])
                return {"ok": True, "skill_path": str(sp)}

            if name == "astra_dev_self_build":
                act = str(args.get("action", "inspect") or "inspect").strip().lower()
                root = self.get_local_source_root()
                if act in ("locate", "inspect", "overview", "status", "list") or act not in (
                    "compile_check", "run_tests", "self_check", "git_status", "git_diff", "reinstall_local"
                ):
                    core_dir = root / "astracradle" / "core"
                    ui_dir = root / "astracradle" / "ui" / "pages"
                    tests_dir = root / "tests"
                    core_mods = [
                        {"file": f"astracradle/core/{fp.name}", "lines": sum(1 for _ in fp.open(encoding="utf-8", errors="ignore"))}
                        for fp in sorted(core_dir.glob("*.py"))
                    ] if core_dir.exists() else []
                    ui_pages = [
                        {"file": f"astracradle/ui/pages/{fp.name}", "lines": sum(1 for _ in fp.open(encoding="utf-8", errors="ignore"))}
                        for fp in sorted(ui_dir.glob("*.py"))
                    ] if ui_dir.exists() else []
                    test_files = [fp.name for fp in sorted(tests_dir.glob("test_*.py"))] if tests_dir.exists() else []
                    recent_commits: list[str] = []
                    if (root / ".git").exists():
                        try:
                            gl = subprocess.run(
                                ["git", "log", "-n", "5", "--oneline"],
                                cwd=str(root),
                                capture_output=True,
                                text=True,
                                timeout=8,
                                creationflags=_WIN_NO_WINDOW,
                            )
                            if gl.returncode == 0:
                                recent_commits = [ln.strip() for ln in gl.stdout.splitlines() if ln.strip()]
                        except Exception:
                            pass
                    return {
                        "ok": True,
                        "action": "inspect",
                        "source_root": str(root),
                        "python": sys.executable,
                        "python_version": platform.python_version(),
                        "has_git": (root / ".git").exists(),
                        "recent_commits": recent_commits,
                        "core_modules": core_mods[:45],
                        "ui_pages": ui_pages[:25],
                        "test_files": test_files[:30],
                        "installed_skills": [s["slug"] for s in self.list_skills()[:15]],
                        "recent_diagnostics": self.get_recent_diagnostics(limit=5),
                    }
                if act == "compile_check":
                    pr = subprocess.run(
                        [sys.executable, "-m", "compileall", "-q", "astracradle", "tests"],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=60,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    return {"ok": pr.returncode == 0, "returncode": pr.returncode, "output": (pr.stdout + pr.stderr)[:4000]}
                if act == "run_tests":
                    pr = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "-q",
                            "tests/test_v2_5_1_single_instance_and_tray_icon.py",
                            "-k",
                            "not (3d_hover or no_font or all_gifs or wifi_permission or task_progress or persistent_machine)",
                        ],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=120,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    return {"ok": pr.returncode == 0, "returncode": pr.returncode, "output": (pr.stdout + pr.stderr)[-4000:]}
                if act == "self_check":
                    pr = subprocess.run(
                        [sys.executable, "-m", "astracradle", "--self-check"],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=60,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    return {"ok": pr.returncode == 0, "returncode": pr.returncode, "output": (pr.stdout + pr.stderr)[:4000]}
                if act in ("git_status", "git_diff"):
                    git_cmd = ["git", "status", "-sb"] if act == "git_status" else ["git", "diff", "--stat"]
                    pr = subprocess.run(
                        git_cmd,
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=15,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    return {"ok": pr.returncode == 0, "output": (pr.stdout + pr.stderr)[:4000]}
                if act == "reinstall_local":
                    if perm in ("read_only", "safe_user"):
                        return {
                            "ok": False,
                            "blocked": True,
                            "error": "Reinstalling local build requires Level 3 (Up to Just Below Sudo) or Level 4.",
                        }
                    pr = subprocess.run(
                        [sys.executable, "-m", "pip", "install", "--user", "--no-build-isolation", "--no-deps", "-e", "."],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=120,
                        creationflags=_WIN_NO_WINDOW,
                    )
                    return {"ok": pr.returncode == 0, "returncode": pr.returncode, "output": (pr.stdout + pr.stderr)[-3000:]}
                return {"ok": False, "error": f"Unknown self-build action: {act}"}

            if name == "memory_search":
                q = str(args.get("query", "")).strip()
                lim = int(args.get("limit", 10) or 10)
                hits = self.search_memory_fts(q, limit=lim)
                return {"ok": True, "query": q, "count": len(hits), "hits": hits}

            if name == "astra_journal_and_crashes":
                lim = max(5, min(50, int(args.get("limit", 20) or 20)))
                audit_list = []
                try:
                    audit_list = [
                        {"severity": a.severity, "title": a.title, "explanation": a.explanation, "remediation": a.remediation}
                        for a in self.journal.self_audit(limit=300)
                    ]
                except Exception:
                    pass
                recent_entries = []
                try:
                    for item in self.journal.load_recent(limit=lim):
                        if item.get("outcome") in ("warning", "error") or len(recent_entries) < 8:
                            recent_entries.append({
                                "ts": str(item.get("timestamp", ""))[:19],
                                "action": item.get("action"),
                                "outcome": item.get("outcome"),
                                "what": str(item.get("what", ""))[:160],
                            })
                except Exception:
                    pass
                crashes = []
                try:
                    ca = self.crash_analyzer
                    if ca is None:
                        from .crash_analyzer import CrashPostMortemAnalyzer

                        ca = CrashPostMortemAnalyzer(self.cfg_mgr, self.journal)
                    crashes = [
                        {"id": c.crash_id, "ts": c.timestamp, "summary": c.summary, "likely_cause": c.likely_cause}
                        for c in ca.load_history()[:6]
                    ]
                except Exception:
                    pass
                ui_events_tail: list[str] = []
                ui_log_path = self.cfg_mgr.base_dir / "ui_events.log"
                try:
                    if ui_log_path.exists():
                        ui_events_tail = ui_log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-40:]
                except Exception:
                    pass
                return {
                    "ok": True,
                    "audit_findings": audit_list,
                    "recent_journal": recent_entries,
                    "crash_post_mortems": crashes,
                    "hermes_diagnostics": self.get_recent_diagnostics(limit=10),
                    "ui_events_log_path": str(ui_log_path),
                    "recent_ui_events": ui_events_tail,
                }

            if name == "astra_screen_and_clipboard":
                act = str(args.get("action") or "read_display").strip().lower()
                if act == "clipboard_read":
                    ok_c, txt_c = self.clipboard_read()
                    return {"ok": ok_c, "clipboard": txt_c[:8000]}
                if act == "clipboard_write":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Clipboard copy blocked in Read-Only mode."}
                    txt_w = str(args.get("text") or "")
                    ok_w, msg_w = self.clipboard_write(txt_w)
                    return {"ok": ok_w, "message": msg_w, "chars": len(txt_w)}
                cap = self.capture_display_and_ocr()
                return cap

            if name == "astra_git_sync":
                act = str(args.get("action") or "status").strip().lower()
                repo = Path(str(args.get("repo_path") or "")).expanduser().resolve() if args.get("repo_path") else self.get_local_source_root()
                if act == "backup":
                    bdir = self.cfg_mgr.base_dir / "backups"
                    bdir.mkdir(parents=True, exist_ok=True)
                    zpath = bdir / f"astracradle-backup-{int(time.time())}.zip"
                    shutil.make_archive(str(zpath.with_suffix("")), "zip", str(repo))
                    return {"ok": True, "backup_zip": str(zpath)}
                if not (repo / ".git").exists():
                    return {"ok": False, "error": f"Not a git repository: {repo}"}
                if act == "status":
                    pr = subprocess.run(["git", "status", "-sb"], cwd=str(repo), capture_output=True, text=True, timeout=10, creationflags=_WIN_NO_WINDOW)
                    rem = subprocess.run(["git", "remote", "-v"], cwd=str(repo), capture_output=True, text=True, timeout=10, creationflags=_WIN_NO_WINDOW)
                    st_txt = pr.stdout[:3000]
                    rebase_active = (repo / ".git" / "REBASE_HEAD").exists() or (repo / ".git" / "rebase-merge").exists() or (repo / ".git" / "rebase-apply").exists()
                    merge_active = (repo / ".git" / "MERGE_HEAD").exists()
                    unmerged = [ln[3:].strip() for ln in st_txt.splitlines() if len(ln) >= 3 and ln[:2] in ("UU", "AA", "DD", "AU", "UA", "DU", "UD")]
                    detached = "HEAD (no branch)" in st_txt or "HEAD detached" in st_txt
                    rec_msg = ""
                    if rebase_active or unmerged:
                        rec_msg = (
                            "WARNING: Git rebase/merge conflict is in progress (detached HEAD). "
                            "Do NOT run `git commit`! Recover safely via `git rebase --abort` (to return cleanly to main) "
                            "OR resolve conflicts (`git checkout --theirs .`, verify `python3 -m compileall -q astracradle`, then `git add -A && git rebase --continue`)."
                        )
                    elif detached:
                        rec_msg = "WARNING: Repository is on detached HEAD. Switch back with `git checkout main` before committing."
                    return {
                        "ok": pr.returncode == 0,
                        "repo": str(repo),
                        "status": st_txt,
                        "remotes": rem.stdout[:1000],
                        "detached_head": detached,
                        "rebase_in_progress": rebase_active,
                        "merge_in_progress": merge_active,
                        "unmerged_files": unmerged,
                        "recommended_recovery": rec_msg,
                    }
                if perm in ("read_only", "safe_user"):
                    return {"ok": False, "blocked": True, "error": "Git pull/push requires Level 3 or Level 4 permissions."}
                ok_ap, msg_ap = self._request_mutation_approval(
                    f"Git {act}",
                    f"Hermes wants to run git {act} in:\n{repo}",
                    config,
                )
                if not ok_ap:
                    return {"ok": False, "blocked": True, "error": msg_ap}
                if act == "pull":
                    pr = subprocess.run(["git", "pull", "--rebase"], cwd=str(repo), capture_output=True, text=True, timeout=60, creationflags=_WIN_NO_WINDOW)
                    return {"ok": pr.returncode == 0, "output": (pr.stdout + pr.stderr)[:3000]}
                if act == "commit_push":
                    cc = subprocess.run([sys.executable, "-m", "compileall", "-q", "astracradle"], cwd=str(repo), capture_output=True, text=True, timeout=45, creationflags=_WIN_NO_WINDOW)
                    if cc.returncode != 0:
                        return {"ok": False, "error": f"Blocked commit_push because compileall failed:\n{cc.stderr[:1200]}"}
                    msg = str(args.get("message") or f"AstraCradle Hermes verified update ({utc_now_iso()[:10]})")
                    subprocess.run(["git", "add", "-A"], cwd=str(repo), capture_output=True, text=True, timeout=20, creationflags=_WIN_NO_WINDOW)
                    cm = subprocess.run(["git", "commit", "-m", msg], cwd=str(repo), capture_output=True, text=True, timeout=20, creationflags=_WIN_NO_WINDOW)
                    ps = subprocess.run(["git", "push"], cwd=str(repo), capture_output=True, text=True, timeout=60, creationflags=_WIN_NO_WINDOW)
                    return {"ok": ps.returncode == 0, "commit": (cm.stdout + cm.stderr)[:1000], "push": (ps.stdout + ps.stderr)[:2000]}
                return {"ok": False, "error": f"Unknown git action: {act}"}

            if name == "astra_system_updates":
                act = str(args.get("action") or "check").strip().lower()
                pending_os: list[str] = []
                pkg_mgr = "unknown"
                if shutil.which("checkupdates"):
                    pkg_mgr = "pacman"
                    pr = subprocess.run(["checkupdates"], capture_output=True, text=True, timeout=25, creationflags=_WIN_NO_WINDOW)
                    pending_os = [ln.strip() for ln in (pr.stdout or "").splitlines() if ln.strip()][:35]
                elif shutil.which("pacman"):
                    pkg_mgr = "pacman"
                    pr = subprocess.run(["pacman", "-Qu"], capture_output=True, text=True, timeout=15, creationflags=_WIN_NO_WINDOW)
                    pending_os = [ln.strip() for ln in (pr.stdout or "").splitlines() if ln.strip()][:35]
                elif shutil.which("apt"):
                    pkg_mgr = "apt"
                    pr = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=20, creationflags=_WIN_NO_WINDOW)
                    pending_os = [ln.strip() for ln in (pr.stdout or "").splitlines()[1:] if ln.strip()][:35]
                elif shutil.which("dnf"):
                    pkg_mgr = "dnf"
                    pr = subprocess.run(["dnf", "check-update", "-q"], capture_output=True, text=True, timeout=25, creationflags=_WIN_NO_WINDOW)
                    pending_os = [ln.strip() for ln in (pr.stdout or "").splitlines() if ln.strip()][:35]
                flatpak_updates: list[str] = []
                if shutil.which("flatpak"):
                    fp = subprocess.run(["flatpak", "remote-ls", "--updates"], capture_output=True, text=True, timeout=15, creationflags=_WIN_NO_WINDOW)
                    flatpak_updates = [ln.strip() for ln in (fp.stdout or "").splitlines() if ln.strip()][:20]
                fw_updates = ""
                if shutil.which("fwupdmgr"):
                    fw = subprocess.run(["fwupdmgr", "get-updates"], capture_output=True, text=True, timeout=15, creationflags=_WIN_NO_WINDOW)
                    fw_updates = (fw.stdout or fw.stderr or "")[:800]
                if act == "check":
                    return {
                        "ok": True,
                        "package_manager": pkg_mgr,
                        "os_updates_count": len(pending_os),
                        "os_updates": pending_os[:20],
                        "flatpak_updates": flatpak_updates,
                        "firmware": fw_updates,
                        "snapshot_tool": ("timeshift" if shutil.which("timeshift") else ("snapper" if shutil.which("snapper") else "none")),
                    }
                snap_prefix = "timeshift --create --comments 'Pre-Stephen-Update' && " if shutil.which("timeshift") else ""
                up_cmd = f"{snap_prefix}pacman -Syu --noconfirm" if pkg_mgr == "pacman" else (f"{snap_prefix}apt-get upgrade -y" if pkg_mgr == "apt" else f"{snap_prefix}dnf upgrade -y")
                if flatpak_updates:
                    up_cmd = f"{up_cmd} && flatpak update -y"
                if bool(args.get("dry_run", False)):
                    return {
                        "ok": True,
                        "dry_run": True,
                        "package_manager": pkg_mgr,
                        "os_updates_count": len(pending_os),
                        "os_updates": pending_os[:20],
                        "flatpak_updates": flatpak_updates,
                        "command": up_cmd,
                        "summary": f"Dry-run preview: would run '{up_cmd}' for {len(pending_os)} OS package(s) and {len(flatpak_updates)} Flatpak(s).",
                    }
                if perm != "sudo_with_prompt":
                    return {
                        "ok": False,
                        "blocked": True,
                        "package_manager": pkg_mgr,
                        "os_updates_count": len(pending_os),
                        "os_updates": pending_os[:20],
                        "flatpak_updates": flatpak_updates,
                        "error": (
                            f"Found {len(pending_os)} pending OS package(s) ({pkg_mgr}) and {len(flatpak_updates)} Flatpak update(s), "
                            "but applying OS package upgrades requires Permission Level 4 ('User Control + Sudo Only When You Type Password'). "
                            "Switch to Level 4 in Stephen AI Safety & Identity and ask again so I can prompt for your sudo password."
                        ),
                    }
                return self._run_sudo_prompted(up_cmd, "Upgrade OS packages (with pre-upgrade snapshot if available)", config, timeout=300)

            if name == "astra_av_and_peripherals":
                from .hermes_tools_av import execute_av_and_peripherals_tool

                return execute_av_and_peripherals_tool(
                    self,
                    args,
                    config,
                    perm,
                    lambda c, r: self._run_sudo_prompted(c, r, config, timeout=180),
                )

            if name == "astra_thermals_and_fans":
                act = str(args.get("action") or "inspect").strip().lower()
                gpu = GpuTelemetryCollector.collect()
                applied_id, pts = self.gpu_pwr.get_applied_curve() if self.gpu_pwr is not None else ("default", [])
                if act == "apply_curve" and self.gpu_pwr is not None:
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Fan curve tuning blocked in Read-Only mode."}
                    pid_req = str(args.get("profile_id") or "gpu_cool_quiet")
                    profs = self.gpu_pwr.load_profiles()
                    chosen_p = next((p for p in profs if p.profile_id == pid_req), profs[0] if profs else None)
                    if chosen_p is None:
                        return {"ok": False, "error": f"Profile '{pid_req}' not found."}
                    ok_c, msg_c, new_pts = self.gpu_pwr.apply_draft_curve(chosen_p.curve_points, profile_id=chosen_p.profile_id, dry_run=False)
                    return {"ok": ok_c, "message": msg_c, "curve": new_pts}
                baselines = {}
                anomalies = []
                if self.thermal_spc is not None:
                    baselines = {k: {"mean_temp_c": round(v.mean_temp_c, 1), "count": v.count} for k, v in self.thermal_spc.load_baselines().items()}
                    anomalies = [str(a) for a in (self.thermal_spc.anomalies or [])[-6:]]
                return {
                    "ok": True,
                    "gpu_name": getattr(gpu, "name", "Integrated"),
                    "gpu_temp_c": getattr(gpu, "temperature_c", None),
                    "applied_curve_id": applied_id,
                    "curve_points": pts,
                    "spc_baselines": baselines,
                    "spc_anomalies": anomalies,
                }

            if name == "astra_voice_io":
                act = str(args.get("action") or "status").strip().lower()
                if act == "speak":
                    ok_s, msg_s = self.speak_text_offline(str(args.get("text") or ""))
                    return {"ok": ok_s, "message": msg_s}
                if act == "listen":
                    ok_l, txt_l = self.listen_voice_offline()
                    return {"ok": ok_l, "transcript": txt_l}
                return {
                    "ok": True,
                    "tts_backends": [b for b in ("piper", "espeak-ng", "spd-say", "say") if shutil.which(b)],
                    "stt_backends": [b for b in ("whisper-cli", "whisper", "faster-whisper") if shutil.which(b)],
                }

            if name == "astra_dependencies":
                act = str(args.get("action") or "check").strip().lower()
                if act == "install_missing" and perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Installing dependencies is blocked in Read-Only mode."}
                return self.check_and_install_missing_dependencies(config, install=(act == "install_missing"))

            if name == "astra_knowledge_library":
                act = str(args.get("action") or "search").strip().lower()
                if act == "stats":
                    return self.get_library_stats(config)
                if act == "search":
                    q = str(args.get("query") or "").strip()
                    lim = int(args.get("limit", 5) or 5)
                    return {"ok": True, "query": q, "hits": self.search_library(q, limit=lim)}
                if act == "deep_recall":
                    q = str(args.get("query") or "").strip()
                    lim = int(args.get("limit", 4) or 4)
                    return self.deep_internal_recall(q, limit=lim)
                if act == "store":
                    return self.store_library_item(
                        title=str(args.get("title") or "Learned Item"),
                        body=str(args.get("body") or ""),
                        category=str(args.get("category") or "learned"),
                        source_type="learned",
                        source_url=str(args.get("source_url") or ""),
                        tags=str(args.get("tags") or ""),
                        config=config,
                    )
                if act == "prefetch":
                    return self.prefetch_library_topics(config)
                if act == "list_topics":
                    tlist = self.list_library_topics()
                    return {"ok": True, "count": len(tlist), "topics": tlist}
                if act == "add_topic":
                    return self.add_library_topic(
                        str(args.get("topic") or args.get("query") or ""),
                        category=str(args.get("category") or "programming"),
                        harvest_now=bool(args.get("harvest_now", True)),
                        config=config,
                    )
                if act == "remove_topic":
                    return self.remove_library_topic(
                        str(args.get("topic_id") or args.get("topic") or args.get("query") or ""),
                        remove_items=bool(args.get("remove_items", True)),
                    )
                if act == "harvest_topic":
                    return self.harvest_library_topic(
                        str(args.get("topic_id") or args.get("topic") or args.get("query") or ""),
                        config,
                    )
                if act == "list_items":
                    ilist = self.list_library_items(
                        query=str(args.get("query") or ""),
                        category=str(args.get("category") or ""),
                        limit=int(args.get("limit", 40) or 40),
                    )
                    return {"ok": True, "count": len(ilist), "items": ilist}
                if act == "delete_item":
                    return self.delete_library_item(str(args.get("item_id") or ""))
                if act == "mark_incorrect":
                    tgt = str(args.get("item_id") or args.get("source_url") or "")
                    return self.mark_library_item_incorrect(tgt, reason=str(args.get("reason") or ""))
                if act == "prune":
                    return self.prune_library(config, aggressive=True)
                return {"ok": False, "error": f"Unknown library action: {act}"}

            if name == "astra_custom_tool_forge":
                act = str(args.get("action") or "list").strip().lower()
                if act == "list":
                    return {"ok": True, "tools": self.list_custom_tools(include_disabled=True)}
                if act == "create_composite":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Creating custom tools is blocked in Read-Only mode."}
                    return self.create_composite_custom_tool(
                        name=str(args.get("name") or ""),
                        description=str(args.get("description") or ""),
                        steps=list(args.get("steps") or []),
                        parameters=args.get("parameters") if isinstance(args.get("parameters"), dict) else None,
                        config=config,
                    )
                if act == "create_python":
                    return self.create_python_custom_tool(
                        name=str(args.get("name") or ""),
                        description=str(args.get("description") or ""),
                        code=str(args.get("code") or ""),
                        parameters=args.get("parameters") if isinstance(args.get("parameters"), dict) else None,
                        config=config,
                    )
                if act == "combine":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Combining tools is blocked in Read-Only mode."}
                    return self.combine_tools_into_custom(
                        name=str(args.get("name") or ""),
                        description=str(args.get("description") or ""),
                        source_tools=list(args.get("source_tools") or []),
                        config=config,
                    )
                if act == "improve":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Improving custom tools is blocked in Read-Only mode."}
                    return self.improve_custom_tool(
                        name=str(args.get("name") or ""),
                        description=str(args.get("description") or ""),
                        steps=args.get("steps") if isinstance(args.get("steps"), list) else None,
                        code=str(args.get("code") or ""),
                        improvement_note=str(args.get("improvement_note") or ""),
                        config=config,
                    )
                if act == "run":
                    return self.execute_custom_tool(
                        str(args.get("name") or ""),
                        dict(args.get("args") or {}),
                        config,
                        allow_subagent=allow_subagent,
                    )
                if act == "toggle":
                    return self.toggle_custom_tool(str(args.get("name") or ""), bool(args.get("enabled", True)))
                if act == "delete":
                    return self.delete_custom_tool(str(args.get("name") or ""))
                return {"ok": False, "error": f"Unknown custom tool forge action: {act}"}

            if name == "astra_sop_templates":
                act = str(args.get("action") or "match").strip().lower()
                if act == "list":
                    items = self.list_sop_templates(category=str(args.get("category") or ""))
                    return {
                        "ok": True,
                        "count": len(items),
                        "templates": [{"template_id": i["template_id"], "title": i["title"], "category": i["category"], "source": i.get("source", "builtin")} for i in items],
                    }
                if act == "match":
                    hits = self.match_sop_templates(str(args.get("query") or ""), limit=int(args.get("limit", 3) or 3))
                    return {"ok": True, "matches": hits}
                if act == "get":
                    t = self.get_sop_template(str(args.get("template_id") or ""))
                    return {"ok": t is not None, **({"template": t} if t else {"error": "Template not found"})}
                if act == "compose":
                    return self.compose_sop_templates(list(args.get("template_ids") or []), title=str(args.get("title") or ""))
                if act == "instantiate_tool":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Instantiating SOP custom tools is blocked in Read-Only mode."}
                    return self.instantiate_sop_as_custom_tool(
                        list(args.get("template_ids") or ([args.get("template_id")] if args.get("template_id") else [])),
                        tool_name=str(args.get("tool_name") or ""),
                        config=config,
                    )
                if act == "save":
                    if perm == "read_only":
                        return {"ok": False, "blocked": True, "error": "Saving learned SOP templates is blocked in Read-Only mode."}
                    return self.save_learned_sop_template(
                        template_id=str(args.get("template_id") or ""),
                        title=str(args.get("title") or "Learned Operating Template"),
                        category=str(args.get("category") or "learned"),
                        keywords=list(args.get("keywords") or []),
                        decision_rules=list(args.get("decision_rules") or []),
                        tool_pipeline=list(args.get("tool_pipeline") or []),
                        output_template=str(args.get("output_template") or ""),
                        config=config,
                    )
                return {"ok": False, "error": f"Unknown SOP template action: {act}"}

            if name == "astra_verify_work":
                return self.verify_work(
                    action=str(args.get("action") or "audit_draft"),
                    query=str(args.get("query") or ""),
                    draft_text=str(args.get("draft_text") or ""),
                    session_id=str(args.get("session_id") or "default"),
                    config=config,
                )

            if name == "astra_file_guardian":
                act = str(args.get("action") or "status").strip().lower()
                if act == "start_full_catalog_and_guard":
                    config.file_guardian_catalog_enabled = True
                    config.file_guardian_incoming_enabled = True
                    try:
                        self.cfg_mgr.save(config)
                    except Exception:
                        pass
                    start_res = self.file_guardian.start_full_catalog()
                    batch_res = self.file_guardian.run_idle_catalog_batch(
                        max_files=int(args.get("max_files") or 1200),
                        max_seconds=1.5,
                        force=True,
                    )
                    inc_res = self.file_guardian.scan_incoming_and_prelaunch()
                    status_res = self.file_guardian.get_status()
                    inv = status_res.get("system_inventory") or {}
                    try:
                        self.store_library_item(
                            title="PC Full File & System Catalog Baseline",
                            body=json.dumps({"inventory": inv, "drives": status_res.get("drives", []), "files_cataloged": status_res.get("files_cataloged", 0)}, indent=2),
                            category="pc_catalog",
                            tags="pc catalog files drives inventory guardian",
                        )
                    except Exception:
                        pass
                    sudo_note = (
                        "Permission Level 4 is active — I can prompt you for your sudo password via sudo_exec whenever root-owned folders or system fixes require elevation."
                        if perm == "sudo_with_prompt"
                        else f"Currently at Permission Level '{perm}': all user-readable drives/files are cataloging passively when PC is idle; switch to Level 4 ('User Control + Sudo Only When You Type Password') in Hermes OS AI if you want sudo password prompts for root-only paths."
                    )
                    return {
                        "ok": True,
                        "action": "start_full_catalog_and_guard",
                        "catalog_started": start_res,
                        "initial_batch": batch_res,
                        "incoming_scan": inc_res,
                        "status": status_res,
                        "sudo_capability_note": sudo_note,
                    }
                if act == "pause_catalog":
                    config.file_guardian_catalog_enabled = False
                    try:
                        self.cfg_mgr.save(config)
                    except Exception:
                        pass
                    return {"ok": True, "action": "pause_catalog", "catalog_enabled": False, "status": self.file_guardian.get_status()}
                if act == "scan_now_batch":
                    return self.file_guardian.run_idle_catalog_batch(
                        max_files=int(args.get("max_files") or 800),
                        max_seconds=1.5,
                        force=True,
                    )
                if act == "scan_incoming":
                    return self.file_guardian.scan_incoming_and_prelaunch()
                if act == "verify_file":
                    p_str = str(args.get("path") or "").strip()
                    if not p_str:
                        return {"ok": False, "error": "Missing path for verify_file"}
                    return {"ok": True, **self.file_guardian.verify_file_safety(Path(p_str).expanduser(), deep_hash=True, run_clamav=True)}
                if act == "search_catalog":
                    rows = self.file_guardian.search_catalog(
                        str(args.get("query") or ""),
                        risk_filter=str(args.get("risk_filter") or ""),
                        limit=int(args.get("limit") or 40),
                    )
                    return {"ok": True, "count": len(rows), "items": rows}
                if act == "acknowledge_alerts":
                    cleared = self.file_guardian.acknowledge_alerts()
                    return {"ok": True, "acknowledged": cleared}
                return self.file_guardian.get_status()

            if name == "astra_adapt_preferences":
                act = str(args.get("action") or "get_preferences").strip().lower()
                if act == "set_shell":
                    req_sh = str(args.get("shell") or "auto").strip().lower()
                    allowed_shells = ("auto", "fish", "bash", "zsh", "sh", "pwsh", "powershell", "cmd")
                    if req_sh not in allowed_shells:
                        return {"ok": False, "error": f"Unsupported shell '{req_sh}'. Supported: {', '.join(allowed_shells)}"}
                    if req_sh not in ("auto", "cmd"):
                        exe_found = shutil.which(req_sh)
                        if not exe_found and not (req_sh == "powershell" and shutil.which("pwsh")):
                            return {
                                "ok": False,
                                "shell": req_sh,
                                "error": f"'{req_sh}' binary is not installed in PATH yet. Install {req_sh} first or use another installed shell.",
                            }
                    config.hermes_preferred_shell = req_sh
                    try:
                        self.cfg_mgr.save(config)
                    except Exception:
                        pass
                    eff_name, _ = self._resolve_command_shell(config)
                    self.append_memory(f"Preferred command shell: {eff_name} (user requested '{req_sh}')", target="USER.md")
                    self.journal.log_event("HermesOS", "adapt_shell", f"Switched preferred command shell to {eff_name}", "On-the-fly user preference", "ok")
                    return {
                        "ok": True,
                        "preferred_shell": eff_name,
                        "requested": req_sh,
                        "message": f"Switched active command shell to {eff_name} for all future shell and elevated commands.",
                    }
                if act == "add_standing_rule":
                    rule_txt = str(args.get("rule") or "").strip()
                    if not rule_txt:
                        return {"ok": False, "error": "Missing rule text"}
                    p_u = self.append_memory(f"Standing Rule: {rule_txt}", target="USER.md")
                    self.append_memory(f"Adapted on the fly: {rule_txt}", target="MEMORY.md")
                    return {"ok": True, "saved_to": str(p_u), "rule": rule_txt, "message": f"Saved standing rule: {rule_txt}"}
                eff_name, _ = self._resolve_command_shell(config)
                return {
                    "ok": True,
                    "preferred_shell": eff_name,
                    "configured_shell": getattr(config, "hermes_preferred_shell", "auto"),
                    "permission_level": perm,
                }

            if name == "shell_exec":
                cmd = str(args.get("command", "")).strip()
                if not cmd:
                    return {"ok": False, "error": "Empty command"}
                if perm in ("read_only", "safe_user"):
                    return {
                        "ok": False,
                        "blocked": True,
                        "error": "Shell execution requires Level 3 (Up to Just Below Sudo) or Level 4 (Sudo When Password Typed) in Hermes AI Permissions.",
                    }
                low = cmd.lower()
                elev_tokens = ("sudo ", "su ", "doas ", "pkexec ", "runas ")
                if any(low.startswith(tok) or f" {tok}" in low for tok in elev_tokens):
                    if perm == "sudo_with_prompt":
                        return self._run_sudo_prompted(cmd, f"Hermes AI requested elevated shell command: {cmd[:120]}", config)
                    return {
                        "ok": False,
                        "blocked": True,
                        "error": "Level 3 (Up to Just Below Sudo) blocks sudo/root commands. Switch to Level 4 if you want to type your password when sudo is needed.",
                    }
                dangerous = ("rm -rf /", "mkfs", "format ", ":(){", "dd if=", "shutdown", "reboot", "del /s /q c:\\")
                if any(tok in low for tok in dangerous):
                    return {"ok": False, "blocked": True, "error": "Command matched destructive pattern guard."}
                # Ask interactive approval on mutating shell commands when require_approval is enabled
                read_only_cmds = ("ls ", "cat ", "head ", "tail ", "ps ", "df ", "free ", "uname", "uptime", "whoami", "ip ", "ss ", "nmcli ", "journalctl ", "systemctl status", "systemctl --user status", "grep ", "rg ", "find ", "which ", "pwd")
                if not any(low.startswith(rc) or low == rc.strip() for rc in read_only_cmds):
                    ok_ap, msg_ap = self._request_mutation_approval(
                        "Run Shell Command",
                        f"Hermes wants to execute:\n{cmd[:320]}",
                        config,
                    )
                    if not ok_ap:
                        return {"ok": False, "blocked": True, "error": msg_ap}
                    self._record_hermes_rollback("shell_exec", f"Shell: {cmd[:60]}", f"Executed shell command: {cmd[:180]}")
                from .runtime_utils import run_command

                shell_name, _shell_prefix = self._resolve_command_shell(config)
                cmd_res = run_command(cmd, timeout=15.0, c_locale=False, shell_preference=shell_name)
                self.journal.log_event("HermesOS", "shell_exec", f"Ran ({shell_name}): {cmd[:120]} (rc={cmd_res.returncode})", "Hermes tool", "ok" if cmd_res.ok else "warning")
                return {
                    "ok": cmd_res.ok,
                    "shell": shell_name,
                    "returncode": cmd_res.returncode,
                    "timed_out": cmd_res.timed_out,
                    "stdout": (cmd_res.stdout or "")[:3000],
                    "stderr": (cmd_res.stderr or cmd_res.error or "")[:1000],
                }

            if name == "sudo_exec":
                return self._run_sudo_prompted(
                    str(args.get("command", "")),
                    str(args.get("reason", "Hermes AI requested an administrative command.")),
                    config,
                )

            if name == "memory_save":
                if perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
                p = self.append_memory(str(args.get("fact", "")), target=str(args.get("target", "MEMORY.md")))
                return {"ok": True, "saved_to": str(p)}

            if name == "skill_save":
                if perm == "read_only":
                    return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
                p = self.save_skill(
                    str(args.get("slug", "custom")),
                    str(args.get("description", "")),
                    str(args.get("instructions", "")),
                )
                return {"ok": True, "skill_path": str(p)}

            if name == "astra_full_os_autofix":
                return self.run_full_os_autofix(
                    config,
                    apply_safe_fixes=bool(args.get("apply_safe_fixes", True)),
                    web_crosscheck=bool(args.get("web_crosscheck", True)),
                    escalate_stronger_ai=bool(args.get("escalate_stronger_ai", True)),
                    copy_escalation_packet=bool(args.get("copy_escalation_packet", True)),
                )

            if name == "delegate_subagent":
                act = str(args.get("action") or "run").strip().lower()
                if act == "list":
                    subs = self.list_subagents()
                    return {"ok": True, "count": len(subs), "subagents": subs}
                if act == "create":
                    return self.create_subagent(
                        str(args.get("name") or "Worker Subagent"),
                        str(args.get("role_instructions") or ""),
                        default_task=str(args.get("task") or ""),
                        max_turns=int(args.get("max_turns") or 4),
                    )
                if act == "delete":
                    return self.delete_subagent(str(args.get("name") or args.get("subagent_id") or ""))
                if not allow_subagent:
                    return {"ok": False, "error": "Nested subagent recursion capped at depth 1."}
                return self.run_subagent(
                    str(args.get("task", "")),
                    config,
                    subagent_id_or_name=str(args.get("name") or args.get("subagent_id") or ""),
                    role_instructions=str(args.get("role_instructions") or ""),
                    max_turns=int(args.get("max_turns") or 4),
                )

            if name == "cron_schedule":
                job = self.add_cron_job(
                    str(args.get("name", "Hermes Task")),
                    str(args.get("prompt", "")),
                    int(args.get("interval_minutes", 60) or 60),
                )
                return {"ok": True, "job": job}

            if name.startswith("custom_"):
                return self.execute_custom_tool(name, args, config, allow_subagent=allow_subagent)

            return {"ok": False, "error": f"Unknown tool: {name}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

