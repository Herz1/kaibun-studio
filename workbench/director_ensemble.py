"""Continuous ensemble scripts; no network, voice generation or asset mutation.

CLI: python -B director_ensemble.py inputs/story/bilingual.md --id story -o work/story.json
Inline directions belong to the paired utterance. Standalone directions attach
to the next utterance; scene descriptions retain their own persistent directions.
"""
from __future__ import annotations

import argparse
import copy
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from core import atomic_json, catalog, validate_project
from voice_routing import resolve_speaker
import stage_state_validator as gate

POSITIONS = {1: [.5], 2: [.32, .68], 3: [.22, .5, .78], 4: [.17, .39, .61, .83]}
OLD_BRANCH = re.compile(r'^\s*-\s*\*\*\d{2}\.\s*.+?\*\*', re.M)
SPEECH = re.compile(r'^-\s*\*\*(.+?)[（(]日语语音[）)]\*\*\s*[:：]\s*(.*)')
FX = {'雨': 'rain', '雷电': 'lightning', '闪电': 'lightning', '停电': 'blackout',
      '聚光灯': 'spotlight', '暖灯': 'warm_lamp', '回忆': 'flashback', '震动': 'shake',
      '惨白': 'whiteout', '闪白': 'whiteout', '暗角': 'vignette',
      '血红冲击': 'crimson_impact', '刺伤': 'crimson_impact', '红闪': 'crimson_shock', '心理冲击': 'crimson_shock'}
FRAMINGS = {'全身': 'full', '过膝': 'knees', '半身': 'waist', '特写': 'chest'}
CAMERAS = {'推进': 'zoom_in', '拉近': 'zoom_in', '拉远': 'zoom_out', '左移': 'pan_left', '右移': 'pan_right'}
TRANSITIONS = {'彩带': 'stripes', '斜擦': 'stripes', '叠化': 'dissolve', '淡入': 'fade',
               '黑场': 'fade', '白闪': 'white', '擦除': 'wipe', '推移': 'slide', '无': 'none'}


class _Plain(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'): self.hidden += 1
        if tag == 'br': self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'): self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def plain(text):
    parser = _Plain()
    parser.feed(html.unescape(text))
    return ''.join(parser.parts).replace('`', '').strip()


def is_ensemble(text):
    return not OLD_BRANCH.search(text) and '日语语音' in text


def _payload(value):
    value = value.strip()
    if value.startswith(('{', '[')): return json.loads(value)
    return value


def direction_tags(text):
    """识别完整舞台标签；JSON 数组、嵌套对象和字符串内的方括号不会截断指令。"""
    at = 0
    while at < len(text):
        start = text.find('[', at)
        if start < 0: return
        depth, quoted, escaped = 1, False, False
        at = start + 1
        while at < len(text) and depth:
            char = text[at]
            if escaped: escaped = False
            elif quoted and char == '\\': escaped = True
            elif char == '"': quoted = not quoted
            elif not quoted:
                if char == '[': depth += 1
                elif char == ']': depth -= 1
            at += 1
        if depth: raise ValueError('舞台指令缺少右方括号')
        yield start, at, text[start + 1:at - 1]


def strip_directions(text):
    """Return clean speech and ordered, deduplicated stage directives."""
    directives = []
    text = plain(text)
    clean, end = [], 0
    for start, stop, content in direction_tags(text):
        clean.append(text[end:start]); end = stop
        key, _, value = content.replace('：', ':', 1).partition(':')
        key = key.strip()
        if key not in {'CG', '道具', '特效', '停乐', '音效', 'BGM', '低语', '独白', '对', '通知', '手机消息', '手机通话', '片头举牌', '转场', '时间卡', '地点卡', '黑底白字', '景别', '镜头', '调度', '面', '空镜', '留白'}:
            raise ValueError('未知舞台指令：' + text[start:stop])
        pair = (key, value.strip())
        if pair not in directives: directives.append(pair)
    clean = (''.join(clean) + text[end:]).strip()
    if clean.startswith('「') and clean.endswith('」'): clean = clean[1:-1].strip()
    return clean, directives


def parse_bilingual(text, *, strict=False):
    title = '群像连续剧'
    scenes = []
    current = None
    spoken = None
    pending = []
    pending_state = {}
    act = ''
    def new_scene(name):
        nonlocal current, spoken
        current = {'name': name, 'act': act, 'description': '', 'records': [], 'directives': []}
        scenes.append(current)
        spoken = None
    for number, raw in enumerate(text.splitlines(), 1):
        if strict and (declaration := gate.state_declaration(raw.strip())):
            if current is None:
                new_scene(act or '分场一')
            scope, value = declaration
            if scope == 'line' or (scope == 'draft' and current['records']):
                pending_state.update(value)
            else:
                current.setdefault('state', {}).update(value)
            continue
        s = plain(raw.strip())
        if s.startswith('# '): title = s[2:].strip(); continue
        header = re.match(r'^\*\*【((?:序幕|第.+?幕|尾声).*?)】\*\*$', s)
        if header:
            act = header[1]; new_scene(act); continue
        if re.match(r'^###\s*分场', s): new_scene(re.sub(r'^###\s*', '', s)); continue
        setting = re.match(r'^\*?[（(]场景[:：](.*)[）)]\*?$', s)
        if setting:
            if current is None: new_scene(act or '分场一')
            if strict and current['records']:
                new_scene(act or '分场一')
            current['description'], current['directives'] = strip_directions(setting[1])
            continue
        speech = SPEECH.match(s)
        if speech:
            if current is None: new_scene(act or '分场一')
            speaker = resolve_speaker(speech[1])
            if speech[1] in ('旁白', 'narrator'): speaker = 'narrator'
            if not speaker: raise ValueError(f'第 {number} 行未识别角色：{speech[1]}')
            ja, tags = strip_directions(speech[2])
            spoken = {'sourceName': speech[1], 'speaker': speaker, 'ja': ja, 'zh': '',
                      'directives': pending + tags, 'sourceLine': number}
            if strict:
                spoken['state'] = pending_state
                pending_state = {}
            pending = []
            current['records'].append(spoken)
        elif '【中文对照】' in s:
            if spoken is None: raise ValueError(f'第 {number} 行中文对照没有对应日文')
            if spoken['zh']: raise ValueError(f'第 {number} 行重复中文对照')
            spoken['zh'], tags = strip_directions(s.split('】**', 1)[-1].lstrip('：: '))
            spoken['directives'] += [t for t in tags if t not in spoken['directives']]
        elif s.strip('* ').startswith('['):
            clean, tags = strip_directions(s.strip('* '))
            if not clean: pending += tags
    scenes = [s for s in scenes if s['records']]
    if pending: raise ValueError('末尾舞台指令没有对应台词')
    if not scenes: raise ValueError('未找到连续群像中日对话块')
    for scene in scenes:
        for record in scene['records']:
            if not record['ja'] or not record['zh']:
                raise ValueError(f"第 {record['sourceLine']} 行缺少中日文本：{record['sourceName']}")
    return {'title': title, 'scenes': scenes, 'branches': [], 'mode': 'ensemble'}


def actor_directions(value, speaker=None):
    """把 JSON 或简写调度转换为可直接交给舞台消费的角色指令。"""
    payload = _payload(value)
    if isinstance(payload, (dict, list)):
        cues = payload if isinstance(payload, list) else [payload]
        if any(not isinstance(cue, dict) for cue in cues): raise ValueError('人物调度必须为对象')
        cues = [dict(cue) for cue in cues]
        for cue in cues:
            if cue.get('character'):
                cue['character'] = resolve_speaker(cue['character']) or cue['character']
            elif speaker and gate.action(cue) in ('exit', 'hide'):
                cue['character'] = speaker
        return cues
    cues = []
    for token in re.split(r'[,，\s]+', payload):
        if not token: continue
        parts = token.split(':')
        character = resolve_speaker(parts[0]) if len(parts) > 1 else None
        if character: parts = parts[1:]
        command = parts[0]
        cue = {'character': character} if character else {}
        if command in ('hide', 'show'): cue['hidden'] = command == 'hide'
        elif command == 'pan' and len(parts) == 2: cue['toX'] = float(parts[1])
        elif command == 'outfit' and len(parts) == 2: cue['outfit'] = parts[1]
        else: cue['preset'] = command
        if speaker and not character and gate.action(cue) in ('exit', 'hide'):
            cue['character'] = speaker
        cues.append(cue)
    return cues


def apply_directions(target, directives, sounds=(), *, scene=False, style_preset=None):
    """Keep unresolved asset intent visible, never invent media URLs."""
    for key, value in directives:
        if key in ('CG', '道具'): target['cg' if key == 'CG' else 'prop'] = _payload(value)
        elif key == '转场':
            payload = _payload(value)
            transition = dict(payload) if isinstance(payload, dict) else {'type': payload}
            t_type = TRANSITIONS.get(transition.get('type'), transition.get('type'))
            if style_preset=='narcissuu':
                from narcissuu_preset import TRANSITIONS as preset_transitions
                t_type = {'stripes':'rainbow_wipe','slide':'slide_push','fade':'fade_black'}.get(t_type,t_type)
                if t_type in preset_transitions:
                    transition.setdefault('duration',preset_transitions[t_type])
            if t_type not in {'stripes', 'dissolve', 'fade', 'wipe', 'slide', 'white', 'none'} and not (style_preset=='narcissuu' and t_type in preset_transitions):
                raise ValueError('未知转场类型：' + str(t_type))
            duration = transition.get('duration', .75 if t_type != 'none' else 0)
            if isinstance(duration, bool) or not 0 <= float(duration) <= 3:
                raise ValueError('转场时长应在 0–3 秒之间')
            target['transition'] = {**transition, 'type': t_type, 'duration': float(duration) if t_type != 'none' else 0}
        elif key in ('时间卡', '地点卡', '黑底白字'):
            card = _payload(value)
            if isinstance(card, str):
                title, _, subtitle = card.partition('|')
                card = {'title': title.strip(), 'subtitle': subtitle.strip()}
            if key == '黑底白字':
                card = {'subtitle': '', 'style': 'cinema', 'duration': 2.7, **card}
            target['chapterCard'] = card
        elif key == '特效':
            values = [_payload(value)] if value.startswith('{') else [FX.get(v.strip(), v.strip()) for v in re.split(r'[,，+、\s]+', value) if v.strip()]
            target.setdefault('bgFilter' if scene else 'fx', []).extend(values)
        elif key == '空镜':  # 2026-11-23：场首只放背景不出人、不说话的秒数（渲染端上限 4 s）
            target['backgroundPause'] = max(0.0, min(4.0, float(value))); target['backgroundPauseManual'] = True
        elif key == '留白':  # 句前静默秒数（渲染端上限 5 s），用于情绪留白
            target['preGap'] = max(0.0, min(5.0, float(value))); target['preGapManual'] = True
        elif key == '低语': target.update(voiceStyle='whispering', emotion='shy', voiceStyleManual=True)
        elif key == '面':
            # 双面角色（冬优子）的人前/人后切换：[面:ふゆ] → persona=front，[面:冬優子] → persona=true；原值留在 personaLabel
            target.update(persona='front' if value in ('ふゆ', 'front') else 'true', personaLabel=value)
        elif key == '独白': target.update(voiceReverb=True, monologue=True, addressee='self')
        elif key == '对': target['addressee'] = gate.parse_addressee(value, gate.Roles())
        elif key == '景别': target.setdefault('actorCues', []).append({'framing': FRAMINGS.get(value, value)})
        elif key == '镜头':
            camera = _payload(value)
            target['camera'] = camera if isinstance(camera, dict) else ' '.join(CAMERAS.get(p, p) for p in re.split(r'[,，\s]+', camera))
        elif key == '调度': target.setdefault('actorCues', []).extend(actor_directions(value, target.get('speaker')))
        elif key in ('手机消息', '手机通话'):
            title, _, message = value.partition('|')
            target['phoneChat'] = {'title': title or '消息', 'messages': [message or title]}
        elif key in ('通知', '片头举牌'): target['noticeCard'] = {'title': '观前提醒' if key == '片头举牌' else '通知', 'text': value}
        elif key == '停乐':
            seconds = float(value) if value.strip() else 1.8
            if not 0 < seconds <= 7200: raise ValueError('停乐时长应在 0–7200 秒之间')
            target.setdefault('musicDrops', []).append({'offset': 0, 'duration': seconds, 'fadeOut': .08})
        elif key in ('BGM', '音效'):
            sound = next((s for s in sounds if value in (s.get('id'), s.get('name'), s.get('url'))), None)
            url = sound.get('url', '') if sound else value if value.startswith('/media/') else ''
            if not url: raise ValueError('未入库的音乐／音效，请先指定本机素材：' + value)
            if key == 'BGM':
                if scene: target.update(bgm=url, bgmHint=(sound or {}).get('id', url), bgmToast={'title': sound.get('name', value) if sound else value, 'work': (sound or {}).get('work', '')})
                else: target.setdefault('musicCues', []).append({'url': url, **({'soundId': sound['id']} if sound else {}), 'reason': '台本指定 BGM'})
            else: target.setdefault('soundCues', []).append({'url': url, 'offset': 0, 'volume': .3, 'reason': '台本指定音效'})


def focus_scenes(scene, characters, scene_index=0):
    """滑窗保留说话人与显式调度角色，原始站位及句内指令完整保留。"""
    def cues(value):
        return value if isinstance(value, list) else [value] if isinstance(value, dict) else []
    def roles(value):
        return [resolve_speaker(c.get('character')) or c.get('character') for c in value if c.get('character')]
    for line in scene['lines']:
        notes = line.get('stagingNotes')
        if isinstance(notes, str) and '[' in notes:
            _, directions = strip_directions(notes)
            apply_directions(line, directions)
        # 剪影与未发言搭档可以由结构化演出备注声明，不必伪造一句台词。
        elif isinstance(notes, dict):
            for key in ('cast', 'actorCues'):
                if key in notes: line.setdefault(key, copy.deepcopy(notes[key]))
    def required(line):
        return list(dict.fromkeys([*([line['speaker']] if line['speaker'] != 'narrator' else []),
                                   *roles(cues(line.get('cast'))), *roles(cues(line.get('actorCues')))]))
    initial = roles(scene.get('cast', [])) + roles(cues(scene.get('actorCues')))
    speakers = list(dict.fromkeys([*initial, *(role for line in scene['lines'] for role in required(line))]))
    window = speakers[:4]
    result = []
    recent = []
    def start():
        sub = copy.deepcopy({k: v for k, v in scene.items() if k not in ('lines', 'cast', 'musicCues', 'soundCues')})
        sub['id'] = f"{scene['id']}-{len(result)+1}"
        sub['continuation'] = bool(result)
        sub['lines'] = []
        sub['cast'] = []
        for speaker, x in zip(window, POSITIONS[len(window)] if window else []):
            c = characters.get(speaker)
            member = {'character': speaker, **({'outfit': c['defaultOutfit']} if c else {'type': 'silhouette'}),
                      'x': x, 'y': .15, 'scale': .92, 'framing': 'waist'}
            member.update(next((a for a in scene.get('cast', []) if a.get('character') == speaker), {}))
            static = [a for a in cues(scene.get('actorCues')) if not a.get('character') or a['character'] == speaker]
            if static: member['actorCues'] = copy.deepcopy(static)
            sub['cast'].append(member)
        if result:
            # 同一段对话换窗口时，不重播转场卡、停乐或场景转场。
            for key in ('bgm', 'bgmToast', 'musicMuted', 'musicDrops', 'chapterCard'): sub.pop(key, None)
            sub['transition'] = {'type': 'none', 'duration': 0}
        else:
            sub.setdefault('transition', {'type': 'stripes', 'duration': .75} if scene_index > 0 else {'type': 'none', 'duration': 0})
        result.append(sub)
    start()
    for line in scene['lines']:
        speaker = line['speaker']
        needed = required(line)
        if len(needed) > 4: raise ValueError('单句调度最多同时显示四位角色')
        if any(role not in window for role in needed):
            group = characters.get(speaker, {}).get('group')
            partners = [s for s in speakers if s != speaker and group and characters.get(s, {}).get('group') == group]
            desired = list(dict.fromkeys([*needed, *recent[-1:], *partners, *reversed(recent), *window]))[:4]
            window = [s for s in window if s in desired] + [s for s in desired if s not in window]
            if result[-1]['lines']: start()
            else:
                result.clear(); start()
        result[-1]['lines'].append(line)
        if speaker != 'narrator':
            recent = [s for s in recent if s != speaker] + [speaker]
    for sub in result:
        ids = {l['id'] for l in sub['lines']}
        for field in ('musicCues', 'soundCues'):
            cues = [c for c in scene.get(field, []) if c.get('lineId') in ids]
            if cues: sub[field] = cues
    return result


def strict_scene(scene, roles, backgrounds, characters):
    """Materialize every frame's membership from declarations and ordered visibility commands."""
    intent = scene.get('backgroundName') or scene.get('stagingNotes') or scene['name']

    def bind(target, key, name, line=None):
        url, error = backgrounds.resolve(name, target.get(key), scene_name=scene['name'])
        if error:
            raise ValueError(f"{(line or scene)['sourceLine']} {scene['id']} ERR_BG_MISSING_OR_MISMATCH {error}")
        target[key] = url

    def bind_cg(target):
        if target.get('cg'):
            value = target['cg']
            cg = {'url': value} if isinstance(value, str) else dict(value)
            cg['url'] = backgrounds.canonical(cg.get('url'))
            if not backgrounds.installed(cg['url']):
                raise ValueError(f"{target['sourceLine']} {scene['id']} ERR_CG_MISSING {cg['url']}")
            target['cg'] = cg

    bind(scene, 'background', intent)
    bind_cg(scene)
    members = gate.named_cast(scene, roles) or {}
    hidden, shown, exits = gate.visibility_commands(scene, roles, cast=members)
    hidden.update(exits)
    hidden.update(role for role, member in members.items() if member.get('hidden'))
    for role in sorted(shown):
        members.setdefault(role, {'character': role})
    hidden -= shown
    scene_remote = gate.phone_senders(scene, roles, include_phone=False)
    remote = set(scene_remote)
    bed = gate.is_bedridden(scene)
    standing = gate.standing_allowed(scene)
    for line in scene['lines']:
        speaker = line['speaker']
        bind_cg(line)
        name = line.get('backgroundName', intent)
        if 'background' in line or 'backgroundName' in line:
            bind(line, 'background', name, line)
        for target in (line, gate.obj(line.get('prop'))):
            if 'afterBackground' in target:
                bind(target, 'afterBackground', name, line)
        declared = gate.named_cast(line, roles)
        if declared is not None:
            members = declared
            hidden.update(role for role, member in members.items() if member.get('hidden'))
        # A bare visibility cue has exactly one target, including structured JSON cues.
        for target, cue in gate.cue_roles(line, roles, speaker):
            if gate.action(cue):
                cue['character'] = target
        hide, show, exit_after = gate.visibility_commands(line, roles, speaker)
        hidden.update(hide)
        hidden.difference_update(show)
        for role in sorted(show):
            members.setdefault(role, {'character': role})
        remote.difference_update(show)
        remote.update(gate.phone_senders(line, roles, fallback=speaker, include_phone=False))
        if not scene_remote and (not scene.get('phoneMode') or speaker not in members):
            remote.update(gate.phone_senders(scene, roles, fallback=speaker, include_phone=False))
        if gate.is_bedridden(line):
            bed, standing = True, False
        elif gate.standing_allowed(line):
            bed, standing = False, True
        panel = line.get('phone', scene.get('phone'))
        blocked = hidden | remote | gate.phone_senders({'phone': panel}, roles)
        effective_bg = line.get('background', scene['background'])
        if bed or (not standing and 'hospital_room' in (gate.place(name), gate.place(backgrounds.by_url.get(effective_bg, effective_bg)))):
            blocked.add('producer')
        private = line.get('privateCast', scene.get('privateCast'))
        if private is None and line.get('private', scene.get('private')):
            partner = line.get('addressee', scene.get('addressee'))
            private = [speaker] if partner == 'self' or str(partner).startswith('phone:') else [speaker, partner]
        if private is not None:
            allowed = roles.members(private)
            blocked.update(members.keys() - allowed.keys())
            line['privateCast'] = list(allowed)
        cg = line.get('cg', scene.get('cg'))
        if (line.get('hideCast') or scene.get('hideCast') or
                (cg and (isinstance(cg, str) or cg.get('hideCast') is not False))):
            blocked.update(members)
        visible = [role for role in members if role not in blocked]
        positions = POSITIONS.get(len(visible), [])
        line['activeCast'] = []
        for role, member in members.items():
            if role in blocked and role not in hidden:
                continue
            char = characters.get(role)
            actor = {'y': .15, 'scale': .92, 'framing': 'waist',
                     **({'outfit': char['defaultOutfit']} if char else {'type': 'silhouette'}),
                     **member, 'character': role, 'hidden': role in blocked}
            actor.setdefault('x', positions[visible.index(role)] if role in visible and positions else .5)
            line['activeCast'].append(actor)
        hidden.update(exit_after)
    scene['cast'] = [dict(member) for member in scene['lines'][0]['activeCast'] if not member['hidden']]
    scene['continuation'] = False
    scene['id'] += '-1'


def copy_state(target, state):
    reserved = {'id', 'speaker', 'text', 'translation', 'lines', 'sourceLine', 'name', 'act'}
    if reserved.intersection(state):
        raise ValueError("舞台状态包含保留字段：" + str(sorted(reserved.intersection(state))))
    target.update(copy.deepcopy(state))


def make_project(text, identity='ensemble', include_cover=False, *, data=None, strict_stage_state=False,
                 background_map=None, max_visible=None):
    strict = bool(strict_stage_state or background_map is not None or max_visible is not None
                  or re.search(r'<!--\s*stage-state\b|（状态机约束：', text))
    if strict:
        max_visible = 4 if max_visible is None else max_visible
        roles = gate.Roles()
        mapping = gate.read_json(background_map) if isinstance(background_map, (str, Path)) else background_map or {}
        backgrounds = gate.Backgrounds(gate.STUDIO / 'library/backgrounds.json', gate.STUDIO, mapping, identity)
        sources = gate.parse_script(text, roles)
        gate.require_clean(gate.Validator(roles, backgrounds, compiled=False, max_visible=max_visible,
                                          compiling=True).run(sources))
    parsed = parse_bilingual(text, strict=strict)
    data = catalog() if data is None else data
    chars = {c['id']: c for c in data['characters']}
    project = {'id': identity, 'title': parsed['title'], 'version': 2, 'ttsProvider': 'fish', 'showDialogue': True,
               'dialogueStyle': {'theme': 'gal_pill', 'mode': 'zh', 'fontSize': 64, 'maxChars': 18, 'opacity': .88},
               'performancePlugin': {'enabled': True, 'microActing': True, 'stageMotion': True, 'intensity': .65, 'captionLimit': 18},
               'continuousMusic': True, 'scenes': []}
    for si, source in enumerate(parsed['scenes']):
        scene = {'id': f'act-{si+1:03}', 'name': source['name'], 'act': source['act'],
                 'stagingNotes': source['description'], 'dimInactiveActors': True, 'npcMode': 'cast', 'lines': []}
        apply_directions(scene, source['directives'], data.get('sounds', []), scene=True)
        if strict:
            scene['sourceLine'] = sources[si].source_line
            scene['backgroundName'] = source['description']
            copy_state(scene, source.get('state', {}))
        else:
            scene['background'] = next((b['url'] for b in data.get('backgrounds', []) if b.get('name') == source['description']), '')
            if not scene['background']:
                scene['backgroundName'] = source['description']
        for li, rec in enumerate(source['records']):
            line = {'id': f'e-{si+1:03}-{li+1:04}', 'speaker': rec['speaker'], 'text': rec['ja'], 'translation': rec['zh'],
                    'emotion': 'calm', 'voiceStyle': 'calm', 'duration': max(2.2, len(rec['ja']) / 7.8 + .4), 'postGap': .4}
            apply_directions(line, rec['directives'], data.get('sounds', []))
            if strict:
                line['sourceLine'] = rec['sourceLine']
                copy_state(line, rec['state'])
            for field in ('musicCues', 'soundCues'):
                for cue in line.pop(field, []): scene.setdefault(field, []).append({'lineId': line['id'], **cue})
            scene['lines'].append(line)
        if strict:
            scene.setdefault('transition', {'type': 'stripes', 'duration': .75} if si else {'type': 'none', 'duration': 0})
            strict_scene(scene, roles, backgrounds, chars)
            project['scenes'].append(scene)
            project['strictStageState'] = True
            if max_visible != 4:
                project['maxVisible'] = max_visible
            if mapping:
                project['backgroundMap'] = mapping
        else:
            project['scenes'].extend(focus_scenes(scene, chars, scene_index=si))
    from delivery_director import apply_delivery
    from rhythm import apply_rhythm
    apply_delivery(project)
    apply_rhythm(project)
    for scene in project['scenes']:
        if scene['continuation'] and not scene.get('backgroundPauseManual'): scene.update(backgroundPause=0, actorFade=0)
    project = validate_project(project)
    if strict:
        gate.require_clean(gate.project_issues(project, backgrounds=backgrounds, roles=roles, max_visible=max_visible))
    return project


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('script'); ap.add_argument('--id', required=True); ap.add_argument('-o', '--out', required=True)
    ap.add_argument('--strict-stage-state', action='store_true')
    ap.add_argument('--background-map', type=Path)
    ap.add_argument('--max-visible', type=int, choices=range(1, 5))
    args = ap.parse_args()
    try:
        project = make_project(Path(args.script).read_text('utf-8-sig'), args.id,
                               strict_stage_state=args.strict_stage_state,
                               background_map=args.background_map, max_visible=args.max_visible)
        atomic_json(args.out, project)
    except (ValueError, OSError) as exc:
        ap.exit(1, f"{args.script}: {exc}\n")
