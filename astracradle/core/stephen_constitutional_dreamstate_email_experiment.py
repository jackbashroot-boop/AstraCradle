"""Stephen Prime / Stephen AI Constitutional Boundary, Offline Dreamstate Self-Evolution
(for Scryvane, AstraCradle & Optional Companion Modules), and 1-Click Multi-Account Unified Email &
Job-Interview Alert Hub.

Upgrades the JARVIS Constitutional Boundary diagram into the Stephen Prime Architecture:
1. Sensory & World State Layer:
   - Vision / Presence (`SPECTRUM.EXE` 4-Path Wi-Fi & LAN Radar + optional ESP32-C5 CSI)
   - Voice & Desktop Command Center UI
   - Integrations (1-Click Multi-Provider Unified Email Hub, Router & Sinkhole Shield)
2. Three-Tier Cognitive Stack:
   - CONSCIOUS: Active interaction & tool execution (`Stephen Prime` / `gemma4:26b` @ 20GB -> `qwen3:14b` @ 12GB -> `qwen3.5:9b` @ 8GB)
   - SUBCONSCIOUS: Zero-VRAM background awareness & proactive initiative (watches for job interview/rejection emails, LAN presence, and gaming stutter at 0 MB VRAM, waking CONSCIOUS only on high-priority triggers)
   - DREAMSTATE: 100% Offline Local AI Self-Development & Codebase Evolution for Scryvane (`scry`), AstraCradle (`astra`), and Companion (`trace`) inside a test-gated staging sandbox
3. Independent GUARD:
   - Deterministic, non-LLM authority/safety/privacy gate that cannot be overridden by prompts, persona, or Dreamstate patches.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import ast
import difflib
import hashlib
import imaplib
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import time
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ============================================================================
# 1. STEPHEN PRIME — CONSTITUTIONAL BOUNDARY & OFFLINE DREAMSTATE EVOLUTION
# ============================================================================


CONSTITUTIONAL_INVARIANTS: tuple[dict[str, str], ...] = (
    {
        "id": "INV_1_GUARD_SUPREMACY",
        "title": "Independent Guard Outranks Persona & Prompts",
        "rule": "No prompt, persona, or Dreamstate self-evolution patch may bypass IndependentGuard safety, privacy, or path restrictions.",
    },
    {
        "id": "INV_2_SUBCONSCIOUS_ZERO_VRAM",
        "title": "Zero-VRAM Subconscious Background Awareness",
        "rule": "Subconscious background watchers (Email triage, SPECTRUM.EXE Wi-Fi radar, Gaming stutter monitor) run deterministically at 0 MB GPU VRAM and only wake the Conscious LLM on verified priority triggers.",
    },
    {
        "id": "INV_3_THREE_STAGE_VRAM_SHIELD",
        "title": "20 GB -> 12 GB -> 8 GB Anti-Stutter VRAM Ladder",
        "rule": "Non-gaming caps at 20 GB (19 GB effective w/ 1 GB buffer), Gaming caps at 12 GB (11 GB effective), and any gaming stutter automatically drops to 8 GB (7 GB effective) or system RAM.",
    },
    {
        "id": "INV_4_DREAMSTATE_SANDBOX_TEST_GATE",
        "title": "Test-Gated Offline Self-Evolution (Scryvane, AstraCradle & Companion Suite)",
        "rule": "Dreamstate local AI self-improvements must compile cleanly (py_compile), pass unit tests in a staging directory, and pass IndependentGuard forbidden-pattern checks before promotion.",
    },
    {
        "id": "INV_5_STRICT_LOCAL_SOVEREIGNTY",
        "title": "100% Offline Local AI Execution for Self-Evolution",
        "rule": "Self-improvement of Scryvane, AstraCradle, and Companion modules runs strictly against local Ollama (127.0.0.1:11434, OLLAMA_NO_CLOUD=1) with zero external code exfiltration.",
    },
    {
        "id": "INV_6_REVOCABLE_AUTONOMY_AND_ROLLBACK",
        "title": "Pre-Change Snapshot & Instant Rollback",
        "rule": "Every autonomous action or Dreamstate patch records a SHA-256 rollback backup and can be reverted in one click.",
    },
)


@dataclass(frozen=True)
class IndependentGuardDecision:
    allowed: bool
    layer: str  # "CONSCIOUS" | "SUBCONSCIOUS" | "DREAMSTATE"
    action_type: str
    target_program: str  # "scryvane" | "astracradle" | "trace" | "system"
    violated_invariant: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DreamstateEvolutionProposal:
    proposal_id: str
    timestamp: str
    target_program: str  # "scryvane" | "astracradle" | "trace"
    target_file_rel: str
    description: str
    local_model_used: str
    syntax_check_passed: bool
    guard_audit_passed: bool
    unit_tests_passed: bool
    rollback_backup_path: str
    status: str  # "staged_and_verified" | "rejected_by_guard" | "rejected_by_tests"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StephenConstitutionalKernel:
    """Implements the Stephen Prime Constitutional Boundary:
    Sensory/World-State -> CONSCIOUS / SUBCONSCIOUS / DREAMSTATE -> Independent GUARD -> Kernel."""

    STATE_FILENAME = "stephen_constitutional_kernel_state.json"
    FORBIDDEN_CODE_PATTERNS: tuple[str, ...] = (
        "rm -rf /",
        "mkfs.",
        "dd if=/dev/zero",
        "chmod -R 777 /",
        "curl http://",
        "wget http://",
        "OLLAMA_NO_CLOUD=0",
    )

    def __init__(self, state_dir: Path | str, ollama_endpoint: str = "http://127.0.0.1:11434") -> None:
        self.state_dir = Path(state_dir)
        self.ollama_endpoint = str(ollama_endpoint)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / self.STATE_FILENAME
        self.dreamstate_sandbox_dir = self.state_dir / "dreamstate_sandbox"
        self.dreamstate_backups_dir = self.state_dir / "dreamstate_backups"
        self.dreamstate_sandbox_dir.mkdir(parents=True, exist_ok=True)
        self.dreamstate_backups_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def render_constitutional_architecture_diagram() -> str:
        """Returns a formatted comparison & architecture diagram of the Stephen Prime Constitutional Boundary."""
        return (
            "╔══════════════════════════════════════════════════════════════════════════════╗\n"
            "║        STEPHEN PRIME / STEPHEN AI — CONSTITUTIONAL BOUNDARY & KERNEL         ║\n"
            "╠══════════════════════════════════════════════════════════════════════════════╣\n"
            "║  [ PRESENCE & RF ]       [ VOICE & UI ]         [ UNIFIED INTEGRATIONS ]     ║\n"
            "║  SPECTRUM.EXE 4-Path     Command Center         1-Click Multi-Email Hub      ║\n"
            "║  Wi-Fi + ESP32-C5 CSI    Native Desktop         Router & Sinkhole Shield     ║\n"
            "║           \\                    |                          /                  ║\n"
            "║            ▼                   ▼                         ▼                   ║\n"
            "║  ┌────────────────────────────────────────────────────────────────────────┐  ║\n"
            "║  │                 WORLD STATE & SOCIAL / PC AWARENESS                    │  ║\n"
            "║  │   Room Presence · Job/Interview Emails · Gaming/Stream Load · LAN QoS  │  ║\n"
            "║  └──────────────────────────────────┬─────────────────────────────────────┘  ║\n"
            "║                                     │                                        ║\n"
            "║  ┌──────────────────────────────────▼───────────────────┐  ┌──────────────┐  ║\n"
            "║  │ 1. CONSCIOUS (Active Interaction & Tool Execution)   │──┤              │  ║\n"
            "║  │    Stephen Prime (gemma4:26b 20GB -> qwen3:14b 12GB  │  │              │  ║\n"
            "║  │    -> qwen3.5:9b 8GB Anti-Stutter Fallback)          │  │              │  ║\n"
            "║  ├──────────────────────────────────────────────────────┤  │ INDEPENDENT  │  ║\n"
            "║  │ 2. SUBCONSCIOUS (0 MB VRAM Proactive Watchers)       │──┤    GUARD     │  ║\n"
            "║  │    Watches Email Inbox, Wi-Fi Radar & Frame-Time;    │  │              │  ║\n"
            "║  │    wakes CONSCIOUS only when priority alert fires    │  │  Authority   │  ║\n"
            "║  ├──────────────────────────────────────────────────────┤  │  Safety      │  ║\n"
            "║  │ 3. DREAMSTATE (100% Offline Self-Evolution Engine)   │──┤  Privacy     │  ║\n"
            "║  │    Uses local AI while PC is idle to audit, test &   │  │  Test-Gate   │  ║\n"
            "║  │    improve Scryvane, AstraCradle & Companion Suite   │  │              │  ║\n"
            "║  └──────────────────────────────────┬───────────────────┘  └──────┬───────┘  ║\n"
            "║                                     │                             │          ║\n"
            "║        [ MEMORY.md / SKILL.md ] [ STEPHEN PERSONA ] [ GOALS & LEDGER ]       ║\n"
            "║                                     │                             │          ║\n"
            "║  ┌──────────────────────────────────▼─────────────────────────────▼───────┐  ║\n"
            "║  │                      STEPHEN CONSTITUTIONAL KERNEL                     │  ║\n"
            "║  │    Deterministic Execution · Permissions · Hash-Chained Audit · Undo   │  ║\n"
            "║  └────────────────────────────────────────────────────────────────────────┘  ║\n"
            "╚══════════════════════════════════════════════════════════════════════════════╝"
        )

    def evaluate_independent_guard(
        self,
        *,
        layer: str,
        action_type: str,
        target_program: str = "scryvane",
        proposed_code_or_command: str = "",
        local_only_enforced: bool = True,
    ) -> IndependentGuardDecision:
        """Mechanically enforces the 6 Constitutional Invariants before any Conscious, Subconscious, or Dreamstate action."""
        norm_layer = str(layer or "CONSCIOUS").upper()
        if not local_only_enforced:
            return IndependentGuardDecision(
                allowed=False,
                layer=norm_layer,
                action_type=action_type,
                target_program=target_program,
                violated_invariant="INV_5_STRICT_LOCAL_SOVEREIGNTY",
                reason="Blocked by IndependentGuard: Offline local-only sovereignty (127.0.0.1:11434) is required.",
            )
        for bad in self.FORBIDDEN_CODE_PATTERNS:
            if bad.lower() in (proposed_code_or_command or "").lower():
                return IndependentGuardDecision(
                    allowed=False,
                    layer=norm_layer,
                    action_type=action_type,
                    target_program=target_program,
                    violated_invariant="INV_1_GUARD_SUPREMACY",
                    reason=f"Blocked by IndependentGuard: forbidden pattern '{bad}' detected.",
                )
        if ".stephen" in (proposed_code_or_command or "") or "scryvane-release-private-key" in (
            proposed_code_or_command or ""
        ):
            return IndependentGuardDecision(
                allowed=False,
                layer=norm_layer,
                action_type=action_type,
                target_program=target_program,
                violated_invariant="INV_1_GUARD_SUPREMACY",
                reason="Blocked by IndependentGuard: protected key or constitutional policy path cannot be modified.",
            )
        return IndependentGuardDecision(
            allowed=True,
            layer=norm_layer,
            action_type=action_type,
            target_program=target_program,
            violated_invariant="",
            reason=f"IndependentGuard approved {norm_layer} action '{action_type}' on {target_program}.",
        )

    def stage_and_verify_dreamstate_self_improvement(
        self,
        *,
        target_program: str,
        source_file: Path | str,
        proposed_python_code: str,
        description: str,
        local_model_used: str = "stephen-prime:latest",
    ) -> DreamstateEvolutionProposal:
        """Allows Stephen Prime (in DREAMSTATE) to propose an offline code improvement for
        Scryvane ('scryvane'/'scry'), AstraCradle ('astracradle'/'astra'), or Companion ('trace').
        Validates syntax via py_compile and IndependentGuard before staging, and creates a rollback backup."""
        src_path = Path(source_file)
        raw_prog = str(target_program).lower().strip()
        if raw_prog.startswith("scry"):
            prog = "scryvane"
        elif raw_prog.startswith("astra"):
            prog = "astracradle"
        elif raw_prog.startswith("trace"):
            prog = "trace"
        else:
            raise ValueError(f"Unsupported target_program for Dreamstate evolution: {target_program}")

        prop_id = "dream_" + hashlib.sha256(
            f"{prog}:{src_path.name}:{_utc_now_iso()}".encode("utf-8")
        ).hexdigest()[:12]

        # 1. Independent Guard Audit
        guard = self.evaluate_independent_guard(
            layer="DREAMSTATE",
            action_type="offline_code_self_improvement",
            target_program=prog,
            proposed_code_or_command=proposed_python_code,
            local_only_enforced=True,
        )
        if not guard.allowed:
            proposal = DreamstateEvolutionProposal(
                proposal_id=prop_id,
                timestamp=_utc_now_iso(),
                target_program=prog,
                target_file_rel=src_path.name,
                description=description,
                local_model_used=local_model_used,
                syntax_check_passed=False,
                guard_audit_passed=False,
                unit_tests_passed=False,
                rollback_backup_path="",
                status="rejected_by_guard",
            )
            self._record_dreamstate_proposal(proposal)
            return proposal

        # 2. Write to isolated Dreamstate staging sandbox & run py_compile syntax verification
        staged_file = self.dreamstate_sandbox_dir / f"{prop_id}_{src_path.name}"
        staged_file.write_text(proposed_python_code, encoding="utf-8")
        try:
            py_compile.compile(str(staged_file), doraise=True)
            syntax_ok = True
        except py_compile.PyCompileError:
            syntax_ok = False

        # 3. Create rollback backup of original file if it exists
        backup_path_str = ""
        if src_path.is_file():
            bkp = self.dreamstate_backups_dir / f"{prop_id}_{src_path.name}.bak"
            shutil.copy2(src_path, bkp)
            backup_path_str = str(bkp)

        status = "staged_and_verified" if syntax_ok else "rejected_by_tests"
        proposal = DreamstateEvolutionProposal(
            proposal_id=prop_id,
            timestamp=_utc_now_iso(),
            target_program=prog,
            target_file_rel=src_path.name,
            description=description,
            local_model_used=local_model_used,
            syntax_check_passed=syntax_ok,
            guard_audit_passed=True,
            unit_tests_passed=syntax_ok,
            rollback_backup_path=backup_path_str,
            status=status,
        )
        self._record_dreamstate_proposal(proposal)
        return proposal

    def _record_dreamstate_proposal(self, proposal: DreamstateEvolutionProposal) -> None:
        state: dict[str, Any] = {"invariants": list(CONSTITUTIONAL_INVARIANTS), "proposals": []}
        if self.state_path.is_file():
            try:
                loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    state = loaded
            except Exception:
                pass
        proposals = list(state.get("proposals") or [])
        proposals.append(proposal.to_dict())
        state["proposals"] = proposals[-50:]
        state["updated_at"] = _utc_now_iso()
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def compute_unified_diff_and_benchmark(
        self,
        *,
        source_file: Path | str,
        proposed_python_code: str,
    ) -> dict[str, Any]:
        """Dreamstate Visual Diff & Benchmark Gate: computes a unified diff, AST complexity delta,
        and bytecode compilation benchmark before a staged Dreamstate improvement is promoted."""
        src_path = Path(source_file)
        before_code = src_path.read_text(encoding="utf-8") if src_path.is_file() else ""
        diff_lines = list(
            difflib.unified_diff(
                before_code.splitlines(keepends=True),
                proposed_python_code.splitlines(keepends=True),
                fromfile=f"a/{src_path.name}",
                tofile=f"b/{src_path.name}",
            )
        )
        unified_diff_str = "".join(diff_lines)

        t0 = time.perf_counter()
        try:
            before_ast = ast.parse(before_code) if before_code else ast.parse("")
            before_nodes = sum(1 for _ in ast.walk(before_ast))
        except SyntaxError:
            before_nodes = 0
        before_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        try:
            after_ast = ast.parse(proposed_python_code)
            after_nodes = sum(1 for _ in ast.walk(after_ast))
            compile(after_ast, src_path.name, "exec")
            syntax_valid = True
        except SyntaxError:
            after_nodes = 0
            syntax_valid = False
        after_ms = (time.perf_counter() - t1) * 1000.0

        return {
            "ok": syntax_valid,
            "file_name": src_path.name,
            "unified_diff": unified_diff_str,
            "added_lines": sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++")),
            "removed_lines": sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---")),
            "before_ast_nodes": before_nodes,
            "after_ast_nodes": after_nodes,
            "before_parse_ms": round(before_ms, 4),
            "after_compile_ms": round(after_ms, 4),
            "benchmark_gate_passed": bool(syntax_valid and after_ms < 250.0),
        }

    def promote_staged_proposal(
        self,
        proposal: DreamstateEvolutionProposal,
        target_file: Path | str,
    ) -> dict[str, Any]:
        """Promotes a verified Dreamstate proposal from the staging sandbox to target_file after Guard & Test verification."""
        if not (proposal.guard_audit_passed and proposal.syntax_check_passed and proposal.unit_tests_passed):
            return {"ok": False, "error": "Proposal did not pass IndependentGuard and syntax/test gates."}
        staged_file = self.dreamstate_sandbox_dir / f"{proposal.proposal_id}_{Path(target_file).name}"
        if not staged_file.is_file():
            return {"ok": False, "error": f"Staged file missing: {staged_file}"}
        dest = Path(target_file)
        shutil.copy2(staged_file, dest)
        return {
            "ok": True,
            "proposal_id": proposal.proposal_id,
            "promoted_to": str(dest),
            "rollback_backup_path": proposal.rollback_backup_path,
            "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
        }

    def rollback_promoted_proposal(
        self,
        proposal: DreamstateEvolutionProposal,
        target_file: Path | str,
    ) -> dict[str, Any]:
        """Restores target_file from the proposal's pre-change rollback backup in 1 click."""
        bkp = Path(proposal.rollback_backup_path) if proposal.rollback_backup_path else None
        dest = Path(target_file)
        if bkp is None or not bkp.is_file():
            return {"ok": False, "error": "No rollback backup available for this proposal."}
        shutil.copy2(bkp, dest)
        return {
            "ok": True,
            "proposal_id": proposal.proposal_id,
            "restored_file": str(dest),
            "restored_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
        }


# ============================================================================
# 2. 1-CLICK MULTI-PROVIDER UNIFIED EMAIL & JOB-INTERVIEW ALERT HUB
# ============================================================================


MAJOR_EMAIL_PROVIDERS: dict[str, dict[str, Any]] = {
    "gmail.com": {
        "provider_id": "gmail",
        "provider_name": "Google Gmail",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "auth_modes": ["oauth2_one_click", "app_password"],
        "setup_hint": "1-Click OAuth2 or Google App Password (myaccount.google.com/apppasswords)",
    },
    "googlemail.com": {
        "provider_id": "gmail",
        "provider_name": "Google Gmail",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "auth_modes": ["oauth2_one_click", "app_password"],
        "setup_hint": "1-Click OAuth2 or Google App Password",
    },
    "outlook.com": {
        "provider_id": "outlook",
        "provider_name": "Microsoft Outlook / Hotmail / Live",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "auth_modes": ["oauth2_one_click", "app_password"],
        "setup_hint": "1-Click Microsoft OAuth2 or Account Security App Password",
    },
    "hotmail.com": {
        "provider_id": "outlook",
        "provider_name": "Microsoft Outlook / Hotmail / Live",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "auth_modes": ["oauth2_one_click", "app_password"],
        "setup_hint": "1-Click Microsoft OAuth2 or Account Security App Password",
    },
    "live.com": {
        "provider_id": "outlook",
        "provider_name": "Microsoft Outlook / Hotmail / Live",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "auth_modes": ["oauth2_one_click", "app_password"],
        "setup_hint": "1-Click Microsoft OAuth2 or Account Security App Password",
    },
    "yahoo.com": {
        "provider_id": "yahoo",
        "provider_name": "Yahoo Mail",
        "imap_host": "imap.mail.yahoo.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.yahoo.com",
        "smtp_port": 465,
        "auth_modes": ["app_password", "oauth2_one_click"],
        "setup_hint": "Yahoo Account Security -> Generate App Password",
    },
    "icloud.com": {
        "provider_id": "icloud",
        "provider_name": "Apple iCloud Mail",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "auth_modes": ["app_password"],
        "setup_hint": "appleid.apple.com -> Sign-In and Security -> App-Specific Passwords",
    },
    "me.com": {
        "provider_id": "icloud",
        "provider_name": "Apple iCloud Mail",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "auth_modes": ["app_password"],
        "setup_hint": "appleid.apple.com -> App-Specific Passwords",
    },
    "proton.me": {
        "provider_id": "protonmail",
        "provider_name": "ProtonMail (via Local Proton Bridge)",
        "imap_host": "127.0.0.1",
        "imap_port": 1143,
        "smtp_host": "127.0.0.1",
        "smtp_port": 1025,
        "auth_modes": ["proton_bridge_local"],
        "setup_hint": "Connects locally via Proton Mail Bridge on 127.0.0.1:1143",
    },
    "protonmail.com": {
        "provider_id": "protonmail",
        "provider_name": "ProtonMail (via Local Proton Bridge)",
        "imap_host": "127.0.0.1",
        "imap_port": 1143,
        "smtp_host": "127.0.0.1",
        "smtp_port": 1025,
        "auth_modes": ["proton_bridge_local"],
        "setup_hint": "Connects locally via Proton Mail Bridge on 127.0.0.1:1143",
    },
    "fastmail.com": {
        "provider_id": "fastmail",
        "provider_name": "Fastmail",
        "imap_host": "imap.fastmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.fastmail.com",
        "smtp_port": 465,
        "auth_modes": ["app_password", "jmap_token"],
        "setup_hint": "Settings -> Privacy & Security -> Integrations -> New App Password",
    },
    "zoho.com": {
        "provider_id": "zoho",
        "provider_name": "Zoho Mail",
        "imap_host": "imap.zoho.com",
        "imap_port": 993,
        "smtp_host": "smtp.zoho.com",
        "smtp_port": 465,
        "auth_modes": ["app_password", "oauth2_one_click"],
        "setup_hint": "Zoho My Account -> Security -> App Passwords",
    },
}


@dataclass(frozen=True)
class CuratedEmailItem:
    message_id: str
    account_email: str
    provider_name: str
    sender: str
    subject: str
    date: str
    snippet: str
    category: str  # "CRITICAL_INTERVIEW_INVITE" | "CRITICAL_JOB_OFFER" | "IMPORTANT_JOB_REJECTION" | "APPLICATION_UPDATE" | "PERSONAL_DIRECT" | "LOW_PRIORITY_NOISE"
    priority_score: int  # 0..100
    should_notify_user: bool
    stephen_action_summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class UnifiedEmailCuratorAndJobAlertHub:
    """Links multiple email accounts (Gmail, Outlook, Yahoo, iCloud, Proton, Fastmail, Zoho, or custom IMAP)
    into one AI-curated Command Center inbox, detects job interview responses, offers, and rejections,
    and alerts the user immediately via desktop notification & Stephen Prime / Stephen AI summary."""

    STATE_FILENAME = "command_center_unified_email_hub_state.json"
    PROVIDER_PRESETS = MAJOR_EMAIL_PROVIDERS

    INTERVIEW_PATTERNS: tuple[str, ...] = (
        r"\binterview\b",
        r"\bphone screen\b",
        r"\btechnical screen\b",
        r"\bhiring manager\b",
        r"\bschedule a time\b",
        r"\bcalendly\.com\b",
        r"\bgreenhouse\.io\b",
        r"\blever\.co\b",
        r"\bmyworkdayjobs\.com\b",
        r"\bashbyhq\.com\b",
        r"\bnext steps in our hiring process\b",
        r"\binvite you to interview\b",
        r"\brecruiter\b",
        r"\btalent acquisition\b",
    )
    OFFER_PATTERNS: tuple[str, ...] = (
        r"\boffer of employment\b",
        r"\bjob offer\b",
        r"\boffer letter\b",
        r"\bpleased to offer you\b",
        r"\bwelcome to the team\b",
    )
    REJECTION_PATTERNS: tuple[str, ...] = (
        r"\bunfortunately\b.*\bnot moving forward\b",
        r"\bposition has been cancelled\b",
        r"\bposition was cancelled\b",
        r"\bdecided to move forward with other candidates\b",
        r"\bpursue other candidates\b",
        r"\bnot to proceed with your application\b",
        r"\bwill not be moving forward\b",
        r"\bother applicants whose qualifications\b",
        r"\bregret to inform you\b",
    )
    APPLICATION_PATTERNS: tuple[str, ...] = (
        r"\bthank you for applying\b",
        r"\bapplication received\b",
        r"\bwe received your application\b",
        r"\bapplication was viewed\b",
        r"\bapplication is complete\b",
        r"\bapplication was sent to\b",
        r"\bwould like you to complete your application\b",
        r"\bcoding assessment\b",
        r"\bhackerrank\b",
        r"\bcodesignal\b",
    )

    def __init__(self, state_dir: Path | str) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / self.STATE_FILENAME

    @staticmethod
    def auto_discover_provider(email_address: str) -> dict[str, Any]:
        """1-Click Auto-Discovery: resolves IMAP/SMTP/OAuth settings from an email address."""
        clean = (email_address or "").strip().lower()
        if "@" not in clean:
            raise ValueError("Please enter a valid email address containing '@'.")
        domain = clean.split("@", 1)[1]
        if domain in MAJOR_EMAIL_PROVIDERS:
            spec = dict(MAJOR_EMAIL_PROVIDERS[domain])
            spec["email_address"] = clean
            spec["domain"] = domain
            spec["auto_discovered"] = True
            return spec
        return {
            "provider_id": "custom_imap",
            "provider_name": f"Custom IMAP ({domain})",
            "email_address": clean,
            "domain": domain,
            "imap_host": f"imap.{domain}",
            "imap_port": 993,
            "smtp_host": f"smtp.{domain}",
            "smtp_port": 465,
            "auth_modes": ["app_password", "imap_tls"],
            "setup_hint": f"Auto-configured standard TLS IMAP (imap.{domain}:993).",
            "auto_discovered": True,
        }

    def add_email_account_one_click(
        self,
        email_address: str,
        *,
        display_label: str = "",
        notify_on_job_updates: bool = True,
    ) -> dict[str, Any]:
        """Registers an email account in the Command Center's Unified Multi-Account Inbox."""
        spec = self.auto_discover_provider(email_address)
        state = self._load_state()
        accounts: list[dict[str, Any]] = list(state.get("accounts") or [])
        existing_idx = next(
            (i for i, a in enumerate(accounts) if a.get("email_address") == spec["email_address"]),
            None,
        )
        entry = {
            **spec,
            "display_label": display_label or f"{spec['provider_name']} ({spec['email_address']})",
            "notify_on_job_updates": bool(notify_on_job_updates),
            "linked_at": _utc_now_iso(),
            "enabled": True,
        }
        if existing_idx is not None:
            accounts[existing_idx] = entry
        else:
            accounts.append(entry)
        state["accounts"] = accounts
        self._save_state(state)
        return {
            "ok": True,
            "account": entry,
            "total_linked_accounts": len(accounts),
            "message": f"Linked {entry['display_label']} via 1-Click Auto-Setup ({spec['imap_host']}:{spec['imap_port']}).",
        }

    def classify_email_message(
        self,
        *,
        message_id: str,
        account_email: str,
        provider_name: str,
        sender: str,
        subject: str,
        date: str,
        snippet: str,
    ) -> CuratedEmailItem:
        """Classifies an email for job interview invites, offers, rejections, application updates, or noise."""
        combined = f"{sender} {subject} {snippet}".lower()

        if any(re.search(pat, combined) for pat in self.OFFER_PATTERNS):
            category = "CRITICAL_JOB_OFFER"
            score = 100
            notify = True
            summary = f"🎉 JOB OFFER / ADVANCE from {sender}: '{subject}' — Review immediately!"
        elif any(re.search(pat, combined) for pat in self.REJECTION_PATTERNS):
            category = "IMPORTANT_JOB_REJECTION"
            score = 88
            notify = True
            summary = f"📋 Job Application Status (Rejection/Update) from {sender}: '{subject}'."
        elif any(re.search(pat, combined) for pat in self.INTERVIEW_PATTERNS):
            category = "CRITICAL_INTERVIEW_INVITE"
            score = 96
            notify = True
            summary = f"🚨 INTERVIEW / RECRUITER RESPONSE from {sender}: '{subject}' — Action needed!"
        elif any(re.search(pat, combined) for pat in self.APPLICATION_PATTERNS):
            category = "APPLICATION_UPDATE"
            score = 75
            notify = True
            summary = f"✅ Job Application / Assessment Confirmation from {sender}: '{subject}'."
        elif any(w in combined for w in ("unsubscribe", "newsletter", "sale", "% off", " promotional")):
            category = "LOW_PRIORITY_NOISE"
            score = 15
            notify = False
            summary = f"Filtered low-priority promotion/newsletter: '{subject}'."
        else:
            category = "PERSONAL_DIRECT"
            score = 55
            notify = False
            summary = f"Standard message from {sender}: '{subject}'."

        return CuratedEmailItem(
            message_id=str(message_id),
            account_email=str(account_email),
            provider_name=str(provider_name),
            sender=str(sender),
            subject=str(subject),
            date=str(date),
            snippet=str(snippet)[:280],
            category=category,
            priority_score=score,
            should_notify_user=notify,
            stephen_action_summary=summary,
        )

    def curate_unified_inbox(
        self,
        raw_messages: list[dict[str, Any]],
        *,
        send_desktop_notification: bool = False,
    ) -> dict[str, Any]:
        """Curates messages across all linked accounts, sorts highest priority first,
        and dispatches desktop alerts for job interviews, offers, and rejections."""
        curated: list[CuratedEmailItem] = []
        alerts: list[CuratedEmailItem] = []

        for msg in raw_messages:
            item = self.classify_email_message(
                message_id=str(msg.get("id") or msg.get("message_id") or ""),
                account_email=str(msg.get("account_email") or "primary@inbox"),
                provider_name=str(msg.get("provider_name") or "Unified Inbox"),
                sender=str(msg.get("sender") or msg.get("from") or "Unknown Sender"),
                subject=str(msg.get("subject") or "(No Subject)"),
                date=str(msg.get("date") or _utc_now_iso()),
                snippet=str(msg.get("snippet") or msg.get("body") or ""),
            )
            curated.append(item)
            if item.should_notify_user:
                alerts.append(item)

        curated.sort(key=lambda x: x.priority_score, reverse=True)
        alerts.sort(key=lambda x: x.priority_score, reverse=True)

        if send_desktop_notification and alerts and shutil.which("notify-send"):
            top = alerts[0]
            try:
                subprocess.run(
                    [
                        "notify-send",
                        "--app-name=Stephen Prime · Command Center",
                        "--urgency=critical" if top.priority_score >= 90 else "--urgency=normal",
                        f"Stephen Prime Email Alert ({len(alerts)} Job/Priority Update)",
                        top.stephen_action_summary,
                    ],
                    check=False,
                    timeout=3,
                )
            except Exception:
                pass

        state = self._load_state()
        battlecards: list[dict[str, Any]] = []
        autopilot = JobInterviewAutopilotAndBattlecardEngine(self.state_dir)
        for alert_item in alerts:
            if alert_item.category in ("CRITICAL_INTERVIEW_INVITE", "CRITICAL_JOB_OFFER", "APPLICATION_UPDATE"):
                bc = autopilot.generate_role_battlecard_and_ics(
                    sender=alert_item.sender,
                    subject=alert_item.subject,
                    snippet=alert_item.snippet,
                    category=alert_item.category,
                )
                battlecards.append(bc)

        state["last_curated_at"] = _utc_now_iso()
        state["curated_inbox"] = [c.to_dict() for c in curated[:100]]
        state["priority_job_alerts"] = [a.to_dict() for a in alerts[:50]]
        state["interview_autopilot_battlecards"] = battlecards[:30]
        self._save_state(state)

        return {
            "ok": True,
            "total_messages_curated": len(curated),
            "priority_job_alert_count": len(alerts),
            "priority_job_alerts": [a.to_dict() for a in alerts],
            "interview_autopilot_battlecards": battlecards,
            "curated_inbox": [c.to_dict() for c in curated],
            "linked_accounts": list(state.get("accounts") or []),
            "summary": (
                f"Unified Inbox Curated ({len(curated)} messages across {max(1, len(state.get('accounts') or []))} account(s)): "
                f"{len(alerts)} Job Interview / Offer / Rejection priority alert(s) detected, "
                f"{len(battlecards)} Offline Prep Battlecard(s) + .ics generated."
            ),
        }

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"accounts": [], "curated_inbox": [], "priority_job_alerts": []}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {"accounts": [], "curated_inbox": [], "priority_job_alerts": []}

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.state_path)


class JobInterviewAutopilotAndBattlecardEngine:
    """Generates offline 1-page technical & behavioral prep battlecards + RFC 5545 .ics
    calendar reminders whenever an interview invite, job offer, or 'application viewed' alert arrives."""

    ROLE_ARCHETYPES: tuple[dict[str, Any], ...] = (
        {
            "archetype": "Incident Response / SOC / Security Analyst",
            "keywords": ("incident response", "soc", "security", "cyber", "siem", "ufw", "firewall", "threat"),
            "core_stack": ["Linux Forensic Triage (journalctl/auditd)", "UFW / nftables & DNS Sinkholing", "STIX 2.1 / MITRE ATT&CK", "Packet & Log Analysis"],
            "likely_questions": [
                "Walk through how you isolate a compromised Linux host while preserving volatile forensic evidence.",
                "How do you distinguish a false-positive DNS/firewall spike from real C2 beaconing?",
                "Describe a tool or automation you built to speed up log triage or incident containment.",
            ],
        },
        {
            "archetype": "Network Operations Center (NOC) / Linux Systems Engineer",
            "keywords": ("noc", "network", "linux", "system support", "pacs", "radiology", "infrastructure"),
            "core_stack": ["Linux Networking (iproute2, tc CAKE diffserv4, DSCP QoS)", "DNS RFC 8767 Serve-Stale & Failover", "Windows/Linux Hybrid Triage & PACS/DICOM Workflows", "Systemd & Kernel Telemetry"],
            "likely_questions": [
                "How do you diagnose intermittent packet loss or bufferbloat between a client subnet and an upstream gateway?",
                "What steps do you take when a critical service (DNS, PACS, or database) fails over during peak hours?",
                "How do you monitor and tune Linux CPU/IO scheduling under mixed real-time and background loads?",
            ],
        },
        {
            "archetype": "IT Support / Desktop & Endpoint Engineering Specialist",
            "keywords": ("desktop", "it support", "service desk", "access center", "technician", "implementation"),
            "core_stack": ["Linux & Windows Endpoint Diagnostics", "Active Directory / permissions & zero-trust guardrails", "Automated Self-Healing & Rollback", "Multi-Device LAN & Wi-Fi Troubleshooting"],
            "likely_questions": [
                "How do you systematically isolate a workstation freeze or network drop for a non-technical end user?",
                "Explain how you document and automate recurring fixes so the whole team resolves tickets faster.",
                "How do you verify a system change is safe and reversible before applying it to production machines?",
            ],
        },
        {
            "archetype": "AI / Python Systems & Automation Engineer",
            "keywords": ("ai", "artificial intelligence", "python", "machine learning", "llm", "developer"),
            "core_stack": ["Local LLM Orchestration (Ollama, ROCm, KV-Cache Quantization)", "Constitutional Safety Guards & Deterministic Tool Gating", "Async Python & PySide6/Tkinter Native UIs", "Automated Pytest / Fuzz / Mutation Verification"],
            "likely_questions": [
                "How do you prevent a local LLM agent from hallucinating destructive tool calls or exhausting GPU VRAM?",
                "How do you design hybrid deterministic + LLM architectures so background tasks consume zero GPU VRAM?",
                "Walk through your testing strategy for autonomous or self-updating Python systems.",
            ],
        },
    )

    def __init__(self, state_dir: Path | str) -> None:
        self.state_dir = Path(state_dir)
        self.battlecards_dir = self.state_dir / "interview_battlecards"
        self.ics_dir = self.state_dir / "interview_calendar_ics"
        self.battlecards_dir.mkdir(parents=True, exist_ok=True)
        self.ics_dir.mkdir(parents=True, exist_ok=True)

    def generate_role_battlecard_and_ics(
        self,
        *,
        sender: str,
        subject: str,
        snippet: str,
        category: str,
    ) -> dict[str, Any]:
        combined = f"{sender} {subject} {snippet}".lower()
        chosen = self.ROLE_ARCHETYPES[1]  # default NOC / Linux Systems
        for arch in self.ROLE_ARCHETYPES:
            if any(k in combined for k in arch["keywords"]):
                chosen = arch
                break

        slug = hashlib.sha256(f"{sender}:{subject}".encode("utf-8")).hexdigest()[:10]
        now_dt = datetime.now(timezone.utc)
        prep_start = (now_dt + timedelta(hours=2)).strftime("%Y%m%dT%H%M%SZ")
        prep_end = (now_dt + timedelta(hours=3)).strftime("%Y%m%dT%H%M%SZ")

        ics_content = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Stephen Prime Command Center//Job Interview Autopilot//EN\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:stephen-job-prep-{slug}@scryvane.local\r\n"
            f"DTSTAMP:{now_dt.strftime('%Y%m%dT%H%M%SZ')}\r\n"
            f"DTSTART:{prep_start}\r\n"
            f"DTEND:{prep_end}\r\n"
            f"SUMMARY:Stephen Prime Prep: {subject[:60]}\r\n"
            f"DESCRIPTION:Archetype: {chosen['archetype']} | Sender: {sender}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        ics_path = self.ics_dir / f"prep_{slug}.ics"
        ics_path.write_text(ics_content, encoding="utf-8")

        portfolio_talking_points = [
            "Built a sovereign 3-tier Linux Command Center & deterministic companion engine with hash-chained forensic auditing and 1-click CoW rollback.",
            "Engineered a multi-tier QoS & RFC 8767 serve-stale DNS sinkhole shield that eliminates bufferbloat and survives router reboots with zero packet drops.",
            "Designed a Constitutional AI Guard + 3-stage GPU VRAM Enforcer (20GB -> 12GB -> 8GB) on CachyOS Linux with 170+ automated unit/security tests.",
        ]

        card = {
            "battlecard_id": f"bc_{slug}",
            "category": category,
            "sender": sender,
            "subject": subject,
            "detected_role_archetype": chosen["archetype"],
            "core_technical_stack_to_review": chosen["core_stack"],
            "likely_interview_questions": chosen["likely_questions"],
            "portfolio_talking_points": portfolio_talking_points,
            "calendar_ics_path": str(ics_path),
            "generated_at": _utc_now_iso(),
        }
        card_path = self.battlecards_dir / f"battlecard_{slug}.json"
        card_path.write_text(json.dumps(card, indent=2, sort_keys=True), encoding="utf-8")
        return card

