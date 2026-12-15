"""Parse bilingual source data and make an editable, explainable ADV direction plan."""
from __future__ import annotations
import copy
import math
import re
import time
import uuid
from pathlib import Path
from core import CONFIG, ROOT,SOURCE,LIBRARY,WORK,characters,catalog,read_json,atomic_json,validate_project,media_url
from voice_routing import resolve_speaker


def clean(text):
    text=re.sub(r'（[^（）]*）|\([^()]*\)','',text)
    return re.sub(r'\s+',' ',text.replace('`','')).strip().strip('「」')


def phases(text):
    return [clean(p) for p in re.split(r'`?\[(?:…|\.)+\]`?',text) if clean(p)]


def parse_bilingual(text):
    branches=[];prologue=[];epilogue=[];current=None;spoken=None;ending=False
    for raw in text.splitlines():
        s=raw.strip()
        if '尾声' in s and s.startswith('**'):ending=True;current=None;spoken=None;continue
        header=re.match(r'^-\s+\*\*(\d{2})\.\s*(.+?)\*\*',s)
        if header:
            current={'number':int(header[1]),'sourceName':header[2],'speaker':resolve_speaker(header[2]),'direction':'','ja':'','zh':''};branches.append(current);spoken=None;continue
        if current:
            if '立绘状态：' in s:current['direction']=s.split('立绘状态：',1)[1].rstrip('）* ')
            elif '【日语语音台本】' in s:current['ja']=s.split('】**',1)[-1].strip()
            elif '【中文原文对照】' in s:current['zh']=s.split('】**',1)[-1].strip()
        else:
            speech=re.match(r'^-\s+\*\*(.+?)（日语语音）\*\*[:：]\s*(.*)',s)
            if speech:
                spoken={'sourceName':speech[1],'speaker':resolve_speaker(speech[1]),'ja':clean(speech[2]),'zh':''};(epilogue if ending else prologue).append(spoken)
            elif spoken and '【中文对照】' in s:spoken['zh']=clean(s.split('】**',1)[-1].lstrip('：: '))
    errors=[]
    for record in [*prologue,*branches,*epilogue]:
        if not record['speaker']:errors.append('未识别角色：'+record['sourceName'])
        if not record['ja'] or not record['zh']:errors.append('缺少中日文本：'+record['sourceName'])
    if errors:raise ValueError('\n'.join(errors))
    if not branches:raise ValueError('未找到“日语语音台本／中文原文对照”段落')
    return {'prologue':prologue,'branches':branches,'epilogue':epilogue}


def sentences(text):
    return [s.strip() for s in re.findall(r'.+?(?:[。！？!?]+[」』”’]*|$)',text,re.S) if s.strip()]


def split_near(text,count):
    text=text.strip();cuts=[0]
    for i in range(1,count):
        target=round(len(text)*i/count)
        options=[j for j in range(max(cuts[-1]+1,target-14),min(len(text)-count+i,target+15)) if text[j-1] in '。！？!?、，,…… ']
        cuts.append(min(options,key=lambda j:abs(j-target)) if options else max(cuts[-1]+1,target))
    cuts.append(len(text));return [text[cuts[i]:cuts[i+1]].strip() for i in range(count)]


def align(ja,zh,*,merge_short=14):
    a,b=sentences(ja),sentences(zh);n,m=len(a),len(b)
    if not a or not b:return []
    ratio=(len(ja)+1)/(len(zh)+1);dp={(0,0):(0,None)}
    for i in range(n+1):
        for j in range(m+1):
            if (i,j) not in dp:continue
            for k in range(1,min(3,n-i)+1):
                for l in range(1,min(3,m-j)+1):
                    x=''.join(a[i:i+k]);y=''.join(b[j:j+l])
                    cost=abs(math.log(((len(x)+4)/(len(y)+4))/ratio))+.12*(k+l-2)+max(0,len(y)-58)*.015+max(0,len(x)-125)*.008
                    from bilingual_alignment import mismatch
                    cost+=mismatch(x,y)
                    total=dp[(i,j)][0]+cost
                    if (i+k,j+l) not in dp or total<dp[(i+k,j+l)][0]:dp[(i+k,j+l)]=(total,(i,j,k,l))
    if (n,m) not in dp:
        return [(ja,zh)]
    pairs=[];pos=(n,m)
    while pos!=(0,0):
        _,previous=dp[pos];i,j,k,l=previous;x=''.join(a[i:i+k]);y=''.join(b[j:j+l]);pairs.append([(x,y)]);pos=(i,j)
    natural=[pair for group in reversed(pairs) for pair in group if pair[0] and pair[1]]
    merged=[];index=0
    def preserve_beat(value):
        return merge_short != 14 and ('…' in value or re.fullmatch(r'[えぇあぁうぅおぉはっッんー]+[!?！？。]*',value))
    while index<len(natural):
        x,y=natural[index]
        while len(x)<merge_short and index+1<len(natural) and not preserve_beat(x) and not preserve_beat(natural[index+1][0]):
            index+=1;x+=natural[index][0];y+=natural[index][1]
        if len(x)<min(10,merge_short) and merged and not preserve_beat(x) and not preserve_beat(merged[-1][0]):
            previous=merged.pop();x=previous[0]+x;y=previous[1]+y
        merged.append((x,y));index+=1
    return merged


def pick_outfit(character,data):
    options=[o for o in data['outfits'] if o['idolId']==character['idolId'] and o['category']=='stand' and o['available']]
    if not options:raise ValueError('需要先下载'+character['nameZh']+'的私服')
    reviewed=read_json(LIBRARY/'outfit_context.json',{}).get(character['id'],{}).get('office')
    if reviewed:
        selected=next((o for o in options if o['id']==reviewed),None)
        if selected:return selected
    def score(o):
        value=10 if o.get('type')=='P_SSR' else 0
        if any(k in o['name'] for k in ['水着','サマー','浴衣','サンタ','ハロウィン','Mizugi']):value-=30
        if o['id']==character['defaultOutfit']:value+=3
        return (value,-int(o['id'].split('/')[1]))
    return max(options,key=score)


def animation_names(outfit):
    folder=LIBRARY/'spine'/outfit['id'] if outfit.get('origin')!='eidolon-sc' else SOURCE/'corpus/stand/source/assets/spine/idols'/outfit['id']
    ready=read_json(folder/'ready.json')
    return set(ready['animations'] if ready else read_json(folder/'data.json',{}).get('animations',{}))


def direction(speaker,phase,total,zh,fraction):
    strict=speaker in ('madoka','fuyuko','juri','nichika','luca')
    reserved=speaker in ('madoka','mamimi','toru','rinze','mikoto')
    if phase==total-1 and total>1:
        if re.search('诶|咦|什么|哈[？?！!]|误会[？?]|道具[？?]',zh):return 'surprised','surprised','误会揭晓，先表现惊讶'
        if strict and re.search('笨蛋|混蛋|白痴|蠢|罚|不准|给我|不许',zh):return 'angry','embarrassed','误会解除后的羞恼，收敛敌意'
        if re.search('太好了|好|安心|幸福|温暖|感谢',zh):return ('calm' if reserved else 'happy'),'relaxed','误会解除后松一口气'
        return ('calm' if reserved else 'shy'),'embarrassed','释然后仍有害羞与依恋'
    if re.search('泪|哭|呜|不要.*走|丢下|别走|骗子',zh):return 'sad','crying' if fraction>.25 or phase>0 else 'sad','根据眼泪与挽留语句匹配悲伤／哭腔'
    if strict and re.search('混蛋|玩笑|滚|讨厌|谁|责任',zh):return 'angry','upset' if False else 'angry','用强硬语气掩饰动摇'
    if reserved:return 'thinking','sarcastic' if speaker in ('madoka','mamimi') else 'worried','角色较克制，以低调不安开场'
    return 'sad','worried','辞职误会仍未澄清，保持不安'


def apply_animation(line,names):
    mood=line['emotion'];cry=line['voiceStyle']=='crying'
    bodies={'sad':(['cry1','cry','sad1','sad2'] if cry else ['sad1','sad2','cry1']), 'happy':['smile1','smile2'],'shy':['shy1','shy2','smile2'],'angry':['anger1','anger2'],'thinking':['think','think1','think2','wait4'],'surprised':['surp1','surp2'],'calm':['wait']}
    faces={'sad':(['face_cry','face_sad'] if cry else ['face_sad','face_cry']),'happy':['face_smile','face_smile1'],'shy':['face_shy','face_shy2'],'angry':['face_anger','face_anger1'],'thinking':['face_serious','face_wait'],'surprised':['face_surp'],'calm':['face_wait']}
    for field,candidates in [('motion',bodies[mood]+['wait']),('face',faces[mood]+['blank'])]:
        chosen=next((n for n in candidates if n in names),None)
        if chosen:line[field]=chosen


def music_for(data,category):
    candidates=[s for s in data['sounds'] if s['kind']=='bgm' and s.get('available',True) and not s.get('jingle') and s.get('seconds',60)>=30]
    keywords={'daily':['日常轻松','轻快搞笑'],'sad':['悲伤钢琴','温馨浪漫'],'relief':['温柔释然','温馨浪漫','日常轻松'],'comic':['轻快搞笑','活力明快']}[category]
    for keyword in keywords:
        tagged=[s for s in candidates if s.get('audioClassification',{}).get('label')==keyword]
        if tagged:return max(tagged,key=lambda s:s['audioClassification']['score'])['url']
    return next((s['url'] for s in candidates if s['id']=='game-bgm-001'),'')


def arrange_music(project,data):
    """Choose complete instrumental tracks by story phase, preserving cue positions."""
    sounds={s['id']:s for s in data['sounds'] if s.get('available',True)}
    def choose(ids,index,category):
        pool=[sounds[i] for i in ids if i in sounds and not sounds[i].get('jingle')]
        return pool[index%len(pool)]['url'] if pool else music_for(data,category)
    sad=['game-bgm-011','ks-painful-history','ks-cold-iron','ks-letting-my-heart-speak','ks-breathlessly','ks-friendship']
    relief=['game-bgm-006','ks-comfort','ks-wiosna','ks-concord','ks-nocturne','ks-daylight']
    index=0
    for scene in project['scenes']:
        scene['bgmVolume']=.25
        if scene.get('parallelBranch'):
            scene['bgm']=choose(sad,index,'sad')
            if scene['parallelBranch']=='luca':scene['bgm']=choose(['ks-shadow-of-the-truth'],0,'sad')
            for cue in scene.get('musicCues',[]):
                cue.update(url=choose(relief,index,'relief'),volume=.25,reason='误会澄清后转温柔释然；完整游戏／Galgame 纯音乐，参考响度并平滑衔接')
            scene['musicReason']='误会与落泪阶段使用抒情配乐，澄清后换温柔释然；保留完整曲目并平滑循环'
            index+=1
        elif scene.get('id')=='title-card':scene['bgm']=choose(['ks-wiosna'],0,'relief')
        elif '尾声' in scene.get('name',''):scene['bgm']=choose(['ks-comfort','game-bgm-006'],0,'relief')
        else:scene['bgm']=choose(['game-bgm-012'],0,'daily')
    project['continuousMusic']=True
    project['audioMix']={'referenceNormalized':True,'referenceVolume':.25,'crossfade':2}
    return project


def make_project(text,identity=None,include_cover=True,*,style_preset=None,format=None,blind=False,overrides=None):
    defaults=CONFIG.get('legacy_projects', {}).get('director', {})
    identity=identity or defaults.get('id','bilingual-project')
    from narcissuu_preset import header
    if (style_preset or (overrides or {}).get('stylePreset') or header(text,'stylePreset'))=='narcissuu':
        from narcissuu_preset import compile_project
        return compile_project(text,identity,format=format,blind=blind,overrides=overrides)
    from director_ensemble import is_ensemble, make_project as ensemble_project
    if is_ensemble(text):return ensemble_project(text,identity,include_cover)
    parsed=parse_bilingual(text);data=catalog();cs={c['id']:c for c in data['characters']};warnings=[];report=[]
    def background(night=False):
        name='事務所（夕方）' if night else '事務所（日中）'
        return next((b['url'] for b in data['backgrounds'] if b['name']==name), '')
    project={'id':identity,'version':2,'title':defaults.get('title',identity),'ttsProvider':'fish','showDialogue':True,'typewriter':False,'dialogueStyle':{'theme':'narcissuu','mode':'zh','fontSize':64,'boxHeight':340,'maxLines':1,'maxChars':17,'showSpeaker':False},'scenes':[],'sourceDescription':defaults.get('sourceDescription','中日对照稿'),'credits':['VOICEVOX:四国めたん','Fish Audio S2.1 Pro Free · AI 合成语音','背景／立绘／原声：THE IDOLM@STER SHINY COLORS'],'planningWarnings':warnings}
    project['performancePlugin']={'id':'sc.performance-link','version':'1.0','enabled':True,'intensity':.65,'captionLimit':17}
    def make_line(speaker,ja,zh,emotion='calm',style='calm',reason='',phase=0):
        return {'id':uuid.uuid4().hex[:10],'speaker':speaker,'text':ja,'translation':zh,'emotion':emotion,'voiceStyle':style,'directionReason':reason,'phase':phase,'duration':max(2.2,len(ja)/7.8+.2),'postGap':.2}
    cover=defaults.get('cover')
    if include_cover and cover:
        title_audio=ROOT/'outputs'/cover['audio']
        cover_image=ROOT/'outputs'/cover['image']
    if include_cover and cover and title_audio.is_file() and cover_image.is_file():
        from audio_tools import envelope
        from core import probe_audio
        seconds=probe_audio(title_audio)
        line=make_line('narrator',cover['ja'],cover['zh'])
        line.update(audio=media_url('outputs',title_audio.name),audioDuration=seconds,duration=seconds+.5,envelope=envelope(title_audio),audioProvider='voicevox',audioVoiceName='四国めたん',audioModel='VOICEVOX 0.17.1',audioFingerprint=cover['fingerprint'],lockedAudio=True,hideDialogue=True)
        project['scenes'].append({'id':'title-card','name':'封面／标题朗读','background':media_url('outputs',cover_image.name),'cast':[],'transition':{'type':'fade','duration':.7},'lines':[line]})
    def supporting(records,name,night=False):
        scene={'id':uuid.uuid4().hex[:8],'name':name,'background':background(night),'cast':[],'transition':{'type':'fade','duration':.65},'bgm':music_for(data,'daily'),'bgmVolume':.25,'lines':[]}
        hazuki=cs['hazuki'];outfit=pick_outfit(hazuki,data);scene['cast']=[{'character':'hazuki','outfit':outfit['id'],'x':.5,'y':.12,'scale':1,'flip':False}]
        names=animation_names(outfit)
        for rec in records:
            for ja,zh in align(rec['ja'],rec['zh']):
                mood='surprised' if '！？' in ja else 'calm';style='confident' if rec['speaker']=='president' else 'nervous' if mood=='surprised' else 'calm'
                line=make_line(rec['speaker'],ja,zh,mood,style,'序幕／尾声按对话信息量安排，制作人与社长使用公开男声')
                if rec['speaker']=='hazuki':apply_animation(line,names)
                scene['lines'].append(line)
        project['scenes'].append(scene)
    supporting(parsed['prologue'],'序幕：4月1日早晨的乌龙')
    for branch in parsed['branches']:
        speaker=branch['speaker'];c=cs[speaker];outfit=pick_outfit(c,data);names=animation_names(outfit);ja_phases,zh_phases=phases(branch['ja']),phases(branch['zh'])
        if len(ja_phases)!=len(zh_phases):raise ValueError(branch['sourceName']+'的中日停顿标记数量不同，需要先对齐')
        if branch['sourceName']!=c['nameZh']:warnings.append(branch['sourceName']+' → '+c['nameZh']+'（按角色资料映射）')
        scene={'id':'branch-'+speaker,'name':f'{branch["number"]:02} · {c["nameZh"]} / 独立平行线','parallelBranch':speaker,'background':background(),'cast':[{'character':speaker,'outfit':outfit['id'],'x':.5,'y':.12,'scale':1.04,'flip':False}],'transition':{'type':'none','duration':0},'bgm':music_for(data,'sad'),'bgmVolume':.25,'musicCues':[],'soundCues':[],'lines':[],'stagingNotes':branch['direction']}
        for phase,(ja,zh) in enumerate(zip(ja_phases,zh_phases)):
            pairs=align(ja,zh)
            for index,(j,z) in enumerate(pairs):
                mood,style,reason=direction(speaker,phase,len(ja_phases),z,index/max(1,len(pairs)-1));line=make_line(speaker,j,z,mood,style,reason,phase);apply_animation(line,names);scene['lines'].append(line)
                if index==0 and phase==len(ja_phases)-1:scene['musicCues'].append({'lineId':line['id'],'url':music_for(data,'relief'),'volume':.25,'reason':'误会澄清后转温柔释然'})
            if scene['lines']:scene['lines'][-1]['postGap']=.65
        report.append({'number':branch['number'],'sourceName':branch['sourceName'],'character':speaker,'name':c['nameZh'],'outfit':outfit['id'],'outfitName':outfit['name'],'lines':len(scene['lines']),'phases':len(ja_phases),'direction':branch['direction']})
        project['scenes'].append(scene)
    supporting(parsed['epilogue'],'尾声：傍晚的事务所',True)
    # Choose cues whose audio classification supports the requested physical action.
    effects=[s for s in data['sounds'] if s['kind']=='se']
    intro=project['scenes'][1 if project['scenes'][0]['id']=='title-card' else 0]
    transition_line=make_line('narrator','','',reason='脚步与推门转场，不朗读舞台提示')
    transition_line.update(hideDialogue=True,duration=4.3)
    intro['lines'].append(transition_line)
    for label in ('脚步跑动','开关门'):
        candidates=[s for s in effects if s.get('audioClassification',{}).get('label')==label]
        if candidates:
            selected=max(candidates,key=lambda s:s['audioClassification']['score']);intro.setdefault('soundCues',[]).append({'lineId':transition_line['id'],'url':selected['url'],'offset':0 if label=='脚步跑动' else 3.1,'volume':.35,'reason':'序幕末尾的跑动／推门转场'})
    project['directorReport']={'method':'按中日文本、原始舞台提示、角色克制程度和实际衣装动画进行规则编排；可逐项修改','branches':report,'warnings':warnings,'alignment':'按停顿阶段与完整句边界对齐；不按字数截词，字幕独立分页','sourceRoles':28}
    arrange_music(project,data)
    from delivery_director import apply_delivery
    from speech_preflight import preflight_project
    from rhythm import apply_rhythm
    provider=CONFIG.get('voice_engine','irodori')
    project['ttsProvider']=provider
    project['performancePlugin'].update(version='performance-link-4.0',microActing=True)
    project['mixSettings']={'version':'voice-first-v6','ducking':True,'threshold':.06,'ratio':2.5,'attackMs':25,'releaseMs':550,'musicPresenceDb':-2.8,'seVolume':.3}
    if provider=='irodori':
        project['credits'][1]='Irodori v4.1 Small · AI 合成日语语音'
    for scene in project['scenes']:
        for line in scene['lines']:
            if not line.get('lockedAudio') and line.get('text'):line['speechPolicy']='semantic-v6'
    apply_delivery(project);apply_rhythm(project);preflight_project(project,provider)
    # Do not fetch anything during import. Apply the local selected score only
    # when every required source is already present.
    try:
        from prepare_v6_music import build_plan
        for scene,score in zip(project['scenes'],build_plan(project)):scene.update({k:v for k,v in score.items() if k!='sceneId'})
    except ValueError:
        warnings.append('部分已选配乐尚未本地就绪，保留当前编排；可从按需目录逐曲补充。')
    return validate_project(project)


if __name__=='__main__':
    from core import save_project
    import argparse

    parser=argparse.ArgumentParser(description='Compile a bilingual script')
    parser.add_argument('script',nargs='?')
    parser.add_argument('--id')
    parser.add_argument('--style-preset', choices=['narcissuu'])
    parser.add_argument('--format', choices=['ensemble28','story'])
    args=parser.parse_args()
    identity=args.id or CONFIG.get('legacy_projects', {}).get('director', {}).get('id')
    if not (args.script or identity):
        parser.error('provide a bilingual script path')
    source=Path(args.script) if args.script else ROOT/'inputs'/identity/'bilingual.md'
    project=make_project(source.read_text('utf-8'),identity,style_preset=args.style_preset,format=args.format)
    save_project(project)
    identity=project['id']
    atomic_json(ROOT/'outputs'/f'{identity}.project.json',project)
    if 'directorReport' in project:atomic_json(WORK/f'{identity}-director-report.json',project['directorReport'])
    print('Directed',len(project['scenes']),'scenes',sum(len(s['lines']) for s in project['scenes']),'lines')
