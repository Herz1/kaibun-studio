"""Reference-calibrated, finite music stems shared by preview and export."""
from __future__ import annotations
import hashlib
import json
import math
import re
from pathlib import Path
from core import LIBRARY, WORK, asset_path, atomic_json, library_index, media_url, probe_audio, read_json, run, scene_times, timeline

LEVELS = LIBRARY / 'audio_levels.json'
REFERENCE_VOLUME = .25
SONG_BELOW_VOICE_DB = 1.0  # bgmSong 场景：歌曲整体响度比对白目标低 1 dB


def targets():
    reference = read_json(WORK / 'reference-audio-calibration.json', {})
    music = float(reference.get('music', {}).get('input_i', -30.2))
    return {'musicBedLufs': music, 'sourceLufs': round(music - 20 * math.log10(REFERENCE_VOLUME), 2),
            'voiceLufs': float(reference.get('speechWithMusic', {}).get('input_i', -17.73)),
            'referenceVolume': REFERENCE_VOLUME, 'crossfade': 2.0}


def loudness(path):
    result = run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(path), '-af',
                  'loudnorm=I=-23:LRA=20:TP=-1.5:print_format=json', '-f', 'null', '-'], capture_output=True)
    error = result.stderr.decode('utf-8', errors='replace') if isinstance(result.stderr, bytes) else result.stderr
    return json.loads(re.findall(r'\{[^{}]+"input_i"[^{}]+\}', error)[-1])


def normalize(url, kind='bgm', *, target_lufs=None):
    path = asset_path(url)
    target = targets()['sourceLufs'] if kind=='bgm' else -24 if kind=='se' else targets()['voiceLufs']
    if target_lufs is not None:
        target = float(target_lufs)
    identity = hashlib.sha256(f'{path}|{path.stat().st_size}|{path.stat().st_mtime_ns}|{target}|loudness-v1'.encode()).hexdigest()[:24]
    name = f'normalized-{identity}.m4a'
    output = WORK / 'audio' / name
    report_path = WORK / 'audio' / (name + '.json')
    if output.is_file() and report_path.is_file():
        return read_json(report_path)
    measured = loudness(path)
    source_i = float(measured['input_i'])
    if not math.isfinite(source_i) or source_i < -60:
        result = {'inputUrl': url, 'previewUrl': url, 'silent': True, 'inputLufs': source_i if math.isfinite(source_i) else None,
                  'seconds': probe_audio(path)}
        atomic_json(report_path, result)
        return result
    setting = f'loudnorm=I={target}:LRA=20:TP=-1.5:measured_I={measured["input_i"]}:measured_LRA={measured["input_lra"]}:measured_TP={measured["input_tp"]}:measured_thresh={measured["input_thresh"]}:offset={measured["target_offset"]}:linear=true'
    run(['ffmpeg', '-y', '-v', 'error', '-i', str(path), '-af', setting, '-ar', '48000', '-ac', '2', '-c:a', 'aac', '-b:a', '192k', str(output)], capture_output=True)
    result = {'inputUrl': url, 'previewUrl': media_url('audio', name), 'inputLufs': source_i,
              'targetSourceLufs': target, 'targetBedLufs': targets()['musicBedLufs'], 'seconds': probe_audio(output), 'silent': False}
    atomic_json(report_path, result)
    if kind in ('bgm','se'):
        from sound_cache import register_cache
        register_cache(output)
    return result


def prepare_library():
    levels = read_json(LEVELS, {})
    for item in library_index()[1]:
        if item['kind'] != 'bgm': continue
        levels[item['url']] = normalize(item['url'])
        atomic_json(LEVELS, levels)
        print('Music calibrated:', item['name'], flush=True)
    return levels


def music_events(project):
    entries, total = timeline(project)
    by_id = {e['data']['id']: e for e in entries}
    events = []
    drops = []
    def add(start, value, volume):
        events.append({'start': start, 'url': '' if value.get('musicMuted') else value.get('url'),
                       'volume': float(value.get('volume', volume)),
                       **{k: value[k] for k in ('fadeOut', 'fadeIn', 'hardCut', 'stopBefore') if k in value},
                       # bgmSong：本场 BGM 是“主角歌曲”（如 ED），按对白响度播放而非垫乐响度
                       **({'song': True} if value.get('bgmSong') else {})})
    def drop(start, value):
        duration = float(value.get('duration', value.get('seconds', 0)))
        if duration > 0:
            drops.append({'start': max(0, start), 'end': min(total, start + duration),
                          'fadeOut': float(value.get('fadeOut', .08)), 'hardCut': bool(value.get('hardCut', False))})
    continuous = project.get('continuousMusic', True)
    for span in scene_times(project):
        scene = project['scenes'][span['scene']]
        if scene.get('bgm') or scene.get('musicMuted') or not continuous:
            add(span['start'], {**scene, 'url': scene.get('bgm')}, scene.get('bgmVolume', REFERENCE_VOLUME))
        for cue in scene.get('musicCues', []):
            entry = by_id.get(cue.get('lineId'))
            start = entry['start'] + float(cue.get('offset', 0)) if entry else span['start'] + float(cue.get('at', 0))
            add(max(span['start'], min(span['end'], start)), cue, scene.get('bgmVolume', REFERENCE_VOLUME))
        for value in scene.get('musicDrops', []):
            entry = by_id.get(value.get('lineId'))
            drop((entry['start'] if entry else span['start']) + float(value.get('offset', 0)), value)
        for line in scene['lines']:
            entry = by_id[line['id']]
            for value in line.get('musicDrops', []): drop(entry['start'] + float(value.get('offset', 0)), value)
    events = sorted({round(e['start'], 6): e for e in events}.values(), key=lambda e: e['start'])
    preset = project.get('stylePreset') == 'narcissuu'
    if preset:
        settings = project['audio']['bgmTransition']
        for previous, event in zip(events, events[1:]):
            if event['url'] and previous['url'] != event['url']:
                event.setdefault('fadeIn', 0 if event.get('hardCut') else settings['fadeIn'])
                if previous['url']:
                    gap = min(event['start']-previous['start'],event.get('stopBefore',settings['gap']))
                    drop(event['start']-gap, {'duration':gap,'fadeOut':0 if event.get('hardCut') else settings['fadeOut'],
                                               'hardCut':event.get('hardCut',False)})
    if continuous:
        first = next((e for e in events if e['url'] and e['volume'] > 0), None)
        if first and (not events or events[0]['start'] > 0):
            events.insert(0, {**first, 'start': 0})
    # Evaluate the underlying score at every boundary. Overlapping drops stay
    # silent and a cue during a drop becomes the correct score on restoration.
    if drops:
        boundaries = sorted({e['start'] for e in events} | {d[k] for d in drops for k in ('start', 'end')})
        masked = []
        for at in boundaries:
            if at >= total: continue
            base = next((e for e in reversed(events) if e['start'] <= at), {'url': '', 'volume': 0})
            active = [d for d in drops if d['start'] <= at < d['end']]
            event = {**base, 'start': at}
            if active: event.update(url='', musicMuted=True, fadeOut=min(d['fadeOut'] for d in active), hardCut=any(d['hardCut'] for d in active))
            elif any(d['end'] == at for d in drops): event.update(fadeIn=event.get('fadeIn',settings['fadeIn']) if preset else .08)
            masked.append(event)
        events = masked
    merged = []
    for event in events:
        event['volume'] = max(0, min(1.0 if event.get('song') else .6, event['volume']))
        if merged and event['url'] == merged[-1]['url'] and event['volume'] == merged[-1]['volume'] and not any(k in event for k in ('hardCut','fadeOut','fadeIn')): continue
        merged.append(event)
    for index, event in enumerate(merged):
        event['end'] = merged[index + 1]['start'] if index + 1 < len(merged) else total
    return merged


def event_envelope(events, index, total, crossfade=2):
    """Finite support and fades; silence boundaries never receive overlap."""
    event = events[index]
    before = events[index-1] if index else None
    after = events[index+1] if index+1 < len(events) else None
    audible = lambda e: bool(e and e.get('url') and e.get('volume', 0) > 0)
    overlap = min(crossfade / 2, max(.01, (event['end'] - event['start']) / 4))
    incoming = event.get('hardCut') or 'fadeIn' in event or 'fadeOut' in event or not audible(before)
    outgoing = (after or {}).get('hardCut') or any(k in (after or {}) or k in event for k in ('fadeOut',)) or not audible(after)
    start = max(0, event['start'] - (overlap if index and not incoming else 0))
    end = min(total, event['end'] + (overlap if after and not outgoing else 0))
    length = end-start
    fade_in = 0 if not index or event.get('hardCut') else min(length/2, float(event.get('fadeIn', overlap*2)))
    fade_out = 0 if (after or {}).get('hardCut') else min(length/2 if after else length, float((after or {}).get('fadeOut', event.get('fadeOut', overlap*2 if after else 1.5))))
    return start, end, fade_in, fade_out


def loop_clip(url, duration, output, crossfade=2):
    """Use only finite inputs in framesync, including at loop boundaries."""
    path = asset_path(url)
    source_duration = probe_audio(path)
    fade = min(crossfade, source_duration / 4)
    count = max(1, math.ceil((duration - fade) / (source_duration - fade)))
    inputs = ['-i', str(path)] * count
    filters = [f'[{i}:a]aresample=48000,asetpts=PTS-STARTPTS[a{i}]' for i in range(count)]
    previous = 'a0'
    for i in range(1, count):
        filters.append(f'[{previous}][a{i}]acrossfade=d={fade}:c1=qsin:c2=qsin[j{i}]')
        previous = f'j{i}'
    filters.append(f'[{previous}]atrim=duration={duration},asetpts=PTS-STARTPTS[out]')
    script = Path(output).with_suffix('.filters.txt')
    script.write_text(';'.join(filters), 'utf-8')
    run(['ffmpeg', '-y', '-v', 'error', *inputs, '-filter_complex', ';'.join(filters), '-map', '[out]', '-t', str(duration), '-ar', '48000', '-ac', '2', str(output)], capture_output=True, timeout=max(60, duration))


def music_stem(project, output, folder):
    total = timeline(project)[1]
    events = music_events(project)
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    pieces = []
    report = {'targets': targets(), 'seconds': total, 'events': events, 'coverage': [], 'method': 'normalized sources, equal-power crossfades, finite loop clips; no per-scene restart'}
    for index, event in enumerate(events):
        if not event['url'] or event['volume'] <= 0: continue
        preset = project.get('stylePreset') == 'narcissuu'
        audio = project.get('audio',{})
        target = audio['voiceTargetLufs'] + audio['musicBedOffsetDb'] - 20*math.log10(.21) if preset else None
        if event.get('song'):
            target = targets()['voiceLufs'] - SONG_BELOW_VOICE_DB
        prepared = normalize(event['url'], target_lufs=target) if preset or event.get('song') else normalize(event['url'])
        if prepared.get('silent'): raise ValueError('所选 BGM 是静音占位文件，请更换音乐')
        start, end, fade_in, fade_out = event_envelope(events, index, total, audio['crossfade'] if preset else targets()['crossfade'])
        length = end - start
        if length <= 0.02: continue
        clip = folder / f'loop-{index:03}.wav'
        loop_clip(prepared['previewUrl'], length, clip)
        chain = f'volume={event["volume"]}'
        if start > 0 and fade_in > 0: chain += f',afade=t=in:d={fade_in}:curve=qsin'
        if fade_out > 0:
            curve = ':curve=qsin' if end < total else ''
            chain += f',afade=t=out:st={max(0,length-fade_out)}:d={fade_out}{curve}'
        target = folder / f'event-{index:03}.wav'
        run(['ffmpeg', '-y', '-v', 'error', '-i', str(clip), '-af', chain, str(target)], capture_output=True)
        clip.unlink()
        placed_start=round(start*1000)/1000
        pieces.append((target, placed_start, placed_start+length))
        report['coverage'].append({'start': start, 'end': end, 'url': event['url']})
    # Use short contiguous windows. Global adelay buffers on many long tracks
    # otherwise grow with the full-film time and can consume several GB of RAM.
    batches = []
    window_seconds=120.0
    for window_index in range(math.ceil(total/window_seconds)):
        window_start=window_index*window_seconds;window_end=min(total,window_start+window_seconds);window_length=window_end-window_start
        inputs = ['-f','lavfi','-t',str(window_length),'-i','anullsrc=r=48000:cl=stereo']
        filters = ['[0:a]asetpts=PTS-STARTPTS[z]']; labels = ['[z]']
        for path,start,source_end in pieces:
            if source_end<=window_start or start>=window_end:continue
            i=len(labels);trim_start=max(0,window_start-start);trim_end=min(source_end-start,window_end-start);delay=max(0,start-window_start)
            inputs += ['-i', str(path)]
            filters.append(f'[{i}:a]atrim=start={trim_start}:end={trim_end},asetpts=PTS-STARTPTS,adelay={round(delay*1000)}:all=1[b{i}]'); labels.append(f'[b{i}]')
        filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:normalize=0:dropout_transition=0,atrim=duration={window_length}[out]')
        target = folder / f'window-{window_index:03}.wav'
        run(['ffmpeg','-y','-v','error',*inputs,'-filter_complex',';'.join(filters),'-map','[out]',str(target)], capture_output=True, timeout=180)
        batches.append(target)
    if not batches:
        run(['ffmpeg','-y','-v','error','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t',str(total),str(output)],capture_output=True)
    elif len(batches)==1:
        import shutil
        shutil.copyfile(batches[0],output)
    else:
        listing=folder/'windows-concat.txt';listing.write_text(''.join("file '"+p.resolve().as_posix().replace("'","'\\''")+"'\n" for p in batches),'utf-8')
        run(['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(listing),'-c','copy',str(output)],capture_output=True,timeout=max(90,total))
    report['renderWindowSeconds']=window_seconds
    atomic_json(folder / 'music-report.json', report)
    return report


if __name__ == '__main__': prepare_library()
