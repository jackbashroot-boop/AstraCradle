"""Fail-closed approval boundary for the extracted Hermes system handlers.

This gate is not a sandbox. It protects calls routed through these handlers;
other manager methods and independent processes require their own controls.
"""
from __future__ import annotations

import json
from typing import Any

_SYSTEM = {
    "astra_system_status", "astra_deep_scan", "astra_full_diagnostic",
    "astra_fix_safe", "astra_process_lookup", "astra_probalance_and_profile",
    "astra_process_manage", "astra_startup_audit", "astra_services_and_storage",
    "astra_adaptive_storage",
}
_MAIN = {
    "astra_remote_tasks", "astra_self_heal_repair", "astra_rollback_undo",
    "skill_install_from_url", "astra_screen_and_clipboard", "astra_av_and_peripherals",
    "astra_thermals_and_fans", "astra_voice_io", "astra_dependencies",
    "astra_knowledge_library", "astra_custom_tool_forge", "astra_sop_templates",
    "astra_file_guardian", "astra_adapt_preferences", "memory_save", "skill_save",
    "astra_full_os_autofix", "delegate_subagent", "cron_schedule",
}
_WARNINGS = {
    "astra_full_diagnostic": "May run fixes and transmit diagnostics to the configured Scryvane endpoint. Defaults: action=run, auto_fix=false, include_network=true.",
    "astra_fix_safe": "Runs the safe-fix pipeline when dry_run=false; it may change the system.",
    "astra_adaptive_storage": "Even status/discover can create mesh layout files; verify may restore files from mirrors.",
    "astra_process_manage": "May change process priority or terminate a process; default action=renice.",
    "astra_lan_and_sinkhole": "May probe devices on your local network or alter LAN/DNS settings; default action=scan_lan.",
    "astra_self_defense": "May change security settings or clear a defense lockdown.",
}
_NETWORK = {
    "astra_wifi_check", "astra_wifi_optimize", "astra_self_defense",
    "astra_micro_agents", "astra_stream_optimize", "astra_dual_link",
    "astra_network_failover", "astra_lan_and_sinkhole", "astra_shield_client_policy",
}


def _observational(name: str, args: dict[str, Any]) -> bool:
    action = str(args.get("action") or "").strip().lower()
    if name in {"astra_system_status", "astra_deep_scan", "astra_process_lookup",
                "astra_services_and_storage", "astra_wifi_check"}:
        return True
    if name == "astra_fix_safe":
        return bool(args.get("dry_run", True))
    if name == "astra_probalance_and_profile":
        return args.get("action", "status") == "status"
    if name == "astra_startup_audit":
        return args.get("action", "list") == "list"
    # Adaptive storage 'status' calls ensure_virtual_mesh_layout, which writes.
    if name == "astra_adaptive_storage":
        return action == "chassis_context"
    if name == "astra_wifi_optimize":
        return not bool(args.get("apply", False))
    if name == "astra_self_defense":
        return action == "swarm_status"
    if name == "astra_micro_agents":
        return action in ("", "scan", "status")
    if name == "astra_stream_optimize":
        return action in ("", "audit") or (action == "apply" and bool(args.get("dry_run", True)))
    # Even 'plan' mutates the live config when preference parameters are given.
    if name == "astra_dual_link":
        return action in ("", "plan") and not ({"prefer_ethernet", "defer_during_game"} & args.keys())
    if name == "astra_network_failover":
        return action in ("", "status", "discover")
    if name == "astra_lan_and_sinkhole":
        return action == "sinkhole_status"
    if name == "astra_shield_client_policy":
        return action in ("", "status", "check_client_domain")
    if name == "astra_remote_tasks":
        return args.get("action", "status") == "status"
    if name == "astra_rollback_undo":
        return args.get("action", "list") == "list"
    if name == "astra_screen_and_clipboard":
        return False  # Clipboard/display may contain private information.
    if name == "astra_av_and_peripherals":
        return (action in ("", "inspect", "discover_drivers") and not bool(args.get("scan_nearby", False))) or (action in ("integrate_device", "connect_bt", "set_bt_audio_profile", "install_drivers", "fix_usb_autosuspend") and bool(args.get("dry_run", False)))
    if name == "astra_thermals_and_fans":
        return action in ("", "inspect")
    if name == "astra_voice_io":
        return action in ("", "status")
    if name == "astra_dependencies":
        return action in ("", "check")
    if name == "astra_knowledge_library":
        return action in ("", "stats", "search", "deep_recall", "list_topics", "list_items")
    if name == "astra_custom_tool_forge":
        # Running even a composite updates registry state and may dispatch
        # additional tools. Nested approvals do not approve starting the run.
        return action in ("", "list")
    if name == "astra_sop_templates":
        return action in ("", "list", "match", "get", "compose")
    if name == "astra_file_guardian":
        return action in ("", "status", "search_catalog")
    if name == "astra_adapt_preferences":
        return action in ("", "get_preferences")
    if name == "delegate_subagent":
        # Missing action defaults to run, which can start LLM requests and
        # update saved state. Only explicit listing is observational.
        return action == "list"
    return False


def guard_handler_action(mgr: Any, name: str, args: dict[str, Any], config: Any, *, domain: str) -> dict[str, Any] | None:
    """Return a denial or None; unknown actions on known tools need approval.

    A full, bounded JSON description is shown: we never ask for a blanket
    approval based on a truncated summary. No approval is persisted or reused.
    """
    known = {"system": _SYSTEM, "network": _NETWORK, "main": _MAIN}.get(domain, set())
    dynamic_custom_run = domain == "main" and isinstance(name, str) and name.startswith("custom_")
    if not dynamic_custom_run and (name not in known or _observational(name, args)):
        return None
    action = str(args.get("action") or "").strip().lower()
    if name == "astra_self_heal_repair":
        return {"ok": False, "blocked": True, "error": "Self-Heal repair is temporarily unavailable; no repair was attempted."}
    if name == "skill_install_from_url":
        return {"ok": False, "blocked": True, "error": "Agent-directed skill download is disabled pending URL and content safety review."}
    if name == "astra_lan_and_sinkhole" and action in ("start_lan_sinkhole", "aim_tv_at_sinkhole"):
        return {"ok": False, "blocked": True, "error": "Agent-directed LAN sinkhole elevation is disabled by policy."}
    try:
        detail = json.dumps(args, ensure_ascii=True, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return {"ok": False, "blocked": True, "error": "Cannot safely describe action arguments for approval."}
    if len(detail) > 8192:
        return {"ok": False, "blocked": True, "error": "Action arguments exceed the approval display limit."}
    try:
        approved, reason = mgr._request_mutation_approval(
            f"Approve Hermes action: {name}",
            f"Tool: {name}\n{_WARNINGS.get(name, 'May change system, network, application, or saved state.')}\nArguments (JSON): {detail}\n\nApprove only if you understand and want this action.", config,
        )
    except Exception:
        return {"ok": False, "blocked": True, "error": "Approval unavailable."}
    if approved is not True:
        return {"ok": False, "blocked": True, "error": str(reason or "Approval denied.")}
    return None


def protected_agent_path(path: Any) -> bool:
    """Block direct writes to known security boundaries, even with approval.

    This is defense in depth, not an OS isolation boundary: hard links, other
    writers and indirect operations still need separate protections.
    """
    parts = tuple(str(p).lower() for p in path.parts)
    if '.stephen' in parts:
        return True
    if len(parts) >= 2 and parts[-2] == 'stephen' and parts[-1] in {'policy.py','hub.py','queue.py'}:
        return True
    if len(parts) >= 3 and parts[-3:-1] == ('scryvane','core') and parts[-1] == 'security.py':
        return True
    if any(parts[i:i+2] == ('scryvane','attacks') for i in range(len(parts)-1)):
        return True
    if len(parts) >= 3 and parts[-3:-1] == ('astracradle','core'):
        return parts[-1] in {'hermes_action_gate.py','hermes_agent.py','hermes_chat_engine.py',
                             'hermes_custom_tools.py','hermes_schemas.py','hermes_providers.py',
                             'hermes_tools_sys.py','hermes_tools_net.py'}
    if len(parts) >= 3 and parts[-3:-1] == ('astracradle','ui'):
        return parts[-1] in {'app.py','hermes_approval_dialog.py'}
    return False


def file_change_detail(path: Any, *, old: str | None = None, new: str) -> str | None:
    """Full bounded change request for the review dialog, or None if too large."""
    try:
        detail = json.dumps({'path': str(path), 'old_text': old, 'new_text': new},
                            ensure_ascii=True, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None
    return detail if len(detail) <= 8192 else None
