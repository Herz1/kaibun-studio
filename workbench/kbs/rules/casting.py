"""Additive Fish cast roles from the 283 casting catalogue."""
from hashlib import sha256
import json
from pathlib import Path


SETTINGS = json.loads(Path(__file__).with_suffix('.json').read_bytes())


def role_for(role,actor_id=None):
    role=SETTINGS['aliases'].get(role,role)
    actor=(actor_id or '').strip()
    if role!='passerby' or not actor:
        return role
    pool=SETTINGS['passerbyPool']
    return pool[int.from_bytes(sha256(actor.encode()).digest(),'big')%len(pool)]
