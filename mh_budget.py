"""Shared in-memory request budgets (actual external attempts, not cache hits)."""
import os, time, threading
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timezone

DEFAULTS = {
    # per job, per user/day, global/day, global/month. Conservative starting caps,
    # NOT claims about any provider's plan. Set lower than your actual free quota.
    'musicbrainz': (32, 120, 800, 6000),
    'tavily': (8, 30, 60, 300),
    'gemini': (8, 30, 80, 500),
    'lrclib': (4, 30, 150, 1000),
    'cover': (8, 40, 300, 3000),
    'line_validate': (5, 40, 300, 3000),
}
scope = ContextVar('mh_request_scope', default=None)
lock = threading.RLock()
counts, cooldown = Counter(), {}
period = None

def limits(name):
    base = DEFAULTS[name]
    output = []
    for suffix, default in zip(('JOB','USER_DAY','DAY','MONTH'),base):
        try: output.append(max(0,int(os.getenv(f'MH_{name.upper()}_{suffix}',str(default)))))
        except ValueError: output.append(0)
    return tuple(output)

def bind(uid,checker):
    return scope.set({'uid':uid,'check':checker,'counts':Counter(),'denied':set()})

def unbind(token):
    scope.reset(token)

def check():
    current = scope.get()
    if current: current['check']()

def permit(name):
    global period
    check()
    current = scope.get()
    now = datetime.now(timezone.utc)
    month, day = now.strftime('%Y-%m'), now.strftime('%Y-%m-%d')
    uid = current['uid'] if current else 'gradio'
    job, per_user, daily, monthly = limits(name)
    with lock:
        if period != month:
            counts.clear(); period = month
        # Drop past daily/user counters; retain monthly totals.
        for k in list(counts):
            if k[0] in ('user','day') and k[1]!=day: counts.pop(k,None)
        keys = [('user',day,uid,name),('day',day,name),('month',month,name)]
        ok = time.monotonic() >= cooldown.get(name,0) and all(counts[k]<cap for k,cap in zip(keys,(per_user,daily,monthly)))
        if current: ok = ok and current['counts'][name]<job
        if not ok:
            if current: current['denied'].add(name)
            return False
        for k in keys: counts[k]+=1
        if current: current['counts'][name]+=1
        return True

def rate_limited(name,seconds=60):
    with lock: cooldown[name]=max(cooldown.get(name,0),time.monotonic()+max(60,min(seconds,3600)))

def snapshot():
    current=scope.get()
    return dict(current['counts']) if current else {}

def denied():
    current=scope.get()
    return sorted(current['denied']) if current else []
