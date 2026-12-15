"""显式运行登记及可中断的通道等待。"""
from contextlib import contextmanager
from contextvars import ContextVar
import uuid

from filelock import Timeout
from kbs.sb import model
from . import events

active = ContextVar('kbs_active', default=None)


class Cancelled(Exception):
    pass


def register(folder, scope=None, run_id=None):
    identity = model.safe_id(run_id or uuid.uuid4().hex)
    with model.guard(folder):
        path = folder/'runs'/(identity+'.run.json')
        if not path.exists():
            model.write(path, dict(id=identity, status='queued', scope=scope or {}))
            events.emit(folder, scope or {}, 'run', 'queued', identity)
    return identity


def cancel(folder, identity=None):
    with model.guard(folder):
        paths = ([folder/'runs'/(model.safe_id(identity)+'.run.json')] if identity
                 else list((folder/'runs').glob('*.run.json')))
        changed = []
        for path in paths:
            row = model.read(path)
            if row and row['status'] in ('queued','running'):
                row['status'] = 'cancelled'
                model.write(path,row)
                events.emit(folder,row['scope'],'run','cancelled',row['id'])
                changed.append(row['id'])
        return {'cancelled':changed}


def checkpoint():
    path = active.get()
    if path and model.read(path)['status'] == 'cancelled':
        raise Cancelled()


@contextmanager
def executing(folder, identity):
    path = folder/'runs'/(identity+'.run.json')
    token = active.set(path)
    lock = model.mutex(folder/'.run.lock')
    acquired = False
    try:
        while not acquired:
            checkpoint()
            try:
                lock.acquire(timeout=.1)
                acquired = True
            except Timeout:
                continue
        with model.guard(folder):
            checkpoint()
            model.write(path,{**model.read(path),'status':'running'})
        yield
    finally:
        if acquired:
            lock.release()
        active.reset(token)
        with model.guard(folder):
            row = model.read(path)
            if row['status'] != 'cancelled':
                model.write(path,{**row,'status':'finished'})
