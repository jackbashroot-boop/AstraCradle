"""Linux read-only hardware inventory and local snapshot store."""
from __future__ import annotations
import json, os, platform, re, tempfile, time
from pathlib import Path

INTERVAL=4*60*60
MAX_STORE=2_000_000

def _read(p,limit=256):
    try:
        with p.open('r',encoding='utf8',errors='replace') as f:s=f.read(limit).strip()
        return ''.join(c for c in s if c.isprintable() or c in '\n\t') or None
    except OSError:return None

def collect(sysroot=Path('/sys'),procroot=Path('/proc')):
    errors=[];cpuinfo=_read(procroot/'cpuinfo',131072)
    model=vendor=None
    if cpuinfo:
        for line in cpuinfo.splitlines():
            k,sep,v=line.partition(':')
            if sep and k.strip()=='model name' and not model:model=v.strip()[:256]
            if sep and k.strip()=='vendor_id' and not vendor:vendor=v.strip()[:256]
    else:errors.append('CPU details unavailable')
    if not model:errors.append('CPU model unavailable')
    if not vendor:errors.append('CPU vendor unavailable')
    total=None
    meminfo=_read(procroot/'meminfo',65536)
    match=re.search(r'^MemTotal:\s*(\d+)\s*kB',meminfo or '',re.M)
    if match:total=int(match.group(1))*1024
    else:errors.append('RAM total unavailable')
    gpu=[]
    drm=sysroot/'class/drm'
    if not drm.exists():errors.append('Graphics information unavailable')
    for p in sorted(drm.glob('card[0-9]*'))[:64]:
        if not re.fullmatch(r'card\d+',p.name):continue
        gpu.append({'card':p.name,'vendor_id':_read(p/'device/vendor'),'device_id':_read(p/'device/device')})
    if not gpu:errors.append('No GPU reported by the accessible DRM interface')
    storage=[];block=sysroot/'class/block'
    if not block.exists():errors.append('Storage information unavailable')
    for p in sorted(block.glob('*'))[:128]:
        if (p/'partition').exists() or p.name.startswith(('loop','ram','zram')):continue
        sectors=_read(p/'size')
        storage.append({'device':p.name,'model':_read(p/'device/model'),'size_bytes':int(sectors)*512 if sectors and sectors.isdigit() else None})
    if not storage:errors.append('No storage devices reported by the accessible block interface')
    board=sysroot/'class/dmi/id'
    board_vendor=_read(board/'board_vendor');board_model=_read(board/'board_name')
    if not board_vendor or not board_model:errors.append('Motherboard identity partly or wholly unavailable')
    errors.append('RAM module details, device health and peripherals are not included')
    return {'schema':1,'cpu':{'model':model,'vendor_id':vendor,'architecture':platform.machine()},'ram_total_bytes':total,
            'motherboard':{'vendor':board_vendor,'model':board_model},'graphics':gpu,'storage':storage,'limitations':errors+['Unprivileged snapshot; missing hardware is not proof of removal.','Serial numbers and MAC addresses are not collected.']}

def load(path):
    if path.is_symlink():raise ValueError('inventory path is a symlink')
    if not path.exists():return {}
    with path.open('rb') as f:data=f.read(MAX_STORE+1)
    if len(data)>MAX_STORE:raise ValueError('inventory too large')
    data=json.loads(data)
    if not isinstance(data,dict) or data.get('schema')!=1:raise ValueError('invalid inventory')
    return data

def refresh(path, collector=collect, now=None, force=False):
    """Return last snapshot or atomically save a new one; failure leaves old file.

    Caller must serialize concurrent refreshes. No background scheduling here.
    """
    path=Path(path);prev=load(path);now=time.time() if now is None else now
    oldtime=prev.get('refreshed_at',0)
    if prev and not force and isinstance(oldtime,(float,int)) and 0<=now-oldtime<INTERVAL:return prev
    current=collector()
    if not isinstance(current,dict) or current.get('schema')!=1:raise ValueError('invalid collection result')
    history=prev.get('history',[])
    if not isinstance(history,list):raise ValueError('invalid history')
    old=prev.get('current')
    if isinstance(old,dict) and old!=current:history=(history+[{'refreshed_at':oldtime,'inventory':old}])[-12:]
    result={'schema':1,'refreshed_at':now,'current':current,'history':history}
    raw=json.dumps(result,ensure_ascii=False,indent=2).encode()
    if len(raw)>MAX_STORE:raise ValueError('inventory too large')
    path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.inventory-',dir=path.parent)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        if path.is_symlink():raise ValueError('inventory path is a symlink')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return result

if __name__=='__main__':
    print(json.dumps(collect(),ensure_ascii=False))
