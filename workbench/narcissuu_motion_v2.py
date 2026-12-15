"""Drop-in action planner for dialogue staged as shot/reverse shot."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import accumulate
from math import floor
import re

import narcissuu_acting as acting
import narcissuu_motion as previous


SOURCE = 'preset:narcissuu'
CUT_MARGIN = .6
DELAYED_CUT_MIN = .65
DELAYED_CUT_MAX = .90
GESTURE_HOLD = .55
LONG_PAGE = 4.5
SECOND_MIDLINE_PAGE = 8.0
ENSEMBLE_MAX_ACTION_RATE = 11.2
ENSEMBLE_HARD_CAP_RATE = 12.5
ENSEMBLE_MIN_SYNC_RATIO = .72
SILHOUETTE_ENTER_DURATION = .35
SILHOUETTE_SHOCK_DURATION = .25
SILHOUETTE_BOW_DURATION = .45
SHOCK_PUNCT = re.compile(r'!\?|\?!|!{2,}|\?{2,}|！？|？！|！{2,}|？{2,}')
THANK_OR_APOLOGY = re.compile(
    r'ありがとう|感謝|ごめん|すみません|申し訳|失礼しました|お詫び|'
    r'谢谢|多谢|感谢|对不起|抱歉|不好意思'
)
INTENTS = dict(sad='concern', thinking='concern', happy='soft', shy='affection',
               surprised='reveal', angry='defensive')
GESTURES = dict(concern=('think', 'sad2', 'sad1'), soft=('smile1', 'smile2'),
                affection=('shy1', 'shy2'), reveal=('surp1', 'surp2'),
                defensive=('anger1', 'anger2'), neutral=('wait2', 'wait3'))
# 2026-11-29 Claude: F10 dropped the static 'wait' for story (it read as no motion). In ensemble28 the static 'wait'
# kept the measured move rate near the reference (r18 eventsPerMinute 91 -> r19 77 without it), so keep it there.
ENSEMBLE_NEUTRAL = ('wait', 'wait2', 'wait3')
PUNCTUATION = '，、。！？；：…,.!?;'


@dataclass(frozen=True)
class Point:
    at: float
    line: int
    glyph: int
    offset: float
    synced: bool
    silhouette: bool
    delayed: bool = False


def page_limit(project):
    """Match stage.js's pane size, including its expansion of preset defaults."""
    style, sources = project['dialogueStyle'], project.get('fieldSources', {})

    def number(key, fallback):
        value = style.get(key)
        return fallback if value is None or value == '' else float(value)

    chars = number('maxChars', 28)
    if chars in (24, 25) and sources.get('dialogueStyle.maxChars') == SOURCE:
        chars = 28
    lines = min(3, max(1, floor(number('maxLines', 2)+.5)))
    default = min(34, max(12, floor(chars+.5)))*lines
    raw = number('pageMaxChars', default)
    if raw == 30 and sources.get('dialogueStyle.pageMaxChars') == SOURCE:
        raw = default
    return max(16, min(max(96, default), floor(raw+.5)))


def shot_boundaries(scene, starts):
    if not starts:
        return []
    by_id = {line['id']: t for line, t in zip(scene['lines'], starts)}
    cuts = {starts[0]}
    for shot in scene.get('shotPlan', []):
        if shot.get('type', 'hard_cut') != 'hard_cut':
            continue
        if shot.get('lineId') in by_id:
            cuts.add(by_id[shot['lineId']])
        elif 'lineIndex' in shot and 0 <= shot['lineIndex'] < len(starts):
            cuts.add(starts[shot['lineIndex']])
        elif 'start' in shot:
            cuts.add(float(shot['start']))
        elif 'at' in shot:
            cuts.add(float(shot['at']))
    for i, line in enumerate(scene['lines']):
        # stage_scene can ask for a plan before storing an inferred shotPlan.
        if line.get('shot') or (i and line.get('activeCast') != scene['lines'][i-1].get('activeCast')):
            cuts.add(starts[i])
    return sorted(cuts)


def glyph_starts(cues):
    starts = {}
    glyph = 0
    for cue in cues:
        text = cue['text']
        length = cue['end'] - cue['start']
        for i in range(len(text)):
            starts[glyph+i] = round(cue['start'] + length*i/len(text), 3)
        glyph += len(text)
    return starts


def classify_silhouette_beat(line):
    """Classify a story silhouette line into 'shock', 'bow', or None.

    Reuses narcissuu_acting mood/text signals and line emotion metadata.
    Ordinary dialogue and inner monologues stay still.
    """
    if line.get('monologue') or line.get('skipTts') or line.get('silentLine'):
        return None
    texts = acting.line_texts(line)
    if not any(texts):
        return None
    weights, _ = acting._signals(texts)
    emotion = line.get('deliveryEmotion') or line.get('emotion')
    intent = line.get('deliveryIntent')
    has_shock_punct = any(SHOCK_PUNCT.search(t) for t in texts)
    if has_shock_punct and emotion != 'happy' and weights['happy'] == 0:
        short_burst = min((len(t) for t in texts if t), default=0) <= 18
        if (emotion == 'surprised' or intent == 'reveal' or weights['surprised'] >= 3
                or (weights['surprised'] >= 1 and (weights['shy'] > 0 or short_burst))):
            return 'shock'
    if ((weights['warm'] > 0 or weights['sad'] > 0)
            and any(THANK_OR_APOLOGY.search(t) for t in texts)):
        return 'bow'
    return None


def plan_silhouette_beats(scene, starts):
    """Attach lightweight cues to story silhouettes only on enter, shock, or bow beats."""
    seen = set()
    actions = []
    scene_fade = (float(scene.get('actorFade') or 0) > 0
                  or (scene.get('transition') or {}).get('type') == 'actor_fade')
    for i, line in enumerate(scene.get('lines', ())):
        if line.get('hideCast', scene.get('hideCast')) or line.get('hideDialogue'):
            continue
        cg = line.get('cg', scene.get('cg'))
        if cg and (not isinstance(cg, dict) or cg.get('hideCast', True)):
            continue
        sil_actors = [a for a in line.get('activeCast', [])
                      if not a.get('hidden') and (a.get('silhouette') or a.get('type') == 'silhouette')]
        if not sil_actors:
            continue
        sources = line.get('fieldSources', {})
        manual_cues = bool(line.get('actorCues') and sources.get('actorCues') != SOURCE)
        cues = []
        for actor in sil_actors:
            char = actor['character']
            first_entry = char not in seen
            seen.add(char)
            if manual_cues:
                continue
            need_enter = first_entry and not (i == 0 and scene_fade)
            beat = classify_silhouette_beat(line) if char == line.get('speaker') else None
            if not need_enter and not beat:
                continue
            if beat == 'shock':
                cue = dict(character=char, preset='silhouette_shock',
                           duration=SILHOUETTE_SHOCK_DURATION, beatKind='shock',
                           source='narcissuu-silhouette')
                if need_enter:
                    cue['fadeIn'] = SILHOUETTE_ENTER_DURATION
                intent = 'reveal'
            elif beat == 'bow':
                cue = dict(character=char, preset='silhouette_bow',
                           duration=SILHOUETTE_BOW_DURATION, beatKind='bow',
                           source='narcissuu-silhouette')
                if need_enter:
                    cue['fadeIn'] = SILHOUETTE_ENTER_DURATION
                intent = 'soft'
            else:
                cue = dict(character=char, preset='fade_in',
                           duration=SILHOUETTE_ENTER_DURATION, beatKind='enter',
                           source='narcissuu-silhouette')
                intent = 'neutral'
            cues.append(cue)
            actions.append(dict(lineId=line['id'], actor=char, cue=0, offset=0.0,
                                at=round(starts[i], 3), synced=True, intent=intent,
                                silhouetteBeat=cue['beatKind']))
        if cues:
            line['actorCues'] = cues
            line.setdefault('fieldSources', {})['actorCues'] = SOURCE
    return actions


def action_points(scene, starts, pages, cuts, fraction, *, retiming=False,
                  allow_silhouette=True, strict_sync=True, delayed_cut_entry=False):
    sync, inside = [], []
    for i, (line, visible) in enumerate(zip(scene['lines'], pages)):
        actor = next((a for a in line.get('activeCast', [])
                      if a['character'] == line['speaker'] and not a.get('hidden')), None)
        sources = line.get('fieldSources', {})
        saved = line.get('captionCues') or []
        text = ''.join(cue['text'] for cue in saved)
        if (actor is None or line.get('skipTts') or line.get('hideCast', scene.get('hideCast'))
                or line.get('hideDialogue') or line.get('actingCues') or line.get('motionManual')
                or ('actingCues' in line and sources.get('actingCues') != SOURCE)
                or sources.get('captionCues') != SOURCE or not text
                or text != ''.join(page['text'] for page in visible)):
            continue
        cg = line.get('cg', scene.get('cg'))
        if cg and (not isinstance(cg, dict) or cg.get('hideCast', True)):
            continue
        silhouette = bool(actor.get('silhouette') or actor.get('type') == 'silhouette')
        if silhouette and (not allow_silhouette or line.get('actorCues')):
            continue
        clock = glyph_starts(saved)
        caption_ends = {key: cue['start'] for key, cue in
                        zip(accumulate(len(c['text']) for c in saved), saved[1:])}
        speech_end = float(line.get('audioDuration') or line['duration'])
        first = 0
        for page in visible:
            end_glyph = first + len(page['text'])
            end = min(page['end'], speech_end)

            def usable(glyph):
                offset = clock[glyph]
                at = starts[i] + offset
                cue_end = next((time for key, time in caption_ends.items() if key > glyph), end)
                return (min(end, cue_end) - offset >= GESTURE_HOLD - 1e-8
                        and all(abs(at - cut) >= CUT_MARGIN - 1e-8 for cut in cuts))

            delayed_offset = None
            if first < end_glyph and usable(first) and (not silhouette or clock[first] == 0):
                sync.append(Point(starts[i]+clock[first], i, first, clock[first], True, silhouette))
            elif (delayed_cut_entry and not silhouette and first == 0 and first < end_glyph
                  and any(abs(starts[i] + clock[first] - cut) < CUT_MARGIN - 1e-8 for cut in cuts)
                  and end - page['start'] >= DELAYED_CUT_MIN + GESTURE_HOLD - 1e-8):
                # F10 规范：切镜后偶像句首落进 CUT_MARGIN 时，延迟到 +0.65–0.90s 起势并计入有效起势池
                delayed_slots = [
                    g for g in range(first + 1, end_glyph)
                    if usable(g)
                    and DELAYED_CUT_MIN - 1e-8 <= clock[g] - page['start'] <= DELAYED_CUT_MAX + 1e-8
                ]
                if delayed_slots:
                    glyph = min(delayed_slots, key=lambda g: clock[g])
                    delayed_offset = clock[glyph]
                    sync.append(Point(starts[i] + delayed_offset, i, glyph, delayed_offset,
                                      True, False, delayed=True))
            # F7 规范：仅对 >4.5s 长页补句中动作，取消 2.5s 短句强插句中；legacyMidlineBias 可回退旧行为
            long_hold = end - page['start'] > LONG_PAGE
            if retiming and not strict_sync:
                delayed_entry = first == 0 and any(abs(starts[i] - cut) < CUT_MARGIN for cut in cuts)
                clause_turn = speech_end >= 2.5 and any(c in PUNCTUATION for c in text[first:end_glyph-1])
                long_hold = (speech_end > LONG_PAGE or delayed_entry or clause_turn) and end - page['start'] >= 1.45
            if not silhouette and long_hold:
                target = page['start'] + fraction*(end-page['start'])
                min_inside_offset = (max(page['start'] + GESTURE_HOLD, delayed_offset + 1.2)
                                     if delayed_offset is not None else page['start'] + GESTURE_HOLD)
                slots = [g for g in range(first+1, end_glyph) if usable(g)
                         and clock[g] >= min_inside_offset]
                if slots:
                    targets = [target]
                    second_threshold = LONG_PAGE if not strict_sync else SECOND_MIDLINE_PAGE
                    if retiming and end - page['start'] >= second_threshold:
                        targets.append(page['start'] + .73*(end-page['start']))
                    for target in targets:
                        glyph = min(slots, key=lambda g: (text[g-1] not in PUNCTUATION,
                                                          abs(clock[g]-target)))
                        offset = clock[glyph]
                        inside.append(Point(starts[i]+offset, i, glyph, offset, False, False))
                        slots = [g for g in slots if abs(clock[g]-offset) >= 1.4]
                        if not slots:
                            break
            first = end_glyph
    return sync, inside


def allocate(sync, inside, seconds, goal, ratio, *, cap_inside=False):
    """Spread the page and mid-page budgets across the scene."""
    selected = []
    counts = Counter()

    def take(pool, count):
        for index in range(count):
            ideal = (index+.5)*seconds/count
            eligible = [p for p in pool if counts[p.line] < 3
                        and all(abs(p.at-q.at) >= CUT_MARGIN for q in selected)]
            if not eligible:
                break
            point = min(eligible, key=lambda p: abs(p.at-ideal))
            counts[point.line] += 1
            selected.append(point)

    take(sync, round(goal*ratio))
    if cap_inside:
        sync_count = len(selected)
        if sync_count > 0 and ratio > 0:
            max_inside = floor(sync_count * (1 - ratio) / ratio + 1e-8)
        else:
            max_inside = min(goal, 1)
        inside_budget = min(goal - len(selected), max_inside)
    else:
        inside_budget = goal - len(selected)
    take(inside, inside_budget)
    take(sync, goal-len(selected))
    return sorted(selected, key=lambda point: point.at)


def apply_points(lines, points, *, retiming=False, ensemble=False):
    by_line = defaultdict(dict)
    for p in points:
        by_line[p.line][p.glyph] = p
    actions = []
    for i, selected in by_line.items():
        line = lines[i]
        cues, acting_list = [], []
        cursor = 0
        for saved in line['captionCues']:
            end = cursor + len(saved['text'])
            bounds = [cursor, *(g for g in selected if cursor < g < end), end]
            bounds.sort()
            for a, b in zip(bounds, bounds[1:]):
                point = selected.get(a)
                cue = dict(saved, text=saved['text'][a-cursor:b-cursor],
                           start=saved['start'] if a == cursor else selected[a].offset,
                           end=saved['end'] if b == end else selected[b].offset)
                if point:
                    intent = line.get('deliveryIntent') or INTENTS.get(line.get('emotion'), 'neutral')
                    note = ('切镜后延迟起势' if point.delayed
                            else '稳定镜头内随字幕起势' if point.synced
                            else '长句中段转折起势')
                    direction = dict(cue=len(cues), intent=intent, note=note)
                    if intent == 'neutral' or (retiming and (not point.synced or point.delayed)):
                        choices = (ENSEMBLE_NEUTRAL if ensemble and intent == 'neutral'
                                   else GESTURES.get(intent, ()))
                        if choices:
                            idx = ((len(actions) + 1) % len(choices)
                                   if point.delayed and intent != 'neutral' and len(choices) > 1
                                   else len(actions) % len(choices))
                            direction['motion'] = choices[idx]
                    acting_list.append(direction)
                    if point.silhouette:
                        actor = next(a for a in line['activeCast'] if a['character'] == line['speaker'])
                        y = actor.get('y', 0)
                        line['actorCues'] = [dict(character=line['speaker'], fromY=y-.012, toY=y,
                                                  duration=.48, source='narcissuu-silhouette')]
                        line['fieldSources']['actorCues'] = SOURCE
                    entry = dict(lineId=line['id'], actor=line['speaker'], cue=len(cues),
                                 offset=point.offset, at=round(point.at, 3),
                                 synced=point.synced, intent=intent)
                    if point.delayed:
                        entry['delayed'] = True
                    actions.append(entry)
                cues.append(cue)
            cursor = end
        line['captionCues'] = cues
        line['actingCues'] = acting_list
        line['fieldSources']['actingCues'] = SOURCE
    return actions


def retime_captions(project, scene):
    """Regenerate preset timing from the current audio, before adding acting subdivisions."""
    from caption_v9 import caption_plan

    lines = [line for line in scene['lines']
             if line.get('fieldSources', {}).get('captionCues') == SOURCE
             and (not line.get('actingCues') or line['fieldSources'].get('actingCues') == SOURCE)]
    if not lines:
        return
    pages = previous.screen_pages(lines, page_limit(project))
    for line, visible in zip(lines, pages):
        if not visible:
            continue
        audio = min(line['duration'], float(line.get('audioDuration') or line['duration']))
        segments = line.get('speechSegments') or []
        # Some imported candidates retain word timings for a prior take.
        if segments and abs(float(segments[-1]['end']) - audio) <= .18:
            segments = [{**s, 'timingWords': s.get('timingWords') or
                         (s.get('quality') or {}).get('wordTimes') or
                         (line.get('wordTimes') if len(segments) == 1 else None) or []}
                        for s in segments]
        else:
            segments = []
        cues, _ = caption_plan({**line, 'duration': audio, 'audioDuration': audio,
                                'speechSegments': segments}, pages=[page['text'] for page in visible])
        if len(cues) > 1 and not any(s.get('timingWords') for s in segments):
            # V9's unaligned fallback spaces pages equally. Weight unequal pages by text length.
            text_length = sum(len(cue['text']) for cue in cues)
            consumed = 0
            for cue in cues:
                cue['start'] = round(audio * consumed / text_length, 4)
                consumed += len(cue['text'])
                cue['end'] = round(audio * consumed / text_length, 4)
        line['captionCues'] = [{k: cue[k] for k in ('text', 'start', 'end')} for cue in cues]


def plan_actions(project, scene, starts, seconds):
    """Use the existing renderer cue contract, keeping directed gestures clear of cuts."""
    plugin = project['performancePlugin']
    new_timing = bool(plugin.get('retimeV2'))
    ensemble = project.get('format') == 'ensemble28'
    story = project.get('format') == 'story' and project.get('stage', {}).get('shotMode') == 'speaker'
    if (not (story or new_timing) or project['dialogueStyle'].get('mode') == 'original'):
        return previous.plan_actions(project, scene, starts, seconds)
    lines = scene['lines']
    if not lines or scene.get('titleLine'):
        return []
    strict_sync = not bool(plugin.get('legacyMidlineBias', False))
    # F7 规范：retimeV2 下默认不给无 Spine 的剪影句硬加假动作（可通过 silhouetteMotion 开关覆盖）
    allow_silhouette = bool(plugin.get('silhouetteMotion', not new_timing))
    # F10 规范：切镜后偶像句首落进 CUT_MARGIN 允许延迟至 +0.65–0.90s 起势并计入有效起势池
    delayed_cut_entry = bool(plugin.get('delayedCutEntry', new_timing and strict_sync))
    # F10 规范：剧情篇剪影仅在首次入场/强震惊爆叫/致谢道歉三类节点触发轻动效
    silhouette_beat_motion = bool(plugin.get('silhouetteBeatMotion', story and new_timing))
    pages = previous.screen_pages(lines, page_limit(project))
    cuts = shot_boundaries(scene, starts) if story else []
    sync, inside = action_points(scene, starts, pages, cuts, plugin.get('midPageFraction', .35),
                                 retiming=new_timing, allow_silhouette=allow_silhouette,
                                 strict_sync=strict_sync, delayed_cut_entry=delayed_cut_entry)
    rate = plugin.get('actionRate')
    if rate is None:
        rate = sum(plugin['targetActionsPerMin'])/2
    rate = float(rate)
    if ensemble and strict_sync:
        max_rate = float(plugin.get('ensembleMaxActionRate', ENSEMBLE_MAX_ACTION_RATE))
        rate = min(rate, max_rate)
    ratio = float(plugin['syncWithCaptionRatio'])
    goal = round(seconds*rate/60)
    if ensemble and strict_sync and seconds > 0:
        hard_cap = float(plugin.get('ensembleHardCapRate', ENSEMBLE_HARD_CAP_RATE))
        goal = min(goal, floor(seconds * hard_cap / 60 + 1e-8))
    if new_timing and story and not strict_sync:
        goal += round(goal * .16)
    if new_timing and not strict_sync:
        effective_ratio = ratio * .65
    elif ensemble and strict_sync:
        min_sync = float(plugin.get('ensembleMinSyncRatio', ENSEMBLE_MIN_SYNC_RATIO))
        effective_ratio = max(ratio, min_sync)
    elif new_timing and strict_sync:
        min_sync = float(plugin.get('storyMinSyncRatio', .60))
        effective_ratio = max(ratio, min_sync)
    else:
        effective_ratio = ratio
    points = allocate(sync, inside, seconds, goal, effective_ratio,
                      cap_inside=bool(new_timing and strict_sync))
    actions = apply_points(lines, points, retiming=new_timing,
                           ensemble=bool(ensemble and plugin.get('ensembleStaticWait', True)))
    if story and silhouette_beat_motion and not allow_silhouette:
        sil_actions = plan_silhouette_beats(scene, starts)
        if sil_actions:
            actions = sorted([*actions, *sil_actions], key=lambda item: (item['at'], item['lineId']))
    return actions


def trim_repeated_silhouettes(project, indexes):
    """Leave room for clause gestures when story silhouettes cluster on page starts."""
    from core import scene_times

    if project['format'] != 'story':
        return
    spans = scene_times(project)
    seconds = spans[-1]['end'] if spans else 0
    minimum_rate = project['performancePlugin']['targetActionsPerMin'][0]
    scenes = project['scenes']
    events = [event for scene in scenes for event in scene.get('actionPlan', ())]
    count, synchronized = len(events), sum(e['synced'] for e in events)
    candidates = []
    for i in indexes:
        scene = scenes[i]
        by_id = {line['id']: line for line in scene['lines']}
        rests = [e for e in scene['actionPlan'] if e.get('reason') == 'silhouette']
        for prior, event in zip(rests, rests[1:]):
            line = by_id[event['lineId']]
            cues = line.get('actorCues')
            if isinstance(cues, list) and any(isinstance(c, dict) and c.get('beatKind') for c in cues):
                continue
            if (event['synced'] and event['actor'] == prior['actor'] and cues
                    and line.get('fieldSources', {}).get('actorCues') == SOURCE):
                candidates.append((event['at'] - prior['at'], i, event['at'], event, line))
    for _, i, _, event, line in sorted(candidates, key=lambda entry: entry[:3]):
        if synchronized <= .65 * count or (count - 1)*60 < seconds*minimum_rate:
            break
        scenes[i]['actionPlan'].remove(event)
        line.pop('actorCues')
        count -= 1
        synchronized -= 1
