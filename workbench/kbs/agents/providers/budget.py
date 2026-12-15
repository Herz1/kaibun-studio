"""Reserve each actual call under the production lock, including retries."""
from contextlib import contextmanager
import time

from kbs.sb import model


CLAUDE_TIERS = {'claude-cli':'CLI','anthropic-api':'Messages API'}


class Exhausted(RuntimeError):
    pass


def usage_path(folder,provider):
    stem = 'claude' if provider in CLAUDE_TIERS else provider
    return folder/'runs'/f'{stem}-usage.json'


def remaining(folder,provider,rows=None):
    board = model.read(folder/'storyboard.json')
    settings = board.get('budget',{})
    limit = settings.get('calls',{}).get(provider)
    if limit is None and provider not in CLAUDE_TIERS:
        return None
    if rows is None:
        rows = model.read(usage_path(folder,provider),[])
    if limit is None:
        return max(0,settings.get('claudeCalls',len(board['scenes'])+20)-len(rows))
    count = sum(row.get('provider',row.get('tier')) in (provider,CLAUDE_TIERS.get(provider,provider))
                for row in rows)
    return max(0,limit-count)


@contextmanager
def reserve(folder,provider,key,tier):
    path = usage_path(folder,provider)
    with model.guard(folder):
        rows = model.read(path,[])
        if remaining(folder,provider,rows)==0:
            raise Exhausted(provider+' 调用预算已用完')
        index = len(rows)
        rows.append(dict(key=key,provider=provider,tier=CLAUDE_TIERS.get(provider,tier),
                         at=time.time(),status='running'))
        model.write(path,rows)
    started = time.monotonic()
    outcome = {'status':'failed','total_cost_usd':None}
    try:
        yield outcome
        outcome['status'] = 'done'
    finally:
        with model.guard(folder):
            rows = model.read(path)
            rows[index].update(outcome,seconds=time.monotonic()-started)
            model.write(path,rows)
