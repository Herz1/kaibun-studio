"""Plan shots for compiled projects, independently of the stage renderer."""
from collections import Counter
from math import floor

from core import scene_times

REACTION_NOTE = '情绪句：说话人与听者同框'
SHOT_TYPES = ('single', 'two', 'group', 'ots', 'reaction', 'empty', 'insert')
MIN_SHOT = 1.2
EMPHASIS = dict(happy=1, laugh=2, joke=2, shy=2, surprised=3, shock=3)
COMEDY = {'laugh', 'joke', 'surprised', 'shock'}
# 工程 shotPolicy='calm'（2026-12-10，参考 N 佬近作）：稳定双人/群像为主，只在偶像情绪句或心声时切近景，不给制作人剪影单拍。
POLICY = {'mode': None}


def is_ensemble(project, preset=None):
    names = (preset, project.get('preset'), project.get('stylePreset'),
             (project.get('style') or {}).get('preset'), project.get('format'))
    if any(name in ('ensemble-28', 'ensemble28') for name in names):
        return True
    # Historical versions of the anthology predate the format field.
    return sum(str(s.get('id', '')).startswith('branch-')
               for s in project.get('scenes', ())) == 28


def _manual(data):
    shot = data.get('shot')
    return isinstance(shot, dict) and shot.get('auto') is not True


def _shot(kind, subjects, framing=None, *, note, **fields):
    shot = dict(type=kind, subjects=list(subjects))
    if framing:
        shot['framing'] = framing
    return dict(shot, move={'kind': 'static'}, auto=True, note=note, **fields)


def _empty(note):
    return {**_shot('empty', (), note=note), 'move': dict(kind='drift', amount=30, dur=2.0)}


def _setup(shot):
    return (shot.get('type'), shot.get('subjects', shot.get('cast')), shot.get('framing'),
            shot.get('fg'), shot.get('look'))


def _same_shot(previous, current):
    return _setup(previous) == _setup(current) and not current.get('cut')


def _hold(previous, note):
    shot = {**previous, 'auto': True, 'note': note}
    shot.pop('cut', None)
    shot.pop('move', None)
    return shot


def _duration(line):
    return float(line.get('duration', line.get('audioDuration', 3)))


def _zoom_target(value):
    if isinstance(value, dict):
        value = value.get('toZoom', value.get('zoom', value.get('preset')))
    if value in ('approach', 'near', 'burst_near'):
        return 1.28
    if value in ('closeup', 'face', 'burst_face', 'duilian'):
        return 1.55
    try:
        return float(value)
    except (TypeError, ValueError):
        return 1


def _camera_intent(line, can_burst):
    """Keep a zoom-free cue so replanning still sees the original request."""
    camera = line.get('camera')
    burst = line.get('burstZoom')
    burst_target = _zoom_target(burst if burst is not None else camera)
    explicit_burst = burst_target in (1.28, 1.55)
    if explicit_burst:
        if can_burst:
            if burst is None:
                line['burstZoom'] = burst_target
            return False, True
        line.pop('burstZoom', None)
    if isinstance(camera, str):
        parts = camera.replace('，', ' ').replace(',', ' ').split()
        if not set(parts) & {'zoom_in', '推近', '推进', '拉近'} and not explicit_burst:
            return False, False
        camera = next((dict(fromPanX=x, toPanX=-x) for key, x in
                       (('pan_left', 30), ('pan_right', -30)) if key in parts), {})
    elif isinstance(camera, dict):
        if not explicit_burst and camera.get('move') != 'push' and not (
                _zoom_target(camera) > _zoom_target(camera.get('fromZoom'))):
            return False, False
        camera = {k: v for k, v in camera.items()
                  if k not in ('fromZoom', 'toZoom', 'zoom', 'preset', 'instant', 'burst', 'to', 'dur')}
    elif explicit_burst:
        camera = {}
    else:
        return False, False
    line['camera'] = {**camera, 'move': 'push'}
    return True, False


def _visible(cast):
    # Stable ordering preserves the stage's left-right axis across reverse shots.
    ordered = sorted(cast, key=lambda member: float(member.get('x', .5)))
    roles = (member.get('character') or member.get('idol') for member in ordered if not member.get('hidden'))
    return tuple(dict.fromkeys(filter(None, roles)))


def _partner(line, cast, previous_speaker):
    speaker = line.get('speaker')
    listeners = [role for role in cast if role != speaker]
    for role in (line.get('addressee'), previous_speaker):
        if role in listeners:
            return role
    if speaker in cast and listeners:
        return min(listeners, key=lambda role: abs(cast.index(role) - cast.index(speaker)))
    return listeners[0] if listeners else None


def _look(cast, subject, partner):
    if partner in cast and partner != subject:
        return {'look': 'right' if cast.index(subject) < cast.index(partner) else 'left'}
    return {}


def _wide(cast, note):
    if len(cast) == 2:
        return _shot('two', cast, 'waist', note=note)
    return _shot('group', cast, 'waist' if len(cast) == 3 else 'knees', note=note)


def _cast_for_line(scene, line, hidden):
    cast = line.get('activeCast')
    if cast is not None:
        return _private(scene, line, _visible(cast))
    # Legacy snapshots above already account for their own visibility cues.
    cues = line.get('actorCues', ())
    if isinstance(cues, dict):
        cues = [cues]
    for cue in cues:
        role = cue.get('character') or cue.get('who')
        kind = cue.get('preset') or cue.get('do') or ''
        if kind in ('enter', 'fade_in', 'show') or kind.startswith('enter_') or cue.get('hidden') is False:
            hidden.discard(role)
        elif kind in ('exit', 'fade_out', 'hide') or kind.startswith('exit_') or cue.get('hidden') is True:
            hidden.add(role)
    visible = tuple(role for role in _visible(scene.get('cast', ())) if role not in hidden)
    return _private(scene, line, visible)


def _private(scene, line, cast):
    # privateCast（句级优先于场级）只把这一组人放进画面，镜头也只能取景这组人。
    allowed = line.get('privateCast', scene.get('privateCast'))
    if not allowed:
        return cast
    allowed = {member.get('character') if isinstance(member, dict) else member for member in allowed}
    return tuple(role for role in cast if role in allowed)


def _plan_scene(scene):
    opening = None
    has_pause = float(scene.get('backgroundPause') or 0) > 0
    if not _manual(scene):
        if has_pause:
            scene['shot'] = {**_empty('场首背景留白'), 'cut': 'hard'}
        elif (scene.get('shot') or {}).get('auto') is True:
            scene.pop('shot')
    if has_pause:
        opening = scene.get('shot')

    lines = scene['lines']
    previous, previous_cast, previous_speaker = opening or {}, None, None
    hidden = set()
    run = speaker_run = p_singles = idol_angles = groups = 0
    manual = {i: line['shot'] for i, line in enumerate(lines) if _manual(line)}
    manual_reactions = {i for i, shot in manual.items() if shot.get('type') == 'reaction'}
    manual_p_singles = sum(shot.get('type') == 'single' and shot.get('subjects') == ['producer']
                           for shot in manual.values())
    burst_used = any(_zoom_target(lines[i].get('burstZoom', lines[i].get('camera'))) in (1.28, 1.55)
                     or _zoom_target(shot.get('zoom')) in (1.28, 1.55) for i, shot in manual.items())
    last_reaction, last_wide = -6, -6
    group_target = max(1, floor(len(lines) * .10 + .5))
    candidates = []
    for index, line in enumerate(lines):
        speaker = line.get('speaker')
        cast = _cast_for_line(scene, line, hidden)
        if line.get('hideSpeakerModel'):
            cast = tuple(role for role in cast if role != speaker)
        speaker_run = speaker_run + 1 if speaker == previous_speaker else 1
        cast_changed = cast != previous_cast
        partner = _partner(line, cast, previous_speaker)
        emotion = line.get('emotion') or line.get('voiceStyle')
        intensity = EMPHASIS.get(emotion, 0)
        short = _duration(line) < MIN_SHOT
        if index in manual:
            shot = manual[index]
        else:
            tighten, burst = _camera_intent(line, not burst_used and not short and emotion in COMEDY)
            burst_used |= burst
            if short and previous:
                shot = _hold(previous, '短句延续上个机位')
            else:
                reaction = (intensity and index - last_reaction >= 6
                            and not manual_reactions.intersection(range(index + 1, index + 6)))
                shot = _compose(scene, line, cast, partner, previous, speaker_run, run,
                                cast_changed, index - last_wide, groups < group_target,
                                reaction, p_singles + manual_p_singles, idol_angles)
                if tighten and shot['type'] in ('single', 'ots', 'reaction'):
                    framing = previous.get('framing') if previous.get('subjects') == shot['subjects'] else shot['framing']
                    # Tight OTS has no face layout in the renderer contract.
                    if shot['type'] == 'ots':
                        shot.pop('fg')
                        shot['type'] = 'single'
                    shot.update(framing='face' if framing in ('chest', 'face') else 'chest',
                                note='旧推近改为切紧景别')
                new_angle = not previous or _setup(shot) != _setup(previous)
                if (new_angle and speaker in cast and not burst and intensity >= 2 and _duration(line) >= 2.5
                        and shot['type'] in ('single', 'ots', 'reaction')):
                    candidates.append((intensity, tighten, index, line, shot))
                if new_angle and not short:
                    shot['cut'] = 'hard'
                elif not new_angle:
                    shot.pop('move', None)
            line['shot'] = shot

        same = _same_shot(previous, shot)
        if shot.get('note') == REACTION_NOTE:  # 与上个机位相同时也要计入冷却
            last_reaction = index
        run = run + 1 if same else 1
        if not same:
            match shot.get('type'):
                case 'two' | 'group':
                    last_wide = index
                    groups += shot['type'] == 'group'
                case 'reaction':
                    last_reaction = index
                case 'single' if shot.get('subjects') == ['producer']:
                    p_singles += index not in manual
        if len(cast) == 2 and 'producer' in cast and speaker in cast and speaker != 'producer':
            if not same and shot.get('type') in ('single', 'ots'):
                idol_angles += 1
        if not short or index in manual:
            previous_cast = cast
        previous, previous_speaker = shot, speaker
    return candidates


def _compose(scene, line, cast, partner, previous, speaker_run, run, cast_changed,
             wide_gap, group_needed, reaction, p_singles, idol_angles):
    speaker = line.get('speaker')
    if line.get('cg', scene.get('cg')) or line.get('prop'):
        return _shot('insert', (), note='现有道具或 CG')
    if not cast or line.get('hideCast', scene.get('hideCast')):
        return _empty('无人出镜')
    if len(cast) >= 2 and cast_changed:
        return _wide(cast, '交代场内位置' if not previous else '入退场或重新建立位置')
    if len(cast) >= 2 and wide_gap >= 6:
        if len(cast) > 2 and not group_needed and speaker in cast and partner:
            return _wide(tuple(role for role in cast if role in (speaker, partner)), '节拍回双人')
        return _wide(cast, '节拍交代场内位置')
    if speaker not in cast:
        if set(previous.get('subjects', ())) <= set(cast) and previous.get('subjects') and run < 3:
            return _hold(previous, '画外声延续上个机位')
        framing = 'waist' if previous.get('subjects') == [partner] and previous.get('framing') == 'chest' else 'chest'
        return _shot('single', (partner,), framing, note='画外声下的在场角色')
    if POLICY['mode'] == 'calm':
        emotion = line.get('emotion') or line.get('voiceStyle')
        mono = line.get('monologue') is True
        if speaker != 'producer' and (EMPHASIS.get(emotion, 0) >= 2 or mono) and _duration(line) >= 2.5:
            if previous.get('type') == 'single' and previous.get('subjects') == [speaker]:
                return _hold(previous, '情绪近景延续')
            return _shot('single', (speaker,), 'chest', note='心声近景' if mono else '情绪句近景', **_look(cast, speaker, partner))
        if len(cast) > 3 and partner:
            pair = tuple(role for role in cast if role in (speaker, partner))
            if previous.get('type') == 'two' and set(previous.get('subjects', ())) == set(pair):
                return _hold(previous, '说话双人延续')
            return _wide(pair, '说话双人')
        if previous.get('type') in ('two', 'group') and speaker in previous.get('subjects', ()) and run < 12:
            return _hold(previous, '稳定机位延续')
        return _wide(cast, '稳定双人/群像')
    producer_pair = len(cast) == 2 and 'producer' in cast
    if reaction and partner and partner != 'producer' and line.get('addressee') != 'self':
        # 只拍听者会让人以为是听者在说话（2026-12 用户反馈）：反应也和说话人同框。
        return _wide(tuple(role for role in cast if role in (speaker, partner)), REACTION_NOTE)
    if producer_pair and speaker == 'producer' and p_singles >= 2:
        if previous.get('type') == 'single' and previous.get('subjects') == ['producer'] and run < 3:
            return _hold(previous, '延续制作人剪影镜头')
        return _wide(cast, '制作人剪影单拍预算已用完')
    if producer_pair and speaker != 'producer' and idol_angles % 2 == 0 and speaker_run < 3:
        return _shot('ots', (speaker,), 'chest', fg='producer', note='与制作人对话的过肩镜头',
                     **_look(cast, speaker, 'producer'))
    framing = 'chest'
    same_subject = previous.get('type') == 'single' and previous.get('subjects') == [speaker]
    if same_subject and ((speaker_run >= 3 and speaker != 'producer') or run >= 3):
        framing = 'waist' if previous.get('framing') == 'chest' else 'chest'
    elif same_subject and previous.get('framing') == 'face':
        framing = 'face'
    look = _look(cast, speaker, partner)
    if same_subject and speaker_run > 1 and not line.get('addressee') and previous.get('look'):
        look = {'look': previous['look']}
    return _shot('single', (speaker,), framing, note='同一说话人调整景别' if framing == 'waist' else '当前说话人', **look)


def _push(shot):
    return shot.get('move', {}).get('kind') == 'push'


def plan_shots(project, *, scene_index=None, preset=None):
    """Plan in place, returning the indexes considered. Accept a standalone scene."""
    if 'lines' in project:
        if is_ensemble(project, preset):
            return []
        project = {'scenes': [project]}
    scenes = project['scenes']
    if scene_index is not None and not 0 <= scene_index < len(scenes):
        raise ValueError(f'场景序号超出范围：{scene_index}（从 0 开始）')
    if is_ensemble(project, preset):
        return []
    selected = list(range(len(scenes))) if scene_index is None else [scene_index]
    POLICY['mode'] = project.get('shotPolicy')
    candidates = []
    occupied_scenes, occupied_lines = set(), set()
    offset = 0
    for si, scene in enumerate(scenes):
        if si in selected and not is_ensemble(scene):
            candidates.extend((score, tighten, si, offset + index, line, shot)
                              for score, tighten, index, line, shot in _plan_scene(scene))
        for index, line in enumerate(scene['lines'], offset):
            if _push(line.get('shot') or {}):
                occupied_scenes.add(si)
                occupied_lines.add(index)
        offset += len(scene['lines'])
    seconds = sum(t['end'] - t['start'] for t in scene_times(project))
    budget = floor(seconds * 1.5 / 60) - len(occupied_lines)
    for _, _, si, index, line, shot in sorted(candidates, key=lambda row: (-row[0], -row[1], row[3])):
        if budget <= 0:
            break
        if si not in occupied_scenes and not {index - 1, index + 1} & occupied_lines:
            shot['move'] = dict(kind='push', amount=.04, dur=min(3.0, _duration(line)))
            shot['note'] += '，情绪峰值慢推'
            occupied_scenes.add(si)
            occupied_lines.add(index)
            budget -= 1
    return [si for si in selected if not is_ensemble(scenes[si])]


def shot_report(project, indexes):
    times = {row['scene']: row for row in scene_times(project)}
    report = []
    for si in indexes:
        scene = project['scenes'][si]
        counts = Counter()
        cuts = speaker_cuts = handoffs = longest = run = pushes = 0
        previous = (scene.get('shot') or {}) if scene.get('backgroundPause') else {}
        prior_speaker = None
        for index, line in enumerate(scene['lines']):
            shot = line.get('shot') or {}
            counts[shot.get('type', 'legacy')] += 1
            pushes += _push(shot)
            handoff = index > 0 and line.get('speaker') != prior_speaker
            handoffs += handoff
            if previous and not _same_shot(previous, shot):
                cuts += 1
                speaker_cuts += handoff
            run = run + 1 if _setup(previous) == _setup(shot) else 1
            longest = max(longest, run)
            previous, prior_speaker = shot, line.get('speaker')
        seconds = times[si]['end'] - times[si]['start'] if si in times else 0
        minutes = seconds / 60
        total = len(scene['lines'])
        report.append(dict(scene=si, id=scene.get('id'), lines=total, seconds=seconds,
                           types={kind: counts[kind] for kind in dict.fromkeys((*SHOT_TYPES, *counts))},
                           cuts=cuts, speakerChanges=handoffs, speakerCuts=speaker_cuts,
                           cutsPerMinute=cuts / minutes if minutes else 0,
                           extraCutsPerMinute=(cuts - speaker_cuts) / minutes if minutes else 0,
                           longestRun=longest, pushes=pushes))
    return report
