"""Experimental SQLite-only reversible library index archive.

Not connected to product actions. Archiving preserves document files and does
not reclaim disk or enforce quota. It does not coordinate filesystem writers,
validate document paths, migrate topics, or protect against a malicious process
with access to the database. SQLite transactions cover database changes only.
"""
from __future__ import annotations
import json, os, re, secrets, sqlite3, stat
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

_COLS=('item_id','title','category','source_type','source_url','tags','summary','file_path','byte_size','hits','quality_score','incorrect','pinned','created_at','updated_at','last_used_at','expires_at')
_FTS=('item_id','title','category','tags','summary','body')
_CREATE='CREATE TABLE IF NOT EXISTS library_index_archive (archive_id TEXT PRIMARY KEY, item_id TEXT NOT NULL, item_json TEXT NOT NULL, fts_json TEXT NOT NULL, archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)'

def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',value):raise ValueError('Invalid item ID')
    return value

def _connect_existing(db_path):
    path=Path(db_path)
    st=os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:raise ValueError('Unsafe database path')
    uri='file:'+quote(os.path.abspath(str(path)),safe='/')+'?mode=rw'
    return sqlite3.connect(uri,uri=True,timeout=5,isolation_level=None)

def archive_index(db_path: Path, item_id: str) -> str:
    """Atomically hide one item and its FTS entries; never remove a document."""
    _id(item_id)
    with closing(_connect_existing(db_path)) as db:
        try:
            db.execute('BEGIN IMMEDIATE')
            db.execute(_CREATE)
            row=db.execute('SELECT '+','.join(_COLS)+' FROM library_items WHERE item_id=?',(item_id,)).fetchone()
            if row is None:raise KeyError('Item not found')
            fts=db.execute('SELECT '+','.join(_FTS)+' FROM library_fts WHERE item_id=? LIMIT 17',(item_id,)).fetchall()
            if len(fts)>16:raise ValueError('Unexpected duplicate FTS rows; refusing archive')
            archive_id=secrets.token_hex(16)
            db.execute('INSERT INTO library_index_archive(archive_id,item_id,item_json,fts_json) VALUES(?,?,?,?)',(archive_id,item_id,json.dumps(row,ensure_ascii=False,allow_nan=False),json.dumps(fts,ensure_ascii=False,allow_nan=False)))
            db.execute('DELETE FROM library_fts WHERE item_id=?',(item_id,))
            result=db.execute('DELETE FROM library_items WHERE item_id=?',(item_id,))
            if result.rowcount != 1:raise RuntimeError('Item changed unexpectedly')
            db.commit();return archive_id
        except BaseException:
            db.rollback();raise

def restore_index(db_path: Path, archive_id: str) -> str:
    """Restore archived metadata and FTS if the item ID is still unoccupied."""
    if not isinstance(archive_id,str) or not re.fullmatch(r'[0-9a-f]{32}',archive_id):raise ValueError('Invalid archive ID')
    with closing(_connect_existing(db_path)) as db:
        try:
            db.execute('BEGIN IMMEDIATE')
            record=db.execute('SELECT item_id,item_json,fts_json FROM library_index_archive WHERE archive_id=?',(archive_id,)).fetchone()
            if record is None:raise KeyError('Archive not found')
            iid=_id(record[0]);item=json.loads(record[1]);fts=json.loads(record[2])
            if not isinstance(item,list) or len(item)!=len(_COLS) or item[0]!=iid or not isinstance(fts,list) or len(fts)>16:raise ValueError('Invalid archive record')
            if any(not isinstance(row,list) or len(row)!=len(_FTS) or row[0]!=iid for row in fts):raise ValueError('Invalid archived search rows')
            if db.execute('SELECT 1 FROM library_items WHERE item_id=?',(iid,)).fetchone() or db.execute('SELECT 1 FROM library_fts WHERE item_id=?',(iid,)).fetchone():
                raise ValueError('Item or search ID is already in use; archive preserved')
            db.execute('INSERT INTO library_items('+','.join(_COLS)+') VALUES ('+','.join('?' for _ in _COLS)+')',item)
            for row in fts:db.execute('INSERT INTO library_fts('+','.join(_FTS)+') VALUES ('+','.join('?' for _ in _FTS)+')',row)
            db.execute('DELETE FROM library_index_archive WHERE archive_id=?',(archive_id,))
            db.commit();return iid
        except BaseException:
            db.rollback();raise
