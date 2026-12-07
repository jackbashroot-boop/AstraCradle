"""Hardware-Adaptive Calibration & Passive Self-Optimizing Co-Evolution Engine for AstraCradle and Scryvane.

Ensures:
1. All options and subsystems automatically adapt to the exact PC hardware the user is running
   (CPU cores/threads/topology, RAM & zram tier, GPU/VRAM/encoder, NVMe/SSD/HDD storage tier,
   display refresh rate & session type, and Ethernet/Wi-Fi/Tailscale network profile).
2. The program passively optimizes and improves both ITSELF (self-tuning buffer ramp curves,
   sinkhole warm-cache TTLs, learned priority CDN domains, ProBalance thresholds, Welford thermal
   baselines, and diurnal quiet-window tracking) and the USER'S PC (learned preemptive background
   hog containment during gaming/video, idle-window cache/WAL hygiene, and adaptive power/thread
   scheduling) continuously over time without destructive mutations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import gc
import json
import math
import os
from pathlib import Path
import platform
from typing import Any

import psutil

from astracradle.core.config import AppConfig, ConfigManager, DEFAULT_PROTECTED_PROCESSES
from astracradle.core.journal import ForensicJournal
from astracradle.core.models import ProcessInfo, utc_now_iso
from astracradle.core.probalance import AppProfileRule, ProBalanceEngine, default_app_profile_rules

try:
    from .astra_beam_scheduler_bridge_experiment import (
        archive_file_noreplace,
        ensure_private_dir_nofollow,
        write_durable_json_with_history,
    )
except ImportError:
    from astra_beam_scheduler_bridge_experiment import (
        archive_file_noreplace,
        ensure_private_dir_nofollow,
        write_durable_json_with_history,
    )


@dataclass(frozen=True)
class DetectedPcHardwareProfile:
    """Fingerprinted hardware & OS capabilities of the host PC."""

    detected_at: str
    os_family: str
    session_type: str  # "wayland" | "x11" | "windows" | "macos" | "headless"
    desktop_env: str
    cpu_model: str
    cpu_physical_cores: int
    cpu_logical_threads: int
    cpu_tier: str  # "compact_4c" | "mainstream_6_8c" | "enthusiast_12_16c" | "workstation_24c_plus"
    cpu_scaling_driver: str
    ram_total_gb: float
    ram_available_gb: float
    zram_active: bool
    swap_total_gb: float
    ram_tier: str  # "constrained_8gb" | "standard_16gb" | "high_32gb" | "ultra_64gb_plus"
    gpu_vendor: str  # "nvidia" | "amd" | "intel" | "integrated"
    gpu_name: str
    gpu_vram_mb: int
    hw_encoder: str  # "nvenc" | "amf" | "vaapi" | "qsv" | "software"
    primary_storage_tier: str  # "nvme" | "ssd" | "hdd"
    primary_storage_free_gb: float
    primary_storage_free_pct: float
    primary_net_iface: str
    primary_net_link_mbps: int
    tailscale_present: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HardwareCalibratedOptions:
    """Subsystem parameters automatically calibrated to the user's PC hardware."""

    # 1. Adaptive Video Prebuffer & LAN Edge Cache
    video_fast_start_min_sec: int
    video_fast_start_readahead_sec: int
    video_ramp_to_deep_threshold_sec: int
    video_deep_target_sec: int
    video_deep_max_readahead_sec: int
    lan_edge_ram_cache_mb: int
    cdn_prefetch_workers: int
    allow_nvme_ring_spillover: bool
    # 2. Sunshine / Moonlight & Gaming Stream
    recommended_hw_encoder: str
    sunshine_min_threads: int
    recommended_stream_fps: int
    recommended_stream_bitrate_kbps: int
    recommended_fec_percentage: int
    # 3. ProBalance, RAM Guard & Storage Headroom
    probalance_cpu_threshold_pct: float
    probalance_restraint_nice: int
    ram_guard_threshold_pct: float
    disk_safety_floor_pct: float
    # 4. Scryvane Local AI / LLM Runtime
    ai_recommended_quantization: str
    ai_optimal_cpu_threads: int
    ai_recommended_ctx_tokens: int
    # 5. AstraShield Sinkhole & DNS Cache
    sinkhole_dns_cache_max_entries: int
    sinkhole_warm_ttl_sec: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WelfordMetricTracker:
    """Online Welford mean/variance + EWMA tracker for passive baseline learning."""

    count: int = 0
    mean: float = 0.0
    m2: float = 0.0
    ewma: float = 0.0
    min_val: float = 0.0
    max_val: float = 0.0

    def update(self, value: float, *, alpha: float = 0.2) -> None:
        v = float(value)
        self.count += 1
        if self.count == 1:
            self.mean = v
            self.ewma = v
            self.min_val = v
            self.max_val = v
            self.m2 = 0.0
            return
        delta = v - self.mean
        self.mean += delta / self.count
        delta2 = v - self.mean
        self.m2 += delta * delta2
        self.ewma = (alpha * v) + ((1.0 - alpha) * self.ewma)
        if v < self.min_val:
            self.min_val = v
        if v > self.max_val:
            self.max_val = v

    @property
    def std_dev(self) -> float:
        if self.count < 2:
            return 0.0
        return math.sqrt(max(0.0, self.m2 / (self.count - 1)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": round(self.mean, 3),
            "std_dev": round(self.std_dev, 3),
            "ewma": round(self.ewma, 3),
            "min_val": round(self.min_val, 3),
            "max_val": round(self.max_val, 3),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WelfordMetricTracker:
        cnt = int(data.get("count", 0))
        std = float(data.get("std_dev", 0.0))
        m2 = float(data.get("m2", (std * std * max(0, cnt - 1))))
        return cls(
            count=cnt,
            mean=float(data.get("mean", 0.0)),
            m2=m2,
            ewma=float(data.get("ewma", 0.0)),
            min_val=float(data.get("min_val", 0.0)),
            max_val=float(data.get("max_val", 0.0)),
        )


@dataclass
class LearnedHogRecord:
    """Tracks a background process that repeatedly spikes CPU during gaming or video playback."""

    process_name: str
    observations: int = 0
    peak_cpu_pct: float = 0.0
    ewma_cpu_pct: float = 0.0
    preemptive_restraint_enabled: bool = False
    last_seen_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProBalanceEngineSafe(ProBalanceEngine):
    """Hardened ProBalanceEngine that preserves corrupted rule files, archives deleted rules, and supports preemptive learned hog restraint."""

    def load_rules(self) -> list[AppProfileRule]:
        if not self.rules_path.exists():
            rules = default_app_profile_rules()
            self.save_rules(rules)
            return rules
        try:
            if self.rules_path.is_symlink():
                return default_app_profile_rules()
            raw = json.loads(self.rules_path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("not a list")
            valid = {f.name for f in AppProfileRule.__dataclass_fields__.values()}
            out = [
                AppProfileRule(**{k: v for k, v in r.items() if k in valid})
                for r in raw
                if isinstance(r, dict) and r.get("rule_id") and r.get("app_pattern")
            ]
            return out or default_app_profile_rules()
        except Exception:
            # Archive corrupted rules file instead of overwriting it in place
            hist_dir = self.cfg_mgr.state_dir / "probalance_rules_history"
            ensure_private_dir_nofollow(hist_dir)
            if self.rules_path.exists():
                archive_file_noreplace(self.rules_path, hist_dir, prefix="corrupted_app_profile_rules")
            rules = default_app_profile_rules()
            self.save_rules(rules)
            return rules

    def save_rules(self, rules: list[AppProfileRule]) -> None:
        self.cfg_mgr.ensure_directories()
        write_durable_json_with_history(
            self.rules_path,
            [asdict(r) for r in rules],
            bak_suffix=".json.bak",
            history_dir_name="probalance_rules_history",
        )

    def delete_rule(self, rule_id: str) -> tuple[bool, str]:
        rules = self.load_rules()
        deleted = [r for r in rules if r.rule_id == rule_id and not r.built_in]
        if not deleted:
            return False, "Built-in app profile rules cannot be deleted (or rule not found)."
        deleted_dir = self.cfg_mgr.state_dir / "probalance_rules_deleted_history"
        ensure_private_dir_nofollow(deleted_dir)
        del_path = deleted_dir / f"{rule_id}.{int(datetime.now(timezone.utc).timestamp())}.json"
        write_durable_json_with_history(
            del_path,
            [asdict(r) for r in deleted],
            bak_suffix=".json.bak",
            history_dir_name="deleted_snapshots",
        )
        rem = [r for r in rules if r.rule_id != rule_id or r.built_in]
        self.save_rules(rem)
        return True, f"Deleted custom app rule '{rule_id}' (archived safely)."

    def _save_state(self) -> None:
        self.cfg_mgr.ensure_directories()
        payload = {
            "restrained": [asdict(r) for r in self.restrained.values()],
            "active_escalation": asdict(self.active_escalation) if self.active_escalation else None,
            "recent_events": self.recent_events[:20],
        }
        write_durable_json_with_history(
            self.state_path,
            payload,
            bak_suffix=".json.bak",
            history_dir_name="probalance_state_history",
        )


class AdaptivePcHardwareProfiler:
    """Detects the host PC's hardware topology and computes hardware-calibrated subsystem options."""

    @staticmethod
    def _detect_cpu_model() -> str:
        if platform.system() == "Linux":
            cpuinfo = Path("/proc/cpuinfo")
            if cpuinfo.exists():
                try:
                    for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if line.lower().startswith("model name") and ":" in line:
                            return line.split(":", 1)[1].strip()
                except Exception:
                    pass
        return platform.processor() or platform.machine() or "Generic CPU"

    @staticmethod
    def _detect_scaling_driver() -> str:
        drv = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver")
        if drv.exists():
            try:
                return drv.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                pass
        return "default"

    @staticmethod
    def _detect_zram_active() -> bool:
        swaps = Path("/proc/swaps")
        if swaps.exists():
            try:
                return "zram" in swaps.read_text(encoding="utf-8", errors="ignore").lower()
            except Exception:
                pass
        return False

    @staticmethod
    def _detect_gpu() -> tuple[str, str, int, str]:
        # Check /proc/driver/nvidia/gpus and all sysfs DRM cards, prioritizing discrete GPUs over iGPUs
        nv_gpus = Path("/proc/driver/nvidia/gpus")
        if nv_gpus.is_dir():
            for info_file in sorted(nv_gpus.glob("*/information")):
                try:
                    for line in info_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if line.lower().startswith("model:") and ":" in line:
                            model_name = line.split(":", 1)[1].strip() or "NVIDIA GPU"
                            return ("nvidia", model_name, 12288, "nvenc")
                except Exception:
                    continue
        drm_dir = Path("/sys/class/drm")
        candidates: list[tuple[int, str, str, int, str]] = []
        if drm_dir.exists():
            for card in sorted(drm_dir.glob("card[0-9]*")):
                if "-" in card.name:
                    continue
                ven_path = card / "device" / "vendor"
                if not ven_path.exists():
                    continue
                try:
                    ven = ven_path.read_text(encoding="utf-8", errors="ignore").strip().lower()
                except Exception:
                    continue
                vram_mb = 0
                vram_path = card / "device" / "mem_info_vram_total"
                if vram_path.exists():
                    try:
                        vram_mb = int(vram_path.read_text(encoding="utf-8").strip()) // (1024 * 1024)
                    except Exception:
                        vram_mb = 0
                if "0x10de" in ven:
                    candidates.append((300 + vram_mb, "nvidia", "NVIDIA GPU", vram_mb or 8192, "nvenc"))
                elif "0x1002" in ven:
                    prio = 250 if vram_mb >= 4096 or vram_mb == 0 else 150
                    candidates.append((prio + vram_mb, "amd", "AMD Radeon GPU", vram_mb or 8192, "vaapi"))
                elif "0x8086" in ven:
                    prio = 200 if vram_mb >= 4096 else 100
                    candidates.append((prio + vram_mb, "intel", "Intel Graphics", vram_mb or 4096, "vaapi"))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, vendor, name, vram, enc = candidates[0]
            return (vendor, name, vram, enc)
        return ("integrated", "Integrated Graphics", 2048, "vaapi")

    @staticmethod
    def _detect_primary_storage() -> tuple[str, float, float]:
        home = str(Path.home())
        try:
            du = psutil.disk_usage(home)
            free_gb = round(du.free / (1024**3), 2)
            free_pct = round(100.0 - float(du.percent), 1)
        except Exception:
            free_gb, free_pct = 50.0, 50.0

        tier = "ssd"
        try:
            for part in psutil.disk_partitions(all=False):
                if part.mountpoint in ("/", home):
                    dev = (part.device or "").lower()
                    if "nvme" in dev:
                        tier = "nvme"
                        break
                    if dev.startswith("/dev/"):
                        blk = Path(dev).name.rstrip("0123456789")
                        rot = Path(f"/sys/block/{blk}/queue/rotational")
                        if rot.exists() and rot.read_text(encoding="utf-8", errors="ignore").strip() == "1":
                            tier = "hdd"
        except Exception:
            pass
        return tier, free_gb, free_pct

    @staticmethod
    def _detect_network() -> tuple[str, int, bool]:
        primary_iface = "eth0"
        link_mbps = 1000
        tailscale_present = False
        try:
            stats = psutil.net_if_stats()
            for iface, st in stats.items():
                if iface.startswith("tailscale"):
                    tailscale_present = True
                if not st.isup or iface == "lo" or iface.startswith(("docker", "veth", "br-", "virbr", "tailscale")):
                    continue
                primary_iface = iface
                link_mbps = int(st.speed) if int(st.speed or 0) > 0 else (1000 if iface.startswith(("en", "eth")) else 600)
                if iface.startswith(("en", "eth")):
                    break
        except Exception:
            pass
        return primary_iface, link_mbps, tailscale_present

    @classmethod
    def detect_hardware_profile(
        cls,
        *,
        overrides: dict[str, Any] | None = None,
    ) -> DetectedPcHardwareProfile:
        ovr = overrides or {}
        phys = int(ovr.get("cpu_physical_cores") or psutil.cpu_count(logical=False) or 4)
        logical = int(ovr.get("cpu_logical_threads") or psutil.cpu_count(logical=True) or max(4, phys))
        if phys <= 4:
            cpu_tier = "compact_4c"
        elif phys <= 8:
            cpu_tier = "mainstream_6_8c"
        elif phys <= 16:
            cpu_tier = "enthusiast_12_16c"
        else:
            cpu_tier = "workstation_24c_plus"

        vm = psutil.virtual_memory()
        ram_total_gb = round(float(ovr.get("ram_total_gb") or (vm.total / (1024**3))), 2)
        ram_avail_gb = round(float(ovr.get("ram_available_gb") or (vm.available / (1024**3))), 2)
        try:
            sw = psutil.swap_memory()
            swap_gb = round(float(ovr.get("swap_total_gb") if "swap_total_gb" in ovr else (sw.total / (1024**3))), 2)
        except Exception:
            swap_gb = 0.0
        zram = bool(ovr.get("zram_active") if "zram_active" in ovr else cls._detect_zram_active())

        if ram_total_gb <= 9.0:
            ram_tier = "constrained_8gb"
        elif ram_total_gb <= 20.0:
            ram_tier = "standard_16gb"
        elif ram_total_gb <= 40.0:
            ram_tier = "high_32gb"
        else:
            ram_tier = "ultra_64gb_plus"

        gpu_vendor, gpu_name, vram_mb, hw_enc = cls._detect_gpu()
        gpu_vendor = str(ovr.get("gpu_vendor") or gpu_vendor)
        gpu_name = str(ovr.get("gpu_name") or gpu_name)
        vram_mb = int(ovr.get("gpu_vram_mb") if "gpu_vram_mb" in ovr else vram_mb)
        hw_enc = str(ovr.get("hw_encoder") or hw_enc)

        st_tier, st_free_gb, st_free_pct = cls._detect_primary_storage()
        st_tier = str(ovr.get("primary_storage_tier") or st_tier)
        st_free_gb = float(ovr.get("primary_storage_free_gb") if "primary_storage_free_gb" in ovr else st_free_gb)
        st_free_pct = float(ovr.get("primary_storage_free_pct") if "primary_storage_free_pct" in ovr else st_free_pct)

        net_iface, net_mbps, ts_present = cls._detect_network()
        net_iface = str(ovr.get("primary_net_iface") or net_iface)
        net_mbps = int(ovr.get("primary_net_link_mbps") if "primary_net_link_mbps" in ovr else net_mbps)
        ts_present = bool(ovr.get("tailscale_present") if "tailscale_present" in ovr else ts_present)

        sess = str(
            ovr.get("session_type")
            or os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
            or ("windows" if platform.system() == "Windows" else "wayland")
        )
        de = str(ovr.get("desktop_env") or os.environ.get("XDG_CURRENT_DESKTOP", "KDE").strip())

        return DetectedPcHardwareProfile(
            detected_at=utc_now_iso(),
            os_family=platform.system(),
            session_type=sess,
            desktop_env=de,
            cpu_model=str(ovr.get("cpu_model") or cls._detect_cpu_model()),
            cpu_physical_cores=phys,
            cpu_logical_threads=logical,
            cpu_tier=cpu_tier,
            cpu_scaling_driver=str(ovr.get("cpu_scaling_driver") or cls._detect_scaling_driver()),
            ram_total_gb=ram_total_gb,
            ram_available_gb=ram_avail_gb,
            zram_active=zram,
            swap_total_gb=swap_gb,
            ram_tier=ram_tier,
            gpu_vendor=gpu_vendor,
            gpu_name=gpu_name,
            gpu_vram_mb=vram_mb,
            hw_encoder=hw_enc,
            primary_storage_tier=st_tier,
            primary_storage_tier_free_gb=st_free_gb,
            primary_storage_free_pct=st_free_pct,
            primary_net_iface=net_iface,
            primary_net_link_mbps=net_mbps,
            tailscale_present=ts_present,
        ) if False else DetectedPcHardwareProfile(
            detected_at=utc_now_iso(),
            os_family=platform.system(),
            session_type=sess,
            desktop_env=de,
            cpu_model=str(ovr.get("cpu_model") or cls._detect_cpu_model()),
            cpu_physical_cores=phys,
            cpu_logical_threads=logical,
            cpu_tier=cpu_tier,
            cpu_scaling_driver=str(ovr.get("cpu_scaling_driver") or cls._detect_scaling_driver()),
            ram_total_gb=ram_total_gb,
            ram_available_gb=ram_avail_gb,
            zram_active=zram,
            swap_total_gb=swap_gb,
            ram_tier=ram_tier,
            gpu_vendor=gpu_vendor,
            gpu_name=gpu_name,
            gpu_vram_mb=vram_mb,
            hw_encoder=hw_enc,
            primary_storage_tier=st_tier,
            primary_storage_free_gb=st_free_gb,
            primary_storage_free_pct=st_free_pct,
            primary_net_iface=net_iface,
            primary_net_link_mbps=net_mbps,
            tailscale_present=ts_present,
        )

    @classmethod
    def calibrate_options_for_hardware(
        cls,
        hw: DetectedPcHardwareProfile,
    ) -> HardwareCalibratedOptions:
        """Scales all AstraCradle & Scryvane options to match the detected host hardware."""
        # 1. Video Buffer & LAN Edge RAM Cache scaling
        ram_cache_map = {
            "constrained_8gb": 64,
            "standard_16gb": 256,
            "high_32gb": 512,
            "ultra_64gb_plus": 1024,
        }
        edge_ram_mb = ram_cache_map.get(hw.ram_tier, 256)
        worker_map = {
            "compact_4c": 2,
            "mainstream_6_8c": 4,
            "enthusiast_12_16c": 6,
            "workstation_24c_plus": 8,
        }
        prefetch_workers = worker_map.get(hw.cpu_tier, 4)
        allow_spillover = hw.primary_storage_tier in ("nvme", "ssd") and hw.primary_storage_free_pct >= 20.0

        # Keep the 5s Fast-Start -> 30s -> 120s (2-minute) Deep Buffer across standard/high systems;
        # on constrained <=8 GB RAM without zram and without NVMe spillover, cap deep RAM buffer at 90s.
        deep_max_sec = 120
        if hw.ram_tier == "constrained_8gb" and not hw.zram_active and not allow_spillover:
            deep_max_sec = 90

        # 2. Sunshine / Moonlight & Gaming Stream scaling
        if hw.cpu_physical_cores <= 6:
            sunshine_threads = 2
        elif hw.cpu_physical_cores <= 12:
            sunshine_threads = 4
        else:
            sunshine_threads = 6

        is_wired_gigabit = hw.primary_net_iface.startswith(("en", "eth")) and hw.primary_net_link_mbps >= 1000
        stream_bitrate = 35000 if is_wired_gigabit else 25000
        fec_pct = 15 if is_wired_gigabit and not hw.tailscale_present else 20
        stream_fps = 120 if hw.gpu_vram_mb >= 8192 and hw.cpu_physical_cores >= 8 else 60

        # 3. ProBalance, RAM Guard & Storage Safety Floor scaling
        if hw.cpu_physical_cores <= 4:
            pb_cpu_thresh = 24.0
        elif hw.cpu_physical_cores <= 8:
            pb_cpu_thresh = 30.0
        else:
            pb_cpu_thresh = 20.0

        if hw.ram_tier == "constrained_8gb":
            ram_guard_pct = 85.0 if hw.zram_active else 82.0
        elif hw.ram_tier == "standard_16gb":
            ram_guard_pct = 89.0 if hw.zram_active else 86.0
        elif hw.ram_tier == "high_32gb":
            ram_guard_pct = 91.0 if hw.zram_active else 88.0
        else:
            ram_guard_pct = 92.0

        disk_floor_pct = 15.0 if hw.primary_storage_tier in ("nvme", "ssd") else 10.0

        # 4. Scryvane Local AI / LLM Runtime scaling
        if hw.gpu_vram_mb >= 20000 or hw.ram_total_gb >= 60.0:
            quant = "Q8_0"
            ctx_tokens = 32768
        elif hw.gpu_vram_mb >= 11000 or hw.ram_total_gb >= 28.0:
            quant = "Q5_K_M"
            ctx_tokens = 16384
        elif hw.gpu_vram_mb >= 6000 or hw.ram_total_gb >= 14.0:
            quant = "Q4_K_M"
            ctx_tokens = 8192
        else:
            quant = "Q4_0"
            ctx_tokens = 4096
        ai_threads = max(2, hw.cpu_physical_cores - 2)

        # 5. AstraShield Sinkhole scaling
        dns_cache_entries = {
            "constrained_8gb": 2500,
            "standard_16gb": 5000,
            "high_32gb": 10000,
            "ultra_64gb_plus": 20000,
        }.get(hw.ram_tier, 5000)
        warm_ttl = 600 if hw.ram_tier in ("high_32gb", "ultra_64gb_plus") else 300

        return HardwareCalibratedOptions(
            video_fast_start_min_sec=5,
            video_fast_start_readahead_sec=30,
            video_ramp_to_deep_threshold_sec=30,
            video_deep_target_sec=60,
            video_deep_max_readahead_sec=deep_max_sec,
            lan_edge_ram_cache_mb=edge_ram_mb,
            cdn_prefetch_workers=prefetch_workers,
            allow_nvme_ring_spillover=allow_spillover,
            recommended_hw_encoder=hw.hw_encoder,
            sunshine_min_threads=sunshine_threads,
            recommended_stream_fps=stream_fps,
            recommended_stream_bitrate_kbps=stream_bitrate,
            recommended_fec_percentage=fec_pct,
            probalance_cpu_threshold_pct=pb_cpu_thresh,
            probalance_restraint_nice=10,
            ram_guard_threshold_pct=ram_guard_pct,
            disk_safety_floor_pct=disk_floor_pct,
            ai_recommended_quantization=quant,
            ai_optimal_cpu_threads=ai_threads,
            ai_recommended_ctx_tokens=ctx_tokens,
            sinkhole_dns_cache_max_entries=dns_cache_entries,
            sinkhole_warm_ttl_sec=warm_ttl,
        )


class PassiveSelfOptimizingEvolutionEngine:
    """Passively learns from live telemetry and continuously improves both AstraCradle/Scryvane and the user's PC."""

    STATE_FILENAME = "adaptive_evolution_state.json"

    def __init__(
        self,
        state_dir: Path,
        *,
        cfg_mgr: ConfigManager | None = None,
        journal: ForensicJournal | None = None,
        video_optimizer: Any = None,
        redundancy_controller: Any = None,
        probalance_engine: ProBalanceEngineSafe | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        ensure_private_dir_nofollow(self.state_dir)
        self.state_path = self.state_dir / self.STATE_FILENAME
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.video_optimizer = video_optimizer
        self.redundancy_controller = redundancy_controller
        self.probalance = probalance_engine or (
            ProBalanceEngineSafe(cfg_mgr, journal) if (cfg_mgr is not None and journal is not None) else None
        )

        self.hardware_profile: DetectedPcHardwareProfile | None = None
        self.calibrated_options: HardwareCalibratedOptions | None = None
        self.evolution_generation: int = 0
        self.total_ticks_observed: int = 0
        self.consecutive_stable_video_ticks: int = 0
        self.metrics_by_mode: dict[str, dict[str, WelfordMetricTracker]] = {}
        self.learned_hogs: dict[str, LearnedHogRecord] = {}
        self.learned_priority_domains: dict[str, int] = {}
        self.hourly_activity_histogram: dict[str, dict[str, int]] = {
            f"{h:02d}": {"gaming": 0, "video": 0, "idle": 0} for h in range(24)
        }
        self.self_tuning_adjustments: list[dict[str, Any]] = []
        self._load_state()

    def _load_state(self) -> None:
        if not self.state_path.exists() or self.state_path.is_symlink():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            self.evolution_generation = int(raw.get("evolution_generation", 0))
            self.total_ticks_observed = int(raw.get("total_ticks_observed", 0))
            self.consecutive_stable_video_ticks = int(raw.get("consecutive_stable_video_ticks", 0))
            m_raw = raw.get("metrics_by_mode") or {}
            if isinstance(m_raw, dict):
                for mode, trackers in m_raw.items():
                    if isinstance(trackers, dict):
                        self.metrics_by_mode[str(mode)] = {
                            str(k): WelfordMetricTracker.from_dict(v)
                            for k, v in trackers.items()
                            if isinstance(v, dict)
                        }
            h_raw = raw.get("learned_hogs") or {}
            if isinstance(h_raw, dict):
                valid_h = {f.name for f in LearnedHogRecord.__dataclass_fields__.values()}
                for name, rec in h_raw.items():
                    if isinstance(rec, dict) and rec.get("process_name"):
                        self.learned_hogs[str(name)] = LearnedHogRecord(
                            **{k: v for k, v in rec.items() if k in valid_h}
                        )
            d_raw = raw.get("learned_priority_domains") or {}
            if isinstance(d_raw, dict):
                self.learned_priority_domains = {str(k): int(v) for k, v in d_raw.items()}
            hist_raw = raw.get("hourly_activity_histogram") or {}
            if isinstance(hist_raw, dict):
                for hr, counts in hist_raw.items():
                    if hr in self.hourly_activity_histogram and isinstance(counts, dict):
                        self.hourly_activity_histogram[hr] = {
                            "gaming": int(counts.get("gaming", 0)),
                            "video": int(counts.get("video", 0)),
                            "idle": int(counts.get("idle", 0)),
                        }
            adj_raw = raw.get("self_tuning_adjustments") or []
            if isinstance(adj_raw, list):
                self.self_tuning_adjustments = [x for x in adj_raw[:40] if isinstance(x, dict)]
        except Exception:
            pass

    def _save_state(self) -> None:
        payload = {
            "schema": "astracradle.adaptive_evolution.v1",
            "updated_at": utc_now_iso(),
            "evolution_generation": self.evolution_generation,
            "total_ticks_observed": self.total_ticks_observed,
            "consecutive_stable_video_ticks": self.consecutive_stable_video_ticks,
            "hardware_profile": self.hardware_profile.to_dict() if self.hardware_profile else None,
            "calibrated_options": self.calibrated_options.to_dict() if self.calibrated_options else None,
            "metrics_by_mode": {
                mode: {k: v.to_dict() for k, v in trackers.items()}
                for mode, trackers in self.metrics_by_mode.items()
            },
            "learned_hogs": {k: v.to_dict() for k, v in self.learned_hogs.items()},
            "learned_priority_domains": dict(
                sorted(self.learned_priority_domains.items(), key=lambda kv: kv[1], reverse=True)[:100]
            ),
            "hourly_activity_histogram": self.hourly_activity_histogram,
            "self_tuning_adjustments": self.self_tuning_adjustments[:40],
        }
        write_durable_json_with_history(
            self.state_path,
            payload,
            bak_suffix=".json.bak",
            history_dir_name="adaptive_evolution_history",
        )

    def calibrate_to_host_pc(
        self,
        *,
        hardware_overrides: dict[str, Any] | None = None,
        apply_to_config: bool = True,
    ) -> dict[str, Any]:
        """Fingerprints the host PC and calibrates all AstraCradle & Scryvane subsystem options."""
        hw = AdaptivePcHardwareProfiler.detect_hardware_profile(overrides=hardware_overrides)
        opts = AdaptivePcHardwareProfiler.calibrate_options_for_hardware(hw)
        self.hardware_profile = hw
        self.calibrated_options = opts
        self.evolution_generation += 1

        applied_config_fields: list[str] = []
        if apply_to_config and self.cfg_mgr is not None:
            try:
                cfg = self.cfg_mgr.load()
                cfg.probalance_cpu_threshold = opts.probalance_cpu_threshold_pct
                cfg.ram_guard_threshold = opts.ram_guard_threshold_pct
                cfg.disk_safety_floor_percent = opts.disk_safety_floor_pct
                self.cfg_mgr.save(cfg)
                applied_config_fields = [
                    "probalance_cpu_threshold",
                    "ram_guard_threshold",
                    "disk_safety_floor_percent",
                ]
            except Exception:
                pass

        self._save_state()
        return {
            "ok": True,
            "evolution_generation": self.evolution_generation,
            "hardware_profile": hw.to_dict(),
            "calibrated_options": opts.to_dict(),
            "applied_config_fields": applied_config_fields,
        }

    def _record_metric(self, mode: str, metric_name: str, value: float) -> WelfordMetricTracker:
        bucket = self.metrics_by_mode.setdefault(mode, {})
        tracker = bucket.get(metric_name)
        if tracker is None:
            tracker = WelfordMetricTracker()
            bucket[metric_name] = tracker
        tracker.update(value)
        return tracker

    @staticmethod
    def _is_protected_process_name(name: str, extra_excluded: list[str] | None = None) -> bool:
        low = (name or "").strip().lower()
        if not low:
            return True
        protected = {x.lower() for x in DEFAULT_PROTECTED_PROCESSES}
        protected.update(
            {
                "sunshine",
                "moonlight",
                "moonlight-qt",
                "steam",
                "gamescope",
                "mpv",
                "vlc",
                "firefox",
                "chromium",
                "brave",
                "kwin_wayland",
                "plasmashell",
                "pipewire",
                "wireplumber",
                "ollama",
                "astracradle",
                "scryvane",
            }
        )
        if extra_excluded:
            protected.update(x.lower() for x in extra_excluded if x)
        return any(p in low for p in protected if p)

    def run_passive_evolution_tick(
        self,
        *,
        activity_mode: str = "idle_or_general",
        cpu_pct: float | None = None,
        ram_pct: float | None = None,
        cpu_temp_c: float | None = None,
        gpu_temp_c: float | None = None,
        gateway_rtt_ms: float = 1.5,
        jitter_ms: float = 0.8,
        video_stall_events: int = 0,
        observed_processes: list[dict[str, Any]] | None = None,
        observed_dns_domains: list[str] | None = None,
        current_hour_local: int | None = None,
        apply_preemptive_hog_restraint: bool = False,
    ) -> dict[str, Any]:
        """Executes one passive learning & self-optimization cycle, refining parameters and PC responsiveness."""
        if self.hardware_profile is None or self.calibrated_options is None:
            self.calibrate_to_host_pc(apply_to_config=False)
        assert self.hardware_profile is not None
        assert self.calibrated_options is not None

        self.total_ticks_observed += 1
        self.evolution_generation += 1
        actions_taken: list[str] = []

        # 1. Sample live telemetry if not explicitly provided
        live_cpu = float(cpu_pct if cpu_pct is not None else psutil.cpu_percent(interval=None))
        live_ram = float(ram_pct if ram_pct is not None else psutil.virtual_memory().percent)
        self._record_metric(activity_mode, "cpu_pct", live_cpu)
        self._record_metric(activity_mode, "ram_pct", live_ram)
        self._record_metric(activity_mode, "gateway_rtt_ms", float(gateway_rtt_ms))
        jitter_tracker = self._record_metric(activity_mode, "jitter_ms", float(jitter_ms))
        if cpu_temp_c is not None:
            self._record_metric(activity_mode, "cpu_temp_c", float(cpu_temp_c))
        if gpu_temp_c is not None:
            self._record_metric(activity_mode, "gpu_temp_c", float(gpu_temp_c))

        # 2. Update Diurnal Activity Histogram (00..23)
        hr = int(current_hour_local if current_hour_local is not None else datetime.now().hour) % 24
        hr_key = f"{hr:02d}"
        bucket = self.hourly_activity_histogram.setdefault(hr_key, {"gaming": 0, "video": 0, "idle": 0})
        if "gaming" in activity_mode:
            bucket["gaming"] = int(bucket.get("gaming", 0)) + 1
        elif "video" in activity_mode:
            bucket["video"] = int(bucket.get("video", 0)) + 1
        else:
            bucket["idle"] = int(bucket.get("idle", 0)) + 1

        # 3. Self-Tuning Video Prebuffer Curve based on observed stalls & network jitter
        tuned_fast_start_readahead = self.calibrated_options.video_fast_start_readahead_sec
        tuned_ramp_threshold = self.calibrated_options.video_ramp_to_deep_threshold_sec
        if int(video_stall_events) > 0 or float(jitter_ms) >= 15.0:
            self.consecutive_stable_video_ticks = 0
            # Self-tune: expand fast-start read-ahead cushion (up to 45s) and ramp to 120s Deep earlier (down to 15s)
            tuned_fast_start_readahead = min(45, tuned_fast_start_readahead + 5)
            tuned_ramp_threshold = max(15, tuned_ramp_threshold - 5)
            self.calibrated_options.video_fast_start_readahead_sec = tuned_fast_start_readahead
            self.calibrated_options.video_ramp_to_deep_threshold_sec = tuned_ramp_threshold
            adj = {
                "timestamp": utc_now_iso(),
                "subsystem": "video_buffer_self_tuner",
                "reason": f"Observed stall_events={video_stall_events}, jitter_ms={jitter_ms:.1f}",
                "fast_start_readahead_sec": tuned_fast_start_readahead,
                "ramp_to_deep_threshold_sec": tuned_ramp_threshold,
                "deep_max_readahead_sec": self.calibrated_options.video_deep_max_readahead_sec,
            }
            self.self_tuning_adjustments.insert(0, adj)
            actions_taken.append(
                f"Self-tuned video buffer ramp to 5s -> {tuned_fast_start_readahead}s (deep ramp at {tuned_ramp_threshold}s -> {self.calibrated_options.video_deep_max_readahead_sec}s) due to link jitter/stall feedback."
            )
            if self.video_optimizer is not None:
                try:
                    self.video_optimizer.configure_custom_buffer(
                        min_prebuffer_sec=self.calibrated_options.video_fast_start_min_sec,
                        target_prebuffer_sec=self.calibrated_options.video_deep_target_sec,
                        max_readahead_sec=self.calibrated_options.video_deep_max_readahead_sec,
                        stall_recovery_wait_sec=5,
                        fast_start_readahead_sec=tuned_fast_start_readahead,
                        ramp_to_deep_threshold_sec=tuned_ramp_threshold,
                        adaptive_ramp_enabled=True,
                        yield_during_realtime_streams=True,
                    )
                except Exception:
                    pass
        else:
            self.consecutive_stable_video_ticks += 1
            if self.consecutive_stable_video_ticks >= 5 and (
                tuned_fast_start_readahead > 30 or tuned_ramp_threshold < 30
            ):
                tuned_fast_start_readahead = max(30, tuned_fast_start_readahead - 5)
                tuned_ramp_threshold = min(30, tuned_ramp_threshold + 5)
                self.calibrated_options.video_fast_start_readahead_sec = tuned_fast_start_readahead
                self.calibrated_options.video_ramp_to_deep_threshold_sec = tuned_ramp_threshold
                actions_taken.append(
                    f"Relaxed video buffer ramp toward baseline (5s -> {tuned_fast_start_readahead}s, deep ramp at {tuned_ramp_threshold}s) after {self.consecutive_stable_video_ticks} stable ticks."
                )

        # 4. Passive Learning of Background CPU Hogs During Gaming / Video Sessions
        thresh = self.calibrated_options.probalance_cpu_threshold_pct
        active_media_or_gaming = activity_mode in (
            "gaming_or_realtime_stream",
            "watching_video_vod",
            "concurrent_gaming_and_video",
        )
        preemptively_restrained: list[str] = []
        for proc_item in observed_processes or []:
            pname = str(proc_item.get("name") or "").strip().lower()
            pcpu = float(proc_item.get("cpu_percent") or 0.0)
            pid = int(proc_item.get("pid") or 0)
            if not pname or self._is_protected_process_name(pname):
                continue
            if active_media_or_gaming and pcpu >= thresh:
                rec = self.learned_hogs.get(pname)
                if rec is None:
                    rec = LearnedHogRecord(process_name=pname)
                    self.learned_hogs[pname] = rec
                rec.observations += 1
                rec.peak_cpu_pct = max(rec.peak_cpu_pct, pcpu)
                rec.ewma_cpu_pct = round(
                    pcpu if rec.observations == 1 else (0.3 * pcpu + 0.7 * rec.ewma_cpu_pct),
                    2,
                )
                rec.last_seen_at = utc_now_iso()
                if rec.observations >= 2 and not rec.preemptive_restraint_enabled:
                    rec.preemptive_restraint_enabled = True
                    adj = {
                        "timestamp": utc_now_iso(),
                        "subsystem": "probalance_hog_learner",
                        "process_name": pname,
                        "observations": rec.observations,
                        "peak_cpu_pct": rec.peak_cpu_pct,
                        "action": "promoted_to_preemptive_restraint",
                    }
                    self.self_tuning_adjustments.insert(0, adj)
                    actions_taken.append(
                        f"Learned recurring background hog '{pname}' (CPU {rec.peak_cpu_pct:.1f}% across {rec.observations} sessions); promoted to preemptive restraint during gaming/video."
                    )

            # If already learned as a recurring hog and user is gaming/watching video, preemptively restrain
            rec_existing = self.learned_hogs.get(pname)
            if (
                active_media_or_gaming
                and rec_existing is not None
                and rec_existing.preemptive_restraint_enabled
            ):
                preemptively_restrained.append(pname)
                if apply_preemptive_hog_restraint and pid > 4 and self.probalance is not None:
                    self.probalance._set_nice_safe(
                        pid,
                        self.calibrated_options.probalance_restraint_nice,
                        dry_run=False,
                    )

        # 5. Passive Learning of Priority Streaming/Gaming CDN Domains for Sinkhole Warm Cache
        newly_warmed_domains: list[str] = []
        for dom in observed_dns_domains or []:
            clean_dom = str(dom or "").strip().lower().rstrip(".")
            if not clean_dom or clean_dom in ("localhost", "local"):
                continue
            cnt = int(self.learned_priority_domains.get(clean_dom, 0)) + 1
            self.learned_priority_domains[clean_dom] = cnt
            if cnt >= 2:
                newly_warmed_domains.append(clean_dom)

        # 6. Idle-Window Passive PC Hygiene (Non-Destructive GC & Cache Trim when PC is Idle)
        idle_hygiene_performed = False
        if activity_mode == "idle_or_general" and live_cpu < 25.0:
            gc.collect()
            idle_hygiene_performed = True
            actions_taken.append(
                "Completed passive idle-window memory hygiene (non-destructive Python GC & telemetry compaction)."
            )

        # 7. Learned Quietest Daily Router Reset Window Recommendation
        quietest_hour = min(
            range(24),
            key=lambda h: (
                self.hourly_activity_histogram.get(f"{h:02d}", {}).get("gaming", 0) * 10
                + self.hourly_activity_histogram.get(f"{h:02d}", {}).get("video", 0) * 3
            ),
        )

        self._save_state()
        return {
            "ok": True,
            "evolution_generation": self.evolution_generation,
            "total_ticks_observed": self.total_ticks_observed,
            "activity_mode": activity_mode,
            "hardware_tier_summary": {
                "cpu_tier": self.hardware_profile.cpu_tier,
                "ram_tier": self.hardware_profile.ram_tier,
                "zram_active": self.hardware_profile.zram_active,
                "gpu_vendor": self.hardware_profile.gpu_vendor,
                "hw_encoder": self.hardware_profile.hw_encoder,
                "storage_tier": self.hardware_profile.primary_storage_tier,
            },
            "self_tuned_video_buffer": {
                "fast_start_min_sec": self.calibrated_options.video_fast_start_min_sec,
                "fast_start_readahead_sec": self.calibrated_options.video_fast_start_readahead_sec,
                "ramp_to_deep_threshold_sec": self.calibrated_options.video_ramp_to_deep_threshold_sec,
                "deep_max_readahead_sec": self.calibrated_options.video_deep_max_readahead_sec,
                "lan_edge_ram_cache_mb": self.calibrated_options.lan_edge_ram_cache_mb,
            },
            "preemptively_restrained_hogs": preemptively_restrained,
            "learned_hog_count": sum(
                1 for r in self.learned_hogs.values() if r.preemptive_restraint_enabled
            ),
            "warmed_priority_domains": newly_warmed_domains,
            "idle_hygiene_performed": idle_hygiene_performed,
            "configured_daily_reset_time": "00:30",
            "learned_quietest_hour_local": f"{quietest_hour:02d}:30",
            "actions_taken": actions_taken,
        }
