"""分镜存储、结构校验与稳定路径。"""
import json
import math
import os
import secrets
import time
import uuid
from functools import lru_cache
from pathlib import Path
import re

from core import CONFIG, ROOT, safe_id
from filelock import FileLock

try:
    import orjson
except ImportError:
    orjson = None

ACTORS = {'human', 'rule', 'gemini', 'claude', 'antigravity', 'codex', 'openai', 'session'}
SCHEMA = json.loads(Path(__file__).with_name('schema.json').read_bytes())


def read(path, default=None):
    if not path.exists():
        return default
    raw = path.read_bytes()
    return orjson.loads(raw) if orjson and not raw.startswith(b'\xef\xbb\xbf') else json.loads(raw)


def encode(value):
    return orjson.dumps(value) if orjson else json.dumps(
        value,ensure_ascii=False,allow_nan=False,separators=(',', ':')).encode()


def write_bytes(path,raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_bytes(raw)
        for attempt in range(12):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(.02 * (1 + attempt))
    finally:
        temp.unlink(missing_ok=True)


def write(path,value):
    write_bytes(path,encode(value))


def directory(identity, root=ROOT):
    return Path(root) / 'productions' / safe_id(identity)


@lru_cache(maxsize=256)
def mutex(path):
    return FileLock(str(path))


def guard(folder):
    folder.mkdir(parents=True, exist_ok=True)
    return mutex(folder / '.edit.lock')


def default_voice_engine():
    return CONFIG.get('voice_engine', 'irodori')


def new(identity='zz-story', title='未命名'):
    return dict(sb='1.0', id=safe_id(identity), title=title, mode='semi', silenceWindow=90,
                voiceEngine=default_voice_engine(), style={}, cast={}, scenes=[], _src={}, _lock=[])


def scene_id(scenes):
    used = {s['id'] for s in scenes}
    n = 1
    while f's{n:02}' in used:
        n += 1
    return f's{n:02}'


def beat_id(scene):
    used = {b['id'] for b in scene['beats']}
    while True:
        suffix = ''.join(secrets.choice('abcdefghijklmnopqrstuvwxyz234567') for _ in range(4))
        identity = scene['id'] + '-' + suffix
        if identity not in used:
            return identity


def select(items, identity):
    for item in items:
        if item['id'] == identity:
            return item
    raise ValueError('找不到 ID ' + str(identity))


def owner(sb, path):
    parts = path.split('/')
    if not all(parts) or any('.' in p or p.startswith('_') for p in parts):
        raise ValueError('字段路径无效 ' + path)
    chain = [(sb, parts)]
    if parts[0] == 'scenes' and len(parts) >= 2:
        scene = select(sb['scenes'], parts[1])
        chain.append((scene, parts[2:]))
        if parts[2:3] == ['beats'] and len(parts) >= 4:
            chain.append((select(scene['beats'], parts[3]), parts[4:]))
    return chain


def overlaps(a, b):
    return a == '*' or b == '*' or a == b or a.startswith(b + '.') or b.startswith(a + '.')


def locked(chain):
    return any(overlaps(lock, '.'.join(keys) or '*') for obj, keys in chain for lock in obj.get('_lock', []))


def get(obj, parts, default=None):
    for key in parts:
        if isinstance(obj, list) and key.isdecimal() and int(key) < len(obj):
            obj = obj[int(key)]
        elif isinstance(obj, dict) and key in obj:
            obj = obj[key]
        else:
            return default
    return obj


def assign(obj, parts, value, unset=False):
    for key in parts[:-1]:
        if isinstance(obj, list):
            obj = obj[index(key, obj)]
        elif isinstance(obj, dict):
            obj = obj.setdefault(key, {})
        else:
            raise ValueError('字段父级不是对象')
    key = index(parts[-1], obj) if isinstance(obj, list) else parts[-1]
    if unset:
        if isinstance(obj, list) or key in obj:
            del obj[key]
    else:
        obj[key] = value


def index(key, items):
    if not key.isdecimal() or int(key) >= len(items):
        raise ValueError('数组下标越界 ' + key)
    return int(key)


_TYPES = dict(object=dict, array=list, string=str, number=(int, float), integer=int, null=type(None), boolean=bool)


def check(value, spec, path=''):
    if '$ref' in spec:
        spec = SCHEMA['$defs'][spec['$ref'].split('/')[-1]]
    if 'anyOf' in spec:
        for alt in spec['anyOf']:
            try:
                check(value, alt, path)
                return
            except ValueError:
                pass
        raise ValueError(path + ' 值或字段无效')
    typ = spec.get('type')
    if typ and (not isinstance(value, _TYPES[typ]) or typ in ('number','integer') and isinstance(value, bool)):
        raise ValueError(path + ' 类型应为 ' + typ)
    if 'enum' in spec and value not in spec['enum']:
        raise ValueError(path + ' 不在允许的枚举中')
    if 'const' in spec and (type(value) is not type(spec['const']) or value != spec['const']):
        raise ValueError(path + ' 与固定值不符')
    if 'pattern' in spec and not re.fullmatch(spec['pattern'], value):
        raise ValueError(path + ' 格式无效')
    if isinstance(value,str) and len(value) < spec.get('minLength',0):
        raise ValueError(path + ' 字符数不足')
    if typ in ('number','integer') and ((isinstance(value,float) and not math.isfinite(value)) or value < spec.get('minimum', -float('inf')) or value > spec.get('maximum', float('inf')) or value <= spec.get('exclusiveMinimum', -float('inf'))):
        raise ValueError(path + ' 超出范围')
    if isinstance(value,list) and len(value) < spec.get('minItems', 0):
        raise ValueError(path + ' 项数不足')
    if typ == 'array':
        if len(value) > spec.get('maxItems', float('inf')):
            raise ValueError(path + ' 项数过多')
        for i, item in enumerate(value):
            check(item, spec['items'], f'{path}/{i}')
    if isinstance(value,dict):
        for key in spec.get('required', ()):
            if key not in value:
                raise ValueError(f'{path} 缺少 {key}')
        for key, item in value.items():
            child = spec.get('properties', {}).get(key, spec.get('additionalProperties', True))
            if child is False:
                raise ValueError(f'{path}/{key} 未知字段')
            if isinstance(child, dict):
                check(item, child, f'{path}/{key}')
    for clause in spec.get('allOf',[]):
        try:
            check(value,clause['if'],path)
        except ValueError:
            continue
        check(value,clause['then'],path)


def clean_value(value, spec, path, warnings):
    """Drop unknown object keys from an incoming value and keep their paths."""
    if '$ref' in spec:
        spec = SCHEMA['$defs'][spec['$ref'].split('/')[-1]]
    if 'anyOf' in spec:
        for option in spec['anyOf']:
            dropped = []
            candidate = clean_value(value, option, path, dropped)
            try:
                check(candidate, option, path)
            except ValueError:
                continue
            warnings.extend(dropped)
            return candidate
        return value
    if isinstance(value, list) and 'items' in spec:
        return [clean_value(item, spec['items'], f'{path}/{i}', warnings) for i,item in enumerate(value)]
    if isinstance(value, dict):
        kept = {}
        for key,item in value.items():
            child = spec.get('properties', {}).get(key, spec.get('additionalProperties', True))
            if child is False or isinstance(child,dict) and child.get('readOnly'):
                warnings.append(dict(path=f'{path}/{key}', reason='已忽略未知字段'))
            else:
                kept[key] = clean_value(item, child, f'{path}/{key}', warnings) if isinstance(child,dict) else item
        return kept
    return value


@lru_cache(maxsize=4096)
def tag_errors(ja, tags, *, strict=False):
    from emotion_tags import validate_fish_text
    return validate_fish_text({'text': ja}, tags, strict=strict)


def validate(sb, *, check_tags=True):
    check(sb, SCHEMA)
    if 'agents' in sb:
        from kbs.agents.providers.config import routes
        routes(sb['agents'])
    seen = set()
    for scene in sb['scenes']:
        for item in [scene, *scene['beats']]:
            if item['id'] in seen:
                raise ValueError('重复 ID ' + item['id'])
            seen.add(item['id'])
        for b in scene['beats']:
            tags = b.get('voice', {}).get('tags')
            if check_tags and tags is not None and (issues:=tag_errors(b['sub']['ja'], tags)):
                raise ValueError(b['id'] + ' 配音标签错误 ' + str(issues))
            if any(not c['note'].strip() for c in b.get('face', {}).get('cues', [])):
                raise ValueError(b['id'] + ' 演出区间必须有理由')
    return sb


def imported(obj):
    return 'legacy' in obj and 'id' in obj.get('_src', {})
