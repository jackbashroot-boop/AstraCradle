"""Hermes Knowledge Library & Topic Harvester Mixin (extracted from hermes_agent.py)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
import re
import secrets
import sqlite3
from contextlib import closing
from typing import Any, Callable
import urllib.parse
import urllib.request

from .. import __version__
from .config import AppConfig
from .hermes_catalog import (
    BUILTIN_FULL_SKILL_SUITE,
    COMMON_REFERENCE_CARDS,
    SOP_TEMPLATE_LIBRARY,
)
from .hermes_knowledge import (
    chunk_documentation_text as _chunk_doc_text_helper,
    extract_version_tags as _extract_version_tags_helper,
    init_library_db as _init_library_db_helper,
    simplify_search_keywords as _simplify_keywords_helper,
    topic_slug as _topic_slug_helper,
    stable_harvest_chunk_id as _stable_harvest_chunk_id,
)
from .models import utc_now_iso


class HermesLibraryMixin:
    # ------------------------------------------------------------------
    # Full Skill Suite & Configurable Knowledge Library (1 GB – 200 GB)
    # ------------------------------------------------------------------
    @staticmethod
    def get_library_max_bytes(config: AppConfig | None = None) -> int:
        gb = 10
        if config is not None:
            try:
                raw = getattr(config, "hermes_library_max_gb", 10)
                gb = int(10 if raw is None else raw)
            except Exception:
                gb = 10
        gb = max(1, min(200, gb))
        return gb * 1024 * 1024 * 1024

    def _init_library_db(self) -> None:
        _init_library_db_helper(self.library_db_path, self.library_items_dir)

    def seed_builtin_skills_and_library(self, config: AppConfig | None = None) -> dict[str, int]:
        """Seeds the full 18+ skill suite and common reference library items cleanly."""
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        skills_added = 0
        for slug, desc, body in BUILTIN_FULL_SKILL_SUITE:
            sdir = self.skills_dir / slug
            sdir.mkdir(parents=True, exist_ok=True)
            spath = sdir / "SKILL.md"
            if not spath.exists():
                spath.write_text(f"---\nname: {slug}\ndescription: {desc}\n---\n\n{body}\n", encoding="utf-8")
                skills_added += 1

        self._init_library_db()
        refs_added = 0
        refs_failed = 0
        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            existing = {
                str(r[0])
                for r in conn.execute("SELECT item_id FROM library_items").fetchall()
            }
        for card in COMMON_REFERENCE_CARDS:
            if card["item_id"] not in existing:
                result = self.store_library_item(
                    title=card["title"],
                    body=card["body"],
                    category=card["category"],
                    source_type="builtin",
                    tags=card["tags"],
                    summary=card["summary"],
                    item_id=card["item_id"],
                    pinned=True,
                    quality_score=1.0,
                    config=config,
                )
                if result.get("ok"):
                    refs_added += 1
                else:
                    refs_failed += 1
        for sop in SOP_TEMPLATE_LIBRARY:
            iid = f"sop-{sop['template_id']}"
            if iid not in existing:
                body_txt = (
                    f"# {sop['title']}\n"
                    f"Category: {sop['category']}\n\n"
                    "## Decision Rules\n" + "\n".join(f"- {r}" for r in sop["decision_rules"]) + "\n\n"
                    "## Tool Pipeline\n" + "\n".join(f"- `{s['tool']}` ({json.dumps(s.get('args') or {})})" for s in sop["tool_pipeline"]) + "\n\n"
                    f"## Output Template\n{sop['output_template']}\n"
                )
                result = self.store_library_item(
                    title=f"SOP: {sop['title']}",
                    body=body_txt,
                    category="sop_template",
                    source_type="builtin",
                    tags=" ".join(sop["keywords"]) + f" sop template {sop['category']}",
                    summary=f"SOP ({sop['category']}): " + "; ".join(sop["decision_rules"][:2]),
                    item_id=iid,
                    pinned=True,
                    quality_score=1.0,
                    config=config,
                )
                if result.get("ok"):
                    refs_added += 1
                else:
                    refs_failed += 1
        return {"skills_added": skills_added, "refs_added": refs_added, "refs_failed": refs_failed}

    def _write_library_markdown(self, item_id: str, content: str, *, limit_bytes: int = 10 * 1024**3) -> tuple[str, int]:
        """Write an immutable version under a cooperative document-folder budget.

        The budget counts only immediate regular document-folder files, not
        SQLite, skills, backups, nested data, or disk blocks. It cannot bound
        older or uncooperative writers, nor is it an OS security boundary.
        No old or failed files are deleted. Index publication is a separate
        SQLite transaction; failures may leave additional retained versions.
        """
        from .library_budget_prototype import write_immutable_with_budget
        return write_immutable_with_budget(self.library_items_dir, item_id, content, limit_bytes)

    def store_library_item(
        self,
        *,
        title: str,
        body: str,
        category: str = "general",
        source_type: str = "web",
        source_url: str = "",
        tags: str = "",
        summary: str = "",
        item_id: str = "",
        pinned: bool = False,
        quality_score: float = 0.85,
        ttl_days: int = 45,
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        import hashlib
        from datetime import datetime, timedelta, timezone

        # Do not normalize two distinct supplied IDs into the same key. That
        # could silently replace the index entry for an unrelated document.
        if not isinstance(item_id, str) or (item_id and (len(item_id) > 200 or not re.fullmatch(r"[A-Za-z0-9_-]+", item_id))):
            return {"ok": False, "error": "Invalid library item identifier; use only letters, digits, underscores and hyphens (maximum 200 characters)."}
        # Validate all fields used later by the filesystem and SQLite before
        # creating an immutable document. Invalid values must not consume the
        # limited document budget or leave orphan files.
        import math
        if any(not isinstance(value, str) for value in (title, body, category, source_type, source_url, tags, summary)):
            return {"ok": False, "error": "Library text fields must be strings; nothing was stored."}
        if type(pinned) is not bool or isinstance(ttl_days, bool) or isinstance(quality_score, bool):
            return {"ok": False, "error": "Invalid library retention or quality; nothing was stored."}
        try:
            valid_ttl = int(ttl_days)
            valid_quality = float(quality_score)
            if not 1 <= valid_ttl <= 365000 or not math.isfinite(valid_quality):
                raise ValueError("invalid retention or quality")
        except (ValueError, TypeError, OverflowError):
            return {"ok": False, "error": "Invalid library retention or quality; nothing was stored."}
        clean_title = (title or "Untitled Reference").strip()[:180]
        clean_body = body.strip()
        if not clean_body:
            return {"ok": False, "error": "Empty library content"}
        self._init_library_db()

        if not item_id:
            key_src = source_url.strip() or f"{category}:{clean_title.lower()}"
            item_id = f"lib-{hashlib.sha256(key_src.encode('utf-8')).hexdigest()[:14]}"
        safe_id = item_id

        header = (
            f"# {clean_title}\n"
            f"- Category: {category}\n"
            f"- Source: {source_type}" + (f" ({source_url})" if source_url else "") + "\n"
            f"- Updated: {utc_now_iso()}\n\n"
        )
        full_md = header + clean_body + "\n"
        from .library_budget_prototype import BudgetExceeded, BudgetUnavailable
        try:
            filename, bsize = self._write_library_markdown(safe_id, full_md, limit_bytes=self.get_library_max_bytes(config))
        except (BudgetExceeded, BudgetUnavailable) as exc:
            return {"ok": False, "error": str(exc), "warning": "Only document-folder logical bytes are budgeted; the full library disk-size target is not enforced. No files were deleted."}
        md_path = self.library_items_dir / filename

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        exp_iso = "" if pinned else (now_dt + timedelta(days=valid_ttl)).isoformat()
        clean_sum = (summary or clean_body.splitlines()[0] if clean_body else "")[:320]

        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO library_items(
                    item_id, title, category, source_type, source_url, tags, summary,
                    file_path, byte_size, hits, quality_score, incorrect, pinned,
                    created_at, updated_at, last_used_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    title=excluded.title,
                    category=excluded.category,
                    source_type=excluded.source_type,
                    source_url=excluded.source_url,
                    tags=excluded.tags,
                    summary=excluded.summary,
                    file_path=excluded.file_path,
                    byte_size=excluded.byte_size,
                    quality_score=excluded.quality_score,
                    incorrect=0,
                    pinned=MAX(library_items.pinned, excluded.pinned),
                    updated_at=excluded.updated_at,
                    expires_at=excluded.expires_at
                """,
                (
                    safe_id,
                    clean_title,
                    category.strip() or "general",
                    source_type.strip() or "web",
                    source_url.strip(),
                    tags.strip(),
                    clean_sum,
                    str(md_path),
                    bsize,
                    valid_quality,
                    1 if pinned else 0,
                    now_iso,
                    now_iso,
                    now_iso,
                    exp_iso,
                ),
            )
            conn.execute("DELETE FROM library_fts WHERE item_id = ?", (safe_id,))
            conn.execute(
                "INSERT INTO library_fts(item_id, title, category, tags, summary, body) VALUES (?, ?, ?, ?, ?, ?)",
                (safe_id, clean_title, category, tags, clean_sum, clean_body[:24000]),
            )
            conn.commit()

        # Cleanup is currently disabled; report that the configured target is not enforced.
        result = {"ok": True, "item_id": safe_id, "path": str(md_path), "bytes": bsize,
                  "warning": "Library cleanup is unavailable; the full library disk-size target is not enforced. Only document-folder logical bytes are limited; older versions remain."}
        if config is not None and bool(getattr(config, "hermes_library_auto_prune", True)):
            prune = self.prune_library(config, aggressive=False)
            if not prune.get("ok"):
                result["warning"] = prune.get("error", "Automatic library cleanup is unavailable.")
        return result

    def _safe_library_excerpt(self, item_id: str, stored_path: str) -> str | None:
        """Read only a regular, single-link file within the designated library.

        Database content is untrusted; do not follow its paths or symlinks.
        This is not isolation from a malicious same-user process that can race
        directory replacement. On unsupported platforms, return no excerpt.
        """
        iid = str(item_id)
        if len(iid) > 200 or not re.fullmatch(r"[A-Za-z0-9_-]+", iid):
            return None
        supplied = Path(str(stored_path))
        name = supplied.name
        if name != iid + ".md" and not re.fullmatch(re.escape(iid) + r"--[0-9a-f]{32}\.md", name):
            return None
        expected = Path(self.library_items_dir) / name
        if not supplied.is_absolute() or os.path.abspath(str(supplied)) != os.path.abspath(str(expected)):
            return None
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        directory = getattr(os, "O_DIRECTORY", 0)
        if not nofollow or not directory or os.open not in os.supports_dir_fd:
            return None
        dfd = fd = None
        try:
            dfd = os.open(self.library_items_dir, os.O_RDONLY | directory | nofollow)
            fd = os.open(name, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0), dir_fd=dfd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            return os.read(fd, 8192).decode("utf-8", "replace")[:900]
        except (OSError, ValueError, TypeError):
            return None
        finally:
            if fd is not None: os.close(fd)
            if dfd is not None: os.close(dfd)

    def search_library(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        self._init_library_db()
        tokens = [re.sub(r"[^a-zA-Z0-9_.-]+", "", t) for t in (query or "").split()]
        tokens = [t for t in tokens if len(t) >= 2]
        if not tokens:
            return []
        fts_q = " OR ".join(f'"{t}"' for t in tokens[:10])
        hits: list[dict[str, Any]] = []
        try:
            with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
                rows = conn.execute(
                    """
                    SELECT li.item_id, li.title, li.category, li.source_type, li.source_url,
                           li.summary, li.file_path, li.quality_score, li.hits
                    FROM library_fts f
                    JOIN library_items li ON li.item_id = f.item_id
                    WHERE library_fts MATCH ? AND li.incorrect = 0
                    ORDER BY (li.pinned * 2.0 + li.quality_score + MIN(1.0, li.hits * 0.05)) DESC, bm25(library_fts)
                    LIMIT ?
                    """,
                    (fts_q, max(1, int(limit))),
                ).fetchall()
                now_iso = utc_now_iso()
                for r in rows:
                    iid, title, cat, stype, surl, summ, fpath, qscore, hcnt = r
                    excerpt = summ
                    safe_excerpt = self._safe_library_excerpt(str(iid), str(fpath))
                    if safe_excerpt is not None:
                        excerpt = safe_excerpt
                    hits.append(
                        {
                            "item_id": iid,
                            "title": title,
                            "category": cat,
                            "source_type": stype,
                            "source_url": surl,
                            "summary": summ,
                            "excerpt": excerpt,
                            "quality_score": qscore,
                            "hits": int(hcnt or 0) + 1,
                        }
                    )
                    conn.execute(
                        "UPDATE library_items SET hits = hits + 1, last_used_at = ? WHERE item_id = ?",
                        (now_iso, iid),
                    )
                conn.commit()
        except Exception:
            pass
        return hits

    def mark_library_item_incorrect(self, item_id_or_url: str, reason: str = "") -> dict[str, Any]:
        self._init_library_db()
        target = (item_id_or_url or "").strip()
        if not target:
            return {"ok": False, "error": "Specify item_id or source_url"}
        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            cur = conn.execute(
                "UPDATE library_items SET incorrect = 1, quality_score = 0.0 WHERE item_id = ? OR source_url = ?",
                (target, target),
            )
            conn.commit()
            changed = cur.rowcount
        if reason:
            self.record_hermes_diagnostic("library_marked_incorrect", "info", f"Flagged '{target}' as incorrect: {reason[:160]}")
        return {"ok": True, "flagged": changed}

    def prune_library(self, config: AppConfig | None = None, *, aggressive: bool = False) -> dict[str, Any]:
        """Fail closed until file/database removal is recoverable and confined.

        The former implementation unlinked database-supplied paths before the
        SQLite transaction committed. No files or records are removed here.
        Consequently the configured disk cap is NOT enforced by this method.
        """
        return {"ok": False, "removed": 0, "breakdown": {},
                "error": "Library cleanup is temporarily disabled to protect files; the disk-size limit is not enforced."}

    _AUTHORITATIVE_DOC_DOMAINS: tuple[str, ...] = (
        "docs.python.org",
        "peps.python.org",
        "docs.pytest.org",
        "fastapi.tiangolo.com",
        "doc.rust-lang.org",
        "fishshell.com",
        "developer.mozilla.org",
        "typescriptlang.org",
        "wiki.archlinux.org",
        "docs.kernel.org",
        "ollama.com",
        "rocm.docs.amd.com",
        "git-scm.com",
        "realpython.com",
        "github.com",
        "pytorch.org",
    )

    @staticmethod
    def _extract_version_tags(text: str) -> str:
        return _extract_version_tags_helper(text)

    @staticmethod
    def _chunk_documentation_text(text: str, *, max_chunk_chars: int = 3600, max_chunks: int = 5) -> list[str]:
        return _chunk_doc_text_helper(text, max_chunk_chars=max_chunk_chars, max_chunks=max_chunks)

    @staticmethod
    def _topic_slug(topic: str) -> str:
        return _topic_slug_helper(topic)

    def _load_library_topics_raw(self) -> dict[str, dict[str, Any]]:
        self._init_library_db()
        if not self.library_topics_path.exists():
            defaults = {}
            now_iso = utc_now_iso()
            for cat, top in (
                ("programming", "Python 3.14 & pytest best practices"),
                ("linux", "Linux systemd & PipeWire troubleshooting"),
                ("ai_gpu", "Ollama ROCm AMD GPU optimization"),
            ):
                tid = self._topic_slug(top)
                defaults[tid] = {
                    "topic_id": tid,
                    "topic": top,
                    "category": cat,
                    "added_at": now_iso,
                    "last_harvested_at": "",
                    "pages_fetched": 0,
                }
            self.library_topics_path.write_text(json.dumps(defaults, indent=2) + "\n", encoding="utf-8")
            return defaults
        try:
            raw = json.loads(self.library_topics_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_library_topics_raw(self, data: dict[str, dict[str, Any]]) -> None:
        self._init_library_db()
        self.library_topics_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _simplify_search_keywords(query: str, max_words: int = 5) -> str:
        return _simplify_keywords_helper(query, max_words=max_words)

    def list_library_topics(self) -> list[dict[str, Any]]:
        raw = self._load_library_topics_raw()
        self._init_library_db()
        counts: dict[str, tuple[int, int]] = {}
        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            all_rows = conn.execute(
                "SELECT title, category, source_type, tags, byte_size FROM library_items"
            ).fetchall()
        for tid, rec in raw.items():
            topic_txt = str((rec or {}).get("topic") or "").strip().lower()
            core_terms = [t.lower() for t in self._simplify_search_keywords(topic_txt, max_words=4).split() if len(t) >= 3]
            cnt = 0
            bsz = 0
            for title, _cat, stype, tags, b_val in all_rows:
                blob = f"{tags or ''} {title or ''}".lower()
                tags_low = (tags or "").lower()
                matched = (tid.lower() in tags_low) or (topic_txt and topic_txt in blob)
                if not matched and stype in ("web", "learned") and len(core_terms) >= 2:
                    matched = sum(1 for t in core_terms[:3] if t in blob) >= min(2, len(core_terms))
                if matched:
                    cnt += 1
                    bsz += int(b_val or 0)
            counts[tid] = (cnt, bsz)
        out: list[dict[str, Any]] = []
        for tid in sorted(raw.keys()):
            rec = dict(raw[tid] or {})
            cnt, bsz = counts.get(tid, (0, 0))
            rec["topic_id"] = tid
            rec["items_count"] = cnt
            rec["bytes_total"] = bsz
            rec["kb_total"] = round(bsz / 1024.0, 1)
            out.append(rec)
        return out

    def add_library_topic(
        self,
        topic: str,
        *,
        category: str = "programming",
        harvest_now: bool = False,
        config: AppConfig | None = None,
    ) -> dict[str, Any]:
        clean = " ".join((topic or "").split()).strip()
        if not clean:
            return {"ok": False, "error": "Topic cannot be empty."}
        tid = self._topic_slug(clean)
        with self._lock:
            data = self._load_library_topics_raw()
            prev = dict(data.get(tid) or {})
            rec = {
                "topic_id": tid,
                "topic": clean[:140],
                "category": (category or "programming").strip().lower()[:40],
                "added_at": prev.get("added_at") or utc_now_iso(),
                "last_harvested_at": prev.get("last_harvested_at") or "",
                "pages_fetched": int(prev.get("pages_fetched", 0) or 0),
            }
            data[tid] = rec
            self._save_library_topics_raw(data)
        harvest_res = None
        if harvest_now and config is not None:
            harvest_res = self.harvest_library_topic(tid, config)
        return {"ok": True, "topic": rec, **({"harvest": harvest_res} if harvest_res is not None else {})}

    def remove_library_topic(self, topic_or_id: str, *, remove_items: bool = True) -> dict[str, Any]:
        key_raw = (topic_or_id or "").strip()
        if not key_raw:
            return {"ok": False, "error": "Specify topic or topic_id to remove."}
        if remove_items:
            return {"ok": False, "error": "Topic removal with item cleanup is temporarily disabled to protect files; nothing was removed."}
        with self._lock:
            data = self._load_library_topics_raw()
            tid = key_raw if key_raw in data else self._topic_slug(key_raw)
            if tid not in data:
                # Try case-insensitive match by topic text
                match_id = next((k for k, v in data.items() if str(v.get("topic") or "").lower() == key_raw.lower()), "")
                tid = match_id
            if not tid or tid not in data:
                return {"ok": False, "error": f"Topic '{key_raw}' not found."}
            removed_rec = data.pop(tid)
            self._save_library_topics_raw(data)

        return {"ok": True, "removed_topic": removed_rec.get("topic"), "topic_id": tid, "removed_items": 0}

    def list_library_items(self, *, query: str = "", category: str = "", limit: int = 80) -> list[dict[str, Any]]:
        self._init_library_db()
        ql = (query or "").strip().lower()
        cl = (category or "").strip().lower()
        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            rows = conn.execute(
                """
                SELECT item_id, title, category, source_type, source_url, tags, summary,
                       byte_size, hits, quality_score, pinned, incorrect, updated_at
                FROM library_items
                ORDER BY pinned DESC, hits DESC, updated_at DESC
                LIMIT ?
                """,
                (max(10, min(300, int(limit) * 3 if ql or cl else int(limit))),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            iid, title, cat, stype, surl, tags, summ, bsz, hits, qsc, pinned, inc, upd = r
            if cl and str(cat or "").lower() != cl:
                continue
            if ql and ql not in f"{title} {cat} {tags} {summ} {surl}".lower():
                continue
            out.append(
                {
                    "item_id": iid,
                    "title": title,
                    "category": cat,
                    "source_type": stype,
                    "source_url": surl,
                    "tags": tags,
                    "summary": summ,
                    "byte_size": int(bsz or 0),
                    "kb": round(int(bsz or 0) / 1024.0, 1),
                    "hits": int(hits or 0),
                    "quality_score": float(qsc or 0.0),
                    "pinned": bool(pinned),
                    "incorrect": bool(inc),
                    "updated_at": str(upd or "")[:19],
                }
            )
            if len(out) >= limit:
                break
        return out

    def delete_library_item(self, item_id: str) -> dict[str, Any]:
        """Do not delete database-supplied files until safe recovery exists."""
        if not (item_id or "").strip():
            return {"ok": False, "error": "Specify item_id to delete."}
        return {"ok": False, "error": "Library deletion is temporarily disabled to protect files; nothing was removed."}

    def harvest_library_topic(
        self,
        topic_or_id: str,
        config: AppConfig,
        *,
        max_pages: int = 3,
        searcher: Callable[[str, int], list[dict[str, str]]] | None = None,
        fetcher: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        """Researches a topic online, prioritizes official docs, fetches full pages, chunks code/docs cleanly, and indexes into FTS5."""
        if searcher is None and not bool(getattr(config, "hermes_allow_web_search", True)):
            return {"ok": False, "reason": "Web search is disabled in Hermes settings."}

        data = self._load_library_topics_raw()
        tid = topic_or_id if topic_or_id in data else self._topic_slug(topic_or_id)
        if tid not in data:
            self.add_library_topic(topic_or_id, config=config)
            data = self._load_library_topics_raw()
            tid = self._topic_slug(topic_or_id)
        rec = dict(data[tid])
        query = str(rec.get("topic") or topic_or_id)
        category = str(rec.get("category") or "programming")

        search_fn = searcher or self._web_search_impl
        hits = search_fn(query, 6) or []
        if not hits:
            core_q = self._simplify_search_keywords(query, max_words=4)
            if core_q and core_q.lower() != query.lower():
                hits = search_fn(core_q, 6) or []
        if not hits:
            return {"ok": False, "topic": query, "stored_chunks": 0, "reason": "No web results returned."}

        # Rank official documentation domains first
        def _domain_rank(item: dict[str, str]) -> int:
            u = str(item.get("url") or "").lower()
            for idx_d, dom in enumerate(self._AUTHORITATIVE_DOC_DOMAINS):
                if dom in u:
                    return idx_d
            return 999

        ranked_hits = sorted(hits, key=_domain_rank)
        stored_chunks = 0
        pages_fetched = 0

        def _default_fetch(u: str) -> str:
            # For Wikipedia URLs, prefer MediaWiki clean plain-text extract API for dense, clean docs
            if "en.wikipedia.org/wiki/" in u and fetcher is None:
                try:
                    w_title = urllib.parse.unquote(u.split("/wiki/", 1)[1]).split("#", 1)[0]
                    ex_url = (
                        "https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1"
                        f"&titles={urllib.parse.quote_plus(w_title)}&format=json"
                    )
                    req_w = urllib.request.Request(ex_url, headers={"User-Agent": f"AstraCradle/{__version__}"})
                    with urllib.request.urlopen(req_w, timeout=10) as rw:
                        wd = json.loads(rw.read().decode("utf-8", errors="ignore"))
                    pages_map = (wd.get("query") or {}).get("pages") or {}
                    for pinfo in pages_map.values():
                        ext = str((pinfo or {}).get("extract") or "").strip()
                        if len(ext) >= 120:
                            return ext[:40_000]
                except Exception:
                    pass
            req = urllib.request.Request(
                u,
                headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) AstraCradle-Hermes/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read(240_000).decode("utf-8", errors="ignore")
            return self._strip_html_to_text(raw) if "<html" in raw.lower() or "<body" in raw.lower() else raw

        fetch_fn = fetcher or _default_fetch
        for h in ranked_hits[:max(1, min(5, int(max_pages)))]:
            url = str(h.get("url") or "").strip()
            title = str(h.get("title") or query).strip()
            snip = str(h.get("snippet") or "").strip()
            page_txt = ""
            if url.startswith(("http://", "https://")):
                try:
                    page_txt = (fetch_fn(url) or "").strip()
                except Exception:
                    page_txt = ""
            if len(page_txt) < 120:
                page_txt = f"{title}\n\n{snip}\nSource: {url}".strip()
                if len(page_txt) < 60:
                    continue
            else:
                pages_fetched += 1

            ver_tags = self._extract_version_tags(f"{query} {title} {page_txt[:2000]}")
            chunks = self._chunk_documentation_text(page_txt, max_chunk_chars=3600, max_chunks=4)
            is_auth = _domain_rank(h) < 999
            qscore = 0.96 if is_auth else 0.85
            for c_idx, ch in enumerate(chunks):
                suffix = f" (Part {c_idx + 1}/{len(chunks)})" if len(chunks) > 1 else ""
                try:
                    cid = _stable_harvest_chunk_id(tid, url or title, c_idx)
                except ValueError:
                    return {"ok": False, "error": "Cannot safely identify this topic or source; no further chunks were stored.", "stored_chunks": stored_chunks}
                try:
                    res = self.store_library_item(
                        title=f"{title[:130]}{suffix}",
                        body=ch,
                        category=category,
                        source_type="web",
                        source_url=url,
                        tags=f"{tid} {query} {ver_tags}".strip(),
                        summary=(snip or ch.splitlines()[0])[:280],
                        item_id=cid,
                        quality_score=qscore,
                        config=config,
                    )
                except Exception:
                    res = {"ok": False}
                if res.get("ok"):
                    stored_chunks += 1
                else:
                    return {"ok": False, "topic_id": tid, "topic": query,
                            "pages_fetched": pages_fetched, "stored_chunks": stored_chunks,
                            "partial": stored_chunks > 0,
                            "error": "Library could not store a harvested chunk; harvesting stopped. Earlier chunks were retained."}

        if stored_chunks == 0:
            return {"ok": False, "topic_id": tid, "topic": query,
                    "pages_fetched": pages_fetched, "stored_chunks": 0,
                    "partial": False, "reason": "No useful documentation chunks were stored."}

        with self._lock:
            d2 = self._load_library_topics_raw()
            if tid in d2:
                d2[tid]["last_harvested_at"] = utc_now_iso()
                d2[tid]["pages_fetched"] = int(d2[tid].get("pages_fetched", 0) or 0) + pages_fetched
                self._save_library_topics_raw(d2)

        return {
            "ok": stored_chunks > 0,
            "topic_id": tid,
            "topic": query,
            "pages_fetched": pages_fetched,
            "stored_chunks": stored_chunks,
        }

    def prefetch_library_topics(self, config: AppConfig, topics: list[str] | None = None) -> dict[str, Any]:
        """Harvests all subscribed topics (or explicit topic list) with full-page doc chunking into the Knowledge Library."""
        if not bool(getattr(config, "hermes_allow_web_search", True)):
            return {"ok": False, "reason": "Web search disabled"}
        self._init_library_db()
        if topics:
            targets = [t for t in topics if str(t).strip()]
        else:
            targets = [t["topic_id"] for t in self.list_library_topics()]
        stored_total = 0
        pages_total = 0
        topics_failed = 0
        selected = targets[:20]
        for tgt in selected:
            try:
                hr = self.harvest_library_topic(tgt, config, max_pages=2)
                stored_total += int(hr.get("stored_chunks", 0) or 0)
                pages_total += int(hr.get("pages_fetched", 0) or 0)
                if not hr.get("ok"):
                    topics_failed += 1
            except Exception:
                topics_failed += 1
        return {"ok": topics_failed == 0, "stored": stored_total, "pages_fetched": pages_total,
                "topics_processed": len(selected), "topics_failed": topics_failed,
                "partial": topics_failed > 0 and stored_total > 0}

    def audit_library_files(self) -> dict[str, Any]:
        """Non-destructive, approximate reconciliation; not a deletion list."""
        from .library_audit import audit_library
        return audit_library(self.library_db_path, self.library_items_dir)

    def get_library_stats(self, config: AppConfig | None = None) -> dict[str, Any]:
        self._init_library_db()
        max_bytes = self.get_library_max_bytes(config)
        max_gb = int(round(max_bytes / (1024**3)))
        cats: dict[str, dict[str, int]] = {}
        with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
            row = conn.execute(
                """
                SELECT COUNT(*),
                       COALESCE(SUM(CASE WHEN source_type='builtin' THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN source_type='web' THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(byte_size), 0)
                FROM library_items
                """
            ).fetchone()
            for crow in conn.execute(
                "SELECT category, COUNT(*), COALESCE(SUM(byte_size), 0) FROM library_items GROUP BY category"
            ).fetchall():
                cats[str(crow[0] or "general")] = {"count": int(crow[1] or 0), "bytes": int(crow[2] or 0)}
        total_items, builtin_items, web_items, total_bytes = (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))
        rem_bytes = max(0, max_bytes - total_bytes)
        skills_cnt = len(self.list_skills())
        topics_cnt = len(self._load_library_topics_raw())
        return {
            "ok": True,
            "total_items": total_items,
            "builtin_items": builtin_items,
            "web_items": web_items,
            "skills_count": skills_cnt,
            "topics_count": topics_cnt,
            "storage_notice": "Only indexed document bytes are counted. Actual disk use may be higher. Cleanup is unavailable and the storage target is not enforced.",
            "quota_enforced": False,
            "document_budget_notice": "Cooperating writes are limited by logical bytes in the immediate document directory; this is not a full library quota.",
            "cleanup_available": False,
            "total_bytes": total_bytes,
            "total_mb": round(total_bytes / (1024 * 1024), 2),
            "remaining_bytes": rem_bytes,
            "remaining_mb": round(rem_bytes / (1024 * 1024), 2),
            "remaining_gb": round(rem_bytes / (1024**3), 3),
            "max_bytes": max_bytes,
            "max_gb": max_gb,
            "usage_pct": round((total_bytes / max(1, max_bytes)) * 100.0, 4),
            "categories": cats,
            "library_dir": str(self.library_dir),
        }

    def build_internal_memory_manifest(self) -> dict[str, Any]:
        """Builds a compact map of all topics, categories, skills, SOPs, and custom tools Hermes already holds internally."""
        topics = [str(t.get("topic") or "") for t in self.list_library_topics() if t.get("topic")]
        skills = [s["slug"] for s in self.list_skills()]
        sops = [s["template_id"] for s in self.list_sop_templates()]
        custom_tools = [c["name"] for c in self.list_custom_tools(include_disabled=False)]
        self._init_library_db()
        cats: list[str] = []
        item_titles: list[str] = []
        try:
            with closing(sqlite3.connect(self.library_db_path)) as conn, conn:
                cats = [str(r[0]) for r in conn.execute("SELECT DISTINCT category FROM library_items").fetchall() if r[0]]
                item_titles = [
                    str(r[0])
                    for r in conn.execute("SELECT title FROM library_items ORDER BY pinned DESC, hits DESC, updated_at DESC LIMIT 20").fetchall()
                    if r[0]
                ]
        except Exception:
            pass
        return {
            "topics": topics,
            "categories": cats,
            "sample_titles": item_titles,
            "skills_count": len(skills),
            "sops_count": len(sops),
            "custom_tools": custom_tools,
        }

    def deep_internal_recall(self, query: str, *, limit: int = 4) -> dict[str, Any]:
        """Searches ALL internal files (Knowledge Library FTS5, MEMORY.md, USER.md, Skills, Sessions, SOPs) BEFORE web search."""
        q = (query or "").strip()
        if not q:
            return {"ok": True, "has_strong_match": False, "library_hits": [], "memory_hits": [], "sop_hits": []}
        lib_hits = self.search_library(q, limit=max(1, limit))
        mem_hits = self.search_memory_fts(q, limit=max(1, limit))
        sop_hits = self.match_sop_templates(q, limit=2)
        q_tokens = [w for w in re.findall(r"[a-z0-9_]+", q.lower()) if len(w) >= 3]
        needed_overlap = min(2, max(1, len(q_tokens)))
        strong_lib = False
        for h in lib_hits:
            blob = f"{h.get('title', '')} {h.get('summary', '')} {h.get('tags', '')}".lower()
            overlap = sum(1 for tok in q_tokens if tok in blob)
            if overlap >= needed_overlap and (float(h.get("quality_score", 0.0) or 0.0) >= 0.8 or len(lib_hits) >= 2):
                strong_lib = True
                break
        strong_mem = False
        if len(mem_hits) >= 2:
            combined_mem = " ".join(f"{m.get('ref', '')} {m.get('snippet', '')}" for m in mem_hits).lower()
            if sum(1 for tok in q_tokens if tok in combined_mem) >= needed_overlap:
                strong_mem = True
        strong = strong_lib or strong_mem
        return {
            "ok": True,
            "query": q,
            "has_strong_match": strong,
            "library_hits": lib_hits,
            "memory_hits": mem_hits,
            "sop_hits": [{"template_id": s["template_id"], "title": s["title"]} for s in sop_hits],
        }

    # ------------------------------------------------------------------
