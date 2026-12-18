"""Private personal-study access only; no per-song rights database."""
import os
import re

def uid_allowed(uid, private):
    if not private or not uid:
        return False
    if os.getenv('LINE_LYRICS_ACCESS','private').strip().lower()!='private':
        return False
    if os.getenv('LINE_LYRICS_PERSONAL_MODE','false').strip().lower()!='true':
        return False
    # One owner ID only. A group or a public setting cannot override this.
    users={x for x in re.split(r'[,;\s]+',os.getenv('LINE_LYRICS_USER_IDS','').strip()) if x}
    return len(users)==1 and uid in users
