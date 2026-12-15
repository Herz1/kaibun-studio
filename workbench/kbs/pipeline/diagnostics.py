"""Local stage error logs and short, redacted event messages."""
import os
import re
import shlex
import traceback
import uuid

from core import ROOT, SOURCE
from kbs.sb import model
from . import control, graph


SECRET_NAME = re.compile(r'(?:^|_)(?:API_KEY|TOKEN|SECRET)(?:_|$)', re.I)
PROVIDER_KEYS = ('ANTHROPIC_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY','OPENAI_API_KEY')
ENV_ASSIGNMENT = re.compile(r'^\s*(?:export\s+)?(\w+)\s*=\s*(.*)$')
AUTH_HEADER = re.compile(
    r'''(?im)\b((?:proxy-)?authorization["']?\s*[:=][ \t]*)(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\r\n;}]+)''')


def secrets():
    found = {value for name, value in os.environ.items() if SECRET_NAME.search(name) and len(value) >= 8}
    for path in (ROOT/'.env', SOURCE/'.env'):
        try:
            lines = path.read_text('utf-8-sig').splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            assignment = ENV_ASSIGNMENT.match(line)
            if assignment and SECRET_NAME.search(assignment[1]):
                try:
                    values = shlex.split(assignment[2], comments=True)
                except ValueError:
                    values = [assignment[2].strip().strip('"\'').strip()]
                value = values[0] if values else ''
                if len(value) >= 8:
                    found.add(value)
    return sorted(found, key=len, reverse=True)


def redact(value):
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    value = AUTH_HEADER.sub(r'\1[redacted]', value)
    known = secrets()
    if known:
        value = re.sub('|'.join(map(re.escape, known)), '[redacted]', value)
    provider_keys = provider_key_pattern()
    if provider_keys:
        value = provider_keys.sub('[redacted]',value)
    value = re.sub(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', '[redacted]', value)
    value = re.sub(r'(?i)\b(bearer\s+|(?:api[_ -]?key|x-api-key|access[_ -]?token)["\']?\s*[:=]\s*["\']?)[\w./+~=\-]+',
                   r'\1[redacted]', value)
    return re.sub(r'\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{30,})\b', '[redacted]', value)


def provider_key_pattern():
    values = {os.environ.get(key,'') for key in PROVIDER_KEYS}-{''}
    patterns = [re.escape(value) if len(value)>=8 else r'(?<!\w)'+re.escape(value)+r'(?!\w)'
                for value in sorted(values,key=len,reverse=True)]
    return re.compile('|'.join(patterns)) if patterns else None


def check_provider_output(value):
    pattern = provider_key_pattern()
    if not pattern:
        return

    def contains(item):
        if isinstance(item,str):
            return bool(pattern.search(item))
        if isinstance(item,dict):
            return any(contains(k) or contains(v) for k,v in item.items())
        if isinstance(item,list):
            return any(map(contains,item))
        return False

    if contains(value):
        raise ValueError('供应商输出含有凭据，已拒绝保存')


def session_environment():
    return {key:value for key,value in os.environ.items() if key not in PROVIDER_KEYS}


def message(exc):
    return redact(f'{type(exc).__name__}: {exc}')[:200]


def record(folder, stage, scope, exc, run_id=None, *, details=None):
    active = control.active.get()
    run_id = run_id or (active.name.removesuffix('.run.json') if active else None)
    recording = (folder.resolve(), run_id)
    name = '-'.join(str(scope[k]) for k in ('scene','beat','ticket') if scope.get(k)) or 'production'
    if scope.get('beats'):
        name += '-' + graph.digest(scope['beats'])[:8]
    name = re.sub(r'[^a-zA-Z0-9_-]', '_', name)
    path = folder/'runs/errors'/f'{run_id or uuid.uuid4().hex}-{stage}-{name}.txt'
    detail = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if details:
        detail += '\n' + details + '\n'
    for stream in ('stdout','stderr'):
        value = getattr(exc, stream, None)
        if value:
            detail += '\n' + stream + '\n' + (value.decode('utf-8', errors='replace') if isinstance(value,bytes) else value) + '\n'
    with model.guard(folder):
        recorded = getattr(exc, '_kbs_recordings', set())
        if recording in recorded:
            return message(exc)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as output:
            output.write(redact(detail).rstrip()+'\n\n')
        exc._kbs_recordings = recorded | {recording}
    return message(exc)
