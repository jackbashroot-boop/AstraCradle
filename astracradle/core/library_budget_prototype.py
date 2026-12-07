"""Experimental bounded append-only document writes, NOT a full library quota.

The unreleased Astra library store uses this cooperative POSIX directory lock.
Older releases, other code paths and uncooperative processes may not use it.
Never deletes or overwrites files. The logical-byte count covers immediate regular
files in one directory, not SQLite, skills, backups, disk blocks or other folders.
This is not an enforced total-library quota or a complete recovery mechanism.
"""
from __future__ import annotations
import errno, os, re, secrets, stat, time
from pathlib import Path
try:
    import fcntl
except ImportError:
    fcntl = None

class BudgetUnavailable(RuntimeError):pass
class BudgetExceeded(RuntimeError):pass

def write_immutable_with_budget(items_dir: Path, item_id: str, content: str, limit_bytes: int, *, max_entries: int=50000) -> tuple[str,int]:
    """Append under a cooperative lock if all immediate file sizes fit.

    Reject symlinks, subdirectories, unexpected entries and unsupported systems.
    Other writers must take the identical directory flock for this to work.
    Partial or unpublished files after an I/O error are intentionally retained.
    """
    if not isinstance(item_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',item_id):raise ValueError('Invalid item ID')
    if not isinstance(content,str):raise ValueError('Invalid content')
    if type(limit_bytes) is not int or limit_bytes<0 or type(max_entries) is not int or not 1<=max_entries<=50000:raise ValueError('Invalid budget')
    if fcntl is None or not getattr(os,'O_NOFOLLOW',0) or not getattr(os,'O_DIRECTORY',0) or os.open not in os.supports_dir_fd or os.scandir not in os.supports_fd:
        raise BudgetUnavailable('Safe budget accounting is not supported')
    raw=content.encode('utf-8');dfd=os.open(items_dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        deadline=time.monotonic()+2.0
        while True:
            try:
                fcntl.flock(dfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES,errno.EAGAIN):
                    raise BudgetUnavailable('Document budget locking is unavailable') from exc
                if time.monotonic()>=deadline:
                    raise BudgetUnavailable('Document budget is busy; retry later') from exc
                time.sleep(0.05)
        total=0;entries_count=0
        with os.scandir(dfd) as entries:
            for entry in entries:
                entries_count+=1
                if entries_count>max_entries:raise BudgetUnavailable('Document directory has too many entries')
                st=entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:raise BudgetUnavailable('Directory contains nonregular or shared files')
                total+=st.st_size
                if total>limit_bytes:raise BudgetExceeded('Document budget is exceeded; no files were deleted')
        if total+len(raw)>limit_bytes:raise BudgetExceeded('Document budget would be exceeded; no files were deleted')
        name=item_id+'--'+secrets.token_hex(16)+'.md'
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dfd)
        with os.fdopen(fd,'wb') as out:
            out.write(raw);out.flush();os.fsync(out.fileno())
        os.fsync(dfd)
        return name,len(raw)
    finally:
        os.close(dfd)
