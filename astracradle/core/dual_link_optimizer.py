"""Dual-Link (Ethernet + Wi-Fi / Dual-Radio Wi-Fi / Wi-Fi 7 MLO) Hold & Make-Before-Break Optimizer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
from typing import Any

import psutil

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso
from .network_failover import NetworkFailoverEngine, NetworkInterfaceInfo
from .wifi_channel_optimizer import WifiApObservation, WifiChannelOptimizer


@dataclass
class DualLinkSlot:
    role: str  # primary | secondary
    iface: str
    kind: str  # ethernet | wifi | wifi7_mlo
    is_up: bool
    ssid: str = ""
    bssid: str = ""
    band: str = ""
    channel: int = 0
    freq_mhz: int = 0
    signal_pct: int = 0
    speed_mbps: int = 0
    rtt_ms: float = 0.0
    held_ready: bool = False
    note: str = ""


@dataclass
class DualLinkPlan:
    ok: bool
    mode: str  # ethernet_plus_wifi | dual_wifi_channels | wifi7_mlo | single_radio_guarded | ethernet_only
    gameplay_protected: bool
    gameplay_reason: str
    can_hold_two_channels: bool
    primary: DualLinkSlot | None
    secondary: DualLinkSlot | None
    mlo_links: list[dict[str, Any]] = field(default_factory=list)
    recommended_wifi_channels: list[tuple[str, int, float]] = field(default_factory=list)
    switched: bool = False
    deferred_until_idle: bool = False
    summary: str = ""
    notes: list[str] = field(default_factory=list)
    bond_commands_bash: list[str] = field(default_factory=list)
    bond_commands_fish: list[str] = field(default_factory=list)
    bond_teardown_commands: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=utc_now_iso)


class DualLinkOptimizer:
    """Holds Ethernet + Wi-Fi (or 2 Wi-Fi radios on separate clean channels) ready simultaneously without interrupting gameplay."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal | None = None,
        *,
        wifi_optimizer: WifiChannelOptimizer | None = None,
        failover_engine: NetworkFailoverEngine | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.wifi_opt = wifi_optimizer or WifiChannelOptimizer(journal, state_dir=cfg_mgr.base_dir)
        self.failover = failover_engine or NetworkFailoverEngine(cfg_mgr, journal)
        self.state_path = cfg_mgr.state_dir / "dual_link_state.json"

    @staticmethod
    def _is_wifi_name(name: str, kind: str) -> bool:
        low = name.lower()
        return kind == "wifi" or low.startswith(("wl", "wifi", "wi-fi", "ath", "wlan"))

    @staticmethod
    def _is_ethernet_name(name: str, kind: str) -> bool:
        low = name.lower()
        return kind == "ethernet" or low.startswith(("eth", "enp", "eno", "ens", "enx", "em", "ethernet"))

    @staticmethod
    def detect_wifi7_mlo_links(iface: str, iw_link_out: str | None = None) -> list[dict[str, Any]]:
        """Parses Linux `iw dev <iface> link` output for Wi-Fi 7 (802.11be) MLD multi-link simultaneous channels."""
        txt = iw_link_out
        if txt is None:
            if platform.system() != "Linux" or not shutil.which("iw") or not iface:
                return []
            try:
                proc = subprocess.run(
                    ["iw", "dev", iface, "link"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                txt = proc.stdout or ""
            except Exception:
                return []

        links: list[dict[str, Any]] = []
        is_mld = "mld" in txt.lower() or len(re.findall(r"(?im)^\s*link\s+\d+\s*:", txt)) >= 2
        cur_link_id: int | None = None
        for line in txt.splitlines():
            m_lnk = re.match(r"^\s*link\s+(\d+)\s*:", line, re.IGNORECASE)
            if m_lnk:
                cur_link_id = int(m_lnk.group(1))
            m_freq = re.search(r"\bfreq\s*:\s*(\d+(?:\.\d+)?)", line, re.IGNORECASE)
            if m_freq and (is_mld or cur_link_id is not None):
                freq_val = int(float(m_freq.group(1)))
                band, chan = WifiChannelOptimizer._freq_to_band_and_chan(freq_val)
                links.append(
                    {
                        "link_id": cur_link_id if cur_link_id is not None else len(links),
                        "freq_mhz": freq_val,
                        "band": band,
                        "channel": chan,
                    }
                )
        return links if len(links) >= 2 else []

    @staticmethod
    def _detect_wifi_radios_fallback(interfaces: list[NetworkInterfaceInfo]) -> list[NetworkInterfaceInfo]:
        radios = [i for i in interfaces if DualLinkOptimizer._is_wifi_name(i.name, i.kind)]
        if radios or platform.system() != "Linux":
            return radios
        # Also inspect /sys/class/net/*/wireless when up/down info missed it
        sys_net = Path("/sys/class/net")
        if sys_net.exists():
            stats = psutil.net_if_stats()
            for dev in sorted(sys_net.iterdir()):
                if (dev / "wireless").exists() or (dev / "phy80211").exists():
                    nm = dev.name
                    st = stats.get(nm)
                    radios.append(
                        NetworkInterfaceInfo(
                            name=nm,
                            kind="wifi",
                            is_up=bool(st.isup) if st else False,
                            ipv4="",
                            speed_mbps=int(st.speed) if st else 0,
                        )
                    )
        return radios

    @staticmethod
    def pick_two_cleanest_non_overlapping_channels(
        aps: list[WifiApObservation],
        *,
        prefer_5ghz: bool = True,
    ) -> list[tuple[str, int, float]]:
        """Selects two distinct, non-overlapping cleanest channels across 6 GHz / 5 GHz / 2.4 GHz."""
        by_band = WifiChannelOptimizer.score_channels(aps)
        scores = [c for band_list in by_band.values() for c in band_list]
        if not scores:
            return [("5GHz", 36, 0.0), ("5GHz", 149, 0.0)]

        def _sort_key(c) -> tuple[int, float, int]:
            band_rank = 0 if (prefer_5ghz and c.band in ("6GHz", "5GHz")) else (1 if c.band in ("6GHz", "5GHz") else 2)
            # For 2.4 GHz, strongly prefer orthogonal 1, 6, 11
            ortho_pen = 0 if (c.band != "2.4GHz" or c.channel in (1, 6, 11)) else 20
            return (band_rank, c.interference_score + ortho_pen, c.channel)

        ranked = sorted(scores, key=_sort_key)
        first = ranked[0]
        picked: list[tuple[str, int, float]] = [(first.band, first.channel, round(first.interference_score, 1))]

        for cand in ranked[1:]:
            if cand.band == first.band and cand.channel == first.channel:
                continue
            # Ensure non-overlapping separation (e.g. >= 20 MHz / >= 4 channels on 5/6 GHz, >= 5 channels on 2.4 GHz)
            if cand.band == first.band:
                min_gap = 5 if cand.band == "2.4GHz" else 8
                if abs(cand.channel - first.channel) < min_gap:
                    continue
            picked.append((cand.band, cand.channel, round(cand.interference_score, 1)))
            break

        if len(picked) == 1:
            fallback = ("5GHz", 149, 0.0) if (first.band, first.channel) != ("5GHz", 149) else ("2.4GHz", 11, 0.0)
            picked.append(fallback)
        return picked

    def detect_gameplay_or_stream(
        self,
        config: AppConfig,
        *,
        remote_stream_active: bool | None = None,
        fullscreen_active: bool | None = None,
    ) -> tuple[bool, str]:
        """Detects active gameplay, fullscreen focus, or live streaming so mid-match interruptions are blocked."""
        if remote_stream_active is True:
            return True, "Active remote desktop / stream session"
        if remote_stream_active is None:
            stream_on, stream_why = self.wifi_opt.detect_active_remote_desktop_session()
            if stream_on:
                return True, stream_why
        if fullscreen_active is True:
            return True, "Fullscreen application / game active"
        if fullscreen_active is None and bool(getattr(config, "dual_link_defer_switch_during_game", True)):
            try:
                from .advanced_controls import FullscreenFocusDetector

                fg = FullscreenFocusDetector.detect()
                if fg.is_fullscreen:
                    return True, f"Fullscreen game/app active ({fg.window_title or fg.process_name})"
            except Exception:
                pass
            # Also inspect running processes for common active game launchers / engines
            try:
                game_hints = ("steam", "gamescope", "lutris", "heroic", "wine64", "proton", "cs2", "valorant", "fortnite", "apex", "overwatch")
                for proc in psutil.process_iter(["name"]):
                    nm = (proc.info.get("name") or "").lower()
                    if any(g in nm for g in game_hints) and nm not in ("steamwebhelper", "steam"):
                        return True, f"Active game process ({nm})"
            except Exception:
                pass
        return False, "No active gameplay or live stream detected"

    @staticmethod
    def build_shared_ip_bond_plan(primary_iface: str, secondary_iface: str) -> tuple[list[str], list[str], list[str]]:
        """Generates reversible Linux active-backup bond commands so Ethernet+Wi-Fi or 2x Wi-Fi share one IP."""
        safe_re = re.compile(r"^[A-Za-z0-9_.:@-]{1,32}$")
        p_if = (primary_iface or "").strip()
        s_if = (secondary_iface or "").strip()
        if not (safe_re.match(p_if) and safe_re.match(s_if)) or p_if == s_if:
            return [], [], []
        bash_cmds = [
            f"sudo nmcli con add type bond ifname astra-bond0 con-name astra-bond0 bond.options 'mode=active-backup,miimon=100,primary={p_if}'",
            f"sudo nmcli con add type bond-slave ifname {p_if} master astra-bond0 con-name astra-bond-p1",
            f"sudo nmcli con add type bond-slave ifname {s_if} master astra-bond0 con-name astra-bond-p2",
            "sudo nmcli con up astra-bond-p1 && sudo nmcli con up astra-bond-p2 && sudo nmcli con up astra-bond0",
        ]
        fish_cmds = [
            f"sudo nmcli con add type bond ifname astra-bond0 con-name astra-bond0 bond.options 'mode=active-backup,miimon=100,primary={p_if}'",
            f"sudo nmcli con add type bond-slave ifname {p_if} master astra-bond0 con-name astra-bond-p1",
            f"sudo nmcli con add type bond-slave ifname {s_if} master astra-bond0 con-name astra-bond-p2",
            "sudo nmcli con up astra-bond-p1; and sudo nmcli con up astra-bond-p2; and sudo nmcli con up astra-bond0",
        ]
        teardown = [
            "sudo nmcli con down astra-bond0; sudo nmcli con delete astra-bond-p1 astra-bond-p2 astra-bond0"
        ]
        return bash_cmds, fish_cmds, teardown

    def _probe_rtt(self, iface: str, config: AppConfig) -> float:
        targets = list(getattr(config, "failover_ping_targets", ["1.1.1.1", "8.8.8.8"])) or ["1.1.1.1"]
        max_lat = float(getattr(config, "dual_link_max_latency_spike_ms", 120.0))
        return float(self.failover.probe_interface(iface, targets, timeout_sec=1.5, max_latency_ms=max_lat).rtt_ms)

    def _save_state(self, plan: DualLinkPlan) -> None:
        try:
            self.cfg_mgr.ensure_directories()
            payload = {
                "mode": plan.mode,
                "gameplay_protected": plan.gameplay_protected,
                "can_hold_two_channels": plan.can_hold_two_channels,
                "primary": asdict(plan.primary) if plan.primary else None,
                "secondary": asdict(plan.secondary) if plan.secondary else None,
                "summary": plan.summary,
                "updated_at": plan.updated_at,
            }
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception:
            pass

    def plan_dual_link(
        self,
        config: AppConfig,
        *,
        interfaces_override: list[NetworkInterfaceInfo] | None = None,
        aps_override: list[WifiApObservation] | None = None,
        mlo_links_override: list[dict[str, Any]] | None = None,
        probe_latency: bool = False,
        remote_stream_active: bool | None = None,
        fullscreen_active: bool | None = None,
    ) -> DualLinkPlan:
        """Inspects Ethernet + Wi-Fi radios and constructs a zero-interruption Dual-Link Hold plan."""
        ifaces = interfaces_override if interfaces_override is not None else self.failover.discover_interfaces()
        eths = [i for i in ifaces if self._is_ethernet_name(i.name, i.kind) and i.is_up]
        if not eths:
            eths = [i for i in ifaces if self._is_ethernet_name(i.name, i.kind)]
        eths.sort(key=lambda x: (not x.is_up, -(x.speed_mbps or 0), x.name))

        wifis = self._detect_wifi_radios_fallback(ifaces)
        wifis.sort(key=lambda x: (not x.is_up, x.name))

        prefer_eth = bool(getattr(config, "dual_link_prefer_ethernet", True))
        prefer_5ghz = bool(getattr(config, "wifi_prefer_5ghz", True))
        if aps_override is not None:
            aps = aps_override
        elif wifis:
            aps, _ = self.wifi_opt.scan_wifi_environment(rescan=False)
        else:
            aps = []
        rec_chans = self.pick_two_cleanest_non_overlapping_channels(aps, prefer_5ghz=prefer_5ghz)
        cur_ap = next((a for a in aps if a.in_use), None)

        gameplay_on, gameplay_why = self.detect_gameplay_or_stream(
            config,
            remote_stream_active=remote_stream_active,
            fullscreen_active=fullscreen_active,
        )

        # Check Wi-Fi 7 MLO on primary wireless adapter
        mlo_links = mlo_links_override if mlo_links_override is not None else (
            self.detect_wifi7_mlo_links(wifis[0].name) if wifis else []
        )

        notes: list[str] = []
        primary: DualLinkSlot | None = None
        secondary: DualLinkSlot | None = None
        mode = "single_radio_guarded"
        can_hold_two = False

        eth_up = next((e for e in eths if e.is_up), None)
        if prefer_eth and eth_up is not None:
            rtt_e = self._probe_rtt(eth_up.name, config) if probe_latency else 0.0
            primary = DualLinkSlot(
                role="primary",
                iface=eth_up.name,
                kind="ethernet",
                is_up=True,
                speed_mbps=eth_up.speed_mbps,
                rtt_ms=rtt_e,
                held_ready=True,
                note=f"Wired Ethernet primary ({eth_up.speed_mbps or 1000} Mbps, lowest jitter)",
            )
            if wifis:
                w0 = wifis[0]
                ch_band, ch_num, ch_score = rec_chans[0]
                rtt_w = self._probe_rtt(w0.name, config) if (probe_latency and w0.is_up) else 0.0
                secondary = DualLinkSlot(
                    role="secondary",
                    iface=w0.name,
                    kind="wifi",
                    is_up=w0.is_up,
                    ssid=cur_ap.ssid if cur_ap else "",
                    bssid=cur_ap.bssid if cur_ap else "",
                    band=cur_ap.band if cur_ap else ch_band,
                    channel=cur_ap.channel if cur_ap else ch_num,
                    freq_mhz=cur_ap.freq_mhz if cur_ap else 0,
                    signal_pct=cur_ap.signal_pct if cur_ap else 0,
                    rtt_ms=rtt_w,
                    held_ready=bool(w0.is_up),
                    note=f"Hot-standby Wi-Fi holding cleanest {ch_band} ch {ch_num} (interference {ch_score:.0f})",
                )
                mode = "ethernet_plus_wifi"
                can_hold_two = True
                notes.append(
                    f"Ethernet ({eth_up.name}) carries live gameplay at minimum jitter while {w0.name} holds "
                    f"{ch_band} Ch {ch_num} hot-standby for instant make-before-break backup."
                )
                if len(wifis) >= 2:
                    notes.append(
                        f"Bonus 2nd Wi-Fi radio ({wifis[1].name}) detected — can hold {rec_chans[1][0]} Ch {rec_chans[1][1]} as tertiary backup."
                    )
            else:
                mode = "ethernet_only"
                notes.append(f"Wired Ethernet ({eth_up.name}) active; no Wi-Fi radio detected.")

        elif len(wifis) >= 2:
            mode = "dual_wifi_channels"
            can_hold_two = True
            w0, w1 = wifis[0], wifis[1]
            c0_band, c0_ch, c0_sc = rec_chans[0]
            c1_band, c1_ch, c1_sc = rec_chans[1]
            rtt0 = self._probe_rtt(w0.name, config) if (probe_latency and w0.is_up) else 0.0
            rtt1 = self._probe_rtt(w1.name, config) if (probe_latency and w1.is_up) else 0.0
            primary = DualLinkSlot(
                role="primary",
                iface=w0.name,
                kind="wifi",
                is_up=w0.is_up,
                ssid=cur_ap.ssid if cur_ap else "",
                bssid=cur_ap.bssid if cur_ap else "",
                band=cur_ap.band if cur_ap else c0_band,
                channel=cur_ap.channel if cur_ap else c0_ch,
                signal_pct=cur_ap.signal_pct if cur_ap else 0,
                rtt_ms=rtt0,
                held_ready=bool(w0.is_up),
                note=f"Primary Wi-Fi radio on {c0_band} Ch {c0_ch} (interference {c0_sc:.0f})",
            )
            secondary = DualLinkSlot(
                role="secondary",
                iface=w1.name,
                kind="wifi",
                is_up=w1.is_up,
                band=c1_band,
                channel=c1_ch,
                rtt_ms=rtt1,
                held_ready=bool(w1.is_up),
                note=f"Secondary Wi-Fi radio holding orthogonal {c1_band} Ch {c1_ch} (interference {c1_sc:.0f})",
            )
            notes.append(
                f"Dual Wi-Fi radios detected ({w0.name} + {w1.name}): holding two non-overlapping channels "
                f"({c0_band} Ch {c0_ch} & {c1_band} Ch {c1_ch}) simultaneously."
            )

        elif len(mlo_links) >= 2 and wifis:
            mode = "wifi7_mlo"
            can_hold_two = True
            w0 = wifis[0]
            l0, l1 = mlo_links[0], mlo_links[1]
            rtt0 = self._probe_rtt(w0.name, config) if (probe_latency and w0.is_up) else 0.0
            primary = DualLinkSlot(
                role="primary",
                iface=w0.name,
                kind="wifi7_mlo",
                is_up=w0.is_up,
                ssid=cur_ap.ssid if cur_ap else "",
                band=l0["band"],
                channel=l0["channel"],
                freq_mhz=l0["freq_mhz"],
                rtt_ms=rtt0,
                held_ready=True,
                note=f"Wi-Fi 7 MLO Link 0: {l0['band']} Ch {l0['channel']} ({l0['freq_mhz']} MHz)",
            )
            secondary = DualLinkSlot(
                role="secondary",
                iface=w0.name,
                kind="wifi7_mlo",
                is_up=w0.is_up,
                ssid=cur_ap.ssid if cur_ap else "",
                band=l1["band"],
                channel=l1["channel"],
                freq_mhz=l1["freq_mhz"],
                rtt_ms=rtt0,
                held_ready=True,
                note=f"Wi-Fi 7 MLO Link 1: {l1['band']} Ch {l1['channel']} ({l1['freq_mhz']} MHz)",
            )
            notes.append(
                f"Wi-Fi 7 MLO active on {w0.name}: hardware holds {l0['band']} Ch {l0['channel']} + "
                f"{l1['band']} Ch {l1['channel']} simultaneously under one IP/MAC with zero switch interruption."
            )

        elif wifis:
            w0 = wifis[0]
            ch_band, ch_num, ch_score = rec_chans[0]
            rtt0 = self._probe_rtt(w0.name, config) if (probe_latency and w0.is_up) else 0.0
            primary = DualLinkSlot(
                role="primary",
                iface=w0.name,
                kind="wifi",
                is_up=w0.is_up,
                ssid=cur_ap.ssid if cur_ap else "",
                bssid=cur_ap.bssid if cur_ap else "",
                band=cur_ap.band if cur_ap else ch_band,
                channel=cur_ap.channel if cur_ap else ch_num,
                signal_pct=cur_ap.signal_pct if cur_ap else 0,
                rtt_ms=rtt0,
                held_ready=bool(w0.is_up),
                note=f"Single radio active ({cur_ap.band if cur_ap else ch_band} Ch {cur_ap.channel if cur_ap else ch_num})",
            )
            notes.append(
                f"Only 1 Wi-Fi radio ({w0.name}) and no active Ethernet detected: a single radio can tune 1 channel at a time. "
                f"Plug in Ethernet or a 2nd USB Wi-Fi adapter to hold 2 links simultaneously; Gameplay Guard will defer switches until idle."
            )
        else:
            notes.append("No active Ethernet or Wi-Fi adapters detected.")

        bash_b, fish_b, td_b = (
            self.build_shared_ip_bond_plan(primary.iface, secondary.iface)
            if (primary and secondary and primary.iface != secondary.iface)
            else ([], [], [])
        )
        summary = (
            f"Dual-Link [{mode}]: Primary={primary.iface if primary else 'none'}"
            + (f" | Backup={secondary.iface} ({secondary.band} Ch {secondary.channel})" if secondary else "")
        )
        plan = DualLinkPlan(
            ok=primary is not None,
            mode=mode,
            gameplay_protected=gameplay_on,
            gameplay_reason=gameplay_why,
            can_hold_two_channels=can_hold_two,
            primary=primary,
            secondary=secondary,
            mlo_links=mlo_links,
            recommended_wifi_channels=rec_chans,
            summary=summary,
            notes=notes,
            bond_commands_bash=bash_b,
            bond_commands_fish=fish_b,
            bond_teardown_commands=td_b,
        )
        self._save_state(plan)
        return plan

    def switch_make_before_break(
        self,
        config: AppConfig,
        *,
        dry_run: bool = True,
        force: bool = False,
        plan_override: DualLinkPlan | None = None,
        primary_healthy_override: bool | None = None,
        secondary_healthy_override: bool | None = None,
    ) -> DualLinkPlan:
        """Executes a Make-Before-Break metric swap ONLY when safe (never disrupts healthy gameplay)."""
        plan = plan_override or self.plan_dual_link(config, probe_latency=True)
        if not plan.primary or not plan.secondary:
            plan.notes.append("Make-Before-Break requires two distinct links (Ethernet + Wi-Fi or 2 Wi-Fi radios).")
            return plan

        if plan.primary.iface == plan.secondary.iface:
            plan.notes.append("Hardware Wi-Fi 7 MLO already switches bands transparently in silicon; no OS route swap needed.")
            return plan

        prim_ok = (
            primary_healthy_override
            if primary_healthy_override is not None
            else (plan.primary.is_up and (plan.primary.rtt_ms <= float(getattr(config, "dual_link_max_latency_spike_ms", 120.0))))
        )
        sec_ok = secondary_healthy_override if secondary_healthy_override is not None else bool(plan.secondary.is_up and plan.secondary.held_ready)

        defer_game = bool(getattr(config, "dual_link_defer_switch_during_game", True))
        if plan.gameplay_protected and defer_game and prim_ok and not force:
            plan.deferred_until_idle = True
            plan.switched = False
            plan.notes.append(
                f"Gameplay Guard deferred route swap ({plan.gameplay_reason}) because primary '{plan.primary.iface}' is healthy. "
                f"Secondary '{plan.secondary.iface}' stays held warm in standby."
            )
            self._save_state(plan)
            return plan

        if not sec_ok:
            plan.switched = False
            plan.notes.append(
                f"Secondary link '{plan.secondary.iface}' is not held ready yet; keeping '{plan.primary.iface}' active."
            )
            self._save_state(plan)
            return plan

        # Configure NetworkFailoverEngine primary/backup to match & flip route metrics cleanly without tearing down primary
        config.failover_primary_interface = plan.primary.iface
        config.failover_backup_interface = plan.secondary.iface
        config.dual_link_enabled = True
        if dry_run:
            plan.switched = False
            plan.notes.append(
                f"DRY-RUN Make-Before-Break: Would raise metric priority on '{plan.secondary.iface}' while keeping '{plan.primary.iface}' warm."
            )
        else:
            ok_sw, msg_sw = self.failover.apply_seamless_route_order(plan.secondary.iface, plan.primary.iface)
            plan.switched = bool(ok_sw)
            plan.notes.append(f"Make-Before-Break: {msg_sw}")
            if self.journal:
                self.journal.log_event(
                    "DualLinkOptimizer",
                    "switch_make_before_break",
                    f"Prioritized {plan.secondary.iface} while keeping {plan.primary.iface} connected",
                    "Zero-drop dual-link failover / optimization",
                    outcome=("ok" if ok_sw else "warning"),
                    details=msg_sw,
                )
        self._save_state(plan)
        return plan
