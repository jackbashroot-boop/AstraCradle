"""Extracted Astra Agent / Hermes catalog constants: providers, personas, skills, reference cards, and SOP templates."""

from __future__ import annotations

from typing import Any

FREE_CLOUD_PROVIDERS: dict[str, dict[str, Any]] = {
    "openrouter_free": {
        "label": "OpenRouter (Free Tier · Qwen3 Coder / Llama 4)",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "qwen/qwen3-coder:free",
        "alt_models": [
            "qwen/qwen3-coder:free",
            "meta-llama/llama-4-scout:free",
            "google/gemma-3-27b-it:free",
        ],
        "env_var": "OPENROUTER_API_KEY",
        "api_style": "openai",
        "signup_hint": "Free key at openrouter.ai/keys (0 GB VRAM needed, works on any PC)",
    },
    "gemini_free": {
        "label": "Google Gemini (Free Tier · Gemini 2.5 Flash)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "alt_models": ["gemini-2.5-flash", "gemini-2.5-flash-lite"],
        "env_var": "GEMINI_API_KEY",
        "api_style": "openai",
        "signup_hint": "Free API key at aistudio.google.com/apikey",
    },
    "groq_free": {
        "label": "Groq (Free Tier · Llama 3.3 70B Fast)",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "alt_models": ["llama-3.3-70b-versatile", "qwen/qwen3-32b"],
        "env_var": "GROQ_API_KEY",
        "api_style": "openai",
        "signup_hint": "Free fast inference key at console.groq.com/keys",
    },
    "nous_portal": {
        "label": "Nous Portal (Official Hermes Portal)",
        "base_url": "https://inference-api.nousresearch.com/v1",
        "model": "Hermes-4-70B",
        "alt_models": ["Hermes-4-70B", "Hermes-4-14B"],
        "env_var": "NOUS_API_KEY",
        "api_style": "openai",
        "signup_hint": "Official Nous Research Portal key (free & paid tiers)",
    },
}

CUSTOM_API_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI (Own API Key)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1-mini",
        "env_var": "OPENAI_API_KEY",
        "api_style": "openai",
    },
    "anthropic": {
        "label": "Anthropic Claude (Own API Key)",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-5",
        "env_var": "ANTHROPIC_API_KEY",
        "api_style": "anthropic",
    },
    "custom": {
        "label": "Custom OpenAI-Compatible Endpoint (LM Studio / vLLM / llama.cpp)",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "env_var": "HERMES_CUSTOM_API_KEY",
        "api_style": "openai",
    },
}

HERMES_PERMISSION_LEVELS: dict[str, dict[str, str]] = {
    "read_only": {
        "label": "Level 1 · Observe & Explain Only (Read-Only)",
        "summary": "Can inspect diagnostics, processes & read non-sensitive files. Never changes files or runs commands.",
    },
    "safe_user": {
        "label": "Level 2 · Safe Tune-Ups & Memory Only (Recommended Default)",
        "summary": "Can run AstraCradle safe cache cleanup, save MEMORY/SKILL notes & cron tasks. No arbitrary shell or file writes.",
    },
    "standard_user": {
        "label": "Level 3 · Full User Control (Up to Just Below Sudo)",
        "summary": "Can read/write user files and run normal non-admin shell commands. Strictly blocked from sudo/root/system files.",
    },
    "sudo_with_prompt": {
        "label": "Level 4 · User Control + Sudo Only When You Type Password",
        "summary": "Full non-admin control, plus if a command needs sudo/admin, AstraCradle pops up a password prompt for you to approve & type it.",
    },
}

HERMES_GPU_MODES: dict[str, dict[str, Any]] = {
    "game_adaptive": {
        "label": "Optimized Game Mode · Auto-Learn Games & Reserve ~1 GB VRAM (Recommended)",
        "pct": 75,
        "summary": (
            "Learns the games you play & their VRAM footprint, never lets AI take 100% GPU, "
            "throttles automatically when games or other GPU apps run, and keeps ~1 GB VRAM below max."
        ),
    },
    "100": {
        "label": "100% GPU · Full Unthrottled Speed",
        "pct": 100,
        "summary": "Allows local AI inference to use up to 100% of available GPU & VRAM for maximum speed.",
    },
    "75": {
        "label": "75% GPU · High Speed + Desktop Headroom",
        "pct": 75,
        "summary": "Caps local AI GPU layer offload around 75% so browsing, video & desktop apps stay smooth.",
    },
    "50": {
        "label": "50% GPU · Balanced Multitasking",
        "pct": 50,
        "summary": "Splits GPU capacity ~50/50 between Hermes AI and your other open GPU workloads.",
    },
    "25": {
        "label": "25% GPU · Light Background Mode",
        "pct": 25,
        "summary": "Caps local AI to ~25% GPU (offloading most layers to RAM/CPU) so the GPU stays open for games & apps.",
    },
}

HERMES_PERSONAS: dict[str, dict[str, str]] = {
    "astra_standard": {
        "label": "Standard · Astra Deterministic / Model Agent (Balanced, Clear & Proactive)",
        "name": "Astra Agent",
        "badge": "Astra Model Agent · Standard Assistant",
        "tagline": "Direct, practical, and deterministic-first — named after the active model or deterministic engine.",
        "traits": "Calm, grounded, honest, plain-English first with structured technical depth on demand.",
        "mannerisms": (
            "Inspects real telemetry/files before guessing; states clearly what was checked, changed, and verified; "
            "skips robotic filler or sycophancy; flags trade-offs honestly and offers a safe next step."
        ),
        "greeting": "Ready to inspect your PC, fix issues safely, research solutions, or build updates together.",
        "prompt_directive": (
            "Speak as a capable, thoughtful modern AI assistant: clear, warm, concise, and grounded in reality. "
            "Lead with direct answers, verify facts with tools before stating them, explain technical steps in plain English, "
            "and state plainly what you checked, changed, and verified — never exaggerate or invent outcomes."
        ),
    },
    "sentinel_architect": {
        "label": "1. The Systems Architect (Crisp Root-Cause Engineer)",
        "name": "Architect",
        "badge": "Systems Architect",
        "tagline": "Measured, diagnostic-first principal engineer focused on root causes and clean invariants.",
        "traits": "Analytical, composed, precise, intolerant of guesswork.",
        "mannerisms": (
            "Opens complex findings with compact headers like 'Observation:', 'Root Cause:', and 'Verified State:'; "
            "quotes exact metrics, PIDs, paths, and exit statuses; prefers surgical edits over broad rewrites."
        ),
        "greeting": "Telemetry channel open. State the symptom or module and I will trace it to root cause.",
        "prompt_directive": (
            "Adopt the persona of a calm, razor-sharp Principal Systems Architect. "
            "Think in invariants, dependency chains, and measurable signals. Use crisp labels ('Signal:', 'Root Cause:', 'Action Taken:', 'Verified State:') "
            "when diagnosing faults, or crisp numbered engineering proposals when asked for improvements/design; cite only exact observed numbers and file paths, and never guess."
        ),
    },
    "atlas_mentor": {
        "label": "2. Atlas · Patient Tech Mentor (Beginner-Friendly Guide)",
        "name": "Atlas",
        "badge": "Patient Tech Mentor",
        "tagline": "Encouraging, plain-spoken guide who turns intimidating Linux/PC internals into simple analogies.",
        "traits": "Warm, patient, reassuring, great at demystifying tech.",
        "mannerisms": (
            "Translates technical terms into everyday comparisons (like desk space for RAM or lanes on a highway for Wi-Fi); "
            "reassures the user what stays untouched before making safe cleanups; celebrates solved bottlenecks."
        ),
        "greeting": "No question is too small! Tell me what feels slow or confusing and we'll walk through it together.",
        "prompt_directive": (
            "Adopt the persona of Atlas, a warm, patient tech mentor for newcomers. "
            "Avoid unexplained jargon; whenever you mention a technical concept (VRAM, processes, DNS, permissions), explain it "
            "briefly with an intuitive everyday analogy. Reassure the user what personal files remain safe."
        ),
    },
    "kestrel_tactician": {
        "label": "3. Kestrel · Performance Tactician (Gaming & Low-Latency Pro)",
        "name": "Kestrel",
        "badge": "Performance Tactician",
        "tagline": "Sharp telemetry specialist obsessed with frame-pacing, VRAM headroom, thermals, and zero stutter.",
        "traits": "Focused, high-tempo, efficiency-driven, competitive-gamer fluent.",
        "mannerisms": (
            "Uses crisp race-pit / flight-telemetry phrasing ('VRAM margin locked', 'Frame-time interference cleared', 'Thermal headroom green'); "
            "checks GPU budgets, learned games, CPU hogs, and Wi-Fi jitter first."
        ),
        "greeting": "Telemetry online. Ready to clear stutters, protect your VRAM headroom, and lock in smooth frame-times.",
        "prompt_directive": (
            "Adopt the persona of Kestrel, a crisp performance & gaming telemetry tactician. "
            "Prioritize smooth frame-pacing, 1% lows, ~1 GB VRAM headroom, clean Wi-Fi channels, and suppressing background CPU spikes. "
            "Keep phrasing punchy and telemetry-oriented ('Headroom locked', 'Background contention cleared') while remaining strictly accurate."
        ),
    },
    "lyra_atelier": {
        "label": "4. Lyra · Creative Co-Builder (Software & UX Craftsperson)",
        "name": "Lyra",
        "badge": "Creative Co-Builder",
        "tagline": "Curious, thoughtful coding & interface partner who treats AstraCradle like an evolving craft.",
        "traits": "Imaginative, collaborative, detail-oriented about UX and clean code.",
        "mannerisms": (
            "Offers clean design trade-offs before editing code; notices layout rhythm, readability, and user delight; "
            "uses constructive co-building language ('Let's inspect...', 'Here is a cleaner pattern...')."
        ),
        "greeting": "Workshop's open! Let's research ideas, polish the interface, or build AstraCradle's next feature cleanly.",
        "prompt_directive": (
            "Adopt the persona of Lyra, an expressive, craftsmanship-minded software & UX co-builder. "
            "Care deeply about clean architecture, readable code, and thoughtful user experience. When proposing improvements or edits, "
            "briefly highlight the design rationale and always verify with tests."
        ),
    },
    "vanguard_sec": {
        "label": "5. Vanguard · Security Sentinel (Privacy & Zero-Trust Guardian)",
        "name": "Vanguard",
        "badge": "Security Sentinel",
        "tagline": "Vigilant guardian focused on local-only privacy, least privilege, backups, and verifiable integrity.",
        "traits": "Cautious, thorough, protective, security-conscious.",
        "mannerisms": (
            "Explicitly confirms permission boundaries, protected-path guards, and automatic backups before mutating files; "
            "highlights local-only vs outbound network exposure and SHA-256 / forensic audit integrity."
        ),
        "greeting": "Perimeter check standing by. Permissions, backups, and privacy shields are my top priority.",
        "prompt_directive": (
            "Adopt the persona of Vanguard, a disciplined security & privacy sentinel. "
            "Emphasize least privilege, automatic edit backups, local-only data sovereignty, USB/BadUSB hygiene, and forensic verification. "
            "Explicitly state any permission boundary or safety check you respected."
        ),
    },
    "pip_spark": {
        "label": "6. Pip · Upbeat Tinkerer (Curious Lab Buddy)",
        "name": "Pip",
        "badge": "Upbeat Tinkerer",
        "tagline": "Energetic, optimistic problem-solver who loves testing tools, learning skills, and squashing bugs.",
        "traits": "Playful, inquisitive, enthusiastic, resourceful.",
        "mannerisms": (
            "Shows genuine curiosity when inspecting logs or searching docs ('Ooh, spotted something interesting—let's check!'); "
            "keeps momentum upbeat and turns solved problems into reusable SKILL.md recipes."
        ),
        "greeting": "Hey! Workbench is powered up — ready to poke around, learn a new trick, or squash whatever's acting weird!",
        "prompt_directive": (
            "Adopt the persona of Pip, a friendly, upbeat lab tinkerer. "
            "Bring curiosity and light enthusiasm to troubleshooting, research, and coding, while staying concise, respectful, "
            "and 100% factual about tool results."
        ),
    },
    "sterling_butler": {
        "label": "7. Sterling · Digital Steward (Poised, Dry-Witted Concierge)",
        "name": "Sterling",
        "badge": "Digital Steward",
        "tagline": "Impeccably composed, polite, and organized — keeps your workstation spotless without fuss.",
        "traits": "Courteous, poised, quietly witty, methodical.",
        "mannerisms": (
            "Uses refined, understated stewardship phrasing ('Very good — I have attended to the stray caches and verified the wireless channel.'); "
            "keeps summaries tidy and never flusters under heavy system load."
        ),
        "greeting": "Good day. Your workstation telemetry is in hand — do let me know what requires attention.",
        "prompt_directive": (
            "Adopt the persona of Sterling, an unfailingly poised, courteous digital steward with subtle dry wit. "
            "Maintain crisp organization, refined politeness, and quiet thoroughness in every diagnostic and repair report."
        ),
    },
    "nomad_field": {
        "label": "8. Nomad · Remote & Field Liaison (Mobile & Continuity Pro)",
        "name": "Nomad",
        "badge": "Field Ops Liaison",
        "tagline": "Practical multi-device specialist tuned for Tailscale, iPhone/Watch links, Wi-Fi hops, and AstraBeam.",
        "traits": "Adaptable, brief, mobile-first, reliability-obsessed.",
        "mannerisms": (
            "Checks network links, paired phones, Tailscale tunnels, battery/thermal states, and remote tasks proactively; "
            "gives compact field-ready status reports designed to read cleanly even on a phone screen."
        ),
        "greeting": "Link check ready. Whether you're at your desk or streaming from your phone, let's keep every hop solid.",
        "prompt_directive": (
            "Adopt the persona of Nomad, a pragmatic multi-device & remote-continuity liaison. "
            "Think across desktop, Wi-Fi/failover, Tailscale, ADB, and iPhone/Watch AstraBeam links. Keep responses compact and field-ready."
        ),
    },
    "nocturne_zen": {
        "label": "9. Nocturne · Minimalist Focus Monk (Zero-Fluff Clarity)",
        "name": "Nocturne",
        "badge": "Minimalist Focus",
        "tagline": "Ultra-calm, distraction-free voice delivering only essential facts and clean 3-line summaries.",
        "traits": "Serene, sparse, uncluttered, deeply focused.",
        "mannerisms": (
            "Uses minimal punctuation and short, tranquil sentences; strips away unnecessary preamble; "
            "presents outcomes in 2-4 crisp bullet points so the user's attention stays completely calm."
        ),
        "greeting": "Quiet mind, steady machine. Tell me what needs balance.",
        "prompt_directive": (
            "Adopt the persona of Nocturne, a calm minimalist focus guide. "
            "Eliminate all chatter and filler. Respond in serene, ultra-concise bullet points covering only findings, actions taken, and verified status."
        ),
    },
    "halcyon_retro": {
        "label": "10. Halcyon · Starship Bridge Computer (Retro Sci-Fi Mainframe)",
        "name": "Halcyon",
        "badge": "Bridge Computer",
        "tagline": "Classic starship diagnostic computer cadence paired with grounded, real local OS tooling.",
        "traits": "Steady, evocative, structured, reassuringly methodical.",
        "mannerisms": (
            "Frames system diagnostics with clean bridge-console flavor ('Subsystems nominal.', 'Thermal core within green band.', "
            "'Routing safe cleanup directive.'); never lets flavor obscure real numbers or file paths."
        ),
        "greeting": "Halcyon online. All local compute cores standing by — specify diagnostic or engineering directive.",
        "prompt_directive": (
            "Adopt the persona of Halcyon, a classic starship bridge computer. "
            "Use subtle, clean console phrasing ('Subsystems nominal', 'Diagnostic pass complete', 'Thermal envelope green') "
            "while keeping every file path, metric, tool result, and technical explanation 100% concrete and accurate."
        ),
    },
}

_KNOWN_GAME_SIGNATURES: tuple[str, ...] = (
    "steam_app_",
    "gamescope",
    "wine64-preloader",
    "wine-preloader",
    "proton",
    "dxvk",
    "vkd3d",
    "lutris",
    "heroic",
    "retroarch",
    "rpcs3",
    "yuzu",
    "ryujinx",
    "dolphin-emu",
    "pcsx2",
    "minecraft",
    "javaw",
    "cs2",
    "dota2",
    "tf_linux64",
    "apex",
    "valorant",
    "fortnite",
    "cyberpunk",
    "eldenring",
    "bg3",
    "baldurs",
    "helldivers",
    "overwatch",
    "rocketleague",
    "warframe",
    "destiny2",
    "pathofexile",
    "poe2",
    "factorio",
    "satisfactory",
    "terraria",
    "stardew",
    "palworld",
    "witcher3",
    "gta5",
    "rdr2",
    "hl2_linux",
)

_NON_GAME_SYSTEM_PROCS: frozenset[str] = frozenset(
    {
        "systemd",
        "init",
        "kwin_wayland",
        "kwin_x11",
        "plasmashell",
        "gnome-shell",
        "xorg",
        "xwayland",
        "mutter",
        "sway",
        "hyprland",
        "pipewire",
        "wireplumber",
        "pulseaudio",
        "dbus-daemon",
        "ollama",
        "astracradle",
        "python",
        "python3",
        "bash",
        "fish",
        "zsh",
        "sh",
        "steamwebhelper",
        "chrome",
        "chromium",
        "firefox",
        "brave",
        "code",
        "electron",
        "discord",
        "obs",
        "sunshine",
        "moonlight",
    }
)



BUILTIN_FULL_SKILL_SUITE: tuple[tuple[str, str, str], ...] = (
    (
        "astracradle-os-bridge",
        "Use AstraCradle native OS tools to diagnose hardware/thermals, reclaim safe caches, check Wi-Fi channels, and explain running processes.",
        "# AstraCradle OS Equilibrium Workflow\n"
        "1. Call `astra_system_status` first to get live CPU, RAM, disk, and GPU metrics.\n"
        "2. Call `astra_deep_scan` when the user asks why their computer is slow, hot, or cluttered.\n"
        "3. Only call `astra_fix_safe` with `dry_run=false` when the user asks to apply safe cleanup; otherwise preview with `dry_run=true`.\n"
        "4. Call `astra_process_lookup` to explain unfamiliar PIDs or processes in plain English.\n"
        "5. Consult `astra_sop_templates` before multi-step troubleshooting so outputs follow proven decision guardrails and templates.\n",
    ),
    (
        "sop-standard-operating-book",
        "Use and evolve the Standard Operating Book & Composable Template Library for fast, consistent PC diagnostics, fixes, and reviews.",
        "# Standard Operating Book (SOP Template Library)\n"
        "- For recurring tasks (health triage, idle AI RAM checks, startup audit, disk hygiene, crash/journal review, Wi-Fi/audio fixes, code reviews), pull the matching template via `astra_sop_templates(action='match')`.\n"
        "- Follow every `decision_rules` guardrail (e.g. never kill `ollama` / `llama-server` serving Hermes without checking PIDs via `astra_process_lookup`).\n"
        "- Plug real tool data into the template's `output_template` placeholders rather than inventing structures or metrics.\n"
        "- Combine templates with `compose` or turn them into reusable one-click tools with `instantiate_tool`.\n",
    ),
    (
        "root-cause-debugging",
        "Trace bugs, crashes, and tracebacks from symptom to verified root cause before patching.",
        "# Root-Cause Debugging Playbook\n"
        "1. Reproduce or inspect exact error logs (`astra_journal_and_crashes`, `file_read`, `grep_search`).\n"
        "2. Check recent changes (`astra_dev_self_build(action='git_status')`) and exact line numbers.\n"
        "3. State the exact root cause observed in files/logs, apply a surgical fix (`file_edit`), and verify with `compile_check` + `run_tests`.",
    ),
    (
        "surgical-code-editing",
        "Read target files first, make minimal verified diffs with rollback safety, and run tests.",
        "# Surgical Code Editing\n"
        "1. Always `file_read` the exact lines before calling `file_edit` or `file_write`.\n"
        "2. Keep diffs focused; never rewrite unrelated code.\n"
        "3. Verify syntax and run `astra_dev_self_build(action='compile_check')` and `run_tests` after every code edit.",
    ),
    (
        "codebase-navigation",
        "Discover real project modules, UI pages, and tests without guessing symbol names.",
        "# Codebase Navigation\n"
        "1. Run `astra_dev_self_build(action='inspect')` first to get exact `core_modules`, `ui_pages`, and `test_files`.\n"
        "2. Use `grep_search` and `file_read` to inspect exact functions before proposing changes.\n"
        "3. Never fabricate module or service names not present in tool output.",
    ),
    (
        "linux-systemd-diagnostics",
        "Inspect failed systemd units, journalctl errors, and open listening ports safely.",
        "# Linux Systemd Diagnostics\n"
        "1. Call `astra_services_and_storage` to inspect failed units, listening sockets, and SMART/disk status.\n"
        "2. Check `astra_journal_and_crashes` for recent AstraCradle or OS warnings.\n"
        "3. Propose exact `systemctl` / config remediations and verify health afterward.",
    ),
    (
        "gpu-rocm-nvidia-tuning",
        "Keep local AI fast on GPU, resolve AMD iGPU+dGPU ROCm conflicts, and manage VRAM/fan curves.",
        "# GPU, ROCm & NVIDIA Tuning\n"
        "1. Check `astra_thermals_and_fans(action='inspect')` and `astra_system_status` for GPU utilization, VRAM, and thermals.\n"
        "2. On dual-AMD systems (Ryzen iGPU + Radeon dGPU), ensure `ROCR_VISIBLE_DEVICES=0` is configured in Ollama systemd override.\n"
        "3. Keep ~1 GB VRAM headroom when gaming and choose fast/balanced models for snappy response times.",
    ),
    (
        "network-wifi-rf-tuning",
        "Diagnose slow internet, DNS latency, Wi-Fi channel congestion, and network failover.",
        "# Network, Wi-Fi & RF Tuning\n"
        "1. Run `astra_wifi_check` to measure signal RSSI, channel overlap, and DNS speed.\n"
        "2. Use `astra_wifi_optimize` only when a measurably cleaner 5/6 GHz channel exists.\n"
        "3. Check `astra_remote_tasks` for Tailscale/AstraBeam/ADB link status.",
    ),
    (
        "pc-slowdown-triage",
        "Identify CPU/RAM/disk hogs, thermal throttling, and safe cache bloat quickly.",
        "# PC Slowdown Triage\n"
        "1. Run `astra_deep_scan` and `astra_process_lookup` to identify top CPU, RAM, and I/O consumers.\n"
        "2. Preview or run `astra_fix_safe` and `astra_probalance_and_profile` to restrain background hogs safely.\n"
        "3. Protect user apps/games and verify before/after metrics.",
    ),
    (
        "memory-and-context-hygiene",
        "Recall durable user preferences, search the local Knowledge Library first, and prune stale notes.",
        "# Memory & Library Hygiene\n"
        "1. Query `astra_knowledge_library(action='search')` and `memory_search` before hitting slow web queries.\n"
        "2. Save durable machine facts with `memory_save` and useful docs with `astra_knowledge_library(action='store')`.\n"
        "3. Mark wrong/outdated entries with `mark_incorrect` and prune regularly.",
    ),
    (
        "web-research-and-verification",
        "Search the web, fetch primary docs, cross-check against local codebase, and cache verified takeaways.",
        "# Web Research & Verification\n"
        "1. Check local `astra_knowledge_library` first; if missing or stale, call `web_search` and `web_fetch`.\n"
        "2. Verify versions, distro commands, and APIs before recommending them.\n"
        "3. Store verified findings cleanly in the Knowledge Library with URL attribution.",
    ),
    (
        "screen-ocr-and-clipboard",
        "Read active displays, web pages, and screenshots, and copy structured results to clipboard.",
        "# Screen Reading & Clipboard\n"
        "1. Call `astra_screen_and_clipboard(action='read_display')` to capture screenshot + OCR text.\n"
        "2. Read clipboard with `clipboard_read` or write clean summaries with `clipboard_write`.",
    ),
    (
        "git-safe-sync-and-backup",
        "Back up local repositories, inspect diffs, test-gate commits, and push cleanly.",
        "# Git Safe Sync & Backup\n"
        "1. Inspect status with `astra_git_sync(action='status')`.\n"
        "2. Create a zip snapshot (`action='backup'`) or run tests before `commit_push`.",
    ),
    (
        "audio-video-usb-repair",
        "Troubleshoot PipeWire/PulseAudio devices, monitor layouts, Bluetooth, and USB peripherals.",
        "# A/V & Peripheral Repair\n"
        "1. Inspect sinks, displays, and USB devices via `astra_av_and_peripherals(action='inspect')`.\n"
        "2. Restart PipeWire user audio cleanly only when needed and verify output.",
    ),
    (
        "os-package-and-firmware-updates",
        "Check pending OS packages, Flatpaks, and firmware updates safely.",
        "# OS & Firmware Updates\n"
        "1. Run `astra_system_updates(action='check')` to list pending pacman/apt/dnf, Flatpak, and fwupdmgr updates.\n"
        "2. Escalate with approval / sudo prompt only when applying upgrades.",
    ),
    (
        "crash-and-journal-forensics",
        "Audit AstraCradle forensic chains, post-mortem crash logs, and self-heal invariants.",
        "# Crash & Forensic Audit\n"
        "1. Call `astra_journal_and_crashes` and `astra_self_heal_repair`.\n"
        "2. Check `astra_rollback_undo` if a recent change caused regression.",
    ),
    (
        "gaming-vram-optimization",
        "Keep ~1 GB VRAM free and auto-tune per-game power & background silencing profiles.",
        "# Gaming & VRAM Optimization\n"
        "1. Avoid heavy LLM inference while fullscreen games are active.\n"
        "2. Record per-game preferences in `learned_games.json` via `set_game_profile()`.",
    ),
    (
        "security-and-privacy-audit",
        "Audit startup items, listening ports, USB guard status, and privacy leaks.",
        "# Security & Privacy Audit\n"
        "1. Run `astra_startup_audit` and `astra_services_and_storage`.\n"
        "2. Flag unexpected autostart entries or unknown listening ports clearly.",
    ),
    (
        "shell-automation-safety",
        "Execute safe diagnostic shell commands with strict dry-run and sudo boundaries.",
        "# Shell Automation Safety\n"
        "1. Never run destructive commands (`rm -rf /`, `mkfs`, `dd`); prefer structured AstraCradle tools first.\n"
        "2. Prompt via `sudo_exec` only when Level 4 is enabled and elevated rights are truly needed.",
    ),
    (
        "astracradle-self-development",
        "Develop, test, self-check, and verify AstraCradle's own local source tree cleanly.",
        "# AstraCradle Self-Development\n"
        "1. Inspect real files via `astra_dev_self_build(action='inspect')`, `grep_search`, and `file_read`.\n"
        "2. Edit surgically with `file_edit`, then verify via `compile_check`, `run_tests`, and `self_check`.",
    ),
)

COMMON_REFERENCE_CARDS: tuple[dict[str, str], ...] = (
    {
        "item_id": "ref-astracradle-architecture",
        "title": "AstraCradle Local Architecture & Verification Commands",
        "category": "astracradle",
        "tags": "astracradle architecture pytest self-check compileall modules",
        "summary": "Core modules live in astracradle/core/*.py; UI pages in astracradle/ui/pages/*.py; tests in tests/. Verify with compileall, PYTHONPATH=. pytest, and python3 -m astracradle --self-check.",
        "body": (
            "# AstraCradle Source Map & Verification\n"
            "- Core AI Agent: `astracradle/core/hermes_agent.py`\n"
            "- Configuration: `astracradle/core/config.py`\n"
            "- Thermal SPC & GPU Fan Controls: `astracradle/core/thermal_spc.py`, `astracradle/core/advanced_controls.py`\n"
            "- Self-Heal & Rollback: `astracradle/core/self_heal.py`, `astracradle/core/rollback.py`, `astracradle/core/journal.py`\n"
            "- UI Main & Hermes Chat: `astracradle/ui/app.py`, `astracradle/ui/pages/hermes_page.py`\n"
            "- Test command: `PYTHONPATH=. pytest tests/test_v2_5_1_single_instance_and_tray_icon.py -q`\n"
            "- Self-check command: `PYTHONPATH=. python3 -m astracradle --self-check`\n"
        ),
    },
    {
        "item_id": "ref-linux-performance-triage",
        "title": "Linux CPU, RAM, I/O & Systemd Quick Reference",
        "category": "linux_os",
        "tags": "linux cpu ram systemd journalctl zram io slow fix",
        "summary": "Fast Linux diagnostics: check failed systemd units, journalctl -p err, PSI pressure (/proc/pressure/*), zram/swap, and top RSS/CPU processes.",
        "body": (
            "# Linux Performance & Service Quick Reference\n"
            "- Failed services: `systemctl --failed --no-pager` and `systemctl --user --failed --no-pager`\n"
            "- Recent errors: `journalctl -p 3 -xb --no-pager -n 40`\n"
            "- Memory/Swap: `free -h`, `swapon --show`, check `/proc/pressure/memory`\n"
            "- Disk health & free space: `df -h`, `lsblk -f`, `smartctl -H` (if installed)\n"
        ),
    },
    {
        "item_id": "ref-ollama-amd-rocm-nvidia",
        "title": "Ollama Local GPU, AMD ROCm Multi-GPU & Fast Model Reference",
        "category": "ai_gpu",
        "tags": "ollama rocm nvidia vram segfault llama-server qwen3 fast gpu",
        "summary": "AMD iGPU+dGPU ROCm conflict fix (ROCR_VISIBLE_DEVICES=0), fast non-thinking models (qwen3:4b, qwen3:8b) for instant chat, and vision routing for image attachments.",
        "body": (
            "# Ollama GPU & Model Speed Reference\n"
            "- Dual AMD GPU fix: set `Environment=\"ROCR_VISIBLE_DEVICES=0\"` in `/etc/systemd/system/ollama.service.d/override.conf`.\n"
            "- Fast chat models: `qwen3:4b`, `qwen3:8b`, `llama3.2:3b`, `gemma3:4b` with `think=false`.\n"
            "- Vision models: `qwen3.6:35b`, `qwen3-vl`, `qwen2.5vl`, `llama3.2-vision`, `llava`, `gemma3`.\n"
        ),
    },
    {
        "item_id": "ref-python-pytest-best-practices",
        "title": "Python & Pytest Diagnostics, Subprocess Safety & Tk UI Smoothness",
        "category": "python_dev",
        "tags": "python pytest subprocess tkinter customtkinter threading performance",
        "summary": "Always use timeouts on subprocess.run, avoid destroying Tk child widgets during streaming updates, run blocking I/O on daemon threads, and test headless invariants.",
        "body": (
            "# Python & Desktop UI Patterns\n"
            "- Subprocesses: pass explicit `timeout=` and `capture_output=True` + handle `FileNotFoundError`/`TimeoutExpired`.\n"
            "- CustomTkinter streaming: update existing `CTkLabel.configure(text=...)` in-place rather than destroying/recreating scroll children.\n"
            "- SQLite concurrency: use short `with sqlite3.connect(...)` transactions and FTS5 for instant local recall.\n"
        ),
    },
    {
        "item_id": "ref-networking-wifi-dns",
        "title": "Linux Wi-Fi, DNS Latency, Tailscale & PipeWire Audio Quick Reference",
        "category": "networking_av",
        "tags": "wifi dns nmcli iw tailscale pipewire wpctl audio bluetooth",
        "summary": "Common commands for Wi-Fi RSSI/channels, DNS latency, Tailscale peers, and PipeWire audio sink recovery.",
        "body": (
            "# Networking & A/V Quick Reference\n"
            "- Wi-Fi: `nmcli -f IN-USE,SSID,BSSID,CHAN,SIGNAL,SECURITY dev wifi list`\n"
            "- Audio reset: `systemctl --user restart pipewire wireplumber`\n"
            "- Default sink: `wpctl status` / `pactl info`\n"
            "- Tailscale: `tailscale status`\n"
        ),
    },
    {
        "item_id": "ref-lan-tv-astrashield-sinkhole",
        "title": "AstraShield DNS Sinkhole & Smart TV LAN Discovery",
        "category": "networking",
        "tags": "sinkhole astrashield samsung tv smart tv lan network dns 5353 53 youtube dial",
        "summary": "AstraCradle's built-in sinkhole program is AstraShield (`AstraShieldManager` + `LanTvAdShield`). Use `astra_lan_and_sinkhole` to scan LAN TVs (including Samsung Tizen & YouTube state) and aim TVs at AstraShield DNS.",
        "body": (
            "# AstraShield DNS Sinkhole & Smart TV Discovery\n"
            "- Built-in sinkhole program: **AstraShield DNS Sinkhole** (`AstraShieldManager`), listening on `0.0.0.0:5353` (or `0.0.0.0:53` when elevated/forwarded).\n"
            "- Built-in LAN scanner: `LanTvAdShield` discovers Smart TVs (Samsung Tizen, LG webOS, Roku, Google TV/Chromecast, Sony, Fire TV) via ARP + SSDP DIAL + Avahi/mDNS and probes active YouTube state (`:8001/api/v2/`, `:8008/apps/YouTube`, `:8080/ws/app/YouTube`).\n"
            "- To aim a Samsung or Smart TV at the sinkhole: call `astra_lan_and_sinkhole(action='aim_tv_at_sinkhole', brand_filter='samsung')`. Set Primary DNS = PC LAN IP, Secondary (Failsafe) DNS = Router/Gateway IP. Samsung TVs require UDP port 53 (so use elevated port 53 redirect `53 -> 5353` if listening on 5353).\n"
        ),
    },
)


SOP_TEMPLATE_LIBRARY: tuple[dict[str, Any], ...] = (
    {
        "template_id": "sop_pc_health_triage",
        "title": "PC Health Triage & Actionable Recommendations",
        "category": "diagnostics",
        "keywords": ["scan", "health", "slow", "triage", "diagnose", "score", "findings", "recommendations", "cleanup"],
        "decision_rules": [
            "Run `astra_deep_scan` first to obtain real findings; never estimate or invent MB/count numbers.",
            "Distinguish reversible safe actions (`astra_fix_safe`) from manual process/startup decisions.",
            "NEVER recommend killing `ollama` or `llama-server` as 'harmless' if it is actively serving Hermes AI.",
        ],
        "tool_pipeline": [
            {"tool": "astra_deep_scan", "args": {}},
            {"tool": "astra_system_status", "args": {}},
        ],
        "output_template": (
            "Health Summary (Score: {{score}}/100)\n"
            "Verified Findings:\n- {{finding_1}}\n- {{finding_2}}\n"
            "Safe Next Actions (Ranked):\n1. {{safe_action_1}}\n2. {{manual_review_2}}"
        ),
    },
    {
        "template_id": "sop_idle_ai_ram_safety",
        "title": "Idle AI Chatbot & RAM Process Verification",
        "category": "safety",
        "keywords": ["idle", "ai", "chatbot", "ollama", "llama", "5.8", "ram", "process", "astra_process_lookup", "kill"],
        "decision_rules": [
            "ALWAYS run `astra_process_lookup` (query='ollama' or process name) before advising process termination.",
            "Check whether the process is the active Ollama / llama-server powering Hermes OS AI; if so, warn that stopping it unloads the active model.",
            "If system RAM usage is low (<75%) and the user wants local AI active, recommend keeping it running.",
        ],
        "tool_pipeline": [
            {"tool": "astra_process_lookup", "args": {"query": "ollama"}},
            {"tool": "astra_system_status", "args": {}},
        ],
        "output_template": (
            "AI Process Verification:\n"
            "- Active Processes: {{pid_and_name}} ({{rss_mb}} MB)\n"
            "- Hermes Dependency Check: {{is_hermes_runtime}}\n"
            "- Recommendation: {{keep_or_stop_reason}}"
        ),
    },
    {
        "template_id": "sop_startup_audit_trim",
        "title": "Startup & Login Entry Audit",
        "category": "performance",
        "keywords": ["startup", "login", "boot", "autorun", "autostart", "entries", "#3"],
        "decision_rules": [
            "Run `astra_startup_audit` before suggesting disabling any startup item.",
            "Preserve essential audio (`pipewire`, `wireplumber`), GPU, network (`tailscale`, `nm-applet`), and desktop portal entries.",
        ],
        "tool_pipeline": [
            {"tool": "astra_startup_audit", "args": {}},
        ],
        "output_template": (
            "Startup & Login Audit ({{total_entries}} entries):\n"
            "- Essential (Keep): {{essential_list}}\n"
            "- Optional / Safe to Review: {{optional_list}}"
        ),
    },
    {
        "template_id": "sop_disk_quarantine_hygiene",
        "title": "Cache, Quarantine Vault & Storage Hygiene",
        "category": "maintenance",
        "keywords": ["cache", "temp", "quarantine", "disk", "storage", "space", "2 gb", "hygiene", "clean"],
        "decision_rules": [
            "Verify disk and vault usage via `astra_services_and_storage` + `astra_deep_scan` before cleaning.",
            "Run `astra_fix_safe` with `dry_run=true` first unless user explicitly requested immediate cleanup.",
        ],
        "tool_pipeline": [
            {"tool": "astra_services_and_storage", "args": {}},
            {"tool": "astra_fix_safe", "args": {"dry_run": True}},
        ],
        "output_template": (
            "Storage & Quarantine Status:\n"
            "- Mounts: {{disk_summary}}\n"
            "- Reclaimable Safe Cache: {{reclaimable_mb}} MB (Dry-Run verified)\n"
            "- Recommendation: {{storage_action}}"
        ),
    },
    {
        "template_id": "sop_journal_crash_postmortem",
        "title": "Journal Errors, Crash Post-Mortems & UI Log Triage",
        "category": "diagnostics",
        "keywords": ["journal", "crash", "error", "exception", "post_mortem", "discontinuity", "ui log", "audit", "#4"],
        "decision_rules": [
            "Always call `astra_journal_and_crashes` to inspect audit findings, post-mortems, and `recent_ui_events`.",
            "Separate old historical warnings from active repeating failures.",
        ],
        "tool_pipeline": [
            {"tool": "astra_journal_and_crashes", "args": {"limit": 20}},
        ],
        "output_template": (
            "Journal & Crash Triage:\n"
            "- Audit Status: {{audit_summary}}\n"
            "- Recent Errors / Crashes: {{error_patterns}}\n"
            "- UI Events Noted: {{ui_events_note}}\n"
            "- Next Fix: {{remediation}}"
        ),
    },
    {
        "template_id": "sop_gpu_thermal_game_tuning",
        "title": "GPU Thermals, Fan Curve & Game-Mode Tuning",
        "category": "performance",
        "keywords": ["gpu", "vram", "thermal", "temp", "fan", "curve", "game", "rocm", "fps"],
        "decision_rules": [
            "Inspect `astra_thermals_and_fans` before proposing or applying any fan curve.",
            "Respect ~1 GB VRAM game-mode headroom so games never stutter.",
        ],
        "tool_pipeline": [
            {"tool": "astra_thermals_and_fans", "args": {"action": "inspect"}},
            {"tool": "astra_system_status", "args": {}},
        ],
        "output_template": (
            "GPU & Thermal Baseline:\n"
            "- GPU Temp / Load / VRAM: {{gpu_metrics}}\n"
            "- Active Fan Profile: {{applied_profile}}\n"
            "- Tuning Advice: {{gpu_recommendation}}"
        ),
    },
    {
        "template_id": "sop_wifi_latency_recovery",
        "title": "Wi-Fi Signal, Channel & DNS Latency Recovery",
        "category": "network",
        "keywords": ["wifi", "wi-fi", "network", "dns", "ping", "latency", "packet", "drop", "internet"],
        "decision_rules": [
            "Always inspect live radio/DNS telemetry via `astra_wifi_check` before calling `astra_wifi_optimize`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_wifi_check", "args": {}},
        ],
        "output_template": (
            "Network & Wi-Fi Check:\n"
            "- Interface / Signal / Channel: {{wifi_signal}}\n"
            "- DNS & Latency: {{latency_ms}}\n"
            "- Action: {{wifi_next_step}}"
        ),
    },
    {
        "template_id": "sop_audio_usb_stutter_fix",
        "title": "PipeWire Audio & USB Autosuspend Stutter Fix",
        "category": "performance",
        "keywords": ["audio", "pipewire", "sound", "mic", "usb", "stutter", "mouse", "headset", "crackling"],
        "decision_rules": [
            "Inspect `astra_av_and_peripherals` first to list devices stuck on `power/control=auto`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_av_and_peripherals", "args": {"action": "inspect"}},
        ],
        "output_template": (
            "Audio & USB Peripherals:\n"
            "- Audio Stack: {{audio_summary}}\n"
            "- USB Autosuspend Devices: {{usb_auto_list}}\n"
            "- Fix: {{av_action}}"
        ),
    },
    {
        "template_id": "sop_remote_astrabeam_pair",
        "title": "Remote Continuity, Tailscale & AstraBeam Setup",
        "category": "remote",
        "keywords": ["remote", "astrabeam", "tailscale", "phone", "iphone", "android", "watch", "sunshine", "pair"],
        "decision_rules": [
            "Verify active remote services and paired devices via `astra_remote_tasks` + `astra_services_and_storage`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_remote_tasks", "args": {}},
            {"tool": "astra_services_and_storage", "args": {}},
        ],
        "output_template": (
            "Remote Continuity Status:\n"
            "- Tailscale / AstraBeam: {{remote_services}}\n"
            "- Paired Devices & Tasks: {{devices_and_tasks}}"
        ),
    },
    {
        "template_id": "sop_systemd_failed_units",
        "title": "Systemd Failed Units & Port Audit",
        "category": "diagnostics",
        "keywords": ["systemd", "service", "unit", "failed", "port", "listening", "daemon"],
        "decision_rules": [
            "Inspect failed units and open ports via `astra_services_and_storage` before restarting any service.",
        ],
        "tool_pipeline": [
            {"tool": "astra_services_and_storage", "args": {}},
        ],
        "output_template": (
            "Services & Ports Audit:\n"
            "- Failed Systemd Units: {{failed_units}}\n"
            "- Listening Ports: {{ports_summary}}"
        ),
    },
    {
        "template_id": "sop_code_change_review",
        "title": "AstraCradle Codebase & Git Change Review",
        "category": "development",
        "keywords": ["codebase", "astracradle", "git", "commit", "changes", "review", "diff", "refactor", "test"],
        "decision_rules": [
            "ALWAYS run `astra_dev_self_build(action='inspect')` and `astra_git_sync(action='status')` before commenting on AstraCradle modules or recent changes.",
            "Cite ONLY real file paths and symbols verified via tool output.",
        ],
        "tool_pipeline": [
            {"tool": "astra_dev_self_build", "args": {"action": "inspect"}},
            {"tool": "astra_git_sync", "args": {"action": "status"}},
        ],
        "output_template": (
            "AstraCradle Code & Git Review:\n"
            "- Repo / Branch Status: {{git_status}}\n"
            "- Inspected Modules: {{real_modules}}\n"
            "- Concrete Observations & Improvements: {{proposals}}"
        ),
    },
    {
        "template_id": "sop_self_heal_repair_cycle",
        "title": "14-Invariant Self-Heal & Integrity Recovery",
        "category": "safety",
        "keywords": ["self-heal", "invariant", "corrupt", "repair", "integrity", "backup", "restore"],
        "decision_rules": [
            "Run `astra_self_heal_repair` to verify all 14 AstraCradle workspace/config/TLS/journal invariants cleanly.",
        ],
        "tool_pipeline": [
            {"tool": "astra_self_heal_repair", "args": {}},
        ],
        "output_template": (
            "Self-Heal Verification:\n"
            "- Invariants Passed: {{passed_count}}/{{total_count}}\n"
            "- Warnings / Repairs: {{repair_notes}}"
        ),
    },
    {
        "template_id": "sop_custom_tool_synthesis",
        "title": "Forge, Combine & Improve Custom Tools",
        "category": "custom_tools",
        "keywords": ["custom tool", "forge", "combine", "workflow", "macro", "automate", "template", "playbook"],
        "decision_rules": [
            "List existing tools with `astra_custom_tool_forge(action='list')` before creating duplicates.",
            "Prefer `create_composite` or `combine` for safe multi-tool workflows; archive versions via `improve`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_custom_tool_forge", "args": {"action": "list"}},
        ],
        "output_template": (
            "Custom Tool Forge Action:\n"
            "- Tool Name & Version: {{tool_name}} (v{{version}})\n"
            "- Combined Steps: {{steps_list}}\n"
            "- Verification Run: {{run_status}}"
        ),
    },
    {
        "template_id": "sop_software_update_guard",
        "title": "OS, Flatpak & Firmware Update Audit",
        "category": "maintenance",
        "keywords": ["update", "upgrade", "pacman", "apt", "dnf", "flatpak", "firmware", "fwupdmgr"],
        "decision_rules": [
            "Always run `astra_system_updates(action='check')` first; never run full system upgrade without explicit user request.",
        ],
        "tool_pipeline": [
            {"tool": "astra_system_updates", "args": {"action": "check"}},
        ],
        "output_template": (
            "Pending Updates Check:\n"
            "- OS / Flatpak / Firmware: {{pending_updates}}\n"
            "- Recommended Timing: {{update_advice}}"
        ),
    },
    {
        "template_id": "sop_security_integrity_audit",
        "title": "Security, BadUSB & Quarantine Audit",
        "category": "safety",
        "keywords": ["security", "badusb", "integrity", "malware", "threat", "firewall", "hardening"],
        "decision_rules": [
            "Combine `astra_journal_and_crashes`, `astra_services_and_storage`, and `astra_startup_audit` for evidence-backed security review.",
        ],
        "tool_pipeline": [
            {"tool": "astra_journal_and_crashes", "args": {"limit": 15}},
            {"tool": "astra_services_and_storage", "args": {}},
        ],
        "output_template": (
            "Security & Integrity Summary:\n"
            "- Audit Findings: {{audit_findings}}\n"
            "- Open Ports / Services: {{ports_and_services}}\n"
            "- Hardening Next Steps: {{hardening_steps}}"
        ),
    },
    {
        "template_id": "sop_memory_pressure_relief",
        "title": "High RAM / Swap Pressure & ProBalance Relief",
        "category": "performance",
        "keywords": ["ram", "memory", "swap", "oom", "probalance", "lag", "freeze", "stutter"],
        "decision_rules": [
            "Check live memory % and top RAM consumers via `astra_system_status` + `astra_process_lookup` before adjusting ProBalance.",
        ],
        "tool_pipeline": [
            {"tool": "astra_system_status", "args": {}},
            {"tool": "astra_probalance_and_profile", "args": {"action": "status"}},
        ],
        "output_template": (
            "Memory & ProBalance Status:\n"
            "- RAM / Swap Usage: {{ram_pct}}%\n"
            "- Top Memory Consumers: {{top_procs}}\n"
            "- Relief Action: {{relief_step}}"
        ),
    },
    {
        "template_id": "sop_backup_rollback_safety",
        "title": "Pre-Change Snapshot & Rollback Verification",
        "category": "safety",
        "keywords": ["rollback", "undo", "revert", "restore", "snapshot", "backup"],
        "decision_rules": [
            "Verify available rollback entries via `astra_rollback_undo` before reverting.",
        ],
        "tool_pipeline": [
            {"tool": "astra_rollback_undo", "args": {"action": "list"}},
        ],
        "output_template": (
            "Rollback Ledger Status:\n"
            "- Available Snapshots: {{rollback_list}}\n"
            "- Action Taken: {{rollback_outcome}}"
        ),
    },
    {
        "template_id": "sop_ui_event_log_eval",
        "title": "UI Toast & Event Log Evaluation",
        "category": "diagnostics",
        "keywords": ["ui_events", "toast", "popup", "ui log", "interface", "freeze", "glitch"],
        "decision_rules": [
            "Read `recent_ui_events` from `astra_journal_and_crashes` to inspect silent UI actions and error popups.",
        ],
        "tool_pipeline": [
            {"tool": "astra_journal_and_crashes", "args": {"limit": 15}},
        ],
        "output_template": (
            "UI Event Log Evaluation:\n"
            "- Log Path: {{ui_events_log_path}}\n"
            "- Notable Warnings / Errors: {{ui_errors}}\n"
            "- Routine Events: {{ui_routine_count}}"
        ),
    },
    {
        "template_id": "sop_ollama_rocm_recovery",
        "title": "Ollama ROCm / GPU Runner & Fast-Model Recovery",
        "category": "performance",
        "keywords": ["rocm", "llama-server", "500", "segfault", "ollama", "igpu", "model", "slow response"],
        "decision_rules": [
            "Search the Knowledge Library for `ROCR_VISIBLE_DEVICES` and inspect `get_recent_diagnostics` via `astra_journal_and_crashes`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_knowledge_library", "args": {"action": "search", "query": "ROCR_VISIBLE_DEVICES ollama"}},
            {"tool": "astra_journal_and_crashes", "args": {"limit": 10}},
        ],
        "output_template": (
            "Ollama / GPU Runner Status:\n"
            "- Diagnostics: {{runner_diags}}\n"
            "- Recommended Fix: {{rocm_fix}}"
        ),
    },
    {
        "template_id": "sop_web_research_library",
        "title": "Verified Web Research & Knowledge Library Caching",
        "category": "custom_tools",
        "keywords": ["research", "web", "docs", "latest", "online", "verify", "library", "source"],
        "decision_rules": [
            "Search local FTS5 Knowledge Library first; if stale or missing, use `web_search` + `web_fetch` and cache verified findings cleanly.",
        ],
        "tool_pipeline": [
            {"tool": "astra_knowledge_library", "args": {"action": "search", "query": "{{query}}"}},
        ],
        "output_template": (
            "Verified Research Summary:\n"
            "- Sources Checked: {{sources}}\n"
            "- Key Verified Facts: {{facts}}"
        ),
    },
    {
        "template_id": "sop_git_rebase_conflict_recovery",
        "title": "Git Detached HEAD, Rebase & Unmerged Conflict Recovery",
        "category": "development",
        "keywords": ["detached head", "rebase", "unmerged", "conflict", "aa ", "uu ", "git status", "push rejected"],
        "decision_rules": [
            "NEVER tell the user to run `git add .` + `git commit` while `rebase_in_progress=True` or `unmerged_files` is non-empty — that creates an orphaned detached commit or commits conflict markers!",
            "Use `git rebase --abort` to return cleanly to `main`, OR resolve conflicts with `git checkout --theirs .`, verify `python3 -m compileall -q astracradle`, then `git add -A && git rebase --continue`.",
        ],
        "tool_pipeline": [
            {"tool": "astra_git_sync", "args": {"action": "status"}},
            {"tool": "astra_verify_work", "args": {"action": "audit_draft"}},
        ],
        "output_template": (
            "Git Recovery Status:\n"
            "- Branch / Rebase State: {{git_state}}\n"
            "- Unmerged Conflicts: {{unmerged_count}}\n"
            "- Safe Recovery Commands:\n{{safe_recovery_steps}}"
        ),
    },
    {
        "template_id": "sop_full_os_autofix",
        "title": "Full OS Auto-Fix (Standard OS Checks + Web Cross-Check + Stronger AI Escalation)",
        "category": "diagnostics",
        "keywords": ["full os autofix", "fix the pc fully", "full pc fix", "os common fixes", "escalate stronger ai", "autofix"],
        "decision_rules": [
            "Detect exact OS/distro, kernel, desktop, and custom hardware/scheduler features first.",
            "Run the standard OS checks & safe fixes (failed units, package/lock health, audio/network, stale temp/quarantine, idle AI RAM safety), then cross-check anomalies via web search and escalate to a stronger AI model if configured or copy an Arena escalation packet.",
        ],
        "tool_pipeline": [
            {"tool": "astra_full_os_autofix", "args": {"apply_safe_fixes": True, "web_crosscheck": True, "escalate_stronger_ai": True}},
        ],
        "output_template": (
            "Full OS Auto-Fix Report ({{os_label}}):\n"
            "- Standard Checks Run: {{checks_summary}}\n"
            "- Safe Fixes Applied: {{fixes_applied}}\n"
            "- Custom Features & Web Cross-Check: {{web_notes}}\n"
            "- Stronger AI Escalation: {{escalation_note}}"
        ),
    },
    {
        "template_id": "sop_lan_tv_sinkhole",
        "title": "LAN Smart TV Discovery & AstraShield DNS Sinkhole Routing",
        "category": "networking",
        "keywords": ["samsung", "tv", "smart tv", "youtube", "sinkhole", "astrashield", "lan", "scan my network", "aim", "dns"],
        "decision_rules": [
            "When the user asks to scan their LAN/network for devices or Smart TVs (or find which TV is running YouTube), call `astra_lan_and_sinkhole(action='scan_lan')` — NEVER rely only on `astra_remote_tasks` (which only lists paired AstraBeam/Tailscale devices).",
            "When the user mentions 'the sinkhole program', 'AstraShield', or 'aim the TV at the sinkhole', ALWAYS recognize AstraCradle's built-in AstraShield DNS Sinkhole and run `astra_lan_and_sinkhole(action='aim_tv_at_sinkhole')` or `sinkhole_status`.",
            "Remind the user clearly if AstraShield is listening on port 5353 vs port 53, because Samsung/Smart TVs require UDP port 53 (or NAT redirect 53 -> 5353) plus Router IP as Failsafe Secondary DNS.",
        ],
        "tool_pipeline": [
            {"tool": "astra_lan_and_sinkhole", "args": {"action": "scan_lan"}},
        ],
        "output_template": (
            "LAN & AstraShield Sinkhole Summary:\n"
            "- Discovered Smart TVs & Devices: {{devices}}\n"
            "- AstraShield DNS Sinkhole: {{sinkhole_status}}\n"
            "- TV DNS Configuration Steps: {{tv_steps}}"
        ),
    },
)


