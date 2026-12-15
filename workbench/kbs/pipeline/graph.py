"""阶段依赖表。舞台字段参与预览键，不参与语音键。"""
from hashlib import sha1
import json
from speech_readings import normalize_reading
from kbs.rules.resolve import voice
from kbs.sb import model

INPUTS = {'script':('speaker','ja','zh'), 'direct':('script',),
          'voice':('voiceInput',), 'align':('voice','zh','pages'),
          'preview':('align','visual','timing','setting'), 'mix':('orderedAudio','music')}
STAGES = tuple(INPUTS)
AI_CONTRACTS = {'outline':'outline', 'script':'script', 'voicedir':'voice', 'direct':'direct'}
OUTDATED_MESSAGE = '提示词或契约已更新，可重跑'
TECHNICAL_VOICE = frozenset({
    'seed', 'takes', 'model', 'temperature', 'topP', 'top_p', 'top_k',
    'num_steps', 'num_inference_steps', 'guidance_scale', 'guidance_scale_text',
    'guidance_scale_speaker', 'guidance_scale_caption', 'cfg_scale', 'cfg_scale_text',
    'cfg_scale_speaker', 'cfg_scale_caption', 'duration_scale', 'use_ref_text',
    'ref_wavs', 'max_ref_seconds', 'decode_mode', 'context_kv_cache',
    'chosenTake', 'selectedTake', 'take',
})


def voice_parameter_path(path):
    parts = path.split('.')
    return any(left == 'voice' and right in TECHNICAL_VOICE for left,right in zip(parts,parts[1:]))


def production_path(path):
    # The subtitle effect is a presentation setting. Its page alignment invalidation is below.
    return voice_parameter_path(path) or path=='sub.fx' or path.endswith('.sub.fx')


def creative_voice(value):
    if isinstance(value,dict):
        return {k:v for k,v in value.items() if k not in TECHNICAL_VOICE}
    return value


def creative_cast_entry(entry):
    return {k:creative_voice(v) if k=='voice' else v for k,v in entry.items()}


def digest(*values):
    return sha1(json.dumps(values,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def human_fields(obj, members=None, *, collection=None, exclude=(), include_technical=False):
    def in_scope(path):
        kind, _, member = path.partition('.')
        if kind in exclude or not include_technical and production_path(path):
            return False
        if collection and kind not in (collection,'*'):
            return False
        return members is None or kind != 'beats' or not member or member.partition('.')[0] in members

    values = {}
    for path,by in obj.get('_src', {}).items():
        if by == 'human' and in_scope(path):
            value = model_value(obj,path)
            if not include_technical and path.rsplit('.',1)[-1]=='voice':
                value = creative_voice(value)
            if not include_technical and path.rsplit('.',1)[-1]=='sub' and isinstance(value,dict):
                value = {k:v for k,v in value.items() if k!='fx'}
            if not include_technical and path=='cast' and isinstance(value,dict):
                value = {who:creative_cast_entry(c) for who,c in value.items()}
            if not include_technical and path.startswith('cast.') and path.count('.')==1 and isinstance(value,dict):
                value = creative_cast_entry(value)
            values[path] = value
    return sorted(path for path in obj.get('_lock', []) if in_scope(path)), values


def model_value(obj,path):
    # Structural edits are represented by member IDs, never by their generated contents.
    if path.startswith(('scenes.','beats.')):
        return None
    return model.get(obj,path.split('.'))


def ai_inputs(stage,board,brief,outline,scope,*,legacy_mode=False,legacy_voice=False):
    def fields(obj,*args,**kwargs):
        return human_fields(obj,*args,include_technical=legacy_voice,**kwargs)

    if stage == 'outline':
        protection=[]
        for scene in board['scenes']:
            structure=fields(scene,collection='beats')
            edits=[(b['id'],edit) for b in scene['beats'] if any(edit:=fields(b))]
            if any(structure) or edits:
                protection.append((scene['id'],structure,edits))
        return digest(brief, fields(board,collection='scenes'), protection)
    index, scene = next((i,s) for i,s in enumerate(board['scenes']) if s['id']==scope['scene'])
    selection = scope.get('beats')
    beats = [b for b in scene['beats'] if selection is None or b['id'] in selection]
    text = lambda b: (b['id'], b['speaker'], b['sub']['ja'], b['sub']['zh'])
    goals = outline.get('scenes', [])
    goal = goals[index] if index < len(goals) else {}
    next_goal = goals[index+1] if index+1 < len(goals) else {}
    curve = next((v for v in outline.get('curve', []) if v['scene']==index+1), {})
    protection = [fields(board,exclude=() if legacy_mode else ('mode','agents','budget')), fields(scene,selection),
                  [(b['id'],fields(b)) for b in beats]]
    context = [scope, brief]
    if legacy_mode:
        context.append(board.get('mode'))
    context.extend((board.get('style'), scene['title'], goal,
                    scene.get('notes'), [text(b) for b in beats], protection))
    if stage in ('script','direct'):
        prior = board['scenes'][index-1]['beats'][-2:] if index and selection is None else []
        context.extend(([text(b) for b in prior], next_goal.get('purpose'), outline.get('title')))
    if stage == 'script':
        context.extend((index, len(board['scenes']), outline.get('doubleCore'), outline.get('hook'), outline.get('curve')))
    else:
        context.extend((board.get('voiceEngine'), curve, [b.get('notes') for b in beats]))
    if stage == 'voicedir':
        context.append([b.get('voice', {}).get('monologue') for b in beats])
    if stage == 'direct':
        context.append([b.get('voice') if legacy_voice else creative_voice(b.get('voice')) or None for b in beats])
    if not legacy_voice:
        lore = [(b['id'],b['lore']) for b in beats if b.get('lore')]
        if lore or scene.get('lore'):
            context.append((scene.get('lore'),lore))
    return digest(*context)


def protects_script(board,scope):
    scenes = board['scenes'] if scope['scene']=='production' else [
        s for s in board['scenes'] if s['id']==scope['scene']]
    selected = scope.get('beats')
    for scene in scenes:
        beats = [b for b in scene['beats'] if selected is None or b['id'] in selected]
        if human_fields(scene,selected,collection='beats')[1]:
            return True
        for beat in beats:
            path = f"scenes/{scene['id']}/beats/{beat['id']}"
            if any(human_fields(beat)) or any(
                    not production_path(lock) and model.overlaps(lock,'.'.join(keys) or '*')
                    for obj,keys in model.owner(board,path) for lock in obj.get('_lock',[])):
                return True
    return False


def stage_key(stage, context):
    return digest(*(context[k] for k in INPUTS[stage]))


def keys(sb,scene,b,engine=None):
    v=voice(sb,b,engine)
    ja=b['sub']['ja']
    v['tags']=normalize_reading(v['tags'],extended=True)
    voice_input = [normalize_reading(ja,extended=True), v]
    ctx=dict(ja=ja,zh=b['sub']['zh'],speaker=b['speaker'],voiceInput=voice_input,
             pages=b['sub'].get('pages','auto'),timing=b.get('timing',{}),
             visual=[b.get(k) for k in ('face','act','style','sub','notes','legacy')],
             setting=[sb.get('style'),sb.get('cast',{}).get(b['speaker'],{}).get('visual'),scene.get('set')])
    for field in ('persona','personaLabel','addressee'):
        if field in b:
            ctx['visual'].append([field,b[field]])
    result={}
    for stage in STAGES[:-1]:
        result[stage]=ctx[stage]=stage_key(stage,ctx)
    # 字幕动效只触发分页刷新，不改变录音或字幕内容寻址键。
    return result


def inventory(sb, engines=None):
    records={}
    engines=engines or {}
    for sc in sb['scenes']:
        ordered=[]
        for b in sc['beats']:
            cell=keys(sb,sc,b,engines.get(b['id']))
            records[sc['id'],b['id']]=cell
            line=[b['id'],cell['voice'],b.get('timing'),b.get('sfx'),b.get('legacy',{}).get('musicDrops')]
            if 'musicCues' in b:
                line.append(b['musicCues'])
            ordered.append(line)
        records[sc['id'],None]={'mix':stage_key('mix',dict(orderedAudio=ordered,music=[sc.get('music'),sc.get('set'),sc['title']]))}
    return records


def changes(before,after):
    old=inventory(before)
    prior_beats={bid:keys for (_,bid),keys in old.items() if bid}
    result=[]
    for (scene,beat),stages in inventory(after).items():
        prior=prior_beats.get(beat,{}) if beat else old.get((scene,None),{})
        for k,v in stages.items():
            if prior.get(k)!=v:
                result.append(dict(scope={'scene':scene,**({'beat':beat} if beat else {})},stage=k))
    # 同一内容寻址键下，字幕动效仍要求重算这句分页。
    old_fx={b['id']:b['sub'].get('fx') for s in before['scenes'] for b in s['beats']}
    for s in after['scenes']:
        for b in s['beats']:
            entry=dict(scope={'scene':s['id'],'beat':b['id']},stage='align')
            if b['id'] in old_fx and b['sub'].get('fx')!=old_fx[b['id']] and entry not in result:
                result.append(entry)
    return result
