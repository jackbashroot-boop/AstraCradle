"""Conservative uninstall preflight; never restore, move, or delete files.

Temporary safety containment until quarantine restore and its ledger have a
coordinated recovery protocol. Directory and ledger observations are not a
lock against another same-user process.
"""
from __future__ import annotations
import json, os, stat
from pathlib import Path

_MAX_LEDGER=8*1024*1024

def check_uninstall_quarantine(quarantine_dir, ledger_paths, *, delete_user_data, restore_quarantine_first):
    """Return (allowed, reason); uncertain or pending quarantine fails closed."""
    if not delete_user_data and not restore_quarantine_first:
        return True, ''
    if not getattr(os,'O_NOFOLLOW',0) or not getattr(os,'O_DIRECTORY',0):
        return False,'Safe quarantine inspection is not supported.'
    try:
        q=Path(quarantine_dir)
        try:st=os.lstat(q)
        except FileNotFoundError:st=None
        if st is not None:
            if not stat.S_ISDIR(st.st_mode):return False,'Quarantine directory is not a normal directory.'
            if not getattr(os,'O_NOFOLLOW',0) or not getattr(os,'O_DIRECTORY',0):return False,'Safe quarantine inspection is not supported.'
            fd=os.open(q,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                with os.scandir(fd) as entries:
                    if next(entries,None) is not None:return False,'Quarantine is not empty; data has been preserved.'
            finally:os.close(fd)
        for path in ledger_paths:
            p=Path(path)
            try:st=os.lstat(p)
            except FileNotFoundError:continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>_MAX_LEDGER:
                return False,'Quarantine ledger is unsafe or too large to inspect.'
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0))
            with os.fdopen(fd,'rb') as f:
                opened=os.fstat(f.fileno())
                if not stat.S_ISREG(opened.st_mode) or opened.st_nlink!=1:return False,'Quarantine ledger is unsafe to inspect.'
                raw=f.read(_MAX_LEDGER+1)
            if len(raw)>_MAX_LEDGER:return False,'Quarantine ledger is too large to inspect.'
            data=json.loads(raw)
            if not isinstance(data,list):return False,'Quarantine ledger format is invalid.'
            for e in data:
                if not isinstance(e,dict) or not {'dry_run','status','quarantine_paths'}.issubset(e):return False,'Quarantine ledger contains an invalid entry.'
                paths=e['quarantine_paths']
                if not isinstance(paths,list) or type(e['dry_run']) is not bool or not isinstance(e['status'],str):return False,'Quarantine ledger contains an invalid mapping.'
                if e['status'] not in ('applied','rolled_back','failed'):
                    return False,'Quarantine ledger has an unknown status; data has been preserved.'
                # Neither rolled_back nor failed proves that every recorded
                # file was successfully restored. Preserve recovery evidence.
                if not e['dry_run'] and paths:
                    return False,'Quarantine mappings require manual verification; data has been preserved.'
        return True,''
    except (OSError,UnicodeError,ValueError,TypeError):
        return False,'Quarantine state could not be verified; data has been preserved.'
