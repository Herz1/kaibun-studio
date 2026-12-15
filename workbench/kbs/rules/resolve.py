"""只补齐缺省创作意图，每个决定均可追踪。"""
from functools import lru_cache
from pathlib import Path
from core import LIBRARY
from kbs.sb import model
from . import casting
import bgm_plan

PRESETS = Path(__file__).parent/'presets'
PUNCT = {'、':.45,'。':.82,'！':.62,'!':.62,'？':.78,'?':.78,'……':1.0}
EXPRESSIONS = {'cold':'thinking','gentle':'calm','yandere':'shy','dark':'angry'}


def leaves(obj, prefix=''):
    for k,v in obj.items():
        key = prefix+'.'+k if prefix else k
        if isinstance(v,dict) and v:
            yield from leaves(v,key)
        else:
            yield key,v


def style(sb):
    preset = model.read(PRESETS/(sb.get('style',{}).get('preset','adv-283')+'.json'))
    explicit = sb.get('style',{})
    dialogue = {**preset['dialogue'], **explicit.get('dialogue',{})}
    if 'speakerBadge' in dialogue:
        dialogue['showSpeakerBadge'] = dialogue.pop('speakerBadge')
    return {**preset, **explicit, 'dialogue':dialogue}


def source(obj, path, default, metadata='_src'):
    sources = obj.get(metadata, {})
    while path:
        if path in sources:
            return sources[path]
        path = path.rpartition('.')[0]
    return default


def scene_fields(sb, scene, bgm):
    inherited = {}
    def add(obj, key, value, reason, owner_path):
        scope = [(obj,key.split('.'))]
        if obj is scene:
            scope.insert(0,(sb,['scenes',scene['id'],*key.split('.')]))
        explicit = model.get(obj,owner_path.split('.')) is not None
        inherited[key] = dict(value=value,source=source(obj,owner_path,'human') if explicit else 'rule',
                              locked=model.locked(scope),reason=source(obj,owner_path,'分镜明确指定','_why') if explicit else reason)
    if not model.imported(sb) or sb['style'].get('preset'):
        for path,value in leaves(style(sb)):
            key = 'style.'+path
            add(sb,key,value,'来自作品的对话框预设',key)
    if not model.imported(scene):
        add(scene,'set.transitionIn',scene.get('set',{}).get('transitionIn',{'type':'stripes','duration':.75}),
            '换场默认使用 0.75 秒彩带转场','set.transitionIn')
        add(scene,'music.bgm',bgm,'按本场情绪、曲库与全片使用次数选曲','music.bgm')
    for top in ('set','music'):
        for key,value in leaves(scene.get(top,{}),top):
            if key not in inherited:
                add(scene,key,value,'分场设置',key)
    return inherited


@lru_cache(maxsize=4096)
def voice_defaults(ja,speaker,emotion):
    from emotion_tags import rule_tags
    return rule_tags({'text':ja,'speaker':speaker,'voiceStyle':emotion})['fishText']


def voice(sb,b,engine=None):
    v = b.get('voice',{})
    who = b['speaker']
    actor = sb.get('cast',{}).get(who,{})
    config = actor.get('voice',{})
    if isinstance(config,str):
        engine, sep, character = config.partition(':')
        config = {'engine':engine,'character':character} if sep else {'character':engine}
    result = {'engine':sb.get('voiceEngine',model.default_voice_engine()),'character':who,'speed':1.0,'temperature':.8,
              'topP':.8,'segments':'auto','pauses':'auto','whisper':False,'monologue':False,**config,**v}
    if engine is not None:
        result['engine']=engine
    if result['engine']=='irodori':
        from speech_engine import irodori_routing
        result.update(irodori_routing(v, b, b.get('legacy') or {}, config))
    if result['engine']=='fish':
        role=result['character']
        actor_id=b.get('actorId') or actor.get('actorId')
        if role!=who and role=='passerby' and not actor_id:
            actor_id=who
        result['character']=casting.role_for(role,actor_id)
    if 'tags' not in result:
        emotion = 'whispering' if result['whisper'] else result.get('emotion','calm')
        result['tags'] = voice_defaults(b['sub']['ja'],who,emotion)
    return result


def fields(sb,scene,b):
    values = {}
    base = ['scenes',scene['id'],'beats',b['id']]
    def add(key,value,reason,source='rule'):
        keys = key.split('.')
        chain = [(sb,base+keys),(scene,base[2:]+keys),(b,keys)]
        values[key] = dict(value=value,source=source,locked=model.locked(chain),reason=reason)
    ja = b['sub']['ja'].rstrip('」』 ')
    gap = next((v for k,v in PUNCT.items() if ja.endswith(k)),.9)
    add('timing.pre',0,'时间轴从本句起点开始')
    add('timing.post',gap,'按句尾标点与参考片句间留白取值')
    add('face.expr','calm','日常对话使用平静表情')
    add('face.eye','auto','由舞台按当前说话人控制视线')
    add('act.motion','auto','随字幕换页执行现有 caption-cued 动作计划')
    add('act.framing','waist','默认半身景别')
    for k,v in voice(sb,b).items():
        key = 'voice.'+k
        add(key,v,'沿用角色音色、台本情绪与分段配音规则')
        cast_path = 'cast.'+b['speaker']+'.voice'
        config = model.get(sb,cast_path.split('.'))
        inherited = (cast_path+'.'+k if isinstance(config,dict) and k in config else
                     cast_path if isinstance(config,str) and k in ('engine','character') else
                     'voiceEngine' if k=='engine' else None)
        if inherited and k not in b.get('voice',{}):
            values[key].update(source=source(sb,inherited,'human' if config and inherited!= 'voiceEngine' else 'rule'),
                               reason=source(sb,inherited,'采用角色或作品的配音设置','_why'))
    for key,val in leaves({k:v for k,v in b.items() if k not in ('_src','_why','_lock','legacy')}):
        sources = b.get('_src',{})
        path = key
        while path not in sources and '.' in path:
            path = path.rsplit('.',1)[0]
        add(key,val,source(b,key,'分镜明确指定','_why'),sources.get(path,'human'))
    expr = values['face.expr']
    if expr['value'] in EXPRESSIONS:
        expr['warning'] = '现有表情映射为 '+EXPRESSIONS[expr['value']]
    return values


def music(sb):
    pool = [s for s in bgm_plan.pool().values() if s.get('url')]
    uses,last,result = {},{},{}
    for i,sc in enumerate(sb['scenes']):
        selected = sc.get('music',{}).get('bgm')
        mood = bgm_plan.scene_mood({'name':sc['title'],'mood':sc.get('music',{}).get('mood',''),
                                    'stagingNotes':sc.get('notes','')})
        if selected is None and not model.imported(sc):
            preferred = bgm_plan.ENSEMBLE_PREFERRED[mood]
            available = [s for s in pool if uses.get(s['url'],0)<2 and i-last.get(s['url'],-10)>=bgm_plan.WINDOW]
            if available:
                def rank(s):
                    return bgm_plan.score(s,mood)+(12-preferred.index(s['id']) if s['id'] in preferred else 0)
                selected = max(available,key=rank)['url']
        if selected:
            selected = next((s['url'] for s in pool if s['id']==selected),selected)
            uses[selected] = uses.get(selected,0)+1
            last[selected] = i
        result[sc['id']] = selected
    return result
