"""Event-driven Bluetooth & USB plug-and-play watcher for AstraCradle.

Uses `udevadm monitor --udev --subsystem-match=usb --subsystem-match=bluetooth` on Linux
when available (falling back cleanly to cooperative standby polling) to immediately:
1. Detect newly connected/disconnected USB peripherals and Bluetooth devices,
2. Auto-apply saved native integrations (auto-trust + PipeWire/PulseAudio A2DP profile),
3. Surface low-battery (<20%) Bluetooth alerts and live UI refresh events.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from .config import ConfigManager
from .journal import ForensicJournal
from .peripheral_drivers import PeripheralDriverIntegrator
from .runtime_utils import log_suppressed


_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PeripheralHotplugWatcher:
    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal,
        integrator: PeripheralDriverIntegrator,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        debounce_sec: float = 1.2,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.integrator = integrator
        self.on_event = on_event
        self.debounce_sec = max(0.2, float(debounce_sec))
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._last_low_bat_alert: dict[str, float] = {}
        self._last_snapshot_sig: tuple[tuple[str, bool], ...] | None = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="astra-hotplug-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def process_hotplug_event(self, reason: str = "hotplug", *, force_notify: bool = False) -> dict[str, Any]:
        """Rescans Bluetooth & USB devices, applies saved native integrations, and alerts on <20% battery."""
        from .chassis_profiles import ChassisProfileEngine

        cfg = self.cfg_mgr.load()
        applied = self.integrator.apply_saved_integrations()
        applied_count = len(applied) if isinstance(applied, list) else int(applied.get("applied", 0))
        bt_devs = self.integrator.lan_tv_shield.scan_bluetooth_devices()
        usb_devs = self.integrator.usb_guard.scan_all_peripherals()

        chassis_res: dict[str, Any] = {}
        try:
            chassis_res = ChassisProfileEngine(self.cfg_mgr, self.journal).apply_smart_profile(
                cfg,
                bt_devices=bt_devs,
                save=(reason != "startup_baseline"),
            )
        except Exception as exc:
            log_suppressed(self.journal, "watcher_chassis_profile", exc)

        threshold = int(getattr(cfg, "bluetooth_low_battery_threshold", 20) or 20)
        low_battery: list[dict[str, Any]] = []
        now = time.monotonic()
        for dev in bt_devs:
            if dev.battery_pct is not None and int(dev.battery_pct) < threshold:
                item = {"name": dev.name, "mac": dev.mac, "battery_pct": int(dev.battery_pct)}
                last_alert = self._last_low_bat_alert.get(dev.mac)
                if last_alert is None or (now - last_alert) >= 600.0:
                    self._last_low_bat_alert[dev.mac] = now
                    item["fresh_alert"] = True
                else:
                    item["fresh_alert"] = False
                low_battery.append(item)

        sig = tuple(sorted((d.mac, bool(d.connected)) for d in bt_devs)) + tuple(
            sorted((u.device_key, bool(u.status == "trusted")) for u in usb_devs)
        )
        changed = force_notify or (self._last_snapshot_sig is not None and sig != self._last_snapshot_sig)
        self._last_snapshot_sig = sig

        payload: dict[str, Any] = {
            "ok": True,
            "reason": reason,
            "changed": changed,
            "bluetooth_count": len(bt_devs),
            "usb_count": len(usb_devs),
            "applied_integrations": applied_count,
            "low_battery": low_battery,
            "chassis_profile": chassis_res.get("active_profile", ""),
            "profile_switched": bool(chassis_res.get("changed", False)),
        }
        if changed or low_battery:
            try:
                self.journal.log_event(
                    "PeripheralWatcher",
                    reason[:48],
                    f"BT={len(bt_devs)}, USB={len(usb_devs)}, auto-integrated={payload['applied_integrations']}, low_bat={len(low_battery)}",
                    "Automatic plug-and-play peripheral check",
                    "warning" if any(b.get("fresh_alert") for b in low_battery) else "ok",
                )
            except Exception as exc:
                log_suppressed(self.journal, "peripheral_watcher_journal", exc)

        if self.on_event is not None and (changed or any(b.get("fresh_alert") for b in low_battery)):
            try:
                self.on_event(payload)
            except Exception as exc:
                log_suppressed(self.journal, "peripheral_watcher_callback", exc)
        return payload

    def _run_loop(self) -> None:
        # Initial baseline snapshot without noisy toast
        try:
            self.process_hotplug_event(reason="startup_baseline", force_notify=False)
        except Exception as exc:
            log_suppressed(self.journal, "peripheral_watcher_baseline", exc)

        udevadm = shutil.which("udevadm") if platform.system() == "Linux" else None
        if udevadm:
            self._run_udev_monitor(udevadm)
            return

        # Cross-platform cooperative fallback loop
        while not self._stop_evt.is_set():
            if self._stop_evt.wait(timeout=15.0):
                break
            try:
                cfg = self.cfg_mgr.load()
                if getattr(cfg, "peripheral_hotplug_watcher_enabled", True):
                    self.process_hotplug_event(reason="periodic_sync", force_notify=False)
            except Exception as exc:
                log_suppressed(self.journal, "peripheral_watcher_poll", exc)

    def _run_udev_monitor(self, udevadm_bin: str) -> None:
        try:
            self._proc = subprocess.Popen(
                [udevadm_bin, "monitor", "--udev", "--subsystem-match=usb", "--subsystem-match=bluetooth"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=_WIN_NO_WINDOW,
            )
        except Exception as exc:
            log_suppressed(self.journal, "udevadm_spawn", exc)
            self._proc = None
            return

        last_trigger = 0.0
        try:
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                if self._stop_evt.is_set():
                    break
                if "UDEV" not in line:
                    continue
                now = time.monotonic()
                if (now - last_trigger) < self.debounce_sec:
                    continue
                last_trigger = now
                if self._stop_evt.wait(timeout=0.35):
                    break
                try:
                    cfg = self.cfg_mgr.load()
                    if getattr(cfg, "peripheral_hotplug_watcher_enabled", True):
                        self.process_hotplug_event(reason="udev_hotplug", force_notify=True)
                except Exception as exc:
                    log_suppressed(self.journal, "udev_hotplug_process", exc)
        finally:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
                self._proc = None
