"""Compile the opt-in Narcissuu director data from bilingual source, without media I/O."""
from copy import deepcopy
from itertools import groupby
import logging
import re

from core import LIBRARY, ROOT, asset_path, characters, library_index, media_url, outfits, read_json, validate_project
from director_ensemble import OLD_BRANCH, apply_directions, copy_state, parse_bilingual
from performance_plugin import caption_pages

LOGGER = logging.getLogger(__name__)
SOURCE = 'preset:narcissuu'
SILENCE = re.compile(r'(?:……)+')
MONOLOGUE_PAREN = re.compile(r'^[（(].+[)）]$')
BRIDGE_MONOLOGUE_EXIT = re.compile(
    r'聞いてみよう|聞きに行|見に行|行ってみよう|帰ろう|出よう|戻るか|'
    r'全員|全都是|去问问|去看看|回去吧|走吧|找.{0,6}问'
)
GROUP_REFERENCE = re.compile(
    r'私たち|わたしたち|俺たち|みんな(?:の|が|に|は|で|も|、|！|!)|'
    r'皆さん|みなさん|大家|我们|各位'
)
GROUP_NOT_YET_READY = re.compile(r'そろそろ揃う|まだ揃って|还没齐|快齐了|等大家|马上齐|差不多快齐')
GROUP_FOLLOWUP_REACTION = re.compile(r'[！？!?]|えっ|ええっ|诶|什么|怎么')
COVER_SUFFIXES = ('.png', '.jpg', '.jpeg', '.webp')
COVER_BG_HINT = re.compile(r'封面|片头|cover|title', re.I)
DEFAULT_OFFICE_BG_NAME = '事務所（日中）'
TRANSITIONS = {'none': 0, 'actor_fade': 1.35, 'fade_black': 1.5,
               'rainbow_wipe': .7, 'slide_push': .5, 'clock_interlude': 2.0}


def header(text, key):
    """Recognize a front-matter field only before the first dialogue/scene."""
    preamble = re.split(r'(?m)^\s*(?:-\s*\*\*|###|\*\*【)', text, maxsplit=1)[0]
    match = re.search(r'(?m)^\s*' + key + r'\s*[:：]\s*["\x27]?([\w-]+)', preamble)
    return match[1] if match else None


def overlay(base, values):
    for key, value in values.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            overlay(base[key], value)
        else:
            base[key] = deepcopy(value)
    return base


def defaults(target, values):
    """Merge missing leaves, including explicit false/zero/null overrides."""
    sources = target.setdefault('fieldSources', {})

    def fill(obj, fields, prefix=''):
        for key, value in fields.items():
            path = prefix + key
            if isinstance(value, dict) and isinstance(obj.get(key, {}), dict):
                fill(obj.setdefault(key, {}), value, path + '.')
            elif key not in obj:
                obj[key] = deepcopy(value)
                sources[path] = SOURCE
    fill(target, values)


def parse_source(text):
    if not OLD_BRANCH.search(text):
        return parse_bilingual(text, strict=True)
    from director import align, parse_bilingual as parse_branches, phases
    parsed = parse_branches(text)
    scenes = []
    for name, records in [('序幕', parsed['prologue']), *[(b['sourceName'], [b]) for b in parsed['branches']],
                          ('尾声', parsed['epilogue'])]:
        rows = []
        for record in records:
            ja, zh = phases(record['ja']), phases(record['zh'])
            if len(ja) != len(zh):
                raise ValueError(f'{name} 中日分段不一致')
            for jp, cn in zip(ja, zh):
                for j, z in align(jp, cn, merge_short=5):
                    rows.append(dict(record, ja=j, zh=z, directives=[]))
        if rows:
            scenes.append(dict(name=name, description='', records=rows, directives=[]))
    return {'title': '', 'scenes': scenes, 'branches': parsed['branches']}


def detect_format(parsed):
    if parsed['branches']:
        return 'ensemble28'
    scenes = [[r['speaker'] for r in scene['records'] if r['speaker'] != 'narrator']
              for scene in parsed['scenes']]
    scenes = [s for s in scenes if s]
    if len(scenes) > 1:
        return ('ensemble28' if all(len(set(s)) == 1 for s in scenes)
                and len({s[0] for s in scenes}) > 1 else 'story')
    speakers = [speaker for s in scenes for speaker in s]
    runs = [name for name, _ in groupby(speakers)]
    if len(set(runs)) >= 2 and len(runs) == len(set(runs)) and len(speakers) >= 2 * len(runs):
        return 'ensemble28'
    return 'story'


def _is_row_monologue(row):
    if row.get('monologue') or row.get('state', {}).get('monologue'):
        return True
    if any(isinstance(d, (list, tuple)) and d and d[0] == '独白' for d in row.get('directives', ())):
        return True
    return any(MONOLOGUE_PAREN.fullmatch(str(row.get(k) or '').strip()) for k in ('ja', 'zh', 'text', 'translation'))


def blocks(parsed, ensemble, *, shift_bridge_monologue=True):
    for scene in parsed['scenes']:
        records = scene['records']
        if ensemble:
            for speaker, group in groupby(records, key=lambda r: r['speaker']):
                yield dict(scene, name=scene['name'] if scene['description'] else speaker, records=list(group))
            continue
        if records[0]['speaker'] == 'narrator' and scene is parsed['scenes'][0]:
            yield dict(scene, name='片头', records=records[:1], titleLine=True)
            records = records[1:]
        # In unheaded dialogue a new arrival greeting after an extended exchange
        # opens the next beat. When preceded by a protagonist bridge monologue,
        # shift the scene cut ahead of that monologue so the transition lands
        # between the two physical locations rather than after the bridge beat.
        start = 0
        seen = set()
        for i, row in enumerate(records):
            if (len(parsed['scenes']) == 1 and not scene['description'] and i-start >= 24 and row['speaker'] not in seen
                    and re.search('早上好|早安|こんにちは|おはよう', row['ja']+row['zh'])):
                cut = i
                if shift_bridge_monologue:
                    while (cut > start + 1
                           and i - cut < 2
                           and records[cut - 1]['speaker'] in ('producer', 'president')
                           and _is_row_monologue(records[cut - 1])):
                        cut -= 1
                yield dict(scene, records=records[start:cut])
                start = cut
                seen = {r['speaker'] for r in records[cut:i]}
            seen.add(row['speaker'])
        if records[start:]:
            yield dict(scene, records=records[start:])


def transition(previous, location, ensemble, hint):
    if previous is None:
        kind = 'none'
    elif ensemble:
        kind = 'actor_fade' if previous == location else 'fade_black'
    elif re.search('翌日|次日|数小时后|翌朝|翌晩', hint):
        kind = 'clock_interlude'
    elif previous == location:
        kind = 'none'
    elif ('事務所' in previous and '事務所' in location) or ('事务所' in previous and '事务所' in location):
        kind = 'slide_push'
    else:
        kind = 'rainbow_wipe'
    return {'type': kind, 'duration': TRANSITIONS[kind]}


def caption_timing(line, project):
    text = line['translation'] or line['text']
    pages = caption_pages(text, project['dialogueStyle']['maxChars']) or [text]
    length = max(.1, line.get('audioDuration', line['duration'] - line['postGap']))
    time = 0.
    result = []
    for page in pages:
        end = time + length * len(page) / max(1, sum(map(len, pages)))
        result.append({'text': page, 'start': round(time, 3), 'end': round(end, 3)})
        time = end
    return result


def delivery(line, scene, project):
    from emotion_tags import FAMILIES, _sentence_family
    from speech_text import spoken_body
    body = spoken_body(line['text'], 'break', readings=False)
    pieces = [s for s in re.split(r'(?<=[。！？!?])(?=[^」』！？!?])', body) if s]
    families = [_sentence_family(s, line, scene, project)[0] for s in pieces]
    first = families[0] if families else 'neutral'
    mood, style = {
        'relieved': ('happy', 'relaxed'), 'shy': ('shy', 'embarrassed'),
        'teasing': ('happy', 'sarcastic'), 'pleading': ('sad', 'worried'),
        'whisper': ('thinking', 'whispering'), 'worried': ('thinking', 'worried'),
        'crying': ('sad', 'crying'), 'neutral': ('calm', 'calm'),
    }.get(first, (first, first))
    result = {'emotion': mood, 'voiceStyle': style}
    if len(set(families)) > 1 and not line.get('voiceStyleManual'):
        previous, count, annotated = None, 0, []
        for piece, family in zip(pieces, families):
            if family != previous and count < 2:
                annotated.append('['+FAMILIES[family]['tags'][0]+']')
                count += 1
            annotated.append(piece)
            previous = family
        result['fishText'] = ''.join(annotated)
    return result


def wardrobe_context(hint):
    for kind, pattern in [('school',r'学校|学生时代|学生時代|(?:放学后|放課後)(?!\s*(?:クライマックス|climax|高潮))|校服|教室|制服'),
                          ('stage',r'演出服|后台|後台|舞台袖|ステージ|ライブ|(?<![a-z])live(?![a-z])|登台|上台演出|演出'),
                          ('home','居家|卧室|寝室|深夜|睡衣|パジャマ|自宅'),
                          ('office','事务所|事務所|办公室|办公区')]:
        if re.search(pattern,hint,re.I):
            return kind
    return None


def wardrobe_for(character, options, office, context):
    """Use identifiable local costumes, then the character's standard day outfit."""
    choices = {o['id']:o for o in options if o['idolId']==character['idolId'] and o['available']}
    suffix = f"{character['idolId']:03}0010"
    normal = office.get(character['id'],{}).get('office') or character['defaultOutfit']
    # The office shortlist labels Natsuha's broad-brimmed hat as everyday.
    # Her Idol Road thumbnail has the standard uncovered head and red jacket.
    if character['id']=='natsuha' and 'stand/194'+suffix in choices:
        normal = 'stand/194'+suffix
    if normal not in choices:
        normal = character['defaultOutfit']
    candidates = []
    if context == 'school':
        if character['id'] in ('mano','hiori','meguru','mamimi','sakuya'):
            candidates.append('stand/194'+suffix)
        candidates += sorted(k for k,o in choices.items() if o['category']=='stand'
                             and re.search('エモーショナルユニフォーム|スクール|制服',o['name']))
    elif context == 'stage':
        candidates = ['stand_costume/193'+suffix,'stand_costume/194'+suffix]
        candidates += sorted(k for k,o in choices.items() if o['category']=='stand_costume')
    elif context == 'home':
        candidates = sorted(k for k,o in choices.items() if o['category']=='stand'
                            and re.search('パジャマ|プライベートドレスダウン|ルームウェア',o['name']))
    return next((k for k in candidates if k in choices),normal)


def actor_snapshot(roles, chars, framing, scene, ensemble):
    positions = {0: [], 1: [.5], 2: [.28, .72], 3: [.19, .5, .81]}
    roles = sorted(roles, key=lambda role: role != 'producer')
    xs = positions.get(len(roles)) or [round(.1+i*.8/(len(roles)-1), 3) for i in range(len(roles))]
    return [dict(character=r, x=x, y=.06, scale=1.72 if r=='producer' and not ensemble else 1,
                 framing='waist' if r=='producer' and not ensemble else framing,
                 **({'outfit': scene.get('wardrobe',{}).get(r,chars[r]['defaultOutfit'])}
                    if r in chars and r not in ('producer','president') else {'type':'silhouette','silhouette':True}))
            for r, x in zip(roles, xs)]


def speaker_shots_enabled(project):
    return (project.get('stylePreset') == 'narcissuu' and project.get('format') == 'story'
            and project.get('stage', {}).get('shotMode') == 'speaker')


def _is_silhouette_role(role, chars):
    return role in ('producer', 'president') or (role != 'narrator' and role not in chars)


def _dual_silhouette_runs(lines, chars):
    """Find contiguous dialogue runs dominated by exactly two silhouette speakers."""
    runs = []
    start = None
    roles = set()

    def flush(end):
        if start is not None and len(roles) == 2 and end - start >= 4:
            runs.append((start, end, sorted(roles, key=lambda r: r != 'producer')))

    for i, line in enumerate(lines):
        speaker = line['speaker']
        if speaker == 'narrator':
            continue
        if _is_silhouette_role(speaker, chars):
            if start is None:
                start = i
                roles = {speaker}
            elif speaker in roles or len(roles) < 2:
                roles.add(speaker)
            else:
                flush(i)
                start = i
                roles = {speaker}
        else:
            flush(i)
            start = None
            roles = set()
    flush(len(lines))
    return runs


def _monologue_hold_targets(lines, chars):
    """Identify silhouette observation monologues that should hold the previous on-screen subject."""
    targets = {}
    observed_subject = None
    hold_run = 0
    sil_reply_gap = 0
    for i, line in enumerate(lines):
        speaker = line.get('speaker')
        if not speaker or speaker == 'narrator':
            continue
        if not _is_silhouette_role(speaker, chars):
            observed_subject = speaker
            hold_run = 0
            sil_reply_gap = 0
            continue
        if line.get('monologue') and not line.get('skipTts'):
            combined = f"{line.get('text', '')} {line.get('translation', '')}"
            if BRIDGE_MONOLOGUE_EXIT.search(combined):
                observed_subject = None
                hold_run = 0
                continue
            if observed_subject is not None and hold_run < 4:
                targets[i] = [observed_subject]
                hold_run += 1
        else:
            hold_run = 0
            if observed_subject is not None and sil_reply_gap == 0:
                sil_reply_gap = 1
            else:
                observed_subject = None
                sil_reply_gap = 0
    return targets


def _group_coverage_targets(lines, chars, max_actors):
    """Identify collective-reference dialogue beats that call for a multi-idol knees group shot."""
    if max_actors < 3:
        return {}
    limit = min(max_actors, 6)
    present = []
    targets = {}
    for i, line in enumerate(lines):
        speaker = line.get('speaker')
        non_sil = bool(speaker and speaker != 'narrator' and not _is_silhouette_role(speaker, chars))
        if non_sil and speaker not in present:
            present.append(speaker)
        if not non_sil or line.get('monologue') or line.get('skipTts') or len(present) < 3:
            continue
        combined = f"{line.get('text', '')} {line.get('translation', '')}"
        if not GROUP_REFERENCE.search(combined) or GROUP_NOT_YET_READY.search(combined):
            continue
        group = list(present[-limit:])
        if speaker not in group:
            group = [speaker, *group[-(limit - 1):]]
        targets[i] = group
        if i + 1 < len(lines):
            nxt = lines[i + 1]
            nxt_spk = nxt.get('speaker')
            nxt_text = f"{nxt.get('text', '')} {nxt.get('translation', '')}"
            if (nxt_spk in present and nxt_spk != speaker
                    and not nxt.get('monologue') and not nxt.get('skipTts')
                    and GROUP_FOLLOWUP_REACTION.search(nxt_text)):
                targets[i + 1] = list(group)
    return targets


def story_casts(project, scene, chars):
    """Allocate group coverage within openings and short exchanges.

    F7 规范：双剪影长段对话按 N2a 比例（约 71% 单人 / 17% 双人）穿插单人与双人构图，
    避免长时间纯黑单剪影原位互切；没有 Spine 的剪影句不硬加任何动作。
    F11 规范：剧情篇剪影观察独白保持前一位在场对象镜头（不机械切回 P 剪影）；
    群体指代词触发多人 knees 群像（均带开关）。
    """
    lines = scene['lines']
    speakers = [line['speaker'] for line in lines]
    casts = [[speaker] if speaker != 'narrator' else [] for speaker in speakers]
    stage = project.get('stage', {})
    eligible = []
    eligible_indices = set()
    for i, line in enumerate(lines):
        if not casts[i] or line.get('skipTts') or line.get('monologue'):
            continue
        nearby = speakers[max(0, i - 2):i + 3]
        changes = sum(a != b for a, b in zip(nearby, nearby[1:]))
        if i < 2 or changes >= 2:
            roles = list(dict.fromkeys([speakers[i], *nearby]))
            eligible.append((i, [r for r in roles if r != 'narrator']))
            eligible_indices.add(i)

    interleave_sil = stage.get('interleaveSilhouetteTwoShot', True)
    sil_runs = _dual_silhouette_runs(lines, chars) if interleave_sil else []
    if sil_runs:
        for lo, hi, pair in sil_runs:
            for i in range(lo, hi):
                line = lines[i]
                if i in eligible_indices or not casts[i] or line.get('skipTts') or line.get('monologue'):
                    continue
                if speakers[i] in pair:
                    partner = next(r for r in pair if r != speakers[i])
                    eligible.append((i, [speakers[i], partner]))
                    eligible_indices.add(i)
        eligible.sort(key=lambda item: item[0])

    for size, share in ((3, .079), (2, .169)):
        quota = round(len(lines) * share)
        if size > stage['maxActors'] or not quota:
            continue
        options = [(i, roles) for i, roles in eligible if len(roles) >= size and len(casts[i]) == 1]
        for j in range(quota):
            if not options:
                break
            target = j * len(lines) / quota
            if size == 2 and interleave_sil:
                # 优先与已选双人构图间隔 ≥2 句，避免连续双人扎堆、形成单/双人自然交替
                spaced = [item for item in options
                          if all(abs(item[0] - k) >= 2 for k in range(len(casts)) if len(casts[k]) == 2)]
                pool = spaced or options
                index, roles = min(pool, key=lambda item: (abs(item[0] - target), item[0]))
            else:
                index, roles = min(options, key=lambda item: (abs(item[0] - target), item[0]))
            options.remove((index, roles))
            casts[index] = roles[:size]

    # 对双剪影长段对话补充检查：确保每个 ≥4 句的双剪影段内按 N2a 比例穿插双人构图（约 17%–20% 双人 / ~71%+ 单人）
    if interleave_sil and stage['maxActors'] >= 2:
        for lo, hi, pair in sil_runs:
            seg_len = hi - lo
            # 在无 3 人出场的纯双剪影段，双人占单+双的 17/(71+17) ≈ 19.3%
            min_two = max(1, round(seg_len * (0.169 / (0.71 + 0.169))))
            existing = [i for i in range(lo, hi) if len(casts[i]) >= 2]
            if len(existing) >= min_two:
                continue
            need = min_two - len(existing)
            candidates = [i for i in range(lo, hi)
                          if len(casts[i]) == 1 and speakers[i] in pair
                          and not lines[i].get('skipTts') and not lines[i].get('monologue')]
            for k in range(need):
                if not candidates:
                    break
                target = lo + (k + 0.5) * seg_len / need
                spaced = [i for i in candidates
                          if all(abs(i - prev) >= 2 for prev in existing)]
                pool = spaced or candidates
                # 优先选在换人接话处（或开场句）切入双人构图
                index = min(pool, key=lambda i: (
                    0 if (i == lo or (i > lo and speakers[i] != speakers[i - 1])) else 1,
                    abs(i - target),
                    i,
                ))
                candidates.remove(index)
                existing.append(index)
                partner = next(r for r in pair if r != speakers[index])
                casts[index] = [speakers[index], partner]

    # F11：剪影观察独白保持前一位在场非剪影对象的镜头（带开关 monologueHoldShot）
    if project.get('format') == 'story' and stage.get('monologueHoldShot', True):
        for idx, roles in _monologue_hold_targets(lines, chars).items():
            casts[idx] = roles

    # F11：群体指代词触发多人 knees 群像（带开关 groupCoverage）
    if project.get('format') == 'story' and stage.get('groupCoverage', True):
        for idx, roles in _group_coverage_targets(lines, chars, stage.get('maxActors', 6)).items():
            casts[idx] = roles

    return [actor_snapshot(roles, chars,
                           'knees' if len(roles) >= 3 else stage['defaultFraming'],
                           scene, False) for roles in casts]


def speaker_shots(project, scene, chars, starts):
    shots = []
    previous = None
    for i, (line, cast) in enumerate(zip(scene['lines'], story_casts(project, scene, chars))):
        authored = line.get('shot') or next((shot for shot in reversed(scene.get('shotPlan', []))
                    if shot.get('lineId') == line['id'] or shot.get('lineIndex') == i
                    or ('start' in shot and shot['start'] <= starts[i] < shot.get('end', float('inf')))), {})
        cast = authored.get('activeCast', authored.get('cast', scene.get('cast', cast)))
        defaults(line, {'activeCast': cast})
        if line.get('producerAccessory'):
            for actor in line['activeCast']:
                if actor['character'] == 'producer':
                    actor.setdefault('accessories', [{'kind': line['producerAccessory'], 'anchor': 'eyes'}])
        signature = (line['speaker'], line['activeCast'])
        if signature != previous:
            shots.append(dict(lineId=line['id'], lineIndex=i, at=round(starts[i], 3),
                              type='hard_cut', cast=line['activeCast']))
        previous = signature
    return shots


def stage_scene(project, scene, chars):
    """Pick real shot boundaries and caption-relative gestures on the current timing."""
    lines = scene['lines']
    starts, at = [], 0.
    for line in lines:
        at += line.get('preGap', 0)
        starts.append(at)
        at += line['duration']
    ensemble = project['format'] == 'ensemble28'
    plugin = project['performancePlugin']
    if plugin.get('retimeV2') and project['dialogueStyle'].get('mode') != 'original':
        from narcissuu_motion_v2 import retime_captions
        retime_captions(project, scene)
    if scene.get('titleLine'):
        defaults(scene, {'cast': [], 'shotPlan': [], 'actionPlan': []})
        return
    shots = (speaker_shots(project, scene, chars, starts) if speaker_shots_enabled(project)
             else legacy_shots(project, scene, chars, starts, at, ensemble))
    defaults(scene, {'cast':lines[0]['activeCast'],'shotPlan':shots})
    if speaker_shots_enabled(project) or plugin.get('retimeV2'):
        from narcissuu_motion_v2 import plan_actions
    else:
        from narcissuu_motion import plan_actions
    if 'actionPlan' not in scene:
        defaults(scene, {'actionPlan':plan_actions(project,scene,starts,at)})
    for line in lines:
        defaults(line,{'actingCues':[]})
        if not ensemble:
            changes = [{'actor':line['speaker'],'offset':round(line['duration']*.5,3),'kind':'expression'}
                       ] if line['duration']-line['postGap']>4.5 else []
            changes.extend({'actor':a['character'],'offset':plugin['listenerReactionDelaySec'],'kind':'listener'}
                           for a in line['activeCast'] if a['character']!=line['speaker'])
            defaults(line,{'reactionPlan':changes})


def legacy_shots(project, scene, chars, starts, at, ensemble):
    lines = scene['lines']
    rate = project['stage']['intraSceneCutTargetPerMin']
    count = min(len(lines)-1, round(at * rate / 60))
    cut_indices = [0]
    for n in range(1, count+1):
        ideal = at*n/(count+1)
        lo, hi = cut_indices[-1]+1, len(lines)-(count-n)-1
        near = range(lo, hi+1)
        index = min(near, key=lambda i: abs(starts[i]-ideal) +
                    (3 if lines[i]['speaker'] == lines[i-1]['speaker'] else 0))
        cut_indices.append(index)
    shots = []
    for n, start in enumerate(cut_indices):
        end = cut_indices[n+1] if n+1 < len(cut_indices) else len(lines)
        speaker = lines[start]['speaker']
        # In a reverse shot the listener can stay on camera through an offscreen reply.
        nearby = lines[start:end+3] + list(reversed(lines[:start]))
        roles = list(dict.fromkeys([speaker]+[r['speaker'] for r in nearby]))
        roles = [r for r in roles if r != 'narrator']
        size = 1 if ensemble else (1,1,2,1,1,3,1,2,1,4,1,1,1,1)[n%14]
        roles = roles[:min(project['stage']['maxActors'],size)]
        framing = 'knees' if len(roles)>=3 or (not ensemble and n%10==7) else 'chest' if not ensemble and n%10==4 else project['stage']['defaultFraming']
        cast = scene.get('cast', actor_snapshot(roles, chars, framing,scene,ensemble))
        if 'cast' not in scene and shots and cast == shots[-1]['cast'] and not ensemble:
            other = next((r['speaker'] for r in nearby if r['speaker'] not in {*roles,'narrator'}),None)
            if other:
                cast = actor_snapshot([other], chars, framing,scene,ensemble)
            else:
                cast = actor_snapshot(roles, chars, 'chest' if framing == 'waist' else 'waist',scene,ensemble)
        for idx in range(start,end):
            line = lines[idx]
            authored = line.get('shot') or next((s for s in reversed(scene.get('shotPlan', []))
                        if s.get('lineId') == line['id'] or s.get('lineIndex') == idx
                        or ('start' in s and s['start'] <= starts[idx] < s.get('end', float('inf')))), {})
            defaults(line, {'activeCast':authored.get('activeCast', authored.get('cast', cast))})
            if line.get('producerAccessory'):
                for actor in line['activeCast']:
                    if actor['character']=='producer':
                        actor.setdefault('accessories',[{'kind':line['producerAccessory'],'anchor':'eyes'}])
        shots.append({'lineId':lines[start]['id'], 'at':round(starts[start],3),'type':'hard_cut','cast':lines[start]['activeCast']})
    return shots


def _existing_media_url(url):
    if not isinstance(url, str) or not url.startswith('/') or url.startswith('//'):
        return False
    try:
        return asset_path(url).is_file()
    except (OSError, ValueError):
        return False


def resolve_title_cover(project, scene, backgrounds=None):
    """Locate an existing cover asset for a story title scene without generating new images."""
    backgrounds = library_index()[0] if backgrounds is None else backgrounds
    cover = project.get('cover')
    if isinstance(cover, str) and _existing_media_url(cover):
        return cover, 'project.cover'
    if isinstance(cover, dict):
        url = cover.get('url')
        if _existing_media_url(url):
            return url, 'project.cover'
        image_name = cover.get('image')
        if isinstance(image_name, str) and image_name.strip():
            path = ROOT / 'outputs' / image_name
            if path.is_file():
                return media_url('outputs', path.name), 'project.cover.outputs'

    bg_by_id = {b.get('id'): b for b in backgrounds if b.get('id')}
    gen_bg = scene.get('generatedBackground')
    if isinstance(gen_bg, dict):
        candidate = scene.get('background') or (bg_by_id.get(gen_bg.get('assetId')) or {}).get('url')
        if _existing_media_url(candidate):
            return candidate, 'scene.generatedBackground'

    scene_bg = scene.get('background')
    bg_name = str(scene.get('backgroundName') or '')
    if (isinstance(scene_bg, str) and bg_name != DEFAULT_OFFICE_BG_NAME
            and (scene_bg.startswith('/media/library/shared/')
                 or scene_bg.startswith('/media/outputs/')
                 or COVER_BG_HINT.search(bg_name))
            and _existing_media_url(scene_bg)):
        return scene_bg, 'scene.background'

    pid = str(project.get('id') or '').strip()
    if pid:
        for ext in COVER_SUFFIXES:
            out_path = ROOT / 'outputs' / f'{pid}-cover{ext}'
            if out_path.is_file():
                return media_url('outputs', out_path.name), 'outputs.cover'
        shared_dir = LIBRARY / 'shared' / pid
        if shared_dir.is_dir():
            for pattern in ('cover*final*', 'cover*'):
                matches = sorted(p for p in shared_dir.glob(pattern)
                                 if p.is_file() and p.suffix.lower() in COVER_SUFFIXES)
                if matches:
                    return media_url('library', 'shared', pid, matches[0].name), 'shared.cover'
        pid_cf = pid.casefold()
        for bg in backgrounds:
            if bg.get('assetKind') != 'cg':
                continue
            label = f"{bg.get('id', '')} {bg.get('name', '')}"
            if pid_cf in label.casefold() and COVER_BG_HINT.search(label) and _existing_media_url(bg.get('url')):
                return bg['url'], 'library.cover'

    return None, 'no-existing-cover-asset'


def attach_title_cover(project, scene, backgrounds=None, *, force=False):
    """Attach N2a opening cover card to scene.cg when an existing cover asset is available."""
    if project.get('format') != 'story' or not scene.get('titleLine'):
        return {'status': 'not-applicable', 'attached': False, 'reason': 'not-story-title-scene'}
    if not project.get('opening', {}).get('coverCg', True):
        return {'status': 'disabled', 'attached': False, 'reason': 'opening.coverCg=false'}
    if not force and scene.get('cg'):
        existing = scene['cg'].get('url') if isinstance(scene['cg'], dict) else scene['cg']
        return {'status': 'kept', 'attached': False, 'url': existing, 'reason': 'existing-scene-cg'}
    url, source_kind = resolve_title_cover(project, scene, backgrounds)
    if not url:
        LOGGER.info('片头封面跳过（%s/%s）：未找到已有封面素材（%s）',
                    project.get('id'), scene.get('id'), source_kind)
        return {'status': 'skipped', 'attached': False, 'reason': source_kind}
    lines = scene.get('lines') or []
    title_text = project.get('title') or (
        (lines[0].get('translation') or lines[0].get('text') or '') if lines else '')
    cover_cg = {
        'url': url,
        'hideCast': True,
        'kind': 'cover',
        'titleBanner': True,
        'title': title_text,
        'source': source_kind,
    }
    if force:
        scene['cg'] = cover_cg
        scene.setdefault('fieldSources', {})['cg'] = SOURCE
    else:
        defaults(scene, {'cg': cover_cg})
    return {'status': 'attached', 'attached': True, 'url': url, 'source': source_kind}


def _resolve_explicit_line_closeup(project, line, backgrounds):
    """Attach line.cg only when the script explicitly declared a document/prop closeup."""
    if not project.get('stage', {}).get('documentCloseupCg', True):
        return
    if line.get('cg'):
        return
    spec = line.get('propCloseup')
    if not isinstance(spec, dict):
        return
    asset_id = spec.get('assetId')
    url = None
    if isinstance(asset_id, str) and asset_id:
        match = next((b for b in backgrounds if b.get('id') == asset_id), None)
        if match and _existing_media_url(match.get('url')):
            url = match['url']
    elif isinstance(spec.get('url'), str) and _existing_media_url(spec['url']):
        url = spec['url']
    if not url:
        LOGGER.info('道具特写跳过（%s/%s）：未找到本地素材 %r',
                    project.get('id'), line.get('id'), asset_id or spec.get('url'))
        return
    cg = {
        'url': url,
        'hideCast': bool(spec.get('hideCast', True)),
        'kind': spec.get('kind') or 'document_closeup',
    }
    if asset_id:
        cg['assetId'] = asset_id
    if spec.get('reason'):
        cg['reason'] = spec['reason']
    defaults(line, {'cg': cg})


def replan_narcissuu(project, indexes):
    from narcissuu_motion import finalize_actions
    raise RuntimeError("这个预设的本机配音模块不随仓库发布，请用默认预设")

    for index in indexes:
        retime_scene(project, project['scenes'][index], finalize=False)
    finalize_actions(project, indexes)


def _rebuild_scene_shots(scene):
    starts, at = [], 0.
    for line in scene.get('lines', ()):
        at += max(0., float(line.get('preGap', 0) or 0))
        starts.append(at)
        at += float(line.get('duration', 3) or 3)
    shots = []
    previous = None
    for idx, line in enumerate(scene.get('lines', ())):
        cast = line.get('activeCast', [])
        signature = (line.get('speaker'), cast)
        if signature != previous:
            shots.append(dict(lineId=line['id'], lineIndex=idx, at=round(starts[idx], 3),
                              type='hard_cut', cast=deepcopy(cast)))
        previous = signature
    return shots


def reapply_story_f11(
    project,
    *,
    cover_cg=True,
    monologue_hold=True,
    group_shots=True,
    refresh_se=True,
    shift_bridge_monologue=False,
    cast_mode='monologue_and_group',
    sounds=None,
    backgrounds=None,
    se_max_per_minute=None,
):
    """Apply F11 story-format rules to a deep copy of an existing project without mutating input.

    说明：`compile_project()` / `stage_scene()` 中 `defaults()` 不会覆盖已有工程里的字段
    （如已写入的 `scene.cast`、`scene.shotPlan`、`line.activeCast` 或空 `scene.cg`）。
    本函数面向已有工程 JSON（如建下一轮盲测工程时由 Claude 调用）：
    - 仅对 `format == 'story'` 生效；对 `ensemble28` 原样返回零改动；
    - 严守语音、台词、服装与 `producerAccessory`（如眼镜）不动；
    - 返回 `(updated_project, report)`，不写磁盘。
    """
    import mixing
    from core import scene_times, timeline
    from narcissuu_se import plan_se

    updated = deepcopy(project)
    fmt = updated.get('format')
    if backgrounds is None:
        backgrounds = library_index()[0]

    def _se_snapshot(proj):
        norm = {
            **proj,
            'scenes': [
                dict(s, transition={'type': s['transition']}) if isinstance(s.get('transition'), str) else s
                for s in proj.get('scenes', ())
            ],
        }
        entries, _ = timeline(norm)
        spans = scene_times(norm)
        by_scene = {}
        for ent in entries:
            by_scene.setdefault(ent['scene'], []).append(ent)
        rows = []
        for idx, sc in enumerate(norm.get('scenes', ())):
            if idx >= len(spans):
                continue
            sp = spans[idx]
            for ev in mixing.effect_events(sc, by_scene.get(idx, []), sp['start'], sp['end']):
                rows.append({
                    'sceneId': sc.get('id'),
                    'lineId': ev.get('lineId'),
                    'time': round(float(ev['time']), 3),
                    'category': ev.get('category'),
                    'anchor': ev.get('anchor', 'line-start'),
                    'offset': ev.get('offset', 0),
                    'soundId': ev.get('soundId'),
                    'url': ev.get('url'),
                    'reason': ev.get('reason'),
                })
        return rows

    report = {
        'projectId': updated.get('id'),
        'format': fmt,
        'applied': False,
        'cover': {'status': 'not-applicable', 'attached': False},
        'bridgeShift': None,
        'castChanges': [],
        'seBefore': _se_snapshot(updated),
        'seAfter': [],
    }
    if fmt != 'story':
        report['seAfter'] = deepcopy(report['seBefore'])
        return updated, report

    report['applied'] = True
    chars = {c['id']: c for c in characters()}

    # 1) 可选：将无标题切分遗留在前场末尾的剪影过渡独白前移至后场开头（保留原 lineId）
    if shift_bridge_monologue:
        scenes = updated.get('scenes', [])
        shifted = []
        for idx in range(len(scenes) - 1):
            prev_sc, next_sc = scenes[idx], scenes[idx + 1]
            if prev_sc.get('titleLine') or next_sc.get('titleLine'):
                continue
            prev_lines, next_lines = prev_sc.get('lines', []), next_sc.get('lines', [])
            if len(prev_lines) < 25 or not next_lines:
                continue
            first_next = next_lines[0]
            first_text = f"{first_next.get('text', '')} {first_next.get('translation', '')}"
            prev_speakers = {l.get('speaker') for l in prev_lines}
            if (first_next.get('speaker') in prev_speakers
                    or not re.search('早上好|早安|こんにちは|おはよう', first_text)):
                continue
            moved = []
            while (len(prev_lines) > 1 and len(moved) < 2
                   and _is_silhouette_role(prev_lines[-1].get('speaker'), chars)
                   and prev_lines[-1].get('monologue')):
                moved.insert(0, prev_lines.pop())
            if moved:
                moved_ids = {l['id'] for l in moved}
                next_lines[:0] = moved
                for cue_key in ('musicCues', 'musicDrops', 'soundCues'):
                    if prev_sc.get(cue_key):
                        stay, migrate = [], []
                        for item in prev_sc[cue_key]:
                            (migrate if item.get('lineId') in moved_ids else stay).append(item)
                        if migrate:
                            prev_sc[cue_key] = stay
                            next_sc.setdefault(cue_key, [])[:0] = migrate
                shifted.append({
                    'fromScene': prev_sc['id'],
                    'toScene': next_sc['id'],
                    'lineIds': [l['id'] for l in moved],
                })
        report['bridgeShift'] = shifted or None

    # 2) 片头封面挂载（不新生图，无素材跳过并记录）
    if cover_cg:
        updated.setdefault('opening', {})['coverCg'] = True
        title_scenes = [sc for sc in updated.get('scenes', ()) if sc.get('titleLine')]
        if title_scenes:
            report['cover'] = attach_title_cover(updated, title_scenes[0], backgrounds)
        else:
            report['cover'] = {'status': 'skipped', 'attached': False, 'reason': 'no-title-scene'}

    # 3) 剪影观察独白留镜 & 群体指代多人 knees 群像
    if monologue_hold or group_shots:
        stage = updated.setdefault('stage', {})
        stage['monologueHoldShot'] = bool(monologue_hold)
        stage['groupCoverage'] = bool(group_shots)
        max_actors = int(stage.get('maxActors', 6) or 6)
        default_framing = stage.get('defaultFraming', 'waist')
        listener_delay = updated.get('performancePlugin', {}).get('listenerReactionDelaySec', 0.35)

        for sc in updated.get('scenes', ()):
            if sc.get('titleLine') or not sc.get('lines'):
                continue
            lines = sc['lines']
            actor_pool = {}
            for member in sc.get('cast', ()):
                actor_pool[member.get('character', member.get('idol'))] = deepcopy(member)
            for line in lines:
                for member in line.get('activeCast', ()):
                    actor_pool[member.get('character', member.get('idol'))] = deepcopy(member)

            hold_map = _monologue_hold_targets(lines, chars) if monologue_hold else {}
            group_map = _group_coverage_targets(lines, chars, max_actors) if group_shots else {}

            def _build_cast(roles, line):
                framing = 'knees' if len(roles) >= 3 else default_framing
                snap = actor_snapshot(roles, chars, framing, sc, False)
                for actor in snap:
                    prev_actor = actor_pool.get(actor['character'], {})
                    if 'outfit' in prev_actor and not actor.get('silhouette'):
                        actor['outfit'] = prev_actor['outfit']
                    for k, v in prev_actor.items():
                        if k not in actor and k not in ('hidden', 'idol'):
                            actor[k] = deepcopy(v)
                    if line.get('producerAccessory') and actor['character'] == 'producer':
                        props = [p for p in actor.get('accessories', ()) if p.get('anchor') != 'eyes']
                        props.append({'kind': line['producerAccessory'], 'anchor': 'eyes'})
                        actor['accessories'] = props
                return snap

            scene_changed = False
            if cast_mode == 'full_story_casts':
                full_casts = story_casts(updated, sc, chars)
                for idx, (line, new_cast) in enumerate(zip(lines, full_casts)):
                    roles = [a['character'] for a in new_cast]
                    new_cast = _build_cast(roles, line)
                    old_cast = line.get('activeCast', [])
                    old_roles = [a.get('character') for a in old_cast]
                    if old_roles != roles or [a.get('framing') for a in old_cast] != [a.get('framing') for a in new_cast]:
                        rule = 'group_knees' if idx in group_map else ('monologue_hold' if idx in hold_map else 'story_casts')
                        report['castChanges'].append({
                            'sceneId': sc['id'],
                            'lineId': line['id'],
                            'speaker': line.get('speaker'),
                            'monologue': bool(line.get('monologue')),
                            'rule': rule,
                            'before': old_roles,
                            'after': roles,
                            'framing': new_cast[0]['framing'] if new_cast else None,
                        })
                        line['activeCast'] = new_cast
                        line.setdefault('fieldSources', {})['activeCast'] = SOURCE
                        if isinstance(line.get('shot'), dict):
                            line['shot'] = {**line['shot'], 'cast': deepcopy(new_cast)}
                        scene_changed = True
            else:
                for idx, line in enumerate(lines):
                    if idx in group_map:
                        roles, rule = group_map[idx], 'group_knees'
                    elif idx in hold_map:
                        roles, rule = hold_map[idx], 'monologue_hold'
                    else:
                        continue
                    new_cast = _build_cast(roles, line)
                    old_cast = line.get('activeCast', [])
                    old_roles = [a.get('character') for a in old_cast]
                    if old_roles != roles or [a.get('framing') for a in old_cast] != [a.get('framing') for a in new_cast]:
                        report['castChanges'].append({
                            'sceneId': sc['id'],
                            'lineId': line['id'],
                            'speaker': line.get('speaker'),
                            'monologue': bool(line.get('monologue')),
                            'rule': rule,
                            'before': old_roles,
                            'after': roles,
                            'framing': new_cast[0]['framing'] if new_cast else None,
                        })
                        line['activeCast'] = new_cast
                        line.setdefault('fieldSources', {})['activeCast'] = SOURCE
                        if isinstance(line.get('shot'), dict):
                            line['shot'] = {**line['shot'], 'cast': deepcopy(new_cast)}
                        if listener_delay is not None:
                            changes = [{'actor': line['speaker'], 'offset': round(line['duration'] * .5, 3), 'kind': 'expression'}
                                       ] if line.get('duration', 0) - line.get('postGap', 0) > 4.5 else []
                            changes.extend({'actor': a['character'], 'offset': listener_delay, 'kind': 'listener'}
                                           for a in new_cast if a['character'] != line.get('speaker'))
                            line['reactionPlan'] = changes
                            line.setdefault('fieldSources', {})['reactionPlan'] = SOURCE
                        scene_changed = True

            if scene_changed or shift_bridge_monologue:
                sc['cast'] = deepcopy(lines[0].get('activeCast', []))
                sc['shotPlan'] = _rebuild_scene_shots(sc)
                sc.setdefault('fieldSources', {})['cast'] = SOURCE
                sc['fieldSources']['shotPlan'] = SOURCE

    # 4) SE 刷新（沿用新锚点、标题气泡音、1.8 上限与收紧 ENTRY_MORNING）
    if refresh_se:
        se_kwargs = {'sounds': sounds}
        if se_max_per_minute is not None:
            se_kwargs['max_per_minute'] = se_max_per_minute
        se_plan = plan_se(updated, **se_kwargs)
        for sc, row in zip(updated.get('scenes', ()), se_plan):
            sc['soundCues'] = row['soundCues']
            sc.setdefault('fieldSources', {})['soundCues'] = SOURCE

    validate_project(updated)
    report['seAfter'] = _se_snapshot(updated)
    return updated, report


def compile_project(text, identity, *, format=None, blind=False, overrides=None):
    from fish_segments import kana_mora
    from speech_readings import normalize_reading
    from bgm_plan import direct_narcissuu
    parsed = parse_source(text)
    project = deepcopy(overrides or {})
    fmt = project.get('format') or format or header(text,'format') or detect_format(parsed)
    spec = read_json(ROOT.parent / 'assets/presets/narcissuu.json')
    if fmt not in spec['formats']:
        raise ValueError('format 必须是 ensemble28 或 story')
    values = overlay(spec['common'],spec['formats'][fmt])
    scene_values, line_values = values.pop('scene'), values.pop('line')
    project.update(id=identity, title=project.get('title') or parsed['title'] or identity)
    if format or header(text,'format'):
        project.setdefault('format',fmt)
    defaults(project, values)
    defaults(project, {'mixSettings':dict(project['audio'],stylePreset='narcissuu')})
    if blind:
        project['blind'] = True
        if project['fieldSources'].get('audio.ed.mode') == SOURCE:
            project['audio']['ed']['mode'] = 'none'
            if project['fieldSources'].get('mixSettings.ed.mode') == SOURCE:
                project['mixSettings']['ed']['mode'] = 'none'
    ensemble = fmt == 'ensemble28'
    chars = {c['id']:c for c in characters()}
    costume_options = outfits()
    office = read_json(LIBRARY/'outfit_context.json',{})
    theme = wardrobe_context(parsed['title'] or '') or (wardrobe_context(text) if ensemble else None)
    wearing = None
    backgrounds,sounds = library_index()
    saved_scenes = project.pop('scenes', [])
    project['scenes'] = []
    previous = None
    shift_bridge = project.get('stage', {}).get('shiftCutBeforeBridgeMonologue', True)
    for i,source in enumerate(blocks(parsed,ensemble,shift_bridge_monologue=shift_bridge)):
        scene = {'id':f's{i+1:03}', 'name':source['name']}
        apply_directions(scene,source['directives'],sounds,scene=True,style_preset='narcissuu')
        copy_state(scene,source.get('state',{}))
        if i<len(saved_scenes):
            overlay(scene,saved_scenes[i])
        saved_lines = scene.pop('lines',[])
        scene['lines'] = []
        title = bool(source.get('titleLine'))
        if title:
            project['title'] = source['records'][0]['zh'] if not (overrides or {}).get('title') else project['title']
            scene['titleLine'] = True
        location = scene.get('backgroundName') or source['description'] or ('片头' if title else '事務所（日中）')
        if not (scene.get('backgroundName') or source['description']) and not ensemble and not title and source['records'][0]['speaker']=='producer' and any(r['speaker']=='president' for r in source['records']):
            location='事務所　会議室(日中)'
        bg_name = '事務所（日中）' if title else location
        bg = next((b['url'] for b in backgrounds if b['name']==bg_name),None)
        if not bg and not title:
            bg=next((b['url'] for b in backgrounds if b['name']=='事務所（日中）'),'')
        spec_scene = deepcopy(scene_values)
        spec_scene.update(background=bg or '',backgroundName=bg_name,transition=transition(previous,location,ensemble,source['description']))
        if spec_scene['locationBadge'] and previous != location and not title:
            spec_scene['locationBadge']['text']=location
        else:
            spec_scene['locationBadge']=None
        defaults(scene,spec_scene)
        if not ensemble and title:
            attach_title_cover(project, scene, backgrounds)
        previous=location
        explicit_setting = (scene.get('backgroundName','') if
                            scene.get('fieldSources',{}).get('backgroundName') != SOURCE else '')
        context = wardrobe_context(' '.join((explicit_setting,source['description'],source['name']))) or theme
        if not context:
            context=wardrobe_context(' '.join(r['zh'] for r in source['records'])) or 'office'
        roles={r['speaker'] for r in source['records']} & chars.keys()
        defaults(scene,{'wardrobeContext':context, 'wardrobe':{
            r:wardrobe_for(chars[r],costume_options,office,context) for r in sorted(roles)
            if r not in ('producer','president')}})
        for j,rec in enumerate(source['records']):
            line=dict(id=f'{scene["id"]}-l{j+1:03}',speaker=rec['speaker'],text=rec['ja'],translation=rec['zh'])
            apply_directions(line,rec.get('directives',[]),sounds,style_preset='narcissuu')
            copy_state(line,rec.get('state',{}))
            if j<len(saved_lines):
                overlay(line,saved_lines[j])
            _resolve_explicit_line_closeup(project, line, backgrounds)
            if not ensemble and not title:
                if re.search('摘下眼镜|眼鏡を外|メガネを外',rec['zh']+rec['ja']):
                    wearing=None
                elif (re.search('眼镜|メガネ|眼鏡',text) and line['speaker']=='producer' and
                      re.search('先戴|戴上眼镜|眼鏡をかけ|かけてみます',rec['zh']+rec['ja'])):
                    wearing='glasses'
                if wearing:
                    defaults(line,{'producerAccessory':wearing})
            for field in ('musicCues','soundCues'):
                for cue in line.pop(field,[]):
                    scene.setdefault(field,[]).append(dict(cue,lineId=line['id']))
            silent = bool(SILENCE.fullmatch(line['text'].strip()))
            gaps = project['speechPhrasing']['postGapDefault']
            mono = not ensemble and (line.get('monologue') or any(
                re.fullmatch(r'[（(].+[)）]', line[k].strip()) for k in ('text','translation')))
            defaults(line, delivery(line,scene,project))
            gap = gaps['ellipsis'] if line['text'].endswith('…') else gaps['qm'] if re.search('[?？!]$|！$',line['text']) else gaps['period']
            if silent:
                seconds = gaps['silentP' if ensemble else 'silentLine']
                defaults(line,{'silentLine':True,'skipTts':True,'reactionCue':{'at':.45,'face':'thinking','count':1}})
                gap=0
            else:
                seconds=max(.55,kana_mora(normalize_reading(line['text'],extended=True))/project['speechPhrasing']['targetMoraPerSec']) + .45*len(re.findall('……|——',line['text']))
            defaults(line,dict(line_values,voiceReverb=bool(mono),monologue=bool(mono),
                               postGap=1.5 if title else gap,voiceProvider='voicevox' if title else 'irodori'))
            if project['speechPhrasing'].get('irodoriMode') == 'whole' and line['voiceProvider'] == 'irodori' and not silent:
                defaults(line, {'irodoriInline': fmt})
            defaults(line,{'duration':round(seconds+line['postGap'],3)})
            defaults(line,{'captionCues':caption_timing(line,project)})
            scene['lines'].append(line)
        if ensemble:
            role=scene['lines'][0]['speaker']
            defaults(scene,{'unit':chars.get(role,{}).get('group',role)})
        stage_scene(project,scene,chars)
        project['scenes'].append(scene)
    from narcissuu_motion import finalize_actions
    finalize_actions(project)
    direct_narcissuu(project,sounds)
    return validate_project(project)
