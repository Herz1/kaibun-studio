"""可恢复的顺序事件及场级静默倒计时。"""
import json
import time
from kbs.sb.model import guard


def tail(file):
    file.seek(0, 2)
    size = file.tell()
    end = size
    while end:
        start = max(0, end - 4096)
        file.seek(start)
        block = file.read(end-start)
        pos = block.rfind(b'\n', 0, len(block) - (end == size))
        if pos >= 0:
            file.seek(start + pos + 1)
            break
        end = start
    else:
        file.seek(0)
    return file.readline()


def emit(folder, scope, stage, status, msg, agent='rule', progress=None, at=None):
    with guard(folder), (folder/'events.jsonl').open('a+b') as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(-1, 2)
            if f.read(1) != b'\n':
                f.seek(-len(tail(f)), 2)
                f.truncate()
        previous = tail(f)
        event = dict(seq=json.loads(previous)['seq']+1 if previous else 1,
                     at=time.time() if at is None else at, scope=scope, stage=stage,
                     status=status, agent=agent, progress=progress, msg=msg)
        f.write(json.dumps(event, ensure_ascii=False).encode()+b'\n')
    return event


def snapshot(folder, seq=0):
    path = folder/'events.jsonl'
    try:
        with path.open('rb') as f:
            return [e for line in f if line.endswith(b'\n') for e in [json.loads(line)] if e['seq'] > seq]
    except FileNotFoundError:
        return []


def since(folder, seq=0):
    if not (folder/'events.jsonl').exists():
        return []
    with guard(folder):
        return snapshot(folder, seq)


def release(events, scene, window=90, mode='semi', now=None):
    remaining = 0 if mode == 'auto' else (90 if window == 'after-scene' else window)
    initial = remaining
    active = None
    tickets = set()
    ready = watched = needs_listen = False
    # 旧版事件以混音完成为里程碑，新增作品直接记录可播时刻。
    has_gate = any(e['stage']=='gate' and e['scope'].get('scene')==scene for e in events)
    for e in events:
        sid=e['scope'].get('scene')
        if sid != scene and (sid!='production' or e['stage']!='ticket'):
            continue
        at = e['at']
        if active is not None:
            remaining = max(0, remaining - (at - active))
        if e['stage'] == 'ticket':
            key = e['scope'].get('ticket', e['msg'])
            if e['status'] in ('done','closed','applied','rejected','note'):
                tickets.discard(key)
            else:
                tickets.add(key)
        if e['stage'] == 'approve' and ready and not needs_listen:
            remaining, watched = 0, True
        if e['stage'] == 'playback' and e['status'] == 'ended':
            watched = True
        if e['stage'] == 'gate':
            ready = e['status'] in ('playable','needs-listen')
            needs_listen = e['status'] == 'needs-listen'
            remaining, watched = initial, False
        elif e['stage'] == 'mix' and not has_gate:
            ready = e['status'] == 'done'
            if not ready:
                remaining, watched = initial, False
        active = at if ready and not needs_listen and not tickets and (window != 'after-scene' or watched or mode == 'auto') else None
    if active is not None:
        remaining = max(0, remaining - ((time.time() if now is None else now) - active))
    status = ('pending' if not ready else 'needs-listen' if needs_listen else 'paused' if tickets else 'playable' if active is None
              else 'released' if not remaining else 'countdown')
    return dict(status=status, remaining=remaining)
