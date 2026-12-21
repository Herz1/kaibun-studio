"""Dialogue-first mix and scene-sized SFX stems; no extra music or voices hidden in SFX."""
from pathlib import Path
from core import asset_path,run,probe_audio,atomic_json

def effect_events(scene, entries, start, end):
    """Resolve the same scene-relative and line-relative cues for mix and score."""
    by_id = {e['data']['id']: e for e in entries}
    cues = ([{'url': scene['se']}] if scene.get('se') else []) + scene.get('soundCues', [])
    events = []
    for cue in cues:
        if not cue.get('url'):
            continue
        entry = by_id.get(cue.get('lineId'))
        if cue.get('lineId') and entry is None:
            continue
        anchor = entry['start'] if entry and cue.get('anchor') != 'scene' else start
        if entry and cue.get('anchor') == 'speech-end':
            line = entry['data']
            anchor += min(entry['end'] - entry['start'], float(line.get('audioDuration') or
                          max(0, line['duration'] - line.get('postGap', 0))))
        at = max(start, anchor + float(cue.get('offset', 0)))
        volume = max(0, min(1.0 if cue.get('voiceless') else .65, float(cue.get('volume', .3))))  # P 气泡音不受 0.65 上限（2026-12-05）
        if at < end and volume:
            events.append({**cue, 'time': at, 'volume': volume})
    return events


def effect_scene(scene,entries,duration,output):
    from music import normalize
    start = scene['_mixStart']
    events = effect_events(scene, entries, start, start + duration)
    inputs=['-f','lavfi','-t',str(duration),'-i','anullsrc=r=48000:cl=stereo'];filters=['[0:a]asetpts=PTS-STARTPTS[z]'];labels=['[z]']
    for event in events:
        at, volume, maximum = event['time'] - start, event['volume'], event.get('maxSeconds')
        prepared={'previewUrl':event['url']} if event.get('voiceless') else normalize(event['url'],'se');path=asset_path(prepared['previewUrl']);length=min(probe_audio(path),duration-at,float(maximum) if maximum else duration)
        fi=min(float(event.get('fadeIn',.004)),length/2);fo=min(float(event.get('fadeOut',.06)),length);inputs+=['-i',str(path)];n=len(labels);filters.append(f'[{n}:a]atrim=duration={length},asetpts=PTS-STARTPTS,volume={volume},afade=t=in:d={fi},afade=t=out:st={max(0,length-fo)}:d={fo},adelay={round(at*1000)}:all=1[f{n}]');labels.append(f'[f{n}]')
    filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:normalize=0:dropout_transition=0,atrim=duration={duration}[out]')
    run(['ffmpeg','-y','-v','error',*inputs,'-filter_complex',';'.join(filters),'-map','[out]','-ar','48000','-ac','2',str(output)],capture_output=True)

def final_mix(voice,music,effects,output,total,settings):
    duck=settings.get('ducking',False);presence=float(settings.get('musicPresenceDb',-2.8))
    if duck:
        threshold=float(settings.get('threshold',.06));ratio=float(settings.get('ratio',2.5));attack=float(settings.get('attackMs',25));release=float(settings.get('releaseMs',550))
        filters=f'[0:a]asplit=3[v][vm][vf];[1:a]equalizer=f=2300:t=q:w=0.75:g={presence}[eq];[eq][vm]sidechaincompress=threshold={threshold}:ratio={ratio}:attack={attack}:release={release}:detection=rms:link=average[bed];[2:a][vf]sidechaincompress=threshold=0.04:ratio=2:attack=8:release=350:detection=rms[fx];[v][bed][fx]amix=inputs=3:duration=first:normalize=0:dropout_transition=0,alimiter=limit=0.95:latency=1,atrim=duration={total}[out]'
    elif settings.get('stylePreset')=='narcissuu':
        filters=f'[1:a]equalizer=f=2300:t=q:w=0.75:g={presence}[bed];[0:a][bed][2:a]amix=inputs=3:duration=first:normalize=0:dropout_transition=0,alimiter=limit=0.95:latency=1,atrim=duration={total}[out]'
    else:filters=f'[0:a][1:a][2:a]amix=inputs=3:duration=first:normalize=0:dropout_transition=0,alimiter=limit=0.95:latency=1,atrim=duration={total}[out]'
    run(['ffmpeg','-y','-v','error','-i',str(voice),'-i',str(music),'-i',str(effects),'-filter_complex',filters,'-map','[out]','-t',str(total),'-ar','48000','-ac','2',str(output)],capture_output=True,timeout=max(90,total))
    atomic_json(Path(output).with_suffix('.mix.json'),{'seconds':total,'settings':settings,'separateVoiceMusicEffects':True,'filters':filters})
