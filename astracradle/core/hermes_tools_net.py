"""Extracted Wi-Fi, LAN Sinkhole & Remote Device Tool Handlers for HermesAgentManager."""

from __future__ import annotations

from typing import Any

from .config import AppConfig
from .hermes_action_gate import guard_handler_action


def handle_network_tool(
    mgr: Any,
    name: str,
    args: dict[str, Any],
    config: AppConfig,
    perm: str,
) -> dict[str, Any] | None:
    """Executes Wi-Fi, LAN/Smart TV sinkhole, and remote continuity tools. Returns None if not handled."""
    blocked = guard_handler_action(mgr, name, args, config, domain="network")
    if blocked is not None:
        return blocked
    if name == "astra_wifi_check":
        from .wifi_channel_optimizer import WifiChannelOptimizer

        wo = mgr.wifi_optimizer or WifiChannelOptimizer(mgr.journal)
        prefer_5g = bool(getattr(config, "wifi_prefer_5ghz", True))
        disable_ps = bool(getattr(config, "wifi_disable_powersave", True))
        rec = wo.recommend_channels(prefer_5ghz=prefer_5g, disable_powersave=disable_ps)
        return {
            "ok": True,
            "summary": rec.get("summary"),
            "has_recommendation": bool(rec.get("has_recommendation", False)),
            "details": rec.get("details", [])[:6],
        }

    if name == "astra_wifi_optimize":
        apply_now = bool(args.get("apply", False))
        if apply_now and perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1). Set apply=false to inspect."}
        from .wifi_channel_optimizer import WifiChannelOptimizer

        wo = mgr.wifi_optimizer or WifiChannelOptimizer(mgr.journal)
        prefer_5g = bool(getattr(config, "wifi_prefer_5ghz", True))
        disable_ps = bool(getattr(config, "wifi_disable_powersave", True))
        if not apply_now:
            rec = wo.recommend_channels(prefer_5ghz=prefer_5g, disable_powersave=disable_ps)
            return {"ok": True, "applied": False, "summary": rec.get("summary"), "details": rec.get("details", [])[:6]}
        res = wo.optimize_connection(
            dry_run=False,
            prefer_5ghz=prefer_5g,
            disable_powersave=disable_ps,
            min_hold_sec=max(600.0, float(getattr(config, "wifi_min_channel_hold_min", 10)) * 60.0),
        )
        return {
            "ok": True,
            "applied": True,
            "switched": bool(res.switched),
            "summary": res.action_taken,
            "best_24_channel": res.best_24_channel,
            "best_5_channel": res.best_5_channel,
            "best_6_channel": res.best_6_channel,
        }

    if name == "astra_self_defense":
        act = str(args.get("action") or "status").strip().lower()
        defense = mgr.get_active_defense()
        if act == "swarm_status":
            return {"ok": True, **defense.get_swarm_status()}
        if act == "clear_lockdown":
            if perm == "read_only" and not defense.lockdown_active:
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode."}
            ok, msg = defense.clear_lockdown(config)
            return {"ok": ok, "message": msg, "lockdown_active": defense.lockdown_active}
        rep = defense.protect_self_and_system(config, auto_protect=(act == "sweep"))
        return {
            "ok": rep.ok,
            "lockdown_active": rep.lockdown_active,
            "swarm_posture": rep.swarm_posture,
            "active_sentinels": rep.active_sentinels,
            "summary": rep.summary,
            "actions_taken": rep.actions_taken,
            "warnings": rep.warnings,
            "blocked_attempts_recent": rep.blocked_attempts_recent,
            "permissions_hardened": rep.permissions_hardened,
            "config_healed": rep.config_healed,
            "sunshine_upnp_hardened": rep.sunshine_upnp_hardened,
        }

    if name == "astra_micro_agents":
        act = str(args.get("action") or "scan").strip().lower()
        orch = mgr.get_micro_agents()
        if act == "dismiss":
            cnt = orch.dismiss_alerts()
            return {"ok": True, "dismissed": cnt, "message": f"Dismissed {cnt} micro-agent warning(s)."}
        if act == "status":
            rep = orch.get_last_report()
            if rep is None:
                rep = orch.run_scan(config, auto_fix=False)
            return rep.to_dict()
        auto_fix = act == "auto_fix" and perm != "read_only"
        rep = orch.run_scan(config, auto_fix=auto_fix)
        res = rep.to_dict()
        if act == "auto_fix" and perm == "read_only":
            res["read_only_note"] = "Read-Only mode active: ran non-mutating scan; user approval needed for fixes."
        return res

    if name == "astra_stream_optimize":
        act = str(args.get("action") or "audit").strip().lower()
        from .sunshine_moonlight_optimizer import SunshineMoonlightOptimizer

        opt = SunshineMoonlightOptimizer(mgr.cfg_mgr, mgr.journal)
        if act == "restore":
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
            ok, msg = opt.restore_backup()
            return {"ok": ok, "message": msg}
        if act == "apply":
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1). Use action='audit' instead."}
            prof = str(args.get("profile") or getattr(config, "stream_opt_profile", "auto"))
            dry = bool(args.get("dry_run", True))
            ok, msg, audit = opt.apply_optimizations(config, profile=prof, dry_run=dry)
            return {
                "ok": ok,
                "message": msg,
                "profile": audit.profile,
                "encoder": audit.encoder,
                "derp_relayed_peers": audit.derp_relayed_peers,
                "recommendations": audit.recommendations,
            }
        audit = opt.audit_connections(config, probe_endpoints=True)
        return {
            "ok": audit.ok,
            "summary": audit.summary,
            "profile": audit.profile,
            "encoder": audit.encoder,
            "astrabeam_port_conflict": audit.astrabeam_port_conflict,
            "tailscale_running": audit.tailscale_running,
            "derp_relayed_peers": audit.derp_relayed_peers,
            "direct_peers": audit.direct_peers,
            "dual_link_mode": audit.dual_link_mode,
            "endpoints": [
                {
                    "mode": e.mode,
                    "via_astra": e.via_astra,
                    "address": e.address,
                    "port": e.port,
                    "reachable": e.reachable,
                    "rtt_ms": e.rtt_ms,
                    "transport": e.transport,
                    "recommended_bitrate_mbps": e.recommended_bitrate_mbps,
                    "recommended_packet_size": e.recommended_packet_size,
                }
                for e in audit.endpoints
            ],
            "recommendations": audit.recommendations,
            "kernel_tuning_bash": audit.kernel_tuning_bash,
            "kernel_tuning_fish": audit.kernel_tuning_fish,
            "firewall_commands": audit.firewall_commands,
        }

    if name == "astra_dual_link":
        act = str(args.get("action") or "plan").strip().lower()
        from .dual_link_optimizer import DualLinkOptimizer

        if act == "switch" and perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1). Use action='plan' instead."}
        if perm != "read_only":
            if "prefer_ethernet" in args and isinstance(args["prefer_ethernet"], bool):
                config.dual_link_prefer_ethernet = args["prefer_ethernet"]
            if "defer_during_game" in args and isinstance(args["defer_during_game"], bool):
                config.dual_link_defer_switch_during_game = args["defer_during_game"]
        dl = DualLinkOptimizer(mgr.cfg_mgr, mgr.journal, wifi_optimizer=mgr.wifi_optimizer)
        if act == "switch":
            dry = bool(args.get("dry_run", True))
            plan = dl.switch_make_before_break(config, dry_run=dry)
        else:
            plan = dl.plan_dual_link(config, probe_latency=True)
        return {
            "ok": plan.ok,
            "mode": plan.mode,
            "can_hold_two_channels": plan.can_hold_two_channels,
            "gameplay_protected": plan.gameplay_protected,
            "gameplay_reason": plan.gameplay_reason,
            "switched": plan.switched,
            "deferred_until_idle": plan.deferred_until_idle,
            "summary": plan.summary,
            "primary": {"iface": plan.primary.iface, "kind": plan.primary.kind, "band": plan.primary.band, "channel": plan.primary.channel, "rtt_ms": plan.primary.rtt_ms} if plan.primary else None,
            "secondary": {"iface": plan.secondary.iface, "kind": plan.secondary.kind, "band": plan.secondary.band, "channel": plan.secondary.channel, "rtt_ms": plan.secondary.rtt_ms} if plan.secondary else None,
            "notes": plan.notes,
            "bond_commands_bash": plan.bond_commands_bash,
            "bond_commands_fish": plan.bond_commands_fish,
        }

    if name == "astra_network_failover":
        act = str(args.get("action") or "status").strip().lower()
        from .network_failover import NetworkFailoverEngine

        nfe = NetworkFailoverEngine(mgr.cfg_mgr, mgr.journal, elevation=mgr.elevation)
        if act == "discover":
            ifaces = [
                {"name": i.name, "kind": i.kind, "is_up": i.is_up, "ipv4": i.ipv4, "speed_mbps": i.speed_mbps}
                for i in nfe.discover_interfaces()
            ]
            return {"ok": True, "interfaces": ifaces}
        if act == "status":
            snap = nfe.current_snapshot(config)
            return {
                "ok": True,
                "enabled": bool(getattr(config, "failover_enabled", True)),
                "state": snap.state,
                "primary": snap.primary_iface,
                "backup": snap.backup_iface,
                "active": snap.active_iface,
                "last_probe": snap.last_probe_reason,
                "last_rtt_ms": snap.last_rtt_ms,
            }
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
        if act == "setup_dynamic":
            snap, msg, ifaces = nfe.configure_dynamic_failover(
                config,
                primary=str(args.get("primary") or "auto"),
                backup=str(args.get("backup") or "auto"),
                prefer_ethernet_primary=bool(args.get("prefer_ethernet_primary", True)),
                ping_interval_sec=args.get("ping_interval_sec"),
                recovery_stable_sec=args.get("recovery_stable_sec"),
            )
            return {
                "ok": True,
                "message": msg,
                "state": snap.state,
                "primary": snap.primary_iface,
                "backup": snap.backup_iface,
                "active": snap.active_iface,
                "interfaces": ifaces,
            }
        if act == "test_failover":
            snap = nfe.force_failover(config)
            return {"ok": True, "state": snap.state, "active": snap.active_iface, "note": snap.last_transition_note}
        if act == "recover_primary":
            snap = nfe.force_recover(config)
            return {"ok": True, "state": snap.state, "active": snap.active_iface, "note": snap.last_transition_note}
        if act == "disable":
            config.failover_enabled = False
            mgr.cfg_mgr.save(config)
            return {"ok": True, "enabled": False, "message": "Dynamic network failover disabled."}
        return {"ok": False, "error": f"Unknown network failover action: {act}"}

    if name == "astra_lan_and_sinkhole":
        act = str(args.get("action") or "scan_lan").strip().lower()
        from .adblock_shield import AstraShieldManager
        from .lan_tv_shield import LanTvAdShield

        shield = mgr.adblock_shield or AstraShieldManager(
            mgr.cfg_mgr, mgr.rollback_mgr, mgr.journal, elevation=mgr.elevation
        )
        lan_tv = mgr.lan_tv_shield or LanTvAdShield(mgr.journal, state_dir=mgr.cfg_mgr.base_dir)
        lan_ip = shield.get_lan_ipv4()
        router_ip = lan_tv.get_default_gateway_ip()
        st = shield.status()

        if act == "sinkhole_status":
            fs = lan_tv.load_failsafe_state()
            return {
                "ok": True,
                "lan_ip": lan_ip,
                "router_failsafe_ip": router_ip,
                "hosts_active": st.hosts_active,
                "dns_running": st.dns_server_running,
                "dns_listen_addr": st.dns_listen_addr,
                "blocked_domain_count": st.blocked_domain_count,
                "total_queries": st.total_queries,
                "blocked_queries": st.blocked_queries,
                "top_blocked": st.top_blocked[:8],
                "client_stats": shield.get_client_stats(),
                "tv_failsafe_state": fs,
                "port_53_note": (
                    "Listening on fallback port 5353 — Smart TVs (including Samsung) require UDP port 53, so use elevation/NAT redirect (53 -> 5353) or run AstraCradle with port 53 forwarding."
                    if ":5353" in str(st.dns_listen_addr)
                    else ""
                ),
            }

        if act == "start_lan_sinkhole":
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
            ok_s, msg_s = shield.start_lan_dns_sinkhole(
                port=53,
                fallback_port=int(getattr(config, "astrashield_dns_port", 5353) or 5353),
                upstream=str(getattr(config, "astrashield_doh_upstream", "1.1.1.1") or "1.1.1.1"),
                allow_elevation=True,
            )
            st_after = shield.status()
            return {
                "ok": ok_s,
                "message": msg_s,
                "lan_ip": lan_ip,
                "router_failsafe_ip": router_ip,
                "dns_listen_addr": st_after.dns_listen_addr,
                "blocked_domain_count": st_after.blocked_domain_count,
            }

        if act in ("passthrough_on", "passthrough_off"):
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
            msg_pt = shield.set_passthrough_mode(act == "passthrough_on")
            return {"ok": True, "passthrough_mode": shield.passthrough_mode, "message": msg_pt}

        if act == "restore_tv":
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
            ok_r, msg_r = lan_tv.restore_tv_settings(
                tv_ip=str(args.get("tv_ip") or "") or None,
                reason="hermes_user_request",
                shield=shield,
            )
            return {"ok": ok_r, "message": msg_r}

        devices = lan_tv.scan_lan_devices(shield=shield, ssdp_timeout=0.7, probe_tv_apps=True)
        brand_f = str(args.get("brand_filter") or "").strip().lower()
        tv_ip_arg = str(args.get("tv_ip") or "").strip()

        dev_dicts = [
            {
                "ip": d.ip,
                "mac": d.mac,
                "hostname": d.hostname,
                "brand": d.brand,
                "model_name": d.model_name,
                "device_type": d.device_type,
                "active_app": d.active_app,
                "ssdp_info": d.ssdp_info,
                "dns_queries": d.dns_queries,
                "ads_blocked": d.ads_blocked,
                "protection_status": d.protection_status,
            }
            for d in devices
        ]

        if act == "scan_lan":
            smart_tvs = [
                x
                for x in dev_dicts
                if x["device_type"] in ("smart_tv", "streaming_box")
                or (brand_f and brand_f in f"{x['brand']} {x['model_name']} {x['ssdp_info']} {x['active_app']}".lower())
            ]
            yt_active = [x for x in dev_dicts if "youtube" in str(x.get("active_app") or "").lower()]
            return {
                "ok": True,
                "lan_ip": lan_ip,
                "sinkhole_running": st.dns_server_running,
                "sinkhole_addr": st.dns_listen_addr,
                "total_devices": len(dev_dicts),
                "smart_tvs": smart_tvs,
                "youtube_active_devices": yt_active,
                "devices": dev_dicts[:35],
            }

        if act == "aim_tv_at_sinkhole":
            if perm == "read_only":
                return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
            target_dev = None
            if tv_ip_arg:
                target_dev = next((d for d in devices if d.ip == tv_ip_arg), None)
            if target_dev is None and brand_f:
                target_dev = next(
                    (d for d in devices if brand_f in f"{d.brand} {d.model_name} {d.hostname} {d.ssdp_info} {d.active_app}".lower()),
                    None,
                )
            if target_dev is None:
                target_dev = next((d for d in devices if d.device_type in ("smart_tv", "streaming_box")), None)

            sinkhole_msg = ""
            if not (shield.dns_running and str(shield._listen_addr).startswith("0.0.0.0:")):
                _, sinkhole_msg = shield.start_lan_dns_sinkhole(
                    port=53,
                    fallback_port=int(getattr(config, "astrashield_dns_port", 5353) or 5353),
                    upstream=str(getattr(config, "astrashield_doh_upstream", "1.1.1.1") or "1.1.1.1"),
                    allow_elevation=True,
                )
            try:
                config.astrashield_lan_tv_mode = True
                config.astrashield_tv_auto_failsafe = True
                mgr.cfg_mgr.save(config)
            except Exception:
                pass
            st_now = shield.status()
            listen_port = 53
            if ":5353" in str(st_now.dns_listen_addr) and getattr(shield, "_nat_redirect_port", None) is None:
                listen_port = 5353

            if target_dev is not None:
                ok_tv, msg_tv, plan = lan_tv.connect_and_protect_tv(target_dev, lan_ip=lan_ip, dns_port=listen_port)
                return {
                    "ok": ok_tv,
                    "message": msg_tv,
                    "sinkhole_status": sinkhole_msg or f"Listening on {st_now.dns_listen_addr} ({st_now.blocked_domain_count} blocked domains)",
                    "target_tv": {
                        "ip": target_dev.ip,
                        "brand": target_dev.brand,
                        "model_name": target_dev.model_name,
                        "active_app": target_dev.active_app,
                    },
                    "dns_primary": lan_ip,
                    "dns_secondary_failsafe": router_ip,
                    "listening_port": listen_port,
                    "port_53_forward_needed": (listen_port != 53),
                    "samsung_tv_steps": [
                        "Samsung TVs only have ONE Manual 'DNS Server' box + 'IPv6 Details' (no Secondary DNS box on the TV itself).",
                        f"BEST Auto-Revert option (reverts automatically even when your PC is OFF): Keep Samsung TV DNS on 'Get Automatically', turn TV IPv6 OFF (Network -> Expert Settings -> IPv6), and set Router ({router_ip}) LAN DHCP Primary DNS = {lan_ip} & Secondary DNS = 1.1.1.1.",
                        f"Direct TV Manual option (while PC stays ON): Set TV DNS Server = {lan_ip}, turn TV IPv6 OFF so IPv6 doesn't bypass AstraShield, and use AstraShield Pass-Through mode whenever you want normal unblocked DNS.",
                    ] + ([f"IMPORTANT: AstraShield is currently on UDP port {listen_port}; Samsung TVs query UDP port 53, so click 'Enable LAN TV Mode' / allow elevated UDP 53 -> {listen_port} redirect."] if listen_port != 53 else []),
                    "plan": plan,
                }
            return {
                "ok": True,
                "message": "No Smart TV auto-matched in ARP/SSDP right now, but AstraShield LAN Sinkhole instructions are ready.",
                "sinkhole_status": sinkhole_msg or f"Listening on {st_now.dns_listen_addr}",
                "dns_primary": lan_ip,
                "dns_secondary_failsafe": router_ip,
                "listening_port": listen_port,
                "port_53_forward_needed": (listen_port != 53),
                "discovered_devices": dev_dicts[:15],
            }

    if name == "astra_shield_client_policy":
        act = str(args.get("action") or "status").strip().lower()
        from .adblock_shield import AstraShieldManager

        shield = mgr.adblock_shield or AstraShieldManager(
            mgr.cfg_mgr, mgr.rollback_mgr, mgr.journal, elevation=mgr.elevation
        )
        rules = shield.load_rules()
        if act == "status":
            return {
                "ok": True,
                "client_policies": rules.get("client_policies", {}),
                "encrypted_upstream_mode": rules.get("encrypted_upstream_mode", "doh"),
                "encrypted_upstream_endpoint": rules.get("encrypted_upstream_endpoint", "https://1.1.1.1/dns-query"),
            }
        if act == "check_client_domain":
            cip = str(args.get("client_ip") or "").strip()
            dom = str(args.get("domain") or "").strip()
            blocked, reason = shield.is_client_service_blocked(cip, dom)
            return {"ok": True, "client_ip": cip, "domain": dom, "blocked": blocked, "reason": reason}
        if perm == "read_only":
            return {"ok": False, "blocked": True, "error": "Blocked by Read-Only mode (Level 1)."}
        if act == "set_client_schedule":
            cip = str(args.get("client_ip") or "").strip()
            svcs = [str(s) for s in (args.get("blocked_services") or [])]
            sched = str(args.get("schedule_hours") or "00:00-23:59")
            ok_p, policies = shield.set_client_service_schedule(cip, svcs, schedule_hours=sched)
            return {"ok": ok_p, "client_ip": cip, "client_policies": policies}
        if act == "set_encrypted_dns":
            res = shield.configure_encrypted_dns_upstream(
                mode=str(args.get("dns_mode") or "doh"),
                endpoint=str(args.get("dns_endpoint") or "https://1.1.1.1/dns-query"),
            )
            return {"ok": True, **res}
        return {"ok": False, "error": f"Unknown astra_shield_client_policy action: {act}"}

    return None
