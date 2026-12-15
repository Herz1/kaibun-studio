"""Dialogue without a voice recording, by speaker or by line."""
import unicodedata


DEFAULT_CUE = 'game-se-002-pbubble'  # 原作 ADV 制作人气泡音 voiceProducerDefault（2026-12-05 用户定）
MIN_READING_SECONDS = 1.6
SECONDS_PER_CHARACTER = 0.16
READING_LEAD_SECONDS = 0.6
CUE_GAIN = 0.6  # 原作 002 已做 +16 dB 副本（峰值 -3 dB），混音跳过归一化；0.6 后峰值约 -7 dB，略低于对白峰值
CUE_MAX_SECONDS = 0.35
REACTION_SECONDS = 1.2

RECORDING_FIELDS = {
    'audit', 'envelope', 'lockedAudio', 'wordTimes', 'timingWords', 'speechSegments',
    'fishTake', 'irodoriTake', 'speechContinuity', 'sourceAudioFingerprint',
}


def is_silent_reaction(line):
    return line.get('silentReaction') is True


def is_voiceless(project, line):
    return is_silent_reaction(line) or line.get('speaker') in (project.get('voicelessSpeakers') or ())


def readable_characters(text):
    return sum(char.isalnum() for char in unicodedata.normalize('NFKC', text))


def reading_duration(text):
    return round(max(MIN_READING_SECONDS, readable_characters(text) * SECONDS_PER_CHARACTER
                     + READING_LEAD_SECONDS), 4)


def add_speakers(project, names):
    from core import safe_id
    from voice_routing import resolve_speaker

    speakers = [resolve_speaker(name) or safe_id(name) for name in names]
    project['voicelessSpeakers'] = list(dict.fromkeys([*project.get('voicelessSpeakers', ()), *speakers]))


def cue_url(project):
    from core import asset_path, library_index

    identity = project.get('voicelessCue', DEFAULT_CUE)
    for sound in library_index()[1]:
        if sound['id'] == identity and sound.get('kind') == 'se' and sound.get('url'):
            if asset_path(sound['url']).is_file():
                return sound['url']
    raise ValueError(f'voicelessCue 音效不存在或未下载：{identity}')


def prepare(project):
    """Refresh silent dialogue and its generated scene cues, preserving authored effects."""
    speakers = project.get('voicelessSpeakers') or ()
    scenes = project['scenes']
    url = None
    if speakers and any(line.get('speaker') in speakers and not is_silent_reaction(line)
                        for scene in scenes for line in scene['lines']):
        url = cue_url(project)
    changed = False
    for scene in scenes:
        before = scene.get('soundCues') or []
        cues = [cue for cue in before if cue.get('voiceless') is not True]
        for line in scene['lines']:
            if not is_voiceless(project, line):
                continue
            from caption_v9 import caption_plan

            reaction = is_silent_reaction(line)
            duration = REACTION_SECONDS if reaction else reading_duration(line.get('text') or '')
            pages, alignment = caption_plan({**line, 'duration': duration}, voiceless=True)
            fields = dict(duration=duration, captionCues=pages, captionAlignment=alignment,
                          captionProject=project['id'])
            for key in list(line):
                if key.startswith('audio') or key in RECORDING_FIELDS:
                    del line[key]
                    changed = True
            if any(line.get(key) != value for key, value in fields.items()):
                line.update(fields)
                changed = True
            if not reaction:
                cues.append(dict(url=url, lineId=line['id'], offset=0.0, volume=CUE_GAIN,
                                 maxSeconds=CUE_MAX_SECONDS, voiceless=True, reason='无声对白提示音'))
        if before != cues:
            scene['soundCues'] = cues
            changed = True
    if url is not None and 'voicelessCue' not in project:
        project['voicelessCue'] = DEFAULT_CUE
        changed = True
    return changed
