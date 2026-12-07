"""Read-only, bounded library reconciliation; never use for deletion decisions.

A database snapshot and directory listing cannot be atomic with current writers.
Unreferenced entries may be old versions, failed writes, concurrent writes, or
important data. No filenames or document contents are returned or removed.
"""
from __future__ import annotations
import os, re, sqlite3, stat
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

_NOTICE = ('Approximate, non-atomic snapshot. Unreferenced files may be old versions, '
           'failed writes or active writes. Do not delete files based on this report; '
           'cleanup and quota enforcement remain disabled.')
_ITEM = re.compile(r'[A-Za-z0-9_-]{1,200}\Z')
_DOCUMENT = re.compile(r'[A-Za-z0-9_-]{1,234}\.md\Z')

def audit_library(database: Path, items: Path, *, limit: int = 50000) -> dict:
    """Read current index paths and directory metadata; no creation or mutation."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50000:
        raise ValueError('limit out of range')
    nofollow, directory = getattr(os, 'O_NOFOLLOW', 0), getattr(os, 'O_DIRECTORY', 0)
    if not nofollow or not directory or os.scandir not in os.supports_fd:
        return {'ok':False,'error':'Safe directory inspection is not available on this platform.'}
    dfd = None
    try:
        database, items = Path(database), Path(items)
        # Refuse a symlink or shared inode. A same-user rename race is still
        # possible before SQLite opens the path; this is not process isolation.
        dbstat = os.lstat(database)
        if not stat.S_ISREG(dbstat.st_mode) or dbstat.st_nlink != 1:
            return {'ok':False,'error':'Library index is not a single-link regular file.'}
        dfd=os.open(items, os.O_RDONLY | directory | nofollow)
        root=os.path.abspath(str(items))
        uri='file:'+quote(os.path.abspath(str(database)),safe='/')+'?mode=ro'
        refs=set();invalid=0
        with closing(sqlite3.connect(uri,uri=True,timeout=2)) as conn:
            conn.execute('PRAGMA query_only = ON')
            rows=conn.execute('SELECT item_id, file_path FROM library_items LIMIT ?', (limit+1,)).fetchall()
            if len(rows)>limit:return {'ok':False,'error':'Index exceeds the audit limit; no conclusions were drawn.'}
            for item_id, path in rows:
                iid=str(item_id or ''); supplied=Path(str(path or ''));name=supplied.name
                valid=(bool(_ITEM.fullmatch(iid)) and len(iid)<=200 and supplied.is_absolute()
                       and os.path.abspath(str(supplied))==os.path.join(root,name)
                       and (name==iid+'.md' or bool(re.fullmatch(re.escape(iid)+r'--[0-9a-f]{32}\.md',name))))
                if valid:refs.add(name)
                else:invalid+=1
        result={'ok':True,'indexed_rows':len(rows),'invalid_index_paths':invalid,'referenced_present':0,
                'referenced_missing_or_unsafe':0,'unreferenced_recognized':0,
                'unrecognized_or_unsafe':0,'notice':_NOTICE}
        seen=set();count=0
        with os.scandir(dfd) as entries:
            for entry in entries:
                count+=1
                if count>limit:return {'ok':False,'error':'Items directory exceeds the audit limit; no conclusions were drawn.'}
                name=entry.name
                st=entry.stat(follow_symlinks=False)
                safe=stat.S_ISREG(st.st_mode) and st.st_nlink==1
                if name in refs:
                    seen.add(name)
                    if safe:result['referenced_present']+=1
                    else:result['referenced_missing_or_unsafe']+=1
                elif safe and _DOCUMENT.fullmatch(name):result['unreferenced_recognized']+=1
                else:result['unrecognized_or_unsafe']+=1
        result['referenced_missing_or_unsafe']+=len(refs-seen)
        return result
    except (OSError,sqlite3.Error,ValueError):
        return {'ok':False,'error':'Library audit could not complete safely; no conclusions were drawn.'}
    finally:
        if dfd is not None:os.close(dfd)
