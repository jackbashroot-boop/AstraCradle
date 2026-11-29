"""Context-Aware Chassis (Desktop vs Laptop) & Hardware Auto-Profile Engine.

Detects whether AstraCradle is running on a Desktop/Workstation or Laptop/Convertible,
monitors AC vs Battery power state and connected gaming/dock peripherals, and
automatically recommends or applies sensible equilibrium profiles without ever
throttling a Desktop with laptop battery-saver limits.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import platform
import shutil
from typing import Any

import psutil

from .config import AppConfig, ConfigManager
from .journal import ForensicJournal
from .models import utc_now_iso
from .runtime_utils import log_suppressed, run_command


_LAPTOP_DMI_CHASSIS = frozenset({8, 9, 10, 11, 12, 14, 30, 31, 32})
_DESKTOP_DMI_CHASSIS = frozenset({3, 4, 5, 6, 7, 13, 15, 16, 24})


@dataclass
class ChassisContext:
    form_factor: str  # "desktop" | "laptop"
    power_source: str  # "ac" | "battery"
    battery_pct: float | None
    has_battery: bool
    docked_multi_display: bool
    gaming_peripherals_active: bool
    fullscreen_game_active: bool
    recommended_profile: str
    reason: str
    detected_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChassisProfileEngine:
    """Detects Desktop vs Laptop & live hardware context to keep equilibrium profiles smart."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self._last_applied_auto_profile: str = ""
        self._pre_battery_profile: str = ""
        self._gaming_overlay_active: bool = False

    @staticmethod
    def detect_form_factor_and_power() -> tuple[str, str, float | None, bool]:
        """Returns (form_factor: 'desktop'|'laptop', power_source: 'ac'|'battery', battery_pct, has_battery)."""
        sys_name = platform.system()
        form_factor = ""

        # 1. Linux DMI chassis_type is authoritative for Desktop vs Laptop
        if sys_name == "Linux":
            dmi_p = Path("/sys/class/dmi/id/chassis_type")
            if dmi_p.exists():
                try:
                    code = int(dmi_p.read_text(encoding="utf-8", errors="ignore").strip())
                    if code in _LAPTOP_DMI_CHASSIS:
                        form_factor = "laptop"
                    elif code in _DESKTOP_DMI_CHASSIS:
                        form_factor = "desktop"
                except Exception:
                    pass
        elif sys_name == "Darwin" and shutil.which("sysctl"):
            res = run_command(["sysctl", "-n", "hw.model"], timeout=2.0, c_locale=True)
            if res.ok and "book" in res.stdout.lower():
                form_factor = "laptop"
            elif res.ok and res.stdout.strip():
                form_factor = "desktop"

        # 2. Battery & AC check via psutil + Linux power_supply sysfs
        bat = None
        try:
            bat = psutil.sensors_battery()
        except Exception:
            bat = None

        has_battery = bat is not None
        battery_pct = round(float(bat.percent), 1) if bat is not None and bat.percent is not None else None
        power_plugged = bool(bat.power_plugged) if bat is not None and bat.power_plugged is not None else True

        if sys_name == "Linux" and not has_battery:
            ps_root = Path("/sys/class/power_supply")
            if ps_root.exists():
                for node in ps_root.iterdir():
                    t_file = node / "type"
                    if t_file.exists():
                        ptype = t_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                        if ptype == "battery":
                            has_battery = True
                            cap_f = node / "capacity"
                            if cap_f.exists():
                                try:
                                    battery_pct = float(cap_f.read_text(encoding="utf-8", errors="ignore").strip())
                                except Exception:
                                    pass
                        elif ptype == "mains":
                            on_f = node / "online"
                            if on_f.exists():
                                power_plugged = on_f.read_text(encoding="utf-8", errors="ignore").strip() == "1"

        if not form_factor:
            form_factor = "laptop" if has_battery else "desktop"

        # Desktops with a UPS report a battery via HID UPS, yet form_factor is desktop and mains are AC unless unplugged
        if form_factor == "desktop":
            power_source = "ac" if power_plugged else "battery"
        else:
            power_source = "ac" if power_plugged else "battery"

        return form_factor, power_source, battery_pct, has_battery

    def detect_context(
        self,
        config: AppConfig | None = None,
        *,
        bt_devices: list[Any] | None = None,
        fullscreen_game: bool = False,
        override_hw: tuple[str, str, float | None, bool] | None = None,
    ) -> ChassisContext:
        cfg = config or self.cfg_mgr.load()
        form_factor, power_source, battery_pct, has_battery = (
            override_hw if override_hw is not None else self.detect_form_factor_and_power()
        )
        gaming_periphs = False
        if bt_devices:
            kinds = {str(getattr(d, "device_kind", "") or "").lower() for d in bt_devices if getattr(d, "connected", False)}
            if "gamepad" in kinds and ("audio" in kinds or len(kinds) >= 1):
                gaming_periphs = True

        docked_multi = False
        if platform.system() == "Linux" and shutil.which("xrandr"):
            res = run_command(["xrandr", "--listmonitors"], timeout=2.0, c_locale=True)
            if res.ok:
                lines = [ln for ln in res.stdout.splitlines() if ln.strip() and not ln.startswith("Monitors:")]
                docked_multi = len(lines) >= 2

        bat_trigger = float(getattr(cfg, "battery_endurance_trigger_pct", 25.0) or 25.0)
        if form_factor == "laptop" and power_source == "battery":
            if battery_pct is not None and battery_pct <= bat_trigger:
                rec = "Battery Endurance"
                reason = f"Laptop on battery ({battery_pct:.0f}% <= {bat_trigger:.0f}% threshold)"
            else:
                rec = "Battery Endurance"
                reason = "Laptop unplugged on battery power — reducing background wakeups"
        elif fullscreen_game or gaming_periphs:
            rec = "Gaming / Low-Latency"
            why = "fullscreen game active" if fullscreen_game else "connected controller/headset"
            reason = f"{form_factor.title()} on AC with {why}"
        else:
            rec = "Balanced Daily"
            reason = (
                f"Desktop workstation on AC power (full thermal/performance readiness)"
                if form_factor == "desktop"
                else f"Laptop on AC{' (docked multi-display)' if docked_multi else ''}"
            )

        return ChassisContext(
            form_factor=form_factor,
            power_source=power_source,
            battery_pct=battery_pct,
            has_battery=has_battery,
            docked_multi_display=docked_multi,
            gaming_peripherals_active=gaming_periphs,
            fullscreen_game_active=fullscreen_game,
            recommended_profile=rec,
            reason=reason,
            detected_at=utc_now_iso(),
        )

    def apply_smart_profile(
        self,
        config: AppConfig,
        *,
        bt_devices: list[Any] | None = None,
        fullscreen_game: bool = False,
        override_hw: tuple[str, str, float | None, bool] | None = None,
        save: bool = True,
    ) -> dict[str, Any]:
        """Applies an intelligent Desktop/Laptop/Gaming/Battery profile while respecting Minimal Safe Mode."""
        ctx = self.detect_context(
            config,
            bt_devices=bt_devices,
            fullscreen_game=fullscreen_game,
            override_hw=override_hw,
        )
        current = str(getattr(config, "active_profile", "Balanced Daily") or "Balanced Daily")
        if current == "Minimal Safe Mode":
            return {"ok": True, "changed": False, "preserved_safe_mode": True, "context": ctx.to_dict(), "active_profile": current}

        target = ctx.recommended_profile
        # Never force a Desktop into Battery Endurance unless it has a UPS battery actively discharging
        if ctx.form_factor == "desktop" and target == "Battery Endurance" and ctx.power_source == "ac":
            target = "Balanced Daily"

        changed = False
        if target != current:
            if target == "Battery Endurance" and current != "Battery Endurance":
                self._pre_battery_profile = current
            elif current == "Battery Endurance" and ctx.power_source == "ac" and self._pre_battery_profile:
                target = self._pre_battery_profile if target == "Balanced Daily" else target
            config.apply_profile(target)
            if save:
                try:
                    self.cfg_mgr.save(config)
                except Exception as exc:
                    log_suppressed(self.journal, "chassis_profile_save", exc)
            self._last_applied_auto_profile = target
            changed = True
            self.journal.log_event(
                "ChassisProfileEngine",
                "auto_profile_switch",
                f"{current} -> {target} ({ctx.reason})",
                "Automatic desktop/laptop context equilibrium",
                "ok",
            )
        return {
            "ok": True,
            "changed": changed,
            "previous_profile": current,
            "active_profile": config.active_profile,
            "context": ctx.to_dict(),
        }
