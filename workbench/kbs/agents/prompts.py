"""仅填充 Claude 维护的模板，模型所需上下文全部内联。"""
import json
import re
from pathlib import Path
import core
import director_tools
import director_ensemble
import emotion_tools
from character_dictionary import CHARACTER_SCRIPT_DICT
from kbs.sb import model,compile
from kbs import assets
from kbs.pipeline.graph import creative_voice,voice_parameter_path


DIRECTORY = Path(__file__).with_name('prompts')


def template_path(stage):
    return DIRECTORY/(stage+'.md')


def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def creative_beat(beat,resolved):
    view={**beat}
    if 'voice' in view:
        view['voice']=creative_voice(view['voice'])
        if not view['voice']:
            del view['voice']
    for key in ('_src','_why','_lock'):
        if key in view:
            value=view[key]
            view[key]=({path:entry for path,entry in value.items() if not voice_parameter_path(path)}
                       if isinstance(value,dict) else [path for path in value if not voice_parameter_path(path)])
            if not view[key]:
                del view[key]
    view['resolved']={k:v for k,v in resolved.items() if not voice_parameter_path(k)}
    return view


def cards(cast):
    def lines_from(key):
        value=core.CONFIG.get(key)
        path=core.ROOT/Path(value) if value else None
        return path.read_text('utf-8-sig').splitlines() if path and path.is_file() else []
    rules=lines_from('character_dictionary_notes')
    lines=lines_from('character_nickname_notes')
    result=[]
    anchors_path=core.ROOT/'kbs/lore/data/anti_ai_voice_anchors.json'
    anchors=json.loads(anchors_path.read_text('utf-8')).get('characters',{}) if anchors_path.is_file() else {}
    for who in dict.fromkeys(cast):
        role=compile.roles().get(who,{})
        name=role.get('nameZh') or who
        parts=[who,name,next((s for s in rules if '`'+who+'`' in s),''),
               next((s for s in lines if '| '+name+' |' in s),'')]
        if who in anchors:
            a=anchors[who]
            parts.append('【活人底色】'+a.get('core_drive',''))
            if a.get('speech_anchors'):
                parts.append('【语感锚点】'+'；'.join(a['speech_anchors']))
            if a.get('ai_ooc_ban'):
                parts.append('【AI-OOC禁区】'+'；'.join(a['ai_ooc_ban']))
        canon=core.LIBRARY/'canon/lines'/(model.safe_id(who)+'.jsonl')
        samples=[]
        if canon.is_file():
            with canon.open(encoding='utf-8-sig') as stream:
                for line in stream:
                    row=json.loads(line)
                    if row['speaker'] in [*role.get('speakers',[]),role.get('name'),role.get('short')] and row['ja'] not in samples:
                        samples.append(row['ja'])
                        if len(samples)==6:
                            break
        parts.extend(samples)
        parts.append(dump(CHARACTER_SCRIPT_DICT.get(who,{})))
        result.append('\n'.join(filter(None,parts))[:2200])
    return '\n\n'.join(result)


def render(folder,stage,sid=None,ticket=None,errors=None,beat_ids=None):
    sb=model.read(folder/'storyboard.json')
    brief=model.read(folder/'brief.json',{})
    outline=model.read(folder/'outline.json',{})
    ctx=dict(brief=brief,outline=outline,title=sb['title'],mode=sb['mode'],preset=sb['style'].get('preset','adv-283'))
    if stage=='outline':
        ctx['characterCards']=cards(brief['cast'])
    else:
        scene=model.select(sb['scenes'],sid)
        i=sb['scenes'].index(scene)
        goals=outline.get('scenes',[])
        goal=goals[i] if i<len(goals) else {}
        selected=scene['beats']
        if ticket:
            from kbs.router import scoped_beats
            selected=scoped_beats(scene,ticket['scope'])
        elif beat_ids is not None:
            selected=[b for b in selected if b['id'] in beat_ids]
        prior=sb['scenes'][i-1]['beats'][-5:] if i and not ticket and beat_ids is None else []
        after=goals[i+1] if i+1<len(goals) else {}
        cast=list(dict.fromkeys([b['speaker'] for b in selected] or goal.get('cast') or brief.get('cast',[])))
        scoped=[dict(id=b['id'],speaker=b['speaker'],sub=b['sub']) for b in prior]
        tickets=[dict(text=ticket['text'],scope=ticket['scope'])] if ticket else []
        resolved=model.read(folder/'resolved.json',{}).get(sid,{})
        measured=model.read(folder/'takes/measured.json',{})
        beats=[{**creative_beat(b,resolved.get(b['id'],{})),
                'audioDuration':measured.get(b['id'],{}).get('audioDuration'),
                'pages':measured.get(b['id'],{}).get('captionCues',[])} for b in selected]
        context_scene={**goal,'id':sid,'title':scene['title'],'set':scene.get('set',{}),'music':scene.get('music',{}),
                       'purpose':goal.get('purpose',scene.get('notes','')),'beatsTarget':goal.get('beatsTarget',len(beats))}
        if 'lore' in scene:
            context_scene['lore']=scene['lore']
        if ticket:
            context_scene.update(tickets=tickets,beats=beats,beatsTarget=len(beats))
        ctx.update(scene=context_scene,sceneIndex=i+1,sceneCount=len(sb['scenes']),prevTail=scoped,prevSceneTail=scoped,
                   nextPurpose=after.get('purpose',''),nextSceneHead=after.get('purpose',''),tickets=tickets,beats=beats,
                   curvePosition=next((v for v in outline.get('curve',[]) if v['scene']==i+1),{}),
                   locks={b['id']:[k for k,v in b['resolved'].items() if v['locked']] for b in beats},
                   engine=sb['voiceEngine'],lintErrors=errors or [])
        if stage in ('voice','script'):
            role_cards=cards(cast)
            ctx.update(characterCards=role_cards,voiceNotes=role_cards)
        if stage=='voice':
            ctx['emotionGuide']='\n'.join(emotion_tools.guide())
        if stage=='direct':
            entries=assets.manifest(folder.parent.parent)
            project,_=compile.build({**sb,'scenes':[scene]},measured)
            plans=director_tools.plans(project)
            actors=[a for p in plans for a in p['actors'] if a['id'] in cast]
            def catalog(kinds):
                return [{'id':r['id'],'tags':r['tags']} for r in entries if r['kind'] in kinds and r['url']]
            ctx.update(metrics=[p['metrics'] for p in plans],expressions={a['id']:a.get('face',[]) for a in actors},
                       motions={a['id']:a.get('body',[]) for a in actors},fx=sorted(set(director_ensemble.FX.values())),
                       transitions=sorted(set(director_ensemble.TRANSITIONS.values())),backgrounds=catalog({'background'}),
                       overlays=catalog({'cg','prop','silhouette'}),sfxCandidates=catalog({'se'}),
                       bgmCandidates=[{k:r[k] for k in ('id','tags','uses')} for r in assets.tracks(entries,goal.get('mood','daily'),sb)[:12]])
    def replace(match):
        value=model.get(ctx,match[1].split('.'),'')
        return value if isinstance(value,str) and not match[2] else dump(value)
    template=template_path(stage).read_text('utf-8')
    return re.sub(r'\{\{([\w.]+)(\s*\|\s*json)?\}\}',replace,template)
