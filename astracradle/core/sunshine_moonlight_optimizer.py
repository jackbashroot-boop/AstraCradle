"""Sunshine & Moonlight Stream Connection Optimizer (Direct LAN/Tailscale + Astra-Assisted)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
from typing import Any

import psutil

from .astrabeam import SunshineMoonlightBridge, TailscaleDiscovery, TailscaleStatus
from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso


STREAM_PROFILES: dict[str, dict[str, Any]] = {
    "auto": {
        "label": "Auto (Adaptive LAN / Tailscale)",
        "packet_size": 1024,
        "fec_percentage": 15,
        "bitrate_mbps": 80,
        "fps": 120,
        "min_threads": 2,
        "moonlight_vsync": False,
        "moonlight_frame_pacing": False,
    },
    "lan_120fps": {
        "label": "LAN 120fps Max Clarity (Direct)",
        "packet_size": 1392,
        "fec_percentage": 10,
        "bitrate_mbps": 150,
        "fps": 120,
        "min_threads": 4,
        "moonlight_vsync": False,
        "moonlight_frame_pacing": False,
    },
    "tailscale_direct": {
        "label": "Tailscale / VPN Direct (MTU 1024 Anti-Fragmentation)",
        "packet_size": 1024,
        "fec_percentage": 20,
        "bitrate_mbps": 45,
        "fps": 120,
        "min_threads": 2,
        "moonlight_vsync": False,
        "moonlight_frame_pacing": False,
    },
    "low_latency": {
        "label": "Competitive Zero-Jitter (Lowest Input Lag)",
        "packet_size": 1024,
        "fec_percentage": 10,
        "bitrate_mbps": 60,
        "fps": 120,
        "min_threads": 4,
        "moonlight_vsync": False,
        "moonlight_frame_pacing": False,
    },
    "mobile_battery": {
        "label": "iPhone / iPad / Handheld Battery-Safe",
        "packet_size": 1024,
        "fec_percentage": 20,
        "bitrate_mbps": 28,
        "fps": 60,
        "min_threads": 2,
        "moonlight_vsync": True,
        "moonlight_frame_pacing": True,
    },
}


@dataclass
class StreamEndpointCandidate:
    mode: str  # direct_lan | direct_tailscale | astra_beam
    via_astra: bool
    address: str
    port: int
    reachable: bool
    rtt_ms: float
    transport: str  # ethernet | wifi | tailscale_direct | tailscale_derp | tls_bridge
    recommended_bitrate_mbps: int
    recommended_packet_size: int
    note: str = ""


@dataclass
class StreamOptimizationAudit:
    ok: bool
    profile: str
    encoder: str
    primary_display: str
    sunshine_installed: bool
    sunshine_running: bool
    moonlight_installed: bool
    sunshine_conf_path: str
    moonlight_conf_path: str
    astrabeam_port_conflict: bool
    tailscale_running: bool
    derp_relayed_peers: list[str] = field(default_factory=list)
    direct_peers: list[str] = field(default_factory=list)
    dual_link_mode: str = ""
    dual_link_ready: bool = False
    udp_rmem_max: int = 0
    udp_wmem_max: int = 0
    kms_cap_ok: bool | None = None
    uinput_group_ok: bool | None = None
    endpoints: list[StreamEndpointCandidate] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    kernel_tuning_bash: list[str] = field(default_factory=list)
    kernel_tuning_fish: list[str] = field(default_factory=list)
    firewall_commands: list[str] = field(default_factory=list)
    summary: str = ""
    updated_at: str = field(default_factory=utc_now_iso)


class SunshineMoonlightOptimizer:
    """Optimizes both Direct (independent of Astra) and Astra-Assisted Sunshine/Moonlight streaming."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.state_path = cfg_mgr.state_dir / "sunshine_moonlight_opt_state.json"

    @staticmethod
    def default_moonlight_conf_path() -> Path:
        sys_name = platform.system()
        if sys_name == "Windows":
            return Path.home() / "AppData" / "Roaming" / "Moonlight Game Streaming Project" / "Moonlight.conf"
        if sys_name == "Darwin":
            return Path.home() / "Library" / "Preferences" / "com.moonlight-stream.Moonlight.plist"
        return Path.home() / ".config" / "Moonlight Game Streaming Project" / "Moonlight.conf"

    @staticmethod
    def detect_best_encoder() -> str:
        sys_name = platform.system()
        if sys_name == "Darwin":
            return "videotoolbox"
        if shutil.which("nvidia-smi"):
            return "nvenc"
        if sys_name == "Linux":
            if Path("/dev/dri").exists() and any(Path("/dev/dri").glob("renderD*")):
                return "vaapi"
            return "software"
        return "auto"

    @staticmethod
    def _read_linux_sysctl_int(path_str: str) -> int:
        try:
            p = Path(path_str)
            if p.exists():
                return int(p.read_text(encoding="utf-8").strip())
        except Exception:
            pass
        return 0

    @staticmethod
    def _detect_lan_ipv4s() -> list[tuple[str, str, str]]:
        """Returns [(iface, kind, ipv4)] prioritizing Ethernet over Wi-Fi."""
        out: list[tuple[str, str, str]] = []
        try:
            stats = psutil.net_if_stats()
            addrs = psutil.net_if_addrs()
            for iface, addr_list in addrs.items():
                low = iface.lower()
                if low == "lo" or low.startswith(("docker", "br-", "veth", "virbr", "tailscale", "tun", "wg")):
                    continue
                st = stats.get(iface)
                if st is not None and not st.isup:
                    continue
                kind = "ethernet" if low.startswith(("eth", "enp", "eno", "ens", "enx", "em")) else (
                    "wifi" if low.startswith(("wl", "wlan", "wifi", "ath")) else "other"
                )
                for a in addr_list:
                    if a.family == socket.AF_INET and a.address and not a.address.startswith("127."):
                        out.append((iface, kind, a.address))
                        break
        except Exception:
            pass
        out.sort(key=lambda x: (0 if x[1] == "ethernet" else (1 if x[1] == "wifi" else 2), x[0]))
        return out

    @staticmethod
    def _tcp_probe(host: str, port: int, timeout: float = 0.6) -> tuple[bool, float]:
        import time

        t0 = time.perf_counter()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            rc = s.connect_ex((host, port))
            rtt = (time.perf_counter() - t0) * 1000.0
            return (rc == 0), round(rtt, 2)
        except OSError:
            return False, 0.0
        finally:
            try:
                s.close()
            except Exception:
                pass

    @staticmethod
    def _check_linux_sunshine_perms() -> tuple[bool | None, bool | None]:
        if platform.system() != "Linux":
            return None, None
        kms_ok: bool | None = None
        uinput_ok: bool | None = None
        sun_bin = shutil.which("sunshine")
        if sun_bin and shutil.which("getcap"):
            try:
                real_sun = str(Path(sun_bin).resolve())
                caps = subprocess.run(["getcap", real_sun], capture_output=True, text=True, timeout=2.0, check=False).stdout
                kms_ok = "cap_sys_admin" in (caps or "")
            except Exception:
                pass
        try:
            import grp
            import os

            user_groups = {grp.getgrgid(g).gr_name for g in os.getgroups()}
            uinput_ok = ("input" in user_groups) or (os.geteuid() == 0)
        except Exception:
            pass
        return kms_ok, uinput_ok

    @staticmethod
    def build_kernel_and_firewall_commands(
        primary_iface: str = "",
        tailscale_iface: str = "tailscale0",
    ) -> tuple[list[str], list[str], list[str]]:
        """Generates reversible UDP buffer + CAKE/fq_codel SQM + firewall port commands."""
        safe_re = re.compile(r"^[A-Za-z0-9_.:@-]{1,32}$")
        clean_prim = primary_iface.strip() if safe_re.match((primary_iface or "").strip()) else ""
        clean_ts = tailscale_iface.strip() if safe_re.match((tailscale_iface or "").strip()) else "tailscale0"
        iface = clean_prim or "$(ip route get 1.1.1.1 | awk '{print $5; exit}')"
        bash_cmds = [
            "sudo sysctl -w net.core.rmem_max=26214400 net.core.wmem_max=26214400 net.core.rmem_default=4194304 net.core.wmem_default=4194304",
            f"sudo tc qdisc replace dev {iface} root cake besteffort nat wash 2>/dev/null || sudo tc qdisc replace dev {iface} root fq_codel",
        ]
        fish_iface = clean_prim or "(ip route get 1.1.1.1 | string match -r 'dev (\\S+)' | tail -n 1)"
        fish_cmds = [
            "sudo sysctl -w net.core.rmem_max=26214400 net.core.wmem_max=26214400 net.core.rmem_default=4194304 net.core.wmem_default=4194304",
            f"sudo tc qdisc replace dev {fish_iface} root cake besteffort nat wash 2>/dev/null; or sudo tc qdisc replace dev {fish_iface} root fq_codel",
        ]
        fw_cmds: list[str] = []
        sys_name = platform.system()
        if sys_name == "Linux":
            if shutil.which("ufw"):
                fw_cmds = [
                    f"sudo ufw allow in on {clean_ts} to any port 47984:47990 proto tcp",
                    f"sudo ufw allow in on {clean_ts} to any port 47998:48010 proto udp",
                    "sudo ufw allow from 192.168.0.0/16 to any port 47984:47990 proto tcp",
                    "sudo ufw allow from 192.168.0.0/16 to any port 47998:48010 proto udp",
                ]
            else:
                fw_cmds = [
                    f"sudo firewall-cmd --zone=trusted --add-interface={clean_ts} --permanent && sudo firewall-cmd --reload",
                    "sudo firewall-cmd --add-port=47984-47990/tcp --add-port=47998-48010/udp --permanent && sudo firewall-cmd --reload",
                ]
        elif sys_name == "Windows":
            fw_cmds = [
                'netsh advfirewall firewall add rule name="Sunshine TCP (Moonlight)" dir=in action=allow protocol=TCP localport=47984-47990,48010',
                'netsh advfirewall firewall add rule name="Sunshine UDP (Moonlight)" dir=in action=allow protocol=UDP localport=47998-48010',
            ]
        return bash_cmds, fish_cmds, fw_cmds

    def audit_connections(
        self,
        config: AppConfig,
        *,
        ts_status: TailscaleStatus | None = None,
        sunshine_conf_path: Path | None = None,
        moonlight_conf_path: Path | None = None,
        probe_endpoints: bool = True,
    ) -> StreamOptimizationAudit:
        """Audits both Direct (no Astra required) and Astra-Assisted Sunshine/Moonlight paths."""
        ts = ts_status if ts_status is not None else TailscaleDiscovery.get_status()
        sm = SunshineMoonlightBridge.inspect(ts)
        s_conf = sunshine_conf_path or SunshineMoonlightBridge.default_sunshine_conf_path()
        m_conf = moonlight_conf_path or self.default_moonlight_conf_path()

        profile = str(getattr(config, "stream_opt_profile", "auto") or "auto")
        if profile not in STREAM_PROFILES:
            profile = "auto"

        encoder = self.detect_best_encoder()
        primary_display = SunshineMoonlightBridge.detect_primary_display_output()
        try:
            astrabeam_port = int(getattr(config, "astrabeam_port", 47992) or 47992)
        except (TypeError, ValueError):
            astrabeam_port = 47992
        port_conflict = bool(sm.sunshine_installed and astrabeam_port == 47990)

        derp_peers: list[str] = []
        direct_peers: list[str] = []
        for p in ts.peers:
            if not p.online:
                continue
            if p.direct_addr:
                direct_peers.append(f"{p.hostname} ({p.direct_addr})")
            elif p.relay:
                derp_peers.append(f"{p.hostname} (relay={p.relay})")

        rmem = self._read_linux_sysctl_int("/proc/sys/net/core/rmem_max")
        wmem = self._read_linux_sysctl_int("/proc/sys/net/core/wmem_max")
        kms_ok, uinput_ok = self._check_linux_sunshine_perms()

        # Check Dual-Link readiness cleanly without hard-failing if optional module excluded
        dl_mode = ""
        dl_ready = False
        try:
            from .dual_link_optimizer import DualLinkOptimizer

            dl_plan = DualLinkOptimizer(self.cfg_mgr, self.journal).plan_dual_link(config, probe_latency=False)
            dl_mode = dl_plan.mode
            dl_ready = bool(dl_plan.can_hold_two_channels)
        except Exception:
            pass

        lan_addrs = self._detect_lan_ipv4s()
        endpoints: list[StreamEndpointCandidate] = []
        for iface, kind, ip in lan_addrs:
            ok_tcp, rtt = (self._tcp_probe(ip, 47989) if (probe_endpoints and sm.sunshine_running) else (sm.sunshine_running, 0.0))
            endpoints.append(
                StreamEndpointCandidate(
                    mode="direct_lan",
                    via_astra=False,
                    address=ip,
                    port=47989,
                    reachable=ok_tcp,
                    rtt_ms=rtt,
                    transport=kind,
                    recommended_bitrate_mbps=(150 if kind == "ethernet" else 75),
                    recommended_packet_size=(1392 if kind == "ethernet" else 1024),
                    note=(
                        f"Direct Sunshine on {iface} ({kind}) — lowest latency, works even with Astra closed"
                    ),
                )
            )
        if ts.running and ts.self_ip:
            ok_ts, rtt_ts = (self._tcp_probe(ts.self_ip, 47989) if (probe_endpoints and sm.sunshine_running) else (sm.sunshine_running, 0.0))
            has_derp_only = bool(derp_peers and not direct_peers)
            endpoints.append(
                StreamEndpointCandidate(
                    mode="direct_tailscale",
                    via_astra=False,
                    address=ts.self_ip,
                    port=47989,
                    reachable=ok_ts,
                    rtt_ms=rtt_ts,
                    transport=("tailscale_derp" if has_derp_only else "tailscale_direct"),
                    recommended_bitrate_mbps=(25 if has_derp_only else 50),
                    recommended_packet_size=1024,
                    note="Direct Moonlight -> Sunshine over Tailscale (packet_size=1024 prevents WireGuard fragmentation)",
                )
            )
        ab_host = ts.self_ip if (ts.running and ts.self_ip) else (lan_addrs[0][2] if lan_addrs else "127.0.0.1")
        ab_effective_port = 47992 if port_conflict else astrabeam_port
        ok_ab, rtt_ab = (self._tcp_probe(ab_host, ab_effective_port) if probe_endpoints else (False, 0.0))
        endpoints.append(
            StreamEndpointCandidate(
                mode="astra_beam",
                via_astra=True,
                address=ab_host,
                port=ab_effective_port,
                reachable=ok_ab,
                rtt_ms=rtt_ab,
                transport="tls_bridge",
                recommended_bitrate_mbps=40,
                recommended_packet_size=1024,
                note=f"AstraBeam TLS Companion (:{ab_effective_port}, iPhone/Watch/Browser fallback & remote wake)",
            )
        )

        recs: list[str] = []
        if port_conflict:
            recs.append(
                "AstraBeam is set to port 47990 which collides with Sunshine Web UI (:47990). Auto-shift AstraBeam to :47992."
            )
        if derp_peers:
            recs.append(
                f"Tailscale peer(s) using DERP relay instead of direct UDP: {', '.join(derp_peers)}. "
                "Open UDP 41641 or run `tailscale ping <peer>` so Moonlight switches from relay to direct UDP."
            )
        if platform.system() == "Linux" and rmem and rmem < 8_388_608:
            recs.append(
                f"Linux UDP rmem_max is {rmem // 1024} KB (< 8 MB). Raise rmem_max/wmem_max to 25 MB to stop 4K120 UDP packet drops."
            )
        if kms_ok is False:
            recs.append("Sunshine binary lacks `cap_sys_admin+p` for zero-copy Linux KMS capture.")
        if uinput_ok is False:
            recs.append("Current user is not in `input` group; virtual Moonlight gamepads may fail (`sudo usermod -aG input $USER`).")
        if lan_addrs and lan_addrs[0][1] != "ethernet":
            recs.append("Streaming over Wi-Fi only — plug in Ethernet or enable Dual-Link Hold so Ethernet carries video while Wi-Fi stays hot-standby.")
        if not recs:
            recs.append("Direct Sunshine/Moonlight and Astra-Assisted paths are clean and ready for low-jitter streaming.")

        prim_iface = lan_addrs[0][0] if lan_addrs else ""
        bash_k, fish_k, fw_k = self.build_kernel_and_firewall_commands(primary_iface=prim_iface)
        summary = (
            f"Stream Audit [{profile}] · Encoder={encoder} · "
            f"Direct LAN={sum(1 for e in endpoints if e.mode == 'direct_lan')} · "
            f"Tailscale={'UP' if ts.running else 'OFF'} "
            f"(direct={len(direct_peers)}, relayed={len(derp_peers)}) · "
            f"Dual-Link={dl_mode or 'n/a'}"
        )

        return StreamOptimizationAudit(
            ok=True,
            profile=profile,
            encoder=encoder,
            primary_display=primary_display,
            sunshine_installed=sm.sunshine_installed,
            sunshine_running=sm.sunshine_running,
            moonlight_installed=sm.moonlight_installed,
            sunshine_conf_path=str(s_conf),
            moonlight_conf_path=str(m_conf),
            astrabeam_port_conflict=port_conflict,
            tailscale_running=ts.running,
            derp_relayed_peers=derp_peers,
            direct_peers=direct_peers,
            dual_link_mode=dl_mode,
            dual_link_ready=dl_ready,
            udp_rmem_max=rmem,
            udp_wmem_max=wmem,
            kms_cap_ok=kms_ok,
            uinput_group_ok=uinput_ok,
            endpoints=endpoints,
            recommendations=recs,
            kernel_tuning_bash=bash_k,
            kernel_tuning_fish=fish_k,
            firewall_commands=fw_k,
            summary=summary,
        )

    @staticmethod
    def _upsert_kv_config(path: Path, updates: dict[str, str], *, header_comment: str, sep: str = " = ") -> Path | None:
        """Creates a reversible .astrabak backup and updates key=value settings cleanly."""
        path.parent.mkdir(parents=True, exist_ok=True)
        bak_path: Path | None = None
        if path.exists():
            bak_path = path.with_name(path.name + ".astrabak")
            if not bak_path.exists():
                bak_path.write_bytes(path.read_bytes())
            raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        else:
            raw_lines = []

        keys_low = {k.lower() for k in updates}
        kept: list[str] = []
        for ln in raw_lines:
            stripped = ln.strip()
            if not stripped or stripped.startswith("#"):
                kept.append(ln)
                continue
            k_part = re.split(r"\s*=\s*", stripped, maxsplit=1)[0].strip().lower()
            if k_part in keys_low:
                continue
            kept.append(ln)

        if header_comment and not any(header_comment in ln for ln in kept):
            kept.append(header_comment)
        for k, v in updates.items():
            kept.append(f"{k}{sep}{v}")
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
        tmp.replace(path)
        return bak_path

    def apply_optimizations(
        self,
        config: AppConfig,
        *,
        profile: str | None = None,
        sunshine_conf_path: Path | None = None,
        moonlight_conf_path: Path | None = None,
        dry_run: bool = False,
        audit_override: StreamOptimizationAudit | None = None,
    ) -> tuple[bool, str, StreamOptimizationAudit]:
        """Applies Direct (Sunshine + Moonlight) & Astra-Assisted (port + Dual-Link) optimizations reversibly."""
        prof_key = (profile or getattr(config, "stream_opt_profile", "auto") or "auto").strip().lower()
        if prof_key not in STREAM_PROFILES:
            prof_key = "auto"
        spec = STREAM_PROFILES[prof_key]

        audit = audit_override or self.audit_connections(
            config,
            sunshine_conf_path=sunshine_conf_path,
            moonlight_conf_path=moonlight_conf_path,
            probe_endpoints=False,
        )
        s_conf = Path(audit.sunshine_conf_path)
        m_conf = Path(audit.moonlight_conf_path)

        # Auto-select packet size: 1024 when Tailscale/Wi-Fi is active or mtu-safe enabled, 1392 only for pure wired LAN
        mtu_safe = bool(getattr(config, "stream_opt_mtu_safe_tailscale", True))
        pkt_size = int(spec["packet_size"])
        if mtu_safe and (audit.tailscale_running or prof_key != "lan_120fps"):
            pkt_size = min(pkt_size, 1024)

        sunshine_updates: dict[str, str] = {
            "upnp": "disabled",
            "origin_web_ui_allowed": "lan",
            "lan_encryption_mode": "2",
            "wan_encryption_mode": "2",
            "fec_percentage": str(spec["fec_percentage"]),
            "min_threads": str(spec["min_threads"]),
            "ping_timeout": "10000",
        }
        if audit.encoder in ("nvenc", "vaapi", "videotoolbox"):
            sunshine_updates["encoder"] = audit.encoder
        if audit.encoder == "nvenc":
            sunshine_updates["nvenc_preset"] = "1"
        elif audit.encoder == "vaapi":
            sunshine_updates["hevc_mode"] = "2"
        if audit.primary_display:
            sunshine_updates["output_name"] = audit.primary_display

        moonlight_updates: dict[str, str] = {
            "bitrate": str(int(spec["bitrate_mbps"]) * 1000),
            "fps": str(spec["fps"]),
            "packetsize": str(pkt_size),
            "vsync": "true" if spec["moonlight_vsync"] else "false",
            "framepacing": "true" if spec["moonlight_frame_pacing"] else "false",
            "videoCodec": "2" if audit.encoder in ("nvenc", "vaapi", "videotoolbox") else "0",
        }

        if dry_run:
            msg = (
                f"DRY-RUN Stream Optimize [{prof_key}]: Would set Sunshine ({len(sunshine_updates)} keys, encoder={audit.encoder}) "
                f"& Moonlight (bitrate={spec['bitrate_mbps']} Mbps, fps={spec['fps']}, packetsize={pkt_size}) "
                + ("and shift AstraBeam port 47990 -> 47992." if audit.astrabeam_port_conflict else ".")
            )
            return True, msg, audit

        applied_parts: list[str] = []
        s_bak = self._upsert_kv_config(
            s_conf,
            sunshine_updates,
            header_comment="# Managed by AstraCradle Sunshine/Moonlight Optimizer",
            sep=" = ",
        )
        applied_parts.append(f"Sunshine ({s_conf.name}, pkt_fec={spec['fec_percentage']}%, encoder={audit.encoder})")

        # Apply Moonlight.conf cleanly on Linux/Windows INI format (skip plist binary on macOS)
        m_bak: Path | None = None
        if m_conf.suffix.lower() == ".conf":
            m_bak = self._upsert_kv_config(
                m_conf,
                moonlight_updates,
                header_comment="# Managed by AstraCradle Sunshine/Moonlight Optimizer",
                sep="=",
            )
            applied_parts.append(
                f"Moonlight ({m_conf.name}, {spec['bitrate_mbps']} Mbps @ {spec['fps']}fps, packetsize={pkt_size})"
            )

        # Fix AstraBeam port 47990 collision with native Sunshine & enable Dual-Link Ethernet preference
        config.stream_opt_profile = prof_key
        if audit.astrabeam_port_conflict:
            config.astrabeam_port = 47992
            applied_parts.append("AstraBeam port shifted 47990 -> 47992 (no Sunshine clash)")
        if getattr(config, "dual_link_prefer_ethernet", True) is False:
            config.dual_link_prefer_ethernet = True
        self.cfg_mgr.save(config)

        # Record reversible state
        try:
            self.cfg_mgr.ensure_directories()
            state_payload = {
                "profile": prof_key,
                "sunshine_conf": str(s_conf),
                "sunshine_bak": str(s_bak) if s_bak else "",
                "moonlight_conf": str(m_conf),
                "moonlight_bak": str(m_bak) if m_bak else "",
                "audit": asdict(audit),
                "updated_at": utc_now_iso(),
            }
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state_payload, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception:
            pass

        if self.journal:
            self.journal.log_event(
                component="SunshineMoonlightOptimizer",
                action="apply_optimizations",
                how="; ".join(applied_parts),
                why="Optimize direct and Astra-assisted Sunshine/Moonlight streaming latency, MTU, and FEC",
                outcome="ok",
            )

        return True, f"Optimized Direct & Astra Stream [{prof_key}]: " + "; ".join(applied_parts), audit

    def restore_backup(
        self,
        *,
        sunshine_conf_path: Path | None = None,
        moonlight_conf_path: Path | None = None,
    ) -> tuple[bool, str]:
        """Restores .astrabak backups created prior to optimization."""
        s_conf = sunshine_conf_path or SunshineMoonlightBridge.default_sunshine_conf_path()
        m_conf = moonlight_conf_path or self.default_moonlight_conf_path()
        restored: list[str] = []
        for target in (s_conf, m_conf):
            bak = target.with_name(target.name + ".astrabak")
            if bak.exists():
                shutil.copy2(bak, target)
                restored.append(target.name)
        if not restored:
            return False, "No Sunshine/Moonlight .astrabak backup found to restore."
        if self.journal:
            self.journal.log_event(
                component="SunshineMoonlightOptimizer",
                action="restore_backup",
                how=f"Restored {', '.join(restored)} from .astrabak",
                why="User requested revert of stream config optimizations",
                outcome="ok",
            )
        return True, f"Restored previous config(s): {', '.join(restored)}."
