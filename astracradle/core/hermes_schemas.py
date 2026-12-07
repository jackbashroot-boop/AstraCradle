"""OpenAI-compatible tool JSON schemas for Astra Model Agent (extracted from hermes_agent.py)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def _cached_base_tool_schemas() -> tuple[dict[str, Any], ...]:
    """Cached immutable tuple of built-in AstraCradle / OS / Network / AI tool definitions."""
    return (
        {
            "type": "function",
            "function": {
                "name": "astra_system_status",
                "description": "Collect live CPU, RAM, disk, GPU, temperature, and top process telemetry from AstraCradle.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_deep_scan",
                "description": "Run AstraCradle 8-subsystem diagnostics and return health score plus actionable findings.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_full_diagnostic",
                "description": "Run the complete multi-subsystem PC + Astra diagnostic check (telemetry, 8-subsystem OS scan, 5 parallel micro-agents, security swarm, storage, network) and update/push the Scryvane Command Center feed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["run", "latest", "push_scryvane"]},
                        "auto_fix": {"type": "boolean", "description": "Apply safe auto-fixes during diagnostic sweep"},
                        "include_network": {"type": "boolean", "description": "Include Tailscale & network interface discovery"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_fix_safe",
                "description": "Run AstraCradle safe beginner cache/temp cleanup (supports dry_run=true preview).",
                "parameters": {
                    "type": "object",
                    "properties": {"dry_run": {"type": "boolean", "description": "Preview only when true"}},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_wifi_check",
                "description": "Inspect Wi-Fi radio and recommend less-congested 2.4/5/6 GHz channels.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_process_lookup",
                "description": "Look up a running PID or process name in plain English.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "PID number or process name"}},
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_pc_usage_summary",
                "description": "Inspect what Hermes has automatically learned about how the user uses their PC as a whole (top apps, workflow mix, CPU/RAM/GPU peaks, learned games, and remote tasks/devices).",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_wifi_optimize",
                "description": "Check Wi-Fi channels/power-save AND optionally apply the cleanest Wi-Fi channel when apply=true.",
                "parameters": {
                    "type": "object",
                    "properties": {"apply": {"type": "boolean", "description": "True to actually apply the best channel, false to only check"}},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_network_failover",
                "description": "Dynamically discover Ethernet/Wi-Fi/USB-tether interfaces and configure, test, or recover automatic Wi-Fi/Ethernet failover.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "discover", "setup_dynamic", "test_failover", "recover_primary", "disable"]},
                        "primary": {"type": "string", "description": "Primary interface name (e.g. eth0, enp5s0, wlan0) or 'auto'"},
                        "backup": {"type": "string", "description": "Backup interface name (e.g. wlan0, wlp4s0, usb0) or 'auto'"},
                        "prefer_ethernet_primary": {"type": "boolean"},
                        "ping_interval_sec": {"type": "number"},
                        "recovery_stable_sec": {"type": "number"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_probalance_and_profile",
                "description": "Inspect or fix background CPU hogs and switch AstraCradle power/situation profiles (Balanced Daily, Gaming / Low-Latency, Silent / Battery, Workstation / Render).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "restrain_hogs", "set_profile", "revert"]},
                        "profile_name": {"type": "string", "description": "Used when action=set_profile"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_process_manage",
                "description": "Safely lower priority (renice) or close a non-protected runaway user process by PID (strictly blocks OS-critical processes).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pid": {"type": "integer"},
                        "action": {"type": "string", "enum": ["renice", "terminate"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["pid", "action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_startup_audit",
                "description": "List startup autorun programs or safely disable an unnecessary user startup entry (with rollback support).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "disable"]},
                        "entry_id": {"type": "string", "description": "Startup entry ID to disable when action=disable"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_remote_tasks",
                "description": "Inspect paired mobile/remote devices, Tailscale/Sunshine/ADB status, auto-connect proximity devices, or launch/record a remote task.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "auto_connect", "launch_device", "adb_bridge"]},
                        "device_id": {"type": "string"},
                        "serial": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_lan_and_sinkhole",
                "description": "Scan local LAN devices & Smart TVs (Samsung Tizen, LG, Roku, Chromecast, active YouTube detection), inspect AstraShield DNS Sinkhole status, start LAN sinkhole, or aim a Smart TV at AstraShield DNS with failsafe fallback.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["scan_lan", "sinkhole_status", "start_lan_sinkhole", "aim_tv_at_sinkhole", "passthrough_on", "passthrough_off", "restore_tv"],
                        },
                        "tv_ip": {"type": "string", "description": "Optional specific TV IPv4 address"},
                        "brand_filter": {"type": "string", "description": "Optional brand/keyword filter such as 'samsung' or 'youtube'"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_self_heal_repair",
                "description": "Run AstraCradle 14-invariant self-heal & integrity repair to fix config, SQLite, or certificate issues.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_rollback_undo",
                "description": "List recent AstraCradle rollback/quarantine entries or undo a specific entry_id safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "undo"]},
                        "entry_id": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "file_read",
                "description": "Read a local non-protected text file with optional 1-based line offset & limit.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "offset": {"type": "integer", "description": "1-based start line (default 1)"},
                        "limit": {"type": "integer", "description": "Max lines to read (default 220)"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "file_write",
                "description": "Create or overwrite a user-writable file outside protected OS directories (respects permission level).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "file_edit",
                "description": "Surgically edit an existing file by replacing one exact old_text block with new_text (automatically backs up the file first).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "List files and folders inside a directory (supports optional glob pattern).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "pattern": {"type": "string", "description": "Optional glob pattern like *.py"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "grep_search",
                "description": "Search code or text files recursively for a regex/text pattern inside AstraCradle source or any user directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "path": {"type": "string", "description": "Root folder (defaults to AstraCradle local source root)"},
                        "glob": {"type": "string", "description": "File glob filter (default *.py)"},
                    },
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the live web ONLY after checking internal Knowledge Library/files (`deep_recall`), or when fresh online updates are needed. Checks internal library first automatically unless force_web=true.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer"},
                        "force_web": {"type": "boolean", "description": "Set true only if internal knowledge was insufficient or live internet info is required."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_inspect_media",
                "description": "Inspect any local picture, video (extracts keyframe images + duration/codecs), audio clip (metadata + offline transcript), PDF, or Office document (.docx/.xlsx/.pptx) so Hermes can see and read media files directly.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the picture, video, audio, PDF, or Office file"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_fetch",
                "description": "Fetch and read readable text from a web page, documentation link, GitHub raw file, or SKILL.md URL.",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "memory_read",
                "description": "Read MEMORY.md, USER.md, SOUL.md, and list all installed SKILL.md workflows.",
                "parameters": {
                    "type": "object",
                    "properties": {"target": {"type": "string", "enum": ["all", "MEMORY.md", "USER.md", "skills"]}},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "skill_install_from_url",
                "description": "Download a SKILL.md / guide from a web URL and install it into AstraCradle's Hermes skills folder.",
                "parameters": {
                    "type": "object",
                    "properties": {"slug": {"type": "string"}, "url": {"type": "string"}},
                    "required": ["slug", "url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_dev_self_build",
                "description": "Inspect AstraCradle's real local modules/pages/tests/commits, compile-check, run tests, diff, or locally reinstall AstraCradle's source build.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["inspect", "locate", "compile_check", "run_tests", "self_check", "git_status", "git_diff", "reinstall_local"],
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "shell_exec",
                "description": "Run a non-destructive diagnostic/automation command (up to just below sudo; or prompts user for sudo password if Level 4 is enabled).",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sudo_exec",
                "description": "Run an administrative/sudo command ONLY after prompting the user to type their sudo/admin password (requires Level 4 permission).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "reason": {"type": "string", "description": "Plain-English reason shown to the user in the password dialog"},
                    },
                    "required": ["command", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "memory_save",
                "description": "Persist a durable user preference or machine fact into MEMORY.md or USER.md.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "fact": {"type": "string"},
                        "target": {"type": "string", "enum": ["MEMORY.md", "USER.md"]},
                    },
                    "required": ["fact"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "skill_save",
                "description": "Save a reusable SKILL.md procedure learned from solving a task.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "slug": {"type": "string"},
                        "description": {"type": "string"},
                        "instructions": {"type": "string"},
                    },
                    "required": ["slug", "description", "instructions"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "memory_search",
                "description": "Full-text search across MEMORY.md, USER.md, installed SKILL.md workflows, and past chat transcripts.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search keywords or topic"},
                        "limit": {"type": "integer", "description": "Max hits to return (default 10)"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_journal_and_crashes",
                "description": "Inspect AstraCradle Forensic Journal self-audit warnings, Crash Post-Mortem reports, and Hermes silent diagnostics for root-cause fixing.",
                "parameters": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_services_and_storage",
                "description": "Inspect failed systemd user/system services, open listening ports, and drive usage / SMART health.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_screen_and_clipboard",
                "description": "Capture the active display/web page (screenshot + OCR text) and read or copy/paste text via the system clipboard.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["read_display", "capture_screen", "clipboard_read", "clipboard_write"]},
                        "text": {"type": "string", "description": "Text to copy to the clipboard when action=clipboard_write"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_git_sync",
                "description": "Inspect Git status, create pre-sync backup zip, pull updates, or test-gate + commit & push local AstraCradle repo changes.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "backup", "pull", "commit_push"]},
                        "message": {"type": "string", "description": "Commit message for commit_push"},
                        "repo_path": {"type": "string", "description": "Optional git repo path (defaults to local AstraCradle root)"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_system_updates",
                "description": "Check pending OS, Flatpak, and firmware updates (pacman/apt/dnf/fwupdmgr) and optionally run snapshot-backed upgrade (Level 4).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["check", "upgrade"]},
                        "dry_run": {"type": "boolean", "description": "If true, preview exact upgrade command & pending packages without executing"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_av_and_peripherals",
                "description": (
                    "Discover Bluetooth adapters/devices & USB peripherals, find best native drivers/kernel modules/codecs, "
                    "integrate devices natively (trust, connect, PipeWire/PulseAudio A2DP/HFP profile switching), "
                    "install missing peripheral drivers (Level 4 sudo), inspect displays/audio, and fix USB autosuspend stutter."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "inspect",
                                "discover_drivers",
                                "integrate_device",
                                "connect_bt",
                                "set_bt_audio_profile",
                                "install_drivers",
                                "fix_usb_autosuspend",
                            ],
                        },
                        "device_id": {"type": "string", "description": "Bluetooth MAC, USB key, or 'all'"},
                        "profile": {"type": "string", "description": "PipeWire/PulseAudio profile (e.g. 'a2dp-sink', 'headset-head-unit-msbc')"},
                        "connect": {"type": "boolean", "description": "True to connect, False to disconnect (for connect_bt)"},
                        "scan_nearby": {"type": "boolean", "description": "True to run short live Bluetooth discovery sweep"},
                        "dry_run": {"type": "boolean", "description": "If true, preview exact peripheral/driver changes without mutating"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_adaptive_storage",
                "description": (
                    "Discover all computer drives, build/manage the zero-risk virtual mesh storage pool "
                    "(~/.astracradle/mesh_pool), place or mirror files with SHA-256 verification and safety floors, "
                    "verify mesh integrity, or inspect/apply Desktop vs Laptop smart hardware profiles."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["status", "discover", "setup_mesh", "place_file", "verify", "chassis_context", "apply_smart_profile"],
                        },
                        "path": {"type": "string", "description": "Source file path for place_file"},
                        "category": {"type": "string", "enum": ["Models_AI", "Games", "Documents", "Media", "Backups", "Cold_Archive"]},
                        "move": {"type": "boolean"},
                        "mirror_copies": {"type": "integer"},
                        "dry_run": {"type": "boolean"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_thermals_and_fans",
                "description": "Inspect CPU/GPU/NVMe temperatures, Welford thermal SPC drift anomalies, and GPU fan curves (optionally apply a curve).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["inspect", "apply_curve"]},
                        "profile_id": {"type": "string", "description": "e.g. gpu_cool_quiet or gpu_performance_max"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_voice_io",
                "description": "Check offline STT/TTS tools, speak a short message aloud, or transcribe push-to-talk audio offline.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "speak", "listen"]},
                        "text": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_dependencies",
                "description": "Check or automatically download/install any missing AstraCradle Python packages and companion OS dependencies.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["check", "install_missing"]},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_knowledge_library",
                "description": "Search AstraCradle's local Skill & Knowledge Library (1-200 GB configurable cache), manage or research subscribed topics (including the 'Research Now' section via action='list_topics' or action='prefetch' to harvest and save all topics), inspect stored items & remaining storage, or prune stale info.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "search", "deep_recall", "store", "prefetch", "mark_incorrect", "prune", "stats",
                                "list_topics", "add_topic", "remove_topic", "harvest_topic",
                                "list_items", "delete_item",
                            ],
                        },
                        "query": {"type": "string"},
                        "topic": {"type": "string"},
                        "topic_id": {"type": "string"},
                        "harvest_now": {"type": "boolean"},
                        "remove_items": {"type": "boolean"},
                        "title": {"type": "string"},
                        "body": {"type": "string"},
                        "category": {"type": "string"},
                        "source_url": {"type": "string"},
                        "item_id": {"type": "string"},
                        "reason": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "delegate_subagent",
                "description": "Create, list, delete, or run an isolated Hermes subagent for a focused task and return its summary.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["run", "create", "list", "delete"]},
                        "task": {"type": "string", "description": "Subtask prompt to execute"},
                        "name": {"type": "string", "description": "Saved subagent profile name"},
                        "role_instructions": {"type": "string", "description": "Specialized system role for this subagent"},
                        "max_turns": {"type": "integer"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_full_os_autofix",
                "description": "Run AstraCradle's standard OS-specific common fixes & health checks, cross-check anomalies/custom features via web search, and escalate to a stronger AI model / Arena packet.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "apply_safe_fixes": {"type": "boolean"},
                        "web_crosscheck": {"type": "boolean"},
                        "escalate_stronger_ai": {"type": "boolean"},
                        "copy_escalation_packet": {"type": "boolean"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "cron_schedule",
                "description": "Schedule a recurring Hermes automation task.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "prompt": {"type": "string"},
                        "interval_minutes": {"type": "integer"},
                    },
                    "required": ["name", "prompt"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_custom_tool_forge",
                "description": "Create, combine, improve, run, toggle, or delete Hermes's own reusable custom tools (composite macro pipelines or Python scripts) to automate recurring workflows.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list", "create_composite", "create_python", "combine", "improve", "run", "toggle", "delete"],
                        },
                        "name": {"type": "string", "description": "Tool slug (auto-prefixed with custom_)"},
                        "description": {"type": "string"},
                        "steps": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "Ordered list of {tool, args} steps for create_composite or improve",
                        },
                        "source_tools": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of built-in or custom tool names to merge when action=combine",
                        },
                        "code": {"type": "string", "description": "Python code with def run(args: dict) -> dict for create_python/improve"},
                        "args": {"type": "object", "description": "Arguments when action=run"},
                        "enabled": {"type": "boolean"},
                        "improvement_note": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_sop_templates",
                "description": "Query, compose, save, or instantiate Standard Operating Book templates (`SOP_TEMPLATE_LIBRARY`) so Hermes plugs live data into proven workflows and guardrails.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list", "match", "get", "compose", "instantiate_tool", "save"],
                        },
                        "query": {"type": "string"},
                        "category": {"type": "string"},
                        "template_id": {"type": "string"},
                        "template_ids": {"type": "array", "items": {"type": "string"}},
                        "title": {"type": "string"},
                        "tool_name": {"type": "string"},
                        "keywords": {"type": "array", "items": {"type": "string"}},
                        "decision_rules": {"type": "array", "items": {"type": "string"}},
                        "tool_pipeline": {"type": "array", "items": {"type": "object"}},
                        "output_template": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_verify_work",
                "description": "Self-check and double-check Hermes's own work: audit drafts/git state/code paths, cross-check technical claims via live web_search + Knowledge Library, or export an Arena second-opinion packet to clipboard.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["audit_draft", "verify_with_web", "export_for_arena"],
                        },
                        "query": {"type": "string", "description": "Technical claim or command to cross-check on the web"},
                        "draft_text": {"type": "string", "description": "Proposed reply or commands to self-audit"},
                        "session_id": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_file_guardian",
                "description": "Full PC file & drive catalog, passive idle-only background scanner, incoming file safety verifier, and pre-activation warning engine (notifies before risky files/startups are turned on).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "start_full_catalog_and_guard",
                                "pause_catalog",
                                "scan_now_batch",
                                "scan_incoming",
                                "verify_file",
                                "search_catalog",
                                "status",
                                "acknowledge_alerts",
                            ],
                        },
                        "path": {"type": "string", "description": "File or directory path for verify_file"},
                        "query": {"type": "string", "description": "Search filter for search_catalog"},
                        "risk_filter": {"type": "string", "enum": ["", "safe", "warning", "high_risk"]},
                        "max_files": {"type": "integer"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_adapt_preferences",
                "description": "Adapt Hermes on the fly to user preferences and standing rules: switch active command shell (e.g. 'fish', 'bash', 'zsh', 'sh', 'auto') or persist standing behavioral instructions into USER.md & config.json.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["set_shell", "add_standing_rule", "get_preferences"],
                        },
                        "shell": {"type": "string", "description": "Shell name such as fish, bash, zsh, sh, or auto"},
                        "rule": {"type": "string", "description": "Standing rule or preference to apply from now on"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_shield_client_policy",
                "description": "Manage AstraShield per-LAN-client scheduled service blocks (TikTok, YouTube, Twitch, Steam, Reddit) and encrypted DNS upstream mode (DoH/DoT/DoQ).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "set_client_schedule", "check_client_domain", "set_encrypted_dns"]},
                        "client_ip": {"type": "string", "description": "LAN client IP address, e.g. 192.168.1.50"},
                        "blocked_services": {"type": "array", "items": {"type": "string"}, "description": "Services to block (tiktok, youtube, twitch, steam, reddit)"},
                        "schedule_hours": {"type": "string", "description": "24h window like 21:00-07:00 or 00:00-23:59"},
                        "domain": {"type": "string", "description": "Domain to test for check_client_domain"},
                        "dns_mode": {"type": "string", "enum": ["doh", "dot", "doq"]},
                        "dns_endpoint": {"type": "string", "description": "Encrypted DNS upstream URL/host"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_dual_link",
                "description": "Inspect or switch Dual-Link Hold (Ethernet primary + cleanest Wi-Fi hot-standby, or 2 non-overlapping Wi-Fi channels / Wi-Fi 7 MLO) without interrupting gameplay.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["plan", "switch", "bond_commands"]},
                        "prefer_ethernet": {"type": "boolean", "description": "Use wired Ethernet as primary when plugged in (default true)"},
                        "defer_during_game": {"type": "boolean", "description": "Never interrupt healthy live gameplay/streams (default true)"},
                        "dry_run": {"type": "boolean", "description": "Preview Make-Before-Break route swap without changing OS metrics"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_stream_optimize",
                "description": "Audit or optimize Sunshine & Moonlight connections (both Direct LAN/Tailscale without Astra and Astra-assisted paths, MTU 1024 anti-fragmentation, DERP relay detection, UDP buffers, encoder, and port 47990 conflict resolution).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["audit", "apply", "restore"]},
                        "profile": {"type": "string", "enum": ["auto", "lan_120fps", "tailscale_direct", "low_latency", "mobile_battery"]},
                        "dry_run": {"type": "boolean", "description": "Preview Sunshine/Moonlight config edits without writing"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_self_defense",
                "description": "Inspect Astra Active Self-Defense status, run an automatic self-tamper & host-exposure protection sweep, or clear tripwire lockdown.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "sweep", "swarm_status", "clear_lockdown"]},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "astra_micro_agents",
                "description": "Run the 5 lightweight parallel micro-agents that scan AstraCradle and the host PC (integrity, storage, thermals/RAM, network/security, crashes/locks), auto-fix safe issues, or return warnings for the AI to relay to the user.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["scan", "auto_fix", "status", "dismiss"]},
                    },
                    "required": ["action"],
                },
            },
        },
    )


def build_base_tool_schemas() -> list[dict[str, Any]]:
    """Returns all built-in AstraCradle / OS / Network / AI tool definitions."""
    _disabled = frozenset({"shell_exec", "sudo_exec", "skill_install_from_url"})
    return [t for t in _cached_base_tool_schemas() if t.get("function", {}).get("name") not in _disabled]
