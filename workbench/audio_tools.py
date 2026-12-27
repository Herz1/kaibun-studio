from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import struct
import threading
import time
from pathlib import Path

from core import CONFIG, LIBRARY, WORK, asset_path, media_url, probe_audio, read_json, run
from voice_routing import resolve_voice
from voiceless import is_voiceless, prepare as prepare_voiceless
_speech_locks={}
_speech_locks_guard=threading.Lock()


def voice_playback(line):
    """A reversible mix-only derivative; dry TTS fingerprints remain untouched."""
    from music import normalize
    url = line.get('audioPlayback') or normalize(line['audio'], 'voice')['previewUrl']
    if not line.get('voiceReverb'): return url
    path = asset_path(url)
    if path.name.startswith('voice-reverb-'): return url
    recipe = 'aecho=0.8:0.85:38:0.18'
    identity = hashlib.sha256(f'{path}|{path.stat().st_size}|{path.stat().st_mtime_ns}|{recipe}|v1'.encode()).hexdigest()[:24]
    name = 'voice-reverb-' + identity + '.wav'
    target = WORK / 'audio' / name
    with _speech_locks_guard: lock = _speech_locks.setdefault(name, threading.RLock())
    with lock:
        if not target.is_file():
            temp = target.with_suffix('.partial.wav')
            try:
                run(['ffmpeg', '-y', '-v', 'error', '-i', str(path), '-af', recipe,
                     '-t', str(probe_audio(path)), '-ar', '48000', '-ac', '2', str(temp)], capture_output=True)
                os.replace(temp, target)
            finally: temp.unlink(missing_ok=True)
    return media_url('audio', name)


def envelope(path):
    raw = run(['ffmpeg', '-v', 'error', '-i', str(path), '-t', '300', '-ac', '1', '-ar', '8000', '-f', 's16le', '-'], capture_output=True).stdout
    n = len(raw) // 2
    samples = struct.unpack('<' + str(n) + 'h', raw[:n*2])
    values = []
    for start in range(0, n, 320):
        chunk = samples[start:start+320]
        values.append(round(min(1, math.sqrt(sum(s*s for s in chunk)/max(1, len(chunk))) / 4500), 3))
    return values


def audio_route(line, provider='edge', voice=None, default_voice=None):
    provider=line.get('voiceProvider') or provider
    if provider not in ('edge', 'irodori', 'fish'):
        raise ValueError('不支持的配音引擎')
    text = line.get('text', '').strip()
    if not text:
        raise ValueError('请先输入台词')
    if len(text) > 2000:
        raise ValueError('配音单句请控制在 2000 字以内')
    refs, character, mode, reference = [], None, 'generic', ''
    if provider != 'edge':
        character, mode = resolve_voice(line, default_voice)
    model = CONFIG['edge_voice'] if provider == 'edge' else 'irodori-tts'
    speech_text = text
    style = ''
    if provider == 'irodori':
        folder = LIBRARY / 'voices' / character['id']
        profile = read_json(LIBRARY / 'voice_profiles.json', {}).get(character['id'], {})
        profile_refs = [LIBRARY / 'voices' / f for f in profile.get('files') or []
                        if (LIBRARY / 'voices' / f).is_file()]
        refs = profile_refs or sorted(folder.glob('*.wav'))
        if line.get('memoryDelivery') and line.get('speechReferences'):
            refs=[Path(item['path']).resolve() for item in line['speechReferences']]
            if any(not p.is_relative_to(LIBRARY.resolve()) or p.suffix.lower()!='.wav' or not p.is_file() for p in refs):
                raise ValueError('原作记忆参考必须是本机素材库中已核验的WAV')
        if not refs:
            raise ValueError(character['nameZh'] + '还没有参考音频，请先导入或同步')
        from speech_annotation import annotate,normalize_japanese
        from rhythm import speech_rate
        style_data=annotate(line);style=style_data['style'];speech_text=normalize_japanese(line.get('speechReading') or text)
        descriptions={'crying':'涙をこらえて悲しそうに、言葉を丁寧に区切って話す。','sad':'静かに悲しみを込めて話す。','worried':'不安そうに問いかけ、重要な言葉は丁寧に話す。','angry':'感情を強く込めて、はっきり怒って話す。','surprised':'驚いて、短い間を置きながら話す。','relaxed':'ほっと安心して、優しくゆっくり話す。','embarrassed':'恥ずかしそうに、柔らかく話す。','happy':'明るく嬉しそうに、自然に話す。'}
        caption=line.get('deliveryCaption') or '若い女性の自然で明瞭な日本語。'+descriptions.get(style,'落ち着いて自然に話す。')
        annotation={'version':'irodori-caption-v4','prosody':{'caption':caption,'num_steps':40,'duration_scale':round(1/speech_rate(line,text),3),'decode_mode':'sequential'},'style':style}
        if line.get('memoryDelivery'):annotation['version']='irodori-memory-delivery-v7'
        if line.get('speechSeconds') is not None:
            annotation['prosody'].update(seconds=max(.7,min(35,float(line['speechSeconds']))),duration_scale=1.0)
    elif provider == 'fish':
        from fish_audio import FISH_MODEL, voice_ids
        model = FISH_MODEL
        reference = voice_ids().get(character['id'])
        if not reference:
            raise ValueError(character['nameZh'] + '没有 Fish 音色映射')
        from speech_annotation import annotate
        annotation=annotate({**line,'text':line.get('speechReading') or text});style=annotation['style'];speech_text=annotation['taggedText']
    else:annotation=None
    if provider=='edge':annotation=None
    identity = '|'.join([speech_text, provider, voice or model, character['id'] if character else '', reference, str([(p.name, p.stat().st_mtime_ns) for p in refs]),json.dumps(annotation['prosody'],sort_keys=True) if annotation else '',annotation['version'] if annotation else ''])
    if line.get('audioTake'): identity+='|take:'+str(max(0,int(line['audioTake'])))
    if provider in ('fish','irodori') and not line.get('_speechUnit'):identity+='|punctuation-stitch-v3'
    preflight=None
    if provider in ('fish','irodori') and not line.get('_speechUnit'):
        from speech_preflight import build_speech_plan,assert_preflight
        preflight=build_speech_plan(line,provider);assert_preflight(preflight);identity+='|'+preflight['digest']
    content_fingerprint=hashlib.sha256(identity.encode()).hexdigest()[:24]
    if line.get('speechPauseBudget')=='edge-budget-v8' and not line.get('_speechUnit'):identity+='|edge-budget-and-semantic-captions-v8'
    name = hashlib.sha256(identity.encode()).hexdigest()[:24] + '.wav'
    return {'character': character['id'] if character else None, 'name': character['nameZh'] if character else '通用日语音色', 'mode': mode, 'model': model, 'refs': refs, 'fingerprint': name[:-4], 'contentFingerprint':content_fingerprint,'speechText': speech_text, 'style': style,'annotation':annotation,'preflight':preflight,'provider':provider}


def synthesize(line, provider='edge', voice=None, default_voice=None):
    route=audio_route(line,provider,voice,default_voice)
    with _speech_locks_guard:lock=_speech_locks.setdefault(route['fingerprint'],threading.RLock())
    with lock:return _synthesize(line,route['provider'],voice,default_voice)


def _synthesize(line, provider='edge', voice=None, default_voice=None):
    if provider in ('fish','irodori') and not line.get('_speechUnit'):
        from performance_audio import synthesize_line
        return synthesize_line(line,voice,default_voice,provider)
    route = audio_route(line, provider, voice, default_voice)
    text = route['speechText']
    name = route['fingerprint'] + '.wav'
    path = WORK / 'audio' / name
    cache_hit=path.exists();generation_seconds=0
    if not path.exists():
        raw = path.with_suffix('.source')
        temp = path.with_suffix('.partial.wav')
        try:
            if provider == 'edge':
                import edge_tts
                asyncio.run(edge_tts.Communicate(text, voice or CONFIG['edge_voice']).save(str(raw)))
            elif provider == 'irodori':
                import requests
                url = CONFIG['irodori_url'].rstrip('/') + '/v1/audio/speech'
                request_started=time.perf_counter();response = requests.post(url, json={'model': 'irodori-tts', 'input': text, 'response_format': 'wav', 'irodori': {'ref_wavs': [str(p) for p in route['refs']],**route['annotation']['prosody'],'seed':int(line.get('audioTake',0))+1357}}, timeout=600);generation_seconds=time.perf_counter()-request_started
                if not response.ok:
                    raise ValueError('Irodori 返回错误：' + response.text[:500])
                raw.write_bytes(response.content)
            elif provider == 'fish':
                from fish_audio import request_audio
                request_started=time.perf_counter();payload=request_audio(text, route['character'],prosody=route['annotation']['prosody']);generation_seconds=time.perf_counter()-request_started;raw.write_bytes(payload)
            run(['ffmpeg', '-y', '-v', 'error', '-i', str(raw), '-ac', '1', '-ar', '48000', str(temp)], capture_output=True)
            probe_audio(temp)
            os.replace(temp, path)
        finally:
            raw.unlink(missing_ok=True)
            temp.unlink(missing_ok=True)
    duration = probe_audio(path)
    values = envelope(path)
    from music import normalize
    level=normalize(media_url('audio', name),'voice') if not line.get('_speechUnit') else {'previewUrl':media_url('audio',name),'inputLufs':None}
    return {'audio': media_url('audio', name), 'audioPlayback':level['previewUrl'],'audioInputLufs':level['inputLufs'],'audioTargetLufs':level.get('targetSourceLufs'), 'audioDuration': round(duration, 3), 'duration': round(duration + float(line.get('postGap', .2)), 3), 'envelope': values, 'audioProvider': provider, 'audioVoiceCharacter': route['character'], 'audioVoiceName': route['name'], 'audioModel': route['model'], 'audioFingerprint': route['fingerprint'], 'audioVoiceStyle': route['style'],'audioTaggedText':route['speechText'],'audioAnnotationVersion':route['annotation']['version'] if route['annotation'] else None,'audioProsody':route['annotation']['prosody'] if route['annotation'] else None,'audioCacheHit':cache_hit,'audioGenerationSeconds':round(generation_seconds,3)}


def speech_plan(project, provider):
    result, errors = [], []
    for si, scene in enumerate(project['scenes']):
        for li, line in enumerate(scene['lines']):
            if is_voiceless(project, line):
                continue
            if project.get('stylePreset')=='narcissuu' and line.get('skipTts'):continue
            if line.get('lockedAudio') and line.get('audio') and asset_path(line['audio']).is_file():
                result.append({'scene':si,'line':li,'lineId':line['id'],'character':None,'name':line.get('audioVoiceName','预录音频'),'mode':'locked','model':line.get('audioModel','recorded'),'fingerprint':line.get('audioFingerprint','locked'),'current':True,'locked':True})
                continue
            if not line.get('text', '').strip():
                continue
            try:
                route = audio_route(line, provider, default_voice=project.get('defaultVoiceCharacter'))
                continuity_current=line.get('speechContinuity',{}).get('version')=='voice-edge-pause-budget-v8' and line.get('audioPostprocessReview',{}).get('keptSpeechSamplesVerified') and line.get('sourceAudioFingerprint')==route['contentFingerprint']
                result.append({'scene': si, 'line': li, 'lineId': line['id'], 'character': route['character'], 'name': route['name'], 'mode': route['mode'], 'model': route['model'], 'provider':route['provider'], 'preflight':route['preflight'], 'fingerprint': route['fingerprint'], 'current': bool(line.get('audio')) and (line.get('audioFingerprint') == route['fingerprint'] or continuity_current)})
            except ValueError as exc:
                errors.append(f'场景 {si+1} 第 {li+1} 句：{exc}')
    if errors:
        raise ValueError('\n'.join(errors[:15]))
    return result


def synthesize_project(project, provider, scope='changed', progress=lambda *args: None):
    if scope not in ('changed', 'missing', 'all'):
        raise ValueError('批量配音范围无效')
    prepare_voiceless(project)
    if project.get('performancePlugin',{}).get('captionTiming')=='semantic-pairs-word-time-v8':
        for scene in project['scenes']:
            for line in scene['lines']:
                if not line.get('lockedAudio') and not is_voiceless(project, line):line['speechPauseBudget']='edge-budget-v8'
    plan = speech_plan(project, provider)
    # Resolve every speaker before sending any external request.
    if any(item.get('provider') == 'fish' for item in plan):
        from fish_audio import api_key
        api_key()
    generated = reused = 0
    for i, item in enumerate(plan):
        line = project['scenes'][item['scene']]['lines'][item['line']]
        if item.get('locked'):
            reused += 1
            continue
        if (scope == 'changed' and item['current']) or (scope == 'missing' and line.get('audio')):
            reused += 1
            continue
        progress(f'配音 {i+1}/{len(plan)} · {item["name"]}', i/max(1,len(plan)))
        line.update(synthesize(line, provider, default_voice=project.get('defaultVoiceCharacter')))
        generated += 1
    return {'project': project, 'generated': generated, 'reused': reused, 'plan': plan}


def mix_project(project, destination):
    """Mix one scene at a time, so long scripts stay below Windows command limits."""
    from core import timeline, scene_times
    entries, total = timeline(project)
    folder = Path(destination).parent / 'mix-scenes'
    folder.mkdir(parents=True, exist_ok=True)
    tracks=[];effect_tracks=[]
    for span in scene_times(project):
        scene = project['scenes'][span['scene']]
        lines=[e for e in entries if e['scene']==span['scene']]
        duration=span['end']-span['start']
        inputs=['-f','lavfi','-t',str(duration),'-i','anullsrc=r=48000:cl=stereo']
        filters=[f'[0:a]atrim=duration={duration},asetpts=PTS-STARTPTS[a0]']
        labels=['[a0]']
        def add_audio(url,at,length,volume=1,loop=False,fade=0):
            if not url or length<=0:return
            path=asset_path(url)
            if not path.is_file():raise ValueError('声音素材缺失：'+path.name)
            index=len(labels)
            if loop:
                # Feed the mixer a finite PCM clip. Infinite demuxer loops combined
                # with framesync can stall near EOF on some Windows FFmpeg builds.
                prepared=folder/f'music-{span["scene"]:04}-{index:03}.wav'
                run(['ffmpeg','-y','-v','error','-stream_loop','-1','-i',str(path),'-t',f'{length:.6f}','-ar','48000','-ac','2',str(prepared)],capture_output=True,timeout=60)
                path=prepared
            inputs.extend(['-t',str(length),'-i',str(path)])
            chain=f'[{index}:a]atrim=0:{length},asetpts=PTS-STARTPTS,volume={volume}'
            if fade:
                f=min(fade,length/3)
                chain+=f',afade=t=in:d={f},afade=t=out:st={max(0,length-f)}:d={f}'
            chain+=f',adelay={round(at*1000)}:all=1[a{index}]'
            filters.append(chain);labels.append(f'[a{index}]')
        for entry in lines:
            if entry['data'].get('audio') and not is_voiceless(project, entry['data']):
                from music import normalize
                line=entry['data']
                voice=voice_playback({'voiceReverb': scene.get('voiceReverb', project.get('voiceReverb', False)), **line})
                add_audio(voice,entry['start']-span['start'],entry['end']-entry['start'])
        by_id={e['data']['id']:e for e in lines}
        from mixing import effect_scene
        fx_target=folder/f'fx-{span["scene"]:04}.wav'
        effect_scene({**scene,'_mixStart':span['start']},lines,duration,fx_target);effect_tracks.append(fx_target)
        target=folder/f'{span["scene"]:04}.wav'
        if not inputs:
            run(['ffmpeg','-y','-v','error','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t',str(duration),str(target)],capture_output=True)
        else:
            filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95:latency=1,atrim=duration={duration}[out]')
            run(['ffmpeg','-y','-v','error',*inputs,'-filter_complex',';'.join(filters),'-map','[out]','-t',str(duration),'-ar','48000','-ac','2',str(target)],capture_output=True,timeout=max(60,duration))
        tracks.append(target)
    concat=folder/'concat.txt'
    concat.write_text(''.join("file '"+p.resolve().as_posix().replace("'", "'\\''")+"'\n" for p in tracks),'utf-8')
    voice_stem=folder/'voice-stem.wav'
    run(['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(concat),'-c','copy',str(voice_stem)],capture_output=True)
    fx_concat=folder/'effects-concat.txt';fx_concat.write_text(''.join("file '"+p.resolve().as_posix().replace("'", "'\\''")+"'\n" for p in effect_tracks),'utf-8');effect_stem=folder/'effects-stem.wav'
    run(['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(fx_concat),'-c','copy',str(effect_stem)],capture_output=True)
    from music import music_stem
    bed=folder/'music-stem.wav'
    music_stem(project,bed,folder/'music')
    from mixing import final_mix
    final_mix(voice_stem,bed,effect_stem,destination,total,project.get('mixSettings',{}))
    return destination
