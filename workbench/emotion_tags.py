"""Sentence-level Fish cues, measured cue reliability, and advisory acoustics.

Literal ellipses sent to Fish can become hums. Sobbing/crying cues can add
unwritten vocal sounds. Acoustic thresholds falsely flag 30--65% of reference
voice-actor clips: acoustic fit is ONLY a ranking/listening hint, never a gate.
No network, model inference, credentials, or project writes live in this module.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

import core
from character_dictionary import CHARACTER_SCRIPT_DICT
from delivery_director import MANNER
from speech_readings import normalize_reading
from speech_text import sentence_spans, spoken_body, split_sentences


VERSION = 2
TAG = re.compile(r'\[([^\[\]]*)\]')
PAUSES = {'break', 'long pause'}
VOCAL = re.compile(r'sob|sniffl|cry|wail|laugh|giggl|sigh|gasp|exhal|moan|hum|clear.{0,4}throat', re.I)


def _family(tags, energy='any', pitch='any', span='any', rate='any'):
    return {'tags': tags, 'directions': {'energy': energy, 'pitchMean': pitch,
                                       'pitchRange': span, 'speechRate': rate}}


# Order is the conservative prior, not a claim of measured reliability.
FAMILIES = {
    'neutral': _family(['calm', 'composed', 'matter of fact']),
    'happy': _family(['happy', 'cheerful', 'bright'], 'up', 'up', 'up', 'up'),
    'relieved': _family(['relieved', 'relaxed', 'gentle'], 'down', 'down', 'any', 'down'),
    'shy': _family(['flustered', 'embarrassed', 'holding back tears'], 'down', 'any', 'down', 'down'),
    'surprised': _family(['surprised', 'startled', 'shocked'], 'up', 'up', 'up'),
    'worried': _family(['worried', 'uneasy', 'nervous'], 'any', 'up', 'any', 'down'),
    'sad': _family(['sad', 'soft tone', 'downcast'], 'down', 'down', 'down', 'down'),
    'crying': _family(['tearful', 'voice trembling', 'strained'], 'any', 'up', 'up', 'down'),
    'angry': _family(['angry', 'stern', 'frustrated'], 'up', 'any', 'up', 'up'),
    'pleading': _family(['pleading', 'earnest', 'imploring'], 'any', 'up', 'any', 'down'),
    'teasing': _family(['sarcastic', 'dry', 'playful'], 'any', 'any', 'up'),
    'whisper': _family(['quiet', 'soft spoken', 'whispering'], 'down', 'any', 'down', 'down'),
}
STYLE_FAMILY = {'calm': 'neutral', 'auto': 'neutral', 'confident': 'neutral',
                'embarrassed': 'shy', 'relaxed': 'relieved', 'grateful': 'relieved',
                'nervous': 'worried', 'confused': 'surprised', 'whispering': 'whisper',
                'sarcastic': 'teasing', **{key: key for key in FAMILIES}}


def clean_tag(tag):
    return re.sub(r'\s+', ' ', tag.strip().lower())


def family_of(tag):
    """Classify free English cues; explicit intent wins over delivery modifiers."""
    tag = clean_tag(tag)
    for family, data in FAMILIES.items():
        if tag in data['tags']:
            return family
    patterns = [
        ('relieved', r'relief|reliev|relax|reassur|gratefu|understanding'),
        ('shy', r'holding back tears|denying|denial|embarrass|fluster|shy|bashful|blush'),
        ('pleading', r'plead|implor|begg|clinging|earnest|desperate|bargain'),
        ('angry', r'angr|furi|rage|annoy|frustrat|stern|scold|sharp|harsh|demand|bossy'),
        ('surprised', r'surpris|shock|startl|stun|amaz|bewilder|confus|disbeliev|curious'),
        ('crying', r'sob|sniffl|cry|wail|tear|trembl|crack|shak|chok|quiver|falter'),
        ('worried', r'worr|nerv|anx|afraid|scared|panic|alarm|fear|uneasy|doubt|unsure|hesita|timid|urgent|horrif'),
        ('teasing', r'teas|sarcas|playful|amused|wry|dry|mischiev|smug'),
        ('happy', r'happy|cheer|joy|excite|bright|laugh|giggl|delight|sweet|sing.song'),
        ('sad', r'sad|downcast|weary|tired|exhaust|hurt|pain|resign|lonely|wistful|sigh'),
        ('whisper', r'whisper|quiet|soft.spoken|hushed|breath|airy'),
        ('neutral', r'calm|compos|matter.of.fact|flat|cold|controlled|formal|friendly|casual|explain|firm|confident|blank|gentle|warm|slow|low|clear|soft|deadpan'),
    ]
    return next((family for family, pattern in patterns if re.search(pattern, tag)), 'unknown')


def tags_in(text):
    if not isinstance(text, str):
        return []
    return [clean_tag(m[1]) for m in TAG.finditer(text or '') if clean_tag(m[1]) not in PAUSES]


def text_families(text):
    return list(dict.fromkeys(family_of(tag) for tag in tags_in(text))) or ['neutral']


def _stats_path():
    return core.WORK / 'fish-v10' / 'tag-stats.json'


_cached_stats = (None, None, {})


def reliability():
    global _cached_stats
    path = _stats_path()
    stamp = path.stat().st_mtime_ns if path.exists() else None
    if _cached_stats[:2] != (str(path), stamp):
        _cached_stats = (str(path), stamp, core.read_json(path, {}))
    return _cached_stats[2]


def recommended(family, stats=None):
    stats = reliability() if stats is None else stats
    prior = FAMILIES.get(family, FAMILIES['neutral'])['tags']
    measured = stats.get('tags', {})
    allowed = [t for t in prior if not measured.get(t, {}).get('blacklisted')]
    # <5 samples means no conclusion, including no measured reordering.
    return sorted(allowed, key=lambda t: -(measured[t]['passRate'] if measured.get(t, {}).get('uses', 0) >= 5 else .75))


def _base_family(line, scene, project):
    style = line.get('voiceStyle', 'auto')
    if style != 'auto' and style in STYLE_FAMILY:
        return STYLE_FAMILY[style], 'voiceStyle=' + style
    phase = line.get('phase', line.get('sourcePhase'))
    if scene.get('parallelBranch') and phase in (0, 1, 2):
        # delivery_director's phase 2 normally carries embarrassment; relief is
        # an explicit relaxed style or a local word, not the whole reveal act.
        return {0: 'worried', 1: 'sad', 2: 'shy'}[phase], '剧情阶段=' + str(phase)
    return STYLE_FAMILY.get(line.get('emotion'), 'neutral'), '表情底色'


def _sentence_family(text, line, scene, project, previous=None):
    # Local intent > dramatic/style context > character manner. A question mark
    # does not turn an existing tearful plea or accusation into surprise.
    patterns = [
        ('shy', r'泣いて(?:なんか)?(?:いません|ない)|誰が泣|泣くわけ|見ないで|笑わないで', '否认哭泣或掩饰脆弱'),
        ('surprised', r'^(?:…|\s)*(?:え[えぇ]*|は[あぁ]*|なに|何|ほわぁ)[ー〜っッ]*[！？!?]', '句首惊呼'),
        ('pleading', r'お願い|行かないで|行かんで|置いて(?:いかない|かない)|一人にしない|ひとりにしない|離さないで|そばにいて|ないでください|どうか', '挽留或恳求'),
        ('relieved', r'よかった|良かった|安心|力が抜け|ほっと|どこにも行かない', '释然'),
        ('angry', r'ふざけ|バカ|ばか|馬鹿|ムカつ|最低|詐欺師|大っ嫌い|出て行け|触ん', '骂人或拒斥'),
        ('shy', r'恥ずかし|照れ|顔.*赤|忘れてください', '羞怯'),
        ('happy', r'嬉しい|うれしい|やった|大好き|しあわせ|幸せ', '喜悦'),
        ('teasing', r'いじわる|意地悪|甘え|遊んで|かまって|罰として|弁償', '撒娇或调侃'),
        ('crying', r'うぅ|うう|ぐす|ひっく|ふぇ|うわ[あぁー]+ん|涙.*止まら', '台本内哭音或流泪'),
        ('sad', r'悲しい|寂しい|さみしい|つらい|辛い', '悲伤'),
    ]
    for family, pattern, why in patterns:
        if re.search(pattern, text):
            return family, why
    family, why = _base_family(line, scene, project)
    if family in ('neutral', 'worried') and previous in ('crying', 'pleading', 'angry', 'sad'):
        family, why = previous, '延续本段上一分句的情绪'
    # Leading, short mutters and trailing self-confirmation can be hushed. Do
    # not overwrite an explicit crying/angry performance with a punctuation cue.
    short = len(re.sub(r'[\s…。！？!?、」』]', '', text)) <= 18
    if family not in ('crying', 'angry', 'pleading', 'surprised') and (
            (short and re.match(r'^\s*…', text)) or re.search(r'ですよね…', text)):
        return ('sad' if family == 'sad' else 'whisper'), '压低声音的短句或自言自语；' + why
    speaker = line.get('voiceCharacter') or line.get('speaker')
    if family == 'neutral' and speaker == 'mamimi' and re.search(r'です[ー〜]|ます[ー〜]|ケド[ー〜]', text):
        return 'teasing', '摩美々的冷淡拖音；' + CHARACTER_SCRIPT_DICT.get(speaker, {}).get('speechTraits', '')
    return family, why + '；' + MANNER.get(speaker, CHARACTER_SCRIPT_DICT.get(speaker, {}).get('speechTraits', '自然明晰'))


def rule_tags(line, scene=None, project=None):
    scene, project = scene or {}, project or {}
    # Split the shared *raw reading*, then map boundaries to the shared paused
    # reading. Never normalize each fragment separately: that loses mid ellipses.
    raw = spoken_body(line.get('text', ''), readings=False)
    body = spoken_body(line.get('text', ''), 'break')
    raw_parts = split_sentences(raw, breaks=False)
    spans = list(sentence_spans(body))
    annotations, rendered, previous, count = [], [], None, 0
    for index, (start, end) in enumerate(spans):
        piece = body[start:end]
        clue = raw_parts[index] if len(raw_parts) == len(spans) else TAG.sub('', piece)
        family, why = _sentence_family(clue, line, scene, project, previous)
        choices = recommended(family)
        tags = choices[:1] if family != previous and count < 8 else []
        count += len(tags)
        rendered.append(''.join('[' + t + ']' for t in tags) + (' ' if tags else '') + piece)
        annotations.append({'text': piece, 'tags': tags, 'family': family, 'why': why})
        previous = family
    return {'fishText': ''.join(rendered), 'sentences': annotations, 'by': 'rule'}


class FishTextError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__('fishText 校验失败：' + ', '.join(p['code'] for p in issues))


def _visible(text):
    return re.sub(r'\s+', '', normalize_reading(re.sub(r'[♡♥☆★♪♫]', '', text), extended=True))


def validate_fish_text(line, fish_text, *, strict=False):
    """Return structured errors at zero-based offsets in the submitted text.

    Strict mode limits each dialogue line to two emotion cues immediately before words.
    Content equality includes punctuation, except the established ellipsis /
    swallowed-っ / decorative-symbol and pronunciation transformations. Whitespace
    around inline tags is layout. Pause cues do not consume the emotion budget.
    """
    issues = []

    def problem(code, position, suggestion):
        issues.append({'code': code, 'position': position, 'suggestion': suggestion})

    if not isinstance(fish_text, str) or not fish_text.strip():
        return [{'code': 'fish-text-type', 'position': 0, 'suggestion': '填写非空 fishText 字符串。'}]
    matches = list(TAG.finditer(fish_text))
    residue = TAG.sub('', fish_text)
    if '[' in residue or ']' in residue or '［' in residue or '］' in residue:
        problem('tag-brackets', next((i for i, c in enumerate(fish_text) if c in '[]［］'), 0), '只用配对 ASCII 方括号 [English cue]。')
    expected = spoken_body(line.get('text', ''), 'break', readings=not strict)
    def visible(text):
        return re.sub(r'[\s♡♥☆★♪♫]', '', text) if strict else _visible(text)
    expected_content = visible(TAG.sub('', expected))
    content = visible(residue)
    if content != expected_content:
        offset = next((i for i, (a, b) in enumerate(zip(content, expected_content)) if a != b), min(len(content), len(expected_content)))
        problem('text-changed', offset, '去掉标签后的内容必须逐字等于：' + TAG.sub('', expected))
    if re.search(r'…|\.{3,}|・{3,}', fish_text):
        problem('raw-ellipsis', re.search(r'…|\.{3,}|・{3,}', fish_text).start(), '按规范把句中省略号写为 [break]；句首/句尾按规范移除。')
    pauses = set()
    for match in TAG.finditer(expected):
        pauses.add(len(visible(TAG.sub('', expected[:match.start()]))))
    for i, c in enumerate(expected_content):
        if c == '、':
            pauses.update((i, i + 1))
    original = spoken_body(line.get('text', ''))
    if original.startswith('……'):
        pauses.add(0)
    if re.search(r'……[。！？!?」』]*$', original):
        pauses.update((len(expected_content), len(expected_content.rstrip('。！？!?」』'))))
    for match in matches:
        tag = clean_tag(match[1])
        if not re.fullmatch(r'[A-Za-z][A-Za-z ,\-\'./]*', match[1]):
            problem('tag-language', match.start(), '标签只可含 ASCII 英文自然语言，如 [tearful]，不得写中日文舞台提示。')
        if len(match[1]) > 40:
            problem('tag-length', match.start(), '每个标签最多 40 个 ASCII 字符。')
        if tag in PAUSES:
            offset = len(visible(TAG.sub('', fish_text[:match.start()])))
            if offset not in pauses:
                problem('pause-position', match.start(), '停顿只能放在原文省略号或「、」处，保留其余台词及标点。')
        elif reliability().get('tags', {}).get(tag, {}).get('blacklisted'):
            alternatives = recommended(family_of(tag))
            problem('blacklisted-tag', match.start(), '实测 ≥8 条且通过率 <50%；改用 ' + ', '.join(alternatives[:2]) + '。')
    emotion_matches = [m for m in matches if clean_tag(m[1]) not in PAUSES]
    limit = 2 if strict else 8
    if len(emotion_matches) > limit:
        problem('tag-total', emotion_matches[limit].start(), f'每条台词最多 {limit} 个情感标签（不计停顿）。')
    if strict:
        for match in emotion_matches:
            following = fish_text[match.end():].lstrip()
            if not following or not following[0].isalnum():
                problem('tag-position', match.start(), '情感标签须紧接在它修饰的词前，可留空格。')
    for start, end in sentence_spans(fish_text):
        here = [m for m in emotion_matches if start <= m.start() < end]
        if len(here) > 2:
            problem('tag-per-sentence', here[2].start(), '按 。！？…… 分句，每句最多 2 个情感标签。')
    return issues


TAG_RUNGS = (0, 1, 2, '2b', 3)


def degrade(fish_text, rung, family=None):
    if not ((type(rung) is int and rung in (0, 1, 2, 3)) or rung == '2b'):
        raise ValueError('tag rung 必须为 0/1/2/2b/3')
    if rung == 0:
        return fish_text
    if rung == '2b':
        # One reliable cue before the first words, with every later cue removed.
        original = tags_in(fish_text)
        body = TAG.sub(lambda m: m[0] if clean_tag(m[1]) in PAUSES else '', fish_text)
        if not original:
            return body
        family = family or family_of(original[0])
        choices = recommended(family)
        return '[' + (choices[0] if choices else 'calm') + ']' + body
    rendered = []
    for start, end in sentence_spans(fish_text):
        kept = False

        def replace(match):
            nonlocal kept
            tag = clean_tag(match[1])
            if tag in PAUSES:
                return match[0]
            if rung == 3 or kept:
                return ''
            kept = True
            # A comma-separated cue is several descriptors inside one bracket.
            # Rung 1 keeps its first descriptor, not the original whole cue.
            simple = tag.split(',', 1)[0].strip() if rung == 1 else tag
            choices = recommended(family_of(simple))
            if rung == 2 or VOCAL.search(simple) or reliability().get('tags', {}).get(simple, {}).get('blacklisted'):
                return '[' + (choices[0] if choices else 'calm') + ']'
            return '[' + simple + ']'

        rendered.append(TAG.sub(replace, fish_text[start:end]))
    return ''.join(rendered)


def emotion_dropped(take):
    """Also recognize old rung-3 records without rewriting their audit tables."""
    if isinstance(take.get('emotionDropped'), bool):
        return take['emotionDropped']
    if take.get('tagRung') != 3 or not (take.get('audit') or {}).get('passed') or tags_in(take.get('request', '')):
        return False
    return bool(tags_in(take.get('baseFishText', '')) or any(
        tags_in(t.get('request', '')) and (t.get('audit') or {}).get('passed') is False
        for t in take.get('attempts', [])))


def _compact_take(take, inherited=None):
    inherited = inherited or {}
    audit = take.get('audit')
    if not isinstance(audit, dict):
        if 'issues' not in take:
            return None
        audit = {'issues': take['issues'], 'passed': not take['issues']}
    request = take.get('request')
    if request is None:
        # Old break/pause attempts have identical emotional tags; tagged/auto
        # attempts without their actual request cannot be attributed honestly.
        if inherited.get('variant') not in ('break', 'pause', 'raw'):
            return None
        request = inherited.get('request')
        if take.get('variant') == 'pause' and request:
            request = request.replace('[break]', '[long pause]')
    if not isinstance(request, str):
        return None
    result = {k: take.get(k, inherited.get(k)) for k in ('id', 'speaker', 'text', 'speed', 'variant', 'take', 'tagRung', 'family', 'fit', 'tagsBy')}
    result.update(request=request, audit={k: audit.get(k) for k in ('passed', 'issues', 'version', 'moraPerSecond', 'seconds')})
    for key in ('file', 'audio'):
        if key in take:
            result[key] = take[key]
    return result


def _extract_records(value):
    records, unattributed = [], 0

    def visit(item, inherited=None):
        nonlocal unattributed
        if isinstance(item, list):
            for child in item:
                visit(child, inherited)
        elif isinstance(item, dict):
            if 'audit' in item or ('issues' in item and inherited):
                record = _compact_take(item, inherited)
                if record:
                    records.append(record)
                else:
                    unattributed += 1
                for attempt in item.get('attempts', []):
                    visit(attempt, item)
            else:
                for child in item.values():
                    visit(child, inherited)

    visit(value)
    return records, unattributed


def _signature(take):
    # A bare legacy attempt can be joined to a full take without fabricating a
    # WAV filename. Missing speed is deliberately part of the identity.
    return json.dumps([take.get(k) for k in ('id', 'speaker', 'request', 'speed', 'take')], ensure_ascii=False)


def _deduplicate(records):
    aliases = {_signature(t): t['file'] for t in records if t.get('file')}
    unique = {}
    for t in records:
        key = t.get('file') or aliases.get(_signature(t)) or _signature(t)
        prior = unique.get(key)
        if prior is None or (t['audit'].get('version') or 0) >= (prior['audit'].get('version') or 0):
            unique[key] = t
    return list(unique.values())


def _aggregate(records):
    tags, families = {}, {}
    for t in records:
        audit = t['audit']
        if not isinstance(audit.get('passed'), bool):
            continue
        used = set(tags_in(t['request']))
        groups = set(family_of(tag) for tag in used) or {'neutral'}
        for table, keys in ((tags, used), (families, groups)):
            for key in keys:
                row = table.setdefault(key, {'uses': 0, 'passed': 0, 'issues': {}})
                row['uses'] += 1
                row['passed'] += int(audit['passed'])
                for issue in set(audit.get('issues') or []):
                    row['issues'][issue] = row['issues'].get(issue, 0) + 1
    for table in (tags, families):
        for key, row in table.items():
            row['passRate'] = row['passed'] / row['uses']
            row['conclusive'] = row['uses'] >= 5
            row['blacklisted'] = row['uses'] >= 8 and row['passRate'] < .5
            if table is tags:
                row['family'] = family_of(key)
    return tags, families


def tag_stats(paths=None, output=None, updates=()):
    """Incrementally rescan changed audit files and merge deduplicated live takes.

    Counts are associations, not causal attribution (one take can have several
    tags). Repeated tags in one take count once. Unknown old tagged attempts are
    reported as unattributed, never assigned the chosen take's different text.
    """
    path = Path(output) if output else _stats_path()
    cached = core.read_json(path, {})
    if paths is None:
        folder = core.WORK / 'fish-v10'
        paths = sorted(set(folder.glob('*-final.json')) | set(folder.glob('impact*.json')) |
                       set(folder.glob('final-takes.json')) | set((core.WORK / 'review').glob('*/candidates.json')))
    sources = {}
    for source in paths:
        source = Path(source)
        if not source.is_file():
            continue
        stat = source.stat()
        key, stamp = str(source.resolve()), [stat.st_mtime_ns, stat.st_size]
        previous = cached.get('_sources', {}).get(key, {})
        if previous.get('stamp') == stamp:
            sources[key] = previous
        else:
            records, missing = _extract_records(core.read_json(source, {}))
            sources[key] = {'stamp': stamp, 'records': records, 'unattributed': missing}
    live = cached.get('_live', {})
    for take in updates:
        record = _compact_take(take)
        if record:
            live[take.get('file') or _signature(record)] = record
    records = _deduplicate([t for s in sources.values() for t in s['records']] + list(live.values()))
    tags, families = _aggregate(records)
    result = {'version': VERSION, 'updatedAt': datetime.now().astimezone().isoformat(),
              'takes': len(records), 'unattributedAttempts': sum(s['unattributed'] for s in sources.values()),
              'tags': tags, 'families': families, '_sources': sources, '_live': live}
    core.atomic_json(path, result)
    return result


def record_audit(take):
    return tag_stats(updates=[take])


def audited_records(stats=None):
    stats = reliability() if stats is None else stats
    return _deduplicate([t for s in stats.get('_sources', {}).values() for t in s['records']] +
                        list(stats.get('_live', {}).values()))


def acoustic_features(take):
    # Imports stay lazy: CLI packs, validation and checks do not load librosa.
    # Numba otherwise probes its read-only installed package directory for
    # thousands of temporary names in a workspace-write Windows sandbox.
    cache = core.WORK / 'cache' / 'numba'
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('NUMBA_CACHE_DIR', str(cache))
    import librosa
    import numpy as np

    path = Path(take.get('path') or (core.WORK / 'audio' / Path(take.get('file', '')).name))
    if not path.is_file():
        raise FileNotFoundError('找不到声学录音：' + str(path))
    y, sr = librosa.load(str(path), sr=16000, mono=True)
    if not len(y):
        raise ValueError('空录音')
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=256)[0]
    active = rms > max(float(rms.max()) * .08, 1e-5)
    energy = 20 * math.log10(max(float(np.sqrt(np.mean(rms[active] ** 2))) if active.any() else 0, 1e-8))
    pitch = librosa.yin(y, fmin=55, fmax=1000, sr=sr, frame_length=1024, hop_length=256)
    flatness = librosa.feature.spectral_flatness(y=y, n_fft=1024, hop_length=256)[0]
    voiced = pitch[active & (flatness < .12)]
    rate = (take.get('audit') or {}).get('moraPerSecond')
    return {'energy': energy, 'pitchMean': float(np.median(voiced)) if len(voiced) else None,
            'pitchRange': float(np.percentile(voiced, 90) - np.percentile(voiced, 10)) if len(voiced) else None,
            'speechRate': float(rate) if isinstance(rate, (int, float)) and math.isfinite(rate) else None}


def speaker_baseline(speaker):
    """Median and robust sigma of ALL uniquely recorded, passed speaker takes.

    Cached audio features are invalidated by WAV mtime/size and audit speech rate.
    Only the requested speaker is computed; text-only commands remain cheap.
    """
    path = core.WORK / 'fish-v10' / 'speaker-baseline.json'
    cache = core.read_json(path, {'version': VERSION, 'speakers': {}, 'audioFeatures': {}})
    rows = [t for t in audited_records() if t.get('speaker') == speaker and t['audit'].get('passed')]
    samples, unavailable = [], []
    for take in rows:
        filename = take.get('file')
        wav = core.WORK / 'audio' / Path(filename or '').name
        if not filename or not wav.is_file():
            unavailable.append(filename or take.get('id'))
            continue
        stat = wav.stat()
        stamp = [stat.st_mtime_ns, stat.st_size, take['audit'].get('moraPerSecond')]
        found = cache['audioFeatures'].get(filename, {})
        if found.get('stamp') != stamp:
            try:
                found = {'stamp': stamp, 'features': acoustic_features(take)}
            except (ValueError, OSError, RuntimeError) as exc:
                unavailable.append(str(filename) + ': ' + str(exc))
                continue
            cache['audioFeatures'][filename] = found
        samples.append(found['features'])
    features = {}
    floors = {'energy': 3., 'pitchMean': 20., 'pitchRange': 10., 'speechRate': .5}
    for key in floors:
        values = [f[key] for f in samples if f.get(key) is not None and math.isfinite(f[key])]
        if values:
            median = statistics.median(values)
            sigma = max(floors[key], 1.4826 * statistics.median(abs(v - median) for v in values))
            features[key] = {'median': median, 'sigma': sigma, 'samples': len(values)}
    baseline = {'speaker': speaker, 'samples': len(samples), 'features': features, 'unavailable': unavailable}
    cache['speakers'][speaker] = baseline
    core.atomic_json(path, cache)
    return baseline


def acoustic_fit(take, family, baseline):
    notes = []
    try:
        observed = acoustic_features(take)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        return {'score': .5, 'features': {}, 'notes': [{'code': 'acoustic-unavailable', 'severity': 'info', 'message': str(exc)}]}
    directions = FAMILIES.get(family, FAMILIES['neutral'])['directions']
    features, scores = {}, []
    for key, value in observed.items():
        reference = (baseline or {}).get('features', {}).get(key, {})
        z = (value - reference['median']) / reference['sigma'] if value is not None and reference.get('sigma', 0) > 0 else None
        direction = directions[key]
        features[key] = {'value': value, 'z': z, 'expected': direction}
        if z is not None and direction != 'any':
            signed = z if direction == 'up' else -z
            scores.append(1 / (1 + math.exp(-max(-20, min(20, signed)))))
    score = statistics.mean(scores) if scores else .5
    if len(scores) >= 2 and score < .35:
        notes.append({'code': 'emotion-mismatch', 'severity': 'info', 'message': f'{family}: 相对角色基线的声学方向不符（fit={score:.3f}），请听审；不影响通过。'})
    if not scores:
        notes.append({'code': 'acoustic-unscored', 'severity': 'info', 'message': '无可比较的角色基线或该族无方向约束；分数为中性占位。'})
    return {'score': round(score, 4), 'features': features, 'notes': notes}
