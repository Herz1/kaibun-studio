"""轻标记台本；结构化尾注保留语法简写之外的明确设置与稳定 ID。"""
import json
import re
from copy import deepcopy
from core import LIBRARY
from director_ensemble import apply_directions,strip_directions
from voice_routing import resolve_speaker
from voiceless import add_speakers
from . import model, importers

WORDS = {**{k:('face.expr',v) for k,v in zip('怒 笑 哭 悲 惊 羞 冷 温和 病娇 黑化'.split(),
            'angry happy sad sad surprised shy cold gentle yandere dark'.split())},
         **{k:('face.eye',v) for k,v in zip('看别处 看你 低头 看左 看右'.split(),'away camera down left right'.split())},
         '低语':('voice.whisper',True),'独白':('voice.monologue',True),'喊':('voice.emotion','shout'),
         **{k:('voice.emotion',v) for k,v in (
             ('温柔','gentle'),('傲娇','tsun'),('困惑','puzzled'),('认真','serious'),
             ('兴奋','excited'),('紧张','nervous'),('自信','confident'),('平静','calm'),
         )},
         '营业':('persona','business'),'本音':('persona','honne')}


def merge(obj, patch):
    for k,v in patch.items():
        if isinstance(v,dict) and isinstance(obj.get(k),dict):
            merge(obj[k],v)
        else:
            obj[k]=v


def parse(text, identity='zz-story'):
    sb = model.new(identity)
    scene = beat = None
    pending = []
    sounds = model.read(LIBRARY/'sounds.json',[])
    for n,raw in enumerate(text.splitlines(),1):
        line = raw.strip()
        if not line or line.startswith(('//', '<!--')):
            continue
        try:
            if line.startswith('# '):
                sb['title'] = line[2:]
            elif line.startswith(('@作品 ','@场景 ','@本句 ')):
                label,data = line.split(' ',1)
                target = {'@作品':sb,'@场景':scene,'@本句':beat}[label]
                data = json.loads(data)
                if target is None or not isinstance(data,dict) or {'beats','scenes'} & data.keys():
                    raise ValueError('结构化尾注无效')
                merge(target,data)
            elif line.startswith('@预设 '):
                sb['style']['preset'] = line[4:].strip()
            elif line.startswith('@配音 '):
                sb['voiceEngine'] = line[4:].strip()
            elif line.startswith('@无声 '):
                if scene is not None:
                    raise ValueError('@无声 应写在首个场景之前')
                add_speakers(sb, [name for name in re.split(r'[\s,，、]+', line[4:]) if name])
            elif line.startswith('@模式 '):
                sb['mode'] = line[4:].strip()
            elif line.startswith('@角色 '):
                who,values = line[4:].split('=',1)
                config = {}
                for spec in re.split('[,，]',values):
                    key,value = re.split('[:：]',spec.strip(),maxsplit=1)
                    if key=='剪影':
                        config['visual']='silhouette:'+value
                    elif key=='音色':
                        config['voice']=value
                    else:
                        raise ValueError('未知角色设置 '+key)
                sb['cast'][who.strip()] = config
            elif line.startswith('== '):
                if pending:
                    raise ValueError('上一场末尾的指令没有对应台词')
                title,*options = [s.strip() for s in line[3:].split('|')]
                scene = dict(id=model.scene_id(sb['scenes']), title=title,beats=[])
                sb['scenes'].append(scene)
                beat = None
                for option in options:
                    k,v = option.split('=',1)
                    if k=='BGM':
                        scene.setdefault('music',{})['bgm']=v
                        continue
                    setting = scene.setdefault('set',{})
                    if k=='背景':
                        setting['background']=v
                    elif k=='卡':
                        title,_,sub=v.partition('/')
                        setting['card']=dict(title=title,subtitle=sub,style='cinema')
                    elif k in ('转场','滤镜'):
                        dest={}
                        apply_directions(dest,[('转场' if k=='转场' else '特效','slide' if v=='滑入' else v)],scene=True)
                        setting.update({'transitionIn':dest['transition']} if k=='转场' else {'filter':dest['bgFilter']})
                    else:
                        raise ValueError('未知场景设置 '+k)
            elif line.startswith(('@停乐 ','@音效 ')):
                key,value=line[1:].split(' ',1)
                pending.append((key,value))
            else:
                if scene is None:
                    raise ValueError('缺少场景标题')
                speaker,ja,zh=re.fullmatch(r'([^:：]+?)\s*[:：]\s*(.*?)\s*\|\|\s*(.*)',line).groups()
                name,words=re.fullmatch(r'([^（(]+?)(?:[（(]([^）)]*)[）)])?',speaker.strip()).groups()
                who=resolve_speaker(name.strip()) or (name.strip() if name.strip() in sb['cast'] else None)
                if not who:
                    raise ValueError('未知角色 '+name)
                ja,jd=strip_directions(ja)
                zh,zd=strip_directions(zh)
                target={}
                apply_directions(target,pending+jd+zd,sounds)
                # 旧导演使用「推进」，保留其余指令的输入和优先级。
                camera = [v for k,v in pending+jd+zd if k=='镜头']
                if camera and camera[-1]=='推近':
                    apply_directions(target,[('镜头','推进')],sounds)
                beat=importers.mapped(target,importers.BEAT)
                for key in ('legacy','_src','_lock'):
                    if not beat[key]:
                        del beat[key]
                beat.update(id=model.beat_id(scene),speaker=who,sub={'ja':ja,'zh':zh})
                for word in words.split('·') if words else []:
                    if word not in WORDS:
                        raise ValueError(f'未知短词 {word}；可选 '+ '、'.join(WORDS))
                    path,val=WORDS[word]
                    model.assign(beat,path.split('.'),val)
                    if word=='哭':
                        beat['face']['overlay']='tears'
                scene['beats'].append(beat)
                pending=[]
        except (TypeError,AttributeError,KeyError,ValueError) as error:
            raise ValueError(f'轻标记第 {n} 行：{error}') from error
    if pending or not sb['scenes']:
        raise ValueError('缺少场景或台词')
    return model.validate(sb)


def dump(sb):
    def note(label,data):
        if data:
            lines.append(label+' '+json.dumps(data,ensure_ascii=False,separators=(',',':')))
    top=deepcopy(sb)
    lines=['# '+top.pop('title')]
    style=top.get('style',{})
    if 'preset' in style:
        lines.append('@预设 '+style.pop('preset'))
    lines.extend(['@配音 '+top.pop('voiceEngine',model.default_voice_engine()),'@模式 '+top.pop('mode','semi')])
    if top.get('voicelessSpeakers'):
        lines.append('@无声 '+' '.join(top.pop('voicelessSpeakers')))
    for who,c in list(top.get('cast',{}).items()):
        parts=[]
        if c.get('visual','').startswith('silhouette:'):
            parts.append('剪影:'+c.pop('visual').split(':',1)[1])
        if isinstance(c.get('voice'),str):
            parts.append('音色:'+c.pop('voice'))
        if parts:
            lines.append('@角色 '+who+' = '+', '.join(parts))
            if not c:
                del top['cast'][who]
    scenes=top.pop('scenes')
    note('@作品',top)
    for scene in scenes:
        line='== '+scene.pop('title')
        setting=scene.get('set',{})
        for field,label in [('background','背景'),('filter','滤镜')]:
            v=setting.get(field)
            if isinstance(v,str) and '|' not in v or isinstance(v,list) and v and all(isinstance(f,str) for f in v):
                line+=' | '+label+'='+(','.join(v) if isinstance(v,list) else v)
                del setting[field]
        lines.append(line)
        beats=scene.pop('beats')
        note('@场景',scene)
        for b in beats:
            who=b.pop('speaker')
            words=[]
            for token,(path,value) in WORDS.items():
                parts=path.split('.')
                if model.get(b,parts)!=value or token=='哭' and b.get('face',{}).get('overlay')!='tears':
                    continue
                words.append(token)
                if len(parts)==1:
                    del b[parts[0]]
                else:
                    dim,field=parts
                    del b[dim][field]
                    if token=='哭':
                        del b[dim]['overlay']
                    if not b[dim]:
                        del b[dim]
            sub=b['sub']
            ja,zh=sub.pop('ja'),sub.pop('zh')
            lines.append(who+('（'+'·'.join(words)+'）' if words else '')+': '+ja+' || '+zh)
            note('@本句',b)
    return '\n'.join(lines)+'\n'
