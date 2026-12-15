"""把分镜翻译为现有舞台可直接消费的工程。"""
from functools import lru_cache
from pathlib import Path

from core import ROOT, LIBRARY, characters
from director import animation_names, apply_animation
from director_ensemble import focus_scenes
import voiceless
from . import model
from .importers import TOP, SCENE_DIRECTIONS, BEAT_DIRECTIONS
from kbs.rules import resolve

MISSING = object()


def project_fields(obj, mapping):
    result = dict(obj.get('legacy', {}))
    for dest,path in mapping.items():
        value = model.get(obj,path.split('.'),MISSING)
        if value is not MISSING:
            result[dest] = value
    return result


@lru_cache(maxsize=512)
def estimate(ja):
    from fish_segments import kana_mora
    return max(.4,round(kana_mora(ja)/4.6,3))


@lru_cache(maxsize=1)
def roles():
    return {c['id']:c for c in characters()}


@lru_cache(maxsize=128)
def animations(outfit):
    return animation_names({'id':outfit})


def cue_time(at,line):
    prefix,_,value = str(at).partition(':')
    pages = line.get('captionCues',[])
    # 2026-11-22：分镜导演常写 start / end，按本句起点、末尾处理
    if str(at) == 'start':
        return 0
    if str(at) == 'end':
        return max(0, float(line.get('audioDuration') or line.get('duration') or 0) - 0.3)
    if prefix == 'page':
        return pages[int(value)-1].get('start',0) if 0 < int(value) <= len(pages) else 0
    if prefix == 'word':
        for seg in line.get('speechSegments',[]):
            for w in seg.get('timingWords',[]):
                if value in w.get('text',''):
                    return seg.get('start',0)+w['start']
        return 0
    return float(value if prefix=='t' else at or 0)


def body(b,line,fields,*,cinema=False):
    expr = fields['face.expr']['value']
    mood = resolve.EXPRESSIONS.get(expr,expr)
    line['emotion'] = mood
    who = roles().get(b['speaker'])
    if who and mood in ('angry','sad','surprised','happy','shy','calm','thinking'):
        auto = {'emotion':mood,'voiceStyle':line.get('voiceStyle','calm')}
        apply_animation(auto,animations(who['defaultOutfit']))
        for k in ('motion','face'):
            if k in auto and line.get(k,'auto') == 'auto':
                line[k] = auto[k]
    if b.get('face',{}).get('overlay') == 'tears' and who and 'face_cry' in animations(who['defaultOutfit']):
        line['face'] = 'face_cry'
    if b.get('act',{}).get('framing'):
        line['actorCues'] = [*line.get('actorCues',[]), {'character':b['speaker'],'framing':b['act']['framing']}]
    listeners = b.get('act',{}).get('listeners')
    if isinstance(listeners, dict) and listeners:
        compiled_listeners = {}
        for cid, st in listeners.items():
            if not isinstance(st, dict):
                continue
            item = dict(st)
            if 'emotion' in item:
                item['emotion'] = resolve.EXPRESSIONS.get(item['emotion'], item['emotion'])
            compiled_listeners[cid] = item
        if compiled_listeners:
            line['actorStates'] = compiled_listeners
    if 'actorCues' in line:
        line['actorCues'] = [dict(c) for c in line['actorCues']]
        for c in line['actorCues']:
            if 'who' in c:
                c['character'] = c.pop('who')
            if 'do' in c:
                cmd = c.pop('do')
                if cmd != 'move':
                    c['preset'] = {'enter':'fade_in','exit':'fade_out'}.get(cmd,cmd)
            if 'x' in c:
                c['toX'] = c.pop('x')
    cam = line.get('camera')
    if cinema and (cam == 'zoom_in' or isinstance(cam,dict) and cam.get('move') == 'push'):
        # A framing cue for the post-recaption planner. Old renderers ignore move.
        line['camera'] = {'move':'push'}
    elif isinstance(cam,dict) and 'move' in cam:
        move = cam['move']
        if move=='shake':
            line['fx'] = [*line.get('fx',[]),'shake']
        if cinema and move=='shake':
            line.pop('camera')
        else:
            line['camera'] = {'duration':cam.get('dur',.75), **({'toPanX':cam.get('to',30)} if move=='pan'
                              else {'fromZoom':1.08 if move=='pull' else 1,'toZoom':cam.get('to',1 if move=='pull' else 1.08)})}
    if 'actingCues' in line:
        cues = []
        for c in line['actingCues']:
            c = dict(c)
            if 'at' in c:
                at = c.pop('at')
                c['cue'] = int(at[5:])-1 if str(at).startswith('page:') else max(0,sum(p['start']<=cue_time(at,line) for p in line.get('captionCues',[]))-1)
            if 'expr' in c:
                expr = c.pop('expr')
                tmp = {'emotion':resolve.EXPRESSIONS.get(expr,expr),'voiceStyle':'calm'}
                # 2026-11-22：AI 可能把动画名（如 face_surp）写进 expr；只有已知情绪才走映射，否则不改画面，避免整场编译崩溃
                if who and tmp['emotion'] in ('angry','sad','surprised','happy','shy','calm','thinking'):
                    apply_animation(tmp,animations(who['defaultOutfit']))
                c.update({k:tmp[k] for k in ('face','motion') if k in tmp})
            cues.append(c)
        line['actingCues'] = cues


def beat_line(sb,scene,b,data):
    fields = resolve.fields(sb,scene,b)
    line = project_fields(b,BEAT_DIRECTIONS)
    line.update(data)
    pages = b['sub'].get('pages')
    if isinstance(pages,list):
        seconds = line.get('duration',line.get('audioDuration',3))
        line['captionCues'] = [{**{k:v for k,v in p.items() if k not in ('at','zh','ja')},
                                'text':p['zh'], **({'sourceJapanese':p['ja']} if 'ja' in p else {})}
                               for p in pages]
        for i,(cue,p) in enumerate(zip(line['captionCues'],pages)):
            cue.setdefault('start',float(p.get('at', i*seconds/max(1,len(pages)))))
        for i,c in enumerate(line['captionCues']):
            c.setdefault('end',line['captionCues'][i+1]['start'] if i+1<len(pages) else seconds)
    if not model.imported(b) or any(v not in ('human',) for v in b.get('_src',{}).values()) or b.get('_lock'):
        body(b,line,fields,cinema=not model.imported(sb) and sb.get('style',{}).get('preset')=='cinema-pure')
    if not model.imported(b):
        for old,short in [('preGap','timing.pre'),('postGap','timing.post'),('voiceProvider','voice.engine'),
                          ('fishText','voice.tags'),('eyeDirection','face.eye')]:
            line[old] = fields[short]['value']
    if b.get('voice',{}).get('whisper'):
        line['voiceStyle'] = 'whispering'
    if 'voice.monologue' in fields and fields['voice.monologue']['value']:
        line.setdefault('voiceReverb',True)
        if not model.imported(b):
            line.setdefault('addressee','self')
    if 'duration' not in line or not model.imported(b) or (line.get('audioDuration') is not None and
            ('timing.post' in b.get('_lock',[]) or b.get('_src',{}).get('timing.post','human')!='human')):
        dur = line.get('audioDuration')
        line['duration'] = round((dur if dur is not None else estimate(b['sub']['ja'])) + line.get('postGap',0),4)
    if 'box' in b.get('style',{}):
        line['dialogueStyle'] = {'theme':b['style']['box']}
    if isinstance(line.get('hideSpeaker'),str):
        line['speakerLabel'] = line.pop('hideSpeaker')
        line['hideSpeaker'] = True
    layout = {k:v for k,v in b['sub'].items() if k in ('position','size')}
    if layout:
        line['captionLayout'] = layout
    return line,fields


def compile_scene(sb,scene,data=None,bgm=None):
    sc = model.select(sb['scenes'],scene) if isinstance(scene,str) else scene
    native = not model.imported(sc)
    result = project_fields(sc,SCENE_DIRECTIONS)
    result['lines'] = []
    records = {}
    if native and bgm is None:
        bgm = resolve.music(sb).get(sc['id'])
    inherited = resolve.scene_fields(sb,sc,bgm)
    for b in sc['beats']:
        line,records[b['id']] = beat_line(sb,sc,b,(data or {}).get(b['id'],{}))
        records[b['id']].update(inherited)
        if native:
            sounds = model.read(LIBRARY/'sounds.json',[]) if line.get('soundCues') else []
            for key in ('musicCues','soundCues'):
                for c in line.pop(key,[]):
                    c = dict(c,lineId=line['id'])
                    if 'stop' in c:
                        result.setdefault('musicDrops',[]).append(dict(lineId=line['id'], duration=c['stop'], offset=c.get('offset',0)))
                        continue
                    if 'id' in c or 'soundId' in c:
                        sid = c.pop('id', None) or c.get('soundId')
                        c.pop('soundId', None)
                        c['url'] = next((s['url'] for s in sounds if s['id']==sid),sid)
                    if 'at' in c:
                        c['offset'] = cue_time(c.pop('at'),line)
                    if 'vol' in c:
                        c['volume'] = c.pop('vol')
                    result.setdefault(key,[]).append(c)
        result['lines'].append(line)
    if not native:
        return [result], records
    if bgm:
        result['bgm'] = bgm
    if 'background' in result and not result['background'].startswith('/media/'):
        key = result['background'].removeprefix('bg:')
        result['background'] = next((bg['url'] for bg in model.read(LIBRARY/'backgrounds.json',[]) if key in (bg['id'],bg['name'])),key)
    result.setdefault('transition',{'type':'stripes','duration':.75})
    if 'dur' in result['transition']:
        t = dict(result['transition'])
        t['duration'] = t.pop('dur')
        result['transition'] = t
    if 'bgFilter' in result:
        result['bgFilter'] = [{'type':'blackout','alpha':.60} if f=='blackout' else f for f in result['bgFilter']]
    if not result["lines"]:
        return [result], records
    windows = focus_scenes(result,roles())
    windows[0]['id'] = sc['id']
    for window in windows:
        for actor in window['cast']:
            visual = sb.get('cast',{}).get(actor['character'],{}).get('visual','')
            if visual.startswith('silhouette:'):
                actor.update(type='silhouette',silhouette=visual.split(':',1)[1])
    return windows,records


def build(sb,measured):
    project = project_fields(sb,TOP)
    # 旧工程未保存的默认值不补写到导出物。
    if model.imported(sb) and 'voiceEngine' not in sb['_src']:
        project.pop('ttsProvider',None)
    if not model.imported(sb) or sb.get('style',{}).get('preset'):
        project.update(version=2,showDialogue=True,dialogueStyle=resolve.style(sb)['dialogue'],
                       performancePlugin={'enabled':True,'bodyPolicy':'caption-cued','stageMotion':True,'microActing':True})
    perf = sb.get('performance')
    if isinstance(perf, dict):
        plugin = project.setdefault('performancePlugin', {})
        for k in ('listenerPersist', 'actingPresets'):
            if k in perf:
                plugin[k] = bool(perf[k])
    project['scenes'] = []
    resolved = {}
    selection = resolve.music(sb) if any(not model.imported(s) for s in sb['scenes']) else {}
    for sc in sb['scenes']:
        scenes,resolved[sc['id']] = compile_scene(sb,sc,measured,selection.get(sc['id']))
        project['scenes'].extend(scenes)
    if project.get('voicelessSpeakers'):
        voiceless.prepare(project)
    return project,resolved


def publish(folder,sb=None,measured=None):
    with model.guard(folder):
        sb = sb or model.read(folder/'storyboard.json')
        if sb['id'] != folder.name:
            raise ValueError('作品目录与 ID 不一致')
        root = folder.parent.parent
        target = root/'projects'/(sb['id']+'.json')
        if target.exists() and not (folder/'storyboard.json').is_file():
            raise ValueError('同名旧工程受到保护')
        project,resolved = build(sb,model.read(folder/'takes/measured.json',{}) if measured is None else measured)
        model.write(folder/'resolved.json',resolved)
        if model.read(target)!=project:
            model.write(target,project)
        return project
