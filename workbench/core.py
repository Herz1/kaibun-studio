"""Local production data. Source assets are mounted read-only from eidolon-sc."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
# 离线测试在模块导入前即可隔离本机配置和素材库，子进程也沿用同一临时目录。
DATA_ROOT = Path(os.environ.get('KAIBUN_TEST_ROOT') or ROOT).resolve()
CONFIG = json.loads((ROOT / 'config.json').read_text('utf-8'))
LOCAL_CONFIG = DATA_ROOT / 'config.local.json'
if LOCAL_CONFIG.is_file():
    CONFIG.update(json.loads(LOCAL_CONFIG.read_text('utf-8-sig')))
SOURCE = Path(CONFIG['eidolon_root']).resolve() if CONFIG['eidolon_root'] else DATA_ROOT
LIBRARY, WORK, OUTPUTS, PROJECTS = [DATA_ROOT / d for d in ('library', 'work', 'outputs', 'projects')]
for directory in (LIBRARY, WORK, OUTPUTS, PROJECTS, WORK / 'tmp', WORK / 'audio', WORK / 'jobs'):
    directory.mkdir(parents=True, exist_ok=True)
for key in ('TEMP', 'TMP', 'TMPDIR'):
    os.environ[key] = str(WORK / 'tmp')
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
os.environ['PYTHONUTF8'] = '1'
os.environ['HF_HOME'] = str(WORK / 'huggingface')
os.environ['UV_CACHE_DIR'] = str(WORK / 'uv-cache')
if CONFIG['browser_cache']:
    os.environ['PLAYWRIGHT_BROWSERS_PATH'] = CONFIG['browser_cache']


def read_json(path, default=None):
    return json.loads(Path(path).read_text('utf-8-sig')) if Path(path).exists() else default


def research_spec(name):
    requested = Path(name).expanduser()
    for path in (ROOT/'inputs'/requested, ROOT/requested):
        if path.is_file():
            return read_json(path)
    raise FileNotFoundError('找不到配音规格文件；请用 --spec 指定已有 JSON 文件')


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    # Windows readers and antivirus scanners may briefly hold the destination
    # without FILE_SHARE_DELETE. Keep an atomic save and retry that short lock.
    for attempt in range(16):
        try:
            os.replace(temp, path)
            # Library writers (including downloads and labels) share this path.
            if ((path.resolve().is_relative_to(LIBRARY.resolve())
                 and not path.resolve().is_relative_to((LIBRARY / 'canon').resolve()))
                    or path.name == 'wardrobe-sync.json'):
                invalidate_catalog()
            return
        except PermissionError:
            if attempt == 15: raise
            time.sleep(min(.2,.02*(attempt+1)))


_SAFE_ID = re.compile(r'[a-zA-Z0-9_-]{1,80}')


def safe_id(value):
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ValueError('工程 ID 只能使用字母、数字、下划线和短横线')
    return value


def contained(base, name):
    base = Path(base).resolve()
    target = (base / name).resolve()
    if not target.is_relative_to(base):
        raise ValueError('路径超出素材目录')
    return target


MOUNTS = {
    'source': SOURCE / 'corpus/stand/source/assets',
    'thumb': SOURCE / 'corpus/stand/thumbnails',
    'characters': SOURCE / 'characters',
    'vendor': SOURCE / 'frontend/public/vendor',
    'library': LIBRARY,
    'audio': WORK / 'audio',
    'outputs': OUTPUTS,
}


def asset_path(url):
    from urllib.parse import unquote, urlsplit
    path = unquote(urlsplit(url).path)
    parts = path.strip('/').split('/', 2)
    if len(parts) != 3 or parts[0] != 'media' or parts[1] not in MOUNTS:
        raise ValueError('请选择本机素材库中的文件')
    target = contained(MOUNTS[parts[1]], parts[2])
    if target.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.wav', '.mp3', '.ogg', '.flac', '.m4a', '.opus', '.aac', '.mp4', '.webm', '.json', '.atlas', '.srt', '.ass', '.txt', '.js', '.html'} or target.suffix.lower()=='.html' and parts[1]!='outputs':
        raise ValueError('不支持的素材类型')
    return target


def scene_image_stamps(scene):
    """Track visual assets that can be replaced in place without editing the project."""
    urls = set()
    for shot in (scene, *scene.get("lines", [])):
        for group in ("cast", "activeCast"):
            for actor in shot.get(group) or []:
                if isinstance(actor, dict) and isinstance(actor.get("spriteUrl"), str):
                    urls.add(actor["spriteUrl"])
        prop = shot.get("prop")
        for value in (shot.get("background"), shot.get("cg"), shot.get("afterBackground"),
                      shot.get("speakerAvatarUrl"),
                      prop, prop.get("afterBackground") if isinstance(prop, dict) else None):
            url = value.get("url") if isinstance(value, dict) else value
            if isinstance(url, str) and url:
                urls.add(url)
    sequence = scene.get('edSequence')
    items = sequence.get('items') if isinstance(sequence, dict) else None
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get('url'), str):
                urls.add(item['url'])
    stamps = {}
    for url in sorted(urls):
        try:
            stat = asset_path(url).stat()
            stamps[url] = [stat.st_size, stat.st_mtime_ns]
        except (OSError, ValueError):
            stamps[url] = None
    return stamps


def media_url(mount, relative):
    return '/media/' + mount + '/' + quote(str(relative).replace('\\', '/'), safe='/')


GROUPS = [(range(1, 4), 'illumination STARS'), (range(4, 9), 'L’Antica'), (range(9, 14), '放课后CLIMAX GIRLS'), (range(14, 17), 'ALSTROEMERIA'), (range(17, 20), 'Straylight'), (range(20, 24), 'noctchill'), (range(24, 26), 'SHHis'), (range(26, 29), 'CoMETIK')]
UNMOUNTED_OUTFIT = 'stand/0000000000'
CHARACTER_COLORS = {
    'mano': '#ffbad6', 'hiori': '#144384', 'meguru': '#ffe012',
    'kogane': '#f84cad', 'mamimi': '#a846fb', 'sakuya': '#006047', 'yuika': '#3b91c4', 'kiriko': '#d9f2ff',
    'kaho': '#e5461c', 'chiyoko': '#f93b90', 'juri': '#ffc602', 'rinze': '#89c3eb', 'natsuha': '#90e667',
    'amana': '#f54275', 'tenka': '#e75bec', 'chiyuki': '#d8c2aa',
    'asahi': '#f30100', 'fuyuko': '#5ce626', 'mei': '#ff00ff',
    'toru': '#50d0d0', 'madoka': '#be1e3e', 'koito': '#7967c3', 'hinana': '#ffc639',
    'nichika': '#a5cfb6', 'mikoto': '#760e10', 'luca': '#24130d', 'hana': '#e0b5d3', 'haruki': '#ead7a4',
    'hazuki': '#5fb4e5', 'producer': '#4a8fe0', 'president': '#596982',
}


def _character_metadata(identity, person_type, color=None):
    male = ('producer', 'president')
    return {'personType': person_type,
            'gender': 'male' if identity in male or person_type in male else 'female',
            'color': color or CHARACTER_COLORS.get(identity, '#c5baff')}


def characters():
    roster = SOURCE / 'characters/characters.toml'
    profiles = read_json(ROOT / 'kbs/lore/data/character_profiles.json', {}).get('characters', [])
    person_types = {c['id']: c['person_type'] for c in profiles
                    if c['person_type'] in ('idol', 'staff', 'producer', 'president')}
    if not CONFIG['eidolon_root'] and not roster.is_file():
        return [
            {'id': c['id'], 'idolId': index, 'name': c['name_ja'], 'nameZh': c['name_zh'],
             'short': c['name_ja'], 'intro': '', **_character_metadata(c['id'], c['person_type']),
             'group': next((name for ids, name in GROUPS if index in ids), '283 事务所'),
             'defaultOutfit': UNMOUNTED_OUTFIT, 'avatar': '', 'speakers': []}
            for index, c in enumerate(profiles, 1)
            if c['id'] in person_types
        ]
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    data = tomllib.loads(roster.read_text('utf-8'))
    result = []
    for c in data['characters']:
        result.append({
            'id': c['id'], 'idolId': c['idol_id'], 'name': c['name'],
            'nameZh': c.get('name_zh', c['name']), 'short': c.get('short_name', c['name']),
            'intro': c.get('intro', ''),
            **_character_metadata(c['id'], person_types.get(c['id'], 'idol'), c.get('color')),
            'group': next((name for ids, name in GROUPS if c['idol_id'] in ids), '283 事务所'),
            'defaultOutfit': c.get('default_outfit', ''),
            'avatar': media_url('characters', c['avatar']) if c.get('avatar') else '',
            'speakers': c.get('speakers', []),
        })
    return result


def outfits():
    by_id = {c['idolId']: c for c in characters()}
    result = {}
    for m in read_json(SOURCE / 'corpus/stand/source/spine_manifest.json', []):
        outfit_id = m['category'] + '/' + str(m['enzaId'])
        source = SOURCE / 'corpus/stand/source/assets' / m['path']
        ready = spine_ready(source)
        c = by_id.get(m['idolId'], {})
        result[outfit_id] = {
            'id': outfit_id, 'idolId': m['idolId'], 'name': m.get('dressName') or c.get('name', '') + ' 默认衣装',
            'category': m['category'], 'type': m.get('dressType', ''), 'available': ready,
            'url': media_url('source', m['path']),
            'thumbnail': media_url('thumb', outfit_id + '.png'), 'origin': 'eidolon-sc',
        }
    for m in read_json(LIBRARY / 'outfits.json', []):
        local = LIBRARY / 'spine' / m['id']
        if spine_ready(local):
            m = dict(m, available=True, url=media_url('library', 'spine/' + m['id'] + '/'))
            thumbnail = LIBRARY / 'thumbnails' / (m['id'] + '.png')
            if thumbnail.exists(): m['thumbnail'] = media_url('library', 'thumbnails/' + m['id'] + '.png')
        if m['id'] not in result or m.get('available'):
            result[m['id']] = m
    availability=read_json(LIBRARY/'outfit_availability.json',{})
    chinese_names=read_json(LIBRARY/'wardrobe_names_zh.json',{})
    for identity,item in result.items():
        if not item['available'] and identity in availability:item.update(availability[identity])
        if identity in chinese_names:item.update(chinese_names[identity])
    return list(result.values())


_SPINE_READY = {}
_CATALOG_LOCK = threading.RLock()
_CATALOG_VALUE = None
_CATALOG_KEY = None


def invalidate_catalog():
    global _CATALOG_KEY
    with _CATALOG_LOCK:
        _CATALOG_KEY = None


def _file_stamp(path):
    try:
        s = Path(path).stat()
        return s.st_mtime_ns, s.st_size
    except (FileNotFoundError, NotADirectoryError):
        return None


def _directory_stamp(path, depth=0):
    """scandir uses Windows enumeration metadata, avoiding one stat per texture."""
    result = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                s = entry.stat(follow_symlinks=False)
                result.append((entry.name, s.st_mtime_ns, s.st_size))
                if depth > 0 and entry.is_dir(follow_symlinks=False):
                    result.append((entry.name, _directory_stamp(entry.path, depth - 1)))
    except FileNotFoundError:
        return None
    return tuple(sorted(result, key=lambda v: v[0]))


def _catalog_stamp():
    files = sorted(LIBRARY.glob('*.json'))
    files += [SOURCE / 'characters/characters.toml', SOURCE / 'corpus/stand/source/spine_manifest.json',
              WORK / 'wardrobe-sync.json', WORK / 'reference-audio-calibration.json', LIBRARY / 'shared/manifest.json']
    files += [Path(p) for p in read_json(LIBRARY / 'sound_cache_files.json', [])]
    files += [asset_path(level['previewUrl']) for level in read_json(LIBRARY / 'audio_levels.json', {}).values()
              if level.get('previewUrl')]
    # Spine availability depends on each outfit directory's mtime, not on reading
    # thousands of atlases again. A changed directory reruns spine_ready below.
    dirs = [LIBRARY / 'spine', LIBRARY / 'thumbnails', SOURCE / 'corpus/stand/source/assets',
            SOURCE / 'characters/backgrounds', LIBRARY / 'voices', LIBRARY / 'sounds',
            LIBRARY / 'imports', WORK / 'sound-downloads']
    return (tuple((str(p), _file_stamp(p)) for p in files),
            tuple((str(p), _directory_stamp(p, 2 if p.name == 'assets' else 1 if p.name in ('spine', 'thumbnails', 'voices', 'sounds') else 0))
                  for p in dirs))


def spine_ready(folder):
    folder = Path(folder)
    key = (_file_stamp(folder), _file_stamp(folder / 'data.atlas'), _file_stamp(folder / 'data.json'))
    previous = _SPINE_READY.get(str(folder))
    if previous and previous[0] == key:
        return previous[1]
    result = _spine_ready_uncached(folder)
    _SPINE_READY[str(folder)] = (key, result)
    return result


def _spine_ready_uncached(folder):
    if not (folder / 'data.json').is_file() or not (folder / 'data.atlas').is_file(): return False
    pages = re.findall(r'^([^\r\n]+\.(?:png|jpg|jpeg))\r?$', (folder / 'data.atlas').read_text('utf-8'), re.M)
    return bool(pages) and all(Path(name).name == name and (folder / name).is_file() for name in pages)


def library_index():
    bgs = read_json(LIBRARY / 'backgrounds.json', [])
    for c in characters():
        path = SOURCE / 'characters/backgrounds' / (c['id'] + '.jpg')
        if path.exists():
            bgs.append({'id': 'eidolon-' + c['id'], 'name': c['nameZh'] + ' · 通话背景', 'url': media_url('characters', 'backgrounds/' + path.name), 'tags': ['eidolon', '角色背景'], 'origin': 'eidolon-sc'})
    for m in read_json(LIBRARY / 'imports.json', []):
        if m['kind'] == 'background':
            bgs.append(m)
    sounds = read_json(LIBRARY / 'sounds.json', []) + [m for m in read_json(LIBRARY / 'imports.json', []) if m['kind'] in ('bgm', 'se', 'voice')]
    return bgs, sounds


def catalog():
    global _CATALOG_KEY, _CATALOG_VALUE
    with _CATALOG_LOCK:
        key = _catalog_stamp()
        if _CATALOG_VALUE is None or key != _CATALOG_KEY:
            value = _catalog_uncached()
            # Do not publish a cache hit if another process wrote during the read.
            after = _catalog_stamp()
            _CATALOG_VALUE, _CATALOG_KEY = value, key if key == after else None
        # Callers add annotations. Never let them mutate the shared cache.
        return copy.deepcopy(_CATALOG_VALUE)


def _catalog_uncached():
    cs = characters()
    os_ = outfits()
    bg, sounds = library_index()
    labels = read_json(LIBRARY / 'labels.json', {})
    levels = read_json(LIBRARY / 'audio_levels.json', {})
    for sound in sounds:
        sound.update({k:v for k,v in levels.get(sound['url'], {}).items() if k not in ('sourceUrl','origin','name','id')})
        sound.setdefault('category', 'game-music' if sound['kind']=='bgm' else 'sound-effects')
        sound['available']=not sound.get('silent',False)
    music_references=read_json(LIBRARY/'music_references.json',[])
    bindings=read_json(LIBRARY/'music_bindings.json',{})
    for ref in music_references:
        bound=next((s for s in sounds if s['id']==bindings.get(ref['id'])),None)
        ref.update({'name':ref['artist']+' · '+ref['title'],'available':bool(bound),'url':bound['url'] if bound else None})
    for items in (bg, sounds, os_):
        for item in items:
            item.update(labels.get(item['id'], {}))
            if 'nameZh' in item and item['id'] in labels:item['nameZh']=labels[item['id']]['name']
    extra_voices = read_json(LIBRARY / 'public_voices.json', [])
    voice_ids = dict.fromkeys(c['id'] for c in cs + extra_voices
                              if isinstance(c, dict) and isinstance(c.get('id'), str) and _SAFE_ID.fullmatch(c['id']))
    refs = {cid: len(list((LIBRARY / 'voices' / cid).glob('*.wav'))) for cid in voice_ids}
    from sound_cache import usage
    sound_ids = {x['id'] for x in sounds}
    sound_candidates=[{**{k:v for k,v in s.items() if k!='downloadUrl'},'downloadCandidate':True,'downloadable':bool(s.get('downloadUrl') or s.get('bilibili'))} for s in read_json(LIBRARY/'sound_candidates.json',[]) if s['id'] not in sound_ids]
    return {'characters': cs, 'extraVoices': extra_voices, 'silhouettes': read_json(LIBRARY/'silhouettes.json',{}), 'wardrobeSync': read_json(WORK / 'wardrobe-sync.json', {}), 'transitions': [{'id': 'none', 'name': '直接切换'}, {'id': 'fade', 'name': '淡入黑场'}, {'id': 'dissolve', 'name': '交叉叠化'}, {'id': 'wipe', 'name': '横向擦除'}, {'id': 'slide', 'name': '推移'}, {'id': 'white', 'name': '白闪'}, {'id': 'stripes', 'name': '彩带斜擦'}], 'outfits': os_, 'backgrounds': bg, 'sounds': sounds, 'references': refs,'soundCandidates':sound_candidates,'soundCache':usage(),
            'musicReferences':music_references, 'musicTargets': __import__('music').targets(),
            'stats': {'characters': len(cs), 'outfits': len(os_), 'localOutfits': sum(x['available'] for x in os_), 'backgrounds': len(bg), 'references': sum(refs.values())}}


PERFORMANCE_FIELDS = {
    'bgFilter': None, 'fx': None, 'cg': None, 'prop': None, 'noticeCard': None,
    'phoneChat': None, 'bgmToast': None, 'edRoll': None, 'voiceReverb': False,
    'musicDrops': [], 'dimInactiveActors': False, 'chapterCard': None,
    'monologue': False, 'hideSpeakerBadge': False, 'camera': None, 'actorCues': [],
}


def validate_performance_fields(value):
    """Extension whitelist shared by project validation and director sheets.

    Existing unrelated metadata stays intact. Null disables an optional layer.
    """
    for key in PERFORMANCE_FIELDS:
        item = value.get(key)
        if item is None: continue
        if key in ('voiceReverb', 'dimInactiveActors', 'monologue', 'hideSpeakerBadge'):
            if not isinstance(item, bool): raise ValueError(key + ' 必须为布尔值')
        elif key == 'actorCues':
            if not isinstance(item, (list, dict)): raise ValueError('actorCues 必须为列表或对象')
            if isinstance(item, list) and any(not isinstance(cue, dict) for cue in item):
                raise ValueError('人物调度必须为对象')
        elif key == 'musicDrops':
            if not isinstance(item, list) or len(item) > 1000: raise ValueError('musicDrops 必须为列表')
            for drop in item:
                if not isinstance(drop, dict): raise ValueError('停乐窗口必须为对象')
                for field in ('duration', 'seconds', 'offset', 'fadeOut'):
                    if field in drop and not 0 <= float(drop[field]) <= 7200: raise ValueError('停乐参数超出范围')
        elif key == 'edRoll':
            if not isinstance(item, dict): raise ValueError('edRoll 必须为对象')
        elif not isinstance(item, (str, dict, list) if key in ('fx', 'bgFilter', 'phoneChat') else (str, dict)):
            raise ValueError(key + ' 的图层格式无效')
    return value


def validate_cast_member(actor, chars, silhouettes):
    if not isinstance(actor, dict):
        raise ValueError('角色快照必须为对象')
    if actor.get('framing','knees') not in ('knees','waist','full','chest'):raise ValueError('人物取景方式无效')
    actor.setdefault('character', actor.get('idol', ''))
    silhouette = silhouettes.get(actor['character'])
    npc = actor['character'] in ('believer', 'nurse', 'anchor', 'judge_owl')
    has_custom_sprite = bool(actor.get('spriteUrl'))
    if has_custom_sprite:
        _ed_image_url(actor['spriteUrl'], 'actor.spriteUrl')
    if actor['character'] not in chars and not silhouette and not npc:
        if not (has_custom_sprite and isinstance(actor['character'], str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', actor['character'])):
            raise ValueError('出场角色 ID 无效：' + str(actor['character']))
    if silhouette or npc: actor['type']='silhouette'
    elif actor['character'] in chars: actor.setdefault('outfit', chars[actor['character']]['defaultOutfit'])
    if not silhouette and not npc and not has_custom_sprite and not re.fullmatch(r'(stand|stand_costume)/\d{10}', actor['outfit']):
        raise ValueError('衣装应写为 stand/十位编号 或 stand_costume/十位编号')
    for field, default, lower, upper in [('x', 0.5, 0, 1), ('y', 0, -1, 1), ('scale', 1, 0.3, 2)]:
        actor.setdefault(field, default)
        if not lower <= float(actor[field]) <= upper: raise ValueError('立绘位置或缩放超出范围')


def _ed_number(value, field):
    if type(value) in (int, float):
        try:
            if math.isfinite(value):
                return value
        except OverflowError:
            pass
    raise ValueError(f'{field} 必须为有限数值')


def _ed_duration(sequence):
    if not isinstance(sequence, dict):
        raise ValueError('edSequence 必须为对象')
    duration = _ed_number(sequence.get('duration'), 'edSequence.duration')
    if not 0 < duration <= 7200:
        raise ValueError('edSequence.duration 必须大于 0 且不超过 7200 秒')
    return duration


def _ed_image_url(url, field):
    if not isinstance(url, str) or not url.startswith('/media/'):
        raise ValueError(f'{field} 必须为本机图片素材地址')
    try:
        path = asset_path(url)
    except ValueError as error:
        raise ValueError(f'{field} 无效：{error}') from error
    if path.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.gif') or not path.is_file():
        raise ValueError(f'{field} 指向的图片不存在或格式不支持：{url}')
    return path


def _ed_color(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        raise ValueError(f'{field} 必须为有效颜色字符串')
    s = value.strip()
    if not (re.fullmatch(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', s)
            or re.fullmatch(r'rgba?\([^()]{3,54}\)', s)):
        raise ValueError(f'{field} 颜色格式无效：{value}')


def _ed_weight(value, field):
    if isinstance(value, str):
        if value.lower() not in ('light', 'regular', 'normal', 'medium', 'semibold', 'bold'):
            raise ValueError(f'{field} 必须为 light/regular/normal/medium/semibold/bold 或 100–900 数值')
        return
    num = _ed_number(value, field)
    if not 100 <= num <= 900:
        raise ValueError(f'{field} 字重必须在 100–900 之间')


def _ed_range_pair(value, field, lower, upper):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f'{field} 必须为长度为 2 的数值数组')
    lo = _ed_number(value[0], f'{field}[0]')
    hi = _ed_number(value[1], f'{field}[1]')
    if not lower <= lo <= hi <= upper:
        raise ValueError(f'{field} 范围必须在 {lower}–{upper} 且前值不大于后值')


def _ed_move(move, field):
    if not isinstance(move, dict):
        raise ValueError(f'{field} 必须为对象')
    kind = move.get('kind')
    if kind == 'keys':
        scale = move.get('scale')
        if not isinstance(scale, list) or len(scale) != 2:
            raise ValueError(f'{field}.scale 必须为长度为 2 的百分比数组')
        for idx, item_val in enumerate(scale):
            val = _ed_number(item_val, f'{field}.scale[{idx}]')
            if not 10 <= val <= 500:
                raise ValueError(f'{field}.scale[{idx}] 必须在 10–500 之间')
        if 'pos' in move and move['pos'] is not None:
            pos = move['pos']
            if not isinstance(pos, list) or len(pos) != 2:
                raise ValueError(f'{field}.pos 必须为长度为 2 的坐标对数组')
            for idx, pt in enumerate(pos):
                if not isinstance(pt, list) or len(pt) != 2:
                    raise ValueError(f'{field}.pos[{idx}] 必须为 [x, y] 数组')
                px = _ed_number(pt[0], f'{field}.pos[{idx}][0]')
                py = _ed_number(pt[1], f'{field}.pos[{idx}][1]')
                if not (-3840 <= px <= 5760 and -2160 <= py <= 3240):
                    raise ValueError(f'{field}.pos[{idx}] 坐标超出合理范围')
        if 'ease' in move and move['ease'] not in ('inOutSine', 'linear', 'outCubic', 'inOutQuad'):
            raise ValueError(f'{field}.ease 必须为 inOutSine、linear、outCubic 或 inOutQuad')
        return
    if kind not in ('static', 'drift', 'push', 'pull', 'tilt'):
        raise ValueError(f'{field}.kind 必须为 static、drift、push、pull、tilt 或 keys')
    amount = _ed_number(move.get('amount'), field + '.amount')
    if kind == 'push' and amount < 0:
        raise ValueError(f'{field}.amount 在 push 时不能为负')


def _ed_layers(layers, field):
    if not isinstance(layers, list):
        raise ValueError(f'{field} 必须为数组')
    for idx, layer in enumerate(layers):
        lf = f'{field}[{idx}]'
        if not isinstance(layer, dict):
            raise ValueError(f'{lf} 必须为对象')
        _ed_image_url(layer.get('url'), lf + '.url')
        if 'move' in layer and layer['move'] is not None:
            _ed_move(layer['move'], lf + '.move')
        if 'opacity' in layer and not 0 <= _ed_number(layer['opacity'], lf + '.opacity') <= 1:
            raise ValueError(f'{lf}.opacity 必须在 0–1 之间')
        if 'blend' in layer and layer['blend'] not in ('normal', 'screen', 'lighter'):
            raise ValueError(f'{lf}.blend 必须为 normal、screen 或 lighter')


def _ed_lyric_box(box, field):
    if not isinstance(box, dict):
        raise ValueError(f'{field} 必须为对象')
    x = _ed_number(box.get('x'), field + '.x')
    y = _ed_number(box.get('y'), field + '.y')
    if not (0 <= x <= 1920 and 0 <= y <= 1080):
        raise ValueError(f'{field} 的 x 须在 0–1920，y 须在 0–1080')
    if 'align' in box and box['align'] not in ('left', 'right', 'center'):
        raise ValueError(f'{field}.align 必须为 left、right 或 center')
    if 'size' in box and not 12 <= _ed_number(box['size'], field + '.size') <= 200:
        raise ValueError(f'{field}.size 必须在 12–200 之间')
    if 'weight' in box:
        _ed_weight(box['weight'], field + '.weight')
    if 'color' in box:
        _ed_color(box['color'], field + '.color')
    if 'maxWidth' in box and not 40 <= _ed_number(box['maxWidth'], field + '.maxWidth') <= 1920:
        raise ValueError(f'{field}.maxWidth 必须在 40–1920 之间')


def _ed_motes(motes, field):
    if not isinstance(motes, dict):
        raise ValueError(f'{field} 必须为对象')
    sprites = motes.get('sprites')
    if not isinstance(sprites, list) or not sprites:
        raise ValueError(f'{field}.sprites 必须为非空图片数组')
    for idx, sprite in enumerate(sprites):
        _ed_image_url(sprite, f'{field}.sprites[{idx}]')
    if 'count' in motes:
        cnt = _ed_number(motes['count'], field + '.count')
        if not 1 <= cnt <= 100 or cnt != int(cnt):
            raise ValueError(f'{field}.count 必须为 1–100 的整数')
    if 'size' in motes:
        _ed_range_pair(motes['size'], field + '.size', 1, 1000)
    if 'opacity' in motes:
        _ed_range_pair(motes['opacity'], field + '.opacity', 0, 1)
    if 'blend' in motes and motes['blend'] not in ('normal', 'screen', 'lighter'):
        raise ValueError(f'{field}.blend 必须为 normal、screen 或 lighter')
    if 'rise' in motes:
        _ed_range_pair(motes['rise'], field + '.rise', -500, 500)
    if 'sway' in motes and not 0 <= _ed_number(motes['sway'], field + '.sway') <= 500:
        raise ValueError(f'{field}.sway 必须在 0–500 之间')


def _ed_filmstrip(item, field, duration):
    rows = item.get('rows')
    if not isinstance(rows, list) or not rows:
        raise ValueError(f'{field}.rows 必须为非空数组')
    for idx, row in enumerate(rows):
        rf = f'{field}.rows[{idx}]'
        if not isinstance(row, dict):
            raise ValueError(f'{rf} 必须为对象')
        _ed_image_url(row.get('url'), rf + '.url')
        if not 0 <= _ed_number(row.get('y'), rf + '.y') <= 1080:
            raise ValueError(f'{rf}.y 必须在 0–1080 之间')
        if 'scale' in row and not 0 < _ed_number(row['scale'], rf + '.scale') <= 300:
            raise ValueError(f'{rf}.scale 必须在 0–300 之间')
        for key in ('fromX', 'toX'):
            if not -4000 <= _ed_number(row.get(key), f'{rf}.{key}') <= 6000:
                raise ValueError(f'{rf}.{key} 超出合理范围')
        if 'start' in row or 'end' in row:
            rs = _ed_number(row.get('start', item['start']), rf + '.start')
            re_ = _ed_number(row.get('end', item['start'] + item['dur']), rf + '.end')
            if not 0 <= rs < re_ <= duration:
                raise ValueError(f'{rf} 的起止时间必须在 ED 时长内')
        if 'shadow' in row:
            _ed_color(row['shadow'], rf + '.shadow')
    if 'shadow' in item:
        _ed_color(item['shadow'], field + '.shadow')
    if 'label' in item and item['label'] is not None:
        lbl = item['label']
        lf = field + '.label'
        if not isinstance(lbl, dict):
            raise ValueError(f'{lf} 必须为对象')
        if not isinstance(lbl.get('text'), str) or not lbl['text'].strip():
            raise ValueError(f'{lf}.text 必须为非空字符串')
        if not (0 <= _ed_number(lbl.get('x'), lf + '.x') <= 1920 and 0 <= _ed_number(lbl.get('y'), lf + '.y') <= 1080):
            raise ValueError(f'{lf} 的 x 须在 0–1920，y 须在 0–1080')
        if 'size' in lbl and not 10 <= _ed_number(lbl['size'], lf + '.size') <= 200:
            raise ValueError(f'{lf}.size 必须在 10–200 之间')
        if 'color' in lbl:
            _ed_color(lbl['color'], lf + '.color')
        if 'tracking' in lbl and not -200 <= _ed_number(lbl['tracking'], lf + '.tracking') <= 1000:
            raise ValueError(f'{lf}.tracking 必须在 -200–1000 之间')
        if 'opacity' in lbl and not 0 <= _ed_number(lbl['opacity'], lf + '.opacity') <= 1:
            raise ValueError(f'{lf}.opacity 必须在 0–1 之间')
        if 'weight' in lbl:
            _ed_weight(lbl['weight'], lf + '.weight')


def _ed_title_card(card, field, interval):
    interval(card, field)
    style = card.get('style')
    if style is None:
        if not isinstance(card.get('title'), str):
            raise ValueError(f'{field}.title 必须为字符串')
        return
    if style != 'masthead':
        raise ValueError(f'{field}.style 不支持：{style}')
    for key in ('fadeIn', 'fadeOut'):
        if key in card and not 0 < _ed_number(card[key], f'{field}.{key}') <= 10:
            raise ValueError(f'{field}.{key} 必须在 0–10 秒之间')
    found = False
    for key in ('eyebrow', 'title', 'subtitle', 'credit'):
        if key not in card or card[key] is None:
            continue
        found = True
        rf = f'{field}.{key}'
        row = card[key]
        if not isinstance(row, dict):
            raise ValueError(f'{rf} 必须为对象')
        if not isinstance(row.get('text'), str) or not row['text']:
            raise ValueError(f'{rf}.text 必须为非空字符串')
        if not 10 <= _ed_number(row.get('size'), rf + '.size') <= 240:
            raise ValueError(f'{rf}.size 必须在 10–240 之间')
        if not 0 <= _ed_number(row.get('y'), rf + '.y') <= 1080:
            raise ValueError(f'{rf}.y 必须在 0–1080 之间')
        if 'weight' in row:
            _ed_weight(row['weight'], rf + '.weight')
        if 'color' in row:
            _ed_color(row['color'], rf + '.color')
        if 'opacity' in row and not 0 <= _ed_number(row['opacity'], rf + '.opacity') <= 1:
            raise ValueError(f'{rf}.opacity 必须在 0–1 之间')
        if 'tracking' in row and not -200 <= _ed_number(row['tracking'], rf + '.tracking') <= 1000:
            raise ValueError(f'{rf}.tracking 必须在 -200–1000 之间')
        if 'lift' in row and not -300 <= _ed_number(row['lift'], rf + '.lift') <= 300:
            raise ValueError(f'{rf}.lift 必须在 -300–300 之间')
    if not found:
        raise ValueError(f'{field} 在 masthead 模式下至少需提供 eyebrow/title/subtitle/credit 之一')
    if 'rules' in card and card['rules'] is not None:
        if not isinstance(card['rules'], list):
            raise ValueError(f'{field}.rules 必须为数组')
        for idx, rule in enumerate(card['rules']):
            rf = f'{field}.rules[{idx}]'
            if not isinstance(rule, dict):
                raise ValueError(f'{rf} 必须为对象')
            if not 0 <= _ed_number(rule.get('y'), rf + '.y') <= 1080:
                raise ValueError(f'{rf}.y 必须在 0–1080 之间')
            if 'width' in rule and not 1 <= _ed_number(rule['width'], rf + '.width') <= 1920:
                raise ValueError(f'{rf}.width 必须在 1–1920 之间')
            if 'height' in rule and not 0.5 <= _ed_number(rule['height'], rf + '.height') <= 40:
                raise ValueError(f'{rf}.height 必须在 0.5–40 之间')
            if 'color' in rule:
                _ed_color(rule['color'], rf + '.color')
            if 'opacity' in rule and not 0 <= _ed_number(rule['opacity'], rf + '.opacity') <= 1:
                raise ValueError(f'{rf}.opacity 必须在 0–1 之间')


def _ed_staff(staff, field, interval, duration):
    interval(staff, field)
    style = staff.get('style')
    if style is not None and style not in ('scroll', 'minimal', 'center'):
        raise ValueError(f'{field}.style 必须为 scroll、minimal 或 center')
    if 'dim' in staff and staff['dim'] is not None:
        dim = staff['dim']
        df = field + '.dim'
        if not isinstance(dim, dict):
            raise ValueError(f'{df} 必须为对象')
        if not 0 <= _ed_number(dim.get('from'), df + '.from') < duration:
            raise ValueError(f'{df}.from 必须在 0 与 ED 时长之间')
        if 'to' in dim and not 0 <= _ed_number(dim['to'], df + '.to') <= 1:
            raise ValueError(f'{df}.to 必须在 0–1 之间')
        if 'color' in dim:
            _ed_color(dim['color'], df + '.color')
        if 'fadeIn' in dim and not 0 <= _ed_number(dim['fadeIn'], df + '.fadeIn') <= 30:
            raise ValueError(f'{df}.fadeIn 必须在 0–30 秒之间')
    lines = staff.get('lines')
    if style == 'center':
        if not isinstance(lines, list) or not lines:
            raise ValueError(f'{field}.lines 在 center 模式下必须为非空数组')
        for key in ('fadeIn', 'fadeOut'):
            if key in staff and not 0 < _ed_number(staff[key], f'{field}.{key}') <= 10:
                raise ValueError(f'{field}.{key} 必须在 0–10 秒之间')
        for idx, line in enumerate(lines):
            lf = f'{field}.lines[{idx}]'
            if isinstance(line, str):
                continue
            if not isinstance(line, dict):
                raise ValueError(f'{lf} 必须为字符串或对象')
            if not isinstance(line.get('text'), str) or not line['text']:
                raise ValueError(f'{lf}.text 必须为非空字符串')
            if not 0 <= _ed_number(line.get('y'), lf + '.y') <= 1080:
                raise ValueError(f'{lf}.y 必须在 0–1080 之间')
            if 'size' in line and not 10 <= _ed_number(line['size'], lf + '.size') <= 200:
                raise ValueError(f'{lf}.size 必须在 10–200 之间')
            if 'color' in line:
                _ed_color(line['color'], lf + '.color')
            if 'tracking' in line and not -200 <= _ed_number(line['tracking'], lf + '.tracking') <= 1000:
                raise ValueError(f'{lf}.tracking 必须在 -200–1000 之间')
            if 'weight' in line:
                _ed_weight(line['weight'], lf + '.weight')
            if 'opacity' in line and not 0 <= _ed_number(line['opacity'], lf + '.opacity') <= 1:
                raise ValueError(f'{lf}.opacity 必须在 0–1 之间')
    else:
        if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
            raise ValueError(f'{field}.lines 必须为字符串数组')


def validate_ed_sequence(sequence):
    duration = _ed_duration(sequence)
    items = sequence.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('edSequence.items 必须为非空数组')
    tolerance = 1e-6
    previous_start, previous_end = -1, 0
    for index, item in enumerate(items):
        field = f'edSequence.items[{index}]'
        if not isinstance(item, dict):
            raise ValueError(f'{field} 必须为对象')
        start = _ed_number(item.get('start'), field + '.start')
        length = _ed_number(item.get('dur'), field + '.dur')
        if not 0 <= start < duration or not 0 < length <= duration:
            raise ValueError(f'{field} 的起点和时长必须在 ED 时长内')
        end = start + length
        if end > duration + tolerance or start <= previous_start or end <= previous_end:
            raise ValueError(f'{field} 超出 ED 时长或顺序有误')
        transition = item.get('in')
        if transition not in ('cut', 'dissolve', 'flashwhite', 'fadeblack'):
            raise ValueError(f'{field}.in 必须为 cut、dissolve、flashwhite 或 fadeblack')
        if 'inDur' in item and not 0.1 <= _ed_number(item['inDur'], field + '.inDur') <= min(3, length):
            raise ValueError(f'{field}.inDur 必须在 0.1–3 秒且不长于本镜')
        if 'grade' in item and item['grade'] not in ('memory', 'night'):
            raise ValueError(f'{field}.grade 必须为 memory 或 night')
        frame = item.get('frame')
        if frame is not None:
            if not isinstance(frame, dict):
                raise ValueError(f'{field}.frame 必须为对象')
            if not (1 <= _ed_number(frame.get('zoom', 1), field + '.frame.zoom') <= 3
                    and all(0 <= _ed_number(frame.get(axis, .5), f'{field}.frame.{axis}') <= 1 for axis in 'xy')):
                raise ValueError(f'{field}.frame 的 zoom 须在 1–3，x、y 须在 0–1')
        overlap = previous_end - start
        if abs(overlap) > tolerance and not (index and transition == 'dissolve' and 0 < overlap <= .8 + tolerance):
            raise ValueError(f'{field} 必须与前一张首尾相接，dissolve 最多可重叠 0.8 秒')
        if item.get('tone') not in ('mono', 'color'):
            raise ValueError(f'{field}.tone 必须为 mono 或 color')
        _ed_move(item.get('move'), field + '.move')
        if 'note' in item and not isinstance(item['note'], str):
            raise ValueError(f'{field}.note 必须为字符串')
        _ed_image_url(item.get('url'), field + '.url')
        if 'kind' in item and item['kind'] not in ('still', 'filmstrip'):
            raise ValueError(f'{field}.kind 必须为 still 或 filmstrip')
        if item.get('kind') == 'filmstrip':
            _ed_filmstrip(item, field, duration)
        if 'layers' in item and item['layers'] is not None:
            _ed_layers(item['layers'], field + '.layers')
        if 'lyricBox' in item and item['lyricBox'] is not None:
            _ed_lyric_box(item['lyricBox'], field + '.lyricBox')
        if 'motes' in item and item['motes'] is not None:
            _ed_motes(item['motes'], field + '.motes')
        previous_start, previous_end = start, end
    if abs(previous_end - duration) > tolerance:
        raise ValueError('edSequence.items 必须覆盖至 ED 结束')

    def interval(value, field):
        if not isinstance(value, dict):
            raise ValueError(f'{field} 必须为对象')
        start = _ed_number(value.get('start'), field + '.start')
        end = _ed_number(value.get('end'), field + '.end')
        if not 0 <= start < end <= duration:
            raise ValueError(f'{field} 的起止时间必须在 ED 时长内')

    if not 0 <= _ed_number(sequence.get('letterbox', 0), 'edSequence.letterbox') <= .2:
        raise ValueError('edSequence.letterbox 必须在 0–0.2 之间')
    if 'motes' in sequence and sequence['motes'] is not None:
        _ed_motes(sequence['motes'], 'edSequence.motes')
    if 'titleCard' in sequence:
        _ed_title_card(sequence['titleCard'], 'edSequence.titleCard', interval)
    _ed_staff(sequence.get('staff'), 'edSequence.staff', interval, duration)
    lyrics = sequence.get('lyrics', [])
    if not isinstance(lyrics, list):
        raise ValueError('edSequence.lyrics 必须为数组')
    for index, lyric in enumerate(lyrics):
        field = f'edSequence.lyrics[{index}]'
        interval(lyric, field)
        if any(not isinstance(lyric.get(key), str) for key in ('ja', 'zh')):
            raise ValueError(f'{field}.ja 和 .zh 必须为字符串')


def validate_project(project):
    from voice_routing import resolve_speaker
    if not isinstance(project, dict):
        raise ValueError('工程格式错误')
    safe_id(project.get('id'))
    if 'voicelessSpeakers' in project:
        if not isinstance(project['voicelessSpeakers'], list):
            raise ValueError('voicelessSpeakers 必须为角色 ID 数组')
        for speaker in project['voicelessSpeakers']:
            safe_id(speaker)
    if 'voicelessCue' in project:
        safe_id(project['voicelessCue'])
    if not isinstance(project.get('scenes'), list) or not 1 <= len(project['scenes']) <= 300:
        raise ValueError('工程应包含 1–300 个场景')
    if len(project.get('title', '')) > 200:
        raise ValueError('标题过长')
    project.setdefault('title', '未命名怪文书')
    if project.get('stylePreset')=='narcissuu' and isinstance(project.get('monologue'),dict):
        validate_performance_fields({k:v for k,v in project.items() if k!='monologue'})
    else:
        validate_performance_fields(project)
    style = project.get('dialogueStyle', {})
    if not isinstance(style, dict) or style.get('mode', 'zh') not in ('zh', 'bilingual', 'original'):
        raise ValueError('对白显示模式无效')
    if style.get('theme','narcissuu') not in ('narcissuu','adv','gal_pill'):raise ValueError('字幕样式无效')
    if 'showSpeakerBadge' in style and not isinstance(style['showSpeakerBadge'], bool):
        raise ValueError('showSpeakerBadge 必须为布尔值')
    if 'cinemaChapterCard' in style and not isinstance(style['cinemaChapterCard'], bool):
        raise ValueError('cinemaChapterCard 必须为布尔值')
    for key, lower, upper in [('fontSize',32,100),('boxHeight',230,480),('lineHeight',1.05,1.6),('opacity',.55,1)]:
        if key in style and not lower <= float(style[key]) <= upper: raise ValueError('对白样式参数超出范围：' + key)
    chars = {c['id']: c for c in characters()}
    voice_chars = {**chars, **{c['id']: c for c in read_json(LIBRARY / 'public_voices.json', [])}}
    if project.get('defaultVoiceCharacter'):
        default_voice = resolve_speaker(project['defaultVoiceCharacter'])
        if default_voice not in voice_chars: raise ValueError('默认音色请选择已有角色')
        project['defaultVoiceCharacter'] = default_voice
    emotions = {'calm', 'happy', 'shy', 'surprised', 'sad', 'angry', 'thinking'}
    aliases = {'jito': 'thinking', 'annoyed': 'angry', 'neutral': 'calm', 'smile': 'happy'}
    total = 0
    silhouettes = read_json(LIBRARY / 'silhouettes.json', {})
    for scene in project['scenes']:
        validate_performance_fields(scene)
        scene.setdefault('id', uuid.uuid4().hex[:8])
        scene.setdefault('name', '新场景')
        scene.setdefault('cast', [])
        scene.setdefault('lines', scene.get('dialogue', []))
        has_ed = 'edSequence' in scene
        if not isinstance(scene['lines'], list) or len(scene['lines']) > 1000 or (not scene['lines'] and not has_ed):
            raise ValueError('台词列表格式错误')
        if has_ed:
            validate_ed_sequence(scene['edSequence'])
            if not scene['lines']:
                total += scene['edSequence']['duration']
        if not isinstance(scene['cast'], list) or len(scene['cast']) > (6 if project.get('stylePreset')=='narcissuu' and project.get('format')=='story' else 4):
            raise ValueError('每场最多同时显示四位角色；更多角色请分成多个场景')
        for actor in scene['cast']:
            validate_cast_member(actor, chars, silhouettes)
        for line in scene['lines']:
            validate_performance_fields(line)
            if 'silentReaction' in line and not isinstance(line['silentReaction'], bool):
                raise ValueError('silentReaction 必须为布尔值')
            if line.get('speakerAvatarUrl'):
                _ed_image_url(line['speakerAvatarUrl'], 'line.speakerAvatarUrl')
            if 'activeCast' in line:
                if not isinstance(line['activeCast'], list):
                    raise ValueError('activeCast 快照必须为数组')
                for actor in line['activeCast']:
                    validate_cast_member(actor, chars, silhouettes)
            line.setdefault('id', uuid.uuid4().hex[:8])
            line.setdefault('speaker', 'narrator')
            line['speaker'] = resolve_speaker(line['speaker']) or line['speaker']
            if line.get('voiceCharacter'):
                override = resolve_speaker(line['voiceCharacter'])
                if override not in voice_chars: raise ValueError('本句音色请选择已有角色')
                line['voiceCharacter'] = override
            line.setdefault('text', line.get('jp', ''))
            line.setdefault('translation', line.get('zh', ''))
            line.setdefault('duration', 3)
            line['emotion'] = aliases.get(line.get('emotion', 'calm'), line.get('emotion', 'calm'))
            if line['emotion'] not in emotions: raise ValueError('未知表情：' + str(line['emotion']))
            if line['speaker'] not in voice_chars and line['speaker'] not in (
                'producer', 'president', 'narrator', 'believer', 'nurse', 'anchor', 'judge_owl',
                'mob_male', 'mob_female', 'staff_male', 'staff_female', 'reporter', 'fan_male', 'fan_female', 'shopkeeper',
            ):
                if not (line.get('speakerNameZh') and isinstance(line['speaker'], str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', line['speaker'])):
                    raise ValueError('说话人请使用角色 ID，例如 madoka、mano 或 producer')
            if not 0.4 <= float(line.get('duration', 3)) <= 300:
                raise ValueError('每句时长应为 0.4–300 秒')
            if len(line.get('text', '')) > 5000 or len(line.get('translation', '')) > 5000:
                raise ValueError('单句文本过长')
            total += float(line.get('duration', 3))
    if total > 7200:
        raise ValueError('单个工程最长为 2 小时')
    return project


def save_project(project):
    validate_project(project)
    path = PROJECTS / (project['id'] + '.json')
    if path.exists():
        backup = WORK / 'history' / project['id'] / (time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6] + '.json')
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
    project['updatedAt'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    atomic_json(path, project)
    return project


def _project_timing(project):
    entries, spans, at = [], [], 0.0
    for si, scene in enumerate(project['scenes']):
        if not scene['lines'] and 'edSequence' in scene:
            start = at
            at += _ed_duration(scene['edSequence'])
            spans.append({'scene': si, 'start': start, 'dialogueStart': start, 'end': at,
                          'transitionDuration': 0, 'backgroundPause': 0, 'actorFade': 0})
            continue
        blank = max(0, min(4, float(scene.get('backgroundPause', 0))))
        fade = max(0, min(1.5, float(scene.get('actorFade', 0))))
        at += blank + fade
        transition = scene.get('transition') or {}
        transition_duration = 0
        if transition.get('type', 'none') != 'none':
            transition_duration = max(0, min(3, float(transition.get('duration', .6))))
            at += transition_duration
        first_entry = len(entries)
        for li, line in enumerate(scene['lines']):
            pre = max(0, min(5, float(line.get('preGap', 0))))
            at += pre
            duration = float(line.get('duration', 3))
            entries.append({'scene': si, 'line': li, 'start': at, 'end': at + duration, 'data': line})
            if li == 0:
                scene_start = at - transition_duration - blank - fade - pre
            at += duration
        if len(entries) > first_entry:
            spans.append({'scene': si, 'start': scene_start, 'dialogueStart': entries[first_entry]['start'],
                          'end': at, 'transitionDuration': transition_duration, 'backgroundPause': blank, 'actorFade': fade})
    return entries, at, spans


def timeline(project):
    entries, total, _ = _project_timing(project)
    return entries, total


def scene_times(project):
    return _project_timing(project)[2]


def subtitle(project,mode=None):
    def stamp(seconds):
        ms = round(seconds * 1000)
        return f'{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}'
    entries, _ = timeline(project)
    if project.get('performancePlugin') or project.get('dialogueStyle',{}).get('maxChars')==17:
        from performance_plugin import caption_cues
        blocks=[];mode=mode or project.get('dialogueStyle',{}).get('mode','zh')
        for e in entries:
            line=e['data']
            if line.get('hideDialogue'):continue
            source=line.get('text','') if mode=='original' else line.get('translation') or line.get('text','')
            saved=line.get('captionCues',[])
            cues=saved if mode!='original' and ''.join(c['text'] for c in saved)==source else caption_cues(source,line.get('speechSegments') or [{'start':0,'end':float(line.get('audioDuration',line['duration'])),'text':line.get('text','')}])
            for index,cue in enumerate(cues):
                start=0 if index==0 else cue['start']
                end=cues[index+1]['start'] if index+1<len(cues) else float(line['duration'])
                blocks.append(f"{len(blocks)+1}\n{stamp(e['start']+start)} --> {stamp(e['start']+max(start,end))}\n{cue['text']}")
        return '\n\n'.join(blocks)+'\n'
    return '\n\n'.join(f"{i+1}\n{stamp(e['start'])} --> {stamp(e['end'])}\n" + '\n'.join(x for x in [e['data'].get('text', ''), e['data'].get('translation', '')] if x) for i, e in enumerate(entries)) + '\n'


def compile_script(text, project):
    """Compile the lightweight v3 notation, with actionable errors instead of guessing speakers."""
    result = copy.deepcopy(project)
    from voice_routing import resolve_speaker
    cs = characters()
    scenes, current, line, errors = [], None, None, []
    template = project['scenes'][0] if project.get('scenes') else {'background': '', 'cast': [], 'lines': []}
    for number, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if not s or s.startswith('//'):
            continue
        bracket = re.fullmatch(r'(?:\[([^\]]+)\]|【([^】]+)】)\s*(.*)', s)
        bracket_speaker = resolve_speaker(bracket[1] or bracket[2]) if bracket else None
        bare_speaker = resolve_speaker(s)
        if s.startswith('[') and s.endswith(']') and not bracket_speaker:
            current = copy.deepcopy(template)
            current.update(id='scene-' + uuid.uuid4().hex[:8], name=s[1:-1], lines=[])
            scenes.append(current)
            line = None
            continue
        if current is None:
            current = copy.deepcopy(template)
            current['lines'] = []
            scenes.append(current)
        if s.startswith('#'):
            if line: line['translation'] = s[1:].strip()
            else: errors.append(f'第 {number} 行：中文字幕前需要一条台词')
        elif s.startswith('@'):
            key, _, value = s[1:].partition(' ')
            if key == 'bg': current['background'] = value.strip()
            elif key == 'bgm': current['bgm'] = value.strip()
            elif key == 'transition':
                parts=value.split();current['transition']={'type':parts[0], 'duration':float(parts[1]) if len(parts)>1 else .6}
            elif key == 'tone' and line: line['voiceStyle']=value.strip()
            elif key in ('music','se') and line:
                name='musicCues' if key=='music' else 'soundCues';current.setdefault(name,[]).append({'lineId':line['id'],'url':value.strip(),'volume':.075 if key=='music' else .45})
            elif key == 'voice' and line:
                value = value.strip()
                if value in ('auto', '自动'): line.pop('voiceCharacter', None)
                else:
                    target = resolve_speaker(value)
                    if target and target not in ('producer', 'narrator'): line['voiceCharacter'] = target
                    else: errors.append(f'第 {number} 行：无法识别音色“{value}”')
            elif key in ('emotion', 'motion', 'face', 'mouth', 'duration') and line:
                line[key] = float(value) if key == 'duration' else value.strip()
            else: errors.append(f'第 {number} 行：无法识别的指令 {key}')
        else:
            match = re.match(r'^([^：:]{1,40})[：:]\s*(.*)$', s)
            if bracket_speaker:
                name, content = bracket[1] or bracket[2], bracket[3].lstrip('：:').strip()
                match = (name, content)
            elif bare_speaker:
                match = (s, '')
            if match:
                name, content = match.groups() if hasattr(match, 'groups') else match
                speaker = resolve_speaker(name)
                if not speaker:
                    errors.append(f'第 {number} 行：不认识角色“{name}”')
                    continue
                line = {'id': uuid.uuid4().hex[:8], 'speaker': speaker, 'text': content, 'translation': '', 'emotion': 'calm', 'duration': 3.5}
                current['lines'].append(line)
            elif line:
                line['text'] += ('\n' if line['text'] else '') + s
            else:
                line = {'id': uuid.uuid4().hex[:8], 'speaker': 'narrator', 'text': s, 'translation': '', 'emotion': 'calm', 'duration': 3.5}
                current['lines'].append(line)
    if errors:
        raise ValueError('\n'.join(errors[:12]))
    if not any(s['lines'] for s in scenes):
        raise ValueError('台本中没有可用台词')
    # A long, labelled script can contain all 29 voices. Split only when the
    # simultaneous cast would exceed the stage's four-person limit.
    staged = []
    known = {c['id']: c for c in cs}
    for source in (s for s in scenes if s['lines']):
        chunks, lines, cast_ids = [], [], []
        for spoken in source['lines']:
            who = spoken['speaker']
            if who in known and who not in cast_ids and len(cast_ids) == 4:
                chunks.append((lines, cast_ids))
                lines, cast_ids = [], []
            lines.append(spoken)
            if who in known and who not in cast_ids: cast_ids.append(who)
        if lines: chunks.append((lines, cast_ids))
        previous = {member['character']: member for member in source.get('cast', [])}
        for part, (lines, cast_ids) in enumerate(chunks):
            stage = copy.deepcopy(source)
            stage['lines'], stage['cast'] = lines, []
            if part:
                stage['id'] = 'scene-' + uuid.uuid4().hex[:8]
                stage['name'] = source['name'] + f' / 续 {part+1}'
            positions = {1: [.5], 2: [.34, .66], 3: [.2, .5, .8], 4: [.15, .38, .62, .85]}.get(len(cast_ids), [])
            for index, who in enumerate(cast_ids):
                member = copy.deepcopy(previous.get(who, {'character': who, 'outfit': known[who]['defaultOutfit'], 'y': 0, 'scale': 1, 'flip': False}))
                member['x'] = positions[index]
                stage['cast'].append(member)
            staged.append(stage)
    locked=[copy.deepcopy(s) for s in project.get('scenes',[]) if s.get('lines') and all(l.get('lockedAudio') for l in s['lines'])]
    result['scenes'] = locked + staged
    return validate_project(result)


def run(command, **kwargs):
    kwargs.setdefault('cwd', str(ROOT))
    kwargs.setdefault('env', os.environ.copy())
    kwargs.setdefault('creationflags', subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    return subprocess.run(command, check=True, **kwargs)


_FFMPEG_LOCK = threading.RLock()
_FFMPEG_RESOLVE_CACHE = {}
_FFPROBE_RESOLVE_CACHE = {}
_FFMPEG_PROBE_CACHE = {}


def clear_ffmpeg_cache():
    with _FFMPEG_LOCK:
        _FFMPEG_RESOLVE_CACHE.clear()
        _FFPROBE_RESOLVE_CACHE.clear()
        _FFMPEG_PROBE_CACHE.clear()


def _existing_executable(candidate):
    if not candidate:
        return None
    raw = str(candidate).strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if path.is_file():
        return str(path.resolve())
    found = shutil.which(raw)
    if found and Path(found).is_file():
        return str(Path(found).resolve())
    return None


def _resolve_ffmpeg_with_source():
    env_val = os.environ.get('SC_FFMPEG', '')
    path_env = os.environ.get('PATH', '')
    cfg_val = str(CONFIG.get('export_ffmpeg') or '')
    cache_key = (env_val, path_env, cfg_val)
    with _FFMPEG_LOCK:
        cached = _FFMPEG_RESOLVE_CACHE.get(cache_key)
        if cached is not None and Path(cached[0]).is_file():
            return cached
    resolved = None
    exe = _existing_executable(env_val)
    if exe:
        resolved = (exe, 'env:SC_FFMPEG')
    if resolved is None:
        found = shutil.which('ffmpeg')
        if found and Path(found).is_file():
            resolved = (str(Path(found).resolve()), 'PATH')
    if resolved is None:
        exe = _existing_executable(cfg_val)
        if exe:
            resolved = (exe, 'config:export_ffmpeg')
    if resolved is None:
        try:
            import imageio_ffmpeg
            exe = _existing_executable(imageio_ffmpeg.get_ffmpeg_exe())
            if exe:
                resolved = (exe, 'imageio_ffmpeg')
        except Exception:
            pass
    if resolved is None:
        raise FileNotFoundError('未找到可用的 ffmpeg 可执行文件（已依次检查 SC_FFMPEG、PATH、config.json 与 imageio_ffmpeg）')
    with _FFMPEG_LOCK:
        _FFMPEG_RESOLVE_CACHE[cache_key] = resolved
    return resolved


def resolve_ffmpeg():
    """按 SC_FFMPEG -> 系统 PATH -> config.json(export_ffmpeg) -> imageio_ffmpeg 顺序解析 ffmpeg。"""
    return _resolve_ffmpeg_with_source()[0]


def resolve_ffprobe():
    """按 SC_FFPROBE -> 与 ffmpeg 同目录 -> 系统 PATH -> config.json 同目录顺序解析 ffprobe。"""
    env_probe = os.environ.get('SC_FFPROBE', '')
    env_ff = os.environ.get('SC_FFMPEG', '')
    path_env = os.environ.get('PATH', '')
    cfg_val = str(CONFIG.get('export_ffmpeg') or '')
    cache_key = (env_probe, env_ff, path_env, cfg_val)
    with _FFMPEG_LOCK:
        cached = _FFPROBE_RESOLVE_CACHE.get(cache_key)
        if cached is not None and Path(cached).is_file():
            return cached
    names = ('ffprobe.exe', 'ffprobe') if os.name == 'nt' else ('ffprobe',)
    resolved = _existing_executable(env_probe)
    if not resolved:
        try:
            ff_dir = Path(resolve_ffmpeg()).parent
            for name in names:
                cand = ff_dir / name
                if cand.is_file():
                    resolved = str(cand.resolve())
                    break
        except FileNotFoundError:
            pass
    if not resolved:
        found = shutil.which('ffprobe')
        if found and Path(found).is_file():
            resolved = str(Path(found).resolve())
    if not resolved and cfg_val:
        cfg_dir = Path(cfg_val).expanduser().parent
        for name in names:
            cand = cfg_dir / name
            if cand.is_file():
                resolved = str(cand.resolve())
                break
    if not resolved:
        raise FileNotFoundError('未找到可用的 ffprobe 可执行文件')
    with _FFMPEG_LOCK:
        _FFPROBE_RESOLVE_CACHE[cache_key] = resolved
    return resolved


def resolve_ffmpeg_info(executable=None):
    """返回解析后的 ffmpeg 路径、来源、版本号与是否支持 h264_nvenc（按二进制特征缓存）。"""
    if executable is None:
        exe, source = _resolve_ffmpeg_with_source()
    else:
        exe = str(Path(executable).resolve()) if Path(executable).is_file() else str(executable)
        source = 'explicit'
    stamp = _file_stamp(exe)
    cache_key = (exe, stamp)
    with _FFMPEG_LOCK:
        cached = _FFMPEG_PROBE_CACHE.get(cache_key)
        if cached is not None:
            return {**cached, 'source': source}
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    version_line = ''
    version = 'unknown'
    try:
        ver_proc = subprocess.run([exe, '-version'], capture_output=True, text=True,
                                  encoding='utf-8', errors='replace', timeout=10, creationflags=flags)
        first = (ver_proc.stdout or ver_proc.stderr or '').splitlines()
        if first:
            version_line = first[0].strip()
            m = re.match(r'^ffmpeg\s+version\s+(\S+)', version_line, re.I)
            if m:
                version = m.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    has_nvenc = False
    try:
        enc_proc = subprocess.run([exe, '-hide_banner', '-encoders'], capture_output=True, text=True,
                                  encoding='utf-8', errors='replace', timeout=10, creationflags=flags)
        has_nvenc = bool(re.search(r'(?m)^\s*V[A-Z.]{5}\s+h264_nvenc\b', enc_proc.stdout or ''))
    except (OSError, subprocess.SubprocessError):
        pass
    info = {
        'path': exe,
        'source': source,
        'version': version,
        'versionLine': version_line,
        'h264_nvenc': has_nvenc,
    }
    with _FFMPEG_LOCK:
        _FFMPEG_PROBE_CACHE[cache_key] = info
    return dict(info)


def probe_audio(path):
    p = run([resolve_ffprobe(), '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)], capture_output=True)
    duration = float(json.loads(p.stdout)['format']['duration'])
    return duration
