"""Read-only conversion to the vendored ShinyColorsDB EventViewer track format."""
from __future__ import annotations

import copy
import csv
import io
import re
import shutil
from pathlib import Path

import core
import game_bg


def vendor_eventviewer():
    source = Path(core.CONFIG.get('eventviewer_source') or
                  core.ROOT.parent/'reference/ShinyColorsDB-EventViewer')
    target = core.WORK / 'vendor/eventviewer'
    if not (source / 'main.html').is_file():
        raise FileNotFoundError('本机缺少 EventViewer；请将 eventviewer_source 指向包含 main.html 的本地目录')
    target = core.contained(core.WORK / 'vendor', target)
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    for path in source.rglob('*'):
        if path.is_symlink():
            raise ValueError('第三方副本不接受符号链接')
        if path.is_file() and '.git' not in path.relative_to(source).parts:
            dest = core.contained(target, path.relative_to(source))
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists() or dest.read_bytes() != path.read_bytes():
                shutil.copy2(path, dest)
            count += 1
    return {'directory': str(target), 'files': count, 'url': '/adv-preview.html',
            'notice': '上游无许可证，仅本地自用；副本在 work/，不随项目分发。'}


def _bg_id(scene, backgrounds):
    return game_bg.resolve_background(scene, backgrounds)['gameBg']


def _jp_pages(text, starts, duration, segments):
    """Keep all original characters; time alignment prefers matching segment text."""
    cuts = [0]
    anchors = []
    cursor = 0
    for segment in segments:
        piece = segment.get('text', '')
        found = text.find(piece, cursor) if piece else -1
        if found >= 0:
            anchors.append((float(segment.get('start', 0)), found))
            cursor = found + len(piece)
    for start in starts[1:]:
        anchor = next((position for at, position in anchors if abs(at - start) < .15), None)
        cut = anchor if anchor is not None else round(len(text) * start / max(.001, duration))
        cuts.append(max(cuts[-1], min(len(text), cut)))
    cuts.append(len(text))
    return [text[a:b] for a, b in zip(cuts, cuts[1:])]


def tracks(project, scene_index):
    if type(scene_index) is not int or not 0 <= scene_index < len(project.get('scenes', [])):
        raise ValueError('scene 为从 0 开始的有效场景序号')
    scene = project['scenes'][scene_index]
    backgrounds = core.read_json(core.LIBRARY / 'backgrounds.json', [])
    chars = {c['id']: c for c in core.characters()}
    names = {k: v.get('short') or v['name'] for k, v in chars.items()}
    names.update(producer='プロデューサー', president='天井努', narrator='off')
    entries, _ = core.timeline(project)
    timings = {e['data']['id']: e for e in entries if e['scene'] == scene_index}
    scene_time = next((s for s in core.scene_times(project) if s['scene'] == scene_index), {'start': 0, 'end': 0})
    result, frame_map, unmapped, translated = [], [], [], []
    bg_info = game_bg.resolve_background(scene, backgrounds)
    bg = bg_info['gameBg']
    if bg:
        result.append({'bg': bg})
    elif scene.get('background'):
        unmapped.append({'kind': 'background', 'value': scene['background'], 'reason': bg_info['reason']})
    actor_count = mapped_actors = 0
    actors = {}
    for index, actor in enumerate(scene.get('cast', [])):
        actor_count += 1
        outfit = actor.get('outfit') or chars.get(actor.get('character'), {}).get('defaultOutfit', '')
        match = re.fullmatch(r'(stand|stand_costume)/(\d{10})', outfit)
        if not match or actor.get('type') == 'silhouette':
            unmapped.append({'kind': 'outfit', 'character': actor.get('character'), 'value': outfit,
                             'reason': '不是可映射的 stand/stand_costume 十位游戏衣装编号。'})
            continue
        mapped_actors += 1
        label = 'actor-' + str(index)
        actors[actor['character']] = label
        scale = float(actor.get('scale', 1))
        result.append({'charLabel': label, 'charId': match[2], 'charType': 'idols', 'charCategory': match[1],
                       'charPosition': {'x': round(float(actor.get('x', .5)) * 1136, 3),
                                        'y': round(640 + float(actor.get('y', 0)) * 640, 3), 'order': index},
                       'charScale': {'x': -scale if actor.get('flip') else scale, 'y': scale}})
    # Setup frames carry no text; playback immediately proceeds to the first line.
    for line in scene.get('lines', []):
        timing = timings[line['id']]
        duration = float(line.get('duration', 3))
        cues = copy.deepcopy(line.get('captionCues') or [{'start': 0, 'end': duration, 'text': line.get('translation', '')}])
        starts = [max(0, min(duration, float(c.get('start', 0)))) for c in cues]
        starts[0] = 0
        if starts != sorted(starts):
            raise ValueError('字幕页时间未排序：' + line['id'])
        jp = _jp_pages(line.get('text', ''), starts, float(line.get('audioDuration') or duration), line.get('speechSegments') or [])
        for page, cue in enumerate(cues):
            speaker = names.get(line.get('speaker'), line.get('speaker') or 'off')
            frame = {'speaker': speaker, 'text': jp[page] or ' ', 'textFrame': '002' if line.get('speaker') == 'producer' else '001',
                     'textCtrl': True, 'translated_text': cue.get('text', '') or ' ',
                     'waitType': 'time', 'waitTime': max(1, round(((starts[page + 1] if page + 1 < len(starts) else duration) - starts[page]) * 1000))}
            if line.get('hideDialogue'):
                frame['textFrame'] = 'off'
            audio = line.get('audioPlayback') or line.get('audio')
            if audio:
                try:
                    core.asset_path(audio)
                except (ValueError, TypeError):
                    unmapped.append({'kind': 'audio', 'line': line['id'], 'value': audio, 'reason': '仅接受本机 /media 录音 URL。'})
                else:
                    if page == 0:
                        frame['voice'] = audio
            if line.get('speaker') in actors:
                frame['charLabel'] = actors[line['speaker']]
                if line.get('motion'):
                    frame['charAnim1'] = line['motion']
                if line.get('face'):
                    frame['charAnim2'] = line['face']
            frame_map.append({'frame': len(result), 'line': line['id'], 'page': page,
                              'start': timing['start'] + starts[page],
                              'end': timing['start'] + (starts[page + 1] if page + 1 < len(starts) else duration),
                              'audio': audio, 'audioOffset': starts[page]})
            translated.append({'id': str(len(result)), 'name': speaker, 'text': frame['text'], 'trans': frame['translated_text']})
            result.append(frame)
    result.append({'label': 'end'})  # Required by recursive asset preloading.
    csv_text = io.StringIO(newline='')
    writer = csv.writer(csv_text, lineterminator='\r\n')
    writer.writerow(['id', 'name', 'text', 'trans'])
    for row in translated:
        writer.writerow([row['id'], row['name'], row['text'].replace('\n', '\\n'), row['trans'].replace('\n', '\\n')])
    return {'project': project['id'], 'scene': scene_index, 'sceneStart': scene_time['start'], 'sceneEnd': scene_time['end'],
            'tracks': result, 'frameMap': frame_map, 'translation': {'table': translated}, 'csvText': csv_text.getvalue(),
            'unmapped': unmapped, 'mapping': {'backgrounds': int(bool(scene.get('background'))), 'mappedBackgrounds': int(bool(bg)),
                                            'outfits': actor_count, 'mappedOutfits': mapped_actors},
            'requiresNetwork': True, 'assetOrigin': 'https://viewer.shinycolors.moe'}
