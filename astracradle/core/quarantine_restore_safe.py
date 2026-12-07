"""Experimental no-overwrite quarantine copy primitive. Not a complete rollback.

No ledger edits, source deletion, directory creation or automatic retry. Caller
must coordinate all writers, preserve quarantine and report partial outcomes.
This POSIX-oriented implementation fails closed on unsupported platforms.
"""
from __future__ import annotations
import os, re, secrets, stat
from pathlib import Path

_MAX_BYTES = 1024 * 1024 * 1024

def _absolute_parts(path):
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts or not p.name:raise ValueError('Unsafe path')
    return p

def _open_dir(path):
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts:raise ValueError('Unsafe directory')
    nofollow=getattr(os,'O_NOFOLLOW',0);directory=getattr(os,'O_DIRECTORY',0)
    if not nofollow or not directory or os.open not in os.supports_dir_fd:raise OSError('Unsupported platform')
    fd=os.open('/',os.O_RDONLY|directory|nofollow)
    try:
        for part in p.parts[1:]:
            new=os.open(part,os.O_RDONLY|directory|nofollow,dir_fd=fd)
            os.close(fd);fd=new
        return fd
    except BaseException:
        os.close(fd);raise

def copy_from_quarantine(quarantine_root, entry_id, source, destination):
    """Copy a known quarantine entry to an absent destination; retain source.

    Paths are untrusted. Final publication uses same-directory link, which
    atomically refuses existing destinations. Ancestor symlinks, hardlinked
    quarantine sources, files larger than 1 GiB, and missing destination
    parents are refused. The caller must not equate this with a committed
    ledger transaction. This is not isolation from hostile same-user races.
    """
    root=_absolute_parts(quarantine_root)
    q=_absolute_parts(source);dest=_absolute_parts(destination)
    if not isinstance(entry_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',entry_id):raise ValueError('Invalid entry id')
    if q.parent != root / entry_id or dest == q or dest == root or root in dest.parents:
        raise ValueError('Path is outside the expected quarantine entry or destination is in quarantine')
    if os.link not in os.supports_dir_fd or os.unlink not in os.supports_dir_fd:raise OSError('Unsupported platform')
    qdir=ddir=src=tmpfd=None;tmp=None;created=False
    try:
        qdir=_open_dir(q.parent);ddir=_open_dir(dest.parent)
        src=os.open(q.name,os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0),dir_fd=qdir)
        st=os.fstat(src)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > _MAX_BYTES:
            raise OSError('Quarantine entry is not an eligible single-link regular file')
        tmp='.astracradle-restore-'+secrets.token_hex(16)+'.tmp'
        tmpfd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,st.st_mode & 0o777,dir_fd=ddir)
        created=True
        # Copy bounded bytes, refusing a changing source; do not follow paths.
        total=0
        while True:
            block=os.read(src,1024*1024)
            if not block:break
            total+=len(block)
            if total>_MAX_BYTES:raise OSError('Quarantine file grew beyond limit')
            view=memoryview(block)
            while view:
                written=os.write(tmpfd,view)
                if written<=0:raise OSError('Short write')
                view=view[written:]
        after=os.fstat(src)
        if total != st.st_size or (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(st.st_size,st.st_mtime_ns,st.st_ctime_ns):
            raise OSError('Quarantined file changed during copy')
        os.fsync(tmpfd);os.close(tmpfd);tmpfd=None
        os.link(tmp,dest.name,src_dir_fd=ddir,dst_dir_fd=ddir,follow_symlinks=False)
        os.fsync(ddir)
    finally:
        if tmpfd is not None:os.close(tmpfd)
        if created and tmp is not None and ddir is not None:
            try:os.unlink(tmp,dir_fd=ddir)
            except FileNotFoundError:pass
        if src is not None:os.close(src)
        if ddir is not None:os.close(ddir)
        if qdir is not None:os.close(qdir)
