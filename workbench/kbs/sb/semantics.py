"""References and stage values that depend on the storyboard or local catalogue."""
import math
import re
from functools import cache, cached_property
from pathlib import Path

import core
from director import animation_names
from kbs import assets
from kbs.rules.resolve import EXPRESSIONS
from . import model


EMOTIONS = {'angry', 'sad', 'surprised', 'happy', 'shy', 'calm', 'thinking', *EXPRESSIONS}
EYES = model.SCHEMA['$defs']['beat']['properties']['face']['properties']['eye']['enum']
PAGE = re.compile(r'page:[1-9][0-9]*')


class Catalogue:
    def __init__(self, root):
        self.root = root

    @cached_property
    def entries(self):
        return {(row['kind'], value): row for row in assets.manifest(self.root, persist=False)
                if row['url'] for value in (row['id'], row['url'])}

    def find(self, value, kinds):
        if kinds[0] == 'background':
            value = value.removeprefix('bg:')
        for kind in kinds:
            row = self.entries.get((kind, value))
            if row:
                return row
        if kinds[0] == 'background':
            for row in model.read(self.root/'library/backgrounds.json', []):
                if value == row.get('name') and row.get('url'):
                    return row
        if (value.startswith('/media/') and kinds[0] in ('background', 'cg') and
                Path(value).suffix.lower() in ('.jpg','.jpeg','.png','.webp','.gif')):
            try:
                path = core.asset_path(value)
            except ValueError:
                return None
            if path and path.is_file():
                return dict(url=value)
        return None


def outfit_for(scene, beat):
    from .compile import roles
    who = beat['speaker']
    legacy = [*scene.get('legacy', {}).get('cast', []), *beat.get('legacy', {}).get('cast', [])]
    outfit = roles().get(who, {}).get('defaultOutfit', '')
    for actor in [*legacy, *beat.get('act', {}).get('stage', [])]:
        if actor.get('who', actor.get('character', who)) == who and actor.get('outfit'):
            outfit = actor['outfit']
    return outfit


@cache
def outfit_animations(outfit):
    from .compile import animations
    found = animations(outfit) if outfit else set()
    if outfit and not found:
        entry = next((row for row in core.outfits() if row['id']==outfit), None)
        if entry and entry.get('available'):
            found = animation_names(entry)
    return found


def face_animations(scene, beat):
    return outfit_animations(outfit_for(scene, beat))


def cue_time_allowed(at, *, dialogue=False, numeric=False):
    if at is None:
        return True
    if isinstance(at,(int,float)):
        return at >= 0 and (isinstance(at,int) or math.isfinite(at))
    if not isinstance(at,str):
        return False
    if not numeric and (at in ('start','end') or PAGE.fullmatch(at)):
        return True
    if not (dialogue or numeric):
        return False
    if dialogue and at.startswith('word:'):
        return bool(at[5:].strip())
    try:
        number=float(at.removeprefix('t:') if dialogue else at)
        return math.isfinite(number) and number>=0
    except ValueError:
        return False


def issues(sb):
    for scene in sb['scenes']:
        base = 'scenes/'+scene['id']
        line_ids = {beat['id'] for beat in scene['beats']}
        for i,drop in enumerate(scene.get('music', {}).get('drops', [])):
            location=f'{base}/music/drops/{i}'
            line = drop.get('lineId')
            if line not in line_ids:
                yield location+'/lineId', f'停乐引用的本场句 ID 不存在 {line}', None
            if drop.get('duration', 0) <= 0:
                yield location+'/duration', '停乐须指定正数 duration', None
        for beat in scene['beats']:
            path = base+'/beats/'+beat['id']
            tags=beat.get('voice',{}).get('tags')
            if tags is not None:
                for issue in model.tag_errors(beat['sub']['ja'],tags,strict=True):
                    yield path+'/voice/tags', issue['code']+' '+issue['suggestion'], None
            pages=beat['sub'].get('pages','auto')
            if isinstance(pages,list):
                for i,page in enumerate(pages):
                    if 'at' in page and not cue_time_allowed(page['at'],numeric=True):
                        yield f'{path}/sub/pages/{i}/at', '无效的字幕时间 '+str(page['at']), None
            for i,cue in enumerate(beat.get('act',{}).get('stage',[])):
                if not cue_time_allowed(cue.get('at'),dialogue=True):
                    yield f'{path}/act/stage/{i}/at', '无效的调度时间 '+str(cue['at']), None
            face = beat.get('face', {})
            if 'expr' in face and face['expr'] not in EMOTIONS:
                yield path+'/face/expr', '表情须为情绪词 '+face['expr'], None
            if 'animation' in face and face['animation'] not in face_animations(scene,beat):
                yield path+'/face/animation', '衣装没有表情动画', ('animation', face['animation'])
            for i,cue in enumerate(face.get('cues', [])):
                location = f'{path}/face/cues/{i}'
                if 'expr' in cue and cue['expr'] not in EMOTIONS:
                    yield location+'/expr', '表情须为情绪词 '+cue['expr'], None
                if 'eye' in cue and cue['eye'] not in EYES:
                    yield location+'/eye', '视线不在允许的枚举中 '+cue['eye'], None
                if 'face' in cue:
                    yield location+'/face', '表情动画须写入 face/animation '+cue['face'], None
                if not cue_time_allowed(cue.get('at'),dialogue=True):
                    yield location+'/at', '无效的演出时间 '+str(cue['at']), None
            for i,cue in enumerate(beat.get('sfx', [])):
                location=f'{path}/sfx/{i}'
                at = cue.get('at')
                if not cue_time_allowed(at):
                    yield location+'/at', '无效的音效时间 '+str(at), None
                if 'lineId' in cue and cue['lineId'] not in line_ids:
                    yield location+'/lineId', '音效引用的本场句 ID 不存在 '+cue['lineId'], None
                if 'stop' not in cue and not any(cue.get(k) for k in ('id','soundId','url')):
                    yield location, '音效须指定目录 ID', None
