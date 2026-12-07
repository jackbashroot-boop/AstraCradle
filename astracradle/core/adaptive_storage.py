"""Zero-Risk Mesh-Like Adaptive Unified Storage Engine for AstraCradle.

Integrates all physical system drives (NVMe, SATA SSD, HDD, external USB) into a
seamless, non-destructive virtual storage mesh without formatting, repartitioning,
or risking OS boot/system directories:

1. Drive Discovery & Tier Classification (`nvme` > `ssd` > `hdd` > `removable`)
2. Per-Drive Safety Floor (`disk_safety_floor_percent`, default 15% free headroom)
3. Virtual Mesh Pool (`~/.astracradle/mesh_pool/<Tier>`) + SQLite Catalog (`mesh_storage.db`)
4. Atomic SHA-256 Verified Placement, Overflow Routing, and Multi-Drive Redundancy Mirroring
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import time
from typing import Any

import psutil

from .config import ConfigManager
from .journal import ForensicJournal
from .models import RollbackEntry, utc_now_iso
from .rollback import RollbackManager
from .runtime_utils import log_suppressed


_SKIP_FS_TYPES = frozenset(
    {
        "tmpfs",
        "devtmpfs",
        "squashfs",
        "overlay",
        "proc",
        "sysfs",
        "devpts",
        "cgroup",
        "cgroup2",
        "autofs",
        "ramfs",
        "fuse.portal",
        "fuse.gvfsd-fuse",
    }
)
_PROTECTED_PREFIXES = (
    "/boot",
    "/efi",
    "/usr",
    "/etc",
    "/var",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/proc",
    "/sys",
    "/dev",
)

MESH_CATEGORIES: tuple[str, ...] = (
    "Models_AI",
    "Games",
    "Documents",
    "Media",
    "Backups",
    "Cold_Archive",
)


@dataclass
class MeshDriveNode:
    drive_id: str
    device: str
    mountpoint: str
    fstype: str
    tier: str  # "nvme" | "ssd" | "hdd" | "removable"
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_pct: float
    safety_floor_pct: float
    allocatable_bytes: int
    healthy: bool
    role: str  # "hot_primary" | "warm_pool" | "cold_archive" | "near_floor"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AdaptiveMeshStorageEngine:
    """Pools physical drives into a zero-risk, checksum-verified adaptive virtual mesh."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        journal: ForensicJournal,
        rollback_mgr: RollbackManager | None = None,
        *,
        mesh_root: Path | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.rollback_mgr = rollback_mgr
        self.mesh_root = mesh_root or (cfg_mgr.base_dir / "mesh_pool")
        self.db_path = cfg_mgr.base_dir / "mesh_storage.db"
        self._init_db()

    def _init_db(self) -> None:
        self.cfg_mgr.base_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mesh_items (
                    item_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    logical_name TEXT NOT NULL,
                    drive_id TEXT NOT NULL,
                    physical_path TEXT NOT NULL,
                    virtual_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    mirrored_paths TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mesh_drives (
                    drive_id TEXT PRIMARY KEY,
                    mountpoint TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    total_bytes INTEGER NOT NULL,
                    free_bytes INTEGER NOT NULL,
                    last_seen TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _classify_drive_tier(device: str, mountpoint: str, opts: str) -> str:
        low_dev = (device or "").lower()
        low_mnt = (mountpoint or "").lower()
        low_opts = (opts or "").lower()
        if "/media/" in low_mnt or "/run/media/" in low_mnt or "removable" in low_opts:
            return "removable"
        if "nvme" in low_dev:
            return "nvme"
        if platform.system() == "Linux" and low_dev.startswith("/dev/"):
            blk = Path(low_dev).name.rstrip("0123456789")
            rot = Path(f"/sys/block/{blk}/queue/rotational")
            if rot.exists():
                try:
                    val = rot.read_text(encoding="utf-8", errors="ignore").strip()
                    return "hdd" if val == "1" else "ssd"
                except Exception:
                    pass
        return "ssd"

    @staticmethod
    def _is_protected_source(path: Path) -> bool:
        try:
            resolved = str(path.expanduser().resolve())
        except Exception:
            resolved = str(path)
        if platform.system() == "Windows":
            low = resolved.lower()
            return ":\\windows" in low or ":\\program files" in low
        return any(resolved == p or resolved.startswith(p + "/") for p in _PROTECTED_PREFIXES)

    @staticmethod
    def _sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                blk = fh.read(1024 * 256)
                if not blk:
                    break
                h.update(blk)
        return h.hexdigest()

    def discover_drives(self, *, min_free_pct: float | None = None) -> list[MeshDriveNode]:
        cfg = self.cfg_mgr.load()
        floor_pct = float(min_free_pct if min_free_pct is not None else getattr(cfg, "disk_safety_floor_percent", 15.0) or 15.0)
        floor_pct = max(5.0, min(50.0, floor_pct))
        nodes: list[MeshDriveNode] = []
        seen_mounts: set[str] = set()

        try:
            parts = psutil.disk_partitions(all=False)
        except Exception as exc:
            log_suppressed(self.journal, "mesh_disk_partitions", exc)
            parts = []

        for part in parts:
            fstype = (part.fstype or "").lower()
            if not fstype or fstype in _SKIP_FS_TYPES:
                continue
            mnt = str(part.mountpoint or "")
            if not mnt or mnt in seen_mounts:
                continue
            if platform.system() == "Linux" and any(mnt.startswith(pfx) for pfx in ("/boot", "/snap", "/sys", "/proc", "/dev")):
                continue
            seen_mounts.add(mnt)
            try:
                du = psutil.disk_usage(mnt)
            except Exception:
                continue
            if du.total <= 0:
                continue
            tier = self._classify_drive_tier(part.device, mnt, getattr(part, "opts", ""))
            reserve = int(du.total * (floor_pct / 100.0))
            allocatable = max(0, int(du.free) - reserve)
            free_pct = (du.free / du.total) * 100.0
            healthy = free_pct > floor_pct
            if not healthy:
                role = "near_floor"
            elif tier in ("nvme", "ssd"):
                role = "hot_primary" if mnt in ("/", "C:\\") else "warm_pool"
            else:
                role = "cold_archive"
            did = f"{tier}:{Path(part.device or mnt).name or 'root'}:{abs(hash(mnt)) % 10000:04d}"
            nodes.append(
                MeshDriveNode(
                    drive_id=did,
                    device=str(part.device or mnt),
                    mountpoint=mnt,
                    fstype=fstype,
                    tier=tier,
                    total_bytes=int(du.total),
                    used_bytes=int(du.used),
                    free_bytes=int(du.free),
                    used_pct=round(float(du.percent), 1),
                    safety_floor_pct=floor_pct,
                    allocatable_bytes=allocatable,
                    healthy=healthy,
                    role=role,
                )
            )

        with sqlite3.connect(self.db_path) as conn:
            now_s = utc_now_iso()
            for n in nodes:
                conn.execute(
                    """
                    INSERT INTO mesh_drives (drive_id, mountpoint, tier, total_bytes, free_bytes, last_seen)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(drive_id) DO UPDATE SET
                        mountpoint=excluded.mountpoint,
                        tier=excluded.tier,
                        total_bytes=excluded.total_bytes,
                        free_bytes=excluded.free_bytes,
                        last_seen=excluded.last_seen
                    """,
                    (n.drive_id, n.mountpoint, n.tier, n.total_bytes, n.free_bytes, now_s),
                )
            conn.commit()
        return nodes

    def ensure_virtual_mesh_layout(self, drives: list[MeshDriveNode] | None = None) -> dict[str, Any]:
        """Creates the non-destructive unified mesh namespace under ~/.astracradle/mesh_pool/."""
        nodes = drives if drives is not None else self.discover_drives()
        self.mesh_root.mkdir(parents=True, exist_ok=True)
        for cat in MESH_CATEGORIES:
            (self.mesh_root / cat).mkdir(parents=True, exist_ok=True)
        total_b = sum(n.total_bytes for n in nodes)
        free_b = sum(n.free_bytes for n in nodes)
        alloc_b = sum(n.allocatable_bytes for n in nodes)
        return {
            "ok": True,
            "mesh_root": str(self.mesh_root),
            "drive_count": len(nodes),
            "healthy_drives": sum(1 for n in nodes if n.healthy),
            "total_gb": round(total_b / (1024**3), 2),
            "free_gb": round(free_b / (1024**3), 2),
            "safe_allocatable_gb": round(alloc_b / (1024**3), 2),
            "categories": list(MESH_CATEGORIES),
            "drives": [n.to_dict() for n in nodes],
        }

    def select_target_drive(
        self,
        category: str,
        needed_bytes: int,
        drives: list[MeshDriveNode] | None = None,
        *,
        exclude_mounts: set[str] | None = None,
    ) -> MeshDriveNode | None:
        """Selects the safest optimal drive honoring tier priority and safety floor headroom."""
        nodes = drives if drives is not None else self.discover_drives()
        excl = exclude_mounts or set()
        candidates = [n for n in nodes if n.healthy and n.allocatable_bytes >= max(0, needed_bytes) and n.mountpoint not in excl]
        if not candidates:
            return None
        hot_cats = {"Models_AI", "Games"}
        tier_rank = (
            {"nvme": 0, "ssd": 1, "hdd": 2, "removable": 3}
            if category in hot_cats
            else {"hdd": 1, "ssd": 0, "nvme": 2, "removable": 3}
        )
        if category in ("Backups", "Cold_Archive"):
            tier_rank = {"hdd": 0, "ssd": 1, "nvme": 2, "removable": 3}
        candidates.sort(key=lambda n: (tier_rank.get(n.tier, 9), -n.allocatable_bytes))
        return candidates[0]

    def _backing_dir_for_mount(self, mountpoint: str, category: str) -> Path:
        mnt = Path(mountpoint)
        # Keep root tests & user home clean by storing under ~/.astracradle/mesh_shards on '/' if needed
        if mountpoint == "/" or not os.access(mnt, os.W_OK):
            return self.cfg_mgr.base_dir / "mesh_shards" / "root" / category
        return mnt / ".astracradle_mesh" / category

    def place_file_safely(
        self,
        source_path: Path | str,
        category: str = "Documents",
        *,
        move: bool = False,
        mirror_copies: int = 1,
        drives: list[MeshDriveNode] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Placement is unavailable until no-overwrite and crash recovery exist."""
        return {"ok": False, "blocked": True, "dry_run": bool(dry_run), "error": "Mesh placement and preview are temporarily unavailable; no file was copied, moved, or changed."}

    def list_mesh_items(self, category: str = "") -> list[dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            if category:
                rows = conn.execute("SELECT * FROM mesh_items WHERE category=? ORDER BY created_at DESC", (category,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM mesh_items ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def verify_mesh_integrity(self) -> dict[str, Any]:
        """Disable repair-by-copy until ledger paths and destination are safe."""
        return {"ok": False, "blocked": True, "error": "Mesh integrity verification and repair are temporarily unavailable; no files were checked or modified."}
