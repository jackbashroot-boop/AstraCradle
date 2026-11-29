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
        """Places a file onto the optimal mesh drive with SHA-256 verification and optional multi-drive mirroring."""
        src = Path(source_path).expanduser().resolve()
        if not src.exists() or not src.is_file():
            return {"ok": False, "error": f"Source file does not exist: {src}"}
        if self._is_protected_source(src):
            return {"ok": False, "blocked": True, "error": f"Protected OS system path refused by mesh safety guard: {src}"}
        cat = category if category in MESH_CATEGORIES else "Documents"
        size_b = src.stat().st_size
        nodes = drives if drives is not None else self.discover_drives()
        target = self.select_target_drive(cat, size_b, drives=nodes)
        if target is None:
            return {
                "ok": False,
                "error": f"No mesh drive has enough safe headroom above the safety floor for {size_b} bytes.",
            }

        dest_dir = self._backing_dir_for_mount(target.mountpoint, cat)
        dest_file = dest_dir / src.name
        virt_link = self.mesh_root / cat / src.name
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "source": str(src),
                "target_drive": target.drive_id,
                "target_tier": target.tier,
                "destination": str(dest_file),
                "virtual_path": str(virt_link),
                "size_bytes": size_b,
                "move": move,
                "mirror_copies": max(1, int(mirror_copies)),
            }

        src_hash = self._sha256_file(src)
        dest_dir.mkdir(parents=True, exist_ok=True)
        stage_file = dest_dir / f".astra_stage_{src.name}_{int(time.time() * 1000)}"
        shutil.copy2(src, stage_file)
        stage_hash = self._sha256_file(stage_file)
        if stage_hash != src_hash or stage_file.stat().st_size != size_b:
            stage_file.unlink(missing_ok=True)
            return {"ok": False, "error": "SHA-256 verification failed after copy; source left completely untouched."}
        os.replace(stage_file, dest_file)

        mirrored_paths: list[str] = []
        used_mounts = {target.mountpoint}
        for _ in range(max(0, int(mirror_copies) - 1)):
            m_node = self.select_target_drive(cat, size_b, drives=nodes, exclude_mounts=used_mounts)
            if m_node is None:
                break
            used_mounts.add(m_node.mountpoint)
            mdir = self._backing_dir_for_mount(m_node.mountpoint, cat)
            mdir.mkdir(parents=True, exist_ok=True)
            mstage = mdir / f".astra_stage_{src.name}"
            mfile = mdir / src.name
            shutil.copy2(dest_file, mstage)
            if self._sha256_file(mstage) == src_hash:
                os.replace(mstage, mfile)
                mirrored_paths.append(str(mfile))
            else:
                mstage.unlink(missing_ok=True)

        # Expose via unified virtual mesh link
        self.mesh_root.mkdir(parents=True, exist_ok=True)
        (self.mesh_root / cat).mkdir(parents=True, exist_ok=True)
        try:
            if virt_link.exists() or virt_link.is_symlink():
                virt_link.unlink()
            os.symlink(dest_file, virt_link)
        except Exception as exc:
            log_suppressed(self.journal, "mesh_symlink", exc)

        if move and src != dest_file:
            # Verify destination once more before unlinking source
            if dest_file.exists() and self._sha256_file(dest_file) == src_hash:
                src.unlink()

        item_id = f"{cat}:{src.name}"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO mesh_items (item_id, category, logical_name, drive_id, physical_path, virtual_path, size_bytes, sha256, mirrored_paths, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    drive_id=excluded.drive_id,
                    physical_path=excluded.physical_path,
                    virtual_path=excluded.virtual_path,
                    size_bytes=excluded.size_bytes,
                    sha256=excluded.sha256,
                    mirrored_paths=excluded.mirrored_paths,
                    created_at=excluded.created_at
                """,
                (
                    item_id,
                    cat,
                    src.name,
                    target.drive_id,
                    str(dest_file),
                    str(virt_link),
                    size_b,
                    src_hash,
                    "|".join(mirrored_paths),
                    utc_now_iso(),
                ),
            )
            conn.commit()

        if self.rollback_mgr is not None:
            try:
                self.rollback_mgr.record(
                    RollbackEntry(
                        entry_id=f"mesh-{int(time.time())}",
                        timestamp=utc_now_iso(),
                        action_id="adaptive_mesh_place",
                        title=f"Mesh place {src.name} -> {target.tier} ({target.mountpoint})",
                        dry_run=False,
                        status="applied",
                        summary=f"SHA-256 verified ({src_hash[:12]}...), mirrors={len(mirrored_paths)}",
                    )
                )
            except Exception as exc:
                log_suppressed(self.journal, "mesh_rollback_record", exc)

        self.journal.log_event(
            "AdaptiveMeshStorage",
            "place_file_safely",
            f"{src.name} -> {target.drive_id} ({target.tier}), sha256={src_hash[:12]}, mirrors={len(mirrored_paths)}",
            "Zero-risk SHA-256 verified mesh placement",
            "ok",
        )
        return {
            "ok": True,
            "item_id": item_id,
            "drive_id": target.drive_id,
            "tier": target.tier,
            "physical_path": str(dest_file),
            "virtual_path": str(virt_link),
            "sha256": src_hash,
            "mirrored_paths": mirrored_paths,
            "moved": move,
        }

    def list_mesh_items(self, category: str = "") -> list[dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            if category:
                rows = conn.execute("SELECT * FROM mesh_items WHERE category=? ORDER BY created_at DESC", (category,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM mesh_items ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def verify_mesh_integrity(self) -> dict[str, Any]:
        """Verifies SHA-256 integrity of every indexed mesh file and auto-heals from mirror if needed."""
        items = self.list_mesh_items()
        ok_count = 0
        repaired: list[str] = []
        missing: list[str] = []
        for it in items:
            pp = Path(it["physical_path"])
            expected = it["sha256"]
            if pp.exists() and self._sha256_file(pp) == expected:
                ok_count += 1
                continue
            # Attempt zero-risk self-heal from redundant mirror
            healed = False
            for mp_str in (it.get("mirrored_paths") or "").split("|"):
                if not mp_str:
                    continue
                mp = Path(mp_str)
                if mp.exists() and self._sha256_file(mp) == expected:
                    pp.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(mp, pp)
                    repaired.append(it["item_id"])
                    healed = True
                    ok_count += 1
                    break
            if not healed:
                missing.append(it["item_id"])
        return {
            "ok": len(missing) == 0,
            "total_items": len(items),
            "verified_ok": ok_count,
            "repaired_from_mirror": repaired,
            "missing_or_corrupt": missing,
        }
