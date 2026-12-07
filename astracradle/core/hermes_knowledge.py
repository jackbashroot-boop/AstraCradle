from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path


def init_library_db(db_path: Path, items_dir: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    items_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS library_items (
                item_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_url TEXT DEFAULT '',
                tags TEXT DEFAULT '',
                summary TEXT DEFAULT '',
                file_path TEXT NOT NULL,
                byte_size INTEGER DEFAULT 0,
                hits INTEGER DEFAULT 0,
                quality_score REAL DEFAULT 1.0,
                incorrect INTEGER DEFAULT 0,
                pinned INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL,
                expires_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS library_fts
            USING fts5(item_id UNINDEXED, title, category, tags, summary, body)
            """
        )
        conn.commit()


def extract_version_tags(text: str) -> str:
    found = re.findall(r"\b(?:python\s*3\.\d+|rust\s*1\.\d+|rocm\s*\d+(?:\.\d+)?|202[4-9])\b", (text or "").lower())
    norm = [re.sub(r"\s+", "", f) for f in found]
    seen: list[str] = []
    for t in norm:
        if t not in seen:
            seen.append(t)
    return " ".join(seen[:6])


def chunk_documentation_text(text: str, *, max_chunk_chars: int = 3600, max_chunks: int = 5) -> list[str]:
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for ln in lines:
        if buf_len + len(ln) + 1 > max_chunk_chars and buf:
            chunk = "\n".join(buf).strip()
            if chunk:
                chunks.append(chunk)
                if len(chunks) >= max_chunks:
                    break
            buf = [ln]
            buf_len = len(ln) + 1
        else:
            buf.append(ln)
            buf_len += len(ln) + 1
    if buf and len(chunks) < max_chunks:
        tail = "\n".join(buf).strip()
        if tail:
            chunks.append(tail)
    return chunks


def stable_harvest_chunk_id(topic_id: str, source: str, part_index: int) -> str:
    """Deterministic identity across process restarts; never normalizes IDs.

    Legacy randomized IDs are intentionally not deleted or guessed during
    migration; the first new harvest may add another retained record.
    """
    import hashlib
    import json
    if not isinstance(topic_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,150}", topic_id):
        raise ValueError("Invalid topic identifier")
    if not isinstance(source, str) or not source or len(source) > 8192:
        raise ValueError("Invalid source identifier")
    if type(part_index) is not int or not 0 <= part_index < 4:
        raise ValueError("Invalid chunk index")
    key=json.dumps([topic_id,source,part_index],ensure_ascii=False,separators=(",", ":")).encode("utf-8")
    return topic_id + "-v2-" + hashlib.sha256(key).hexdigest()[:32]


def topic_slug(topic: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (topic or "").strip().lower()).strip("_")
    return f"topic_{s[:40]}" if s else "topic_general"


def simplify_search_keywords(query: str, max_words: int = 5) -> str:
    stop = {
        "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "completely",
        "currently", "do", "does", "for", "from", "how", "i", "in", "info", "information",
        "into", "is", "it", "my", "needed", "now", "of", "on", "or", "save", "section",
        "tactics", "that", "the", "think", "this", "to", "what", "with", "you", "your",
    }
    words = re.findall(r"[A-Za-z0-9_+]+(?:[.-][A-Za-z0-9_+]+)*", query or "")
    kept = [w for w in words if w.lower() not in stop and len(w) >= 2]
    if not kept:
        kept = words
    return " ".join(kept[:max_words]).strip()
