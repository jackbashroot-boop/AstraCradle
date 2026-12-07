"""Hardened Astra PipelineEngineSafe, ScriptAndPresetPackManagerSafe, InterruptAndDpcGuardSafe, DeviceRegistryManagerSafe, MicroBenchmarkSafe, and PeripheralDriverManagerSafe."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
from typing import Any

from astracradle.core.config import AppConfig, ConfigManager
from astracradle.core.hardware_library import HardwareLibraryManager, PriorityPreset
from astracradle.core.journal import ForensicJournal
from astracradle.core.latency_guard import (
    InterruptAffinityRule,
    InterruptAndDpcGuard,
    default_interrupt_rules,
)
from astracradle.core.mobile_continuity import DesignatedDevice, DeviceRegistryManager
from astracradle.core.models import ProcessInfo, utc_now_iso
from astracradle.core.os_adapters import BaseOSAdapter
from astracradle.core.perf_guardian import BenchmarkResult, MicroBenchmark
from astracradle.core.peripheral_drivers import PeripheralDriverIntegrator as PeripheralDriverManager
from astracradle.core.pipelines import (
    OptimizationPipeline,
    PipelineEngine,
    PipelineStage,
    ScriptAndPresetPackManager,
    default_pipelines,
)
try:
    from .astra_crash_and_catalogs_experiment import _move_file_noreplace_with_seq
    from .astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from .astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )
    from .desktop_stores_experiment import rename_noreplace as _rename_noreplace
except ImportError:
    from astra_crash_and_catalogs_experiment import _move_file_noreplace_with_seq
    from astra_network_and_micro_agents_experiment import (
        StateStoreSecurityError,
        _ensure_safe_dir,
        _fsync_dir,
        _read_regular_file_nofollow,
        _write_exclusive_bytes,
    )
    from astra_settings_and_instance_experiment import (
        _archive_bytes_exclusively,
        atomic_write_json_safe,
    )
    from desktop_stores_experiment import rename_noreplace as _rename_noreplace


class PipelineEngineSafe(PipelineEngine):
    """Hardened PipelineEngine that never overwrites a corrupted `pipelines.json` on load,
    archives deleted pipelines and prior generations, and gates `poll_local_hook_trigger()`
    behind `user_approved=True` (forcing `dry_run=True` when unapproved) with zero `unlink` calls."""

    def load_pipelines(self) -> list[OptimizationPipeline]:
        try:
            st = os.lstat(self.pipelines_path)
        except FileNotFoundError:
            pipes = default_pipelines()
            self.save_pipelines(pipes)
            return pipes
        except OSError:
            return default_pipelines()

        if not stat.S_ISREG(st.st_mode):
            return default_pipelines()

        try:
            raw_bytes = _read_regular_file_nofollow(self.pipelines_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("pipelines.json not a list")
            out: list[OptimizationPipeline] = []
            for item in raw:
                if not isinstance(item, dict) or not item.get("pipeline_id"):
                    continue
                stages = [
                    PipelineStage(
                        stage_type=str(st_item.get("stage_type", "notify")),
                        label=str(st_item.get("label", "Stage")),
                        params=st_item.get("params") if isinstance(st_item.get("params"), dict) else {},
                        enabled=bool(st_item.get("enabled", True)),
                        condition=str(st_item.get("condition", "always")),
                        condition_value=float(st_item.get("condition_value", 75.0)),
                    )
                    for st_item in (item.get("stages") or [])
                    if isinstance(st_item, dict)
                ]
                out.append(
                    OptimizationPipeline(
                        pipeline_id=str(item["pipeline_id"]),
                        name=str(item.get("name", item["pipeline_id"])),
                        description=str(item.get("description", "")),
                        trigger_mode=str(item.get("trigger_mode", "manual")),
                        stages=stages,
                        built_in=bool(item.get("built_in", False)),
                        last_run_at=item.get("last_run_at"),
                    )
                )
            return out or default_pipelines()
        except Exception:
            # Never overwrite the user's corrupted pipelines.json during a read/load!
            return default_pipelines()

    def save_pipelines(self, pipes: list[OptimizationPipeline]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.pipelines_path,
            [asdict(p) for p in pipes],
            history_dir=self.cfg_mgr.state_dir / "pipelines_history",
            chmod_0600=True,
        )

    def delete_pipeline(self, pipeline_id: str) -> tuple[bool, str]:
        pipes = self.load_pipelines()
        removed = [p for p in pipes if p.pipeline_id == pipeline_id and not p.built_in]
        remaining = [p for p in pipes if p.pipeline_id != pipeline_id or p.built_in]
        if not removed:
            return False, "Built-in pipelines cannot be deleted (or pipeline not found)."
        deleted_dir = self.cfg_mgr.state_dir / "pipelines_deleted_history"
        for p in removed:
            _archive_bytes_exclusively(
                deleted_dir,
                f"deleted_{p.pipeline_id}",
                (json.dumps(asdict(p), indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
        self.save_pipelines(remaining)
        self.journal.log_event(
            "PipelineEngine",
            f"delete_{pipeline_id}",
            f"Archived and deleted custom pipeline '{pipeline_id}'",
            "User removed custom pipeline",
            "ok",
        )
        return True, f"Deleted custom pipeline '{pipeline_id}'."

    def poll_local_hook_trigger(
        self,
        adapter: BaseOSAdapter,
        config: AppConfig,
        processes: list[ProcessInfo],
        *,
        user_approved: bool = False,
    ) -> str | None:
        """Safe local file-drop IPC connector that archives trigger.json via RENAME_NOREPLACE
        and forces dry_run=True unless `user_approved=True`."""
        try:
            st = os.lstat(self.hook_trigger_path)
        except FileNotFoundError:
            return None
        processed_dir = self.hooks_dir / "processed"
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise StateStoreSecurityError(f"Refusing non-regular or foreign hook trigger: {self.hook_trigger_path}")

        try:
            raw_bytes = _read_regular_file_nofollow(self.hook_trigger_path)
            _move_file_noreplace_with_seq(self.hook_trigger_path, processed_dir)
            data = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(data, dict):
                return None
            effective_dry_run = True if not user_approved else bool(data.get("dry_run", False))
            approval_tag = "" if user_approved else " [DRY-RUN ENFORCED: unapproved hook]"
            if data.get("pipeline_id"):
                _, msg, _ = self.run_pipeline(
                    str(data["pipeline_id"]),
                    adapter,
                    config,
                    processes,
                    dry_run=effective_dry_run,
                )
                return f"Local Hook{approval_tag} -> {msg}"
            if data.get("preset_id"):
                presets = {p.preset_id: p for p in self.hw_mgr.load_presets()}
                pr = presets.get(str(data["preset_id"]))
                if pr:
                    _, msg = self.hw_mgr.apply_preset(pr, config, dry_run=effective_dry_run)
                    return f"Local Hook{approval_tag} -> {msg}"
        except Exception:
            if self.hook_trigger_path.exists():
                _move_file_noreplace_with_seq(self.hook_trigger_path, processed_dir)
        return None


class ScriptAndPresetPackManagerSafe(ScriptAndPresetPackManager):
    """Hardened ScriptAndPresetPackManager that publishes exported packs via `O_EXCL` + `RENAME_NOREPLACE`
    (never overwriting an existing destination file) and validates imported packs via `O_NOFOLLOW`."""

    @staticmethod
    def export_pack(
        dest_path: Path,
        config: AppConfig,
        presets: list[PriorityPreset],
        pipelines: list[OptimizationPipeline],
    ) -> Path:
        if not dest_path.is_absolute():
            raise StateStoreSecurityError(f"Export destination must be an absolute path: {dest_path}")
        _ensure_safe_dir(dest_path.parent)
        if dest_path.exists() or dest_path.is_symlink():
            raise FileExistsError(f"Refusing to overwrite existing export destination: {dest_path}")

        body = {
            "format": "astracradle-pack-v1",
            "exported_at": utc_now_iso(),
            "auto_detect_rules": config.auto_detect_rules,
            "presets": [asdict(p) for p in presets if not p.built_in] or [asdict(presets[0])],
            "pipelines": [asdict(pl) for pl in pipelines if not pl.built_in] or [asdict(pipelines[0])],
        }
        canonical = json.dumps(body, sort_keys=True).encode("utf-8")
        pack = {"payload": body, "sha256": hashlib.sha256(canonical).hexdigest()}
        encoded = (json.dumps(pack, indent=2, sort_keys=True) + "\n").encode("utf-8")

        while True:
            tmp_path = dest_path.parent / f".{dest_path.name}.{secrets.token_hex(8)}.tmp"
            try:
                _write_exclusive_bytes(tmp_path, encoded)
                break
            except FileExistsError:
                continue

        _rename_noreplace(tmp_path, dest_path)
        _fsync_dir(dest_path.parent)
        return dest_path

    @staticmethod
    def import_pack(
        src_path: Path,
        hw_mgr: HardwareLibraryManager,
        pipe_mgr: PipelineEngine,
        config: AppConfig,
    ) -> tuple[bool, str]:
        try:
            raw_bytes = _read_regular_file_nofollow(src_path)
            pack = json.loads(raw_bytes.decode("utf-8"))
            payload = pack.get("payload")
            expected = str(pack.get("sha256") or "")
            if not isinstance(payload, dict) or payload.get("format") != "astracradle-pack-v1":
                return False, "Invalid AstraCradle pack format."
            actual = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
            if not expected or actual != expected:
                return False, "Pack rejected: SHA-256 verification failed."
        except Exception as exc:
            return False, f"Failed to safely read pack: {exc}"
        return ScriptAndPresetPackManager.import_pack(src_path, hw_mgr, pipe_mgr, config)


class InterruptAndDpcGuardSafe(InterruptAndDpcGuard):
    """Hardened InterruptAndDpcGuard that never overwrites a corrupted `interrupt_rules.json` on load
    and archives prior generations and deleted custom rules."""

    def load_rules(self) -> list[InterruptAffinityRule]:
        try:
            st = os.lstat(self.rules_path)
        except FileNotFoundError:
            rules = default_interrupt_rules()
            self.save_rules(rules)
            return rules
        except OSError:
            return default_interrupt_rules()

        if not stat.S_ISREG(st.st_mode):
            return default_interrupt_rules()

        try:
            raw_bytes = _read_regular_file_nofollow(self.rules_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("not a list")
            valid = {f.name for f in InterruptAffinityRule.__dataclass_fields__.values()}
            out = [
                InterruptAffinityRule(**{k: v for k, v in r.items() if k in valid})
                for r in raw
                if isinstance(r, dict) and r.get("rule_id") and r.get("device_label")
            ]
            return out or default_interrupt_rules()
        except Exception:
            # Never overwrite the user's corrupted interrupt_rules.json during a read/load!
            return default_interrupt_rules()

    def save_rules(self, rules: list[InterruptAffinityRule]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.rules_path,
            [asdict(r) for r in rules],
            history_dir=self.cfg_mgr.state_dir / "interrupt_rules_history",
            chmod_0600=True,
        )

    def delete_rule(self, rule_id: str) -> tuple[bool, str]:
        rules = self.load_rules()
        removed = [r for r in rules if r.rule_id == rule_id and not r.built_in]
        rem = [r for r in rules if r.rule_id != rule_id or r.built_in]
        if not removed:
            return False, "Built-in interrupt affinity rules cannot be deleted (or rule not found)."
        deleted_dir = self.cfg_mgr.state_dir / "interrupt_rules_deleted_history"
        for r in removed:
            _archive_bytes_exclusively(
                deleted_dir,
                f"deleted_{r.rule_id}",
                (json.dumps(asdict(r), indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
        self.save_rules(rem)
        self.journal.log_event(
            "InterruptDpcGuard",
            f"delete_rule_{rule_id}",
            f"Archived and deleted custom interrupt rule '{rule_id}'",
            "User removed custom interrupt affinity policy",
            "ok",
        )
        return True, f"Deleted custom interrupt rule '{rule_id}'."


class DeviceRegistryManagerSafe(DeviceRegistryManager):
    """Hardened DeviceRegistryManager that preserves the previous `devices_registry.json` generation
    into `devices_registry.json.bak` and `devices_registry_history/`, archives deleted devices,
    preserves corrupted files during `verify_and_repair()`, and gates `launch_designated_program()`
    behind `user_approved=True`."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal | None = None) -> None:
        super().__init__(cfg_mgr, journal)
        self.history_dir = cfg_mgr.state_dir / "devices_registry_history"
        self.deleted_history_dir = cfg_mgr.state_dir / "devices_deleted_history"

    def load_devices(self) -> list[DesignatedDevice]:
        for candidate in (self.registry_path, self.backup_path):
            try:
                st = os.lstat(candidate)
            except FileNotFoundError:
                continue
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            try:
                raw_bytes = _read_regular_file_nofollow(candidate)
                raw = json.loads(raw_bytes.decode("utf-8"))
                if not isinstance(raw, list):
                    continue
                valid = {f.name for f in DesignatedDevice.__dataclass_fields__.values()}
                out: list[DesignatedDevice] = []
                for item in raw:
                    if isinstance(item, dict) and item.get("device_id") and item.get("name"):
                        out.append(DesignatedDevice(**{k: v for k, v in item.items() if k in valid}))
                return out
            except Exception:
                continue
        return []

    def save_devices(self, devices: list[DesignatedDevice]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.registry_path,
            [asdict(d) for d in devices],
            bak_path=self.backup_path,
            history_dir=self.history_dir,
            chmod_0600=True,
        )

    def remove_device(self, device_id: str) -> tuple[bool, str]:
        devices = self.load_devices()
        removed = [d for d in devices if d.device_id == device_id]
        kept = [d for d in devices if d.device_id != device_id]
        if not removed:
            return False, "Device not found."
        for d in removed:
            _archive_bytes_exclusively(
                self.deleted_history_dir,
                f"deleted_{d.device_id}",
                (json.dumps(asdict(d), indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
        self.save_devices(kept)
        return True, "Removed designated device."

    def launch_designated_program(
        self,
        device_id: str,
        host_override: str = "",
        *,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        if not user_approved:
            return False, "Refused to launch designated companion program without explicit user_approved=True."
        return super().launch_designated_program(device_id, host_override=host_override)

    def verify_and_repair(self) -> tuple[bool, str]:
        if not self.registry_path.exists():
            if self.backup_path.exists():
                devs = self.load_devices()
                self.save_devices(devs)
                return True, f"Restored missing devices_registry.json from backup ({len(devs)} device(s))."
            self.save_devices([])
            return False, "devices_registry.json initialized cleanly."
        try:
            raw_bytes = _read_regular_file_nofollow(self.registry_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                raise ValueError("Root must be JSON list")
            return False, f"devices_registry.json valid ({len(raw)} designated device(s))."
        except Exception:
            # Archive corrupted primary registry via RENAME_NOREPLACE before repairing!
            if self.registry_path.exists() or self.registry_path.is_symlink():
                _move_file_noreplace_with_seq(self.registry_path, self.history_dir)
            # Check if backup_path is valid; if backup_path is also corrupted, archive it too!
            devs: list[DesignatedDevice] = []
            if self.backup_path.exists():
                try:
                    raw_bak = _read_regular_file_nofollow(self.backup_path)
                    parsed_bak = json.loads(raw_bak.decode("utf-8"))
                    if not isinstance(parsed_bak, list):
                        raise ValueError("Backup root must be JSON list")
                    devs = self.load_devices()
                except Exception:
                    _move_file_noreplace_with_seq(self.backup_path, self.history_dir)
            self.save_devices(devs)
            return True, f"Repaired corrupted devices_registry.json automatically ({len(devs)} recovered)."


class MicroBenchmarkSafe(MicroBenchmark):
    """Hardened MicroBenchmark that archives every prior `benchmarks.json` generation into
    `benchmarks_history/` before replacement and uses an unlinked-at-open `TemporaryFile` (zero `unlink` calls)."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        super().__init__(cfg_mgr)
        self.history_archive_dir = cfg_mgr.snapshots_dir / "benchmarks_history"

    def load_history(self) -> list[BenchmarkResult]:
        try:
            st = os.lstat(self.history_path)
        except FileNotFoundError:
            return []
        except OSError:
            return []
        if not stat.S_ISREG(st.st_mode):
            return []
        try:
            raw_bytes = _read_regular_file_nofollow(self.history_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, list):
                return []
            valid = {f.name for f in BenchmarkResult.__dataclass_fields__.values()}
            return [BenchmarkResult(**{k: v for k, v in r.items() if k in valid}) for r in raw if isinstance(r, dict)]
        except Exception:
            return []

    def run(self, label: str = "Baseline") -> BenchmarkResult:
        _ensure_safe_dir(self.cfg_mgr.snapshots_dir)
        t0 = time.perf_counter()
        acc = 0
        for i in range(1, 250_000):
            acc = (acc + (i * 31) ^ (i >> 2)) & 0xFFFFFFFF
        cpu_dt = max(1e-4, time.perf_counter() - t0)
        cpu_mops = round((0.25 / cpu_dt), 2)

        src = bytearray(b"A" * (8 * 1024 * 1024))
        t1 = time.perf_counter()
        for _ in range(6):
            _dup = bytes(src)
        mem_dt = max(1e-4, time.perf_counter() - t1)
        mem_mb_s = round(48.0 / mem_dt, 1)

        payload = os.urandom(4 * 1024 * 1024)
        with tempfile.TemporaryFile(dir=self.cfg_mgr.snapshots_dir) as tf:
            t2 = time.perf_counter()
            tf.write(payload)
            tf.flush()
            w_dt = max(1e-4, time.perf_counter() - t2)
            t3 = time.perf_counter()
            tf.seek(0)
            _ = tf.read()
            r_dt = max(1e-4, time.perf_counter() - t3)
        w_mb_s = round(4.0 / w_dt, 1)
        r_mb_s = round(4.0 / r_dt, 1)

        score = max(10, min(100, int(min(40, cpu_mops * 8) + min(30, mem_mb_s / 150) + min(30, (w_mb_s + r_mb_s) / 40))))
        res = BenchmarkResult(
            timestamp=utc_now_iso(),
            label=label,
            cpu_mops_per_sec=cpu_mops,
            mem_copy_mb_per_sec=mem_mb_s,
            disk_write_mb_per_sec=w_mb_s,
            disk_read_mb_per_sec=r_mb_s,
            dns_ms=None,
            composite_score=score,
        )
        hist = self.load_history()
        hist.insert(0, res)
        atomic_write_json_safe(
            self.history_path,
            [asdict(x) for x in hist[:10]],
            history_dir=self.history_archive_dir,
            chmod_0600=True,
        )
        return res


class PeripheralDriverManagerSafe(PeripheralDriverManager):
    """Hardened PeripheralDriverManager with `O_RDONLY | O_NOFOLLOW` loading and `O_EXCL` history archiving."""

    def load_integrations(self) -> dict[str, dict[str, Any]]:
        try:
            st = os.lstat(self.integrations_path)
        except FileNotFoundError:
            return {}
        except OSError:
            return {}
        if not stat.S_ISREG(st.st_mode):
            return {}
        try:
            raw_bytes = _read_regular_file_nofollow(self.integrations_path)
            raw = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(raw, dict):
                return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def save_integrations(self, data: dict[str, dict[str, Any]]) -> None:
        self.cfg_mgr.ensure_directories()
        atomic_write_json_safe(
            self.integrations_path,
            data,
            history_dir=self.cfg_mgr.state_dir / "peripheral_integrations_history",
            chmod_0600=True,
        )
