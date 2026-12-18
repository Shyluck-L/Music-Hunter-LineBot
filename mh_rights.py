"""Lyrics access and rights are distinct. Fail closed on absent or invalid records."""
import os,json,threading,time
from datetime import datetime,timezone
from pathlib import Path
from hashlib import sha256

LOCK=threading.Lock()
CACHE={}
def uid_allowed(uid,private):
    mode=os.getenv('LINE_LYRICS_ACCESS','private').strip().lower()
    allow_group=os.getenv('LINE_LYRICS_ALLOW_GROUP','false').lower()=='true'
    if not private and not allow_group: return False
    if mode=='public': return True
    if mode!='private': return False
    users={x.strip() for x in os.getenv('LINE_LYRICS_USER_IDS','').replace(';',',').split(',') if x.strip()}
    return uid in users

def records():
    path=Path(os.getenv('LINE_LYRICS_RIGHTS_FILE','lyrics_rights.json'))
    try:
        configured=os.getenv('LINE_LYRICS_RIGHTS_JSON')
        raw=configured.encode() if configured is not None else path.read_bytes()
        if len(raw)>1_000_000: return []
        data=json.loads(raw)
        return data if isinstance(data,list) else []
    except (OSError,ValueError): return []

def valid(rec,recording_id,action,source_id=None,now=None):
    if not isinstance(rec,dict) or not recording_id or rec.get('recording_id')!=recording_id: return False
    if rec.get('verified') is not True or not str(rec.get('evidence','')).strip() or not str(rec.get('rights_version','')).strip(): return False
    if rec.get('territory')!='worldwide': return False # cannot verify LINE recipient's country
    if rec.get('source')!='lrclib' or not str(rec.get('source_id','')).isdigit(): return False
    if source_id is not None and str(rec.get('source_id'))!=str(source_id): return False
    try:
        expires=datetime.fromisoformat(str(rec['expires_at']).replace('Z','+00:00'))
        if expires.tzinfo is None or expires<=(now or datetime.now(timezone.utc)): return False
    except (KeyError,TypeError,ValueError): return False
    perms=rec.get('permissions',[])
    if not isinstance(perms,list): return False
    required={'original':{'reproduce','provide_original'},'translate':{'reproduce','provide_original','translate','provide_translation','send_to_translation_service'},'cache':{'cache'}}.get(action)
    return bool(required and required<=set(x for x in perms if isinstance(x,str)))

def authorization(recording_id,action,source_id=None):
    for rec in records():
        if valid(rec,recording_id,action,source_id): return rec
    return None

def translation_key(rec,lines):
    return (str(rec['recording_id']),str(rec['source_id']),str(rec['rights_version']),'zh-TW',sha256('\n'.join(lines).encode()).hexdigest())

def cache_get(key):
    with LOCK:
        item=CACHE.get(key)
        if item and time.monotonic()-item[0]<1800: return dict(item[1])
        CACHE.pop(key,None)
        return {}

def cache_put(key,translated):
    with LOCK:
        if len(CACHE)>=200: CACHE.pop(next(iter(CACHE)),None)
        CACHE[key]=(time.monotonic(),dict(translated))
