"""Native Bluetooth & Peripheral Driver Discovery, Stack Matching & In-App Integration Engine."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import ConfigManager, utc_now_iso
from .journal import ForensicJournal
from .lan_tv_shield import BluetoothDeviceInfo, LanTvAdShield
from .usb_guard import PeripheralDevice, UsbAndPeripheralGuard


@dataclass
class BluetoothAudioCard:
    card_name: str
    mac: str
    active_profile: str = ""
    available_profiles: list[str] = field(default_factory=list)
    sink_name: str = ""


@dataclass
class PeripheralDriverMatch:
    device_id: str
    device_name: str
    bus: str
    device_kind: str
    connected: bool
    current_driver: str
    recommended_packages: list[str]
    recommended_modules: list[str]
    missing_packages: list[str]
    missing_modules: list[str]
    driver_status: str  # optimal | needs_integration | driver_missing
    reason: str
    install_command: str = ""
    audio_card: str = ""
    active_audio_profile: str = ""
    audio_profiles: list[str] = field(default_factory=list)
    native_integrated: bool = False
    battery_pct: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PeripheralDriverIntegrator:
    """Finds Bluetooth adapters/devices & peripherals, matches best OS drivers, and integrates them natively."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal,
        lan_tv_shield: LanTvAdShield | None = None,
        usb_guard: UsbAndPeripheralGuard | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.lan_tv_shield = lan_tv_shield or LanTvAdShield(journal, state_dir=cfg_mgr.base_dir)
        self.usb_guard = usb_guard or UsbAndPeripheralGuard(cfg_mgr, journal)
        self.integrations_path = cfg_mgr.base_dir / "peripheral_integrations.json"

    # ------------------------------------------------------------------
    # OS, Distro, Kernel Module & Package Probes
    # ------------------------------------------------------------------
    @staticmethod
    def detect_distro_family() -> tuple[str, str]:
        """Returns (os_name, package_manager: pacman|apt|dnf|winget|brew|unknown)."""
        sys_name = platform.system()
        if sys_name == "Windows":
            return "windows", ("winget" if shutil.which("winget") else "unknown")
        if sys_name == "Darwin":
            return "macos", ("brew" if shutil.which("brew") else "unknown")
        os_id = "linux"
        try:
            rel = Path("/etc/os-release")
            if rel.exists():
                txt = rel.read_text(encoding="utf-8", errors="ignore").lower()
                if any(tok in txt for tok in ("cachyos", "arch", "endeavouros", "manjaro", "garuda")):
                    os_id = "arch"
                elif any(tok in txt for tok in ("ubuntu", "debian", "pop", "mint")):
                    os_id = "debian"
                elif any(tok in txt for tok in ("fedora", "rhel", "centos", "rocky", "alma", "nobara")):
                    os_id = "fedora"
        except Exception:
            pass
        if shutil.which("pacman"):
            return os_id if os_id != "linux" else "arch", "pacman"
        if shutil.which("apt-get") or shutil.which("dpkg-query"):
            return os_id if os_id != "linux" else "debian", "apt"
        if shutil.which("dnf") or shutil.which("rpm"):
            return os_id if os_id != "linux" else "fedora", "dnf"
        return os_id, "unknown"

    @staticmethod
    def get_loaded_kernel_modules() -> set[str]:
        mods: set[str] = set()
        if platform.system() != "Linux":
            return mods
        proc_mods = Path("/proc/modules")
        if proc_mods.exists():
            try:
                for ln in proc_mods.read_text(encoding="utf-8", errors="ignore").splitlines():
                    part = ln.split(" ", 1)[0].strip().lower()
                    if part:
                        mods.add(part)
                        mods.add(part.replace("-", "_"))
                return mods
            except Exception:
                pass
        if shutil.which("lsmod"):
            from .runtime_utils import run_command

            res = run_command(["lsmod"], timeout=3.0, c_locale=True)
            for ln in (res.stdout or "").splitlines()[1:]:
                part = ln.split(" ", 1)[0].strip().lower()
                if part:
                    mods.add(part)
                    mods.add(part.replace("-", "_"))
        return mods

    @staticmethod
    def get_installed_packages(pkg_mgr: str) -> set[str]:
        from .runtime_utils import run_command

        pkgs: set[str] = set()
        if pkg_mgr == "pacman" and shutil.which("pacman"):
            res = run_command(["pacman", "-Qq"], timeout=5.0, c_locale=True)
            pkgs = {ln.strip().lower() for ln in (res.stdout or "").splitlines() if ln.strip()}
        elif pkg_mgr == "apt" and shutil.which("dpkg-query"):
            res = run_command(["dpkg-query", "-W", "-f=${Package}\n"], timeout=5.0, c_locale=True)
            pkgs = {ln.strip().lower() for ln in (res.stdout or "").splitlines() if ln.strip()}
        elif pkg_mgr == "dnf" and shutil.which("rpm"):
            res = run_command(["rpm", "-qa", "--qf", "%{NAME}\n"], timeout=5.0, c_locale=True)
            pkgs = {ln.strip().lower() for ln in (res.stdout or "").splitlines() if ln.strip()}
        return pkgs

    @staticmethod
    def list_bluetooth_audio_cards() -> dict[str, BluetoothAudioCard]:
        """Parses PipeWire/PulseAudio `bluez_card.*` cards & available profiles keyed by uppercase MAC."""
        from .runtime_utils import run_command

        cards: dict[str, BluetoothAudioCard] = {}
        if platform.system() != "Linux" or not shutil.which("pactl"):
            return cards
        try:
            pr = run_command(["pactl", "list", "cards"], timeout=4.0, c_locale=True)
            blocks = re.split(r"\n(?=Card #\d+)", pr.stdout or "")
            sinks_pr = run_command(["pactl", "list", "short", "sinks"], timeout=3.0, c_locale=True)
            sink_names = [ln.split("\t")[1].strip() for ln in (sinks_pr.stdout or "").splitlines() if "\t" in ln]
            for blk in blocks:
                nm_m = re.search(r"Name:\s*(bluez_card\.([0-9A-Fa-f_]{17}))", blk)
                if not nm_m:
                    continue
                card_name = nm_m.group(1).strip()
                mac = nm_m.group(2).replace("_", ":").upper()
                act_m = re.search(r"Active Profile:\s*(.+)", blk)
                active_prof = act_m.group(1).strip() if act_m else ""
                profs: list[str] = []
                in_profs = False
                for ln in blk.splitlines():
                    if ln.strip().startswith("Profiles:"):
                        in_profs = True
                        continue
                    if in_profs:
                        if ln.startswith("\t\t") or (ln.startswith("        ") and ":" in ln):
                            pname = ln.strip().split(":", 1)[0].strip()
                            if pname and pname != "off":
                                profs.append(pname)
                        elif not ln.startswith(("\t", " ")):
                            in_profs = False
                mac_under = mac.replace(":", "_")
                matching_sink = next((s for s in sink_names if mac_under in s.upper()), "")
                cards[mac] = BluetoothAudioCard(
                    card_name=card_name,
                    mac=mac,
                    active_profile=active_prof,
                    available_profiles=profs,
                    sink_name=matching_sink,
                )
        except Exception:
            pass
        return cards

    # ------------------------------------------------------------------
    # Driver Matching Rules
    # ------------------------------------------------------------------
    @staticmethod
    def _build_install_cmd(pkg_mgr: str, missing_pkgs: list[str], missing_mods: list[str]) -> str:
        parts: list[str] = []
        if missing_pkgs:
            joined = " ".join(missing_pkgs)
            if pkg_mgr == "pacman":
                parts.append(f"pacman -S --needed --noconfirm {joined}")
            elif pkg_mgr == "apt":
                parts.append(f"apt-get update && apt-get install -y {joined}")
            elif pkg_mgr == "dnf":
                parts.append(f"dnf install -y {joined}")
            elif pkg_mgr == "brew":
                parts.append(f"brew install {joined}")
        for mod in missing_mods:
            if platform.system() == "Linux":
                parts.append(f"modprobe {mod}")
        return " && ".join(parts)

    @classmethod
    def _recommend_for_bluetooth_adapter(
        cls, adapter: dict[str, Any], pkg_mgr: str
    ) -> tuple[list[str], list[str], str]:
        name_l = str(adapter.get("name") or "").lower()
        if pkg_mgr == "pacman":
            pkgs = ["bluez", "bluez-utils", "linux-firmware"]
        elif pkg_mgr == "apt":
            pkgs = ["bluez", "bluez-tools", "linux-firmware"]
        elif pkg_mgr == "dnf":
            pkgs = ["bluez", "bluez-tools", "linux-firmware"]
        else:
            pkgs = []
        mods = ["bluetooth", "btusb", "uhid"]
        if "intel" in name_l:
            reason = "Intel Bluetooth radio: optimal stack is kernel btusb + iwlwifi/intel firmware + BlueZ 5 + uhid for BLE HID."
        elif "realtek" in name_l or "rtl" in name_l:
            reason = "Realtek Bluetooth radio: optimal stack is kernel btusb + btrtl + linux-firmware + BlueZ 5 + uhid."
        elif "broadcom" in name_l:
            reason = "Broadcom Bluetooth radio: optimal stack is btusb + btbcm + BlueZ 5 + linux-firmware."
        else:
            reason = "Bluetooth Host Controller: optimal stack is kernel bluetooth + btusb + uhid + BlueZ user-space tools."
        return pkgs, mods, reason

    @classmethod
    def _recommend_for_bluetooth_device(
        cls, dev: BluetoothDeviceInfo, pkg_mgr: str
    ) -> tuple[list[str], list[str], str]:
        name_l = (dev.name or "").lower()
        kind = (dev.device_kind or "bluetooth").lower()

        if any(k in name_l for k in ("xbox", "8bitdo")):
            if pkg_mgr == "pacman":
                pkgs = ["bluez", "xpadneo-dkms"]
            elif pkg_mgr == "apt":
                pkgs = ["bluez", "dkms"]
            elif pkg_mgr == "dnf":
                pkgs = ["bluez", "dkms"]
            else:
                pkgs = []
            return pkgs, ["uhid", "hid_xpadneo"], (
                "Xbox / 8BitDo Bluetooth controller: best driver is xpadneo (hid_xpadneo) + uhid for accurate battery reporting, impulse triggers & rumble."
            )

        if any(k in name_l for k in ("dualsense", "dualshock", "playstation", "ps5", "ps4")):
            pkgs = ["bluez", "dualsensectl"] if pkg_mgr == "pacman" else (["bluez"] if pkg_mgr in ("apt", "dnf") else [])
            return pkgs, ["uhid", "hid_playstation"], (
                "PlayStation controller: best native kernel driver is hid_playstation (DualSense haptics, adaptive triggers, touchpad & battery)."
            )

        if any(k in name_l for k in ("switch", "joy-con", "joycon", "pro controller", "nintendo")):
            pkgs = ["bluez", "joycond"] if pkg_mgr == "pacman" else (["bluez"] if pkg_mgr in ("apt", "dnf") else [])
            return pkgs, ["uhid", "hid_nintendo"], (
                "Nintendo controller: best native stack is kernel hid_nintendo + joycond daemon."
            )

        if kind == "audio" or any(k in name_l for k in ("airpods", "buds", "headset", "headphone", "sony", "wh-", "wf-", "bose", "jbl", "speaker", "audio", "beats", "soundbar")):
            if pkg_mgr == "pacman":
                pkgs = ["bluez", "pipewire-pulse", "wireplumber", "libldac"]
            elif pkg_mgr == "apt":
                pkgs = ["bluez", "pipewire-pulse", "wireplumber", "libldacbt-enc2"]
            elif pkg_mgr == "dnf":
                pkgs = ["bluez", "pipewire-pulseaudio", "wireplumber", "libldac"]
            else:
                pkgs = []
            return pkgs, ["bluetooth", "uhid"], (
                "Bluetooth Audio device: best stack is BlueZ + PipeWire + WirePlumber + LDAC/AAC/mSBC codecs for crisp Hi-Fi music & clear mic handoff."
            )

        if any(k in name_l for k in ("logitech", "mx master", "mx keys", "g pro", "g502", "g915")):
            pkgs = ["bluez", "solaar"] if pkg_mgr in ("pacman", "apt", "dnf") else []
            return pkgs, ["uhid", "hid_logitech_hidpp"], (
                "Logitech Bluetooth peripheral: best native driver is kernel hid_logitech_hidpp + Solaar for DPI, battery & smart-shift tuning."
            )

        if kind in ("keyboard", "mouse", "remote") or any(k in name_l for k in ("keychron", "keyboard", "mouse", "trackpad")):
            pkgs = ["bluez", "bluez-utils"] if pkg_mgr in ("pacman", "apt", "dnf") else []
            return pkgs, ["uhid", "hid_generic"], (
                "Bluetooth HID input peripheral: best native driver is kernel uhid + hid_generic (BLE HOGP low-latency input & battery reporting)."
            )

        pkgs = ["bluez", "bluez-utils"] if pkg_mgr in ("pacman", "apt", "dnf") else []
        return pkgs, ["bluetooth", "uhid"], (
            "Standard Bluetooth peripheral: supported natively via BlueZ 5 + kernel bluetooth/uhid stack."
        )

    @classmethod
    def _recommend_for_usb_peripheral(
        cls, dev: PeripheralDevice, pkg_mgr: str
    ) -> tuple[list[str], list[str], str]:
        blob = f"{dev.vendor} {dev.name} {dev.plain_description}".lower()
        if "xbox" in blob:
            pkgs = ["xone-dkms"] if pkg_mgr == "pacman" else []
            return pkgs, ["xpad"], "Xbox USB/Wireless dongle: kernel xpad (or xone-dkms for Xbox Wireless Adapter)."
        if any(k in blob for k in ("dualsense", "dualshock", "sony", "playstation")):
            pkgs = ["dualsensectl"] if pkg_mgr == "pacman" else []
            return pkgs, ["hid_playstation"], "PlayStation USB controller: native kernel hid_playstation + dualsensectl."
        if "logitech" in blob:
            pkgs = ["solaar", "libratbag"] if pkg_mgr == "pacman" else (["solaar", "ratbagd"] if pkg_mgr in ("apt", "dnf") else [])
            return pkgs, ["hid_logitech_dj", "hid_logitech_hidpp"], (
                "Logitech USB/Unifying/Bolt peripheral: kernel hid_logitech_dj + hid_logitech_hidpp + Solaar/libratbag."
            )
        if "razer" in blob:
            pkgs = ["openrazer-meta"] if pkg_mgr == "pacman" else (["openrazer-driver-dkms"] if pkg_mgr == "apt" else [])
            return pkgs, ["hid_generic"], "Razer USB peripheral: OpenRazer kernel/daemon + hid_generic."
        if "bluetooth" in blob or "bt" in blob and "radio" in blob:
            pkgs = ["bluez", "bluez-utils", "linux-firmware"] if pkg_mgr in ("pacman", "apt", "dnf") else []
            return pkgs, ["btusb"], "USB Bluetooth dongle/radio: kernel btusb + linux-firmware + BlueZ 5."
        return [], [], "Uses built-in OS kernel driver natively."

    # ------------------------------------------------------------------
    # Persistence & Native Integration
    # ------------------------------------------------------------------
    def load_integrations(self) -> dict[str, dict[str, Any]]:
        if not self.integrations_path.exists():
            return {}
        try:
            raw = json.loads(self.integrations_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def save_integrations(self, data: dict[str, dict[str, Any]]) -> None:
        self.integrations_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.integrations_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.integrations_path)

    def discover_devices_and_drivers(
        self,
        *,
        scan_nearby: bool = False,
        bt_devices: list[BluetoothDeviceInfo] | None = None,
        peripherals: list[PeripheralDevice] | None = None,
    ) -> dict[str, Any]:
        """Scans Bluetooth adapters, BT devices & USB peripherals, compares drivers, and returns native integration state."""
        os_id, pkg_mgr = self.detect_distro_family()
        loaded_mods = self.get_loaded_kernel_modules()
        installed_pkgs = self.get_installed_packages(pkg_mgr) if pkg_mgr in ("pacman", "apt", "dnf") else set()
        adapters = self.lan_tv_shield.inspect_bluetooth_adapters()
        if bt_devices is None:
            bt_devices = (
                self.lan_tv_shield.scan_nearby_bluetooth_devices(4)
                if scan_nearby
                else self.lan_tv_shield.scan_bluetooth_devices()
            )
        if peripherals is None:
            try:
                peripherals = self.usb_guard.scan_all_peripherals()
            except Exception:
                peripherals = []
        audio_cards = self.list_bluetooth_audio_cards()
        saved_int = self.load_integrations()

        matches: list[PeripheralDriverMatch] = []

        # 1. Physical Bluetooth adapters
        for adp in adapters:
            pkgs, mods, reason = self._recommend_for_bluetooth_adapter(adp, pkg_mgr)
            miss_pkgs = [p for p in pkgs if installed_pkgs and p.lower() not in installed_pkgs]
            miss_mods = [m for m in mods if loaded_mods and m.lower() not in loaded_mods]
            powered = bool(adp.get("powered", False))
            status = "driver_missing" if (miss_pkgs or miss_mods) else ("optimal" if powered else "needs_integration")
            dev_id = str(adp.get("mac") or adp.get("hci") or "bt-adapter")
            matches.append(
                PeripheralDriverMatch(
                    device_id=dev_id,
                    device_name=str(adp.get("name") or "Bluetooth Adapter"),
                    bus="adapter",
                    device_kind="bluetooth_adapter",
                    connected=powered,
                    current_driver=str(adp.get("driver") or "btusb"),
                    recommended_packages=pkgs,
                    recommended_modules=mods,
                    missing_packages=miss_pkgs,
                    missing_modules=miss_mods,
                    driver_status=status,
                    reason=reason,
                    install_command=self._build_install_cmd(pkg_mgr, miss_pkgs, miss_mods),
                    native_integrated=bool(dev_id in saved_int or powered),
                )
            )

        # 2. Paired / Connected / Discovered Bluetooth peripherals
        for dev in bt_devices:
            pkgs, mods, reason = self._recommend_for_bluetooth_device(dev, pkg_mgr)
            miss_pkgs = [p for p in pkgs if installed_pkgs and p.lower() not in installed_pkgs]
            miss_mods = [m for m in mods if loaded_mods and m.lower() not in loaded_mods]
            card = audio_cards.get(dev.mac.upper())
            cur_drv_parts = [m for m in mods if (not loaded_mods or m.lower() in loaded_mods)]
            if card:
                cur_drv_parts.append(f"pipewire({card.active_profile or card.card_name})")
            cur_drv = ", ".join(cur_drv_parts) if cur_drv_parts else "bluez"
            integrated_rec = saved_int.get(dev.mac.upper())
            is_integrated = bool(integrated_rec or (dev.trusted and not miss_pkgs and not miss_mods))
            if miss_pkgs or miss_mods:
                status = "driver_missing"
            elif is_integrated and (dev.connected or dev.paired):
                status = "optimal"
            else:
                status = "needs_integration"
            matches.append(
                PeripheralDriverMatch(
                    device_id=dev.mac,
                    device_name=dev.name,
                    bus="bluetooth",
                    device_kind=dev.device_kind,
                    connected=dev.connected,
                    current_driver=cur_drv,
                    recommended_packages=pkgs,
                    recommended_modules=mods,
                    missing_packages=miss_pkgs,
                    missing_modules=miss_mods,
                    driver_status=status,
                    reason=reason,
                    install_command=self._build_install_cmd(pkg_mgr, miss_pkgs, miss_mods),
                    audio_card=(card.card_name if card else ""),
                    active_audio_profile=(card.active_profile if card else ""),
                    audio_profiles=(card.available_profiles if card else []),
                    native_integrated=is_integrated,
                    battery_pct=dev.battery_pct,
                )
            )

        # 3. Notable USB/HID/Controller peripherals that benefit from specialized drivers
        for udev in peripherals:
            pkgs, mods, reason = self._recommend_for_usb_peripheral(udev, pkg_mgr)
            if not pkgs and not mods:
                continue
            miss_pkgs = [p for p in pkgs if installed_pkgs and p.lower() not in installed_pkgs]
            miss_mods = [m for m in mods if loaded_mods and m.lower() not in loaded_mods]
            status = "driver_missing" if (miss_pkgs or miss_mods) else ("optimal" if udev.device_key in saved_int or udev.status == "trusted" else "needs_integration")
            matches.append(
                PeripheralDriverMatch(
                    device_id=udev.device_key,
                    device_name=f"{udev.vendor} {udev.name}".strip(),
                    bus=udev.bus,
                    device_kind="usb_peripheral",
                    connected=(udev.status != "blocked"),
                    current_driver=(", ".join(m for m in mods if not loaded_mods or m.lower() in loaded_mods) or "kernel"),
                    recommended_packages=pkgs,
                    recommended_modules=mods,
                    missing_packages=miss_pkgs,
                    missing_modules=miss_mods,
                    driver_status=status,
                    reason=reason,
                    install_command=self._build_install_cmd(pkg_mgr, miss_pkgs, miss_mods),
                    native_integrated=bool(udev.device_key in saved_int),
                )
            )

        return {
            "ok": True,
            "os": os_id,
            "package_manager": pkg_mgr,
            "adapters": adapters,
            "bluetooth_devices": [asdict(d) for d in bt_devices],
            "audio_cards": {k: asdict(v) for k, v in audio_cards.items()},
            "matches": [m.to_dict() for m in matches],
            "missing_packages": sorted({p for m in matches for p in m.missing_packages}),
            "missing_modules": sorted({mod for m in matches for mod in m.missing_modules}),
            "hid_inputs": self.probe_hid_inputs(),
        }

    @staticmethod
    def detect_codec_label(profile: str) -> str:
        """Maps a PipeWire/PulseAudio bluez_card profile string into a crisp human codec badge."""
        low = (profile or "").strip().lower()
        if not low:
            return ""
        if "ldac" in low:
            return "LDAC Hi-Res"
        if "aptx_hd" in low or "aptx-hd" in low:
            return "aptX HD"
        if "aptx_ll" in low or "aptx-ll" in low:
            return "aptX Low-Latency"
        if "aptx" in low:
            return "aptX"
        if "aac" in low:
            return "AAC"
        if "msbc" in low:
            return "mSBC Headset"
        if "sbc_xq" in low or "sbc-xq" in low:
            return "SBC-XQ"
        if "sbc" in low:
            return "SBC"
        if "cvsd" in low:
            return "CVSD Headset"
        if "headset" in low or "handsfree" in low:
            return "HFP Headset Mic"
        if "a2dp" in low:
            return "A2DP Hi-Fi"
        return low

    @staticmethod
    def check_firmware_updates() -> list[dict[str, str]]:
        """Safely queries fwupdmgr for pending peripheral/dock/NVMe firmware updates."""
        from .runtime_utils import run_command

        if platform.system() != "Linux" or not shutil.which("fwupdmgr"):
            return []
        res = run_command(["fwupdmgr", "get-updates", "--json"], timeout=5.0, c_locale=True)
        out: list[dict[str, str]] = []
        if res.ok and res.stdout.strip():
            try:
                data = json.loads(res.stdout)
                for dev in data.get("Devices", [])[:10]:
                    rels = dev.get("Releases") or []
                    if rels:
                        out.append(
                            {
                                "device": str(dev.get("Name") or "Firmware Device"),
                                "current_version": str(dev.get("Version") or "?"),
                                "available_version": str(rels[0].get("Version") or "?"),
                                "summary": str(rels[0].get("Summary") or "")[:120],
                            }
                        )
                return out
            except Exception:
                pass
        # Text fallback if --json isn't supported on older fwupd
        res_txt = run_command(["fwupdmgr", "get-updates"], timeout=5.0, c_locale=True)
        for ln in (res_txt.stdout or "").splitlines():
            if "new version" in ln.lower() or "upgrade" in ln.lower():
                out.append({"device": ln.strip()[:80], "current_version": "", "available_version": "", "summary": ""})
        return out[:8]

    @staticmethod
    def probe_hid_inputs() -> list[dict[str, Any]]:
        """Non-blocking probe of active joysticks/gamepads & HID input devices (/sys/class/input)."""
        inputs: list[dict[str, Any]] = []
        if platform.system() != "Linux":
            return inputs
        inp_root = Path("/sys/class/input")
        if not inp_root.exists():
            return inputs
        seen_names: set[str] = set()
        for js in sorted(inp_root.glob("js*"))[:8]:
            name_p = js / "device" / "name"
            nm = name_p.read_text(encoding="utf-8", errors="ignore").strip() if name_p.exists() else js.name
            if nm and nm not in seen_names:
                seen_names.add(nm)
                inputs.append({"node": f"/dev/input/{js.name}", "name": nm, "kind": "gamepad", "ready": Path(f"/dev/input/{js.name}").exists()})
        for ev in sorted(inp_root.glob("event*"))[:24]:
            name_p = ev / "device" / "name"
            if not name_p.exists():
                continue
            nm = name_p.read_text(encoding="utf-8", errors="ignore").strip()
            low = nm.lower()
            if nm and nm not in seen_names and any(k in low for k in ("xbox", "dualsense", "dualshock", "controller", "gamepad", "mouse", "keyboard", "headset")):
                seen_names.add(nm)
                kind = "gamepad" if any(k in low for k in ("xbox", "dualsense", "dualshock", "controller", "gamepad")) else "hid"
                inputs.append({"node": f"/dev/input/{ev.name}", "name": nm, "kind": kind, "ready": True})
        return inputs[:12]

    def set_bluetooth_audio_profile(self, mac: str, profile: str = "", set_default_sink: bool = True) -> tuple[bool, str]:
        """Switches a Bluetooth audio device's PipeWire/PulseAudio profile (e.g. a2dp-sink vs headset-head-unit)."""
        valid_mac = self.lan_tv_shield._validate_mac(mac)
        if not valid_mac:
            return False, f"Invalid MAC: {mac}"
        if platform.system() != "Linux" or not shutil.which("pactl"):
            return False, "PipeWire/PulseAudio card profile switching requires Linux pactl."
        cards = self.list_bluetooth_audio_cards()
        card = cards.get(valid_mac)
        if not card:
            return False, f"No active PipeWire/PulseAudio bluez_card found for {valid_mac} (connect audio device first)."
        target = (profile or "").strip()
        if not target:
            # Auto-pick highest quality Hi-Fi A2DP profile available
            for pref in ("a2dp-sink-ldac", "a2dp-sink-aptx_hd", "a2dp-sink-aptx", "a2dp-sink-aac", "a2dp-sink", "a2dp-sink-sbc_xq", "a2dp-sink-sbc"):
                if pref in card.available_profiles:
                    target = pref
                    break
            if not target and card.available_profiles:
                target = card.available_profiles[0]
        if not target:
            return False, "No audio profiles available on this Bluetooth card."
        try:
            pr = subprocess.run(
                ["pactl", "set-card-profile", card.card_name, target],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            ok = pr.returncode == 0
            msg = f"{card.card_name} -> {target}" if ok else (pr.stderr or pr.stdout or "set-card-profile failed").strip()
            if ok and set_default_sink:
                refreshed = self.list_bluetooth_audio_cards().get(valid_mac)
                if refreshed and refreshed.sink_name:
                    subprocess.run(["pactl", "set-default-sink", refreshed.sink_name], capture_output=True, text=True, timeout=3, check=False)
                    msg += f" (default sink: {refreshed.sink_name})"
            saved = self.load_integrations()
            rec = dict(saved.get(valid_mac) or {"device_id": valid_mac})
            rec["preferred_audio_profile"] = target
            rec["updated_at"] = utc_now_iso()
            saved[valid_mac] = rec
            self.save_integrations(saved)
            self.journal.log_event("PeripheralDriverIntegrator", "set_bt_audio_profile", msg, "Switch BT audio profile natively", "ok" if ok else "warn")
            return ok, msg
        except Exception as exc:
            return False, f"Audio profile switch failed: {exc}"

    def integrate_device_natively(
        self,
        device_id: str = "all",
        *,
        preferred_audio_profile: str = "",
    ) -> dict[str, Any]:
        """Applies all safe native OS & AstraCradle integrations for a Bluetooth/USB peripheral (or all detected devices)."""
        discovery = self.discover_devices_and_drivers(scan_nearby=False)
        actions: list[str] = []
        errors: list[str] = []
        saved = self.load_integrations()
        target_id = (device_id or "all").strip()
        is_all = target_id.lower() in ("", "all")

        # Ensure Bluetooth radio & PipeWire user services are awake on Linux
        if platform.system() == "Linux":
            for svc in ("pipewire", "pipewire-pulse", "wireplumber"):
                if shutil.which("systemctl"):
                    try:
                        subprocess.run(["systemctl", "--user", "start", svc], capture_output=True, text=True, timeout=3, check=False)
                    except Exception:
                        pass

        matched_rows = [
            m for m in discovery.get("matches", [])
            if is_all or m["device_id"].upper() == target_id.upper() or m["device_id"] == target_id
        ]
        if not matched_rows and not is_all:
            return {"ok": False, "error": f"Device '{device_id}' not found in current peripheral scan.", "discovery": discovery}

        for m in matched_rows:
            did = str(m["device_id"])
            bus = str(m["bus"])
            if bus == "adapter":
                ok_p, msg_p = self.lan_tv_shield.set_bluetooth_adapter_power(True)
                (actions if ok_p else errors).append(f"Adapter {m['device_name']}: {msg_p}")
            elif bus == "bluetooth":
                ok_t, msg_t = self.lan_tv_shield.trust_bluetooth_device(did, True)
                actions.append(f"Trusted {m['device_name']} ({did}): {msg_t}" if ok_t else f"Trust note {did}: {msg_t}")
                if not m.get("connected"):
                    ok_c, msg_c = self.lan_tv_shield.connect_bluetooth_device(did, True)
                    (actions if ok_c else errors).append(f"Connect {m['device_name']}: {msg_c}")
                if m.get("device_kind") == "audio" or m.get("audio_card"):
                    ok_a, msg_a = self.set_bluetooth_audio_profile(did, preferred_audio_profile, set_default_sink=True)
                    if ok_a:
                        actions.append(f"Audio profile: {msg_a}")
                saved[did.upper()] = {
                    "device_id": did.upper(),
                    "device_name": m["device_name"],
                    "bus": "bluetooth",
                    "device_kind": m["device_kind"],
                    "auto_trust": True,
                    "preferred_audio_profile": preferred_audio_profile or m.get("active_audio_profile") or "",
                    "integrated_at": utc_now_iso(),
                }
            else:
                saved[did] = {
                    "device_id": did,
                    "device_name": m["device_name"],
                    "bus": bus,
                    "device_kind": m["device_kind"],
                    "integrated_at": utc_now_iso(),
                }
                actions.append(f"Registered native profile for {m['device_name']} ({m['current_driver']}).")

        self.save_integrations(saved)
        self.journal.log_event(
            "PeripheralDriverIntegrator",
            "integrate_device_natively",
            f"Integrated {len(matched_rows)} peripheral(s): {actions[:4]}",
            "User requested native peripheral integration",
            "ok" if not errors else "warn",
        )
        return {
            "ok": True,
            "integrated_count": len(matched_rows),
            "actions": actions,
            "notes": errors,
            "missing_packages": sorted({p for m in matched_rows for p in m.get("missing_packages", [])}),
            "missing_modules": sorted({mod for m in matched_rows for mod in m.get("missing_modules", [])}),
            "install_commands": [m["install_command"] for m in matched_rows if m.get("install_command")],
            "saved_integrations_count": len(saved),
        }

    def apply_saved_integrations(self) -> list[str]:
        """Restores saved Bluetooth audio profiles & trusts on startup without blocking."""
        saved = self.load_integrations()
        if not saved:
            return []
        applied: list[str] = []
        cards = self.list_bluetooth_audio_cards()
        for did, rec in saved.items():
            if rec.get("bus") == "bluetooth" and did in cards and rec.get("preferred_audio_profile"):
                ok, msg = self.set_bluetooth_audio_profile(did, str(rec["preferred_audio_profile"]), set_default_sink=False)
                if ok:
                    applied.append(msg)
        return applied

    def install_driver_packages(
        self,
        packages: list[str],
        modules: list[str] | None = None,
        *,
        sudo_runner: Callable[[str, str], dict[str, Any]] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Builds or executes (via guarded sudo_runner) the exact driver package + modprobe install command."""
        from .runtime_utils import sanitize_pkg_or_mod_list

        _os_id, pkg_mgr = self.detect_distro_family()
        clean_pkgs, bad_pkgs = sanitize_pkg_or_mod_list(packages)
        clean_mods, bad_mods = sanitize_pkg_or_mod_list(modules)
        if bad_pkgs or bad_mods:
            return {
                "ok": False,
                "blocked": True,
                "rejected_identifiers": [*bad_pkgs, *bad_mods],
                "error": f"Rejected unsafe package/module identifier(s): {', '.join([*bad_pkgs, *bad_mods])}",
            }
        cmd = self._build_install_cmd(pkg_mgr, clean_pkgs, clean_mods)
        if not cmd:
            return {"ok": True, "already_satisfied": True, "message": "All recommended drivers/modules are already installed."}
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "package_manager": pkg_mgr,
                "packages": clean_pkgs,
                "modules": clean_mods,
                "command": cmd,
                "summary": f"Dry-run preview ({pkg_mgr}): install {len(clean_pkgs)} package(s) and load {len(clean_mods)} module(s).",
            }
        if sudo_runner is None:
            return {"ok": False, "requires_sudo": True, "command": cmd, "packages": clean_pkgs, "modules": clean_mods}
        res = sudo_runner(cmd, f"Install best native drivers for peripherals: {', '.join(clean_pkgs or clean_mods)}")
        self.journal.log_event(
            "PeripheralDriverIntegrator",
            "install_driver_packages",
            f"{cmd} -> ok={res.get('ok')}",
            "Install recommended peripheral drivers",
            "ok" if res.get("ok") else "warn",
        )
        return res

    @staticmethod
    def probe_audio_fx_and_rgb() -> dict[str, Any]:
        """Detects EasyEffects (PipeWire EQ + RNNoise AI mic suppression) and OpenRGB ARGB sync readiness."""
        ee_bin = shutil.which("easyeffects")
        orgb_bin = shutil.which("openrgb")
        ee_presets: list[str] = []
        for pdir in (
            Path.home() / ".config" / "easyeffects" / "output",
            Path.home() / ".config" / "easyeffects" / "input",
        ):
            if pdir.exists():
                ee_presets.extend(p.stem for p in sorted(pdir.glob("*.json"))[:10])
        orgb_profiles: list[str] = []
        orgb_dir = Path.home() / ".config" / "OpenRGB"
        if orgb_dir.exists():
            orgb_profiles.extend(p.stem for p in sorted(orgb_dir.glob("*.orp"))[:10])
        return {
            "easyeffects_installed": ee_bin is not None,
            "easyeffects_bin": ee_bin or "",
            "easyeffects_presets": ee_presets,
            "openrgb_installed": orgb_bin is not None,
            "openrgb_bin": orgb_bin or "",
            "openrgb_profiles": orgb_profiles,
        }

    def apply_audio_fx_or_rgb(
        self,
        *,
        easyeffects_preset: str = "",
        openrgb_profile: str = "",
        openrgb_color_hex: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Applies EasyEffects PipeWire preset or OpenRGB profile/static color cleanly."""
        cmds: list[list[str]] = []
        if easyeffects_preset.strip():
            cmds.append(["easyeffects", "-l", easyeffects_preset.strip()])
        if openrgb_profile.strip():
            cmds.append(["openrgb", "--profile", openrgb_profile.strip()])
        elif openrgb_color_hex.strip():
            hx = openrgb_color_hex.strip().lstrip("#")[:6]
            if len(hx) == 6 and all(c in "0123456789abcdefABCDEF" for c in hx):
                cmds.append(["openrgb", "--mode", "static", "--color", hx])
        if dry_run or not cmds:
            return {"ok": True, "dry_run": True, "commands": [" ".join(c) for c in cmds]}
        executed: list[str] = []
        for argv in cmds:
            if shutil.which(argv[0]):
                subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                executed.append(" ".join(argv))
        return {"ok": True, "dry_run": False, "executed": executed}
