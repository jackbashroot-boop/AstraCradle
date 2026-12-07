"""Read-only Linux Ethernet, Sinkhole DNS Loop, NetworkManager & Gateway Diagnostics + 1-Click Approved Fixer.

This module inspects local Linux state to detect why a wired Ethernet interface
on CachyOS/Linux shuts off, disconnects in NetworkManager, loses route priority
to Wi-Fi, or suffers a self-referential DNS loop (such as DHCP pointing a PC's
Ethernet interface at its own LAN IP for Pi-hole/AstraShield DNS).

When issues are found, it builds a structured alert explaining whether the fault
is a local DNS loop, a disconnected/fragile NetworkManager profile, a demoted
route metric, NIC EEE/power-saving carrier flapping, or a downstream gateway
outage, and prepares a 1-click remediation plan that executes ONLY after
explicit user approval (`user_approved=True`).

Safety boundaries:
- Strictly read-only during scanning/diagnosis; never mutates state without `user_approved=True`.
- Never uses `shell=True`; all remediation commands are strict argv lists.
- Does not contact, authenticate to, or modify any router (such as TP-Link Archer AX55).
- Does not collect router credentials or claim router identity/WAN verification.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import errno
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
from typing import Any, Callable


_SAFE_IFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,32}$")
_SAFE_UUID_OR_NAME_RE = re.compile(r"^[A-Za-z0-9_.:@ -]{1,128}$")
_IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_VIRTUAL_PREFIXES = (
    "lo",
    "docker",
    "veth",
    "br-",
    "virbr",
    "tailscale",
    "tun",
    "tap",
    "wg",
    "vmnet",
    "vboxnet",
    "astra",
    "flannel",
    "cni",
)
_WIFI_PREFIXES = ("wl", "wlan", "wifi", "ath", "ra")
_EEE_SENSITIVE_DRIVERS = frozenset({"r8169", "r8125", "r8152", "igc", "e1000e", "igb", "tg3"})


@dataclass(frozen=True)
class DefaultRouteEntry:
    iface: str
    gateway_ip: str
    metric: int
    flags: int
    is_wifi: bool


@dataclass(frozen=True)
class DnsSinkholeObservation:
    iface: str
    iface_ipv4: str
    configured_dns_servers: list[str] = field(default_factory=list)
    ignore_auto_dns: bool = False
    local_port53_listeners: list[str] = field(default_factory=list)
    loop_state: str = "healthy"  # healthy | dead_self_loop | transient_ip_self_loop | missing_fallback_dns
    detail: str = ""


@dataclass(frozen=True)
class DownstreamReachabilityObservation:
    iface: str
    gateway_ip: str
    gateway_ping_ok: bool | None = None
    upstream_ping_ok: bool | None = None
    dns_resolve_ok: bool | None = None
    state: str = "not_probed"  # not_probed | healthy | downstream_gateway_unreachable | upstream_wan_unreachable | dns_resolution_stalled
    detail: str = ""


@dataclass(frozen=True)
class NmWiredProfileObservation:
    uuid: str
    name: str
    bound_iface: str
    active_device: str
    autoconnect: bool = True
    autoconnect_retries: int = -1  # -1 is NM default (4 retries); 0 is infinite
    ipv4_route_metric: int = -1
    ipv4_dhcp_timeout: int = 0
    ipv6_may_fail: bool = True
    eee_enabled: bool | None = None


@dataclass(frozen=True)
class EthernetInterfaceReport:
    iface: str
    operstate: str
    carrier: int | None
    carrier_changes: int
    carrier_up_count: int
    carrier_down_count: int
    speed_mbps: int | None
    duplex: str
    driver: str
    power_control: str
    runtime_status: str
    rx_errors: int
    tx_errors: int
    rx_crc_errors: int
    default_route_metric: int | None
    default_gateway_ip: str


@dataclass(frozen=True)
class OneClickFixAction:
    issue_id: str
    severity: str  # critical | warning | info
    target: str
    title: str
    explanation: str
    requires_root: bool = False
    argv_commands: list[list[str]] = field(default_factory=list)


@dataclass(frozen=True)
class EthernetDiagnosisResult:
    status: str
    summary: str
    needs_user_attention: bool = False
    prompt_title: str = ""
    prompt_message: str = ""
    interfaces: list[EthernetInterfaceReport] = field(default_factory=list)
    default_routes: list[DefaultRouteEntry] = field(default_factory=list)
    dns_observations: list[DnsSinkholeObservation] = field(default_factory=list)
    downstream_observations: list[DownstreamReachabilityObservation] = field(default_factory=list)
    nm_profiles: list[NmWiredProfileObservation] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    one_click_actions: list[OneClickFixAction] = field(default_factory=list)
    recommended_commands: list[str] = field(default_factory=list)
    scope_note: str = (
        "Local Linux NIC, NetworkManager, DNS, and routing table inspection only. "
        "Does not log into, query, or modify router settings, and does not verify router identity or WAN health."
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read_no_follow_text(path: Path, max_bytes: int = 256) -> str | None:
    """Reads a small sysfs/procfs regular file without following a final symlink."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ELOOP, errno.EACCES, errno.EPERM, errno.EINVAL, errno.ENXIO):
            return None
        return None
    try:
        raw = os.read(fd, max_bytes + 1)
    except OSError:
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    if len(raw) > max_bytes:
        return None
    return raw.decode("utf-8", errors="replace").strip()


def _read_int(path: Path, default: int | None = None) -> int | None:
    txt = _read_no_follow_text(path)
    if txt is None or txt == "":
        return default
    try:
        return int(txt, 10)
    except ValueError:
        return default


def _read_driver_name(iface_dir: Path) -> str:
    driver_link = iface_dir / "device" / "driver"
    try:
        target = os.readlink(driver_link)
    except OSError:
        return "unknown"
    name = Path(target).name.strip()
    return name if name else "unknown"


def _is_wireless_dir(iface_dir: Path) -> bool:
    name = iface_dir.name.lower()
    if name.startswith(_WIFI_PREFIXES):
        return True
    return (iface_dir / "wireless").exists() or (iface_dir / "phy80211").exists()


def _is_candidate_ethernet_dir(iface_dir: Path) -> bool:
    name = iface_dir.name
    low = name.lower()
    if not _SAFE_IFACE_RE.match(name):
        return False
    if low == "lo" or low.startswith(_VIRTUAL_PREFIXES):
        return False
    if _is_wireless_dir(iface_dir):
        return False
    arp_type = _read_int(iface_dir / "type")
    if arp_type is not None and arp_type != 1:
        return False
    if (iface_dir / "bridge").exists() or (iface_dir / "tun_flags").exists():
        return False
    if not (iface_dir / "device").exists():
        if not low.startswith(("eth", "enp", "eno", "ens", "enx", "em")):
            return False
    return True


def parse_default_routes(
    proc_net_route: Path = Path("/proc/net/route"),
    sys_class_net: Path = Path("/sys/class/net"),
) -> list[DefaultRouteEntry]:
    """Parses active IPv4 default routes (`Destination == 00000000`) ordered by metric."""
    txt = _read_no_follow_text(proc_net_route, max_bytes=32768)
    if not txt:
        return []
    entries: list[DefaultRouteEntry] = []
    for line in txt.splitlines()[1:]:
        cols = line.split()
        if len(cols) < 8:
            continue
        iface, dest_hex, gw_hex, flags_hex = cols[0], cols[1], cols[2], cols[3]
        metric_str, mask_hex = cols[6], cols[7]
        if not _SAFE_IFACE_RE.match(iface):
            continue
        if dest_hex != "00000000" or mask_hex != "00000000":
            continue
        try:
            flags = int(flags_hex, 16)
            if (flags & 0x1) == 0:
                continue
            metric = int(metric_str, 10)
            gw_int = int(gw_hex, 16)
            gw_ip = socket.inet_ntoa(struct.pack("<I", gw_int))
        except (ValueError, OSError, struct.error):
            continue
        iface_dir = sys_class_net / iface
        is_wifi = _is_wireless_dir(iface_dir) if iface_dir.exists() else iface.lower().startswith(_WIFI_PREFIXES)
        entries.append(
            DefaultRouteEntry(
                iface=iface,
                gateway_ip=gw_ip,
                metric=metric,
                flags=flags,
                is_wifi=is_wifi,
            )
        )
    entries.sort(key=lambda r: (r.metric, r.iface))
    return entries


def parse_proc_net_port53_listeners(
    proc_net_udp: Path = Path("/proc/net/udp"),
    proc_net_tcp: Path = Path("/proc/net/tcp"),
) -> list[str]:
    """Reads /proc/net/{udp,tcp} without root to detect local IPv4 port 53 (0x0035) listeners."""
    listeners: list[str] = []
    seen: set[str] = set()
    for proto_lbl, path in (("udp", proc_net_udp), ("tcp", proc_net_tcp)):
        txt = _read_no_follow_text(path, max_bytes=65536)
        if not txt:
            continue
        for line in txt.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 4:
                continue
            local_addr = cols[1]
            st_hex = cols[3]
            if ":" not in local_addr:
                continue
            ip_hex, port_hex = local_addr.split(":", 1)
            try:
                port = int(port_hex, 16)
                if port != 53:
                    continue
                # For TCP, 0A is TCP_LISTEN; for UDP, 07 is unconnected bound socket
                if proto_lbl == "tcp" and st_hex.upper() != "0A":
                    continue
                ip_int = int(ip_hex, 16)
                ip_str = socket.inet_ntoa(struct.pack("<I", ip_int))
            except (ValueError, OSError, struct.error):
                continue
            entry = f"{ip_str}:53 ({proto_lbl})"
            if entry not in seen:
                seen.add(entry)
                listeners.append(entry)
    return listeners



def inspect_ethernet_interfaces(
    sys_class_net: Path = Path("/sys/class/net"),
    proc_net_route: Path = Path("/proc/net/route"),
) -> tuple[list[EthernetInterfaceReport], list[DefaultRouteEntry]]:
    """Inspects local Ethernet interfaces and default route metrics without side effects."""
    routes = parse_default_routes(proc_net_route=proc_net_route, sys_class_net=sys_class_net)
    best_route_by_iface: dict[str, DefaultRouteEntry] = {}
    for rt in routes:
        if rt.iface not in best_route_by_iface:
            best_route_by_iface[rt.iface] = rt

    reports: list[EthernetInterfaceReport] = []
    if not sys_class_net.is_dir():
        return reports, routes

    try:
        children = sorted(sys_class_net.iterdir(), key=lambda p: p.name)
    except OSError:
        return reports, routes

    for iface_dir in children:
        if not _is_candidate_ethernet_dir(iface_dir):
            continue
        iface = iface_dir.name
        operstate = (_read_no_follow_text(iface_dir / "operstate") or "unknown").lower()
        carrier = _read_int(iface_dir / "carrier", default=None)
        carrier_changes = _read_int(iface_dir / "carrier_changes", default=0) or 0
        carrier_up = _read_int(iface_dir / "carrier_up_count", default=0) or 0
        carrier_down = _read_int(iface_dir / "carrier_down_count", default=0) or 0
        speed_raw = _read_int(iface_dir / "speed", default=None)
        speed_mbps = speed_raw if (speed_raw is not None and speed_raw > 0) else None
        duplex = (_read_no_follow_text(iface_dir / "duplex") or "unknown").lower()
        driver = _read_driver_name(iface_dir)
        power_control = (_read_no_follow_text(iface_dir / "device" / "power" / "control") or "unknown").lower()
        runtime_status = (_read_no_follow_text(iface_dir / "device" / "power" / "runtime_status") or "unknown").lower()
        stats_dir = iface_dir / "statistics"
        rx_errors = _read_int(stats_dir / "rx_errors", default=0) or 0
        tx_errors = _read_int(stats_dir / "tx_errors", default=0) or 0
        rx_crc_errors = _read_int(stats_dir / "rx_crc_errors", default=0) or 0
        rt = best_route_by_iface.get(iface)
        reports.append(
            EthernetInterfaceReport(
                iface=iface,
                operstate=operstate,
                carrier=carrier,
                carrier_changes=carrier_changes,
                carrier_up_count=carrier_up,
                carrier_down_count=carrier_down,
                speed_mbps=speed_mbps,
                duplex=duplex,
                driver=driver,
                power_control=power_control,
                runtime_status=runtime_status,
                rx_errors=rx_errors,
                tx_errors=tx_errors,
                rx_crc_errors=rx_crc_errors,
                default_route_metric=(rt.metric if rt is not None else None),
                default_gateway_ip=(rt.gateway_ip if rt is not None else ""),
            )
        )
    return reports, routes


def evaluate_dns_sinkhole_loop(
    iface: str,
    iface_ipv4: str,
    configured_dns_servers: list[str],
    *,
    ignore_auto_dns: bool = False,
    local_port53_listeners: list[str] | None = None,
) -> DnsSinkholeObservation:
    """Evaluates whether an Ethernet interface has a self-referential DNS loop or missing fallback DNS.

    Matches the exact scenario observed on ZuladanCachy (`enp8s0` IP `192.168.0.193`
    receiving `192.168.0.193, 1.1.1.1` from DHCP while `pihole-FTL` listens on
    `127.0.0.1:53` and `192.168.0.193:53`).
    """
    listeners = list(local_port53_listeners or [])
    clean_dns = [d.strip() for d in configured_dns_servers if d and d.strip()]
    ip_clean = (iface_ipv4 or "").strip()

    has_loopback_listener = any("127.0.0.1:53" in l or "0.0.0.0:53" in l for l in listeners)
    has_iface_listener = bool(ip_clean) and any(f"{ip_clean}:53" in l or "0.0.0.0:53" in l for l in listeners)
    external_fallbacks = [d for d in clean_dns if d not in (ip_clean, "127.0.0.1", "::1", "0.0.0.0")]

    if ip_clean and ip_clean in clean_dns:
        if not has_iface_listener and not has_loopback_listener:
            return DnsSinkholeObservation(
                iface=iface,
                iface_ipv4=ip_clean,
                configured_dns_servers=clean_dns,
                ignore_auto_dns=ignore_auto_dns,
                local_port53_listeners=listeners,
                loop_state="dead_self_loop",
                detail=(
                    f"{iface} DNS points to this PC's own IP ({ip_clean}), but no local DNS sinkhole "
                    f"is listening on {ip_clean}:53 or 127.0.0.1:53. DNS queries over {iface} will fail or stall."
                ),
            )
        return DnsSinkholeObservation(
            iface=iface,
            iface_ipv4=ip_clean,
            configured_dns_servers=clean_dns,
            ignore_auto_dns=ignore_auto_dns,
            local_port53_listeners=listeners,
            loop_state="transient_ip_self_loop",
            detail=(
                f"{iface} DNS points to its own transient LAN IP ({ip_clean}) via DHCP/sinkhole config. "
                f"When {iface} renegotiates or bounces, {ip_clean} briefly unbinds and breaks local DNS resolution; "
                f"use 127.0.0.1 (local sinkhole) + 1.1.1.1 (failover) with ignore-auto-dns=yes instead."
            ),
        )

    if "127.0.0.1" in clean_dns and not external_fallbacks:
        return DnsSinkholeObservation(
            iface=iface,
            iface_ipv4=ip_clean,
            configured_dns_servers=clean_dns,
            ignore_auto_dns=ignore_auto_dns,
            local_port53_listeners=listeners,
            loop_state="missing_fallback_dns",
            detail=(
                f"{iface} uses 127.0.0.1 for local sinkhole DNS without an external fallback server (e.g. 1.1.1.1). "
                f"If pihole-FTL/sinkhole restarts, {iface} will lose DNS resolution."
            ),
        )

    return DnsSinkholeObservation(
        iface=iface,
        iface_ipv4=ip_clean,
        configured_dns_servers=clean_dns,
        ignore_auto_dns=ignore_auto_dns,
        local_port53_listeners=listeners,
        loop_state="healthy",
        detail=f"{iface} DNS configuration ({', '.join(clean_dns) or 'auto'}) has no self-loop.",
    )


def evaluate_downstream_and_upstream_health(
    iface: str,
    gateway_ip: str,
    *,
    gateway_ping_ok: bool | None,
    upstream_ping_ok: bool | None,
    dns_resolve_ok: bool | None = None,
) -> DownstreamReachabilityObservation:
    """Classifies whether an Ethernet connectivity issue is at the LAN gateway, upstream WAN, or DNS layer.

    Note: ICMP non-response from a gateway or upstream host does not by itself prove
    router hardware failure or identify a specific router model.
    """
    gw = (gateway_ip or "").strip()
    if gateway_ping_ok is None and upstream_ping_ok is None and dns_resolve_ok is None:
        return DownstreamReachabilityObservation(iface=iface, gateway_ip=gw, state="not_probed")

    if gateway_ping_ok is False and (upstream_ping_ok is False or upstream_ping_ok is None):
        return DownstreamReachabilityObservation(
            iface=iface,
            gateway_ip=gw,
            gateway_ping_ok=gateway_ping_ok,
            upstream_ping_ok=upstream_ping_ok,
            dns_resolve_ok=dns_resolve_ok,
            state="downstream_gateway_unreachable",
            detail=(
                f"Downstream LAN / Gateway check on {iface}: physical link is UP, but gateway {gw or 'default'} "
                f"did not answer ICMP (the router/switch may be rebooting, renegotiating DHCP, or blocking ping)."
            ),
        )

    if gateway_ping_ok is True and upstream_ping_ok is False:
        return DownstreamReachabilityObservation(
            iface=iface,
            gateway_ip=gw,
            gateway_ping_ok=True,
            upstream_ping_ok=False,
            dns_resolve_ok=dns_resolve_ok,
            state="upstream_wan_unreachable",
            detail=(
                f"Downstream WAN / ISP notice on {iface}: local LAN gateway {gw} answered on {iface}, "
                f"but upstream check (1.1.1.1) did not respond. Your PC's wired link to the router is working; "
                f"the outage or block is upstream of the local LAN."
            ),
        )

    if gateway_ping_ok is True and upstream_ping_ok is True and dns_resolve_ok is False:
        return DownstreamReachabilityObservation(
            iface=iface,
            gateway_ip=gw,
            gateway_ping_ok=True,
            upstream_ping_ok=True,
            dns_resolve_ok=False,
            state="dns_resolution_stalled",
            detail=(
                f"DNS resolution stalled on {iface}: IP routing to gateway {gw} and upstream 1.1.1.1 works, "
                f"but DNS lookup failed (check local sinkhole / self-loop DNS settings)."
            ),
        )

    return DownstreamReachabilityObservation(
        iface=iface,
        gateway_ip=gw,
        gateway_ping_ok=gateway_ping_ok,
        upstream_ping_ok=upstream_ping_ok,
        dns_resolve_ok=dns_resolve_ok,
        state="healthy",
        detail=f"Gateway {gw} and upstream reachability over {iface} succeeded.",
    )


def diagnose_ethernet_issue(
    sys_class_net: Path = Path("/sys/class/net"),
    proc_net_route: Path = Path("/proc/net/route"),
    *,
    dns_observations: list[DnsSinkholeObservation] | None = None,
    downstream_observations: list[DownstreamReachabilityObservation] | None = None,
    nm_profiles: list[NmWiredProfileObservation] | None = None,
) -> EthernetDiagnosisResult:
    """Analyzes local Ethernet sysfs, routing, DNS sinkhole loop, downstream reachability, and NM profile state."""
    ifaces, routes = inspect_ethernet_interfaces(
        sys_class_net=sys_class_net,
        proc_net_route=proc_net_route,
    )
    dns_obs_list = list(dns_observations or [])
    down_obs_list = list(downstream_observations or [])
    nm_prof_list = list(nm_profiles or [])

    if not ifaces:
        return EthernetDiagnosisResult(
            status="no_ethernet_interface",
            summary="No wired Ethernet interface was detected under /sys/class/net.",
            needs_user_attention=True,
            prompt_title="No Wired Ethernet Adapter Detected",
            prompt_message="Astra did not find a wired Ethernet interface in /sys/class/net.",
            interfaces=[],
            default_routes=routes,
            dns_observations=dns_obs_list,
            nm_profiles=nm_prof_list,
            findings=[
                "No wired Ethernet netdev was found. If the motherboard or USB NIC disappeared completely, "
                "check `lspci -nnk | grep -A3 -i net` and `journalctl -k -b | grep -iE 'r8169|r8125|igc|e1000e|eth|enp'`."
            ],
            recommended_commands=[
                "lspci -nnk | grep -A3 -i net",
                "journalctl -k -b --no-pager | grep -iE 'r8169|r8125|igc|e1000e|enp|eth|link'",
            ],
        )

    findings: list[str] = []
    cmds: list[str] = []
    actions: list[OneClickFixAction] = []
    status = "ethernet_healthy"

    wifi_routes = [r for r in routes if r.is_wifi]
    best_wifi_route = min(wifi_routes, key=lambda r: r.metric) if wifi_routes else None
    nm_by_iface: dict[str, NmWiredProfileObservation] = {}
    for prof in nm_prof_list:
        target_if = prof.active_device or prof.bound_iface
        if target_if and target_if not in nm_by_iface:
            nm_by_iface[target_if] = prof

    # Prefer plugged-in (carrier=1) or previously active interfaces when multiple NICs exist (e.g. enp8s0 + unplugged eth0)
    plugged_ifaces = [e for e in ifaces if e.carrier == 1 or e.carrier_up_count > 0]

    for eth in ifaces:
        iface = eth.iface
        is_up = eth.operstate == "up" and eth.carrier == 1
        prof = nm_by_iface.get(iface) or (nm_prof_list[0] if len(nm_prof_list) == 1 and eth in plugged_ifaces else None)
        conn_id = prof.uuid if prof and prof.uuid else (prof.name if prof else "")

        # 1. Physical link UP (carrier=1), but disconnected in NetworkManager (no default route)
        if is_up and eth.default_route_metric is None:
            status = "link_up_nm_disconnected"
            wifi_note = (
                f" while Wi-Fi ({best_wifi_route.iface}, metric {best_wifi_route.metric}) carries traffic"
                if best_wifi_route is not None
                else ""
            )
            findings.append(
                f"{iface} ({eth.driver}) has physical link UP ({eth.speed_mbps or 1000} Mbps/{eth.duplex}), "
                f"but has no active IPv4 connection or default route{wifi_note}. "
                f"NetworkManager left {iface} disconnected after a carrier bounce or manual disconnect."
            )
            fix_argv: list[list[str]] = []
            if conn_id and _SAFE_UUID_OR_NAME_RE.match(conn_id):
                fix_argv.append(
                    [
                        "nmcli",
                        "connection",
                        "modify",
                        conn_id,
                        "connection.interface-name",
                        iface,
                        "connection.autoconnect",
                        "yes",
                        "connection.autoconnect-retries",
                        "0",
                        "ipv4.route-metric",
                        "100",
                        "ipv4.dhcp-timeout",
                        "30",
                        "ipv6.may-fail",
                        "yes",
                    ]
                )
                fix_argv.append(["nmcli", "connection", "up", conn_id])
            else:
                fix_argv.append(["nmcli", "device", "set", iface, "managed", "yes"])
                fix_argv.append(["nmcli", "device", "connect", iface])
            actions.append(
                OneClickFixAction(
                    issue_id="link_up_nm_disconnected",
                    severity="critical",
                    target=iface,
                    title=f"Reconnect {iface} & Lock Infinite Autoconnect Retries",
                    explanation=(
                        f"{iface} has a live physical link ({eth.speed_mbps or 1000} Mbps), but NetworkManager is not "
                        f"activating it. This 1-click fix pins the wired profile to {iface}, sets autoconnect-retries=0 "
                        f"so router reboots never leave it dead, sets route-metric=100, and brings {iface} online."
                    ),
                    requires_root=False,
                    argv_commands=fix_argv,
                )
            )
            for av in fix_argv:
                cmds.append(" ".join(av))

        # 2. Ethernet is up and routed, but demoted behind Wi-Fi in the routing table
        elif is_up and best_wifi_route is not None and eth.default_route_metric is not None:
            if eth.default_route_metric > best_wifi_route.metric:
                status = "route_metric_demoted"
                astra_hint = (
                    " (matches AstraCradle 0.13.1 Failover / Make-Before-Break metric override 600 vs 50)"
                    if (eth.default_route_metric == 600 and best_wifi_route.metric == 50)
                    else ""
                )
                findings.append(
                    f"{iface} ({eth.driver}) is physically UP, but its default route metric ({eth.default_route_metric}) "
                    f"is worse than Wi-Fi {best_wifi_route.iface} (metric {best_wifi_route.metric}){astra_hint}, "
                    f"so Linux routes traffic over Wi-Fi instead of Ethernet."
                )
                fix_argv = build_nmcli_metric_restore_argv(
                    conn_id or f"Wired connection 1",
                    None,
                    iface,
                )
                actions.append(
                    OneClickFixAction(
                        issue_id="route_metric_demoted",
                        severity="warning",
                        target=iface,
                        title=f"Restore {iface} Primary Route Priority (Metric 100)",
                        explanation=(
                            f"Restores {iface} to route metric 100 (and infinite autoconnect retries) so wired Ethernet "
                            f"takes priority over Wi-Fi ({best_wifi_route.iface})."
                        ),
                        requires_root=False,
                        argv_commands=fix_argv,
                    )
                )
                for av in fix_argv:
                    cmds.append(" ".join(av))

        # 3. Check NM profile fragility (e.g. autoconnect-retries != 0 or unbound interface-name)
        if prof is not None and (
            prof.autoconnect_retries != 0
            or not prof.autoconnect
            or (len(ifaces) > 1 and prof.bound_iface != iface)
            or (0 < prof.ipv4_route_metric and prof.ipv4_route_metric > 100)
        ):
            if status == "ethernet_healthy":
                status = "nm_profile_fragile"
            findings.append(
                f"NetworkManager profile '{prof.name}' ({prof.uuid}) on {iface} has "
                f"autoconnect={prof.autoconnect}, autoconnect-retries={prof.autoconnect_retries} "
                f"(non-zero means NetworkManager stops reconnecting after brief router/link drops), "
                f"bound_iface='{prof.bound_iface or 'unbound'}'."
            )
            if not any(a.issue_id == "link_up_nm_disconnected" and a.target == iface for a in actions):
                target_id = prof.uuid or prof.name
                fix_argv = [
                    [
                        "nmcli",
                        "connection",
                        "modify",
                        target_id,
                        "connection.interface-name",
                        iface,
                        "connection.autoconnect",
                        "yes",
                        "connection.autoconnect-retries",
                        "0",
                        "ipv4.route-metric",
                        "100",
                        "ipv4.dhcp-timeout",
                        "30",
                        "ipv6.may-fail",
                        "yes",
                    ],
                    ["nmcli", "connection", "up", target_id],
                ]
                actions.append(
                    OneClickFixAction(
                        issue_id="nm_profile_fragile",
                        severity="warning",
                        target=iface,
                        title=f"Harden '{prof.name}' Against Router Reboots & Link Drops",
                        explanation=(
                            f"Pins '{prof.name}' to {iface} and sets connection.autoconnect-retries=0, "
                            f"ipv4.route-metric=100, ipv4.dhcp-timeout=30, and ipv6.may-fail=yes."
                        ),
                        requires_root=False,
                        argv_commands=fix_argv,
                    )
                )

        # 4. Physical link down or runtime suspended
        if not is_up:
            # Skip alerting on secondary USB NICs that have never had a cable plugged in (carrier=0, up_count=0)
            # when another wired NIC on the system is plugged in.
            if plugged_ifaces and eth not in plugged_ifaces and eth.carrier == 0 and eth.carrier_up_count == 0:
                continue
            if eth.power_control == "auto" or eth.runtime_status == "suspended":
                status = "flapping_or_power_saving"
                findings.append(
                    f"{iface} ({eth.driver}) is {eth.operstate.upper()} (carrier={eth.carrier}) while PCIe/device runtime "
                    f"power management is `{eth.power_control}` (runtime_status=`{eth.runtime_status}`). "
                    f"Kernel runtime suspend can power down the NIC PHY on CachyOS."
                )
                cmds.append(f"echo on | sudo tee /sys/class/net/{iface}/device/power/control")
                cmds.append(f"nmcli device set {iface} managed yes && nmcli device connect {iface}")
            elif eth.carrier == 0:
                if status == "ethernet_healthy":
                    status = "physical_carrier_down"
                findings.append(
                    f"{iface} ({eth.driver}) reports `carrier=0` (operstate=`{eth.operstate}`, "
                    f"carrier_changes={eth.carrier_changes}). Physical link between the PC NIC and router LAN port is down."
                )
                cmds.append(f"sudo ethtool --set-eee {iface} eee off")
                cmds.append(f"nmcli device connect {iface}")
            else:
                if status == "ethernet_healthy":
                    status = "admin_down"
                findings.append(
                    f"{iface} ({eth.driver}) is `{eth.operstate}` (carrier={eth.carrier}). "
                    f"NetworkManager may have disconnected the profile after DHCP/carrier retries."
                )
                cmds.append(f"nmcli device set {iface} managed yes && nmcli device connect {iface}")

        # 5. Frequent carrier flapping / EEE / power-control=auto on sensitive drivers (igc, r8169, etc.)
        eee_on = prof.eee_enabled is True if prof is not None else False
        if (
            eth.carrier_changes >= 4
            or eee_on
            or (eth.driver in _EEE_SENSITIVE_DRIVERS and eth.power_control == "auto")
        ):
            if status == "ethernet_healthy":
                status = "flapping_or_power_saving"
            if eth.carrier_changes >= 4:
                findings.append(
                    f"{iface} ({eth.driver}) has {eth.carrier_changes} link carrier transitions "
                    f"(up={eth.carrier_up_count}, down={eth.carrier_down_count}) since boot — indicating physical link drops, "
                    f"downstream router port resets, or Energy Efficient Ethernet (EEE/802.3az) renegotiation."
                )
            if eth.driver in _EEE_SENSITIVE_DRIVERS and eth.power_control == "auto":
                findings.append(
                    f"{iface} uses kernel driver `{eth.driver}` with `power/control=auto`. On CachyOS/Linux 6.x, "
                    f"`{eth.driver}` PCIe runtime PM and EEE can cause the NIC to drop link under idle or mixed load."
                )
            eee_cmd = f"sudo ethtool --set-eee {iface} eee off"
            pm_cmd = f"echo on | sudo tee /sys/class/net/{iface}/device/power/control"
            if eee_cmd not in cmds:
                cmds.append(eee_cmd)
            if pm_cmd not in cmds and eth.power_control == "auto":
                cmds.append(pm_cmd)
            if eee_on or eth.power_control == "auto":
                actions.append(
                    OneClickFixAction(
                        issue_id="eee_or_runtime_pm_enabled",
                        severity="warning",
                        target=iface,
                        title=f"Disable EEE Power-Saving Drops on {iface} ({eth.driver})",
                        explanation=(
                            f"Disables Energy Efficient Ethernet (802.3az Low Power Idle) on {iface} so the {eth.driver} "
                            f"PHY does not drop carrier during idle transitions."
                        ),
                        requires_root=True,
                        argv_commands=[["ethtool", "--set-eee", iface, "eee", "off"]],
                    )
                )

        # 6. Degraded link speed (100 Mbps / half duplex) or CRC errors
        if is_up and ((eth.speed_mbps is not None and eth.speed_mbps < 1000) or eth.duplex == "half"):
            if status == "ethernet_healthy":
                status = "degraded_link_speed"
            findings.append(
                f"{iface} ({eth.driver}) negotiated at {eth.speed_mbps or '?'} Mbps / {eth.duplex} duplex instead of "
                f"1000+ Mbps full-duplex. This often indicates a marginal cable pair, wall jack, or auto-negotiation fallback."
            )
        if eth.rx_crc_errors > 0 or eth.tx_errors > 0:
            findings.append(
                f"{iface} reports physical/frame errors (rx_crc_errors={eth.rx_crc_errors}, "
                f"rx_errors={eth.rx_errors}, tx_errors={eth.tx_errors})."
            )

    # 7. Evaluate DNS Sinkhole Self-Loop / Missing Fallback observations
    for dns_obs in dns_obs_list:
        if dns_obs.loop_state == "healthy":
            continue
        findings.append(dns_obs.detail)
        prof = nm_by_iface.get(dns_obs.iface) or (nm_prof_list[0] if len(nm_prof_list) == 1 else None)
        target_id = (prof.uuid or prof.name) if prof else "Wired connection 1"
        if dns_obs.loop_state == "dead_self_loop":
            status = "dns_self_loop"
            target_dns = "1.1.1.1 1.0.0.1"
            title = f"Break Dead DNS Self-Loop on {dns_obs.iface} ({dns_obs.iface_ipv4})"
            expl = (
                f"{dns_obs.iface} is sending DNS queries to its own IP ({dns_obs.iface_ipv4}), where nothing is listening "
                f"on port 53. This 1-click fix sets ipv4.ignore-auto-dns=yes and ipv4.dns='{target_dns}'."
            )
        else:
            if status in ("ethernet_healthy", "flapping_or_power_saving", "nm_profile_fragile"):
                status = "dns_self_loop"
            target_dns = "127.0.0.1 1.1.1.1"
            title = f"Stabilize Sinkhole DNS on {dns_obs.iface} (127.0.0.1 + 1.1.1.1 Failover)"
            expl = (
                f"{dns_obs.iface} is using its transient LAN IP ({dns_obs.iface_ipv4}) or lacks an upstream fallback "
                f"for your local sinkhole. This 1-click fix sets ipv4.ignore-auto-dns=yes and ipv4.dns='127.0.0.1 1.1.1.1' "
                f"so your PC uses the local sinkhole on 127.0.0.1 and automatically fails over to 1.1.1.1 if the link or sinkhole restarts."
            )
        fix_argv = [
            [
                "nmcli",
                "connection",
                "modify",
                target_id,
                "ipv4.ignore-auto-dns",
                "yes",
                "ipv4.dns",
                target_dns,
            ],
            ["nmcli", "connection", "up", target_id],
        ]
        actions.append(
            OneClickFixAction(
                issue_id=dns_obs.loop_state,
                severity="critical" if dns_obs.loop_state == "dead_self_loop" else "warning",
                target=dns_obs.iface,
                title=title,
                explanation=expl,
                requires_root=False,
                argv_commands=fix_argv,
            )
        )
        for av in fix_argv:
            cmds.append(" ".join(av))

    # 8. Evaluate Downstream Gateway / Upstream WAN / DNS Resolution observations
    for down_obs in down_obs_list:
        if down_obs.state in ("not_probed", "healthy"):
            continue
        findings.append(down_obs.detail)
        prof = nm_by_iface.get(down_obs.iface) or (nm_prof_list[0] if len(nm_prof_list) == 1 else None)
        target_id = (prof.uuid or prof.name) if prof else "Wired connection 1"
        if down_obs.state == "downstream_gateway_unreachable":
            if status == "ethernet_healthy":
                status = "downstream_gateway_unreachable"
            fix_argv = [["nmcli", "connection", "up", target_id]]
            actions.append(
                OneClickFixAction(
                    issue_id="downstream_gateway_unreachable",
                    severity="warning",
                    target=down_obs.iface,
                    title=f"Renew DHCP & Reactivate {down_obs.iface} After Downstream Gateway Drop",
                    explanation=(
                        f"Gateway {down_obs.gateway_ip} did not answer on {down_obs.iface}. "
                        f"This 1-click action re-runs DHCP and reactivates '{target_id}' in case the router just finished rebooting."
                    ),
                    requires_root=False,
                    argv_commands=fix_argv,
                )
            )
        elif down_obs.state == "upstream_wan_unreachable":
            if status == "ethernet_healthy":
                status = "upstream_wan_unreachable"
        elif down_obs.state == "dns_resolution_stalled":
            if status == "ethernet_healthy":
                status = "dns_self_loop"
            if not any(a.target == down_obs.iface and "dns" in a.issue_id for a in actions):
                fix_argv = [
                    [
                        "nmcli",
                        "connection",
                        "modify",
                        target_id,
                        "ipv4.ignore-auto-dns",
                        "yes",
                        "ipv4.dns",
                        "127.0.0.1 1.1.1.1",
                    ],
                    ["nmcli", "connection", "up", target_id],
                ]
                actions.append(
                    OneClickFixAction(
                        issue_id="dns_resolution_stalled",
                        severity="warning",
                        target=down_obs.iface,
                        title=f"Restore Working DNS on {down_obs.iface} (127.0.0.1 + 1.1.1.1)",
                        explanation=(
                            f"IP connectivity on {down_obs.iface} works, but DNS failed. "
                            f"Sets ipv4.ignore-auto-dns=yes and ipv4.dns='127.0.0.1 1.1.1.1'."
                        ),
                        requires_root=False,
                        argv_commands=fix_argv,
                    )
                )

    if not findings:
        primary_eth = plugged_ifaces[0] if plugged_ifaces else ifaces[0]
        findings.append(
            f"{primary_eth.iface} ({primary_eth.driver}) is UP at {primary_eth.speed_mbps or 1000} Mbps/{primary_eth.duplex} "
            f"with carrier=1, power/control={primary_eth.power_control}, and route metric {primary_eth.default_route_metric}."
        )

    summary_map = {
        "ethernet_healthy": "Local Ethernet link is UP with active carrier, safe DNS, and primary default-route priority.",
        "link_up_nm_disconnected": "Ethernet physical link is UP, but NetworkManager left the wired profile disconnected.",
        "dns_self_loop": "Ethernet DNS has a self-referential IP loop or missing sinkhole fallback.",
        "downstream_gateway_unreachable": "Ethernet physical link is UP, but the local LAN gateway did not respond.",
        "upstream_wan_unreachable": "Local LAN gateway responded on Ethernet, but upstream WAN did not respond.",
        "nm_profile_fragile": "Ethernet connection is active, but its NetworkManager retry/binding settings are fragile.",
        "route_metric_demoted": "Ethernet link is physically UP, but Wi-Fi has a higher-priority route metric in Linux.",
        "physical_carrier_down": "Ethernet interface has no physical link carrier (carrier=0).",
        "admin_down": "Ethernet interface is administratively down or disconnected in NetworkManager.",
        "flapping_or_power_saving": "Ethernet link shows carrier flapping or active PCIe/EEE power-saving risks.",
        "degraded_link_speed": "Ethernet link is up but negotiated below Gigabit full-duplex.",
    }
    needs_attention = len(actions) > 0 or status != "ethernet_healthy"
    prompt_title = actions[0].title if actions else ("Ethernet Link Healthy" if not needs_attention else "Ethernet Link Notice")
    prompt_msg = (
        f"{summary_map.get(status, 'Ethernet issue detected.')} "
        f"Would you like Astra to apply {len(actions)} safe fix(es) automatically?"
        if actions
        else summary_map.get(status, "Local Ethernet inspection completed.")
    )
    return EthernetDiagnosisResult(
        status=status,
        summary=summary_map.get(status, "Local Ethernet inspection completed."),
        needs_user_attention=needs_attention,
        prompt_title=prompt_title,
        prompt_message=prompt_msg,
        interfaces=ifaces,
        default_routes=routes,
        dns_observations=dns_obs_list,
        downstream_observations=down_obs_list,
        nm_profiles=nm_prof_list,
        findings=findings,
        one_click_actions=actions,
        recommended_commands=cmds,
    )


def apply_approved_remediation_plan(
    actions: list[OneClickFixAction],
    *,
    user_approved: bool,
    allow_privileged: bool = False,
    runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> dict[str, Any]:
    """Executes 1-click remediation actions ONLY when `user_approved=True`.

    Never invokes a shell (`shell=False`) and skips root-only actions unless
    `allow_privileged=True`.
    """
    if user_approved is not True:
        return {
            "ok": False,
            "blocked": True,
            "applied_count": 0,
            "results": [],
            "error": "User approval is required before applying any Ethernet or NetworkManager changes.",
        }

    def _default_runner(argv: list[str]) -> tuple[int, str, str]:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()

    run_fn = runner or _default_runner
    results: list[dict[str, Any]] = []
    applied_count = 0
    all_ok = True

    for act in actions:
        if act.requires_root and not allow_privileged:
            results.append(
                {
                    "issue_id": act.issue_id,
                    "target": act.target,
                    "ok": False,
                    "skipped_privileged": True,
                    "detail": f"Skipped privileged action '{act.title}' (allow_privileged=False).",
                }
            )
            continue
        cmd_outcomes: list[dict[str, Any]] = []
        act_ok = True
        for argv in act.argv_commands:
            if not argv or not all(isinstance(tok, str) and tok for tok in argv):
                act_ok = False
                continue
            rc, out, err = run_fn(list(argv))
            cmd_outcomes.append({"argv": list(argv), "returncode": rc, "stdout": out, "stderr": err})
            if rc != 0:
                act_ok = False
                all_ok = False
        if act_ok and cmd_outcomes:
            applied_count += 1
        results.append(
            {
                "issue_id": act.issue_id,
                "target": act.target,
                "title": act.title,
                "ok": act_ok,
                "commands": cmd_outcomes,
            }
        )

    return {
        "ok": all_ok and applied_count > 0,
        "blocked": False,
        "applied_count": applied_count,
        "results": results,
    }


def should_allow_make_before_break_swap(
    *,
    primary_kind: str,
    primary_healthy: bool,
    secondary_healthy: bool,
    gameplay_protected: bool,
    defer_during_game: bool = True,
    force: bool = False,
) -> tuple[bool, str]:
    """Fixes DualLinkOptimizer.switch_make_before_break bug that demoted healthy Ethernet to metric 600."""
    if not secondary_healthy:
        return False, "Secondary standby link is not healthy/ready; keeping primary link active."
    if gameplay_protected and defer_during_game and primary_healthy and not force:
        return False, "Gameplay Guard deferred route swap because primary link is healthy."
    if primary_kind == "ethernet" and primary_healthy and not force:
        return (
            False,
            "Primary wired Ethernet link is healthy; refusing to demote Ethernet route metric below secondary Wi-Fi.",
        )
    return True, "Permitted to swap route metrics to secondary link."


def build_nmcli_metric_restore_argv(
    eth_connection_name: str,
    wifi_connection_name: str | None = None,
    eth_iface: str | None = None,
) -> list[list[str]]:
    """Builds safe (non-shell) nmcli argv commands to restore Ethernet primary routing priority."""
    commands: list[list[str]] = []
    eth_con = (eth_connection_name or "").strip()
    if eth_con:
        commands.append(
            [
                "nmcli",
                "connection",
                "modify",
                eth_con,
                "ipv4.route-metric",
                "100",
                "ipv6.route-metric",
                "100",
                "connection.autoconnect",
                "yes",
                "connection.autoconnect-retries",
                "0",
            ]
        )
    wifi_con = (wifi_connection_name or "").strip()
    if wifi_con:
        commands.append(
            [
                "nmcli",
                "connection",
                "modify",
                wifi_con,
                "ipv4.route-metric",
                "600",
                "ipv6.route-metric",
                "600",
            ]
        )
    if eth_iface and _SAFE_IFACE_RE.match(eth_iface):
        if eth_con:
            commands.append(["nmcli", "connection", "up", eth_con])
        else:
            commands.append(["nmcli", "device", "reapply", eth_iface])
    return commands


def _split_nmcli_escaped(line: str) -> list[str]:
    """Splits an nmcli `-t` colon-delimited line respecting `\\:` escapes."""
    fields: list[str] = []
    buf: list[str] = []
    esc = False
    for ch in line:
        if esc:
            buf.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    fields.append("".join(buf))
    return fields


def collect_live_nm_and_dns_observations(
    eth_ifaces: list[str],
    *,
    proc_net_udp: Path = Path("/proc/net/udp"),
    proc_net_tcp: Path = Path("/proc/net/tcp"),
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> tuple[list[NmWiredProfileObservation], list[DnsSinkholeObservation]]:
    """Collects live NetworkManager wired profile and DNS sinkhole loop observations read-only."""
    def _default_cmd(argv: list[str]) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            return proc.returncode, (proc.stdout or ""), (proc.stderr or "")
        except Exception:
            return 1, "", ""

    run_cmd = cmd_runner or _default_cmd
    listeners = parse_proc_net_port53_listeners(proc_net_udp=proc_net_udp, proc_net_tcp=proc_net_tcp)
    nm_profiles: list[NmWiredProfileObservation] = []
    dns_observations: list[DnsSinkholeObservation] = []

    eee_by_iface: dict[str, bool | None] = {}
    for iface in eth_ifaces:
        if not _SAFE_IFACE_RE.match(iface):
            continue
        rc_e, out_e, _ = run_cmd(["ethtool", "--show-eee", iface])
        if rc_e == 0 and out_e:
            low_e = out_e.lower()
            if "eee status: enabled" in low_e:
                eee_by_iface[iface] = True
            elif "eee status: disabled" in low_e:
                eee_by_iface[iface] = False

    rc, out, _ = run_cmd(["nmcli", "-t", "-f", "NAME,UUID,TYPE,DEVICE,AUTOCONNECT", "connection", "show"])
    if rc != 0 or not out:
        return nm_profiles, dns_observations

    for ln in out.splitlines():
        if not ln.strip():
            continue
        parts = _split_nmcli_escaped(ln)
        if len(parts) < 5:
            continue
        name, uuid, ctype, active_dev, autocon = (
            parts[0].strip(),
            parts[1].strip(),
            parts[2].strip(),
            parts[3].strip(),
            parts[4].strip().lower(),
        )
        if ctype != "802-3-ethernet" or not uuid or not _SAFE_UUID_OR_NAME_RE.match(uuid):
            continue
        rc_d, out_d, _ = run_cmd(
            [
                "nmcli",
                "-g",
                "connection.interface-name,connection.autoconnect-retries,ipv4.route-metric,ipv4.dhcp-timeout,ipv6.may-fail,ipv4.ignore-auto-dns,ipv4.dns,IP4.ADDRESS,IP4.DNS",
                "connection",
                "show",
                uuid,
            ]
        )
        lines_d = (out_d or "").splitlines() if rc_d == 0 else []
        while len(lines_d) < 9:
            lines_d.append("")
        bound_if = lines_d[0].strip()
        try:
            retries = int(lines_d[1].strip())
        except ValueError:
            retries = -1
        try:
            metric = int(lines_d[2].strip())
        except ValueError:
            metric = -1
        try:
            dhcp_to = int(lines_d[3].strip())
        except ValueError:
            dhcp_to = 0
        ipv6_may_fail = lines_d[4].strip().lower() != "no"
        ignore_auto_dns = lines_d[5].strip().lower() == "yes"
        static_dns_raw = lines_d[6].strip()
        ip4_addr_raw = lines_d[7].strip()
        live_dns_raw = lines_d[8].strip()

        target_if = active_dev or bound_if or (eth_ifaces[0] if eth_ifaces else "")
        nm_profiles.append(
            NmWiredProfileObservation(
                uuid=uuid,
                name=name,
                bound_iface=bound_if,
                active_device=active_dev,
                autoconnect=(autocon != "no"),
                autoconnect_retries=retries,
                ipv4_route_metric=metric,
                ipv4_dhcp_timeout=dhcp_to,
                ipv6_may_fail=ipv6_may_fail,
                eee_enabled=eee_by_iface.get(target_if),
            )
        )

        iface_ip = ip4_addr_raw.split("/", 1)[0].strip() if ip4_addr_raw else ""
        dns_tokens = [
            tok.strip()
            for tok in re.split(r"[\s,|;]+", live_dns_raw or static_dns_raw)
            if tok.strip() and _IPV4_RE.match(tok.strip())
        ]
        if target_if and (iface_ip or dns_tokens):
            dns_observations.append(
                evaluate_dns_sinkhole_loop(
                    target_if,
                    iface_ip,
                    dns_tokens,
                    ignore_auto_dns=ignore_auto_dns,
                    local_port53_listeners=listeners,
                )
            )

    return nm_profiles, dns_observations


def diagnose_live_ethernet(
    sys_class_net: Path = Path("/sys/class/net"),
    proc_net_route: Path = Path("/proc/net/route"),
    proc_net_udp: Path = Path("/proc/net/udp"),
    proc_net_tcp: Path = Path("/proc/net/tcp"),
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> EthernetDiagnosisResult:
    """Runs the complete read-only Ethernet + NM profile + Sinkhole DNS loop diagnosis."""
    ifaces, _ = inspect_ethernet_interfaces(sys_class_net=sys_class_net, proc_net_route=proc_net_route)
    eth_names = [e.iface for e in ifaces]
    nm_profiles, dns_obs = collect_live_nm_and_dns_observations(
        eth_names,
        proc_net_udp=proc_net_udp,
        proc_net_tcp=proc_net_tcp,
        cmd_runner=cmd_runner,
    )
    return diagnose_ethernet_issue(
        sys_class_net=sys_class_net,
        proc_net_route=proc_net_route,
        dns_observations=dns_obs,
        nm_profiles=nm_profiles,
    )

